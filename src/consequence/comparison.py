"""Comparing two Timelines of a Run: the Score difference, then the graph difference that explains it."""

from consequence.graph_store import Transaction
from consequence.history import highlight, touched
from consequence.results import (
    Comparison,
    DivergingEvent,
    EntityDifference,
    History,
    IncomparableTimelines,
    PropertyDifference,
    RelationshipDifference,
    Score,
    ScoreDelta,
    ScoreDifference,
    UnknownTimeline,
    WorldView,
)
from consequence.timelines import shared_turn


def common_ground(tx: Transaction, a: str, b: str) -> tuple[str, int]:
    """The Run both Timelines belong to, and the last Turn they share."""
    runs = []
    for t in (a, b):
        rows = tx.execute("MATCH (r:Run)-[:HAS_TIMELINE]->(:Timeline {id: $t}) RETURN r.id AS run", {"t": t})
        if not rows:
            raise UnknownTimeline(t)
        runs.append(rows[0]["run"])
    if runs[0] != runs[1]:
        raise IncomparableTimelines(f"{a} and {b} belong to different Runs ({runs[0]} and {runs[1]})")
    return runs[0], shared_turn(tx, a, b)


def compare(
    a: str,
    b: str,
    run_id: str,
    shared: int,
    scores: tuple[Score, Score],
    worlds: tuple[WorldView, WorldView],
    histories: tuple[History, History],
) -> Comparison:
    """Timeline `b` against Timeline `a`, from each one's Score, final world and history.

    Entities are matched by uid. A diverging Event is one after the shared Turn, in either
    Timeline, that AFFECTED an entity whose final properties or relationships differ.
    """
    score_a, score_b = scores
    world_a, world_b = worlds
    history_a, history_b = histories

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
                hit = [u for u in touched(event) if u in differing]
                if hit:
                    out.append(
                        DivergingEvent(
                            event.id, turn.number, event.type, event.summary, hit, highlight([event]), turn.action.actor
                        )
                    )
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


def _relationship_ids(world: WorldView) -> dict[tuple[str, str, str], list[str]]:
    out: dict[tuple[str, str, str], list[str]] = {}
    for r in world.relationships:
        out.setdefault((r.type, r.source, r.target), []).append(r.id)
    return out
