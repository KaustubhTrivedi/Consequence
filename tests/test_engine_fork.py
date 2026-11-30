"""Engine seam: forking a Timeline at a Turn into a Branch (ADR-0003).

Uses small Scenarios so engine behaviour stays independent of the hotel.
"""

import pytest
from pydantic import BaseModel
from test_engine_submit import COUNTERS

from consequence.engine import Engine, InvalidForkPoint, TimelineEnded, UnknownRun, UnknownTimeline
from consequence.graph_store import GraphStore
from consequence.scenario import (
    ActionType,
    EntitySpec,
    EventSpec,
    Link,
    RelationshipSpec,
    Scenario,
    SetProperty,
    Unlink,
    World,
)

COUNTERS_CAPPED = Scenario(
    "capped", COUNTERS.build_world, COUNTERS.action_types, COUNTERS.rules, turn_cap=2,
)


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "fork.rl")
    yield s
    s.close()


def snapshot(engine, timeline):
    """Entities and relationships of a Timeline, free of per-Timeline ids."""
    world = engine.world_view(timeline)
    return (
        {e.id: e.props for e in world.entities},
        sorted((r.type, r.source, r.target) for r in world.relationships),
    )


def three_turns(engine):
    timeline = engine.start_run(seed=1).timeline_id
    engine.submit(timeline, "bump", {"counter": "a", "by": 5})
    engine.submit(timeline, "bump", {"counter": "a", "by": 10})
    engine.submit(timeline, "bump", {"counter": "b", "by": 1})
    return timeline


def test_a_branch_starts_with_the_world_as_it_was_after_the_fork_turn(store):
    engine = Engine(store, COUNTERS)
    main = three_turns(engine)

    assert snapshot(engine, main) == (
        {"a": {"value": 16}, "b": {"value": 5}},
        [("FEEDS", "a", "b"), ("SEEN", "b", "a"), ("SEEN", "b", "a")],
    )
    after_1 = engine.fork(main, 1).timeline_id
    after_0 = engine.fork(main, 0).timeline_id
    after_3 = engine.fork(main, 3).timeline_id

    assert snapshot(engine, after_1) == (
        {"a": {"value": 6}, "b": {"value": 3}},
        [("FEEDS", "a", "b"), ("SEEN", "b", "a")],
    )
    assert snapshot(engine, after_0) == ({"a": {"value": 1}, "b": {"value": 2}}, [("FEEDS", "a", "b")])
    assert snapshot(engine, after_3) == snapshot(engine, main)
    assert [after_1, after_0, after_3] == ["run-1-t2", "run-1-t3", "run-1-t4"]


def test_forking_undoes_relationship_changes_and_properties_a_turn_added(store):
    def shift(world, params):
        here = world.related("x", "AT")[0]
        return [
            EventSpec("moved", f"x moved to {params.to}", [Unlink("AT", "x", here), Link("AT", "x", params.to)]),
        ]

    def tag(world, params):
        return [EventSpec("tagged", "x was tagged", [SetProperty("x", "tag", "hot")])]

    class To(BaseModel):
        to: str

    class Nothing(BaseModel):
        pass

    scenario = Scenario(
        "mover",
        lambda: World(
            [EntitySpec("x", "Thing", {"v": 0}), EntitySpec("p", "Place", {}), EntitySpec("q", "Place", {})],
            [RelationshipSpec("AT", "x", "p")],
        ),
        (ActionType("move", "Move x", To, shift), ActionType("tag", "Tag x", Nothing, tag)),
    )
    engine = Engine(store, scenario)
    main = engine.start_run(seed=1).timeline_id
    engine.submit(main, "move", {"to": "q"})
    engine.submit(main, "tag", {})
    engine.submit(main, "move", {"to": "p"})

    before_any = snapshot(engine, engine.fork(main, 0).timeline_id)
    after_move = snapshot(engine, engine.fork(main, 1).timeline_id)
    after_tag = snapshot(engine, engine.fork(main, 2).timeline_id)

    assert before_any == ({"x": {"v": 0}, "p": {}, "q": {}}, [("AT", "x", "p")])
    assert after_move == ({"x": {"v": 0}, "p": {}, "q": {}}, [("AT", "x", "q")])
    assert after_tag == ({"x": {"v": 0, "tag": "hot"}, "p": {}, "q": {}}, [("AT", "x", "q")])
    assert snapshot(engine, main) == ({"x": {"v": 0, "tag": "hot"}, "p": {}, "q": {}}, [("AT", "x", "p")])


def test_a_branch_continues_numbering_ids_and_the_clock_from_the_fork_point(store):
    engine = Engine(store, COUNTERS)
    main = three_turns(engine)
    branch = engine.fork(main, 1).timeline_id

    status = engine.timeline_status(branch)
    assert (status.run_id, status.status, status.turn, status.sim_time, status.turn_cap) == (
        "run-1", "active", 1, 1, 100,
    )

    result = engine.submit(branch, "bump", {"counter": "b", "by": 20})

    assert (result.turn, result.sim_time, result.action_id) == (2, 2, "run-1-t2-act-2")
    assert [e.id for e in result.cascade] == ["run-1-t2-ev-1", "run-1-t2-ev-2"]
    assert [(c.before, c.after) for c in result.cascade[0].changes] == [(3, 23)]
    assert engine.timeline_status(branch).turn == 2
    # Unique ids: the parent's Turn 2 and the Branch's Turn 2 are different Turns.
    assert engine.history(main).turns[1].action.id == "run-1-t1-act-2"


def test_the_parent_is_unchanged_by_the_fork_and_by_branch_actions(store):
    engine = Engine(store, COUNTERS)
    main = three_turns(engine)
    world_before, history_before, status_before = (
        snapshot(engine, main), engine.history(main), engine.timeline_status(main),
    )

    branch = engine.fork(main, 1).timeline_id
    engine.submit(branch, "bump", {"counter": "a", "by": 40})
    engine.submit(branch, "bump", {"counter": "b", "by": 1000})  # rejected in the Branch only

    assert snapshot(engine, main) == world_before
    assert engine.history(main) == history_before
    assert engine.timeline_status(main) == status_before
    assert snapshot(engine, branch)[0] == {"a": {"value": 46}, "b": {"value": 4}}


def test_branch_history_is_the_shared_turns_then_its_own(store):
    engine = Engine(store, COUNTERS)
    main = engine.start_run(seed=1).timeline_id
    engine.submit(main, "bump", {"counter": "a", "by": 0})  # rejected before Turn 1
    engine.submit(main, "bump", {"counter": "a", "by": 5})
    engine.submit(main, "bump", {"counter": "zzz", "by": 1})  # rejected after the fork point
    engine.submit(main, "bump", {"counter": "a", "by": 10})
    branch = engine.fork(main, 1).timeline_id
    engine.submit(branch, "bump", {"counter": "b", "by": 0})  # rejected in the Branch, before its Turn 2
    engine.submit(branch, "bump", {"counter": "b", "by": 7}, input_text="feed b")
    engine.submit(branch, "bump", {"counter": "zzz", "by": 1})

    history = engine.history(branch)

    assert history.timeline_id == branch
    assert [(t.number, t.sim_time, t.action.id, t.action.params) for t in history.turns] == [
        (1, 1, "run-1-t1-act-1", {"counter": "a", "by": 5}),
        (2, 2, "run-1-t2-act-2", {"counter": "b", "by": 7}),
    ]
    assert [[r.reasons for r in t.rejected_before] for t in history.turns] == [
        [["by must be positive"]],
        [["by must be positive"]],
    ]
    assert [r.reasons for r in history.rejected_after] == [["there is no counter zzz"]]
    assert [e.id for e in history.turns[0].cascade] == [
        "run-1-t1-ev-1", "run-1-t1-ev-2", "run-1-t1-ev-3", "run-1-t1-ev-4",
    ]
    assert [e.id for e in history.turns[1].cascade] == ["run-1-t2-ev-1", "run-1-t2-ev-2"]
    # The parent's own history still shows its Turn 2.
    assert [t.action.params for t in engine.history(main).turns] == [
        {"counter": "a", "by": 5}, {"counter": "a", "by": 10},
    ]


def test_a_branch_can_be_forked_again_including_at_a_turn_it_inherited(store):
    engine = Engine(store, COUNTERS)
    main = three_turns(engine)
    first = engine.fork(main, 2).timeline_id
    engine.submit(first, "bump", {"counter": "b", "by": 50})
    engine.submit(first, "bump", {"counter": "a", "by": 1})

    inherited = engine.fork(first, 1)
    own = engine.fork(first, 3)
    latest = engine.fork(first, 4)

    assert (inherited.timeline_id, inherited.parent_id, inherited.at_turn) == ("run-1-t3", first, 1)
    assert snapshot(engine, inherited.timeline_id) == snapshot(engine, engine.fork(main, 1).timeline_id)
    assert snapshot(engine, own.timeline_id)[0] == {"a": {"value": 16}, "b": {"value": 54}}
    assert snapshot(engine, latest.timeline_id) == snapshot(engine, first)
    deep = engine.submit(inherited.timeline_id, "bump", {"counter": "a", "by": 1})
    assert (deep.turn, deep.action_id, deep.cascade[0].changes[0].after) == (2, "run-1-t3-act-2", 7)
    assert [t.action.id for t in engine.history(own.timeline_id).turns] == [
        "run-1-t1-act-1", "run-1-t1-act-2", "run-1-t2-act-3",
    ]


def test_the_fork_is_linked_to_its_parent_turn_and_the_run(store):
    engine = Engine(store, COUNTERS)
    main = three_turns(engine)
    branch = engine.fork(main, 2).timeline_id
    grand = engine.fork(branch, 1).timeline_id
    root_fork = engine.fork(main, 0).timeline_id

    def query(cypher):
        return store.run(lambda tx: tx.execute(cypher))

    assert query(
        "MATCH (t:Timeline)-[f:FORKED_FROM]->(x) "
        "RETURN t.id AS t, f.at_turn AS at, labels(x) AS x, x.id AS id ORDER BY t"
    ) == [
        {"t": branch, "at": 2, "x": ["Turn"], "id": f"{main}-turn-2"},
        {"t": grand, "at": 1, "x": ["Turn"], "id": f"{main}-turn-1"},
        {"t": root_fork, "at": 0, "x": ["Timeline"], "id": main},
    ]
    assert query("MATCH (:Run {id: 'run-1'})-[:HAS_TIMELINE]->(t:Timeline) RETURN t.id AS id ORDER BY id") == [
        {"id": i} for i in (main, branch, grand, root_fork)
    ]
    engine.submit(branch, "bump", {"counter": "a", "by": 1})
    assert query("MATCH (a:Turn {id: 'run-1-t1-turn-2'})-[:NEXT]->(b:Turn) RETURN b.id AS id ORDER BY id") == [
        {"id": "run-1-t1-turn-3"},
        {"id": "run-1-t2-turn-3"},
    ]


def test_run_view_is_the_timeline_tree(store):
    engine = Engine(store, COUNTERS)
    main = three_turns(engine)
    branch = engine.fork(main, 1).timeline_id
    engine.fork(branch, 0)
    engine.submit(branch, "bump", {"counter": "a", "by": 1})

    view = engine.run_view("run-1")

    assert (view.run_id, view.scenario, view.seed) == ("run-1", "counters", 1)
    assert [(n.id, n.name, n.parent_id, n.fork_turn, n.status, n.turn) for n in view.timelines] == [
        ("run-1-t1", "Main", None, None, "active", 3),
        ("run-1-t2", "Branch 1", "run-1-t1", 1, "active", 2),
        ("run-1-t3", "Branch 2", "run-1-t2", 0, "active", 0),
    ]
    with pytest.raises(UnknownRun):
        engine.run_view("run-9")


def test_forking_an_ended_timeline_yields_an_active_branch_unless_the_fork_point_was_the_end(store):
    engine = Engine(store, COUNTERS_CAPPED)
    main = engine.start_run(seed=1).timeline_id
    engine.submit(main, "bump", {"counter": "a", "by": 1})
    engine.submit(main, "bump", {"counter": "a", "by": 1})
    assert engine.timeline_status(main).status == "ended"

    midway = engine.fork(main, 1).timeline_id
    at_end = engine.fork(main, 2).timeline_id

    status = engine.timeline_status(midway)
    assert (status.status, status.turns_remaining) == ("active", 1)
    ended = engine.timeline_status(at_end)
    assert (ended.status, ended.end_reason, ended.turns_remaining) == ("ended", "Turn cap of 2 reached", 0)
    with pytest.raises(TimelineEnded):
        engine.submit(at_end, "bump", {"counter": "a", "by": 1})
    result = engine.submit(midway, "bump", {"counter": "b", "by": 9})
    assert (result.turn, result.ended, result.end_reason) == (2, True, "Turn cap of 2 reached")


def test_bad_fork_points_are_refused_and_create_nothing(store):
    engine = Engine(store, COUNTERS)
    main = three_turns(engine)

    for bad in (-1, 4):
        with pytest.raises(InvalidForkPoint):
            engine.fork(main, bad)
    with pytest.raises(UnknownTimeline):
        engine.fork("run-9-t1", 0)

    assert [n.id for n in engine.run_view("run-1").timelines] == [main]
