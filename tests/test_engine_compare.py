"""Engine seam: comparing two Timelines of a Run, Score first, then the graph.

Uses a tiny Scenario with two counters so engine behaviour stays independent of the hotel.
"""

import pytest
from pydantic import BaseModel

from consequence.engine import Engine, IncomparableTimelines, UnknownTimeline
from consequence.graph_store import GraphStore
from consequence.scenario import (
    ActionType,
    EntitySpec,
    EventSpec,
    Link,
    Objective,
    ObjectiveResult,
    Scenario,
    SetProperty,
    World,
)


class Add(BaseModel):
    counter: str
    n: int


class Tie(BaseModel):
    pass


def add_effect(world, params):
    value = world.entity(params.counter)["value"]
    return [
        EventSpec("added", f"{params.counter} rose by {params.n}", [SetProperty(params.counter, "value", value + params.n)])
    ]


def tie_effect(world, params):
    return [EventSpec("tied", "a and b were tied together", [Link("TIED", "a", "b")])]


def growth(world, history):
    added = [e.id for t in history.turns for e in t.cascade if e.type == "added"]
    total = world.entity("a")["value"] + world.entity("b")["value"]
    return ObjectiveResult(min(20, total), f"The counters hold {total}", added)


def balance(world, history):
    gap = abs(world.entity("a")["value"] - world.entity("b")["value"])
    return ObjectiveResult(10 - gap, f"The counters are {gap} apart", [])


PAIR = Scenario(
    "pair",
    lambda: World([EntitySpec("a", "Counter", {"value": 0}), EntitySpec("b", "Counter", {"value": 0})], []),
    (
        ActionType("add", "Add to a counter", Add, add_effect),
        ActionType("tie", "Tie a to b", Tie, tie_effect),
    ),
    turn_cap=3,
    objectives=(Objective("Growth", 20, growth), Objective("Balance", 10, balance)),
)


@pytest.fixture
def engine(tmp_path):
    store = GraphStore(tmp_path / "compare.rl")
    yield Engine(store, PAIR)
    store.close()


def add(engine, timeline, counter, n):
    return engine.submit(timeline, "add", {"counter": counter, "n": n})


def two_branches(engine):
    """main: a+5, b+1, a+2 (a=7, b=1). branch: shares Turn 1, then b+5 and a tie (a=5, b=5)."""
    main = engine.start_run(seed=1).timeline_id
    add(engine, main, "a", 5)
    add(engine, main, "b", 1)
    add(engine, main, "a", 2)
    branch = engine.fork(main, 1).timeline_id
    add(engine, branch, "b", 5)
    engine.submit(branch, "tie", {})
    return main, branch


def test_the_score_difference_comes_first_per_objective_and_in_total(engine):
    main, branch = two_branches(engine)

    result = engine.compare(main, branch)

    assert (result.a, result.b, result.run_id, result.shared_turn) == (main, branch, "run-1", 1)
    score = result.score
    assert (score.total_a, score.total_b, score.delta, score.max, score.provisional) == (12, 20, 8, 30, False)
    assert [(line.objective, line.a, line.b, line.delta, line.max) for line in score.lines] == [
        ("Growth", 8, 10, 2, 20),
        ("Balance", 4, 10, 6, 10),
    ]


def test_entities_that_end_up_different_are_matched_by_uid_with_property_and_relationship_differences(engine):
    main, branch = two_branches(engine)

    result = engine.compare(main, branch)

    assert [e.id for e in result.entities] == ["a", "b"]
    a, b = result.entities
    assert (a.label, [(p.property, p.a, p.b) for p in a.properties]) == ("Counter", [("value", 7, 5)])
    assert [(p.property, p.a, p.b) for p in b.properties] == [("value", 1, 5)]
    for entity in (a, b):
        assert [(r.type, r.source, r.target, r.only_in) for r in entity.relationships] == [("TIED", "a", "b", "b")]
    assert a.relationships[0].id == b.relationships[0].id


def test_the_diverging_events_are_those_after_the_shared_turn_that_touched_a_different_entity(engine):
    main, branch = two_branches(engine)

    result = engine.compare(main, branch)

    assert [(e.id, e.turn, e.type, e.entities) for e in result.events_a] == [
        ("run-1-t1-ev-3", 2, "added", ["b"]),
        ("run-1-t1-ev-5", 3, "added", ["a"]),
    ]
    assert [(e.id, e.turn, e.type, e.summary, e.entities) for e in result.events_b] == [
        ("run-1-t2-ev-1", 2, "added", "b rose by 5", ["b"]),
        ("run-1-t2-ev-3", 3, "tied", "a and b were tied together", ["a", "b"]),
    ]
    by_entity = {e.id: (e.events_a, e.events_b) for e in result.entities}
    assert by_entity == {
        "a": (["run-1-t1-ev-5"], ["run-1-t2-ev-3"]),
        "b": (["run-1-t1-ev-3"], ["run-1-t2-ev-1", "run-1-t2-ev-3"]),
    }
    # Turn 1 and the clock Events changed nothing that ended up different.
    assert "run-1-t1-ev-1" not in {e.id for e in result.events_a}


def test_highlights_name_the_different_entities_and_the_relationship_on_the_side_that_has_it(engine):
    main, branch = two_branches(engine)

    result = engine.compare(main, branch)

    tie = result.entities[0].relationships[0].id
    assert result.highlight_a == ["a", "b"]
    assert result.highlight_b == ["a", "b", tie]
    assert result.events_b[1].highlight == ["a", tie, "b"]


def test_parent_child_siblings_and_grandchildren_share_the_turns_their_lineage_does(engine):
    main = engine.start_run(seed=1).timeline_id
    add(engine, main, "a", 1)
    add(engine, main, "a", 1)
    add(engine, main, "a", 1)
    one = engine.fork(main, 1).timeline_id
    two = engine.fork(main, 2).timeline_id
    add(engine, two, "b", 3)
    grandchild = engine.fork(two, 3).timeline_id
    zero = engine.fork(main, 0).timeline_id

    shared = {
        (main, one): 1,
        (one, main): 1,
        (one, two): 1,
        (two, main): 2,
        (grandchild, two): 3,
        (grandchild, main): 2,
        (grandchild, one): 1,
        (zero, main): 0,
        (zero, one): 0,
        (main, main): 3,
    }
    assert {pair: engine.compare(*pair).shared_turn for pair in shared} == shared


def test_a_timeline_compared_with_itself_differs_in_nothing(engine):
    main = engine.start_run(seed=1).timeline_id
    add(engine, main, "a", 1)

    result = engine.compare(main, main)

    assert (result.score.delta, result.entities, result.events_a, result.events_b) == (0, [], [], [])


def test_a_provisional_score_is_flagged(engine):
    main = engine.start_run(seed=1).timeline_id
    add(engine, main, "a", 3)
    branch = engine.fork(main, 0).timeline_id
    add(engine, branch, "a", 1)
    add(engine, branch, "b", 1)

    result = engine.compare(main, branch)

    assert (result.score.provisional, result.score.total_a, result.score.total_b) == (True, 10, 12)


def test_timelines_of_different_runs_cannot_be_compared_and_unknown_ones_are_reported(engine):
    first = engine.start_run(seed=1).timeline_id
    second = engine.start_run(seed=1).timeline_id

    with pytest.raises(IncomparableTimelines, match="different Runs"):
        engine.compare(first, second)
    with pytest.raises(UnknownTimeline):
        engine.compare(first, "run-404-t1")
