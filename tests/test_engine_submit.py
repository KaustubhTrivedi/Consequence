"""Engine seam: submitting an Action runs its Cascade and records it in the graph.

Uses a tiny counters Scenario so engine behaviour stays independent of the hotel.
"""

import pytest
from pydantic import BaseModel

from consequence.engine import Accepted, CascadeLimitExceeded, Engine, Rejected, UnknownTimeline
from consequence.graph_store import GraphStore
from consequence.scenario import (
    ActionType,
    EntitySpec,
    EventSpec,
    Link,
    RelationshipSpec,
    Rule,
    Scenario,
    SetProperty,
    Unlink,
    World,
)


class Bump(BaseModel):
    counter: str
    by: int


def bump_effect(world, params):
    value = world.entity(params.counter)["value"]
    return [EventSpec("bumped", f"{params.counter} rose by {params.by}",
                      [SetProperty(params.counter, "value", value + params.by)], {"counter": params.counter})]


def feed_rule(world, event):
    out = []
    for target in world.related(event.data["counter"], "FEEDS"):
        value = world.entity(target)["value"]
        out.append(EventSpec("fed", f"{target} was fed", [SetProperty(target, "value", value + 1)], {"counter": target}))
    return out


def mark_rule(world, event):
    return [EventSpec("marked", f"{event.data['counter']} saw its feeder",
                      [Link("SEEN", event.data["counter"], "a")])]


def world() -> World:
    return World(
        [EntitySpec("a", "Counter", {"value": 1}), EntitySpec("b", "Counter", {"value": 2})],
        [RelationshipSpec("FEEDS", "a", "b")],
    )


def bump_preconditions(world, params):
    reasons = []
    if world.entity(params.counter) is None:
        return [f"there is no counter {params.counter}"]
    if params.by <= 0:
        reasons.append("by must be positive")
    if world.entity(params.counter)["value"] + params.by > 100:
        reasons.append(f"{params.counter} would exceed 100")
    return reasons


BUMP = ActionType("bump", "Raise a counter", Bump, bump_effect, bump_preconditions)
COUNTERS = Scenario(
    "counters", world, (BUMP,),
    (Rule("bumped", feed_rule), Rule("fed", mark_rule)),
)


class Echo(BaseModel):
    pass


def echo_effect(world, params):
    return [EventSpec("echo", "echo")]


RUNAWAY = Scenario(
    "runaway", world,
    (ActionType("echo", "Never stops", Echo, echo_effect),),
    (Rule("echo", lambda w, e: [EventSpec("echo", "echo again")]),),
)


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "submit.rl")
    yield s
    s.close()


def values(engine, timeline):
    return {e.id: e.props["value"] for e in engine.world_view(timeline).entities}


def test_accepted_action_returns_its_cascade_in_causal_order(store):
    engine = Engine(store, COUNTERS)
    timeline = engine.start_run(seed=1).timeline_id

    result = engine.submit(timeline, "bump", {"counter": "a", "by": 5}, input_text="make a bigger")

    assert result.turn == 1
    assert [(e.type, e.summary) for e in result.cascade] == [
        ("bumped", "a rose by 5"),
        ("fed", "b was fed"),
        ("marked", "b saw its feeder"),
        ("clock_advanced", "The clock advanced 1 minutes to T+1 min"),
    ]
    first, second, third, clock = result.cascade
    assert clock.cause == result.action_id
    assert first.cause == result.action_id
    assert second.cause == first.id
    assert third.cause == second.id
    assert [(c.kind, c.entity, c.property, c.before, c.after) for c in first.changes] == [("set", "a", "value", 1, 6)]
    assert [(c.kind, c.entity, c.property, c.before, c.after) for c in second.changes] == [("set", "b", "value", 2, 3)]
    [seen] = [r for r in engine.world_view(timeline).relationships if r.type == "SEEN"]
    assert (seen.source, seen.target) == ("b", "a")
    assert third.changes[0].relationship_id == seen.id
    assert result.highlight == ["a", "b", seen.id]
    assert values(engine, timeline) == {"a": 6, "b": 3}


def test_turns_are_numbered_and_each_cascade_starts_from_the_current_world(store):
    engine = Engine(store, COUNTERS)
    timeline = engine.start_run(seed=1).timeline_id
    first = engine.submit(timeline, "bump", {"counter": "b", "by": 1})
    second = engine.submit(timeline, "bump", {"counter": "b", "by": 10})

    assert (first.turn, second.turn) == (1, 2)
    assert [(c.before, c.after) for c in second.cascade[0].changes] == [(3, 13)]
    assert second.cascade[0].id != first.cascade[0].id


def test_history_is_recorded_in_the_graph(store):
    engine = Engine(store, COUNTERS)
    timeline = engine.start_run(seed=1).timeline_id
    engine.submit(timeline, "bump", {"counter": "a", "by": 5}, input_text="make a bigger")
    engine.submit(timeline, "bump", {"counter": "b", "by": 1})

    def query(cypher):
        return store.run(lambda tx: tx.execute(cypher, {"t": timeline}))

    [action] = query(
        "MATCH (:Turn {number: 1})-[:STARTED_BY]->(a:Action) "
        "RETURN a.type AS type, a.params_json AS p, a.input_text AS text, a.status AS status"
    )
    assert action == {"type": "bump", "p": '{"by": 5, "counter": "a"}', "text": "make a bigger", "status": "accepted"}
    assert query("MATCH (:Turn {number: 1})-[:NEXT]->(t:Turn) RETURN t.number AS n") == [{"n": 2}]
    chain = query(
        "MATCH (e:Event)-[:CAUSED_BY]->(c) WHERE e.id STARTS WITH $t "
        "RETURN e.seq AS seq, e.type AS type, labels(c)[0] AS cause ORDER BY e.id"
    )
    assert chain[:3] == [
        {"seq": 1, "type": "bumped", "cause": "Action"},
        {"seq": 2, "type": "fed", "cause": "Event"},
        {"seq": 3, "type": "marked", "cause": "Event"},
    ]
    assert query(
        "MATCH (:Event {type: 'bumped'})-[r:AFFECTED]->(n:Entity {uid: 'a'}) "
        "RETURN r.property AS property, r.before AS before, r.after AS after ORDER BY before"
    ) == [
        {"property": "value", "before": 1, "after": 6},
    ]
    assert query("MATCH (e:Event)-[:IN_TURN]->(:Turn {number: 1}) RETURN count(e) AS n") == [{"n": 4}]


def test_runaway_cascade_aborts_and_persists_nothing(store):
    engine = Engine(store, RUNAWAY, cascade_limit=5)
    timeline = engine.start_run(seed=1).timeline_id
    before = engine.world_view(timeline)

    with pytest.raises(CascadeLimitExceeded):
        engine.submit(timeline, "echo", {})

    assert engine.world_view(timeline) == before
    assert store.run(lambda tx: tx.execute("MATCH (n) WHERE n:Turn OR n:Action OR n:Event RETURN count(n) AS n")) == [{"n": 0}]


def test_cascade_exactly_at_the_limit_is_allowed(store):
    # Three Events from the Action's Cascade plus the clock Event.
    engine = Engine(store, COUNTERS, cascade_limit=4)
    timeline = engine.start_run(seed=1).timeline_id
    assert len(engine.submit(timeline, "bump", {"counter": "a", "by": 1}).cascade) == 4


def graph_counts(store):
    return store.run(lambda tx: tx.execute(
        "MATCH (n) WHERE n:Turn OR n:Event RETURN count(n) AS n"
    ))


@pytest.mark.parametrize(
    ("action_type", "params", "reasons"),
    [
        ("nope", {}, ["unknown action type 'nope'"]),
        ("bump", {"counter": "a"}, ["by: Field required"]),
        ("bump", {"counter": "zzz", "by": 1}, ["there is no counter zzz"]),
        ("bump", {"counter": "a", "by": 0}, ["by must be positive"]),
        ("bump", {"counter": "a", "by": -200}, ["by must be positive"]),
        ("bump", {"counter": "b", "by": 500}, ["b would exceed 100"]),
    ],
)
def test_rejected_action_returns_its_reasons_and_leaves_the_world_unchanged(store, action_type, params, reasons):
    engine = Engine(store, COUNTERS)
    timeline = engine.start_run(seed=1).timeline_id
    before = engine.world_view(timeline)

    result = engine.submit(timeline, action_type, params)

    assert isinstance(result, Rejected)
    assert result.reasons == reasons
    assert engine.world_view(timeline) == before
    assert graph_counts(store) == [{"n": 0}]


def test_non_integer_parameter_is_rejected_by_the_schema_check(store):
    engine = Engine(store, COUNTERS)
    timeline = engine.start_run(seed=1).timeline_id

    result = engine.submit(timeline, "bump", {"counter": "a", "by": "lots"})

    assert isinstance(result, Rejected)
    assert result.reasons[0].startswith("by: ")


def test_rejections_are_recorded_after_a_separate_write_and_consume_no_turn_number(store):
    engine = Engine(store, COUNTERS)
    timeline = engine.start_run(seed=1).timeline_id

    first = engine.submit(timeline, "bump", {"counter": "a", "by": 0}, input_text="do nothing")
    engine.submit(timeline, "bump", {"counter": "a", "by": 1})
    second = engine.submit(timeline, "bump", {"counter": "a", "by": 0})
    accepted = engine.submit(timeline, "bump", {"counter": "a", "by": 1})

    assert (first.action_id, second.action_id) == (f"{timeline}-rej-1", f"{timeline}-rej-2")
    assert isinstance(accepted, Accepted) and accepted.turn == 2
    rows = store.run(lambda tx: tx.execute(
        "MATCH (a:Action {status: 'rejected'})-[r:ATTEMPTED_IN]->(:Timeline {id: $t}) "
        "RETURN a.id AS id, a.type AS type, a.params_json AS p, a.input_text AS text, "
        "a.reason AS reason, r.after_turn AS after ORDER BY id",
        {"t": timeline},
    ))
    assert rows == [
        {"id": f"{timeline}-rej-1", "type": "bump", "p": '{"by": 0, "counter": "a"}',
         "text": "do nothing", "reason": "by must be positive", "after": 0},
        {"id": f"{timeline}-rej-2", "type": "bump", "p": '{"by": 0, "counter": "a"}',
         "text": None, "reason": "by must be positive", "after": 1},
    ]


def test_rejected_action_in_an_unknown_timeline_is_an_error(store):
    engine = Engine(store, COUNTERS)
    with pytest.raises(UnknownTimeline):
        engine.submit("run-404-t1", "nope", {})
    with pytest.raises(UnknownTimeline):
        engine.submit("run-404-t1", "bump", {"counter": "a", "by": 0})


def explode_effect(world, params):
    raise RuntimeError("scenario bug")


EXPLODING = Scenario("exploding", world, (ActionType("boom", "Raises", Echo, explode_effect),))


def test_an_effect_that_raises_is_an_engine_fault_not_a_rejection(store):
    engine = Engine(store, EXPLODING)
    timeline = engine.start_run(seed=1).timeline_id
    before = engine.world_view(timeline)

    with pytest.raises(RuntimeError, match="scenario bug"):
        engine.submit(timeline, "boom", {})

    assert engine.world_view(timeline) == before
    assert store.run(lambda tx: tx.execute("MATCH (a:Action) RETURN count(a) AS n")) == [{"n": 0}]


class Tamper(BaseModel):
    change: str


def tamper_effect(world, params):
    changes = {
        "uid": SetProperty("a", "uid", "z"),
        "timeline_id": SetProperty("a", "timeline_id", "other"),
        "unlink-reserved": Unlink("IN_TURN", "a", "b"),
    }
    return [EventSpec("tampered", "tampered", [changes[params.change]])]


TAMPERING = Scenario("tampering", world, (ActionType("tamper", "Touch engine data", Tamper, tamper_effect),))


@pytest.mark.parametrize("change", ["uid", "timeline_id", "unlink-reserved"])
def test_scenario_changes_cannot_touch_engine_owned_data(store, change):
    engine = Engine(store, TAMPERING)
    timeline = engine.start_run(seed=1).timeline_id
    before = engine.world_view(timeline)

    with pytest.raises(ValueError, match="engine"):
        engine.submit(timeline, "tamper", {"change": change})

    assert engine.world_view(timeline) == before
    assert store.run(lambda tx: tx.execute("MATCH (n) WHERE n:Turn OR n:Action OR n:Event RETURN count(n) AS n")) == [{"n": 0}]


def test_link_events_affect_both_ends_of_the_relationship(store):
    engine = Engine(store, COUNTERS)
    timeline = engine.start_run(seed=1).timeline_id
    engine.submit(timeline, "bump", {"counter": "a", "by": 5})

    def affected(uid):
        return store.run(lambda tx: tx.execute(
            "MATCH (:Event {type: 'marked'})-[r:AFFECTED]->(n:Entity {uid: $u}) "
            "RETURN r.property AS property, r.before AS before, r.after AS after",
            {"u": uid},
        ))

    assert affected("b") == [{"property": "SEEN", "before": None, "after": "a"}]
    assert affected("a") == [{"property": "SEEN", "before": None, "after": "b"}]
