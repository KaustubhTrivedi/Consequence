"""A Timeline's world: its entity subgraph, how it is created and how the engine and Scenarios read it."""

import random
import re
from collections.abc import Callable, Iterable
from typing import Any

import relate

from consequence.graph_store import Transaction
from consequence.results import ChanceOutcome, EntityView, EventReference, RelationshipView, UnknownTimeline, WorldView
from consequence.scenario import PARTICIPANT, EntitySpec, EventSpec, RelationshipSpec
from consequence.timelines import lineage, turn_count
from consequence.schema import check_entity_label, check_identifier, check_relationship_type, public_props


def create_world(
    tx: Transaction, timeline_id: str, entities: Iterable[EntitySpec], relationships: Iterable[RelationshipSpec]
) -> None:
    """Create a Timeline's entities and the relationships between them, in the order given.

    Used for a Run's initial world and for a Branch's copy of its parent's world (ADR-0003).
    """
    for e in entities:
        check_entity_label(e.label)
        try:
            tx.execute(
                f"CREATE (n:Entity:{e.label}) SET n = $props, n.uid = $uid, n.timeline_id = $t",
                {"props": e.props, "uid": e.uid, "t": timeline_id},
            )
        except relate.IntegrityError as err:
            raise ValueError(f"duplicate entity uid {e.uid!r}") from err
    for r in relationships:
        check_relationship_type(r.type)
        created = tx.execute(
            "MATCH (s:Entity {uid: $s, timeline_id: $t}), (d:Entity {uid: $d, timeline_id: $t}) "
            f"CREATE (s)-[:{r.type}]->(d) RETURN 1 AS ok",
            {"s": r.source, "d": r.target, "t": timeline_id},
        )
        if not created:
            raise ValueError(f"relationship {r.type} links unknown entity {r.source!r} or {r.target!r}")


def read_world(tx: Transaction, timeline_id: str) -> WorldView:
    if not tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.id AS id", {"t": timeline_id}):
        raise UnknownTimeline(timeline_id)
    nodes = tx.execute(
        "MATCH (n:Entity {timeline_id: $t}) "
        "RETURN n.uid AS uid, labels(n) AS labels, properties(n) AS props ORDER BY uid",
        {"t": timeline_id},
    )
    rels = tx.execute(
        "MATCH (s:Entity {timeline_id: $t})-[r]->(d:Entity {timeline_id: $t}) "
        "RETURN elementId(r) AS id, s.uid AS s, type(r) AS type, d.uid AS d ORDER BY s, type, d, id",
        {"t": timeline_id},
    )
    entities = [
        EntityView(id=row["uid"], label=entity_label(row["labels"]), props=public_props(row["props"]))
        for row in nodes
    ]
    relationships = [
        RelationshipView(id=row["id"], type=row["type"], source=row["s"], target=row["d"])
        for row in rels
    ]
    return WorldView(timeline_id, entities, relationships, turn_count(tx, timeline_id))


# Cypher clauses that write or call out. Scenario queries may only read.
_WRITES = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|CALL|LOAD|FOREACH)\b", re.IGNORECASE)


def entity_label(labels: list[str]) -> str:
    """An entity node's Scenario label: the one besides `Entity`."""
    return next(lbl for lbl in labels if lbl != "Entity")


class TimelineReader:
    """WorldReader over one Timeline, inside the current transaction."""

    def __init__(
        self,
        tx: Transaction,
        timeline_id: str,
        sim_time: int = 0,
        rng: random.Random | None = None,
        actor: str = PARTICIPANT,
        conversation: str | None = None,
    ) -> None:
        self._tx = tx
        self._t = timeline_id
        self.sim_time = sim_time
        # The Turn's actor; the Participant outside a Turn.
        self.actor = actor
        # The Conversation the Turn's Action was agreed in; None outside a call or a Turn.
        self.conversation = conversation
        self._rng = rng
        self._chances: list[ChanceOutcome] = []
        self._drawing = False

    def drawing(self, fn: Callable[..., list[EventSpec]], *args: Any) -> list[EventSpec]:
        """Call an effect or Rule, the only places `chance` may be used."""
        self._drawing = True
        try:
            return fn(*args)
        finally:
            self._drawing = False

    def latest_event(self, event_type: str, affected: str) -> EventReference | None:
        for timeline, first, last in reversed(lineage(self._tx, self._t)):
            rows = self._tx.execute(
                "MATCH (e:Event {type: $type})-[:IN_TURN]->(turn:Turn)-[:IN_TIMELINE]->(:Timeline {id: $t}) "
                "MATCH (e)-[:AFFECTED]->(:Entity {uid: $uid}) "
                "WHERE turn.number >= $first AND turn.number <= $last "
                "RETURN e.id AS id, e.summary AS summary ORDER BY turn.number DESC, e.seq DESC LIMIT 1",
                {"type": event_type, "t": timeline, "uid": affected, "first": first,
                 "last": 10**9 if last is None else last},
            )
            if rows:
                return EventReference(rows[0]["id"], rows[0]["summary"])
        return None

    def chance(self, probability: float, label: str) -> bool:
        """Roll the Turn's seeded RNG: True with this probability. The outcome is recorded on the Event that follows,
        or on a `chance_resolved` Event when the effect or Rule produces none."""
        if self._rng is None or not self._drawing:
            raise RuntimeError("chance is only available inside effects and Rules")
        if not 0 <= probability <= 1:
            raise ValueError(f"probability must be between 0 and 1, got {probability}")
        roll = self._rng.random()
        outcome = ChanceOutcome(label, probability, roll, roll < probability)
        self._chances.append(outcome)
        return outcome.happened

    def take_chances(self) -> list[ChanceOutcome]:
        """The outcomes rolled since the last call, in draw order."""
        taken, self._chances = self._chances, []
        return taken

    def query(self, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """A read-only Cypher query with `$t` bound to this Timeline's id. Raises ValueError for a query that writes."""
        if _WRITES.search(cypher):
            raise ValueError("Scenario queries are read-only: change the world by returning Events")
        return self._tx.execute(cypher, {**(params or {}), "t": self._t})

    def entity(self, uid: str) -> dict[str, Any] | None:
        rows = self._tx.execute(
            "MATCH (n:Entity {uid: $u, timeline_id: $t}) RETURN properties(n) AS props",
            {"u": uid, "t": self._t},
        )
        return public_props(rows[0]["props"]) if rows else None

    def entities(self, label: str) -> dict[str, dict[str, Any]]:
        check_identifier(label, "entity label")
        rows = self._tx.execute(
            f"MATCH (n:Entity:{label} {{timeline_id: $t}}) RETURN n.uid AS uid, properties(n) AS props ORDER BY uid",
            {"t": self._t},
        )
        return {r["uid"]: public_props(r["props"]) for r in rows}

    def related(self, uid: str, rel_type: str, *, incoming: bool = False) -> list[str]:
        check_identifier(rel_type, "relationship type")
        pattern = (
            f"(o:Entity {{timeline_id: $t}})-[:{rel_type}]->(n:Entity {{uid: $u, timeline_id: $t}})"
            if incoming
            else f"(n:Entity {{uid: $u, timeline_id: $t}})-[:{rel_type}]->(o:Entity {{timeline_id: $t}})"
        )
        rows = self._tx.execute(f"MATCH {pattern} RETURN o.uid AS uid ORDER BY uid", {"u": uid, "t": self._t})
        return [r["uid"] for r in rows]
