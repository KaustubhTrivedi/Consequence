"""The engine's public interface: domain-independent simulation over Relate.

`Engine` runs each operation in its own store transaction and delegates the work to a module per
responsibility: `world` (the entity subgraph and its reader), `timelines` (Runs, status, lineage), `branching`
(forks), `actors` (who may perform which Action), `turn` and `recorder` (submitting and recording
Turns and Rejected Actions), `history` (reading it back),
`scoring` and `comparison`, and `conversations` (talking with Characters, which never touches world state).
The results and errors live in `results` and are re-exported here.
"""

import logging
from collections.abc import Callable
from typing import Any, TypeVar

from consequence import (
    actors,
    branching,
    comparison,
    conversations,
    recorder,
    scoring,
    timelines,
    turn,
    wording,
    world,
)
from consequence.conversations import CHARACTER_ENDED, DECLINED, EXCHANGE_CAP, HUNG_UP, SYSTEM, TIMELINE_ENDED, WITHDRAWN
from consequence.graph_store import GraphStore, Transaction
from consequence.history import explain_event, read_history
from consequence.results import (
    AgreementSettled,
    Calls,
    Accepted,
    ActionRecord,
    AppliedChange,
    BranchCreated,
    CascadeEvent,
    CascadeLimitExceeded,
    ChanceOutcome,
    CharacterRef,
    Comparison,
    ConversationChanged,
    ConversationClosed,
    ConversationMismatch,
    ConversationNotHeld,
    ConversationNotRinging,
    ConversationOpen,
    ConversationView,
    DivergingEvent,
    EntityDifference,
    EntityView,
    Explanation,
    History,
    IncomparableTimelines,
    InvalidForkPoint,
    PropertyDifference,
    Rejected,
    RejectedRecord,
    RelationshipDifference,
    RelationshipView,
    RunStarted,
    RunView,
    Score,
    ScoreDelta,
    ScoreDifference,
    ScoreLine,
    TimelineEnded,
    TimelineNode,
    TimelineStatus,
    TranscriptLine,
    TurnRecord,
    UnknownCharacter,
    UnknownConversation,
    UnknownEvent,
    UnknownRun,
    UnknownTimeline,
    WaitingCharacter,
    WorldView,
)
from consequence.scenario import PARTICIPANT, Scenario, SuggestedAction, WorldReader
from consequence.schema import ensure_schema

T = TypeVar("T")
log = logging.getLogger(__name__)


class ExchangeRefused(Exception):
    """A guard found that an exchange's lines no longer fit the world, so they were not saved."""


__all__ = [
    "AgreementSettled",
    "Calls",
    "CharacterAvailability",
    "CHARACTER_ENDED",
    "DECLINED",
    "DEFAULT_CASCADE_LIMIT",
    "EXCHANGE_CAP",
    "HUNG_UP",
    "SYSTEM",
    "TIMELINE_ENDED",
    "WITHDRAWN",
    "Accepted",
    "ActionRecord",
    "AppliedChange",
    "BranchCreated",
    "CascadeEvent",
    "CascadeLimitExceeded",
    "ChanceOutcome",
    "Comparison",
    "ConversationChanged",
    "ConversationClosed",
    "ConversationMismatch",
    "ConversationNotHeld",
    "ConversationNotRinging",
    "ConversationOpen",
    "CharacterRef",
    "ConversationView",
    "DivergingEvent",
    "ExchangeRefused",
    "Engine",
    "EntityDifference",
    "EntityView",
    "Explanation",
    "History",
    "IncomparableTimelines",
    "InvalidForkPoint",
    "PropertyDifference",
    "Rejected",
    "RejectedRecord",
    "RelationshipDifference",
    "RelationshipView",
    "RunStarted",
    "RunView",
    "Score",
    "ScoreDelta",
    "ScoreDifference",
    "ScoreLine",
    "TimelineEnded",
    "TimelineNode",
    "TimelineStatus",
    "TranscriptLine",
    "TurnRecord",
    "UnknownCharacter",
    "UnknownConversation",
    "UnknownEvent",
    "UnknownRun",
    "UnknownTimeline",
    "WaitingCharacter",
    "WorldView",
]

DEFAULT_CASCADE_LIMIT = 50


class Engine:
    def __init__(
        self, store: GraphStore, scenario: Scenario, cascade_limit: int = DEFAULT_CASCADE_LIMIT
    ) -> None:
        actors.check_registration(scenario)
        self._store = store
        self._scenario = scenario
        self._cascade_limit = cascade_limit
        store.run(ensure_schema)

    @property
    def scenario(self) -> Scenario:
        return self._scenario

    def start_run(self, seed: int) -> RunStarted:
        initial = self._scenario.build_world()

        def create(tx: Transaction) -> RunStarted:
            run_id, timeline_id = timelines.create_run(tx, self._scenario.name, seed, self._scenario.turn_cap)
            world.create_world(tx, timeline_id, initial.entities, initial.relationships)
            return RunStarted(run_id, timeline_id)

        started = self._store.run(create)
        self._update_calls(started.timeline_id)
        return started

    def world_view(self, timeline_id: str) -> WorldView:
        return self._store.run(lambda tx: world.read_world(tx, timeline_id))

    def timeline_status(self, timeline_id: str) -> TimelineStatus:
        """Whether the Timeline is still running, the simulated time, and how many Turns are left."""
        scenario = self._scenario
        return self._store.run(
            lambda tx: timelines.timeline_status(tx, timeline_id, scenario.clock_step, scenario.display_title)
        )

    def run_view(self, run_id: str) -> RunView:
        """The Run's Timeline tree: each Timeline with its parent, fork Turn and status."""
        return self._store.run(lambda tx: timelines.run_view(tx, run_id))

    def fork(self, timeline_id: str, at_turn: int) -> BranchCreated:
        """Branch `timeline_id` as it stood after Turn `at_turn` (0 is the initial world).

        The Branch gets a copy of the world at that point (ADR-0003) and shares the history up to it.
        The parent is untouched. The Branch inherits, as history, the parent's Conversations that opened
        before the fork Turn, clipped to how they stood at the fork; then, as at any Turn 0, a Character's
        opening trigger may ring in the Branch, including a call the parent rang after the fork Turn.
        """
        branch = self._store.run(lambda tx: branching.fork(tx, timeline_id, at_turn))
        self._update_calls(branch.timeline_id)
        return branch

    def suggested_actions(self, timeline_id: str) -> list[SuggestedAction]:
        return self._store.run(lambda tx: turn.suggested_actions(tx, self._scenario, timeline_id))

    def history(self, timeline_id: str) -> History:
        """Every Turn in order with its Action and Cascade, and the Rejected Actions between them.

        A Branch's history starts with the Turns it shares with its ancestors, up to the fork point.
        """
        return self._store.run(lambda tx: read_history(tx, timeline_id))

    def score(self, timeline_id: str) -> Score:
        """Evaluate the Scenario's Objectives over the Timeline's world and full history (Branches included).

        While the Timeline is active the Score is provisional and nothing is stored. Once it has
        ended, its Score was stored as ScoreLine nodes evidenced by Events in the ending Turn's
        transaction, and this returns the stored Score.
        """
        return self._store.run(lambda tx: scoring.score(tx, self._scenario, timeline_id))

    def compare(self, a: str, b: str) -> Comparison:
        """Compare Timeline `b` with Timeline `a` of the same Run: Score difference first, then the graph.

        The shared Turn is the last Turn both Timelines have through their FORKED_FROM lineage.
        Entities are matched by uid. A diverging Event is one after the shared Turn, in either
        Timeline, that AFFECTED an entity whose final properties or relationships differ.
        Scores may be provisional; the result says so.
        """
        run_id, shared = self._store.run(lambda tx: comparison.common_ground(tx, a, b))
        return comparison.compare(
            a, b, run_id, shared,
            scores=(self.score(a), self.score(b)),
            worlds=(self.world_view(a), self.world_view(b)),
            histories=(self.history(a), self.history(b)),
        )

    def explain(self, event_id: str) -> Explanation:
        """The causal chain from `event_id` back to the Action that started it, ordered root first."""
        return self._store.run(lambda tx: explain_event(tx, event_id))

    def submit(
        self,
        timeline_id: str,
        action_type: str,
        params: dict[str, Any],
        input_text: str | None = None,
        actor: str = PARTICIPANT,
        conversation_id: str | None = None,
        agreed_at: int | None = None,
        spoken: conversations.SpokenOutcome | None = None,
        *,
        on_recorded: Callable[[], None] | None = None,
        activation: int | None = None,
    ) -> Accepted | Rejected:
        """Run one Turn: actor check, schema check, preconditions, effect, then Rules breadth-first until
        the Cascade is done.

        `actor` is who performs the Action: the Participant, or a Character's entity uid. The Participant
        may submit only Participant Action types, and a Character only the types it is allowed; the
        check runs before any other validation. Preconditions, the effect and Rules see it as `world.actor`.

        `conversation_id` names the Conversation the Action was agreed in. A Character acts only through an
        open Conversation with it. A Conversation must be open and held in this Timeline, the actor must be
        the Participant or its Character, and the type one the Scenario knows. Otherwise the submit raises
        UnknownConversation, ConversationClosed or ConversationMismatch and nothing is recorded. The Action,
        accepted or rejected, links to it with AGREED_IN, and a rejection's reasons are added to its
        Transcript as a system note, so the Character hears why. Within a call, the Character's
        `agreement_limits` are checked after the schema and before preconditions: each Character agrees only what is
        theirs to agree, and a limit refusal is a Rejected Action like any other. `agreed_at` is the Transcript length when
        the agreement was offered: if a line has joined the Transcript since, the agreement is out of date and
        the submit raises ConversationChanged, recording nothing. It is checked in the Turn's transaction, so
        no line can slip in between the check and the Turn.

        `spoken` (with `conversation_id` and `agreed_at`) saves the exchange that agreed it with the Turn: its lines
        and the Character's acknowledgment in the Turn's own transaction, before an ending Turn closes the call; or,
        refused, its lines, the refusal note and the refusal said aloud with the record.

        The Turn runs in one transaction, so a failure persists nothing. An actor, schema, agreement limit or
        precondition failure is a Rejected Action, recorded in a separate write that follows the rollback at once, with
        nothing committed in between. Anything else that raises
        (an effect, a Rule, the Cascade limit) is an engine fault and propagates unrecorded.

        Each accepted Turn advances the clock: the engine appends a clock Event to the Cascade,
        which time-based Rules react to. Afterwards the End Condition and the turn cap are checked,
        and a Timeline that has ended raises TimelineEnded for every later submit. The ending Turn closes
        the Timeline's open or ringing call in its own transaction.

        Once an accepted Turn has committed, the Timeline's calls follow it in their own small
        transaction: a Character's opening trigger may ring. Likewise after a call ends by any route
        (decline, hang-up, a Character ending it, the exchange cap): the next ready Character rings, in the
        Scenario's order, with no Turn. An ended Timeline rings nothing.

        `on_recorded` runs after an accepted or rejected Action commits, before follow-up call updates.

        `activation` (with `conversation_id`) is the call's activation the agreement was made in: if the call has been
        put on hold and picked up again since, the submit raises ConversationChanged and records nothing.
        """
        def attempt(tx: Transaction) -> Accepted:
            return turn.run_turn(
                tx, self._scenario, self._cascade_limit, timeline_id, action_type, params, input_text, actor,
                conversation_id, agreed_at, spoken, activation,
            )

        def record(tx: Transaction, refused: turn.Refused) -> Rejected:
            # The attempt has rolled back; recording it is a separate write, but in the same writer job, so no
            # exchange or close can commit between the refusal and its record (and its note in the call).
            character = actors.character_entity(self._scenario, actor)
            rejected = recorder.record_rejection(
                tx, timeline_id, action_type, refused.params or params, input_text, refused.reasons, actor,
                character, conversation_id,
            )
            if conversation_id is not None:
                if spoken is None:
                    # A confirmed card's scripted offering line reads as not agreed, with the reasons (aa8.18).
                    conversations.settle_offer(tx, conversation_id, agreed_at, refused.reasons)
                conversations.save_refused(
                    tx, self._scenario, conversation_id, action_type, actor, refused.reasons, spoken
                )
            return rejected

        result = self._store.run_or_else(attempt, turn.Refused, record)
        # A later call update can fail after the Action has already been recorded.
        if on_recorded is not None:
            on_recorded()
        if isinstance(result, Accepted):
            self._update_calls(timeline_id)
        return result

    def dry_run(
        self,
        timeline_id: str,
        action_type: str,
        params: dict[str, Any],
        actor: str = PARTICIPANT,
        conversation_id: str | None = None,
    ) -> list[str]:
        """The reasons a submit of this Action would be refused right now, or [] if it would pass validation.

        The same actor, schema, call scope, agreement limit and precondition checks as `submit`, in the same order
        (one shared function), but read-only: no Turn runs, nothing is recorded (no Rejected Action, no note in the
        call) and the world is untouched. It is advice, not a reservation: the world can change before a real
        submit, which validates again. Effects and Rules are not run. Raises what a submit's provenance check
        would (UnknownTimeline, TimelineEnded, UnknownConversation, ConversationClosed, ConversationMismatch).
        """
        return self._store.run(
            lambda tx: turn.dry_run(tx, self._scenario, timeline_id, actor, action_type, params, conversation_id)
        )

    # Conversations (ADR-0004). Each operation is its own small transaction outside any Turn: talking
    # takes no Turn and never changes world state.

    def _update_calls(self, timeline_id: str) -> None:
        """Ring whoever is ready, after something that has already committed (a Turn, a close, a decline).

        A failure here (a Scenario's trigger raising) must not undo or fail that commit: it is logged, and
        the next Turn or call end checks the triggers again.
        """
        try:
            self._store.run(lambda tx: conversations.update_calls(tx, self._scenario, timeline_id))
        except Exception:
            log.exception("checking the opening triggers of timeline %s failed", timeline_id)

    def calls(self, timeline_id: str) -> Calls:
        """The Timeline's current call, the callers ringing behind it, the calls on hold and every Character with
        whether they can be called, all from one read. Raises UnknownTimeline."""
        return self._store.run(lambda tx: conversations.calls(tx, self._scenario, timeline_id))

    def waiting(self, timeline_id: str) -> list[WaitingCharacter]:
        """The callers ringing behind the current call, in the Scenario's priority order, each with its opening
        reason, call id and impatience. Raises UnknownTimeline."""
        return self._store.run(lambda tx: conversations.waiting(tx, self._scenario, timeline_id))

    def held(self, timeline_id: str) -> list[WaitingCharacter]:
        """The calls on hold, the longest held first. Raises UnknownTimeline."""
        return self._store.run(lambda tx: conversations.held(tx, self._scenario, timeline_id))

    def reachable(self, timeline_id: str) -> list[CharacterRef]:
        """The Characters the Participant may call now: while no call is open, each one with no call ringing or
        on hold; none while a call is open or once the Timeline has ended. Raises UnknownTimeline."""
        return self._store.run(lambda tx: conversations.reachable(tx, self._scenario, timeline_id))

    def open_conversation(self, timeline_id: str, character: str) -> ConversationView:
        """The Participant opens a Conversation with the Character speaking for entity `character`.

        Raises UnknownCharacter, TimelineEnded, or ConversationOpen if the Timeline already has a call open or
        this Character already has a call ringing or on hold.
        """
        return self._store.run(lambda tx: conversations.open_conversation(tx, self._scenario, timeline_id, character))

    def conversation(self, conversation_id: str) -> ConversationView:
        """One Conversation by id, as it stands in its own Timeline, unclipped.

        A call a Branch inherits must be read through `conversations(branch_id)`, which clips it to the
        fork. Reading it here by id shows the parent's full call.
        """
        return self._store.run(lambda tx: conversations.read(tx, conversation_id))

    def current_conversation(self, timeline_id: str) -> ConversationView | None:
        """The Timeline's own open Conversation, else its first ringing one in priority order, or None. A held call is
        never current, nor is a Branch's inherited call."""
        return self._store.run(lambda tx: conversations.current(tx, timeline_id))

    def conversations(self, timeline_id: str) -> list[ConversationView]:
        """The Timeline's Conversations, oldest first, including those a Branch inherits: calls opened before
        its fork Turn, each as it stood at the fork."""
        return self._store.run(lambda tx: conversations.in_lineage(tx, timeline_id))

    def answer_conversation(self, conversation_id: str) -> ConversationView:
        """Pick up a ringing call, any one in the queue: it opens, answered, and a call open at the time goes on hold
        in the same write. Raises ConversationNotRinging otherwise, and TimelineEnded if its Timeline has ended.

        The caller's trigger is asked again in the same write: if its reason has passed (a Turn committed before the
        calls caught up with it), the call is withdrawn and recorded instead, and ConversationNotRinging says so."""
        answered = self._store.run(lambda tx: conversations.answer(tx, self._scenario, conversation_id))
        if answered.status != "open":
            raise ConversationNotRinging(
                f"conversation {conversation_id} was withdrawn: {answered.close_reason or answered.outcome}"
            )
        return answered

    def hold_conversation(self, conversation_id: str) -> ConversationView:
        """Put the open call on hold: it takes no lines, and nothing agreed in it can be confirmed, until it is
        resumed. Raises ConversationClosed unless it is open, and TimelineEnded if its Timeline has ended."""
        return self._store.run(lambda tx: conversations.hold(tx, conversation_id))

    def resume_conversation(self, conversation_id: str) -> ConversationView:
        """Take a call off hold; a call open at the time goes on hold in its place, in the same write. Raises
        ConversationNotHeld unless it is on hold, and TimelineEnded if its Timeline has ended."""
        return self._store.run(lambda tx: conversations.resume(tx, conversation_id))

    def decline_conversation(self, conversation_id: str) -> ConversationView:
        """Refuse a ringing call: it closes, declined, and stays recorded. Raises ConversationNotRinging
        otherwise, and TimelineEnded if its Timeline has ended."""
        declined = self._store.run(lambda tx: conversations.decline(tx, self._scenario, conversation_id))
        self._update_calls(declined.timeline_id)
        return declined

    def append_exchange(
        self,
        conversation_id: str,
        lines: list[TranscriptLine],
        after: int | None = None,
        close: str | None = None,
        guard: Callable[[WorldReader], str | None] | None = None,
        activation: int | None = None,
    ) -> ConversationView:
        """Add an exchange's lines to an open Conversation's Transcript, in one small transaction.

        `after` is the Transcript length the exchange was built on; if it has changed, ConversationChanged.
        With `close`, the call also closes for that reason in the same transaction.
        With `guard`, the lines are saved only if it finds nothing wrong with the Timeline's world as it stands
        in this same writer job (no Turn can land between the check and the save). It returns why the lines no
        longer fit, and then nothing is saved and ExchangeRefused carries the reason.
        With `activation`, the lines are saved only if the call hasn't been put on hold and picked up again since the
        exchange began (ConversationChanged otherwise).
        """

        def append(tx: Transaction) -> ConversationView:
            if guard is not None:
                call = conversations.read(tx, conversation_id)
                if call.status == "open":
                    now = timelines.turn_count(tx, call.timeline_id) * self._scenario.clock_step
                    if why := guard(world.TimelineReader(tx, call.timeline_id, now)):
                        raise ExchangeRefused(why)
            return conversations.append(tx, conversation_id, lines, after, close, self._scenario, activation)

        result = self._store.run(append)
        if close is not None:
            self._update_calls(result.timeline_id)
        return result

    def append_then(
        self, conversation_id: str, lines: list[TranscriptLine], after: int, then: Callable[[], T],
        allowed: tuple[str, dict[str, Any], str] | None = None,
        activation: int | None = None,
    ) -> T:
        """Add lines to an open Conversation's Transcript as `append_exchange` does, then run `then` in the same writer
        job, so nothing commits in between (a publication and its attachment land with the lines they are about).
        `then` must not use the engine or the store, as for `while_open`; if it raises, the lines are not saved.

        With `allowed` (an Action's type, params and actor), the lines are saved only if a dry run of that Action
        (`dry_run`) in this same writer job finds nothing wrong: otherwise ExchangeRefused carries the reasons."""

        def write(tx: Transaction) -> T:
            if allowed is not None:
                action_type, params, actor = allowed
                timeline_id = conversations.read(tx, conversation_id).timeline_id
                if reasons := turn.dry_run(
                    tx, self._scenario, timeline_id, actor, action_type, params, conversation_id
                ):
                    raise ExchangeRefused("; ".join(reasons))
            conversations.append(tx, conversation_id, lines, after, activation=activation)
            return then()

        return self._store.run(write)

    def conversation_and(self, conversation_id: str, then: Callable[[], T]) -> tuple[ConversationView, T]:
        """The Conversation and `then()`, read in one writer job, so `then` sees the state that this snapshot shows.
        `then` must not use the engine or the store. Raises UnknownConversation."""
        return self._store.run(lambda tx: (conversations.read(tx, conversation_id), then()))

    def while_open(
        self, conversation_id: str, then: Callable[[], T], generation: int | None = None,
        when: Callable[[ConversationView], bool] | None = None,
    ) -> T | None:
        """Run `then` on the graph writer if the Conversation is open there, else return None.

        With `generation` (a Transcript length), `then` runs only if the Transcript hasn't grown past it, so
        the caller's exchange is still the newest one saved. Otherwise it returns None.

        With `when`, `then` runs only if it also holds for the call as read in this job.

        It runs in order with every write: whatever committed before (a close by any route, an ending Turn) is
        seen, and nothing commits while it runs. `then` must not use the engine or the store (the writer is
        busy running it), and may take only a lock that no thread ever holds while waiting for the writer.
        Raises UnknownConversation.
        """
        def check(tx: Transaction) -> T | None:
            call = conversations.read(tx, conversation_id)
            if call.status != "open" or (generation is not None and len(call.transcript) > generation):
                return None
            if when is not None and not when(call):
                return None
            return then()

        return self._store.run(check)

    def close_conversation(self, conversation_id: str, reason: str) -> ConversationView:
        """Close an open or held Conversation, recording why. Raises ConversationClosed if it is ringing or closed."""
        closed = self._store.run(lambda tx: conversations.close(tx, self._scenario, conversation_id, reason))
        self._update_calls(closed.timeline_id)
        return closed

    def character_briefing(self, timeline_id: str, character: str) -> str:
        """What the Character knows of the Timeline's world right now, as the Scenario writes it.

        A Character sees only this, never the engine's own view of the world. No briefing: it knows nothing.
        """
        spec = conversations.character(self._scenario, character)

        def read(tx: Transaction) -> str:
            timelines.require_timeline(tx, timeline_id)
            if spec.briefing is None:
                return ""
            now = timelines.turn_count(tx, timeline_id) * self._scenario.clock_step
            return spec.briefing(world.TimelineReader(tx, timeline_id, now), read_history(tx, timeline_id))

        return self._store.run(read)

    def reading(self, timeline_id: str, read: Callable[[WorldReader], T]) -> T:
        """`read` the Timeline's world as it stands, at its current simulated time, outside any Turn (no chance
        draws). Raises UnknownTimeline."""

        def run(tx: Transaction) -> T:
            timelines.require_timeline(tx, timeline_id)
            now = timelines.turn_count(tx, timeline_id) * self._scenario.clock_step
            return read(world.TimelineReader(tx, timeline_id, now))

        return self._store.run(run)

    def spoken_names(self, timeline_id: str) -> dict[str, str]:
        """How each of the Timeline's entities is said aloud, by uid: the Scenario's `spoken_name`, else the entity's
        name. Pass it to `wording.say_names` to keep raw ids out of any line spoken or shown to the Participant.
        Raises UnknownTimeline."""

        def run(tx: Transaction) -> dict[str, str]:
            timelines.require_timeline(tx, timeline_id)
            return conversations.spoken_names_in(tx, self._scenario, timeline_id)

        return self._store.run(run)

    def describe_action(
        self, timeline_id: str, action_type: str, params: dict[str, Any], actor: str, speaker: str | None = None
    ) -> str:
        """The Action in plain words, as the Scenario describes it in the Timeline's world as it stands, or else
        rendered mechanically: a phrase without its subject. `speaker` is the Character saying it (so it can speak of
        itself as "me"), or None for the light view. Raises UnknownTimeline."""
        return self.reading(
            timeline_id, lambda w: wording.describe(self._scenario, w, action_type, params, actor, speaker)
        )
