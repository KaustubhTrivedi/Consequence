"""Engine seam: the recap of a closed Conversation (ADR-0004).

A Character's Scenario-written `recap(world, agreed)` produces it; without one the engine falls back to a
domain-free list of the agreed Actions' outcomes. The recap is fixed when the call closes, by any route.
Uses a tiny keepers Scenario so engine behaviour stays independent of the hotel.
"""

from dataclasses import replace

import pytest
from pydantic import BaseModel

from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.scenario import (
    ActionType,
    AgreedAction,
    Character,
    EntitySpec,
    EventSpec,
    RelationshipSpec,
    Scenario,
    SetProperty,
    World,
)


class Target(BaseModel):
    counter: str


def world() -> World:
    return World(
        [
            EntitySpec("a", "Counter", {"value": 1}),
            EntitySpec("b", "Counter", {"value": 1}),
            EntitySpec("keeper", "Person", {"name": "Keeper"}),
            EntitySpec("warden", "Person", {"name": "Warden"}),
        ],
        [RelationshipSpec("LOOKS_AFTER", "keeper", "a")],
    )


def bump(world, params):
    value = world.entity(params.counter)["value"]
    return [EventSpec("bumped", f"bumped {params.counter}", [SetProperty(params.counter, "value", value + 1)])]


def poke_preconditions(world, params):
    if params.counter not in world.related(world.actor, "LOOKS_AFTER"):
        return [f"{world.actor} does not look after {params.counter}"]
    return []


def poke(world, params):
    return [EventSpec("poked", f"poked {params.counter}", [SetProperty(params.counter, "poked", True)])]


def warden_recap(world, agreed):
    done = [f"{a.type}:{a.status}:{a.actor}" for a in agreed]
    return f"Counter a reads {world.entity('a')['value']}. Agreed: {', '.join(done) or 'nothing'}"


BUMP = ActionType("bump", "Raise a counter", Target, bump)
POKE = ActionType("poke", "Poke a counter you look after", Target, poke, poke_preconditions, performer="character")
KEEPER = Character("keeper", "Keeper", ("poke",))
WARDEN = Character("warden", "Warden", ("poke",), recap=warden_recap)
KEEPERS = Scenario("keepers", world, (BUMP, POKE), characters=(KEEPER, WARDEN), clock_step=5, turn_cap=10)


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "recap.rl")
    yield s
    s.close()


@pytest.fixture
def game(store):
    engine = Engine(store, KEEPERS)
    timeline = engine.start_run(seed=1).timeline_id
    return engine, timeline


def test_a_call_that_is_still_going_has_no_recap(game):
    engine, timeline = game
    call = engine.open_conversation(timeline, "keeper")
    assert call.recap is None
    assert engine.conversation(call.id).recap is None


def test_the_fallback_recap_says_nothing_was_agreed_for_a_call_with_no_agreements(game):
    engine, timeline = game
    call = engine.open_conversation(timeline, "keeper")

    closed = engine.close_conversation(call.id, "hung up")

    assert closed.recap == "Nothing was agreed."
    assert engine.conversation(call.id).recap == "Nothing was agreed."


def test_the_fallback_recap_lists_accepted_and_refused_actions_in_the_order_they_were_agreed(game):
    engine, timeline = game
    call = engine.open_conversation(timeline, "keeper")
    engine.submit(timeline, "poke", {"counter": "a"}, actor="keeper", conversation_id=call.id)
    engine.submit(timeline, "poke", {"counter": "b"}, actor="keeper", conversation_id=call.id)
    engine.submit(timeline, "bump", {"counter": "b"}, conversation_id=call.id)

    closed = engine.close_conversation(call.id, "hung up")

    assert closed.recap == (
        "Accepted: poke by Keeper (poked a)\n"
        "Refused: poke by Keeper: keeper does not look after b\n"
        "Accepted: bump by the Participant (bumped b)"
    )


def test_actions_outside_the_call_are_not_in_its_recap(game):
    engine, timeline = game
    engine.submit(timeline, "bump", {"counter": "a"})
    call = engine.open_conversation(timeline, "keeper")
    engine.submit(timeline, "bump", {"counter": "b"})
    engine.submit(timeline, "poke", {"counter": "a"}, actor="keeper", conversation_id=call.id)

    assert engine.close_conversation(call.id, "hung up").recap == "Accepted: poke by Keeper (poked a)"


def test_a_scenario_recap_is_used_and_reads_the_agreed_actions_and_the_world(store):
    engine = Engine(store, KEEPERS)
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.open_conversation(timeline, "warden")
    engine.submit(timeline, "bump", {"counter": "a"}, conversation_id=call.id)
    engine.submit(timeline, "poke", {"counter": "b"}, actor="warden", conversation_id=call.id)

    closed = engine.close_conversation(call.id, "hung up")

    assert closed.recap == "Counter a reads 2. Agreed: bump:accepted:participant, poke:rejected:warden"


def test_the_recap_is_fixed_when_the_call_closes_not_recomputed_later(store):
    engine = Engine(store, KEEPERS)
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.open_conversation(timeline, "warden")
    closed = engine.close_conversation(call.id, "hung up")
    assert closed.recap == "Counter a reads 1. Agreed: nothing"

    engine.submit(timeline, "bump", {"counter": "a"})

    assert engine.conversation(call.id).recap == "Counter a reads 1. Agreed: nothing"


def test_the_agreed_actions_carry_their_type_params_actor_status_reasons_and_outcome(store):
    seen: list[AgreedAction] = []

    def spy(world, agreed):
        seen.extend(agreed)
        return "ok"

    scenario = Scenario(
        "keepers", world, (BUMP, POKE), characters=(Character("keeper", "Keeper", ("poke",), recap=spy),), turn_cap=10
    )
    engine = Engine(store, scenario)
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.open_conversation(timeline, "keeper")
    engine.submit(timeline, "poke", {"counter": "a"}, actor="keeper", conversation_id=call.id)
    engine.submit(timeline, "poke", {"counter": "b"}, actor="keeper", conversation_id=call.id)

    engine.close_conversation(call.id, "hung up")

    accepted, refused = seen
    assert (accepted.type, accepted.params, accepted.actor, accepted.status, accepted.reasons, accepted.summary) == (
        "poke", {"counter": "a"}, "keeper", "accepted", [], "poked a",
    )
    assert (refused.type, refused.params, refused.actor, refused.status, refused.reasons, refused.summary) == (
        "poke", {"counter": "b"}, "keeper", "rejected", ["keeper does not look after b"], None,
    )


def test_a_declined_call_gets_a_recap_too(store):
    ringing = replace(
        KEEPERS, characters=(Character("keeper", "Keeper", ("poke",), opening_trigger=lambda w: "ring"),)
    )
    engine = Engine(store, ringing)
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.current_conversation(timeline)

    declined = engine.decline_conversation(call.id)

    assert declined.recap == "Nothing was agreed."


def test_a_call_closed_by_the_end_of_the_timeline_gets_a_recap(store):
    engine = Engine(store, replace(KEEPERS, turn_cap=2))
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.open_conversation(timeline, "keeper")
    engine.submit(timeline, "bump", {"counter": "a"}, conversation_id=call.id)

    # The cap of 2 Turns ends the Timeline on the second accepted Turn.
    engine.submit(timeline, "bump", {"counter": "b"})

    ended = engine.conversation(call.id)
    assert ended.close_reason == "Timeline ended"
    assert ended.recap == "Accepted: bump by the Participant (bumped a)"


def test_a_scenario_recap_that_raises_falls_back_to_the_default_so_closing_never_fails(store):
    def broken(world, agreed):
        raise RuntimeError("recap bug")

    scenario = replace(KEEPERS, characters=(Character("keeper", "Keeper", ("poke",), recap=broken),))
    engine = Engine(store, scenario)
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.open_conversation(timeline, "keeper")
    engine.submit(timeline, "poke", {"counter": "a"}, actor="keeper", conversation_id=call.id)

    closed = engine.close_conversation(call.id, "hung up")

    assert (closed.status, closed.recap) == ("closed", "Accepted: poke by Keeper (poked a)")
    assert engine.conversation(call.id).recap == closed.recap
