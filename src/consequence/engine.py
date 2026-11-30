"""The engine's public interface: domain-independent simulation over Relate."""

import json
import re
from collections import deque
from dataclasses import dataclass
from typing import Any, Literal

import relate
from pydantic import ValidationError

from consequence.graph_store import GraphStore, Transaction
from consequence.scenario import (
    EventSpec,
    Link,
    Scenario,
    SetProperty,
    SuggestedAction,
    Unlink,
)

DEFAULT_CASCADE_LIMIT = 50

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


class _Refused(Exception):
    """Raised inside a Turn's transaction to roll it back; carries the reasons."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons


class CascadeLimitExceeded(RuntimeError):
    """A Cascade ran past the limit. An engine fault, not a Rejected Action: nothing is persisted."""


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


@dataclass(frozen=True)
class AppliedChange:
    """One recorded change. `set`: a property of `entity`. `link`/`unlink`: a relationship of
    type `property` from `entity` to the uid in `after`/`before`."""

    kind: str
    entity: str
    property: str
    before: Any
    after: Any
    relationship_id: str | None = None


@dataclass(frozen=True)
class CascadeEvent:
    id: str
    type: str
    summary: str
    cause: str
    changes: list[AppliedChange]


@dataclass(frozen=True)
class Accepted:
    turn: int
    action_id: str
    cascade: list[CascadeEvent]
    # Entity uids and relationship ids touched by the Cascade, in causal order.
    highlight: list[str]
    status: Literal["accepted"] = "accepted"


@dataclass(frozen=True)
class Rejected:
    """An Action the world refused. It is recorded with its reasons and changes nothing else."""

    action_id: str
    reasons: list[str]
    status: Literal["rejected"] = "rejected"


class Engine:
    def __init__(
        self, store: GraphStore, scenario: Scenario, cascade_limit: int = DEFAULT_CASCADE_LIMIT
    ) -> None:
        self._store = store
        self._scenario = scenario
        self._cascade_limit = cascade_limit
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

    def suggested_actions(self, timeline_id: str) -> list[SuggestedAction]:
        def read(tx: Transaction) -> list[SuggestedAction]:
            _require_timeline(tx, timeline_id)
            return self._scenario.suggested_actions(_Reader(tx, timeline_id))

        return self._store.run(read)

    def submit(
        self, timeline_id: str, action_type: str, params: dict[str, Any], input_text: str | None = None
    ) -> Accepted | Rejected:
        """Run one Turn: schema check, preconditions, effect, then Rules breadth-first until the Cascade is done.

        The Turn runs in one transaction, so a failure persists nothing. A schema or precondition
        failure is a Rejected Action, recorded in a separate write. Anything else that raises
        (an effect, a Rule, the Cascade limit) is an engine fault and propagates unrecorded.
        """
        kind = next((a for a in self._scenario.action_types if a.name == action_type), None)
        if kind is None:
            return self._reject(timeline_id, action_type, params, input_text, [f"unknown action type {action_type!r}"])
        try:
            validated = kind.params.model_validate(params)
        except ValidationError as err:
            reasons = [".".join(str(p) for p in e["loc"]) + f": {e['msg']}" for e in err.errors()]
            return self._reject(timeline_id, action_type, params, input_text, reasons)

        def turn(tx: Transaction) -> Accepted:
            _require_timeline(tx, timeline_id)
            reader = _Reader(tx, timeline_id)
            if reasons := kind.preconditions(reader, validated):
                raise _Refused(reasons)
            recorder = _TurnRecorder(tx, timeline_id, self._cascade_limit)
            recorder.start(action_type, validated.model_dump(mode="json"), input_text)

            queue: deque[tuple[EventSpec, str]] = deque()
            for spec in kind.effect(reader, validated):
                queue.append((spec, recorder.record(spec, recorder.action_id)))
            while queue:
                spec, event_id = queue.popleft()
                for rule in self._scenario.rules:
                    if rule.on != spec.type:
                        continue
                    for produced in rule.react(reader, spec):
                        queue.append((produced, recorder.record(produced, event_id)))
            return recorder.result()

        try:
            return self._store.run(turn)
        except _Refused as refused:
            # The attempt has rolled back; recording it is a separate write.
            return self._reject(
                timeline_id, action_type, validated.model_dump(mode="json"), input_text, refused.reasons
            )

    def _reject(
        self, timeline_id: str, action_type: str, params: dict[str, Any], input_text: str | None, reasons: list[str]
    ) -> Rejected:
        def record(tx: Transaction) -> Rejected:
            _require_timeline(tx, timeline_id)
            [row] = tx.execute(
                "MATCH (a:Action {status: 'rejected'})-[:ATTEMPTED_IN]->(:Timeline {id: $t}) RETURN count(a) AS n",
                {"t": timeline_id},
            )
            [turns] = tx.execute(
                "MATCH (turn:Turn)-[:IN_TIMELINE]->(:Timeline {id: $t}) RETURN count(turn) AS n", {"t": timeline_id}
            )
            action_id = f"{timeline_id}-rej-{row['n'] + 1}"
            action = {
                "id": action_id,
                "type": action_type,
                "params_json": json.dumps(params, sort_keys=True, default=str),
                "status": "rejected",
                "reason": "; ".join(reasons),
            }
            if input_text is not None:
                action["input_text"] = input_text
            tx.execute(
                "MATCH (tl:Timeline {id: $t}) "
                "CREATE (a:Action $action)-[:ATTEMPTED_IN {after_turn: $after}]->(tl)",
                {"t": timeline_id, "action": action, "after": turns["n"]},
            )
            return Rejected(action_id, reasons)

        return self._store.run(record)


def _require_timeline(tx: Transaction, timeline_id: str) -> None:
    if not tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.id AS id", {"t": timeline_id}):
        raise UnknownTimeline(timeline_id)


class _Reader:
    """WorldReader over one Timeline, inside the current transaction."""

    def __init__(self, tx: Transaction, timeline_id: str) -> None:
        self._tx = tx
        self._t = timeline_id

    def entity(self, uid: str) -> dict[str, Any] | None:
        rows = self._tx.execute(
            "MATCH (n:Entity {uid: $u, timeline_id: $t}) RETURN properties(n) AS props",
            {"u": uid, "t": self._t},
        )
        return _public(rows[0]["props"]) if rows else None

    def entities(self, label: str) -> dict[str, dict[str, Any]]:
        _check_identifier(label, "entity label")
        rows = self._tx.execute(
            f"MATCH (n:Entity:{label} {{timeline_id: $t}}) RETURN n.uid AS uid, properties(n) AS props ORDER BY uid",
            {"t": self._t},
        )
        return {r["uid"]: _public(r["props"]) for r in rows}

    def related(self, uid: str, rel_type: str, *, incoming: bool = False) -> list[str]:
        _check_identifier(rel_type, "relationship type")
        pattern = (
            f"(o:Entity {{timeline_id: $t}})-[:{rel_type}]->(n:Entity {{uid: $u, timeline_id: $t}})"
            if incoming
            else f"(n:Entity {{uid: $u, timeline_id: $t}})-[:{rel_type}]->(o:Entity {{timeline_id: $t}})"
        )
        rows = self._tx.execute(f"MATCH {pattern} RETURN o.uid AS uid ORDER BY uid", {"u": uid, "t": self._t})
        return [r["uid"] for r in rows]


def _public(props: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in props.items() if k not in _ENGINE_PROPS}


class _TurnRecorder:
    """Applies Events' changes and records the Turn's history in the graph (ADR-0001)."""

    def __init__(self, tx: Transaction, timeline_id: str, limit: int) -> None:
        self._tx = tx
        self._t = timeline_id
        self._limit = limit
        self._events: list[CascadeEvent] = []
        self._reader = _Reader(tx, timeline_id)

    def start(self, action_type: str, params: dict[str, Any], input_text: str | None) -> None:
        tx, t = self._tx, self._t
        [row] = tx.execute(
            "MATCH (turn:Turn)-[:IN_TIMELINE]->(:Timeline {id: $t}) RETURN count(turn) AS n", {"t": t}
        )
        self.number = row["n"] + 1
        [row] = tx.execute(
            "MATCH (e:Event)-[:IN_TURN]->(:Turn)-[:IN_TIMELINE]->(:Timeline {id: $t}) RETURN count(e) AS n",
            {"t": t},
        )
        self._event_base = row["n"]
        self.turn_id = f"{t}-turn-{self.number}"
        self.action_id = f"{t}-act-{self.number}"
        action = {
            "id": self.action_id,
            "type": action_type,
            "params_json": json.dumps(params, sort_keys=True),
            "status": "accepted",
        }
        if input_text is not None:
            action["input_text"] = input_text
        tx.execute(
            "MATCH (tl:Timeline {id: $t}) "
            "CREATE (turn:Turn {id: $turn, number: $n})-[:IN_TIMELINE]->(tl), "
            "(turn)-[:STARTED_BY]->(a:Action $action)",
            {"t": t, "turn": self.turn_id, "n": self.number, "action": action},
        )
        if self.number > 1:
            tx.execute(
                "MATCH (prev:Turn {id: $prev}), (turn:Turn {id: $turn}) CREATE (prev)-[:NEXT]->(turn)",
                {"prev": f"{t}-turn-{self.number - 1}", "turn": self.turn_id},
            )

    def record(self, spec: EventSpec, cause_id: str) -> str:
        """Apply `spec`'s changes, store it with its cause and AFFECTED links, and return its id."""
        if len(self._events) >= self._limit:
            raise CascadeLimitExceeded(f"cascade exceeded {self._limit} events")
        seq = len(self._events) + 1
        event_id = f"{self._t}-ev-{self._event_base + seq}"
        applied = [self._apply(change) for change in spec.changes]
        cause_label = "Action" if cause_id == self.action_id else "Event"
        self._tx.execute(
            f"MATCH (turn:Turn {{id: $turn}}), (cause:{cause_label} {{id: $cause}}) "
            "CREATE (e:Event {id: $id, type: $type, summary: $summary, seq: $seq}), "
            "(e)-[:IN_TURN]->(turn), (e)-[:CAUSED_BY]->(cause)",
            {
                "turn": self.turn_id,
                "cause": cause_id,
                "id": event_id,
                "type": spec.type,
                "summary": spec.summary,
                "seq": seq,
            },
        )
        for a in applied:
            props = {"property": a.property}
            if a.before is not None:
                props["before"] = a.before
            if a.after is not None:
                props["after"] = a.after
            self._affect(event_id, a.entity, props)
            if a.kind != "set":
                # A relationship change affects both ends; each end records the other one.
                other = a.after if a.kind == "link" else a.before
                swapped = {"property": a.property, "before" if a.kind == "unlink" else "after": a.entity}
                if other != a.entity:
                    self._affect(event_id, other, swapped)
        self._events.append(CascadeEvent(event_id, spec.type, spec.summary, cause_id, applied))
        return event_id

    def _affect(self, event_id: str, uid: str, props: dict[str, Any]) -> None:
        self._tx.execute(
            "MATCH (e:Event {id: $id}), (n:Entity {uid: $uid, timeline_id: $t}) "
            "CREATE (e)-[:AFFECTED $props]->(n)",
            {"id": event_id, "uid": uid, "t": self._t, "props": props},
        )

    def _apply(self, change: SetProperty | Link | Unlink) -> AppliedChange:
        tx, t = self._tx, self._t
        match change:
            case SetProperty(entity, prop, value):
                if prop in _ENGINE_PROPS:
                    raise ValueError(f"property {prop!r} is reserved by the engine")
                current = self._reader.entity(entity)
                if current is None:
                    raise ValueError(f"cannot set a property of unknown entity {entity!r}")
                tx.execute(
                    "MATCH (n:Entity {uid: $u, timeline_id: $t}) SET n += $props",
                    {"u": entity, "t": t, "props": {prop: value}},
                )
                return AppliedChange("set", entity, prop, current.get(prop), value)
            case Link(rel_type, source, target):
                _check_identifier(rel_type, "relationship type")
                if rel_type in _ENGINE_RELATIONSHIPS:
                    raise ValueError(f"relationship type {rel_type!r} is reserved by the engine")
                rows = tx.execute(
                    "MATCH (s:Entity {uid: $s, timeline_id: $t}), (d:Entity {uid: $d, timeline_id: $t}) "
                    f"CREATE (s)-[r:{rel_type}]->(d) RETURN elementId(r) AS id",
                    {"s": source, "d": target, "t": t},
                )
                if not rows:
                    raise ValueError(f"cannot link unknown entity {source!r} or {target!r}")
                return AppliedChange("link", source, rel_type, None, target, rows[0]["id"])
            case Unlink(rel_type, source, target):
                _check_identifier(rel_type, "relationship type")
                if rel_type in _ENGINE_RELATIONSHIPS:
                    raise ValueError(f"relationship type {rel_type!r} is reserved by the engine")
                rows = tx.execute(
                    "MATCH (s:Entity {uid: $s, timeline_id: $t})"
                    f"-[r:{rel_type}]->(d:Entity {{uid: $d, timeline_id: $t}}) "
                    "DELETE r RETURN 1 AS ok",
                    {"s": source, "d": target, "t": t},
                )
                if not rows:
                    raise ValueError(f"no {rel_type} relationship from {source!r} to {target!r} to remove")
                return AppliedChange("unlink", source, rel_type, target, None)

    def result(self) -> Accepted:
        highlight: list[str] = []
        for event in self._events:
            for c in event.changes:
                if c.kind == "set":
                    ids = [c.entity]
                elif c.kind == "link":
                    ids = [c.entity, c.relationship_id, c.after]
                else:
                    ids = [c.entity, c.before]
                highlight.extend(i for i in ids if i is not None and i not in highlight)
        return Accepted(self.number, self.action_id, self._events, highlight)


def _ensure_schema(tx: Transaction) -> None:
    tx.execute(
        "CREATE CONSTRAINT entity_identity IF NOT EXISTS "
        "FOR (e:Entity) REQUIRE (e.uid, e.timeline_id) IS UNIQUE"
    )
    tx.execute("CREATE CONSTRAINT run_id IF NOT EXISTS FOR (r:Run) REQUIRE r.id IS UNIQUE")
    tx.execute("CREATE CONSTRAINT timeline_id IF NOT EXISTS FOR (t:Timeline) REQUIRE t.id IS UNIQUE")
    for label in ("Turn", "Action", "Event"):
        tx.execute(f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE")
