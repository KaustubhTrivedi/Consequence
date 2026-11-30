"""Engine seam: starting a Run and reading a Timeline's world.

Uses a tiny Scenario so engine behaviour stays independent of the hotel.
"""

import pytest

from consequence.engine import Engine, UnknownTimeline
from consequence.graph_store import GraphStore
from consequence.scenario import EntitySpec, RelationshipSpec, Scenario, World


def counters_world() -> World:
    return World(
        entities=[
            EntitySpec("a", "Counter", {"value": 1, "tags": ["x"]}),
            EntitySpec("b", "Counter", {"value": 2}),
        ],
        relationships=[RelationshipSpec("FEEDS", "a", "b")],
    )


COUNTERS = Scenario(name="counters", build_world=counters_world)


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "engine.rl")
    yield s
    s.close()


def test_started_run_shows_the_initial_world(store):
    engine = Engine(store, COUNTERS)
    run = engine.start_run(seed=7)

    world = engine.world_view(run.timeline_id)

    assert sorted((e.id, e.label, e.props) for e in world.entities) == [
        ("a", "Counter", {"value": 1, "tags": ["x"]}),
        ("b", "Counter", {"value": 2}),
    ]
    assert [(r.type, r.source, r.target) for r in world.relationships] == [("FEEDS", "a", "b")]


def test_each_run_has_its_own_timeline_and_world(store):
    engine = Engine(store, COUNTERS)
    first = engine.start_run(seed=1)
    second = engine.start_run(seed=2)

    assert first.run_id != second.run_id
    assert first.timeline_id != second.timeline_id
    assert len(engine.world_view(first.timeline_id).entities) == 2
    assert len(engine.world_view(second.timeline_id).entities) == 2


def test_unknown_timeline_is_reported(store):
    engine = Engine(store, COUNTERS)
    with pytest.raises(UnknownTimeline):
        engine.world_view("run-404-t1")


@pytest.mark.parametrize(
    "world",
    [
        World([EntitySpec("a", "Bad Label")], []),
        World([EntitySpec("a", "Entity")], []),
        World([EntitySpec("a", "A"), EntitySpec("b", "A")], [RelationshipSpec("X]->() DETACH DELETE (n", "a", "b")]),
    ],
)
def test_scenario_with_unsafe_names_is_refused_and_nothing_is_written(store, world):
    engine = Engine(store, Scenario("bad", lambda: world))
    with pytest.raises(ValueError):
        engine.start_run(seed=1)
    ok = Engine(store, COUNTERS).start_run(seed=1)
    assert ok.run_id == "run-1"


def test_relationship_to_unknown_entity_is_refused(store):
    world = World([EntitySpec("a", "A")], [RelationshipSpec("LINKS", "a", "ghost")])
    with pytest.raises(ValueError, match="ghost"):
        Engine(store, Scenario("bad", lambda: world)).start_run(seed=1)


def test_run_survives_reopening_the_store(tmp_path):
    path = tmp_path / "persist.rl"
    store = GraphStore(path)
    run = Engine(store, COUNTERS).start_run(seed=3)
    before = Engine(store, COUNTERS).world_view(run.timeline_id)
    store.close()

    reopened = GraphStore(path)
    after = Engine(reopened, COUNTERS).world_view(run.timeline_id)
    next_run = Engine(reopened, COUNTERS).start_run(seed=4)
    reopened.close()

    assert after == before
    assert next_run.run_id == "run-2"


def test_duplicate_entity_uid_is_refused(store):
    world = World([EntitySpec("a", "A"), EntitySpec("a", "B")], [])
    with pytest.raises(ValueError, match="'a'"):
        Engine(store, Scenario("bad", lambda: world)).start_run(seed=1)


def test_parallel_relationships_have_distinct_stable_ids(tmp_path):
    world = World(
        [EntitySpec("a", "A"), EntitySpec("b", "B")],
        [RelationshipSpec("LINKS", "a", "b"), RelationshipSpec("LINKS", "a", "b")],
    )
    path = tmp_path / "rels.rl"
    store = GraphStore(path)
    engine = Engine(store, Scenario("parallel", lambda: world))
    timeline = engine.start_run(seed=1).timeline_id
    ids = [r.id for r in engine.world_view(timeline).relationships]
    store.close()
    reopened = GraphStore(path)
    ids_after = [r.id for r in Engine(reopened, Scenario("parallel", lambda: world)).world_view(timeline).relationships]
    reopened.close()

    assert len(set(ids)) == 2
    assert ids_after == ids


def test_scenario_cannot_use_engine_relationship_types(store):
    world = World([EntitySpec("a", "A"), EntitySpec("b", "B")], [RelationshipSpec("FORKED_FROM", "a", "b")])
    with pytest.raises(ValueError, match="reserved"):
        Engine(store, Scenario("bad", lambda: world)).start_run(seed=1)
