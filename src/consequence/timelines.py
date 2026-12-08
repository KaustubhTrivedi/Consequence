"""Runs and Timelines: creating a Run, a Timeline's status, and the lineage a Branch inherits its Turns through."""

from consequence.graph_store import Transaction
from consequence.results import (
    InvalidForkPoint,
    RunView,
    TimelineNode,
    TimelineStatus,
    UnknownRun,
    UnknownTimeline,
)


def create_run(tx: Transaction, scenario: str, seed: int, turn_cap: int) -> tuple[str, str]:
    """Create a Run and its first Timeline. Returns (run id, timeline id)."""
    # Sequential ids keep regenerated stores identical (no random ids).
    [row] = tx.execute("MATCH (r:Run) RETURN count(r) AS n")
    run_id = f"run-{row['n'] + 1}"
    timeline_id = f"{run_id}-t1"
    tx.execute(
        "CREATE (r:Run {id: $run, scenario: $scenario, seed: $seed})"
        "-[:HAS_TIMELINE]->(:Timeline {id: $timeline, name: 'Main', status: 'active', turn_cap: $cap, seq: 1, fork_turn: 0})",
        {
            "run": run_id,
            "scenario": scenario,
            "seed": seed,
            "timeline": timeline_id,
            "cap": turn_cap,
        },
    )
    return run_id, timeline_id


def require_timeline(tx: Transaction, timeline_id: str) -> None:
    if not tx.execute("MATCH (t:Timeline {id: $t}) RETURN t.id AS id", {"t": timeline_id}):
        raise UnknownTimeline(timeline_id)


def timeline_status(
    tx: Transaction, timeline_id: str, clock_step: int, scenario_title: str
) -> TimelineStatus:
    rows = tx.execute(
        "MATCH (r:Run)-[:HAS_TIMELINE]->(t:Timeline {id: $t}) "
        "RETURN t.status AS status, t.end_reason AS reason, t.turn_cap AS cap, r.id AS run, r.scenario AS scenario",
        {"t": timeline_id},
    )
    if not rows:
        raise UnknownTimeline(timeline_id)
    turns = turn_count(tx, timeline_id)
    ended = rows[0]["status"] == "ended"
    return TimelineStatus(
        timeline_id,
        rows[0]["status"],
        turns * clock_step,
        turns,
        rows[0]["cap"],
        0 if ended else max(0, rows[0]["cap"] - turns),
        rows[0]["reason"],
        rows[0]["run"],
        scenario_title,
        rows[0]["scenario"],
        clock_step,
    )


def run_view(tx: Transaction, run_id: str) -> RunView:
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
            r["status"], turn_count(tx, r["id"]), r["reason"],
        )
        for r in rows
    ]
    return RunView(run_id, runs[0]["scenario"], runs[0]["seed"], nodes)


def turn_count(tx: Transaction, timeline_id: str) -> int:
    """Turns taken so far, counting the ones inherited from ancestors up to the fork point."""
    [row] = tx.execute(
        "MATCH (t:Timeline {id: $t}) OPTIONAL MATCH (turn:Turn)-[:IN_TIMELINE]->(t) "
        "RETURN count(turn) AS n, t.fork_turn AS base",
        {"t": timeline_id},
    )
    return row["n"] + (row["base"] or 0)


def lineage(tx: Transaction, timeline_id: str) -> list[tuple[str, int, int | None]]:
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
        (t, lo, at if hi is None else min(hi, at)) for t, lo, hi in lineage(tx, parent) if lo <= at
    ]
    return [*inherited, (timeline_id, at + 1, None)]


# No Timeline takes this many Turns: the open end of a Timeline's own window.
_NO_END = 10**9


def after_turn_windows(tx: Transaction, timeline_id: str) -> list[tuple[str, int, int]]:
    """Where to find history recorded between Turns, which carries the Turn count it came after on its link
    to its Timeline (Rejected Actions' ATTEMPTED_IN, Conversations' HELD_IN): each Timeline in this one's
    lineage, oldest first, with the inclusive range of `after_turn` this Timeline inherits from it.

    A fork at Turn N comes right after Turn N's Action and Cascade, before anything between Turns: what an
    ancestor recorded after its last inherited Turn happened in the ancestor only. A Timeline's own window
    is open-ended; an inherited one ends at its last Turn minus one.
    """
    return [(t, lo - 1, _NO_END if hi is None else hi - 1) for t, lo, hi in lineage(tx, timeline_id)]


def shared_turn(tx: Transaction, a: str, b: str) -> int:
    """The last Turn both Timelines have in common: Turns owned by a Timeline in both lineages."""

    def owned(timeline_id: str) -> dict[str, tuple[int, int]]:
        total = turn_count(tx, timeline_id)
        return {t: (lo, total if hi is None else hi) for t, lo, hi in lineage(tx, timeline_id)}

    in_a, in_b = owned(a), owned(b)
    shared = 0
    for t in in_a.keys() & in_b.keys():
        lo = max(in_a[t][0], in_b[t][0])
        hi = min(in_a[t][1], in_b[t][1])
        if lo <= hi:
            shared = max(shared, hi)
    return shared


def turn_id(tx: Transaction, timeline_id: str, number: int) -> str:
    """The id of Turn `number` in this Timeline's history, which may belong to an ancestor."""
    for t, lo, hi in lineage(tx, timeline_id):
        if lo <= number and (hi is None or number <= hi):
            return f"{t}-turn-{number}"
    raise InvalidForkPoint(f"timeline {timeline_id} has no Turn {number}")
