"""Engine seam: the simulated clock, time-based Rules, the End Condition and the turn cap.

Uses a tiny Scenario with one counter so engine behaviour stays independent of the hotel.
"""

from dataclasses import replace

import pytest
from pydantic import BaseModel

from consequence.engine import Accepted, Engine, Rejected, TimelineEnded, UnknownTimeline
from consequence.graph_store import GraphStore
from consequence.scenario import (
    CLOCK_ADVANCED,
    ActionType,
    EntitySpec,
    EventSpec,
    Rule,
    Scenario,
    SetProperty,
    SuggestedAction,
    World,
)


class Add(BaseModel):
    n: int


def add_effect(world, params):
    value = world.entity("c")["value"]
    return [EventSpec("added", f"c rose by {params.n}", [SetProperty("c", "value", value + params.n)])]


def tick_rule(world, event):
    ticks = world.entity("c")["ticks"]
    return [
        EventSpec(
            "ticked",
            f"tick {ticks + 1} at {event.data['sim_time']} minutes",
            [SetProperty("c", "ticks", ticks + 1)],
        )
    ]


def timed(turn_cap=3, ends_at=None):
    def end_condition(world):
        if ends_at is not None and world.entity("c")["value"] >= ends_at:
            return f"c reached {ends_at}"
        return None

    return Scenario(
        "timed",
        lambda: World([EntitySpec("c", "Counter", {"value": 0, "ticks": 0})], []),
        (ActionType("add", "Add to c", Add, add_effect, lambda w, p: ["n must be positive"] if p.n <= 0 else []),),
        (Rule(CLOCK_ADVANCED, tick_rule),),
        clock_step=5,
        turn_cap=turn_cap,
        end_condition=end_condition,
    )


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "clock.rl")
    yield s
    s.close()


def start(store, **kwargs):
    engine = Engine(store, timed(**kwargs))
    return engine, engine.start_run(seed=1).timeline_id


def test_a_fresh_timeline_is_active_at_time_zero(store):
    engine, timeline = start(store)

    status = engine.timeline_status(timeline)

    assert (status.status, status.sim_time, status.turn, status.turn_cap, status.turns_remaining, status.end_reason) == (
        "active", 0, 0, 3, 3, None,
    )


def test_a_timeline_names_its_scenario_by_title_or_else_by_name(store):
    engine, timeline = start(store)
    assert engine.timeline_status(timeline).scenario == "timed"

    titled = Engine(store, replace(timed(), title="Timed trial"))
    assert titled.timeline_status(titled.start_run(seed=2).timeline_id).scenario == "Timed trial"


def test_each_turn_ends_with_a_clock_event_caused_by_the_action_that_time_rules_react_to(store):
    engine, timeline = start(store)

    result = engine.submit(timeline, "add", {"n": 1})

    assert isinstance(result, Accepted)
    assert [(e.type, e.summary) for e in result.cascade] == [
        ("added", "c rose by 1"),
        (CLOCK_ADVANCED, "The clock advanced 5 minutes to T+5 min"),
        ("ticked", "tick 1 at 5 minutes"),
    ]
    assert result.cascade[1].cause == result.action_id
    assert result.cascade[2].cause == result.cascade[1].id
    assert (result.sim_time, result.ended, result.end_reason) == (5, False, None)
    status = engine.timeline_status(timeline)
    assert (status.sim_time, status.turn, status.turns_remaining) == (5, 1, 2)


def test_history_records_the_time_each_turn_ended_at(store):
    engine, timeline = start(store)
    engine.submit(timeline, "add", {"n": 1})
    engine.submit(timeline, "add", {"n": 1})

    assert [(t.number, t.sim_time) for t in engine.history(timeline).turns] == [(1, 5), (2, 10)]


def test_a_rejected_action_does_not_advance_the_clock(store):
    engine, timeline = start(store)

    assert isinstance(engine.submit(timeline, "add", {"n": 0}), Rejected)

    assert engine.timeline_status(timeline).sim_time == 0
    assert engine.world_view(timeline).entities[0].props["ticks"] == 0


def test_the_turn_cap_ends_the_timeline_and_refuses_further_actions(store):
    engine, timeline = start(store, turn_cap=2)
    engine.submit(timeline, "add", {"n": 1})

    last = engine.submit(timeline, "add", {"n": 1})

    assert (last.ended, last.end_reason) == (True, "Turn cap of 2 reached")
    status = engine.timeline_status(timeline)
    assert (status.status, status.end_reason, status.turns_remaining, status.sim_time) == (
        "ended", "Turn cap of 2 reached", 0, 10,
    )
    with pytest.raises(TimelineEnded):
        engine.submit(timeline, "add", {"n": 1})
    with pytest.raises(TimelineEnded):
        engine.submit(timeline, "add", {"n": 0})
    with pytest.raises(TimelineEnded):
        engine.submit(timeline, "no-such-action", {})
    assert len(engine.history(timeline).turns) == 2


def test_the_end_condition_ends_the_timeline_early_with_its_reason(store):
    engine, timeline = start(store, turn_cap=5, ends_at=10)

    first = engine.submit(timeline, "add", {"n": 4})
    second = engine.submit(timeline, "add", {"n": 6})

    assert first.ended is False
    assert (second.ended, second.end_reason) == (True, "c reached 10")
    status = engine.timeline_status(timeline)
    assert (status.status, status.end_reason, status.turns_remaining) == ("ended", "c reached 10", 0)


def test_an_ended_timeline_stays_ended_after_reopening_the_store(tmp_path):
    path = tmp_path / "reopen.rl"
    first = GraphStore(path)
    engine = Engine(first, timed(turn_cap=1))
    timeline = engine.start_run(seed=1).timeline_id
    engine.submit(timeline, "add", {"n": 1})
    first.close()

    second = GraphStore(path)
    try:
        engine = Engine(second, timed(turn_cap=1))
        status = engine.timeline_status(timeline)
        assert (status.status, status.end_reason) == ("ended", "Turn cap of 1 reached")
        with pytest.raises(TimelineEnded):
            engine.submit(timeline, "add", {"n": 1})
    finally:
        second.close()


def test_status_of_an_unknown_timeline_is_an_error(store):
    with pytest.raises(UnknownTimeline):
        Engine(store, timed()).timeline_status("run-404-t1")


def test_the_turn_cap_stored_on_the_timeline_is_the_one_that_applies(store):
    timeline = Engine(store, timed(turn_cap=2)).start_run(seed=1).timeline_id
    later = Engine(store, timed(turn_cap=5))

    later.submit(timeline, "add", {"n": 1})
    last = later.submit(timeline, "add", {"n": 1})

    assert (last.ended, last.end_reason) == (True, "Turn cap of 2 reached")
    with pytest.raises(TimelineEnded):
        later.submit(timeline, "add", {"n": 1})


def test_an_ended_timeline_offers_no_suggestions(store):
    scenario = timed(turn_cap=1)
    scenario = Scenario(
        scenario.name,
        scenario.build_world,
        scenario.action_types,
        scenario.rules,
        suggested_actions=lambda world: [SuggestedAction("add", {"n": 1}, "Add one")],
        clock_step=scenario.clock_step,
        turn_cap=1,
    )
    engine = Engine(store, scenario)
    timeline = engine.start_run(seed=1).timeline_id
    assert [s.label for s in engine.suggested_actions(timeline)] == ["Add one"]

    engine.submit(timeline, "add", {"n": 1})

    assert engine.suggested_actions(timeline) == []
