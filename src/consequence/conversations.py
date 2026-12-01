"""Conversations between the Participant and one Character, kept as history nodes in the graph (ADR-0004).

A Conversation is a `:Conversation` node HELD_IN its Timeline (with the Turn count it opened after) and
WITH the Character's entity node in that Timeline. Its Transcript is a JSON string annotation, rewritten
after each exchange in its own small transaction outside any Turn. Nothing in the simulation reads it,
and talking never touches world state.

The Participant places a call, which connects at once, or the Scenario rings: after every accepted Turn,
and at Turn 0 (Run start and Branch creation), each Character's opening trigger is asked in Scenario order.
A ringing call is answered (open) or declined (closed). At most one call is open or ringing per Timeline,
and a trigger rings at most once per Character per Timeline, counting the calls a Branch inherits.

A Branch inherits its ancestors' Conversations that opened at or before the fork Turn. They are the
parent's history, read as they stand in the parent: never the Branch's current call, even when the parent's
call was still ringing or open at the fork. The Branch may place its own.
"""

import json
from typing import Any

from consequence.graph_store import Transaction
from consequence.results import (
    ConversationClosed,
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

# Why a Conversation closed: the Participant ended the call, declined it while it rang, or the Timeline ended.
HUNG_UP = "hung up"
DECLINED = "declined"
TIMELINE_ENDED = "Timeline ended"
# Who opened a call the Scenario rang, through a Character's opening trigger.
SCENARIO = "scenario"
# The statuses of a call that is still going: at most one per Timeline.
_IN_PROGRESS = ["ringing", "open"]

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
    return _create(tx, timeline_id, uid, {"opened_by": PARTICIPANT, "status": "open", "outcome": "answered"})


def update_calls(tx: Transaction, scenario: Scenario, timeline_id: str) -> ConversationView | None:
    """Bring the Timeline's calls up to date with its world, after an accepted Turn or at Turn 0.

    An ended Timeline closes its open or ringing call. Otherwise, unless a call is open or ringing, the first
    Character in Scenario order whose opening trigger fires, and that has not rung in this Timeline's lineage,
    rings. Returns the call that rang, or None.
    """
    [timeline] = tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.status AS status", {"t": timeline_id})
    current = in_progress(tx, timeline_id)
    if timeline["status"] == "ended":
        if current is not None:
            # A call nobody answered before the end was missed; an answered one keeps its outcome.
            outcome = "missed" if current.status == "ringing" else current.outcome
            _set(tx, current.id, {"status": "closed", "outcome": outcome, "close_reason": TIMELINE_ENDED})
        return None
    if current is not None:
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
    """The Participant picks up a ringing call."""
    _require_ringing(tx, conversation_id)
    _set(tx, conversation_id, {"status": "open", "outcome": "answered"})
    return read(tx, conversation_id)


def decline(tx: Transaction, conversation_id: str) -> ConversationView:
    """The Participant refuses a ringing call. It stays in the graph as a declined call."""
    _require_ringing(tx, conversation_id)
    _set(tx, conversation_id, {"status": "closed", "outcome": "declined", "close_reason": DECLINED})
    return read(tx, conversation_id)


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
    """The Timeline's Conversations, oldest first, starting with those it inherits from its ancestors."""
    found: list[ConversationView] = []
    for t, first, last in after_turn_windows(tx, timeline_id, include_fork_turn=True):
        rows = tx.execute(
            "MATCH (c:Conversation)-[h:HELD_IN]->(t:Timeline {id: $t}) "
            "WHERE h.after_turn >= $first AND h.after_turn <= $last "
            "RETURN properties(c) AS props, t.id AS timeline, h.after_turn AS after",
            {"t": t, "first": first, "last": last},
        )
        # Ids number a Timeline's calls in the order they opened.
        found += sorted((_view(r) for r in rows), key=lambda c: int(c.id.rsplit("-", 1)[1]))
    return found


def append(tx: Transaction, conversation_id: str, lines: list[TranscriptLine]) -> ConversationView:
    """Add lines to an open Conversation's Transcript. Only the Participant and its Character speak."""
    conversation = _require_open(tx, conversation_id)
    for line in lines:
        if line.speaker not in (PARTICIPANT, conversation.character):
            raise ValueError(f"{line.speaker!r} is not in conversation {conversation_id}")
    transcript = [*conversation.transcript, *lines]
    tx.execute(
        "MATCH (c:Conversation {id: $c}) SET c.transcript_json = $j",
        {"c": conversation_id, "j": json.dumps([{"speaker": x.speaker, "text": x.text} for x in transcript])},
    )
    return read(tx, conversation_id)


def close(tx: Transaction, conversation_id: str, reason: str) -> ConversationView:
    _require_open(tx, conversation_id)
    _set(tx, conversation_id, {"status": "closed", "close_reason": reason})
    return read(tx, conversation_id)


def _set(tx: Transaction, conversation_id: str, props: dict[str, Any]) -> None:
    tx.execute("MATCH (c:Conversation {id: $c}) SET c += $props", {"c": conversation_id, "props": props})


def _require_open(tx: Transaction, conversation_id: str) -> ConversationView:
    conversation = read(tx, conversation_id)
    if conversation.status != "open":
        raise ConversationClosed(f"conversation {conversation_id} is {conversation.status}")
    return conversation


def _require_ringing(tx: Transaction, conversation_id: str) -> None:
    status = read(tx, conversation_id).status
    if status != "ringing":
        raise ConversationNotRinging(f"conversation {conversation_id} is {status}, not ringing")


def _view(row: dict[str, Any]) -> ConversationView:
    props = row["props"]
    return ConversationView(
        id=props["id"],
        timeline_id=row["timeline"],
        character=props["character"],
        opened_by=props["opened_by"],
        opening_reason=props.get("opening_reason"),
        status=props["status"],
        outcome=props.get("outcome"),
        close_reason=props.get("close_reason"),
        after_turn=row["after"],
        transcript=[TranscriptLine(x["speaker"], x["text"]) for x in json.loads(props["transcript_json"])],
    )
