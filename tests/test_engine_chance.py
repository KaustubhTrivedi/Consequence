"""Engine seam: seeded chance outcomes.

Uses a tiny Scenario: flipping a coin that lands heads with probability one half.
"""

import pytest
from pydantic import BaseModel

from consequence.engine import ChanceOutcome, Engine
from consequence.graph_store import GraphStore
from consequence.scenario import (
    ActionType,
    EntitySpec,
    EventSpec,
    Rule,
    Scenario,
    SetProperty,
    World,
)


class Flip(BaseModel):
    pass


def flip_effect(world, params):
    return [EventSpec("flipped", "The coin was flipped")]


def heads_rule(world, event):
    if not world.chance(0.5, "coin lands heads"):
        return []
    heads = world.entity("coin")["heads"]
    return [EventSpec("heads", f"Heads: {heads + 1} so far", [SetProperty("coin", "heads", heads + 1)])]


def coin(turn_cap=10):
    return Scenario(
        "coin",
        lambda: World([EntitySpec("coin", "Coin", {"heads": 0})], []),
        (ActionType("flip", "Flip the coin", Flip, flip_effect),),
        (Rule("flipped", heads_rule),),
        turn_cap=turn_cap,
    )


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "chance.rl")
    yield s
    s.close()


def flips(engine, timeline, n):
    return [engine.submit(timeline, "flip", {}) for _ in range(n)]


def outcomes(results):
    return [[(e.type, e.summary, e.chance) for e in r.cascade] for r in results]


def test_a_chance_that_comes_off_records_its_probability_and_roll_on_the_event(store):
    engine = Engine(store, coin())
    timeline = engine.start_run(seed=1).timeline_id

    result = engine.submit(timeline, "flip", {})

    assert [(e.type, e.chance) for e in result.cascade] == [
        ("flipped", []),
        ("heads", [ChanceOutcome("coin lands heads", 0.5, 0.4684641308478299, True)]),
        ("clock_advanced", []),
    ]


def test_the_outcomes_are_part_of_history_and_the_explanation(store):
    engine = Engine(store, coin())
    timeline = engine.start_run(seed=1).timeline_id
    result = flips(engine, timeline, 1)[0]
    heads = result.cascade[1]

    [turn] = engine.history(timeline).turns

    assert turn.cascade[1].chance == [ChanceOutcome("coin lands heads", 0.5, 0.4684641308478299, True)]
    assert turn.cascade[0].chance == []
    explained = engine.explain(heads.id)
    assert [e.chance for e in explained.chain] == [[], heads.chance]


def test_the_same_seed_and_actions_give_identical_results_even_in_another_store_or_timeline(tmp_path):
    runs = []
    for name in ("a", "b"):
        store = GraphStore(tmp_path / f"{name}.rl")
        engine = Engine(store, coin())
        first = engine.start_run(seed=7).timeline_id
        second = engine.start_run(seed=7).timeline_id
        runs += [outcomes(flips(engine, first, 5)), outcomes(flips(engine, second, 5))]
        store.close()

    # Ids differ between timelines, so compare what the Events say and the chances they rolled.
    def strip(run):
        return [[(t, s.split(":")[0], c) for t, s, c in turn] for turn in run]

    assert strip(runs[0]) == strip(runs[1]) == strip(runs[2]) == strip(runs[3])


def test_different_seeds_roll_differently(store):
    engine = Engine(store, coin())
    one = engine.start_run(seed=1).timeline_id
    two = engine.start_run(seed=2).timeline_id

    flips(engine, one, 4)
    flips(engine, two, 4)

    def heads_by_turn(timeline):
        return [
            any(e.type == "heads" for e in turn.cascade) for turn in engine.history(timeline).turns
        ]

    assert heads_by_turn(one) == [True, False, True, False]
    assert heads_by_turn(two) == [False, True, False, False]
    second_turn = engine.history(two).turns[1].cascade[1].chance[0]
    assert second_turn.roll == pytest.approx(0.303, abs=1e-4)


def test_chance_outside_a_turn_is_an_error(store):
    def suggest(world):
        world.chance(0.5, "no")
        return []

    scenario = Scenario("coin", lambda: World([EntitySpec("coin", "Coin", {"heads": 0})], []), suggested_actions=suggest)
    engine = Engine(store, scenario)
    timeline = engine.start_run(seed=1).timeline_id

    with pytest.raises(RuntimeError, match="only available while a Turn runs"):
        engine.suggested_actions(timeline)


def test_a_probability_outside_zero_to_one_is_an_error(store):
    def bad_rule(world, event):
        world.chance(1.5, "impossible")
        return []

    scenario = Scenario(
        "coin",
        lambda: World([EntitySpec("coin", "Coin", {})], []),
        (ActionType("flip", "Flip", Flip, flip_effect),),
        (Rule("flipped", bad_rule),),
    )
    engine = Engine(store, scenario)
    timeline = engine.start_run(seed=1).timeline_id

    with pytest.raises(ValueError, match="between 0 and 1"):
        engine.submit(timeline, "flip", {})
    assert engine.history(timeline).turns == []
