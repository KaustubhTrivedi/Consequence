"""Hotel Scenario, through the Engine seam: trying a different decision from an earlier Turn."""

import pytest

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL

IDLERS = ("staff-desk", "staff-housekeeper", "staff-manager", "staff-maintenance", "staff-desk", "staff-housekeeper")


@pytest.fixture
def game(tmp_path):
    store = GraphStore(tmp_path / "hotel-fork.rl")
    engine = Engine(store, HOTEL)
    yield engine, engine.start_run(seed=1).timeline_id
    store.close()


def idle(engine, timeline, staff):
    return engine.submit(timeline, "assign_staff", {"staff": staff, "task": "prepare_room", "target": "room-303"})


def lee(engine, timeline):
    return next(e.props for e in engine.world_view(timeline).entities if e.id == "guest-lee")


def snapshot(engine, timeline):
    world = engine.world_view(timeline)
    return (
        {e.id: e.props for e in world.entities},
        sorted((r.type, r.source, r.target) for r in world.relationships),
    )


def test_a_branch_forked_at_turn_1_has_the_hotel_as_it_was_after_turn_1(game):
    engine, main = game
    idle(engine, main, IDLERS[0])
    after_one = snapshot(engine, main)
    engine.submit(main, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})
    idle(engine, main, IDLERS[1])
    assert lee(engine, main)["satisfaction"] == 55

    branch = engine.fork(main, 1).timeline_id

    assert snapshot(engine, branch) == after_one
    assert lee(engine, branch)["satisfaction"] == 65
    assert (engine.timeline_status(branch).turn, engine.timeline_status(branch).sim_time) == (1, 10)


def test_a_branch_forked_at_turn_1_plays_turn_2_at_t_plus_20_and_the_parent_is_untouched(game):
    engine, main = game
    idle(engine, main, IDLERS[0])
    idle(engine, main, IDLERS[1])
    parent_world = snapshot(engine, main)
    parent_history = engine.history(main)

    branch = engine.fork(main, 1).timeline_id
    result = engine.submit(branch, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})

    assert (result.turn, result.sim_time) == (2, 20)
    assert snapshot(engine, main) == parent_world
    assert engine.history(main) == parent_history
    assert [t.number for t in engine.history(branch).turns] == [1, 2]
    assert engine.history(branch).turns[0].action == parent_history.turns[0].action


def test_the_same_decisions_after_a_fork_reproduce_the_parents_outcome(game):
    engine, main = game
    plan = [
        ("assign_staff", {"staff": IDLERS[0], "task": "prepare_room", "target": "room-303"}),
        ("relocate_guest", {"guest": "guest-lee", "room": "room-303"}),
        ("assign_staff", {"staff": IDLERS[1], "task": "prepare_room", "target": "room-303"}),
        ("assign_staff", {"staff": IDLERS[2], "task": "prepare_room", "target": "room-303"}),
    ]
    for kind, params in plan:
        assert engine.submit(main, kind, params).status == "accepted"

    branch = engine.fork(main, 1).timeline_id
    replayed = [engine.submit(branch, kind, params) for kind, params in plan[1:]]

    assert snapshot(engine, branch) == snapshot(engine, main)
    parent_turns = engine.history(main).turns
    assert [[e.summary for e in r.cascade] for r in replayed] == [
        [e.summary for e in t.cascade] for t in parent_turns[1:]
    ]
    assert [r.sim_time for r in replayed] == [t.sim_time for t in parent_turns[1:]]


def test_forking_the_ended_timeline_one_turn_before_the_end_lets_a_different_decision_play_out(game):
    engine, main = game
    for staff in IDLERS:
        idle(engine, main, staff)
    assert engine.timeline_status(main).status == "ended"

    at_end = engine.fork(main, 6).timeline_id
    branch = engine.fork(main, 5).timeline_id
    result = engine.submit(branch, "relocate_guest", {"guest": "guest-lee", "room": "room-303"})

    assert engine.timeline_status(at_end).status == "ended"
    assert (result.turn, result.sim_time, result.ended) == (6, 60, True)
    assert result.end_reason == "The VIP wedding party arrived at T+60 min"
