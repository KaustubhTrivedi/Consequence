"""The engine's public interface: domain-independent simulation over Relate."""

import hashlib
import json
import random
import re
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

import relate
from pydantic import ValidationError

from consequence.graph_store import GraphStore, Transaction
from consequence.scenario import (
    CHANCE_RESOLVED,
    CLOCK_ADVANCED,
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


class UnknownRun(LookupError):
    """No Run has the given id."""


class InvalidForkPoint(ValueError):
    """The Turn to fork from does not exist in the Timeline's history."""


class UnknownEvent(LookupError):
    """No Event has the given id."""


class TimelineEnded(RuntimeError):
    """The Timeline's End Condition or turn cap was reached, so it accepts no more Actions."""


class IncomparableTimelines(ValueError):
    """The two Timelines belong to different Runs, so they share no history to compare against."""


class _Refused(Exception):
    """Raised inside a Turn's transaction to roll it back; carries the reasons."""

    def __init__(self, reasons: list[str], params: dict[str, Any] | None = None) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons
        # The parameters to record the Rejected Action with, when they differ from the validated ones.
        self.params = params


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
class ChanceOutcome:
    """One seeded chance an Event depended on: its probability, the roll, and whether it came off."""

    label: str
    probability: float
    roll: float
    happened: bool


@dataclass(frozen=True)
class CascadeEvent:
    id: str
    type: str
    summary: str
    cause: str
    changes: list[AppliedChange]
    # The chance outcomes that decided this Event, in draw order; empty for a deterministic Event.
    chance: list[ChanceOutcome] = field(default_factory=list)


@dataclass(frozen=True)
class Accepted:
    turn: int
    action_id: str
    cascade: list[CascadeEvent]
    # Entity uids and relationship ids touched by the Cascade, in causal order.
    highlight: list[str]
    # Simulated time after this Turn, and whether it ended the Timeline (and why).
    sim_time: int
    ended: bool
    end_reason: str | None
    status: Literal["accepted"] = "accepted"


@dataclass(frozen=True)
class Rejected:
    """An Action the world refused. It is recorded with its reasons and changes nothing else."""

    action_id: str
    reasons: list[str]
    status: Literal["rejected"] = "rejected"


@dataclass(frozen=True)
class ActionRecord:
    """An accepted Action as recorded: its validated type and parameters, plus the input it came from."""

    id: str
    type: str
    params: dict[str, Any]
    input_text: str | None


@dataclass(frozen=True)
class RejectedRecord:
    id: str
    type: str
    params: dict[str, Any]
    input_text: str | None
    reasons: list[str]


@dataclass(frozen=True)
class TimelineStatus:
    timeline_id: str
    status: Literal["active", "ended"]
    # Minutes of simulated time elapsed, and the Turns taken so far.
    sim_time: int
    turn: int
    turn_cap: int
    turns_remaining: int
    end_reason: str | None
    run_id: str


@dataclass(frozen=True)
class BranchCreated:
    """A new Branch. `timeline_id` is the Branch, `parent_id` the Timeline it was taken from after `at_turn`."""

    run_id: str
    timeline_id: str
    parent_id: str
    at_turn: int


@dataclass(frozen=True)
class TimelineNode:
    """One Timeline in a Run's tree. `parent_id` and `fork_turn` are None for the Run's first Timeline."""

    id: str
    name: str
    parent_id: str | None
    fork_turn: int | None
    status: Literal["active", "ended"]
    turn: int
    end_reason: str | None


@dataclass(frozen=True)
class RunView:
    run_id: str
    scenario: str
    seed: int
    # In creation order: the first Timeline, then each Branch.
    timelines: list[TimelineNode]


@dataclass(frozen=True)
class TurnRecord:
    number: int
    # Simulated time at the end of the Turn.
    sim_time: int
    action: ActionRecord
    cascade: list[CascadeEvent]
    # Rejected Actions attempted after the previous Turn and before this one.
    rejected_before: list[RejectedRecord]


@dataclass(frozen=True)
class History:
    timeline_id: str
    turns: list[TurnRecord]
    # Rejected Actions attempted after the last Turn.
    rejected_after: list[RejectedRecord]


@dataclass(frozen=True)
class ScoreLine:
    """One Objective's result. `evidence` are Event ids; `highlight` the entity and relationship ids they touched."""

    objective: str
    points: int
    max: int
    explanation: str
    evidence: list[str]
    highlight: list[str]


@dataclass(frozen=True)
class Score:
    """The Timeline's Score by Objective. Provisional while the Timeline is active: not stored, may still change."""

    timeline_id: str
    lines: list[ScoreLine]
    total: int
    max: int
    provisional: bool


@dataclass(frozen=True)
class ScoreDelta:
    """One Objective in both Timelines. `delta` is B minus A."""

    objective: str
    a: int
    b: int
    delta: int
    max: int


@dataclass(frozen=True)
class ScoreDifference:
    """The two Scores side by side. Provisional if either Timeline is still running."""

    total_a: int
    total_b: int
    delta: int
    max: int
    provisional: bool
    lines: list[ScoreDelta]


@dataclass(frozen=True)
class PropertyDifference:
    """An entity property's final value in each Timeline (None where the property is absent)."""

    property: str
    a: Any
    b: Any


@dataclass(frozen=True)
class RelationshipDifference:
    """A relationship one Timeline has more of than the other. `id` is its relationship id in that Timeline."""

    type: str
    source: str
    target: str
    only_in: Literal["a", "b"]
    id: str


@dataclass(frozen=True)
class EntityDifference:
    """An entity whose final properties or relationships differ, with the diverging Events that touched it."""

    id: str
    label: str
    properties: list[PropertyDifference]
    relationships: list[RelationshipDifference]
    events_a: list[str]
    events_b: list[str]


@dataclass(frozen=True)
class DivergingEvent:
    """An Event after the shared Turn that touched an entity ending up different. `entities` are those entities."""

    id: str
    turn: int
    type: str
    summary: str
    entities: list[str]
    highlight: list[str]


@dataclass(frozen=True)
class Comparison:
    """Timeline B against Timeline A: the Score difference first, then the graph difference that explains it."""

    a: str
    b: str
    run_id: str
    # The last Turn the two Timelines share; 0 if they share none (they diverge from the initial world).
    shared_turn: int
    score: ScoreDifference
    entities: list[EntityDifference]
    # Diverging Events in each Timeline, in Turn order.
    events_a: list[DivergingEvent]
    events_b: list[DivergingEvent]
    # Entity ids and (per Timeline) relationship ids to highlight in that Timeline's graph.
    highlight_a: list[str]
    highlight_b: list[str]


@dataclass(frozen=True)
class Explanation:
    event_id: str
    action: ActionRecord
    # Events from the one the Action started down to `event_id`.
    chain: list[CascadeEvent]
    highlight: list[str]


class Engine:
    def __init__(
        self, store: GraphStore, scenario: Scenario, cascade_limit: int = DEFAULT_CASCADE_LIMIT
    ) -> None:
        self._store = store
        self._scenario = scenario
        self._cascade_limit = cascade_limit
        store.run(_ensure_schema)

    @property
    def scenario(self) -> Scenario:
        return self._scenario

    def start_run(self, seed: int) -> RunStarted:
        world = self._scenario.build_world()

        def create(tx: Transaction) -> RunStarted:
            # Sequential ids keep regenerated stores identical (no random ids).
            [row] = tx.execute("MATCH (r:Run) RETURN count(r) AS n")
            run_id = f"run-{row['n'] + 1}"
            timeline_id = f"{run_id}-t1"
            tx.execute(
                "CREATE (r:Run {id: $run, scenario: $scenario, seed: $seed})"
                "-[:HAS_TIMELINE]->(:Timeline {id: $timeline, name: 'Main', status: 'active', turn_cap: $cap, seq: 1, fork_turn: 0})",
                {
                    "run": run_id,
                    "scenario": self._scenario.name,
                    "seed": seed,
                    "timeline": timeline_id,
                    "cap": self._scenario.turn_cap,
                },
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

    def timeline_status(self, timeline_id: str) -> TimelineStatus:
        """Whether the Timeline is still running, the simulated time, and how many Turns are left."""

        def read(tx: Transaction) -> TimelineStatus:
            rows = tx.execute(
                "MATCH (r:Run)-[:HAS_TIMELINE]->(t:Timeline {id: $t}) "
                "RETURN t.status AS status, t.end_reason AS reason, t.turn_cap AS cap, r.id AS run",
                {"t": timeline_id},
            )
            if not rows:
                raise UnknownTimeline(timeline_id)
            turns = _turn_count(tx, timeline_id)
            ended = rows[0]["status"] == "ended"
            return TimelineStatus(
                timeline_id,
                rows[0]["status"],
                turns * self._scenario.clock_step,
                turns,
                rows[0]["cap"],
                0 if ended else max(0, rows[0]["cap"] - turns),
                rows[0]["reason"],
                rows[0]["run"],
            )

        return self._store.run(read)

    def run_view(self, run_id: str) -> RunView:
        """The Run's Timeline tree: each Timeline with its parent, fork Turn and status."""

        def read(tx: Transaction) -> RunView:
            runs = tx.execute("MATCH (r:Run {id: $r}) RETURN r.scenario AS scenario, r.seed AS seed", {"r": run_id})
            if not runs:
                raise UnknownRun(run_id)
            rows = tx.execute(
                "MATCH (:Run {id: $r})-[:HAS_TIMELINE]->(t:Timeline) "
                "RETURN t.id AS id, t.name AS name, t.parent AS parent, t.fork_turn AS at, "
                "t.status AS status, t.end_reason AS reason ORDER BY t.seq",
                {"r": run_id},
            )
            nodes = [
                TimelineNode(
                    r["id"], r["name"], r["parent"], None if r["parent"] is None else r["at"],
                    r["status"], _turn_count(tx, r["id"]), r["reason"],
                )
                for r in rows
            ]
            return RunView(run_id, runs[0]["scenario"], runs[0]["seed"], nodes)

        return self._store.run(read)

    def fork(self, timeline_id: str, at_turn: int) -> BranchCreated:
        """Branch `timeline_id` as it stood after Turn `at_turn` (0 is the initial world).

        The Branch gets a copy of the world at that point (ADR-0003) and shares the history up to it.
        The parent is untouched. The past world is rebuilt by undoing, from the parent's current
        state, every recorded change of the Turns after `at_turn`, newest first.
        """

        def create(tx: Transaction) -> BranchCreated:
            rows = tx.execute(
                "MATCH (r:Run)-[:HAS_TIMELINE]->(t:Timeline {id: $t}) "
                "RETURN r.id AS run, t.status AS status, t.end_reason AS reason, t.turn_cap AS cap",
                {"t": timeline_id},
            )
            if not rows:
                raise UnknownTimeline(timeline_id)
            run_id, parent = rows[0]["run"], rows[0]
            total = _turn_count(tx, timeline_id)
            if not 0 <= at_turn <= total:
                raise InvalidForkPoint(f"timeline {timeline_id} has no Turn {at_turn} (it has {total})")

            entities: dict[str, tuple[str, dict[str, Any]]] = {}
            for row in tx.execute(
                "MATCH (n:Entity {timeline_id: $t}) RETURN n.uid AS uid, labels(n) AS labels, properties(n) AS props",
                {"t": timeline_id},
            ):
                label = next(lbl for lbl in row["labels"] if lbl != "Entity")
                entities[row["uid"]] = (label, _public(row["props"]))
            rels = [
                (r["type"], r["s"], r["d"])
                for r in tx.execute(
                    "MATCH (s:Entity {timeline_id: $t})-[r]->(d:Entity {timeline_id: $t}) "
                    "RETURN type(r) AS type, s.uid AS s, d.uid AS d ORDER BY s, type, d",
                    {"t": timeline_id},
                )
            ]
            for turn in reversed([t for t in _history(tx, timeline_id).turns if t.number > at_turn]):
                for event in reversed(turn.cascade):
                    for c in reversed(event.changes):
                        if c.kind == "set":
                            props = entities[c.entity][1]
                            if c.before is None:
                                props.pop(c.property, None)
                            else:
                                props[c.property] = c.before
                        elif c.kind == "link":
                            rels.remove((c.property, c.entity, c.after))
                        else:
                            rels.append((c.property, c.entity, c.before))

            [count] = tx.execute(
                "MATCH (:Run {id: $r})-[:HAS_TIMELINE]->(t:Timeline) RETURN count(t) AS n", {"r": run_id}
            )
            seq = count["n"] + 1
            branch = f"{run_id}-t{seq}"
            ended = parent["status"] == "ended" and at_turn == total
            tx.execute(
                "MATCH (r:Run {id: $run}) CREATE (r)-[:HAS_TIMELINE]->(:Timeline "
                "{id: $id, name: $name, status: $status, turn_cap: $cap, seq: $seq, parent: $parent, fork_turn: $at})",
                {
                    "run": run_id, "id": branch, "name": f"Branch {seq - 1}", "seq": seq,
                    "status": "ended" if ended else "active", "cap": parent["cap"],
                    "parent": timeline_id, "at": at_turn,
                },
            )
            if ended:
                tx.execute(
                    "MATCH (t:Timeline {id: $t}) SET t.end_reason = $reason", {"t": branch, "reason": parent["reason"]}
                )
            # Turn 0 has no Turn node to point at, so the fork points at the parent Timeline itself.
            if at_turn == 0:
                match, target_id = "MATCH (x:Timeline {id: $x})", timeline_id
            else:
                match, target_id = "MATCH (x:Turn {id: $x})", _turn_id(tx, timeline_id, at_turn)
            tx.execute(
                f"MATCH (t:Timeline {{id: $t}}) {match} CREATE (t)-[:FORKED_FROM {{at_turn: $at}}]->(x)",
                {"t": branch, "x": target_id, "at": at_turn},
            )
            for uid, (label, props) in sorted(entities.items()):
                _check_identifier(label, "entity label")
                tx.execute(
                    f"CREATE (n:Entity:{label}) SET n = $props, n.uid = $uid, n.timeline_id = $t",
                    {"props": props, "uid": uid, "t": branch},
                )
            for rel_type, source, target_uid in rels:
                _check_identifier(rel_type, "relationship type")
                tx.execute(
                    "MATCH (s:Entity {uid: $s, timeline_id: $t}), (d:Entity {uid: $d, timeline_id: $t}) "
                    f"CREATE (s)-[:{rel_type}]->(d)",
                    {"s": source, "d": target_uid, "t": branch},
                )
            return BranchCreated(run_id, branch, timeline_id, at_turn)

        return self._store.run(create)

    def suggested_actions(self, timeline_id: str) -> list[SuggestedAction]:
        def read(tx: Transaction) -> list[SuggestedAction]:
            rows = tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.status AS status", {"t": timeline_id})
            if not rows:
                raise UnknownTimeline(timeline_id)
            if rows[0]["status"] == "ended":
                return []
            now = _turn_count(tx, timeline_id) * self._scenario.clock_step
            return self._scenario.suggested_actions(_Reader(tx, timeline_id, now))

        return self._store.run(read)

    def history(self, timeline_id: str) -> History:
        """Every Turn in order with its Action and Cascade, and the Rejected Actions between them.

        A Branch's history starts with the Turns it shares with its ancestors, up to the fork point.
        """
        return self._store.run(lambda tx: _history(tx, timeline_id))

    def score(self, timeline_id: str) -> Score:
        """Evaluate the Scenario's Objectives over the Timeline's world and full history (Branches included).

        While the Timeline is active the Score is provisional and nothing is stored. Once it has
        ended, its Score was stored as ScoreLine nodes evidenced by Events in the ending Turn's
        transaction, and this returns the stored Score.
        """

        def run(tx: Transaction) -> Score:
            rows = tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.status AS status", {"t": timeline_id})
            if not rows:
                raise UnknownTimeline(timeline_id)
            ended = rows[0]["status"] == "ended"
            history = _history(tx, timeline_id)
            events = {e.id: e for turn in history.turns for e in turn.cascade}
            if ended:
                stored = tx.execute(
                    "MATCH (:Timeline {id: $t})-[:SCORED]->(s:ScoreLine) "
                    "RETURN s.id AS id, s.objective AS objective, s.points AS points, s.max AS max, "
                    "s.explanation AS explanation ORDER BY s.seq",
                    {"t": timeline_id},
                )
                if stored:
                    evidence: dict[str, list[str]] = {}
                    for row in tx.execute(
                        "MATCH (:Timeline {id: $t})-[:SCORED]->(s:ScoreLine)-[r:EVIDENCED_BY]->(e:Event) "
                        "RETURN s.id AS id, e.id AS event ORDER BY s.seq, r.n",
                        {"t": timeline_id},
                    ):
                        evidence.setdefault(row["id"], []).append(row["event"])
                    lines = [
                        _score_line(r["objective"], r["points"], r["max"], r["explanation"], evidence.get(r["id"], []), events)
                        for r in stored
                    ]
                    return _score(timeline_id, lines, provisional=False)
            lines = self._evaluate(tx, timeline_id, history, events)
            if ended:
                # A store written before Scores were persisted when a Timeline ended.
                _store_score(tx, timeline_id, lines)
            return _score(timeline_id, lines, provisional=not ended)

        return self._store.run(run)

    def _evaluate(
        self, tx: Transaction, timeline_id: str, history: "History", events: dict[str, CascadeEvent]
    ) -> list[ScoreLine]:
        reader = _Reader(tx, timeline_id, _turn_count(tx, timeline_id) * self._scenario.clock_step)
        lines = []
        for objective in self._scenario.objectives:
            result = objective.evaluate(reader, history)
            unknown = [i for i in result.evidence if i not in events]
            if unknown:
                raise ValueError(
                    f"objective {objective.name!r} cites events not in the timeline's history: {', '.join(unknown)}"
                )
            points = min(objective.max_points, max(0, result.points))
            lines.append(
                _score_line(objective.name, points, objective.max_points, result.explanation, list(result.evidence), events)
            )
        return lines

    def compare(self, a: str, b: str) -> Comparison:
        """Compare Timeline `b` with Timeline `a` of the same Run: Score difference first, then the graph.

        The shared Turn is the last Turn both Timelines have through their FORKED_FROM lineage.
        Entities are matched by uid. A diverging Event is one after the shared Turn, in either
        Timeline, that AFFECTED an entity whose final properties or relationships differ.
        Scores may be provisional; the result says so.
        """

        def lineages(tx: Transaction) -> tuple[str, int]:
            runs = []
            for t in (a, b):
                rows = tx.execute("MATCH (r:Run)-[:HAS_TIMELINE]->(:Timeline {id: $t}) RETURN r.id AS run", {"t": t})
                if not rows:
                    raise UnknownTimeline(t)
                runs.append(rows[0]["run"])
            if runs[0] != runs[1]:
                raise IncomparableTimelines(f"{a} and {b} belong to different Runs ({runs[0]} and {runs[1]})")
            return runs[0], _shared_turn(tx, a, b)

        run_id, shared = self._store.run(lineages)
        score_a, score_b = self.score(a), self.score(b)
        world_a, world_b = self.world_view(a), self.world_view(b)
        history_a, history_b = self.history(a), self.history(b)

        score = ScoreDifference(
            score_a.total, score_b.total, score_b.total - score_a.total, score_b.max,
            score_a.provisional or score_b.provisional,
            [
                ScoreDelta(x.objective, x.points, y.points, y.points - x.points, x.max)
                for x, y in zip(score_a.lines, score_b.lines, strict=True)
            ],
        )

        props_a = {e.id: e for e in world_a.entities}
        props_b = {e.id: e for e in world_b.entities}
        rels = {"a": _relationship_ids(world_a), "b": _relationship_ids(world_b)}
        only: list[RelationshipDifference] = []
        for key in sorted(set(rels["a"]) | set(rels["b"])):
            ids_a, ids_b = rels["a"].get(key, []), rels["b"].get(key, [])
            if len(ids_a) > len(ids_b):
                only += [RelationshipDifference(*key, "a", i) for i in ids_a[len(ids_b):]]
            elif len(ids_b) > len(ids_a):
                only += [RelationshipDifference(*key, "b", i) for i in ids_b[len(ids_a):]]

        differing: dict[str, tuple[list[PropertyDifference], list[RelationshipDifference]]] = {}
        for uid in sorted(set(props_a) | set(props_b)):
            ea, eb = props_a.get(uid), props_b.get(uid)
            pa, pb = ea.props if ea else {}, eb.props if eb else {}
            diffs = [PropertyDifference(k, pa.get(k), pb.get(k)) for k in sorted(set(pa) | set(pb)) if pa.get(k) != pb.get(k)]
            touching = [r for r in only if uid in (r.source, r.target)]
            if diffs or touching:
                differing[uid] = (diffs, touching)

        def diverging(history: History) -> list[DivergingEvent]:
            out = []
            for turn in history.turns:
                if turn.number <= shared:
                    continue
                for event in turn.cascade:
                    touched = [u for u in _touched(event) if u in differing]
                    if touched:
                        out.append(DivergingEvent(event.id, turn.number, event.type, event.summary, touched, _highlight([event])))
            return out

        events_a, events_b = diverging(history_a), diverging(history_b)
        entities = [
            EntityDifference(
                uid, (props_a.get(uid) or props_b[uid]).label, diffs, touching,
                [e.id for e in events_a if uid in e.entities], [e.id for e in events_b if uid in e.entities],
            )
            for uid, (diffs, touching) in differing.items()
        ]
        return Comparison(
            a, b, run_id, shared, score, entities, events_a, events_b,
            [*differing, *(r.id for r in only if r.only_in == "a")],
            [*differing, *(r.id for r in only if r.only_in == "b")],
        )

    def explain(self, event_id: str) -> Explanation:
        """The causal chain from `event_id` back to the Action that started it, ordered root first."""

        def read(tx: Transaction) -> Explanation:
            chain_rows: list[dict[str, Any]] = []
            current = event_id
            while True:
                rows = tx.execute(
                    "MATCH (e:Event {id: $id})-[:CAUSED_BY]->(c) "
                    "RETURN e.id AS id, e.type AS type, e.summary AS summary, c.id AS cause, labels(c) AS labels, "
                    "e.chance_json AS chance",
                    {"id": current},
                )
                if not rows:
                    raise UnknownEvent(event_id)
                chain_rows.append(rows[0])
                if "Action" in rows[0]["labels"]:
                    break
                current = rows[0]["cause"]
            chain_rows.reverse()
            changes = _changes_by_event(tx, [row["id"] for row in chain_rows])
            chain = [
                CascadeEvent(
                    r["id"], r["type"], r["summary"], r["cause"], changes.get(r["id"], []),
                    _chance_from_json(r["chance"]),
                )
                for r in chain_rows
            ]
            [a] = tx.execute(
                "MATCH (a:Action {id: $id}) RETURN a.id AS id, a.type AS type, "
                "a.params_json AS params, a.input_text AS input_text",
                {"id": chain[0].cause},
            )
            action = ActionRecord(a["id"], a["type"], json.loads(a["params"]), a["input_text"])
            return Explanation(event_id, action, chain, _highlight(chain))

        return self._store.run(read)

    def submit(
        self, timeline_id: str, action_type: str, params: dict[str, Any], input_text: str | None = None
    ) -> Accepted | Rejected:
        """Run one Turn: schema check, preconditions, effect, then Rules breadth-first until the Cascade is done.

        The Turn runs in one transaction, so a failure persists nothing. A schema or precondition
        failure is a Rejected Action, recorded in a separate write. Anything else that raises
        (an effect, a Rule, the Cascade limit) is an engine fault and propagates unrecorded.

        Each accepted Turn advances the clock: the engine appends a clock Event to the Cascade,
        which time-based Rules react to. Afterwards the End Condition and the turn cap are checked,
        and a Timeline that has ended raises TimelineEnded for every later submit.
        """
        def turn(tx: Transaction) -> Accepted:
            # Everything is decided inside the Turn's transaction, so an ended Timeline is
            # refused before anything else, and the turn cap is the one stored on the Timeline.
            rows = tx.execute(
                "MATCH (r:Run)-[:HAS_TIMELINE]->(t:Timeline {id: $t}) "
                "RETURN t.status AS status, t.end_reason AS reason, t.turn_cap AS cap, r.seed AS seed",
                {"t": timeline_id},
            )
            if not rows:
                raise UnknownTimeline(timeline_id)
            if rows[0]["status"] == "ended":
                raise TimelineEnded(f"timeline {timeline_id} has ended: {rows[0]['reason']}")
            turn_cap = rows[0]["cap"]
            kind = next((a for a in self._scenario.action_types if a.name == action_type), None)
            if kind is None:
                raise _Refused([f"unknown action type {action_type!r}"], params)
            try:
                validated = kind.params.model_validate(params)
            except ValidationError as err:
                raise _Refused(
                    [".".join(str(p) for p in e["loc"]) + f": {e['msg']}" for e in err.errors()], params
                ) from err
            step = self._scenario.clock_step
            taken = _turn_count(tx, timeline_id)
            start = taken * step
            reader = _Reader(tx, timeline_id, start, _turn_rng(rows[0]["seed"], taken + 1))
            if reasons := kind.preconditions(reader, validated):
                raise _Refused(reasons, validated.model_dump(mode="json"))
            recorder = _TurnRecorder(tx, timeline_id, self._cascade_limit)
            recorder.start(action_type, validated.model_dump(mode="json"), input_text, start, start + step)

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
                    for rule in self._scenario.rules:
                        if rule.on != spec.type:
                            continue
                        produced = reader.drawing(rule.react, reader, spec)
                        enqueue(produced, reader.take_chances(), event_id)

            enqueue(reader.drawing(kind.effect, reader, validated), reader.take_chances(), recorder.action_id)
            cascade()
            # The Action's Cascade is done; now the clock moves and time-based Rules get their turn.
            now = start + step
            reader.sim_time = recorder.sim_time = now
            tick = EventSpec(
                CLOCK_ADVANCED,
                f"The clock advanced {step} minutes to T+{now} min",
                data={"sim_time": now, "step": step},
            )
            queue.append((tick, recorder.record(tick, recorder.action_id)))
            cascade()

            reason = self._scenario.end_condition(reader)
            if reason is None and recorder.number >= turn_cap:
                reason = f"Turn cap of {turn_cap} reached"
            if reason is not None:
                tx.execute(
                    "MATCH (t:Timeline {id: $t}) SET t.status = 'ended', t.end_reason = $reason",
                    {"t": timeline_id, "reason": reason},
                )
                # The Score is stored in the ending Turn's transaction, so an ended Timeline always has one.
                history = _history(tx, timeline_id)
                events = {e.id: e for t in history.turns for e in t.cascade}
                _store_score(tx, timeline_id, self._evaluate(tx, timeline_id, history, events))
            return recorder.result(now, reason)

        try:
            return self._store.run(turn)
        except _Refused as refused:
            # The attempt has rolled back; recording it is a separate write.
            return self._reject(timeline_id, action_type, refused.params or params, input_text, refused.reasons)

    def _reject(
        self, timeline_id: str, action_type: str, params: dict[str, Any], input_text: str | None, reasons: list[str]
    ) -> Rejected:
        def record(tx: Transaction) -> Rejected:
            _require_timeline(tx, timeline_id)
            [row] = tx.execute(
                "MATCH (a:Action {status: 'rejected'})-[:ATTEMPTED_IN]->(:Timeline {id: $t}) RETURN count(a) AS n",
                {"t": timeline_id},
            )
            turns = {"n": _turn_count(tx, timeline_id)}
            action_id = f"{timeline_id}-rej-{row['n'] + 1}"
            action = {
                "id": action_id,
                "type": action_type,
                "params_json": json.dumps(params, sort_keys=True, default=str),
                "status": "rejected",
                "seq": row["n"] + 1,
                "reason": "; ".join(reasons),
                "reasons_json": json.dumps(reasons),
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


def _changes_by_event(tx: Transaction, event_ids: list[str]) -> dict[str, list[AppliedChange]]:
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


def _store_score(tx: Transaction, timeline_id: str, lines: list[ScoreLine]) -> None:
    for n, line in enumerate(lines, start=1):
        line_id = f"{timeline_id}-score-{n}"
        tx.execute(
            "MATCH (t:Timeline {id: $t}) CREATE (t)-[:SCORED]->(s:ScoreLine $props)",
            {
                "t": timeline_id,
                "props": {
                    "id": line_id, "seq": n, "objective": line.objective, "points": line.points,
                    "max": line.max, "explanation": line.explanation,
                },
            },
        )
        for k, event_id in enumerate(line.evidence):
            tx.execute(
                "MATCH (s:ScoreLine {id: $s}), (e:Event {id: $e}) CREATE (s)-[:EVIDENCED_BY {n: $k}]->(e)",
                {"s": line_id, "e": event_id, "k": k},
            )


def _score_line(
    objective: str, points: int, max_points: int, explanation: str, evidence: list[str], events: dict[str, CascadeEvent]
) -> ScoreLine:
    return ScoreLine(objective, points, max_points, explanation, evidence, _highlight([events[i] for i in evidence]))


def _score(timeline_id: str, lines: list[ScoreLine], *, provisional: bool) -> Score:
    return Score(timeline_id, lines, sum(line.points for line in lines), sum(line.max for line in lines), provisional)


def _highlight(events: list[CascadeEvent]) -> list[str]:
    """Entity uids and relationship ids touched by `events`, in causal order, without repeats."""
    highlight: list[str] = []
    for event in events:
        for c in event.changes:
            if c.kind == "set":
                ids = [c.entity]
            elif c.kind == "link":
                ids = [c.entity, c.relationship_id, c.after]
            else:
                ids = [c.entity, c.before]
            highlight.extend(i for i in ids if i is not None and i not in highlight)
    return highlight


def _turn_rng(seed: int, turn_number: int) -> random.Random:
    """The Turn's RNG: from the Run seed and Turn number only, so a Branch rolls its parent's draws.

    A stable hash, not Python's salted `hash()`, keeps it identical across processes.
    """
    digest = hashlib.sha256(f"{seed}:{turn_number}".encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _chance_from_json(raw: str | None) -> list[ChanceOutcome]:
    return [ChanceOutcome(**c) for c in json.loads(raw)] if raw else []


def _turn_count(tx: Transaction, timeline_id: str) -> int:
    """Turns taken so far, counting the ones inherited from ancestors up to the fork point."""
    [row] = tx.execute(
        "MATCH (t:Timeline {id: $t}) OPTIONAL MATCH (turn:Turn)-[:IN_TIMELINE]->(t) "
        "RETURN count(turn) AS n, t.fork_turn AS base",
        {"t": timeline_id},
    )
    return row["n"] + (row["base"] or 0)


def _lineage(tx: Transaction, timeline_id: str) -> list[tuple[str, int, int | None]]:
    """The Timelines whose Turns make up this one's history: (timeline, first number, last number or None)."""
    rows = tx.execute(
        "MATCH (t:Timeline {id: $t}) RETURN t.parent AS parent, t.fork_turn AS at", {"t": timeline_id}
    )
    if not rows:
        raise UnknownTimeline(timeline_id)
    parent, at = rows[0]["parent"], rows[0]["at"]
    if parent is None:
        return [(timeline_id, 1, None)]
    inherited = [
        (t, lo, at if hi is None else min(hi, at)) for t, lo, hi in _lineage(tx, parent) if lo <= at
    ]
    return [*inherited, (timeline_id, at + 1, None)]


def _shared_turn(tx: Transaction, a: str, b: str) -> int:
    """The last Turn both Timelines have in common: Turns owned by a Timeline in both lineages."""

    def owned(timeline_id: str) -> dict[str, tuple[int, int]]:
        total = _turn_count(tx, timeline_id)
        return {t: (lo, total if hi is None else hi) for t, lo, hi in _lineage(tx, timeline_id)}

    in_a, in_b = owned(a), owned(b)
    shared = 0
    for t in in_a.keys() & in_b.keys():
        lo = max(in_a[t][0], in_b[t][0])
        hi = min(in_a[t][1], in_b[t][1])
        if lo <= hi:
            shared = max(shared, hi)
    return shared


def _relationship_ids(world: WorldView) -> dict[tuple[str, str, str], list[str]]:
    out: dict[tuple[str, str, str], list[str]] = {}
    for r in world.relationships:
        out.setdefault((r.type, r.source, r.target), []).append(r.id)
    return out


def _touched(event: CascadeEvent) -> list[str]:
    """Entity uids an Event's changes affected, in order of first appearance."""
    touched: list[str] = []
    for c in event.changes:
        ends = [c.entity] if c.kind == "set" else [c.entity, c.after if c.kind == "link" else c.before]
        touched.extend(u for u in ends if u not in touched)
    return touched


def _turn_id(tx: Transaction, timeline_id: str, number: int) -> str:
    for t, lo, hi in _lineage(tx, timeline_id):
        if lo <= number and (hi is None or number <= hi):
            return f"{t}-turn-{number}"
    raise InvalidForkPoint(f"timeline {timeline_id} has no Turn {number}")


def _history(tx: Transaction, timeline_id: str) -> History:
    turns: list[TurnRecord] = []
    rejected_after_turn: dict[int, list[RejectedRecord]] = {}
    for t, lo, hi in _lineage(tx, timeline_id):
        last = 10**9 if hi is None else hi
        params = {"t": t, "lo": lo, "hi": last}
        turn_rows = tx.execute(
            "MATCH (turn:Turn)-[:IN_TIMELINE]->(:Timeline {id: $t}), (turn)-[:STARTED_BY]->(a:Action) "
            "WHERE turn.number >= $lo AND turn.number <= $hi "
            "RETURN turn.number AS number, turn.sim_time AS sim_time, turn.id AS turn_id, a.id AS id, a.type AS type, "
            "a.params_json AS params, a.input_text AS input_text ORDER BY number",
            params,
        )
        event_rows = tx.execute(
            "MATCH (e:Event)-[:IN_TURN]->(turn:Turn)-[:IN_TIMELINE]->(:Timeline {id: $t}), "
            "(e)-[:CAUSED_BY]->(c) WHERE turn.number >= $lo AND turn.number <= $hi "
            "RETURN turn.id AS turn_id, e.id AS id, e.type AS type, e.summary AS summary, "
            "c.id AS cause, e.chance_json AS chance ORDER BY turn.number, e.seq",
            params,
        )
        changes = _changes_by_event(tx, [row["id"] for row in event_rows])
        cascades: dict[str, list[CascadeEvent]] = {}
        for row in event_rows:
            cascades.setdefault(row["turn_id"], []).append(
                CascadeEvent(
                    row["id"], row["type"], row["summary"], row["cause"], changes.get(row["id"], []),
                    _chance_from_json(row["chance"]),
                )
            )
        # Attempts made before Turn lo up to those before the segment's last Turn belong to it;
        # later ones happened after the fork, in the parent only.
        rejected = tx.execute(
            "MATCH (a:Action {status: 'rejected'})-[r:ATTEMPTED_IN]->(:Timeline {id: $t}) "
            "WHERE r.after_turn >= $lo - 1 AND r.after_turn < $hi "
            "RETURN a.id AS id, a.type AS type, a.params_json AS params, a.input_text AS input_text, "
            "a.reasons_json AS reasons, r.after_turn AS after, a.seq AS seq ORDER BY after, seq",
            params,
        )
        for row in rejected:
            rejected_after_turn.setdefault(row["after"], []).append(
                RejectedRecord(row["id"], row["type"], json.loads(row["params"]), row["input_text"], json.loads(row["reasons"]))
            )
        turns.extend(
            TurnRecord(
                row["number"],
                row["sim_time"],
                ActionRecord(row["id"], row["type"], json.loads(row["params"]), row["input_text"]),
                cascades.get(row["turn_id"], []),
                [],
            )
            for row in turn_rows
        )
    turns = [
        TurnRecord(t.number, t.sim_time, t.action, t.cascade, rejected_after_turn.pop(t.number - 1, []))
        for t in turns
    ]
    trailing = [r for _, group in sorted(rejected_after_turn.items()) for r in group]
    return History(timeline_id, turns, trailing)


def _require_timeline(tx: Transaction, timeline_id: str) -> None:
    if not tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.id AS id", {"t": timeline_id}):
        raise UnknownTimeline(timeline_id)


class _Reader:
    """WorldReader over one Timeline, inside the current transaction."""

    def __init__(
        self, tx: Transaction, timeline_id: str, sim_time: int = 0, rng: random.Random | None = None
    ) -> None:
        self._tx = tx
        self._t = timeline_id
        self.sim_time = sim_time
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
        # Simulated time stamped on the Events recorded from now on.
        self.sim_time = 0

    def start(
        self, action_type: str, params: dict[str, Any], input_text: str | None, sim_time: int, turn_end: int
    ) -> None:
        self.sim_time = sim_time
        tx, t = self._tx, self._t
        # Numbering continues from the fork point, so a Branch's first Turn follows its parent's.
        self.number = _turn_count(tx, t) + 1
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
            "CREATE (turn:Turn {id: $turn, number: $n, sim_time: $end})-[:IN_TIMELINE]->(tl), "
            "(turn)-[:STARTED_BY]->(a:Action $action)",
            {"t": t, "turn": self.turn_id, "n": self.number, "end": turn_end, "action": action},
        )
        if self.number > 1:
            tx.execute(
                "MATCH (prev:Turn {id: $prev}), (turn:Turn {id: $turn}) CREATE (prev)-[:NEXT]->(turn)",
                {"prev": _turn_id(tx, t, self.number - 1), "turn": self.turn_id},
            )

    def record(self, spec: EventSpec, cause_id: str, chance: list[ChanceOutcome] | None = None) -> str:
        """Apply `spec`'s changes, store it with its cause and AFFECTED links, and return its id."""
        if len(self._events) >= self._limit:
            raise CascadeLimitExceeded(f"cascade exceeded {self._limit} events")
        seq = len(self._events) + 1
        event_id = f"{self._t}-ev-{self._event_base + seq}"
        applied = [self._apply(change) for change in spec.changes]
        cause_label = "Action" if cause_id == self.action_id else "Event"
        event_props: dict[str, Any] = {
            "id": event_id, "type": spec.type, "summary": spec.summary, "seq": seq, "sim_time": self.sim_time,
        }
        if chance:
            event_props["chance_json"] = json.dumps([asdict(c) for c in chance])
        self._tx.execute(
            f"MATCH (turn:Turn {{id: $turn}}), (cause:{cause_label} {{id: $cause}}) "
            "CREATE (e:Event $props), (e)-[:IN_TURN]->(turn), (e)-[:CAUSED_BY]->(cause)",
            {
                "props": event_props,
                "turn": self.turn_id,
                "cause": cause_id,
            },
        )
        for n, a in enumerate(applied):
            # `kind`, `n` and `relationship_id` let history() rebuild the change; `mirror` marks the far end.
            link_props: dict[str, Any] = {"property": a.property, "kind": a.kind, "n": n}
            if a.before is not None:
                link_props["before"] = a.before
            if a.after is not None:
                link_props["after"] = a.after
            if a.relationship_id is not None:
                link_props["relationship_id"] = a.relationship_id
            self._affect(event_id, a.entity, link_props)
            if a.kind != "set":
                # A relationship change affects both ends; each end records the other one.
                other = a.after if a.kind == "link" else a.before
                swapped = {
                    "property": a.property,
                    "kind": a.kind,
                    "n": n,
                    "mirror": True,
                    "before" if a.kind == "unlink" else "after": a.entity,
                }
                if other != a.entity:
                    self._affect(event_id, other, swapped)
        self._events.append(CascadeEvent(event_id, spec.type, spec.summary, cause_id, applied, chance or []))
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

    def result(self, sim_time: int, end_reason: str | None) -> Accepted:
        highlight = _highlight(self._events)
        return Accepted(
            self.number, self.action_id, self._events, highlight, sim_time, end_reason is not None, end_reason
        )


def _ensure_schema(tx: Transaction) -> None:
    tx.execute(
        "CREATE CONSTRAINT entity_identity IF NOT EXISTS "
        "FOR (e:Entity) REQUIRE (e.uid, e.timeline_id) IS UNIQUE"
    )
    tx.execute("CREATE CONSTRAINT run_id IF NOT EXISTS FOR (r:Run) REQUIRE r.id IS UNIQUE")
    tx.execute("CREATE CONSTRAINT timeline_id IF NOT EXISTS FOR (t:Timeline) REQUIRE t.id IS UNIQUE")
    for label in ("Turn", "Action", "Event", "ScoreLine"):
        tx.execute(f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE")
