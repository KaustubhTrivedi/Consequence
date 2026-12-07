"""Conversations between the Participant and one Character, kept as history nodes in the graph (ADR-0004).

A Conversation is a `:Conversation` node HELD_IN its Timeline (with the Turn count it opened after) and
WITH the Character's entity node in that Timeline. Its Transcript is a JSON string annotation, rewritten
after each exchange in its own small transaction outside any Turn. Nothing in the simulation reads it,
and talking never touches world state.

The Participant places a call, which connects at once, or the Scenario rings: after every accepted Turn,
at Turn 0 (Run start and Branch creation) and after a call ends by any route, each Character's opening
trigger is asked in Scenario order, which is the priority. The first ready one rings; the others wait.
A ringing call is answered (open) or declined (closed). At most one call is open or ringing per Timeline,
and a trigger rings at most once per Character per Timeline, counting the calls a Branch inherits.

A call with a Character covers that Character's trigger (owner decision, 2026-12-03): while the Participant
is on the line with X, X is not waiting, and if X's trigger is still ready when the call ends, X doesn't ring
back. That is recorded on the closed call as `covered_trigger`, stamped with the close like the rest of its
close data, so a Branch forked before the close doesn't see it.

A Branch forked at Turn N inherits its ancestors' Conversations as they stood at the fork, which comes
right after Turn N's Action and Cascade and before anything between Turns: the calls that opened before
Turn N (`after_turn < N`, the window Rejected Actions use), each clipped to its status, outcome and
Transcript at the fork. Every change to a call carries the Turn count it came after, like HELD_IN: each
Transcript line in its JSON object, and the answer and close as `answered_after_turn` and
`closed_after_turn`. A call closed as part of a Turn (the Timeline ending) counts as that Turn's, so it
carries the count before it. Calls and lines recorded before these stamps existed read as stamped at open.
The Actions agreed in an inherited call that the Branch sees are those in its own history, and a call
still going at the fork has no recap there. Inherited calls are the parent's history, never the Branch's
current call, even one that was ringing or open at the fork. The Branch may place its own, and a call
that rang after Turn N is not inherited, so the Branch's triggers can ring it again at creation.
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from consequence import wording
from consequence.graph_store import Transaction
from consequence.history import read_history
from consequence.results import (
    Calls,
    CharacterAvailability,
    CharacterRef,
    ConversationChanged,
    ConversationClosed,
    ConversationMismatch,
    ConversationNotRinging,
    ConversationOpen,
    ConversationView,
    TimelineEnded,
    TranscriptLine,
    UnknownCharacter,
    UnknownConversation,
    UnknownTimeline,
    WaitingCharacter,
)
from consequence.scenario import PARTICIPANT, AgreedAction, Character, Scenario
from consequence.timelines import after_turn_windows, turn_count
from consequence.world import TimelineReader, read_world

# Why a Conversation closed: the Participant hung up or declined it while it rang, the Character ended it,
# it ran out of exchanges, or the Timeline ended.
HUNG_UP = "hung up"
DECLINED = "declined"
CHARACTER_ENDED = "Character ended"
EXCHANGE_CAP = "exchange cap"
TIMELINE_ENDED = "Timeline ended"
# Who opened a call the Scenario rang, through a Character's opening trigger.
SCENARIO = "scenario"
# The statuses of a call that is still going: at most one per Timeline.
_IN_PROGRESS = ["ringing", "open"]
# The speaker of a Transcript line the engine adds, such as why an agreed Action was refused.
SYSTEM = "system"
# How many refusal notes a call takes, and how long one may be: every refusal is still recorded as a
# Rejected Action, but the Character hears of only the first MAX_NOTES.
MAX_NOTES = 20
MAX_NOTE_CHARS = 1000

log = logging.getLogger(__name__)

_READ = (
    "MATCH (c:Conversation {id: $c})-[h:HELD_IN]->(t:Timeline) "
    "RETURN properties(c) AS props, t.id AS timeline, h.after_turn AS after"
)


@dataclass(frozen=True)
class SpokenOutcome:
    """An exchange saved together with the Turn it agrees (implicit commitments, ADR-0005), so the outcome is said in
    the same write as the Turn, even one that ends the Timeline and closes the call.

    `before` are the exchange's own lines up to the agreement (the Participant's line). Then `speaker`, the call's
    Character, says `accepted` if the Turn commits, or `refused(reasons)` after the refusal note if it is refused.
    `refused` runs on the graph writer, so it must only build text.
    """

    before: tuple[TranscriptLine, ...]
    speaker: str
    accepted: str
    refused: Callable[[list[str]], str]


def save_accepted(tx: Transaction, conversation_id: str, spoken: SpokenOutcome) -> None:
    """In the accepted Turn's transaction: the exchange and its acknowledgment, before anything can close the call."""
    append(tx, conversation_id, [*spoken.before, TranscriptLine(spoken.speaker, spoken.accepted)])


def save_refused(
    tx: Transaction, scenario: Scenario, conversation_id: str, action_type: str, actor: str, reasons: list[str],
    spoken: SpokenOutcome | None,
) -> None:
    """With a refusal's record: the exchange (if saved with it), the note telling the Character why, then the refusal
    said aloud."""
    if spoken is not None:
        append(tx, conversation_id, list(spoken.before))
    note_refusal(tx, scenario, conversation_id, action_type, actor, reasons)
    if spoken is not None:
        append(tx, conversation_id, [TranscriptLine(spoken.speaker, spoken.refused(reasons))])


def character(scenario: Scenario, uid: str) -> Character:
    """The Character that speaks for entity `uid`."""
    found = next((c for c in scenario.characters if c.entity == uid), None)
    if found is None:
        raise UnknownCharacter(f"no Character speaks for {uid!r}")
    return found


def open_conversation(tx: Transaction, scenario: Scenario, timeline_id: str, uid: str) -> ConversationView:
    """The Participant calls the Character speaking for `uid`. At most one Conversation is open or ringing per Timeline."""
    rows = tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.status AS status", {"t": timeline_id})
    if not rows:
        raise UnknownTimeline(timeline_id)
    character(scenario, uid)
    if rows[0]["status"] == "ended":
        raise TimelineEnded(f"timeline {timeline_id} has ended")
    current = in_progress(tx, timeline_id)
    if current is not None:
        raise ConversationOpen(timeline_id, current.id)
    # A call the Participant places connects at once.
    return _create(
        tx, timeline_id, uid,
        {
            "opened_by": PARTICIPANT, "status": "open", "outcome": "answered",
            "answered_after_turn": turn_count(tx, timeline_id),
        },
    )


def update_calls(tx: Transaction, scenario: Scenario, timeline_id: str) -> ConversationView | None:
    """Bring the Timeline's calls up to date with its world: after an accepted Turn, at Turn 0, and whenever a
    call ends by any route (hang-up, Character end, exchange cap, decline).

    Unless the Timeline has ended or a call is open or ringing, the first Character in Scenario order whose
    opening trigger fires, and that has not rung in this Timeline's lineage, rings. The Scenario's order is the
    priority; the other ready Characters wait (see `waiting`). Returns the call that rang, or None. (The Turn
    that ends a Timeline closes its call itself: see close_on_end.)
    """
    if timeline_status(tx, timeline_id) == "ended" or in_progress(tx, timeline_id) is not None:
        return None
    ready = _ready(tx, scenario, timeline_id)
    if not ready:
        return None
    spec, reason = ready[0]
    return _create(tx, timeline_id, spec.entity, {"opened_by": SCENARIO, "status": "ringing", "opening_reason": reason})


def waiting(tx: Transaction, scenario: Scenario, timeline_id: str) -> list[WaitingCharacter]:
    """The Characters whose opening trigger is ready but who can't ring yet, in Scenario order: the ones that
    ring next, one by one, as calls end. Empty once the Timeline has ended. Raises UnknownTimeline."""
    if timeline_status(tx, timeline_id) == "ended":
        return []
    return [WaitingCharacter(spec.entity, spec.name, reason) for spec, reason in _ready(tx, scenario, timeline_id)]


def reachable(tx: Transaction, scenario: Scenario, timeline_id: str) -> list[CharacterRef]:
    """The Characters the Participant may call right now, in Scenario order: every one, while no call is open
    or ringing and the Timeline is going; none otherwise (one call at a time, and an ended Timeline takes none).
    Raises UnknownTimeline."""
    if timeline_status(tx, timeline_id) == "ended" or in_progress(tx, timeline_id) is not None:
        return []
    return [CharacterRef(spec.entity, spec.name) for spec in scenario.characters]


def calls(tx: Transaction, scenario: Scenario, timeline_id: str) -> Calls:
    """The Timeline's current call, the Characters waiting and every Character with whether they can be
    called now, all read in this one transaction so the three agree. Raises UnknownTimeline."""
    now = current(tx, timeline_id)
    going = now is not None or timeline_status(tx, timeline_id) == "ended"
    return Calls(
        current=now,
        waiting=waiting(tx, scenario, timeline_id),
        reachable=[CharacterAvailability(spec.entity, spec.name, not going) for spec in scenario.characters],
    )


def timeline_status(tx: Transaction, timeline_id: str) -> str:
    rows = tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.status AS status", {"t": timeline_id})
    if not rows:
        raise UnknownTimeline(timeline_id)
    return rows[0]["status"]


def _ready(
    tx: Transaction, scenario: Scenario, timeline_id: str, include_on_the_line: bool = False
) -> list[tuple[Character, str]]:
    """The Characters whose trigger fires now and who have not rung in this Timeline's lineage, with the
    trigger's reason, in Scenario order. A Character the Participant is on the line with isn't waiting: the
    call covers the trigger."""
    rung = {c.character for c, covered in _lineage(tx, timeline_id) if c.opened_by == SCENARIO or covered}
    on_the_line = None if include_on_the_line else in_progress(tx, timeline_id)
    if on_the_line is not None:
        rung.add(on_the_line.character)
    # Like suggestions, triggers read the world as it stands, with no Turn's RNG.
    world = TimelineReader(tx, timeline_id, turn_count(tx, timeline_id) * scenario.clock_step)
    ready = []
    for spec in scenario.characters:
        if spec.opening_trigger is None or spec.entity in rung:
            continue
        reason = spec.opening_trigger(world)
        if reason:
            ready.append((spec, reason))
    return ready


def answer(tx: Transaction, conversation_id: str) -> ConversationView:
    """The Participant picks up a ringing call. Raises TimelineEnded if its Timeline has ended."""
    call = _require_ringing(tx, conversation_id)
    _set(tx, conversation_id, {"status": "open", "outcome": "answered", "answered_after_turn": _now(tx, call)})
    return read(tx, conversation_id)


def decline(tx: Transaction, scenario: Scenario, conversation_id: str) -> ConversationView:
    """The Participant refuses a ringing call. It stays in the graph as a declined call.

    Raises TimelineEnded if its Timeline has ended.
    """
    ringing = _require_ringing(tx, conversation_id)
    _close(
        tx, scenario, ringing,
        {"status": "closed", "outcome": "declined", "close_reason": DECLINED, "closed_after_turn": _now(tx, ringing)},
    )
    return read(tx, conversation_id)


def close_on_end(tx: Transaction, scenario: Scenario, timeline_id: str, after_turn: int) -> None:
    """Close the Timeline's open or ringing call because the Timeline has ended, inside the ending Turn's
    transaction, so an ended Timeline never keeps a live call. `after_turn` is the Turn count before the
    ending Turn: the close is part of that Turn."""
    current = in_progress(tx, timeline_id)
    if current is None:
        return
    # A call nobody answered before the end was missed; an answered one keeps its outcome.
    outcome = "missed" if current.status == "ringing" else current.outcome
    _close(
        tx, scenario, current,
        {"status": "closed", "outcome": outcome, "close_reason": TIMELINE_ENDED, "closed_after_turn": after_turn},
    )


def _create(tx: Transaction, timeline_id: str, uid: str, props: dict[str, Any]) -> ConversationView:
    [row] = tx.execute(
        "MATCH (c:Conversation)-[:HELD_IN]->(:Timeline {id: $t}) RETURN count(c) AS n", {"t": timeline_id}
    )
    # Sequential ids keep regenerated stores identical.
    conversation_id = f"{timeline_id}-conv-{row['n'] + 1}"
    created = tx.execute(
        "MATCH (tl:Timeline {id: $t}), (n:Entity {uid: $uid, timeline_id: $t}) "
        "CREATE (c:Conversation $props)-[:HELD_IN {after_turn: $after}]->(tl), (c)-[:WITH]->(n) "
        "RETURN c.id AS id",
        {
            "t": timeline_id,
            "uid": uid,
            "props": {"id": conversation_id, "character": uid, "transcript_json": "[]", **props},
            "after": turn_count(tx, timeline_id),
        },
    )
    if not created:
        raise ValueError(f"Character entity {uid!r} is missing from timeline {timeline_id}")
    return read(tx, conversation_id)


def read(tx: Transaction, conversation_id: str) -> ConversationView:
    """The Conversation as it stands in its own Timeline."""
    rows = tx.execute(_READ, {"c": conversation_id})
    if not rows:
        raise UnknownConversation(conversation_id)
    return _view(rows[0])


def in_progress(tx: Transaction, timeline_id: str) -> ConversationView | None:
    """The Timeline's own open or ringing Conversation, or None. Inherited calls never count."""
    rows = tx.execute(
        "MATCH (c:Conversation)-[h:HELD_IN]->(t:Timeline {id: $t}) WHERE c.status IN $going "
        "RETURN properties(c) AS props, t.id AS timeline, h.after_turn AS after",
        {"t": timeline_id, "going": _IN_PROGRESS},
    )
    return _view(rows[0]) if rows else None


def current(tx: Transaction, timeline_id: str) -> ConversationView | None:
    if not tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.id AS id", {"t": timeline_id}):
        raise UnknownTimeline(timeline_id)
    return in_progress(tx, timeline_id)


def in_lineage(tx: Transaction, timeline_id: str) -> list[ConversationView]:
    """The Timeline's Conversations, oldest first, starting with those it inherits from its ancestors,
    each clipped to how it stood at the fork it was inherited through."""
    return [view for view, _ in _lineage(tx, timeline_id)]


def _lineage(tx: Transaction, timeline_id: str) -> list[tuple[ConversationView, bool]]:
    """`in_lineage`, each call with whether it closed covering its Character's trigger, as it stood at the fork."""
    found: list[tuple[ConversationView, bool]] = []
    for t, first, last in after_turn_windows(tx, timeline_id):
        rows = tx.execute(
            "MATCH (c:Conversation)-[h:HELD_IN]->(t:Timeline {id: $t}) "
            "WHERE h.after_turn >= $first AND h.after_turn <= $last "
            "RETURN properties(c) AS props, t.id AS timeline, h.after_turn AS after",
            {"t": t, "first": first, "last": last},
        )
        # Ids number a Timeline's calls in the order they opened.
        # An ancestor's call is seen as of the last Turn count the window inherits; the Timeline's own as it stands.
        upto = None if t == timeline_id else last
        found += sorted(((_view(r, upto), _covered(r, upto)) for r in rows), key=lambda c: int(c[0].id.rsplit("-", 1)[1]))
    return found


def append(
    tx: Transaction,
    conversation_id: str,
    lines: list[TranscriptLine],
    after: int | None = None,
    close_reason: str | None = None,
    scenario: Scenario | None = None,
) -> ConversationView:
    """Add lines to an open Conversation's Transcript. Only the Participant, its Character and the engine speak.

    `after` is the Transcript length the lines were written against. If it has changed since, another
    exchange or note got in first and the lines are refused with ConversationChanged. With `close_reason`
    (and the `scenario`, for the recap), the call closes in the same write, so a last exchange is never
    saved on a call that then fails to close.
    """
    conversation = _require_open(tx, conversation_id)
    if after is not None and len(conversation.transcript) != after:
        raise ConversationChanged(f"conversation {conversation_id} changed while this exchange was in progress")
    for line in lines:
        if line.speaker not in (PARTICIPANT, conversation.character, SYSTEM):
            raise ValueError(f"{line.speaker!r} is not in conversation {conversation_id}")
    [row] = tx.execute("MATCH (c:Conversation {id: $c}) RETURN c.transcript_json AS j", {"c": conversation_id})
    # Earlier lines are kept as stored, stamps and all; each new line carries the Turn count it was spoken after.
    now = _now(tx, conversation)
    stored = [*json.loads(row["j"]), *(_stored(x, now) for x in lines)]
    tx.execute(
        "MATCH (c:Conversation {id: $c}) SET c.transcript_json = $j", {"c": conversation_id, "j": json.dumps(stored)}
    )
    if close_reason is not None:
        if scenario is None:
            raise ValueError("closing a call needs its Scenario, for the recap")
        return close(tx, scenario, conversation_id, close_reason)
    return read(tx, conversation_id)


def _stored(line: TranscriptLine, now: int) -> dict[str, Any]:
    stored: dict[str, Any] = {"speaker": line.speaker, "text": line.text, "after_turn": now}
    if line.agreement is not None:
        stored["agreement"] = line.agreement
    return stored


def settle_offer(
    tx: Transaction, conversation_id: str, agreed_at: int | None, reasons: list[str] | None, after_turn: int | None = None
) -> None:
    """Save on the line that offered an agreement whether the engine carried it out (aa8.18).

    `agreed_at` is the Transcript length when the agreement was offered, so its offering line is the one before. Only
    a line saved as "offered" (a scripted Character line, see `scripted.play_next`) is settled, and only once: "agreed"
    when `reasons` is None, else "not_agreed" with the reasons. The outcome carries a stamp like any other change to
    the call, so a Branch forked before it still sees the line as only offered: an acceptance is part of its Turn
    and is stamped with the count before it (`after_turn`), so a fork at that Turn sees it; a refusal happens between
    Turns and is stamped with the current count (the default), so a fork at the current Turn doesn't.
    The call need not be open: an ending Turn may close it in the same transaction.
    """
    if agreed_at is None or agreed_at < 1:
        return
    [row] = tx.execute("MATCH (c:Conversation {id: $c}) RETURN c.transcript_json AS j", {"c": conversation_id})
    stored = json.loads(row["j"])
    if len(stored) < agreed_at or stored[agreed_at - 1].get("agreement") != "offered":
        return
    line = stored[agreed_at - 1]
    line["agreement"] = "agreed" if reasons is None else "not_agreed"
    if reasons is not None:
        line["refusal"] = "; ".join(reasons)
    line["agreement_after_turn"] = _now(tx, read(tx, conversation_id)) if after_turn is None else after_turn
    tx.execute(
        "MATCH (c:Conversation {id: $c}) SET c.transcript_json = $j", {"c": conversation_id, "j": json.dumps(stored)}
    )


def exchanges(conversation: ConversationView) -> int:
    """How many exchanges the Conversation has had: one per line the Participant said."""
    return sum(1 for line in conversation.transcript if line.speaker == PARTICIPANT)


def check_provenance(
    tx: Transaction,
    scenario: Scenario,
    timeline_id: str,
    actor: str,
    action_type: str,
    conversation_id: str | None,
    agreed_at: int | None = None,
) -> ConversationView | None:
    """Refuse, before anything is recorded, a submit that can't have been agreed where it claims. Returns the
    Conversation it was agreed in, or None for a submit outside any call.

    A Character acts only through an open Conversation with it, in this Timeline. A submit through a
    Conversation must name an open call held in this Timeline (a call a Branch only inherits is its parent's),
    an actor in that call (the Participant or its Character) and an Action type the Scenario knows, so a
    refusal note in the call only ever names the call's own speakers and the Scenario's own Actions.
    With `agreed_at`, the Transcript length when the agreement was offered, a call whose Transcript has grown
    since has moved on from it: a newer line may have withdrawn it.
    Raises UnknownConversation, ConversationClosed, ConversationMismatch or ConversationChanged.
    """
    if conversation_id is None:
        if agreed_at is not None:
            raise ValueError("agreed_at needs the conversation_id it was agreed in")
        speaker = next((c for c in scenario.characters if c.entity == actor), None)
        if speaker is not None:
            raise ConversationMismatch(f"{speaker.name} can act only through an open Conversation with them")
        return None
    conversation = _require_open(tx, conversation_id)
    if conversation.timeline_id != timeline_id:
        raise ConversationMismatch(f"conversation {conversation_id} is held in timeline {conversation.timeline_id}")
    if actor not in (PARTICIPANT, conversation.character):
        raise ConversationMismatch(f"{actor!r} is not in conversation {conversation_id}")
    if not any(kind.name == action_type for kind in scenario.action_types):
        raise ConversationMismatch(f"unknown action type {action_type!r}: nothing like it can be agreed in a call")
    if agreed_at is not None and len(conversation.transcript) != agreed_at:
        raise ConversationChanged(
            f"a newer line has been said in conversation {conversation_id} since this was agreed"
        )
    return conversation


def link_agreed(tx: Transaction, action_id: str, conversation_id: str | None) -> None:
    """Link an Action, accepted or rejected, to the Conversation it was agreed in."""
    if conversation_id is None:
        return
    created = tx.execute(
        "MATCH (a:Action {id: $a}), (c:Conversation {id: $c}) CREATE (a)-[:AGREED_IN]->(c) RETURN 1 AS ok",
        {"a": action_id, "c": conversation_id},
    )
    if not created:
        raise UnknownConversation(conversation_id)


def note_refusal(
    tx: Transaction, scenario: Scenario, conversation_id: str, action_type: str, actor: str, reasons: list[str]
) -> None:
    """Tell the Character, through a system note in the Transcript, why an Action agreed in the call was refused.

    check_provenance has made sure the actor is in the call and the type is the Scenario's. The note names the
    Action in words, reads at most MAX_NOTE_CHARS, and a call takes at most MAX_NOTES of them.
    """
    conversation = read(tx, conversation_id)
    if conversation.status != "open" or sum(1 for x in conversation.transcript if x.speaker == SYSTEM) >= MAX_NOTES:
        return
    who = "the participant" if actor == PARTICIPANT else character(scenario, actor).name
    note = f"The simulation refused {action_type.replace('_', ' ')} by {who}: {'; '.join(reasons)}"
    if len(note) > MAX_NOTE_CHARS:
        note = note[: MAX_NOTE_CHARS - 1].rstrip() + "…"
    append(tx, conversation_id, [TranscriptLine(SYSTEM, note)])


def close(tx: Transaction, scenario: Scenario, conversation_id: str, reason: str) -> ConversationView:
    conversation = _require_open(tx, conversation_id)
    props: dict[str, Any] = {"status": "closed", "close_reason": reason, "closed_after_turn": _now(tx, conversation)}
    # The call covers its Character's trigger if it is ready as the call ends: they don't ring back with it.
    if _covers_trigger(tx, scenario, conversation):
        props["covered_trigger"] = True
    _close(tx, scenario, conversation, props)
    return read(tx, conversation_id)


def _covers_trigger(tx: Transaction, scenario: Scenario, conversation: ConversationView) -> bool:
    """Whether the Character's opening trigger is ready now and had not rung in the Timeline's lineage.

    A call the Scenario rang already used the trigger. A trigger that raises covers nothing: the Scenario's
    bug must never stop a call closing (the failure is logged, and the next check retries it).
    """
    if conversation.opened_by == SCENARIO:
        return False
    try:
        return any(
            spec.entity == conversation.character
            for spec, _ in _ready(tx, scenario, conversation.timeline_id, include_on_the_line=True)
        )
    except Exception:
        log.exception("opening trigger failed while closing %s", conversation.id)
        return False


def _close(tx: Transaction, scenario: Scenario, conversation: ConversationView, props: dict[str, Any]) -> None:
    """Close a call by any route, fixing its recap as the call ends: what was agreed, and what is still open then."""
    _set(tx, conversation.id, {**props, "recap": _recap(tx, scenario, conversation)})


def spoken_names_in(tx: Transaction, scenario: Scenario, timeline_id: str) -> dict[str, str]:
    """How each entity of the Timeline is said aloud, by uid (`wording.spoken_names`), in the world as it stands."""
    now = turn_count(tx, timeline_id) * scenario.clock_step
    ids = [e.id for e in read_world(tx, timeline_id).entities]
    return wording.spoken_names(scenario, TimelineReader(tx, timeline_id, now), ids)


def _recap(tx: Transaction, scenario: Scenario, conversation: ConversationView) -> str:
    """The plain-text recap of a call: the Scenario's, or else the engine's domain-free list of outcomes. Entity ids
    in it are swapped for their spoken names, whichever wrote it."""
    agreed = agreed_actions(tx, conversation)
    spec = character(scenario, conversation.character)
    names = spoken_names_in(tx, scenario, conversation.timeline_id)
    if spec.recap is None:
        return wording.say_names(names, default_recap(spec, agreed))
    world = TimelineReader(tx, conversation.timeline_id, turn_count(tx, conversation.timeline_id) * scenario.clock_step)
    try:
        return wording.say_names(names, spec.recap(world, agreed))
    except Exception:  # a Scenario's recap bug must never stop a call closing
        return wording.say_names(names, default_recap(spec, agreed))


def agreed_actions(tx: Transaction, conversation: ConversationView) -> list[AgreedAction]:
    """The Actions agreed in the call, accepted and refused, in the order they were agreed."""
    agreed: list[AgreedAction] = []
    history = read_history(tx, conversation.timeline_id)
    for turn in history.turns:
        for rejected in turn.rejected_before:
            if rejected.conversation_id == conversation.id:
                agreed.append(AgreedAction(rejected.type, rejected.params, rejected.actor, "rejected", rejected.reasons))
        if turn.action.conversation_id == conversation.id:
            summary = turn.cascade[0].summary if turn.cascade else None
            agreed.append(AgreedAction(turn.action.type, turn.action.params, turn.action.actor, "accepted", [], summary))
    for rejected in history.rejected_after:
        if rejected.conversation_id == conversation.id:
            agreed.append(AgreedAction(rejected.type, rejected.params, rejected.actor, "rejected", rejected.reasons))
    return agreed


def default_recap(spec: Character, agreed: list[AgreedAction]) -> str:
    """The engine's recap for a Character whose Scenario writes none.

    Each agreed Action's outcome, with the Action's own summary when it has one. No domain words.
    """
    if not agreed:
        return "Nothing was agreed."
    lines = []
    for action in agreed:
        who = "the Participant" if action.actor == PARTICIPANT else spec.name if action.actor == spec.entity else action.actor
        if action.status == "accepted":
            outcome = f" ({action.summary})" if action.summary else ""
            lines.append(f"Accepted: {action.type} by {who}{outcome}")
        else:
            lines.append(f"Refused: {action.type} by {who}: {'; '.join(action.reasons)}")
    return "\n".join(lines)


def _set(tx: Transaction, conversation_id: str, props: dict[str, Any]) -> None:
    tx.execute("MATCH (c:Conversation {id: $c}) SET c += $props", {"c": conversation_id, "props": props})


def _require_open(tx: Transaction, conversation_id: str) -> ConversationView:
    conversation = read(tx, conversation_id)
    if conversation.status != "open":
        raise ConversationClosed(f"conversation {conversation_id} is {conversation.status}")
    return conversation


def _require_ringing(tx: Transaction, conversation_id: str) -> ConversationView:
    call = read(tx, conversation_id)
    if call.status != "ringing":
        raise ConversationNotRinging(f"conversation {conversation_id} is {call.status}, not ringing")
    [timeline] = tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.status AS status", {"t": call.timeline_id})
    if timeline["status"] == "ended":
        raise TimelineEnded(f"timeline {call.timeline_id} has ended")
    return call


def _now(tx: Transaction, conversation: ConversationView) -> int:
    """The Turn count of the Conversation's Timeline: what a change made between Turns is stamped with."""
    return turn_count(tx, conversation.timeline_id)


def _covered(row: dict[str, Any], upto: int | None = None) -> bool:
    """Whether the call closed covering its Character's trigger, as it stood after `upto` Turns: the mark is
    part of the close, so a fork before the close doesn't see it."""
    props = row["props"]
    if not props.get("covered_trigger"):
        return False
    stamp = props.get("closed_after_turn")
    return upto is None or (row["after"] if stamp is None else stamp) <= upto


def _view(row: dict[str, Any], upto: int | None = None) -> ConversationView:
    """The Conversation as it stands, or, with `upto`, as it stood after that many Turns and before anything
    between them and the next: only the changes stamped at most `upto`. A missing stamp reads as at open."""
    props, opened = row["props"], row["after"]

    def stamp(value: int | None) -> int:
        return opened if value is None else value

    status, outcome, close_reason = props["status"], props.get("outcome"), props.get("close_reason")
    recap = props.get("recap")
    lines = json.loads(props["transcript_json"])
    if upto is not None:
        lines = [x for x in lines if stamp(x.get("after_turn")) <= upto]
        # The recap is fixed when the call closes. Closed by the fork, it was written from the history the
        # fork shares, so it stands; still going at the fork, it has none yet.
        if status == "closed" and stamp(props.get("closed_after_turn")) > upto:
            status, close_reason, recap = "open", None, None
        if status == "open" and (outcome != "answered" or stamp(props.get("answered_after_turn")) > upto):
            status, outcome = "ringing", None
    return ConversationView(
        id=props["id"],
        timeline_id=row["timeline"],
        character=props["character"],
        opened_by=props["opened_by"],
        opening_reason=props.get("opening_reason"),
        status=status,
        outcome=outcome,
        close_reason=close_reason,
        recap=recap,
        after_turn=opened,
        transcript=[_line(x, upto is None or stamp(x.get("agreement_after_turn")) <= upto) for x in lines],
    )


def _line(stored: dict[str, Any], settled: bool) -> TranscriptLine:
    """A stored Transcript line. An agreement settled after the point it is read at reads as only offered."""
    agreement, refusal = stored.get("agreement"), stored.get("refusal")
    if agreement is not None and agreement != "offered" and not settled:
        agreement, refusal = "offered", None
    return TranscriptLine(stored["speaker"], stored["text"], agreement, refusal)
