"""Running one Turn: the actor check, validation, effect and Cascade in one transaction."""

import hashlib
import random
from collections import deque
from typing import Any

from pydantic import ValidationError

from consequence import actors, conversations
from consequence.graph_store import Transaction
from consequence.history import read_history
from consequence.recorder import TurnRecorder
from consequence.results import Accepted, ChanceOutcome, ConversationView, TimelineEnded, UnknownTimeline
from consequence.scenario import (
    CALLER_WAITING,
    CHANCE_RESOLVED,
    CLOCK_ADVANCED,
    IMPATIENCE,
    PARTICIPANT,
    ActionType,
    EventSpec,
    Scenario,
    SetProperty,
    SuggestedAction,
)
from consequence.scoring import evaluate, store_score
from consequence.timelines import timeline_status, turn_count
from consequence.world import TimelineReader


class Refused(Exception):
    """Raised inside a Turn's transaction to roll it back; carries the reasons."""

    def __init__(self, reasons: list[str], params: dict[str, Any] | None = None) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons
        # The parameters to record the Rejected Action with, when they differ from the validated ones.
        self.params = params


def run_turn(
    tx: Transaction,
    scenario: Scenario,
    cascade_limit: int,
    timeline_id: str,
    action_type: str,
    params: dict[str, Any],
    input_text: str | None,
    actor: str,
    conversation_id: str | None = None,
    agreed_at: int | None = None,
    spoken: conversations.SpokenOutcome | None = None,
    activation: int | None = None,
) -> Accepted:
    """One Turn inside its transaction. Raises Refused for an actor, schema, agreement limit or precondition failure.

    Provenance is checked before anything else (see conversations.check_provenance): a Character acts only
    through an open Conversation with it, and a Conversation must fit the submit. If it doesn't, the submit
    is refused outright and nothing is recorded.
    """
    # Everything is decided inside the Turn's transaction, so an ended Timeline is
    # refused before anything else, and the turn cap is the one stored on the Timeline.
    timeline = _active_timeline(tx, timeline_id)
    turn_cap = timeline["cap"]
    # Where the Action was agreed comes first: a submit that fails it is a request error and records nothing.
    call = conversations.check_provenance(
        tx, scenario, timeline_id, actor, action_type, conversation_id, agreed_at, activation
    )
    if conversation_id is not None and spoken is None:
        # A confirmed card: the scripted line that offered it must still be unsettled, in this Turn's transaction.
        conversations.require_unsettled(tx, conversation_id, agreed_at)
    if spoken is not None:
        if call is None:
            raise ValueError("an exchange is saved with a Turn only in the call it was agreed in")
        # Said before anything else in the Turn, at the Turn count the exchange happened at; rolled back with it if
        # the Turn is refused, and in the call before an ending Turn closes it.
        conversations.save_accepted(tx, conversation_id, spoken)
    kind, validated, reader = validate(tx, scenario, timeline_id, timeline["seed"], actor, action_type, params, call)
    step = scenario.clock_step
    start = reader.sim_time
    recorder = TurnRecorder(tx, timeline_id, cascade_limit)
    recorder.start(
        action_type, validated.model_dump(mode="json"), input_text, start, start + step,
        actor, actors.character_entity(scenario, actor),
    )
    conversations.link_agreed(tx, recorder.action_id, conversation_id)
    if conversation_id is not None and spoken is None:
        # A confirmed card's scripted offering line now reads as agreed. Settled as part of this Turn, it carries the
        # count before it (as `close_on_end` does), so a Branch forked at this Turn, which has the Action, sees it.
        # (An implicit commitment saves its own exchange, and its `agreed_at` doesn't point at an offering line.)
        conversations.settle_offer(tx, conversation_id, agreed_at, None, recorder.number - 1)

    queue: deque[tuple[EventSpec, str]] = deque()

    def enqueue(produced: list[EventSpec], chance: list[ChanceOutcome], cause_id: str) -> None:
        for n, event in enumerate(produced):
            queue.append((event, recorder.record(event, cause_id, chance if n == 0 else [])))
        if chance and not produced:
            # Nothing happened, but the draw is part of the story: record it on its own Event.
            labels = "; ".join(c.label for c in chance)
            recorder.record(EventSpec(CHANCE_RESOLVED, f"{labels}: did not happen"), cause_id, chance)

    def cascade() -> None:
        while queue:
            spec, event_id = queue.popleft()
            for rule in scenario.rules:
                if rule.on != spec.type:
                    continue
                produced = reader.drawing(rule.react, reader, spec)
                enqueue(produced, reader.take_chances(), event_id)

    enqueue(reader.drawing(kind.effect, reader, validated), reader.take_chances(), recorder.action_id)
    cascade()
    # The Action's Cascade is done; now the clock moves and time-based Rules get their turn.
    now = start + step
    reader.sim_time = recorder.sim_time = now
    if step:
        _advance_clock(scenario, reader, recorder, queue, tx, timeline_id, now, step)
    cascade()

    reason = scenario.end_condition(reader)
    if reason is None and recorder.number >= turn_cap:
        reason = f"Turn cap of {turn_cap} reached"
    if reason is not None:
        tx.execute(
            "MATCH (t:Timeline {id: $t}) SET t.status = 'ended', t.end_reason = $reason",
            {"t": timeline_id, "reason": reason},
        )
        # The call closes with the Timeline, in this Turn's transaction, so an ended Timeline has no live call.
        conversations.close_on_end(tx, scenario, timeline_id, recorder.number - 1)
        # The Score is stored in the ending Turn's transaction, so an ended Timeline always has one.
        history = read_history(tx, timeline_id)
        events = {e.id: e for t in history.turns for e in t.cascade}
        store_score(tx, timeline_id, evaluate(tx, scenario, timeline_id, history, events))
    return recorder.result(now, reason)


def _advance_clock(
    scenario: Scenario,
    reader: TimelineReader,
    recorder: TurnRecorder,
    queue: deque[tuple[EventSpec, str]],
    tx: Transaction,
    timeline_id: str,
    now: int,
    step: int,
) -> None:
    """Record the clock Event and, when callers grow impatient, the waiting Events it causes, queued for Rules."""
    tick = EventSpec(
        CLOCK_ADVANCED,
        f"The clock advanced {step} minutes to T+{now} min",
        data={"sim_time": now, "step": step},
    )
    tick_id = recorder.record(tick, recorder.action_id)
    queue.append((tick, tick_id))
    if scenario.callers_grow_impatient:
        # Time passed for everyone in the call queue too: each caller still ringing or on hold grows impatient, as a
        # consequence of the clock moving on while they wait, traceable to the waiting call.
        for waiting_call in conversations.queued(tx, timeline_id):
            spec = _kept_waiting(scenario, reader, waiting_call, step)
            event_id = recorder.record(spec, tick_id)
            tx.execute(
                "MATCH (e:Event {id: $e}), (c:Conversation {id: $c}) CREATE (e)-[:KEPT_WAITING]->(c)",
                {"e": event_id, "c": waiting_call.id},
            )
            queue.append((spec, event_id))


def _kept_waiting(scenario: Scenario, reader: TimelineReader, call: ConversationView, step: int) -> EventSpec:
    """The impatience Event for a caller kept waiting through this Turn: its Character entity's IMPATIENCE goes up
    by one (the Turns it has waited so far)."""
    entity = reader.entity(call.character) or {}
    before = entity.get(IMPATIENCE)
    impatience = (before if isinstance(before, int) else 0) + 1
    name = next((c.name for c in scenario.characters if c.entity == call.character), call.character)
    where = "on hold" if call.status == "held" else "waiting on the line"
    return EventSpec(
        CALLER_WAITING,
        f"{name} kept {where} another {step} min (impatience {impatience})",
        [SetProperty(call.character, IMPATIENCE, impatience)],
        data={"character": call.character, "conversation": call.id, "status": call.status, "impatience": impatience},
    )


def validate(
    tx: Transaction,
    scenario: Scenario,
    timeline_id: str,
    seed: int,
    actor: str,
    action_type: str,
    params: dict[str, Any],
    call: ConversationView | None,
) -> tuple[ActionType, Any, TimelineReader]:
    """Everything that decides whether the Action may run, and nothing that changes the world: the actor check, the
    schema check, the call's scope and agreement limits (when it was agreed in `call`), then the preconditions.
    Returns the Action type, its validated params and the reader the Turn would run with (at the Timeline's current
    time, with the Turn's own RNG). Raises Refused. The one place both a Turn and a dry run check an Action, so
    they can't disagree."""
    # Who may act comes before what the Action says: an actor refusal reports nothing else.
    if refused := actors.refusal(scenario, actor, action_type):
        raise Refused([refused], params)
    kind = next((a for a in scenario.action_types if a.name == action_type), None)
    if kind is None:
        raise Refused([f"unknown action type {action_type!r}"], params)
    try:
        validated = kind.params.model_validate(params)
    except ValidationError as err:
        raise Refused(
            [".".join(str(p) for p in e["loc"]) + f": {e['msg']}" for e in err.errors()], params
        ) from err
    taken = turn_count(tx, timeline_id)
    reader = TimelineReader(
        tx, timeline_id, taken * scenario.clock_step, turn_rng(seed, taken + 1), actor,
        call.id if call is not None else None,
    )
    # Whom it was agreed with comes before whether the world allows it: each Character agrees only what is theirs,
    # a concession only within its scope (the same scope its tools offer), then within its limits.
    if call is not None:
        dumped = validated.model_dump(mode="json")
        spec = conversations.character(scenario, call.character)
        scope = spec.participant_action_types
        if actor == PARTICIPANT and scope is not None and action_type not in scope:
            raise Refused([f"{spec.name} can't agree to {action_type.replace('_', ' ')}"], dumped)
        if reasons := spec.agreement_limits(reader, action_type, dumped):
            raise Refused(list(reasons), dumped)
    if reasons := kind.preconditions(reader, validated):
        raise Refused(reasons, validated.model_dump(mode="json"))
    return kind, validated, reader


def dry_run(
    tx: Transaction,
    scenario: Scenario,
    timeline_id: str,
    actor: str,
    action_type: str,
    params: dict[str, Any],
    conversation_id: str | None = None,
) -> list[str]:
    """The reasons a Turn for this Action would be refused now, or [] if it would pass validation. Read-only: nothing
    is written, so nothing is recorded, rejected or otherwise. Effects and Rules are not run (they can't refuse).

    Provenance is checked first, as for a submit (raises UnknownTimeline, TimelineEnded, UnknownConversation,
    ConversationClosed or ConversationMismatch); it is not a reason but a request error."""
    seed = _active_timeline(tx, timeline_id)["seed"]
    call = conversations.check_provenance(tx, scenario, timeline_id, actor, action_type, conversation_id)
    try:
        validate(tx, scenario, timeline_id, seed, actor, action_type, params, call)
    except Refused as refused:
        return refused.reasons
    return []


def _active_timeline(tx: Transaction, timeline_id: str) -> dict[str, Any]:
    """The Timeline's turn cap (`cap`) and its Run's `seed`. Raises UnknownTimeline, or TimelineEnded if it has ended."""
    rows = tx.execute(
        "MATCH (r:Run)-[:HAS_TIMELINE]->(t:Timeline {id: $t}) "
        "RETURN t.status AS status, t.end_reason AS reason, t.turn_cap AS cap, r.seed AS seed",
        {"t": timeline_id},
    )
    if not rows:
        raise UnknownTimeline(timeline_id)
    if rows[0]["status"] == "ended":
        raise TimelineEnded(f"timeline {timeline_id} has ended: {rows[0]['reason']}")
    return rows[0]


def turn_rng(seed: int, turn_number: int) -> random.Random:
    """The Turn's RNG: from the Run seed and Turn number only, so a Branch rolls its parent's draws.

    A stable hash, not Python's salted `hash()`, keeps it identical across processes.
    """
    digest = hashlib.sha256(f"{seed}:{turn_number}".encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def suggested_actions(tx: Transaction, scenario: Scenario, timeline_id: str) -> list[SuggestedAction]:
    """The Scenario's one-click Actions for the Timeline's current world; none once it has ended."""
    status = timeline_status(tx, timeline_id, scenario.clock_step, scenario.display_title)
    if status.status == "ended":
        return []
    suggestions = scenario.suggested_actions(TimelineReader(tx, timeline_id, status.sim_time))
    # Suggested Actions are the Participant's one-click Actions; a Character's are never offered.
    character_only = actors.character_types(scenario)
    return [s for s in suggestions if s.type not in character_only]
