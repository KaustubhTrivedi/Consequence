"""Engine seam: reading a Timeline's history and explaining an Event, straight from the graph.

Reuses the counters Scenario from the submit tests so engine behaviour stays independent of the hotel.
"""

import pytest
from test_engine_submit import COUNTERS

from consequence.engine import Engine, UnknownEvent, UnknownTimeline
from consequence.graph_store import GraphStore


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "history.rl")
    yield s
    s.close()


def test_history_lists_turns_in_order_with_actions_cascades_and_rejections(store):
    engine = Engine(store, COUNTERS)
    timeline = engine.start_run(seed=1).timeline_id
    engine.submit(timeline, "bump", {"counter": "a", "by": 0}, input_text="do nothing")
    engine.submit(timeline, "bump", {"counter": "a", "by": 5}, input_text="make a bigger")
    engine.submit(timeline, "bump", {"counter": "b", "by": 500})
    engine.submit(timeline, "bump", {"counter": "zzz", "by": 1})
    engine.submit(timeline, "bump", {"counter": "b", "by": 1})
    engine.submit(timeline, "nope", {})

    history = engine.history(timeline)

    assert history.timeline_id == timeline
    assert [t.number for t in history.turns] == [1, 2]
    first, second = history.turns

    assert [(r.type, r.params, r.input_text, r.reasons) for r in first.rejected_before] == [
        ("bump", {"counter": "a", "by": 0}, "do nothing", ["by must be positive"]),
    ]
    assert (first.action.id, first.action.type, first.action.params, first.action.input_text) == (
        f"{timeline}-act-1", "bump", {"counter": "a", "by": 5}, "make a bigger",
    )
    assert [(e.id, e.type, e.summary, e.cause) for e in first.cascade] == [
        (f"{timeline}-ev-1", "bumped", "a rose by 5", f"{timeline}-act-1"),
        (f"{timeline}-ev-2", "fed", "b was fed", f"{timeline}-ev-1"),
        (f"{timeline}-ev-3", "marked", "b saw its feeder", f"{timeline}-ev-2"),
        (f"{timeline}-ev-4", "clock_advanced", "The clock advanced 1 minutes to T+1 min", f"{timeline}-act-1"),
    ]
    assert [(c.kind, c.entity, c.property, c.before, c.after) for c in first.cascade[0].changes] == [
        ("set", "a", "value", 1, 6),
    ]
    [seen] = [r for r in engine.world_view(timeline).relationships if r.type == "SEEN"]
    [link] = first.cascade[2].changes
    assert (link.kind, link.entity, link.property, link.before, link.after, link.relationship_id) == (
        "link", "b", "SEEN", None, "a", seen.id,
    )

    assert [(r.type, r.reasons) for r in second.rejected_before] == [
        ("bump", ["b would exceed 100"]),
        ("bump", ["there is no counter zzz"]),
    ]
    assert second.action.params == {"counter": "b", "by": 1}
    assert [r.reasons for r in history.rejected_after] == [["unknown action type 'nope'"]]


def test_history_of_a_fresh_timeline_is_empty(store):
    engine = Engine(store, COUNTERS)
    timeline = engine.start_run(seed=1).timeline_id
    history = engine.history(timeline)
    assert (history.turns, history.rejected_after) == ([], [])


def test_history_of_an_unknown_timeline_is_an_error(store):
    with pytest.raises(UnknownTimeline):
        Engine(store, COUNTERS).history("run-404-t1")


def test_explain_walks_the_causal_chain_from_the_root_action(store):
    engine = Engine(store, COUNTERS)
    timeline = engine.start_run(seed=1).timeline_id
    engine.submit(timeline, "bump", {"counter": "a", "by": 5})
    [seen] = [r for r in engine.world_view(timeline).relationships if r.type == "SEEN"]

    explanation = engine.explain(f"{timeline}-ev-3")

    assert explanation.event_id == f"{timeline}-ev-3"
    assert explanation.action.id == f"{timeline}-act-1"
    assert (explanation.action.type, explanation.action.params) == ("bump", {"counter": "a", "by": 5})
    assert [(s.id, s.summary) for s in explanation.chain] == [
        (f"{timeline}-ev-1", "a rose by 5"),
        (f"{timeline}-ev-2", "b was fed"),
        (f"{timeline}-ev-3", "b saw its feeder"),
    ]
    assert [(c.entity, c.before, c.after) for c in explanation.chain[1].changes] == [("b", 2, 3)]
    assert explanation.highlight == ["a", "b", seen.id]

    root = engine.explain(f"{timeline}-ev-1")
    assert [s.id for s in root.chain] == [f"{timeline}-ev-1"]
    assert root.highlight == ["a"]


def test_explain_an_unknown_event_is_an_error(store):
    with pytest.raises(UnknownEvent):
        Engine(store, COUNTERS).explain("run-404-t1-ev-1")


def test_rejected_actions_are_listed_in_the_order_they_were_attempted(store):
    engine = Engine(store, COUNTERS)
    timeline = engine.start_run(seed=1).timeline_id
    for n in range(1, 13):
        engine.submit(timeline, "bump", {"counter": f"c{n}", "by": 1})

    history = engine.history(timeline)

    assert [r.reasons[0] for r in history.rejected_after] == [f"there is no counter c{n}" for n in range(1, 13)]
