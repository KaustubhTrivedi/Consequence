"""Each Turn in /history carries the entity and relationship ids to light for its Cascade, resolved to the
Timeline's own relationships: a Branch's inherited Turns name the Branch's copies, not its parent's."""

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from consequence.api import create_app
from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenario import (
    ActionType,
    EntitySpec,
    EventSpec,
    Link,
    RelationshipSpec,
    Scenario,
    Unlink,
    World,
)


class To(BaseModel):
    to: str


def _move(world, params):
    here = world.related("x", "AT")[0]
    return [EventSpec("moved", f"x moved to {params.to}", [Unlink("AT", "x", here), Link("AT", "x", params.to)])]


MOVER = Scenario(
    "mover",
    lambda: World(
        [EntitySpec("x", "Thing", {}), EntitySpec("p", "Place", {}), EntitySpec("q", "Place", {}), EntitySpec("r", "Place", {})],
        [RelationshipSpec("AT", "x", "p")],
    ),
    (ActionType("move", "Move x", To, _move),),
)


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "highlight.rl")
    yield s
    s.close()


def at_edge(engine, timeline, target):
    [edge] = [r for r in engine.world_view(timeline).relationships if r.type == "AT" and r.target == target]
    return edge.id


def test_a_turns_highlight_is_its_cascade_in_causal_order_with_the_live_relationship(store):
    engine = Engine(store, MOVER)
    main = engine.start_run(seed=1).timeline_id
    engine.submit(main, "move", {"to": "q"})

    [turn] = engine.history(main).turns

    assert turn.highlight == ["x", "p", at_edge(engine, main, "q"), "q"]


def test_a_branch_inherits_turns_lit_through_its_own_relationship_copies(store):
    engine = Engine(store, MOVER)
    main = engine.start_run(seed=1).timeline_id
    engine.submit(main, "move", {"to": "q"})
    engine.submit(main, "move", {"to": "r"})
    branch = engine.fork(main, 1).timeline_id

    parent_edge = at_edge(engine, main, "r")
    own_edge = at_edge(engine, branch, "q")
    assert parent_edge != own_edge

    [inherited] = engine.history(branch).turns
    assert inherited.highlight == ["x", "p", own_edge, "q"]

    engine.submit(branch, "move", {"to": "r"})
    shared, own = engine.history(branch).turns
    assert shared.highlight == ["x", "p", "q"], "the Branch moved x on again: that edge is gone from its world"
    assert own.highlight == ["x", "q", at_edge(engine, branch, "r"), "r"]
    assert parent_edge not in own.highlight and parent_edge not in inherited.highlight


def test_a_link_a_later_turn_removed_is_left_out_but_its_entities_stay(store):
    engine = Engine(store, MOVER)
    main = engine.start_run(seed=1).timeline_id
    engine.submit(main, "move", {"to": "q"})
    engine.submit(main, "move", {"to": "r"})

    first, second = engine.history(main).turns

    assert first.highlight == ["x", "p", "q"]
    assert second.highlight == ["x", "q", at_edge(engine, main, "r"), "r"]


@pytest.mark.parametrize("fork", [False, True])
def test_an_earlier_turn_does_not_highlight_a_recreated_relationship(store, fork):
    engine = Engine(store, MOVER)
    main = engine.start_run(seed=1).timeline_id
    engine.submit(main, "move", {"to": "q"})
    timeline = engine.fork(main, 1).timeline_id if fork else main
    original = at_edge(engine, timeline, "q")
    engine.submit(timeline, "move", {"to": "r"})
    engine.submit(timeline, "move", {"to": "q"})

    first, _, latest = engine.history(timeline).turns
    recreated = at_edge(engine, timeline, "q")
    assert recreated != original
    assert first.highlight == ["x", "p", "q"]
    assert latest.highlight == ["x", "r", recreated, "q"]


def test_the_history_endpoint_serves_each_turns_highlight(tmp_path):
    with TestClient(create_app(tmp_path / "api-highlight.rl")) as client:
        timeline = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        suggestion = next(
            s for s in client.get(f"/timelines/{timeline}/suggestions").json() if s["label"] == "Move Lee family to Room 303"
        )
        accepted = client.post(
            f"/timelines/{timeline}/actions", json={"type": suggestion["type"], "params": suggestion["params"]}
        ).json()

        [turn] = client.get(f"/timelines/{timeline}/history").json()["turns"]
        assert turn["highlight"] == accepted["highlight"]

        branch = client.post(f"/timelines/{timeline}/fork", json={"at_turn": 1}).json()["timeline_id"]
        world = client.get(f"/timelines/{branch}/world").json()
        assert world["timeline_id"] == branch
        branch_edges = {r["id"] for r in world["relationships"]}
        [inherited] = client.get(f"/timelines/{branch}/history").json()["turns"]
        assert world["turn"] == inherited["number"] == 1
        lit_edges = [i for i in inherited["highlight"] if i not in {e["id"] for e in world["entities"]}]
        assert lit_edges and set(lit_edges) <= branch_edges
        assert not set(lit_edges) & {r["id"] for r in client.get(f"/timelines/{timeline}/world").json()["relationships"]}
