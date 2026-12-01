"""Conversations between the Participant and one Character, kept as history nodes in the graph (ADR-0004).

A Conversation is a `:Conversation` node HELD_IN its Timeline (with the Turn count it opened after) and
WITH the Character's entity node in that Timeline. Its Transcript is a JSON string annotation, rewritten
after each exchange in its own small transaction outside any Turn. Nothing in the simulation reads it,
and talking never touches world state.
"""

import json
from typing import Any

from consequence.graph_store import Transaction
from consequence.results import (
    ConversationChanged,
    ConversationClosed,
    ConversationMismatch,
    ConversationOpen,
    ConversationView,
    TimelineEnded,
    TranscriptLine,
    UnknownCharacter,
    UnknownConversation,
    UnknownTimeline,
)
from consequence.scenario import PARTICIPANT, Character, Scenario
from consequence.timelines import turn_count

# Why a Conversation closed: the Participant ended the call, the Character did, or it ran out of exchanges.
HUNG_UP = "hung up"
CHARACTER_ENDED = "Character ended"
EXCHANGE_CAP = "exchange cap"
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
    """The Participant calls the Character speaking for `uid`. At most one Conversation is open per Timeline."""
    rows = tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.status AS status", {"t": timeline_id})
    if not rows:
        raise UnknownTimeline(timeline_id)
    character(scenario, uid)
    if rows[0]["status"] == "ended":
        raise TimelineEnded(f"timeline {timeline_id} has ended")
    current = open_in(tx, timeline_id)
    if current is not None:
        raise ConversationOpen(timeline_id, current.id)
    [row] = tx.execute(
        "MATCH (c:Conversation)-[:HELD_IN]->(:Timeline {id: $t}) RETURN count(c) AS n", {"t": timeline_id}
    )
    # Sequential ids keep regenerated stores identical.
    conversation_id = f"{timeline_id}-conv-{row['n'] + 1}"
    props: dict[str, Any] = {
        "id": conversation_id,
        "character": uid,
        "opened_by": PARTICIPANT,
        "status": "open",
        # A call the Participant places connects at once.
        "outcome": "answered",
        "transcript_json": "[]",
    }
    created = tx.execute(
        "MATCH (tl:Timeline {id: $t}), (n:Entity {uid: $uid, timeline_id: $t}) "
        "CREATE (c:Conversation $props)-[:HELD_IN {after_turn: $after}]->(tl), (c)-[:WITH]->(n) "
        "RETURN c.id AS id",
        {"t": timeline_id, "uid": uid, "props": props, "after": turn_count(tx, timeline_id)},
    )
    if not created:
        raise ValueError(f"Character entity {uid!r} is missing from timeline {timeline_id}")
    return read(tx, conversation_id)


def read(tx: Transaction, conversation_id: str) -> ConversationView:
    rows = tx.execute(_READ, {"c": conversation_id})
    if not rows:
        raise UnknownConversation(conversation_id)
    return _view(rows[0])


def open_in(tx: Transaction, timeline_id: str) -> ConversationView | None:
    """The Timeline's open Conversation, or None."""
    rows = tx.execute(
        "MATCH (c:Conversation {status: 'open'})-[h:HELD_IN]->(t:Timeline {id: $t}) "
        "RETURN properties(c) AS props, t.id AS timeline, h.after_turn AS after",
        {"t": timeline_id},
    )
    return _view(rows[0]) if rows else None


def current(tx: Transaction, timeline_id: str) -> ConversationView | None:
    if not tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.id AS id", {"t": timeline_id}):
        raise UnknownTimeline(timeline_id)
    return open_in(tx, timeline_id)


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
    transcript = [*conversation.transcript, *lines]
    tx.execute(
        "MATCH (c:Conversation {id: $c}) SET c.transcript_json = $j",
        {"c": conversation_id, "j": json.dumps([{"speaker": x.speaker, "text": x.text} for x in transcript])},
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
    _require_open(tx, conversation_id)
    tx.execute(
        "MATCH (c:Conversation {id: $c}) SET c += $props",
        {"c": conversation_id, "props": {"status": "closed", "close_reason": reason}},
    )
    return read(tx, conversation_id)


def _require_open(tx: Transaction, conversation_id: str) -> ConversationView:
    conversation = read(tx, conversation_id)
    if conversation.status != "open":
        raise ConversationClosed(f"conversation {conversation_id} is {conversation.status}")
    return conversation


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
