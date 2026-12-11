"""JSON HTTP API: thin adapters over the Engine. Registered Scenarios share one store per process.

Handlers are sync on purpose: GraphStore blocks, so FastAPI runs them in its
thread pool instead of on the event loop.
"""

import logging
import os
from dataclasses import replace
from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack, asynccontextmanager
from os import PathLike
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, StringConstraints

from consequence import commitments, conversations, wording
from consequence.character_service import MAX_LINE_CHARS, CharacterService, Reply
from consequence.character_service import save as save_exchange
from consequence.character_service import Proposal as CharacterProposal
from consequence.engine import (
    HUNG_UP,
    AgreementSettled,
    SYSTEM,
    Accepted,
    BranchCreated,
    Calls,
    Comparison,
    ConversationChanged,
    ConversationClosed,
    ConversationMismatch,
    ConversationNotHeld,
    ConversationNotRinging,
    ConversationOpen,
    ConversationView,
    Engine,
    Explanation,
    History,
    IncomparableTimelines,
    InvalidForkPoint,
    Rejected,
    RunStarted,
    RunView,
    Score,
    TimelineEnded,
    TimelineStatus,
    TranscriptLine,
    UnknownCharacter,
    UnknownConversation,
    UnknownEvent,
    UnknownRun,
    UnknownTimeline,
    WorldView,
)
from consequence.graph_store import GraphStore, Transaction
from consequence.limits import DailyCapReached, LimitSettings, MeteredSpeech, RateLimited, UsageLimits, env_count
from consequence.llm import LLMProvider, ProviderUnavailable, default_provider, judge_provider
from consequence.conversations import TIMELINE_ENDED, SpokenOutcome
from consequence.offers import NotOffered, Offer, OfferConflict, ProposalOffers, normalised
from consequence.scenario import PARTICIPANT, Scenario, SuggestedAction
from consequence.scenarios.hotel import HOTEL
from consequence.scenarios.pulsemetrics import PULSEMETRICS
from consequence.scripted import NoScript, ScriptDiverged, ScriptExhausted, ScriptOutdated, pending_offer, play_next
from consequence.speech import ElevenLabsSpeechProvider, SpeechError, SpeechProvider, check_voice_overrides
from consequence.translator import MAX_INPUT_CHARS, Proposal, Translator

log = logging.getLogger(__name__)

DEFAULT_STORE = "data/working.rl"
DEFAULT_FRONTEND_ORIGIN = "http://localhost:3000"
# The 503 for speech: no key, or today's speech cap is used up. The browser then falls back to text mode.
SPEECH_UNAVAILABLE = "Speech is unavailable."
# Why `scripted/next` refused with a 409, as a stable `code` beside the prose `detail`, for clients to switch on.
# The first matching type wins.
SCRIPTED_STOP_CODES: tuple[tuple[type[Exception], str], ...] = (
    (ScriptExhausted, "exhausted"),  # the script has been played in full
    (ScriptDiverged, "diverged"),  # the call holds lines the script didn't write, so it can't take over
    (ScriptOutdated, "outdated"),  # the next lines no longer fit the world
    (ConversationChanged, "stale"),  # another line got in first: trying again may work
    (ConversationClosed, "closed"),  # the call isn't open
)


class CodedHTTPError(Exception):
    """An HTTP error whose JSON body carries a stable machine-readable `code` beside the human `detail`."""

    def __init__(self, status: int, detail: str, code: str) -> None:
        super().__init__(detail)
        self.status, self.detail, self.code = status, detail, code


class StartRun(BaseModel):
    seed: int = 1
    scenario: str | None = None


class ScenarioSummary(BaseModel):
    name: str
    title: str
    description: str
    estimated_minutes: float | None
    flagship: bool


class ForkAt(BaseModel):
    at_turn: int


class SubmitAction(BaseModel):
    type: str = Field(min_length=1, max_length=100)
    params: dict[str, Any] = Field(default_factory=dict)
    # The natural-language input it came from, kept as an annotation. A confirmed call Proposal sends none.
    input_text: str | None = Field(default=None, max_length=MAX_INPUT_CHARS)
    # Who performs it: the Participant, or a Character's entity uid. The engine checks it first.
    actor: str = Field(default=PARTICIPANT, min_length=1, max_length=100)
    # The Conversation it was agreed in. The submit must exactly match a Proposal offered there, and a
    # Character's Action always needs one.
    conversation_id: str | None = Field(default=None, min_length=1, max_length=200)
    # The offer id of the Proposal card being confirmed, as `say` or `scripted/next` returned it. Required with
    # `conversation_id`: a card from an earlier exchange can't confirm the same Proposal offered again later.
    offer_id: str | None = Field(default=None, min_length=1, max_length=100)


class TranslateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_INPUT_CHARS)


class OpenConversation(BaseModel):
    # The Character's entity uid.
    character: str


class SayRequest(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_LINE_CHARS)]
    # How an agreement in the reply is committed. "confirm": it comes back as a card the Participant confirms by
    # submitting it (the developer view). "implicit": the commitment judge reads the Participant's line against it,
    # and the server submits it if they committed (voice play, ADR-0005).
    commit: Literal["confirm", "implicit"] = "confirm"


class ConversationProposal(BaseModel):
    """An agreement from a Conversation, for the Participant to confirm. `actor` would perform it.

    Confirming it names `offer_id`, which is this card's alone."""

    type: str
    params: dict[str, Any]
    actor: str
    paraphrase: str
    offer_id: str


class CommitmentResult(BaseModel):
    """The commitment judge's verdict on the Proposal the reply offered (implicit mode only).

    `verdict` is committed, unsure or not_committed, or unjudged if the judge was unavailable or its verdict
    malformed. Only a committed Proposal is submitted, by the server, exactly as offered and linked to the call:
    `result` is the Action's result, accepted or rejected, and `sentence` says it plainly for the light view.

    What the Character says for it is the say result's `reply` (implicit mode saves the exchange after the verdict):
    the server's acknowledgment or refusal when committed, a question about the missing detail when unsure,
    and the Character's own reply for discussion.
    """

    verdict: Literal["committed", "unsure", "not_committed", "unjudged"]
    reason: str
    type: str
    params: dict[str, Any]
    actor: str
    paraphrase: str
    result: Accepted | Rejected | None = None
    sentence: str | None = None


class SayResult(BaseModel):
    reply: str
    proposal: ConversationProposal | None
    ended: bool
    close_reason: str | None
    # Present only when the judge ran: in implicit mode, on a reply that offered a Proposal.
    commitment: CommitmentResult | None = Field(default=None, exclude_if=lambda v: v is None)


class ScriptedResult(SayResult):
    """One scripted exchange: what the Participant said, the Character's reply, and any agreement it offers."""

    participant: str
    # Exchanges of the script still to play.
    remaining: int
    # True when the reply states an agreement (it needs an accepted Action) but no card was offered for it: the call
    # closed or moved on before the offer was published. The reply must not be played or shown as agreed.
    agreement_not_offered: bool = False
    # True when this is the call's last scripted exchange again, not a new one: its agreement was never carried out
    # (the call went on hold before it was confirmed, say), so it is offered again rather than skipped. Its lines
    # are already in the Transcript, as its last two.
    repeated: bool = False


class Capabilities(BaseModel):
    voice: bool
    character_llm: bool


class SynthesisRequest(BaseModel):
    conversation_id: str = Field(min_length=1)
    # Only a Character's saved line can be spoken, and saved lines are at most this long.
    text: str = Field(min_length=1, max_length=MAX_LINE_CHARS)


class CharacterSummary(BaseModel):
    uid: str
    name: str


class ProposalResult(BaseModel):
    status: Literal["proposal"] = "proposal"
    type: str
    params: dict[str, Any]
    paraphrase: str


class CannotMapResult(BaseModel):
    status: Literal["cannot_map"] = "cannot_map"
    message: str


# What POST /runs without a `scenario` and GET /characters without ?scenario use, whatever the registration order.
DEFAULT_SCENARIO = HOTEL.name


def registered_scenarios() -> tuple[Scenario, ...]:
    return (HOTEL, PULSEMETRICS)


def create_app(
    store_path: str | PathLike[str],
    frontend_origin: str = DEFAULT_FRONTEND_ORIGIN,
    provider: LLMProvider | None = None,
    speech: SpeechProvider | None = None,
    limits: UsageLimits | None = None,
    scenario: Scenario | None = None,
) -> FastAPI:
    scenarios = (scenario,) if scenario is not None else registered_scenarios()
    by_name = {item.name: item for item in scenarios}
    if len(by_name) != len(scenarios):
        raise ValueError("Scenario names must be unique.")
    # A single injected Scenario is the default; otherwise Hotel, never whichever happens to be listed first.
    default_name = scenario.name if scenario is not None else DEFAULT_SCENARIO
    if default_name not in by_name:
        raise ValueError(f"The default Scenario {default_name} is not registered.")
    # Each Character's ELEVENLABS_VOICE_<UID> must be its own, or one variable would voice two Characters.
    check_voice_overrides(dict.fromkeys(character.entity for item in scenarios for character in item.characters))
    llm = provider or default_provider()
    # The commitment judge may run a cheaper model (CONSEQUENCE_JUDGE_MODEL); an injected provider serves both.
    judge_llm = judge_provider() if provider is None else llm
    speech_provider = speech if speech is not None else ElevenLabsSpeechProvider()
    # Unlimited unless the caller sets limits (the `app` factory reads them from the environment).
    usage = limits or UsageLimits()
    # Proposals offered in each Conversation: in memory only, so a restart forgets them (AGENTS.md, Provenance).
    offers = ProposalOffers()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        store = GraphStore(store_path)
        try:
            app.state.store = store
            app.state.engines = {name: Engine(store, item) for name, item in by_name.items()}
            app.state.engine = app.state.engines[default_name]
            yield
        finally:
            store.close()

    app = FastAPI(title="Consequence", lifespan=lifespan)
    app.state.offers = offers

    @app.exception_handler(CodedHTTPError)
    def coded_error(request: Request, err: CodedHTTPError) -> JSONResponse:
        return JSONResponse({"detail": err.detail, "code": err.code}, status_code=err.status)

    @app.exception_handler(RateLimited)
    def rate_limited(request: Request, err: RateLimited) -> JSONResponse:
        return JSONResponse({"detail": str(err)}, status_code=429, headers={"Retry-After": str(err.retry_after)})
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[frontend_origin],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def named_engine(request: Request, name: str | None) -> Engine:
        """The engine for a Scenario the client named: 422 if it isn't registered."""
        if name is None:
            return request.app.state.engine
        sim = request.app.state.engines.get(name)
        if sim is None:
            raise HTTPException(422, f"unknown scenario {name}")
        return sim

    def stored_engine(request: Request, name: str | None) -> Engine:
        """The engine for a stored Run's Scenario. With no Run (name None), the default engine, so the existing
        handler reports its usual missing timeline or call error. A Run whose Scenario this server no longer
        registers is a 409: the request is fine, the server just can't run that Run."""
        if name is None:
            return request.app.state.engine
        sim = request.app.state.engines.get(name)
        if sim is None:
            raise HTTPException(409, f"This run's scenario {name} is not available on this server.")
        return sim

    TIMELINE_RUN = "MATCH (r:Run)-[:HAS_TIMELINE]->(:Timeline {id: $id})"
    CONVERSATION_RUN = "MATCH (r:Run)-[:HAS_TIMELINE]->(:Timeline)<-[:HELD_IN]-(:Conversation {id: $id})"

    def run_scenario(tx: Transaction, match: str, identifier: str) -> str | None:
        rows = tx.execute(f"{match} RETURN r.scenario AS name", {"id": identifier})
        return rows[0]["name"] if rows else None

    def engine(
        request: Request, *, timeline_id: str | None = None, conversation_id: str | None = None
    ) -> Engine:
        if timeline_id is not None:
            match, identifier = TIMELINE_RUN, timeline_id
        elif conversation_id is not None:
            match, identifier = CONVERSATION_RUN, conversation_id
        else:
            return named_engine(request, None)
        store: GraphStore = request.app.state.store
        return stored_engine(request, store.run(lambda tx: run_scenario(tx, match, identifier)))

    @app.get("/scenarios")
    def list_scenarios() -> list[ScenarioSummary]:
        return [
            ScenarioSummary(
                name=item.name,
                title=item.display_title,
                description=item.description,
                estimated_minutes=item.estimated_minutes,
                flagship=item.flagship,
            )
            for item in scenarios
        ]

    def client_key(request: Request) -> str:
        """Who a costly call is counted against: the client's IP (behind a proxy, uvicorn's --proxy-headers
        puts the forwarded address here)."""
        return request.client.host if request.client else "unknown"

    # The providers as one client's request sees them: each call through spends against the usage limits.
    def metered_llm(request: Request) -> LLMProvider:
        return usage.llm(llm, client_key(request))

    def metered_judge(request: Request) -> LLMProvider:
        return usage.llm(judge_llm, client_key(request))

    def metered_speech(request: Request) -> MeteredSpeech:
        return usage.speech(speech_provider, client_key(request))

    @app.get("/capabilities")
    def capabilities(request: Request) -> Capabilities:
        """What's usable now: a missing key, or a daily cap used up, turns voice or the Character LLM off."""
        return Capabilities(voice=metered_speech(request).available, character_llm=metered_llm(request).available)

    def require_speech(speech: MeteredSpeech) -> None:
        if not speech.available:
            raise HTTPException(503, SPEECH_UNAVAILABLE)

    @app.post("/speech/token")
    def speech_token(request: Request, response: Response) -> dict[str, str]:
        speech = metered_speech(request)
        require_speech(speech)
        try:
            token = speech.mint_token()
        except DailyCapReached:
            raise HTTPException(503, SPEECH_UNAVAILABLE) from None
        except SpeechError as err:
            raise HTTPException(502, str(err)) from None
        response.headers["Cache-Control"] = "no-store"
        return {"token": token}

    def speech_stream() -> Iterator[ExitStack]:
        # A request-scoped dependency keeps the upstream open through streaming and closes it on disconnect.
        with ExitStack() as stack:
            yield stack

    @app.post("/speech/synthesize", response_class=StreamingResponse)
    def synthesize(
        body: SynthesisRequest, request: Request, stream: Annotated[ExitStack, Depends(speech_stream)]
    ) -> StreamingResponse:
        speech = metered_speech(request)
        require_speech(speech)
        sim = engine(request, conversation_id=body.conversation_id)
        try:
            call = sim.conversation(body.conversation_id)
        except UnknownConversation:
            raise HTTPException(403, "The Character did not say this line in the Conversation.") from None
        if not any(line.speaker == call.character and line.text == body.text for line in call.transcript):
            raise HTTPException(403, "The Character did not say this line in the Conversation.")
        try:
            voice = conversations.character(sim.scenario, call.character).voice
        except UnknownCharacter:
            # A saved line from a Character the Scenario no longer has: the overrides and the fallback still voice it.
            voice = None
        try:
            chunks = stream.enter_context(speech.stream_mp3(call.character, body.text, voice))
            first = next(chunks, b"")
            if not first:
                raise SpeechError("ElevenLabs returned no audio.")
        except DailyCapReached:
            raise HTTPException(503, SPEECH_UNAVAILABLE) from None
        except SpeechError as err:
            raise HTTPException(502, str(err)) from None

        def audio() -> Iterator[bytes]:
            yield first
            try:
                yield from chunks
            except SpeechError:
                log.warning("Character reply audio stream ended after a provider failure.")

        return StreamingResponse(
            audio(), media_type="audio/mpeg", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        )

    @app.post("/runs", status_code=201)
    def start_run(body: StartRun, request: Request) -> RunStarted:
        return named_engine(request, body.scenario).start_run(seed=body.seed)

    @app.get("/runs/{run_id}")
    def run(run_id: str, request: Request) -> RunView:
        """The Run's Timeline tree: id, name, parent, fork Turn and status of each Timeline."""
        try:
            return engine(request).run_view(run_id)
        except UnknownRun as err:
            raise HTTPException(404, f"unknown run {run_id}") from err

    @app.post("/timelines/{timeline_id}/fork", status_code=201)
    def fork(timeline_id: str, body: ForkAt, request: Request) -> BranchCreated:
        """Branch the Timeline as it was after Turn `at_turn` (0 is the start).

        Returns `{run_id, timeline_id (the new Branch), parent_id, at_turn}`.
        """
        try:
            return engine(request, timeline_id=timeline_id).fork(timeline_id, body.at_turn)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err
        except InvalidForkPoint as err:
            raise HTTPException(422, str(err)) from err

    @app.get("/compare")
    def compare(a: str, b: str, request: Request) -> Comparison:
        """Timeline `b` against `a`: Score difference first, then the entities and Events that differ."""
        try:
            return engine(request, timeline_id=a).compare(a, b)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {err}") from err
        except IncomparableTimelines as err:
            raise HTTPException(422, str(err)) from err

    @app.get("/timelines/{timeline_id}")
    def timeline(timeline_id: str, request: Request) -> TimelineStatus:
        """Status, simulated time (minutes), Turn number, Turns remaining and end reason."""
        try:
            return engine(request, timeline_id=timeline_id).timeline_status(timeline_id)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err

    @app.get("/timelines/{timeline_id}/world")
    def world(timeline_id: str, request: Request) -> WorldView:
        try:
            return engine(request, timeline_id=timeline_id).world_view(timeline_id)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err

    def publish(sim: Engine, conversation_id: str, timeline_id: str, made: list[Offer], generation: int) -> list[str] | None:
        """Publish an exchange's offers on the graph writer, only while the call is open there, so no
        publication lands after a close has committed, by any route. Returns the offer ids, or None if the
        offers were never made (the call closed, a later exchange has saved its lines, or one published first)."""
        return sim.while_open(
            conversation_id, lambda: offers.publish(conversation_id, timeline_id, made, generation), generation
        )

    def refuse_unoffered(sim: Engine, timeline_id: str, conversation_id: str) -> HTTPException:
        """Why a conversation-linked submit matching no offer is refused.

        422 if the call is another Timeline's (whatever its state), 409 if it is this Timeline's and isn't
        open, else 422.
        """
        try:
            call = sim.conversation(conversation_id)
        except UnknownConversation:
            return HTTPException(422, f"unknown conversation {conversation_id}")
        if call.timeline_id != timeline_id:
            return HTTPException(422, f"conversation {conversation_id} is not in timeline {timeline_id}")
        if call.status != "open":
            return HTTPException(409, f"conversation {conversation_id} is {call.status}")
        return HTTPException(
            422,
            f"this Action was not offered in conversation {conversation_id}: only a Proposal offered there, "
            "exactly as offered and with its current offer_id, can be confirmed",
        )

    def redeem(
        sim: Engine, timeline_id: str, conversation_id: str, offer_id: str | None, offer: Offer | None,
        params: dict[str, Any], input_text: str | None = None, spoken: SpokenOutcome | None = None,
        activation: int | None = None,
    ) -> Accepted | Rejected:
        """Submit an offered Proposal with `params` as sent: the one path from a call into the engine, for a
        confirmed card and an implicit commitment alike. Raises NotOffered unless `offer` (the submit as read) is
        offered in the call as `offer_id`, and the engine refuses it if a newer line has joined the call since."""

        with offers.reserve(conversation_id, timeline_id, offer_id, offer) as reservation:
            assert offer is not None  # reserve refuses a missing offer
            result = sim.submit(
                timeline_id, offer.type, params, input_text, offer.actor, conversation_id,
                reservation.generation, spoken, on_recorded=reservation.commit, activation=activation,
            )

        if isinstance(result, Accepted) and result.ended:
            # The ending Turn closed the Timeline's call.
            offers.retire_timeline(timeline_id)
        return result

    @app.post("/timelines/{timeline_id}/actions")
    def submit(timeline_id: str, body: SubmitAction, request: Request) -> Accepted | Rejected:
        """Submit an Action. With `conversation_id`, it must exactly match a Proposal offered in that call
        (type, params after validation, actor) and name its `offer_id`, or it's a 422 and nothing is recorded;
        an offer being redeemed or already redeemed returns 409. An offer made before a newer line
        was said in the call is out of date (422, nothing recorded).
        A Character's Action needs a `conversation_id`."""
        sim = engine(request, timeline_id=timeline_id)
        if body.offer_id is not None and body.conversation_id is None:
            raise HTTPException(422, "offer_id confirms a Proposal from a call: it needs that conversation_id")
        try:
            if body.conversation_id is None:
                result = sim.submit(timeline_id, body.type, body.params, body.input_text, body.actor)
            else:
                offer = normalised(sim.scenario, body.type, body.params, body.actor)
                try:
                    result = redeem(
                        sim, timeline_id, body.conversation_id, body.offer_id, offer, body.params, body.input_text
                    )
                except NotOffered:
                    raise refuse_unoffered(sim, timeline_id, body.conversation_id) from None
        except OfferConflict as err:
            raise HTTPException(409, str(err)) from err
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err
        except UnknownConversation as err:
            raise HTTPException(422, f"unknown conversation {body.conversation_id}") from err
        except (ConversationMismatch, ConversationChanged) as err:
            raise HTTPException(422, str(err)) from err
        except (TimelineEnded, ConversationClosed, AgreementSettled) as err:
            raise HTTPException(409, str(err)) from err
        if isinstance(result, Accepted) and result.ended:
            # The ending Turn closed the Timeline's call.
            offers.retire_timeline(timeline_id)
        return result

    @app.post("/timelines/{timeline_id}/translate")
    def translate(
        timeline_id: str, body: TranslateRequest, request: Request
    ) -> ProposalResult | CannotMapResult:
        """Propose an Action for free text. Nothing is submitted or recorded."""
        try:
            result = Translator(metered_llm(request)).translate(engine(request, timeline_id=timeline_id), timeline_id, body.text)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err
        except ProviderUnavailable as err:
            raise HTTPException(
                503, f"Natural-language actions are unavailable: {err}. Suggested actions still work."
            ) from err
        if isinstance(result, Proposal):
            return ProposalResult(type=result.type, params=result.params, paraphrase=result.paraphrase)
        return CannotMapResult(message=result.message)

    @app.get("/timelines/{timeline_id}/suggestions")
    def suggestions(timeline_id: str, request: Request) -> list[SuggestedAction]:
        try:
            return engine(request, timeline_id=timeline_id).suggested_actions(timeline_id)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err

    @app.get("/timelines/{timeline_id}/history")
    def history(timeline_id: str, request: Request) -> History:
        try:
            return engine(request, timeline_id=timeline_id).history(timeline_id)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err

    @app.get("/timelines/{timeline_id}/score")
    def score(timeline_id: str, request: Request) -> Score:
        """The Score by Objective, each line with its evidence Events. Provisional while the Timeline is active."""
        try:
            return engine(request, timeline_id=timeline_id).score(timeline_id)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err

    @app.get("/characters")
    def list_characters(request: Request, scenario: str | None = None) -> list[CharacterSummary]:
        """The Scenario's Characters the Participant can call."""
        return [CharacterSummary(uid=c.entity, name=c.name) for c in named_engine(request, scenario).scenario.characters]

    @app.post("/timelines/{timeline_id}/conversations", status_code=201)
    def open_conversation(timeline_id: str, body: OpenConversation, request: Request) -> ConversationView:
        """The Participant opens a Conversation with a Character. Talking takes no Turn and changes nothing."""
        try:
            return engine(request, timeline_id=timeline_id).open_conversation(timeline_id, body.character)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err
        except UnknownCharacter as err:
            raise HTTPException(422, str(err)) from err
        except (TimelineEnded, ConversationOpen) as err:
            raise HTTPException(409, str(err)) from err

    @app.get("/timelines/{timeline_id}/conversation")
    def current_conversation(timeline_id: str, request: Request) -> ConversationView | None:
        """The Timeline's open or ringing Conversation, or null. Refetch it after every Turn: a Character may ring."""
        try:
            return engine(request, timeline_id=timeline_id).current_conversation(timeline_id)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err

    @app.get("/timelines/{timeline_id}/calls")
    def calls(timeline_id: str, request: Request) -> Calls:
        """The light view's calls in one read: `current` (the open call, else the first ringing in priority order,
        or null), `waiting` (the other ringing callers, in priority order), `held` (the calls on hold), each queued
        caller with its `conversation_id`, `since_turn` and `impatience`, and `reachable` (every Character, with
        `available` false while a call is open, while that Character has a call ringing or held, or once the
        Timeline has ended)."""
        try:
            return engine(request, timeline_id=timeline_id).calls(timeline_id)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err

    @app.get("/conversations/{conversation_id}")
    def conversation(conversation_id: str, request: Request) -> ConversationView:
        """One Conversation by id, as it stands in its own Timeline, unclipped.

        A call a Branch inherits must be read through the Branch's lineage (its Timeline's Conversations),
        which clips it to the fork. By id it shows the parent's full call.
        """
        try:
            return engine(request, conversation_id=conversation_id).conversation(conversation_id)
        except UnknownConversation as err:
            raise HTTPException(404, f"unknown conversation {conversation_id}") from err

    @app.post("/conversations/{conversation_id}/answer")
    def answer_conversation(conversation_id: str, request: Request) -> ConversationView:
        """The Participant picks up a ringing call, any one in the call queue. A call open at the time goes on hold
        in the same write (it stays in the queue, its offers kept but not confirmable until it is resumed). 409 if it
        isn't ringing or its Timeline has ended."""
        try:
            return engine(request, conversation_id=conversation_id).answer_conversation(conversation_id)
        except UnknownConversation as err:
            raise HTTPException(404, f"unknown conversation {conversation_id}") from err
        except (ConversationNotRinging, TimelineEnded) as err:
            raise HTTPException(409, str(err)) from err

    @app.post("/conversations/{conversation_id}/hold")
    def hold_conversation(conversation_id: str, request: Request) -> ConversationView:
        """Put the open call on hold. It takes no lines, and its offers stay but can't be confirmed (409), until it is
        resumed. 409 if it isn't open or its Timeline has ended."""
        try:
            return engine(request, conversation_id=conversation_id).hold_conversation(conversation_id)
        except UnknownConversation as err:
            raise HTTPException(404, f"unknown conversation {conversation_id}") from err
        except (ConversationClosed, TimelineEnded) as err:
            raise HTTPException(409, str(err)) from err

    @app.post("/conversations/{conversation_id}/resume")
    def resume_conversation(conversation_id: str, request: Request) -> ConversationView:
        """Take a call off hold; a call open at the time goes on hold in its place, in the same write. The held
        call's offers stand again, each still redeemable once. 409 if it isn't on hold or its Timeline has ended."""
        try:
            return engine(request, conversation_id=conversation_id).resume_conversation(conversation_id)
        except UnknownConversation as err:
            raise HTTPException(404, f"unknown conversation {conversation_id}") from err
        except (ConversationNotHeld, TimelineEnded) as err:
            raise HTTPException(409, str(err)) from err

    @app.post("/conversations/{conversation_id}/decline")
    def decline_conversation(conversation_id: str, request: Request) -> ConversationView:
        """The Participant refuses a ringing call. The declined call stays recorded. 409 as for answering."""
        sim = engine(request, conversation_id=conversation_id)
        try:
            declined = sim.decline_conversation(conversation_id)
        except UnknownConversation as err:
            raise HTTPException(404, f"unknown conversation {conversation_id}") from err
        except (ConversationNotRinging, TimelineEnded) as err:
            # Not declined: a call answered since (from another view) keeps its offers. Only a call that has ended
            # loses them.
            if _ended(sim, conversation_id):
                offers.retire(conversation_id)
            raise HTTPException(409, str(err)) from err
        except BaseException:
            # The decline may have committed before something after it failed: retire only if the call has ended.
            if _ended(sim, conversation_id):
                offers.retire(conversation_id)
            raise
        # No offer outlives the call.
        offers.retire(conversation_id)
        return declined

    def _ended(sim: Engine, conversation_id: str) -> bool:
        try:
            return sim.conversation(conversation_id).status == "closed"
        except Exception:
            return False

    def card(proposal: CharacterProposal | None, offer_id: str | None) -> ConversationProposal | None:
        if proposal is None or offer_id is None:
            return None
        return ConversationProposal(
            type=proposal.type, params=proposal.params, actor=proposal.actor, paraphrase=proposal.paraphrase,
            offer_id=offer_id,
        )

    def finish(
        sim: Engine, conversation_id: str, timeline_id: str, reply: Reply, commitment: CommitmentResult | None = None
    ) -> SayResult:
        """Answer an exchange saved as the Character said it: its offers replace the call's earlier ones, unless a
        later exchange has published already or the call has closed since (then it was never offered)."""
        proposal, offer_id = reply.proposal, None
        if reply.ended:
            offers.retire(conversation_id)
        else:
            made = [Offer(proposal.type, proposal.params, proposal.actor)] if proposal else []
            ids = publish(sim, conversation_id, timeline_id, made, reply.generation)
            if ids is None:
                proposal = None
            elif proposal:
                [offer_id] = ids
        return SayResult(
            reply=reply.text, proposal=card(proposal, offer_id), ended=reply.ended, close_reason=reply.close_reason,
            commitment=commitment,
        )

    def say_implicit(request: Request, service: CharacterService, conversation_id: str, text: str) -> SayResult:
        """Judge a validated candidate against the latest line in context, then submit it only if committed.

        An unresolved candidate is discarded and the Character asks for the missing detail. No lock is
        held across either LLM call. The same offer and activation checks guard the commit as for a card.
        """
        store: GraphStore = request.app.state.store

        def snapshot_job(tx: Transaction) -> tuple[str | None, ConversationView, list[str]]:
            name = run_scenario(tx, CONVERSATION_RUN, conversation_id)
            return name, conversations.read(tx, conversation_id), offers.offer_ids(conversation_id)

        scenario_name, snapshot, offer_ids = store.run(snapshot_job)
        sim = stored_engine(request, scenario_name)
        timeline_id = snapshot.timeline_id
        draft = service.draft(sim, snapshot, text, implicit=True)
        proposal = draft.proposal
        if proposal is None:
            return finish(sim, conversation_id, timeline_id, save_exchange(sim, draft))

        offer = Offer(proposal.type, proposal.params, proposal.actor)
        what = {"type": offer.type, "params": offer.params, "actor": offer.actor, "paraphrase": proposal.paraphrase}
        offer_terms = commitments.terms(sim, timeline_id, offer)
        action = sim.describe_action(timeline_id, offer.type, offer.params, offer.actor)
        try:
            judgement = commitments.judge(
                metered_judge(request), offer, offer_terms, action, draft.line, snapshot.transcript, draft.briefing,
            )
        except (ProviderUnavailable, RateLimited):
            judgement = None
        verdict = CommitmentResult(
            verdict=judgement.verdict if judgement else "unjudged",
            reason=judgement.reason if judgement else "",
            **what,
        )
        names = sim.spoken_names(timeline_id)
        if judgement is None or judgement.verdict != commitments.COMMITTED:
            line = draft.text
            if judgement is None:
                line = commitments.UNJUDGED_LINE
            elif judgement.verdict == commitments.UNSURE:
                line = wording.say_names(
                    names, judgement.clarification or "I’m missing a detail there. Can you be more specific?"
                )
            unresolved = replace(draft, text=line, proposal=None)
            return finish(sim, conversation_id, timeline_id, save_exchange(sim, unresolved), verdict)

        said = wording.say_names(
            names, sim.describe_action(timeline_id, offer.type, offer.params, offer.actor, speaker=draft.character)
        )
        participant = TranscriptLine(PARTICIPANT, draft.line)
        # A stale exchange cannot replace the card a call still offers after it was held and resumed.
        ids = sim.while_open(
            conversation_id,
            lambda: offers.publish(conversation_id, timeline_id, [offer], draft.after, observed_ids=offer_ids),
            draft.after,
            when=lambda now: now.activation == snapshot.activation,
        )
        if not ids:
            raise ConversationChanged(f"conversation {conversation_id} changed while this exchange was in progress")
        offer_id = ids[0]
        spoken = SpokenOutcome(
            (participant,), draft.character, commitments.done(offer, said),
            lambda reasons: wording.say_names(names, commitments.refused(reasons)),
        )
        # Redeem only in this activation. If the Turn records nothing, restore the card we replaced.
        try:
            result = redeem(
                sim, timeline_id, conversation_id, offer_id, offer, offer.params, spoken=spoken,
                activation=snapshot.activation,
            )
        except BaseException:
            offers.restore(conversation_id, [offer_id])
            raise
        if isinstance(result, Rejected):
            line, reasons = wording.say_names(names, commitments.refused(result.reasons)), result.reasons
        else:
            line, reasons = spoken.accepted, None
        # The light view's sentence, where "you" is the Participant and a Character is named.
        light = sim.describe_action(timeline_id, offer.type, offer.params, offer.actor)
        performer = conversations.character(sim.scenario, draft.character).name
        ended = isinstance(result, Accepted) and result.ended
        return SayResult(
            reply=line, proposal=None, ended=ended, close_reason=TIMELINE_ENDED if ended else None,
            commitment=verdict.model_copy(
                update={
                    "result": result,
                    "sentence": wording.say_names(names, commitments.sentence(offer, light, performer, reasons)),
                }
            ),
        )

    @app.post("/conversations/{conversation_id}/say")
    def say(conversation_id: str, body: SayRequest, request: Request) -> SayResult:
        """Say one line to the Character and get its reply. Both join the Transcript.

        `proposal` is an agreement for the Participant to confirm by submitting it with this
        `conversation_id`; it is not recorded until then. `ended` and `close_reason` say whether the
        call closed with this exchange: the Character ended it, it reached its exchange cap, or (implicit mode) the
        Turn it committed ended the Timeline. A 409 means the call has closed, or another exchange got in first.

        With `commit: "implicit"`, the judge reads the latest line in context against the proposed Action.
        `commitment` reports the verdict. The server submits a clear decision immediately and `reply` states
        what happened. When a detail is missing, the reply asks for it. `reply` is the line saved to the Transcript.
        """
        service = CharacterService(metered_llm(request))
        try:
            if body.commit == "implicit":
                return say_implicit(request, service, conversation_id, body.text)
            sim = engine(request, conversation_id=conversation_id)
            reply = service.say(sim, conversation_id, body.text)
            timeline_id = sim.conversation(conversation_id).timeline_id
        except UnknownConversation as err:
            raise HTTPException(404, f"unknown conversation {conversation_id}") from err
        except OfferConflict as err:
            raise HTTPException(409, str(err)) from err
        except NotOffered as err:
            raise HTTPException(409, f"conversation {conversation_id} changed while this exchange was in progress") from err
        except (ConversationClosed, ConversationChanged, UnknownCharacter, TimelineEnded) as err:
            raise HTTPException(409, str(err)) from err
        except ProviderUnavailable as err:
            raise HTTPException(
                503, f"Conversations are unavailable: {err}. Suggested actions still work."
            ) from err
        return finish(sim, conversation_id, timeline_id, reply)

    def offering_unsettled(view: ConversationView, generation: int) -> bool:
        """The scripted exchange saved at `generation` is still the call's last, and its agreement still unsettled."""
        return len(view.transcript) == generation and view.transcript[-1].agreement == "offered"

    def reoffer(sim: Engine, call: ConversationView) -> ScriptedResult | None:
        """The call's last scripted agreement offered again, if it was never carried out (`scripted.pending_offer`):
        the call went on hold between its exchange and the confirmation, or the confirmation was lost. Its offer is
        published on the graph writer only while the call is open, its Transcript unchanged and its line still
        offered, and never while a confirmation of it is in flight (OfferConflict). It is the same offer, with the same
        id, as the exchange's own publication if that landed (one offer per scripted exchange), and the Turn checks the
        line is still unsettled, so the agreement is redeemed at most once. Decided from `call`, the snapshot read for
        this request."""
        conversation_id = call.id
        step = pending_offer(sim.scenario, call)
        if step is None or step.proposal is None or step.actor is None:
            return None
        offer = normalised(sim.scenario, step.proposal.type, step.proposal.params, step.actor)
        if offer is None:
            return None
        ids = sim.while_open(
            conversation_id,
            lambda: offers.publish(
                conversation_id, call.timeline_id, [offer], step.generation, observed_ids=[], same_exchange=True
            ),
            step.generation,
            when=lambda now: offering_unsettled(now, step.generation),
        )
        if not ids:
            return None
        return ScriptedResult(
            participant=step.participant, reply=step.reply,
            proposal=ConversationProposal(
                type=offer.type, params=offer.params, actor=offer.actor, paraphrase=step.proposal.paraphrase,
                offer_id=ids[0],
            ),
            ended=False, close_reason=None, remaining=step.remaining, repeated=True,
        )

    @app.post("/conversations/{conversation_id}/scripted/next")
    def scripted_next(conversation_id: str, request: Request) -> ScriptedResult:
        """Scripted mode: play the Character's next scripted exchange into the Transcript. Never calls the LLM.

        Like `say`, it replaces the call's earlier offers with the agreement the script reaches here (if any),
        which is confirmed as an ordinary, fully validated Action. 409 if the call isn't open, the script is
        played in full, a line the script didn't write is in the Transcript, the next exchange's lines no longer fit the world
        (the detail says why; nothing is played), or another line got in first; 422 if the Character has no script.
        A 409's body also has a `code` saying which (`SCRIPTED_STOP_CODES`): switch on it, never on the detail.
        """
        sim = engine(request, conversation_id=conversation_id)
        try:
            # One snapshot decides whether to offer the last agreement again or to play on: the exchange is saved only
            # if the Transcript is still exactly as read, so a concurrent Next can't make this one skip an agreement.
            call = sim.conversation(conversation_id)
            if pending_offer(sim.scenario, call) is not None:
                again = reoffer(sim, call)
                if again is None:
                    raise ConversationChanged(f"conversation {conversation_id} changed while this step was in progress")
                return again
            step = play_next(sim, conversation_id, track_agreement=True, snapshot=call)
        except UnknownConversation as err:
            raise HTTPException(404, f"unknown conversation {conversation_id}") from err
        except (ConversationClosed, ConversationChanged, ScriptExhausted, ScriptDiverged, ScriptOutdated) as err:
            code = next(code for kind, code in SCRIPTED_STOP_CODES if isinstance(err, kind))
            raise CodedHTTPError(409, str(err), code) from err
        except NoScript as err:
            raise HTTPException(422, str(err)) from err
        except OfferConflict as err:
            raise HTTPException(409, str(err)) from err
        offer = (
            normalised(sim.scenario, step.proposal.type, step.proposal.params, step.actor)
            if step.proposal and step.actor
            else None
        )
        # As for `say`: an offer that lands after a later exchange's, or after the call closed, was never made. A
        # scripted agreement's offer is also made only while its line is still unsettled (a re-offer may have carried
        # it out first), and shares one id with any re-offer of the same exchange.
        made = [offer] if offer else []
        ids = sim.while_open(
            conversation_id,
            lambda: offers.publish(conversation_id, call.timeline_id, made, step.generation, same_exchange=True),
            step.generation,
            when=(lambda now: offering_unsettled(now, step.generation)) if offer else None,
        )
        offer_id = ids[0] if ids else None
        settled = False
        if offer and offer_id is None:
            # Not offered by this request: carried out already through a re-offer, or the call moved on.
            last = sim.conversation(conversation_id).transcript
            settled = len(last) >= step.generation and last[step.generation - 1].agreement == "agreed"
        proposal = ConversationProposal(
            type=offer.type, params=offer.params, actor=offer.actor, paraphrase=step.proposal.paraphrase,
            offer_id=offer_id,
        ) if offer and offer_id and step.proposal else None
        return ScriptedResult(
            participant=step.participant,
            reply=step.reply,
            proposal=proposal,
            ended=False,
            close_reason=None,
            remaining=step.remaining,
            agreement_not_offered=step.proposal is not None and proposal is None and not settled,
        )

    @app.post("/conversations/{conversation_id}/close")
    def close_conversation(conversation_id: str, request: Request) -> ConversationView:
        """The Participant hangs up an open call, or one on hold. The call's offered Proposals go with it, and none
        can be offered after."""
        try:
            return engine(request, conversation_id=conversation_id).close_conversation(conversation_id, HUNG_UP)
        except UnknownConversation as err:
            raise HTTPException(404, f"unknown conversation {conversation_id}") from err
        except ConversationClosed as err:
            # It isn't open: still ringing, or closed by a route that retired it already.
            raise HTTPException(409, str(err)) from err
        finally:
            # Whatever happened after the close committed, no offer outlives the call.
            offers.retire(conversation_id)

    @app.get("/events/{event_id}/explain")
    def explain(event_id: str, request: Request) -> Explanation:
        try:
            return engine(request).explain(event_id)
        except UnknownEvent as err:
            raise HTTPException(404, f"unknown event {event_id}") from err

    return app


def app() -> FastAPI:
    """Factory for `uvicorn --factory`, configured by CONSEQUENCE_STORE, CONSEQUENCE_FRONTEND_ORIGIN, the usage
    limits (see `limits.LimitSettings`) and CONSEQUENCE_SCRIBE_MAX_SESSION_SECONDS. Unset limits are unlimited."""
    return create_app(
        os.environ.get("CONSEQUENCE_STORE", DEFAULT_STORE),
        os.environ.get("CONSEQUENCE_FRONTEND_ORIGIN", DEFAULT_FRONTEND_ORIGIN),
        speech=ElevenLabsSpeechProvider(
            max_session_seconds=env_count(os.environ, "CONSEQUENCE_SCRIBE_MAX_SESSION_SECONDS")
        ),
        limits=UsageLimits(LimitSettings.from_env()),
    )
