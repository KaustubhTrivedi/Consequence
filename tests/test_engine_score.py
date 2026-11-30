"""Engine seam: scoring a Timeline against the Scenario's Objectives, with evidence.

Uses a tiny Scenario with one counter so engine behaviour stays independent of the hotel.
"""

import pytest
from pydantic import BaseModel

from consequence.engine import Engine, UnknownTimeline
from consequence.graph_store import GraphStore
from consequence.scenario import (
    ActionType,
    EntitySpec,
    EventSpec,
    Objective,
    ObjectiveResult,
    Scenario,
    SetProperty,
    World,
)


class Add(BaseModel):
    n: int


def add_effect(world, params):
    value = world.entity("c")["value"]
    return [EventSpec("added", f"c rose by {params.n}", [SetProperty("c", "value", value + params.n)])]


def growth(world, history):
    """One point per unit the counter holds, at most 10. Evidence: every Event that added to it."""
    added = [e for t in history.turns for e in t.cascade if e.type == "added"]
    value = world.entity("c")["value"]
    return ObjectiveResult(min(10, value), f"The counter holds {value}", [e.id for e in added])


def turns_used(world, history):
    n = len(history.turns)
    return ObjectiveResult(5 - n, f"{n} Turns taken", [])


def scored(turn_cap=3, objectives=(Objective("Growth", 10, growth), Objective("Thrift", 5, turns_used))):
    return Scenario(
        "scored",
        lambda: World([EntitySpec("c", "Counter", {"value": 0})], []),
        (ActionType("add", "Add to c", Add, add_effect),),
        turn_cap=turn_cap,
        objectives=objectives,
    )


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "score.rl")
    yield s
    s.close()


def start(store, **kwargs):
    engine = Engine(store, scored(**kwargs))
    return engine, engine.start_run(seed=1).timeline_id


def stored_lines(store, timeline):
    return store.run(
        lambda tx: tx.execute(
            "MATCH (:Timeline {id: $t})-[:SCORED]->(s:ScoreLine) "
            "OPTIONAL MATCH (s)-[:EVIDENCED_BY]->(e:Event) "
            "RETURN s.objective AS objective, s.points AS points, s.max AS max, e.id AS event "
            "ORDER BY s.seq, event",
            {"t": timeline},
        )
    )


def test_an_active_timeline_gets_a_provisional_score_that_is_not_stored(store):
    engine, timeline = start(store)
    engine.submit(timeline, "add", {"n": 4})

    score = engine.score(timeline)

    assert (score.provisional, score.total, score.max) == (True, 4 + 4, 15)
    assert [(line.objective, line.points, line.max, line.explanation) for line in score.lines] == [
        ("Growth", 4, 10, "The counter holds 4"),
        ("Thrift", 4, 5, "1 Turns taken"),
    ]
    assert stored_lines(store, timeline) == []


def test_an_ended_timeline_gets_a_final_score_stored_with_its_evidence(store):
    engine, timeline = start(store, turn_cap=2)
    engine.submit(timeline, "add", {"n": 3})
    engine.submit(timeline, "add", {"n": 2})

    score = engine.score(timeline)

    assert (score.provisional, score.total, score.max) == (False, 5 + 3, 15)
    growth_line = score.lines[0]
    assert growth_line.evidence == ["run-1-t1-ev-1", "run-1-t1-ev-3"]
    assert growth_line.highlight == ["c"]
    assert score.lines[1].evidence == []
    assert stored_lines(store, timeline) == [
        {"objective": "Growth", "points": 5, "max": 10, "event": "run-1-t1-ev-1"},
        {"objective": "Growth", "points": 5, "max": 10, "event": "run-1-t1-ev-3"},
        {"objective": "Thrift", "points": 3, "max": 5, "event": None},
    ]


def test_scoring_an_ended_timeline_again_returns_the_stored_score_and_adds_nothing(store):
    engine, timeline = start(store, turn_cap=1)
    engine.submit(timeline, "add", {"n": 7})

    first = engine.score(timeline)
    second = engine.score(timeline)

    assert second == first
    assert len(stored_lines(store, timeline)) == 2


def test_the_same_actions_always_give_the_same_score(tmp_path):
    scores = []
    for name in ("a", "b"):
        db = GraphStore(tmp_path / f"{name}.rl")
        try:
            engine, timeline = start(db, turn_cap=2)
            engine.submit(timeline, "add", {"n": 6})
            engine.submit(timeline, "add", {"n": 1})
            scores.append(engine.score(timeline))
        finally:
            db.close()
    assert scores[0] == scores[1]


def test_points_are_kept_within_zero_and_the_objectives_max(store):
    wild = (Objective("Over", 10, lambda w, h: ObjectiveResult(99, "too many", [])),
            Objective("Under", 10, lambda w, h: ObjectiveResult(-4, "too few", [])))
    engine, timeline = start(store, objectives=wild)

    score = engine.score(timeline)

    assert [line.points for line in score.lines] == [10, 0]


def test_evidence_must_name_events_in_the_timelines_history(store):
    bogus = (Objective("Bogus", 10, lambda w, h: ObjectiveResult(1, "x", ["run-9-t1-ev-1"])),)
    engine, timeline = start(store, objectives=bogus)

    with pytest.raises(ValueError, match="run-9-t1-ev-1"):
        engine.score(timeline)


def test_a_branch_is_scored_from_its_whole_lineage_including_inherited_turns(store):
    engine, timeline = start(store, turn_cap=3)
    engine.submit(timeline, "add", {"n": 2})
    engine.submit(timeline, "add", {"n": 2})
    engine.submit(timeline, "add", {"n": 2})
    branch = engine.fork(timeline, 2).timeline_id
    engine.submit(branch, "add", {"n": 1})

    parent_score = engine.score(timeline)
    branch_score = engine.score(branch)

    assert (parent_score.total, branch_score.total) == (6 + 2, 5 + 2)
    assert branch_score.lines[0].evidence == ["run-1-t1-ev-1", "run-1-t1-ev-3", "run-1-t2-ev-1"]
    assert [line.objective for line in stored_lines(store, branch)] == ["Growth"] * 3 + ["Thrift"]
    assert stored_lines(store, timeline)[0]["points"] == 6


def test_an_unknown_timeline_cannot_be_scored(store):
    engine, _ = start(store)
    with pytest.raises(UnknownTimeline):
        engine.score("run-404-t1")


def test_the_score_is_stored_when_the_timeline_ends_without_anyone_asking_for_it(tmp_path):
    evaluations = []

    def counted(world, history):
        evaluations.append(1)
        return ObjectiveResult(len(evaluations), "evaluated", [])

    path = tmp_path / "ends.rl"
    store = GraphStore(path)
    engine, timeline = start(store, turn_cap=1, objectives=(Objective("Counted", 10, counted),))
    engine.submit(timeline, "add", {"n": 1})
    store.close()
    assert evaluations == [1]  # evaluated once, by the ending Turn

    reopened = GraphStore(path)
    try:
        score = Engine(reopened, scored(turn_cap=1, objectives=(Objective("Counted", 10, counted),))).score(timeline)
    finally:
        reopened.close()

    assert (score.provisional, score.total) == (False, 1)
    assert evaluations == [1]  # score() read the stored lines and did not evaluate again
