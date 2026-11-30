"""The engine's public interface: domain-independent simulation over Relate."""

import re
from dataclasses import dataclass
from typing import Any

import relate

from consequence.graph_store import GraphStore, Transaction
from consequence.scenario import Scenario

# Properties every entity node carries for the engine, never shown as world state.
_ENGINE_PROPS = ("uid", "timeline_id")
# Labels and relationship types the engine owns; a Scenario may not use them.
_ENGINE_LABELS = {"Entity", "Run", "Timeline", "Turn", "Action", "Event", "ScoreLine"}
_ENGINE_RELATIONSHIPS = {
    "HAS_TIMELINE", "FORKED_FROM", "IN_TIMELINE", "NEXT", "STARTED_BY", "ATTEMPTED_IN",
    "IN_TURN", "CAUSED_BY", "AFFECTED", "SCORED", "EVIDENCED_BY",
}
# Scenario labels and relationship types are interpolated into Cypher (it cannot
# parameterize them), so they must be plain identifiers.
_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def _check_identifier(name: str, kind: str) -> str:
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError(f"invalid {kind} {name!r}: use letters, digits and underscores")
    return name


class UnknownTimeline(LookupError):
    """No Timeline has the given id."""


@dataclass(frozen=True)
class RunStarted:
    run_id: str
    timeline_id: str


@dataclass(frozen=True)
class EntityView:
    id: str
    label: str
    props: dict[str, Any]


@dataclass(frozen=True)
class RelationshipView:
    id: str
    type: str
    source: str
    target: str


@dataclass(frozen=True)
class WorldView:
    timeline_id: str
    entities: list[EntityView]
    relationships: list[RelationshipView]


class Engine:
    def __init__(self, store: GraphStore, scenario: Scenario) -> None:
        self._store = store
        self._scenario = scenario
        store.run(_ensure_schema)

    def start_run(self, seed: int) -> RunStarted:
        world = self._scenario.build_world()

        def create(tx: Transaction) -> RunStarted:
            # Sequential ids keep regenerated stores identical (no random ids).
            [row] = tx.execute("MATCH (r:Run) RETURN count(r) AS n")
            run_id = f"run-{row['n'] + 1}"
            timeline_id = f"{run_id}-t1"
            tx.execute(
                "CREATE (r:Run {id: $run, scenario: $scenario, seed: $seed})"
                "-[:HAS_TIMELINE]->(:Timeline {id: $timeline, name: 'Main', status: 'active'})",
                {"run": run_id, "scenario": self._scenario.name, "seed": seed, "timeline": timeline_id},
            )
            for e in world.entities:
                _check_identifier(e.label, "entity label")
                if e.label in _ENGINE_LABELS:
                    raise ValueError(f"entity label {e.label!r} is reserved by the engine")
                try:
                    tx.execute(
                        f"CREATE (n:Entity:{e.label}) SET n = $props, n.uid = $uid, n.timeline_id = $t",
                        {"props": e.props, "uid": e.uid, "t": timeline_id},
                    )
                except relate.IntegrityError as err:
                    raise ValueError(f"duplicate entity uid {e.uid!r}") from err
            for r in world.relationships:
                _check_identifier(r.type, "relationship type")
                if r.type in _ENGINE_RELATIONSHIPS:
                    raise ValueError(f"relationship type {r.type!r} is reserved by the engine")
                created = tx.execute(
                    "MATCH (s:Entity {uid: $s, timeline_id: $t}), (d:Entity {uid: $d, timeline_id: $t}) "
                    f"CREATE (s)-[:{r.type}]->(d) RETURN 1 AS ok",
                    {"s": r.source, "d": r.target, "t": timeline_id},
                )
                if not created:
                    raise ValueError(f"relationship {r.type} links unknown entity {r.source!r} or {r.target!r}")
            return RunStarted(run_id, timeline_id)

        return self._store.run(create)

    def world_view(self, timeline_id: str) -> WorldView:
        def read(tx: Transaction) -> WorldView:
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
                EntityView(
                    id=row["uid"],
                    label=next(lbl for lbl in row["labels"] if lbl != "Entity"),
                    props={k: v for k, v in row["props"].items() if k not in _ENGINE_PROPS},
                )
                for row in nodes
            ]
            relationships = [
                RelationshipView(id=row["id"], type=row["type"], source=row["s"], target=row["d"])
                for row in rels
            ]
            return WorldView(timeline_id, entities, relationships)

        return self._store.run(read)


def _ensure_schema(tx: Transaction) -> None:
    tx.execute(
        "CREATE CONSTRAINT entity_identity IF NOT EXISTS "
        "FOR (e:Entity) REQUIRE (e.uid, e.timeline_id) IS UNIQUE"
    )
    tx.execute("CREATE CONSTRAINT run_id IF NOT EXISTS FOR (r:Run) REQUIRE r.id IS UNIQUE")
    tx.execute("CREATE CONSTRAINT timeline_id IF NOT EXISTS FOR (t:Timeline) REQUIRE t.id IS UNIQUE")
