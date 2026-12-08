"""Reading a Timeline's recorded history back from the graph: Turns, Cascades, Rejected Actions and causal chains."""

import json
from dataclasses import replace
from typing import Any

from consequence.graph_store import Transaction
from consequence.results import (
    ActionRecord,
    AppliedChange,
    CascadeEvent,
    ChanceOutcome,
    EventReference,
    Explanation,
    History,
    RejectedRecord,
    TurnRecord,
    UnknownEvent,
    highlight,
)
from consequence.scenario import PARTICIPANT
from consequence.timelines import after_turn_windows, lineage


def read_history(tx: Transaction, timeline_id: str) -> History:
    """Every Turn in order with its Action and Cascade, and the Rejected Actions between them.

    A Branch's history starts with the Turns it shares with its ancestors, up to the fork point.
    """
    turns: list[TurnRecord] = []
    rejected_after_turn: dict[int, list[RejectedRecord]] = {}
    attempts = {t: (first, last) for t, first, last in after_turn_windows(tx, timeline_id)}
    for t, lo, hi in lineage(tx, timeline_id):
        last = 10**9 if hi is None else hi
        params = {"t": t, "lo": lo, "hi": last}
        turn_rows = tx.execute(
            "MATCH (turn:Turn)-[:IN_TIMELINE]->(:Timeline {id: $t}), (turn)-[:STARTED_BY]->(a:Action) "
            "WHERE turn.number >= $lo AND turn.number <= $hi "
            f"RETURN turn.number AS number, turn.sim_time AS sim_time, turn.id AS turn_id, {ACTION_FIELDS} "
            "ORDER BY number",
            params,
        )
        event_rows = tx.execute(
            "MATCH (e:Event)-[:IN_TURN]->(turn:Turn)-[:IN_TIMELINE]->(:Timeline {id: $t}), "
            "(e)-[:CAUSED_BY]->(c) WHERE turn.number >= $lo AND turn.number <= $hi "
            "OPTIONAL MATCH (e)-[:ORIGINATED_IN]->(origin:Event) "
            "RETURN turn.id AS turn_id, e.id AS id, e.type AS type, e.summary AS summary, "
            "c.id AS cause, e.chance_json AS chance, origin.id AS origin, origin.summary AS origin_summary "
            "ORDER BY turn.number, e.seq",
            params,
        )
        changes = changes_by_event(tx, [row["id"] for row in event_rows])
        cascades: dict[str, list[CascadeEvent]] = {}
        for row in event_rows:
            cascades.setdefault(row["turn_id"], []).append(_event(row, changes))
        # Attempts made before Turn lo up to those before the segment's last Turn belong to it;
        # later ones happened after the fork, in the parent only.
        first, last_attempt = attempts[t]
        rejected = tx.execute(
            "MATCH (a:Action {status: 'rejected'})-[r:ATTEMPTED_IN]->(:Timeline {id: $t}) "
            "WHERE r.after_turn >= $first AND r.after_turn <= $last "
            f"RETURN {ACTION_FIELDS}, a.reasons_json AS reasons, r.after_turn AS after, a.seq AS seq "
            "ORDER BY after, seq",
            {"t": t, "first": first, "last": last_attempt},
        )
        for row in rejected:
            rejected_after_turn.setdefault(row["after"], []).append(rejected_record(row))
        turns.extend(
            TurnRecord(
                row["number"],
                row["sim_time"],
                action_record(row),
                cascades.get(row["turn_id"], []),
                [],
            )
            for row in turn_rows
        )
    # Relationship ids differ between a Branch's copies and its parent's, so each Turn is lit through this
    # Timeline's own relationships.
    current = {
        (r["type"], r["s"], r["d"]): r["id"]
        for r in tx.execute(
            "MATCH (s:Entity {timeline_id: $t})-[r]->(d:Entity {timeline_id: $t}) "
            "RETURN elementId(r) AS id, s.uid AS s, type(r) AS type, d.uid AS d ORDER BY s, type, d, id",
            {"t": timeline_id},
        )
    }
    for index in reversed(range(len(turns))):
        turn = turns[index]
        turns[index] = replace(
            turn,
            rejected_before=rejected_after_turn.pop(turn.number - 1, []),
            highlight=highlight(turn.cascade, current),
        )
        # Looking farther back, a link removed by this Turn belongs to an older generation.
        # An edge with the same type and endpoints in the live world is a different relationship.
        for event in turn.cascade:
            for change in event.changes:
                if change.kind == "unlink":
                    current.pop((change.property, change.entity, change.before), None)
    trailing = [r for _, group in sorted(rejected_after_turn.items()) for r in group]
    agreed = agreed_in(
        tx,
        [t.action.id for t in turns]
        + [r.id for t in turns for r in t.rejected_before]
        + [r.id for r in trailing],
    )
    if agreed:
        turns = [
            replace(
                t,
                action=_with_conversation(t.action, agreed),
                rejected_before=[_with_conversation(r, agreed) for r in t.rejected_before],
            )
            for t in turns
        ]
        trailing = [_with_conversation(r, agreed) for r in trailing]
    return History(timeline_id, turns, trailing)


def explain_event(tx: Transaction, event_id: str) -> Explanation:
    """The causal chain from `event_id` back to the Action that started it, ordered root first."""
    chain_rows: list[dict[str, Any]] = []
    current = event_id
    while True:
        rows = tx.execute(
            "MATCH (e:Event {id: $id})-[:CAUSED_BY]->(c) "
            "OPTIONAL MATCH (e)-[:ORIGINATED_IN]->(origin:Event) "
            "RETURN e.id AS id, e.type AS type, e.summary AS summary, c.id AS cause, labels(c) AS labels, "
            "e.chance_json AS chance, origin.id AS origin, origin.summary AS origin_summary",
            {"id": current},
        )
        if not rows:
            raise UnknownEvent(event_id)
        chain_rows.append(rows[0])
        if "Action" in rows[0]["labels"]:
            break
        current = rows[0]["cause"]
    chain_rows.reverse()
    changes = changes_by_event(tx, [row["id"] for row in chain_rows])
    chain = [_event(row, changes) for row in chain_rows]
    [a] = tx.execute(f"MATCH (a:Action {{id: $id}}) RETURN {ACTION_FIELDS}", {"id": chain[0].cause})
    action = _with_conversation(action_record(a), agreed_in(tx, [a["id"]]))
    return Explanation(event_id, action, chain, highlight(chain))


def _event(row: dict[str, Any], changes: dict[str, list[AppliedChange]]) -> CascadeEvent:
    origin = EventReference(row["origin"], row["origin_summary"]) if row["origin"] is not None else None
    return CascadeEvent(
        row["id"], row["type"], row["summary"], row["cause"], changes.get(row["id"], []),
        chance_from_json(row["chance"]), origin,
    )


# What every read of an Action node `a` returns, for action_record() and rejected_record().
ACTION_FIELDS = "a.id AS id, a.type AS type, a.params_json AS params, a.input_text AS input_text, a.actor AS actor"


def action_record(row: dict[str, Any]) -> ActionRecord:
    return ActionRecord(row["id"], row["type"], json.loads(row["params"]), row["input_text"], _actor(row))


def rejected_record(row: dict[str, Any]) -> RejectedRecord:
    return RejectedRecord(
        row["id"], row["type"], json.loads(row["params"]), row["input_text"], _actor(row), json.loads(row["reasons"])
    )


def agreed_in(tx: Transaction, action_ids: list[str]) -> dict[str, str]:
    """The Conversation each of these Actions was agreed in, by Action id. Actions agreed in none are absent."""
    rows = tx.execute(
        "MATCH (a:Action)-[:AGREED_IN]->(c:Conversation) WHERE a.id IN $ids RETURN a.id AS action, c.id AS conversation",
        {"ids": action_ids},
    )
    return {r["action"]: r["conversation"] for r in rows}


def _with_conversation[R: (ActionRecord, RejectedRecord)](record: R, agreed: dict[str, str]) -> R:
    return replace(record, conversation_id=agreed[record.id]) if record.id in agreed else record


def _actor(row: dict[str, Any]) -> str:
    # Actions recorded before Actions had actors carry none; they were all the Participant's.
    return row["actor"] or PARTICIPANT


def changes_by_event(tx: Transaction, event_ids: list[str]) -> dict[str, list[AppliedChange]]:
    """Rebuild each Event's changes from its AFFECTED links (the mirrored end of a link is skipped)."""
    rows = tx.execute(
        "MATCH (e:Event)-[r:AFFECTED]->(n:Entity) WHERE e.id IN $ids AND r.mirror IS NULL "
        "RETURN e.id AS event, n.uid AS entity, r.kind AS kind, r.property AS property, "
        "r.before AS before, r.after AS after, r.relationship_id AS rel, r.n AS n ORDER BY event, n",
        {"ids": event_ids},
    )
    out: dict[str, list[AppliedChange]] = {}
    for r in rows:
        out.setdefault(r["event"], []).append(
            AppliedChange(r["kind"], r["entity"], r["property"], r["before"], r["after"], r["rel"])
        )
    return out


def chance_from_json(raw: str | None) -> list[ChanceOutcome]:
    return [ChanceOutcome(**c) for c in json.loads(raw)] if raw else []
