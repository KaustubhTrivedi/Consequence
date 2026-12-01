"""Conversations between the Participant and one Character, kept as history nodes in the graph (ADR-0004).

A Conversation is a `:Conversation` node HELD_IN its Timeline (with the Turn count it opened after) and
WITH the Character's entity node in that Timeline. Its Transcript is a JSON string annotation, rewritten
after each exchange in its own small transaction outside any Turn. Nothing in the simulation reads it,
and talking never touches world state.

The Participant places a call, which connects at once, or the Scenario rings: after every accepted Turn,
and at Turn 0 (Run start and Branch creation), each Character's opening trigger is asked in Scenario order.
A ringing call is answered (open) or declined (closed). At most one call is open or ringing per Timeline,
and a trigger rings at most once per Character per Timeline, counting the calls a Branch inherits.

A Branch forked at Turn N inherits its ancestors' Conversations as they stood at the fork, which comes right
after Turn N's Action and Cascade and before anything between Turns: the calls that opened before Turn N
(`after_turn < N`, the window Rejected Actions use), each clipped to its status, outcome and Transcript at the
fork. Every change to a call carries the Turn count it came after, like HELD_IN: each Transcript line in its
JSON object, and the answer and close as `answered_after_turn` and `closed_after_turn`. A call closed as
part of a Turn (the Timeline ending) counts as that Turn's, so it carries the count before it. Calls and
lines recorded before these stamps existed read as stamped at open. The Actions agreed in an inherited call
that the Branch sees are those in its own history. Inherited calls are the parent's history, never the
Branch's current call, even one that was ringing or open at the fork. The Branch may place its own, and a
call that rang after Turn N is not inherited, so the Branch's triggers can ring it again at creation.
"""

import json
from typing import Any

from consequence.graph_store import Transaction
from consequence.results import (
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
)
from consequence.scenario import PARTICIPANT, Character, Scenario
from consequence.timelines import after_turn_windows, turn_count
from consequence.world import TimelineReader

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

_READ = (
    "MATCH (c:Conversation {id: $c})-[h:HELD_IN]->(t:Timeline) "
    "RETURN properties(c) AS props, t.id AS timeline, h.after_turn AS after"
)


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
    """Bring the Timeline's calls up to date with its world, after an accepted Turn or at Turn 0.

    Unless the Timeline has ended or a call is open or ringing, the first Character in Scenario order whose
    opening trigger fires, and that has not rung in this Timeline's lineage, rings. Returns the call that
    rang, or None. (The Turn that ends a Timeline closes its call itself: see close_on_end.)
    """
    [timeline] = tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.status AS status", {"t": timeline_id})
    if timeline["status"] == "ended" or in_progress(tx, timeline_id) is not None:
        return None
    rung = {c.character for c in in_lineage(tx, timeline_id) if c.opened_by == SCENARIO}
    # Like suggestions, triggers read the world as it stands, with no Turn's RNG.
    world = TimelineReader(tx, timeline_id, turn_count(tx, timeline_id) * scenario.clock_step)
    for spec in scenario.characters:
        if spec.opening_trigger is None or spec.entity in rung:
            continue
        reason = spec.opening_trigger(world)
        if reason:
            return _create(
                tx, timeline_id, spec.entity, {"opened_by": SCENARIO, "status": "ringing", "opening_reason": reason}
            )
    return None


def answer(tx: Transaction, conversation_id: str) -> ConversationView:
    """The Participant picks up a ringing call. Raises TimelineEnded if its Timeline has ended."""
    call = _require_ringing(tx, conversation_id)
    _set(tx, conversation_id, {"status": "open", "outcome": "answered", "answered_after_turn": _now(tx, call)})
    return read(tx, conversation_id)


def decline(tx: Transaction, conversation_id: str) -> ConversationView:
    """The Participant refuses a ringing call. It stays in the graph as a declined call.

    Raises TimelineEnded if its Timeline has ended.
    """
    call = _require_ringing(tx, conversation_id)
    _set(
        tx, conversation_id,
        {"status": "closed", "outcome": "declined", "close_reason": DECLINED, "closed_after_turn": _now(tx, call)},
    )
    return read(tx, conversation_id)


def close_on_end(tx: Transaction, timeline_id: str, after_turn: int) -> None:
    """Close the Timeline's open or ringing call because the Timeline has ended, inside the ending Turn's
    transaction, so an ended Timeline never keeps a live call. `after_turn` is the Turn count before the
    ending Turn: the close is part of that Turn."""
    current = in_progress(tx, timeline_id)
    if current is None:
        return
    # A call nobody answered before the end was missed; an answered one keeps its outcome.
    outcome = "missed" if current.status == "ringing" else current.outcome
    _set(
        tx, current.id,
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
    found: list[ConversationView] = []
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
        found += sorted((_view(r, upto) for r in rows), key=lambda c: int(c.id.rsplit("-", 1)[1]))
    return found


def append(
    tx: Transaction, conversation_id: str, lines: list[TranscriptLine], after: int | None = None
) -> ConversationView:
    """Add lines to an open Conversation's Transcript. Only the Participant, its Character and the engine speak.

    `after` is the Transcript length the lines were written against. If it has changed since, another
    exchange or note got in first and the lines are refused with ConversationChanged.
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
    stored = [*json.loads(row["j"]), *({"speaker": x.speaker, "text": x.text, "after_turn": now} for x in lines)]
    tx.execute(
        "MATCH (c:Conversation {id: $c}) SET c.transcript_json = $j", {"c": conversation_id, "j": json.dumps(stored)}
    )
    return read(tx, conversation_id)


def exchanges(conversation: ConversationView) -> int:
    """How many exchanges the Conversation has had: one per line the Participant said."""
    return sum(1 for line in conversation.transcript if line.speaker == PARTICIPANT)


def check_agreement(tx: Transaction, conversation_id: str, timeline_id: str, actor: str, scenario: Scenario) -> None:
    """Refuse to submit an Action through a Conversation that isn't open, is another Timeline's, or is
    with a different Character than the one acting. The Participant may act through any open call."""
    conversation = _require_open(tx, conversation_id)
    if conversation.timeline_id != timeline_id:
        raise ConversationMismatch(f"conversation {conversation_id} is held in timeline {conversation.timeline_id}")
    if actor != PARTICIPANT and any(c.entity == actor for c in scenario.characters) and actor != conversation.character:
        raise ConversationMismatch(f"conversation {conversation_id} is not with {actor}")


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
    """Tell the Character, through a system note in the Transcript, why an Action agreed in the call was refused."""
    speaker = next((c for c in scenario.characters if c.entity == actor), None)
    who = "the participant" if actor == PARTICIPANT else speaker.name if speaker else actor
    note = f"The simulation refused {action_type} by {who}: {'; '.join(reasons)}"
    if read(tx, conversation_id).status == "open":
        append(tx, conversation_id, [TranscriptLine(SYSTEM, note)])


def close(tx: Transaction, conversation_id: str, reason: str) -> ConversationView:
    conversation = _require_open(tx, conversation_id)
    _set(tx, conversation_id, {"status": "closed", "close_reason": reason, "closed_after_turn": _now(tx, conversation)})
    return read(tx, conversation_id)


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


def _view(row: dict[str, Any], upto: int | None = None) -> ConversationView:
    """The Conversation as it stands, or, with `upto`, as it stood after that many Turns and before anything
    between them and the next: only the changes stamped at most `upto`. A missing stamp reads as at open."""
    props, opened = row["props"], row["after"]

    def stamp(value: int | None) -> int:
        return opened if value is None else value

    status, outcome, close_reason = props["status"], props.get("outcome"), props.get("close_reason")
    lines = json.loads(props["transcript_json"])
    if upto is not None:
        lines = [x for x in lines if stamp(x.get("after_turn")) <= upto]
        if status == "closed" and stamp(props.get("closed_after_turn")) > upto:
            status, close_reason = "open", None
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
        after_turn=opened,
        transcript=[TranscriptLine(x["speaker"], x["text"]) for x in lines],
    )
