"""The demo script, through the Engine seam: it rebuilds the same Run every time, with the story it promises."""

import dataclasses

from consequence.demo import build_demo
from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL


def plain(value, entity_ids):
    """The value as plain data, with Relate's relationship elementIds taken out (they are not assumed to repeat)."""
    if dataclasses.is_dataclass(value):
        return plain(dataclasses.asdict(value), entity_ids)
    if isinstance(value, dict):
        if {"source", "target", "type", "id"} <= value.keys() or {"only_in", "target", "type", "id"} <= value.keys():
            value = {k: v for k, v in value.items() if k != "id"}
        return {
            k: plain([i for i in v if i in entity_ids], entity_ids) if k.startswith("highlight") else plain(v, entity_ids)
            for k, v in value.items()
            if k != "relationship_id"
        }
    if isinstance(value, list):
        return [plain(v, entity_ids) for v in value]
    return value


def read_everything(path):
    store = GraphStore(path)
    try:
        engine = Engine(store, HOTEL)
        run = engine.run_view("run-1")
        main, branch = "run-1-t1", "run-1-t2"
        entity_ids = {e.id for e in engine.world_view(main).entities}
        return {
            "run": run,
            "histories": [engine.history(t) for t in (main, branch)],
            "worlds": [engine.world_view(t) for t in (main, branch)],
            "scores": [engine.score(t) for t in (main, branch)],
            "comparison": engine.compare(main, branch),
        }, entity_ids
    finally:
        store.close()


def test_building_the_demo_twice_gives_identical_results_through_the_engine(tmp_path):
    first, second = tmp_path / "first.rl", tmp_path / "second.rl"
    build_demo(first)
    build_demo(second)

    (a, ids_a), (b, ids_b) = read_everything(first), read_everything(second)

    assert ids_a == ids_b
    assert plain(a, ids_a) == plain(b, ids_b)


def test_rebuilding_over_an_existing_store_starts_from_scratch(tmp_path):
    path = tmp_path / "demo.rl"
    build_demo(path)
    build_demo(path)

    data, _ = read_everything(path)

    assert [t.id for t in data["run"].timelines] == ["run-1-t1", "run-1-t2"]


def test_the_demo_tells_a_comparable_story_with_a_rejection_and_a_chance_outcome(tmp_path):
    path = tmp_path / "demo.rl"
    demo = build_demo(path)
    data, _ = read_everything(path)
    main_history, branch_history = data["histories"]
    main_score, branch_score = data["scores"]
    comparison = data["comparison"]

    assert (demo.run_id, demo.main, demo.branch) == ("run-1", "run-1-t1", "run-1-t2")
    assert (main_score.provisional, branch_score.provisional) == (False, False)
    assert (main_score.total, branch_score.total, comparison.score.delta, comparison.shared_turn) == (64, 79, 15, 1)
    assert [t.action.type for t in main_history.turns] == [
        "relocate_guest", "call_contractor", "compensate_guest", "assign_staff", "assign_staff", "assign_staff",
    ]
    assert [t.action.type for t in branch_history.turns] == [
        "relocate_guest", "call_contractor", "assign_staff", "relocate_guest", "compensate_guest", "assign_staff",
    ]
    assert [r.reasons for t in main_history.turns for r in t.rejected_before] == [
        ["Room 201 is out of service"],
        ["a discount is a refund and the No refunds policy is active"],
    ]
    chances = [(e.type, c.happened) for t in main_history.turns for e in t.cascade for c in e.chance]
    assert chances == [("chance_resolved", False), ("bad_review_posted", True)]
    assert branch_history.turns[1].action.params == {"urgency": "emergency"}
