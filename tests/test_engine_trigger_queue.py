"""Engine seam: the trigger queue (ADR-0004, ADR-0005). Ready triggers ring one at a time in Scenario order;
the rest wait, and are checked again whenever a call ends by any route, with no Turn.

Uses a tiny bells Scenario with several Characters so engine behaviour stays independent of the hotel.
"""

import pytest
from pydantic import BaseModel

from consequence.engine import Engine, TranscriptLine
from consequence.graph_store import GraphStore
from consequence.scenario import ActionType, Character, EntitySpec, EventSpec, Scenario, SetProperty, World


class Target(BaseModel):
    counter: str


def world() -> World:
    return World(
        [
            EntitySpec("a", "Counter", {"value": 1}),
            EntitySpec("b", "Counter", {"value": 1}),
            *(EntitySpec(uid, "Person", {"name": uid.title()}) for uid in ("ann", "bob", "cy", "dee")),
        ],
        [],
    )


def bump(world, params):
    value = world.entity(params.counter)["value"]
    return [EventSpec("bumped", f"bumped {params.counter}", [SetProperty(params.counter, "value", value + 1)])]


def rings_at(counter: str, threshold: int, who: str):
    def trigger(world):
        return f"{who}: {counter} reads {world.entity(counter)['value']}" if world.entity(counter)["value"] >= threshold else None

    return trigger


BUMP = ActionType("bump", "Raise a counter", Target, bump)
# Scenario order is priority: when counter a reaches 2, ann outranks bob. Cy waits on counter b; dee never rings.
ANN = Character("ann", "Ann", opening_trigger=rings_at("a", 2, "ann"))
BOB = Character("bob", "Bob", opening_trigger=rings_at("a", 2, "bob"))
CY = Character("cy", "Cy", opening_trigger=rings_at("b", 2, "cy"))
DEE = Character("dee", "Dee")
BELLS = Scenario("bells", world, (BUMP,), characters=(ANN, BOB, CY, DEE), clock_step=5, turn_cap=6)
# The same Characters, listed in the opposite order.
REVERSED = Scenario("bells", world, (BUMP,), characters=(CY, BOB, ANN, DEE), clock_step=5, turn_cap=6)


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "queue.rl")
    yield s
    s.close()


@pytest.fixture
def game(store):
    engine = Engine(store, BELLS)
    return engine, engine.start_run(seed=1).timeline_id


def bump_counter(engine, timeline, counter):
    assert engine.submit(timeline, "bump", {"counter": counter}).status == "accepted"


def who_rings(engine, timeline):
    call = engine.current_conversation(timeline)
    return None if call is None else (call.character, call.status)


def waiting(engine, timeline):
    return [(w.uid, w.opening_reason) for w in engine.waiting(timeline)]


def reachable(engine, timeline):
    return [c.uid for c in engine.reachable(timeline)]


def turns(engine, timeline):
    return len(engine.history(timeline).turns)


def test_ready_triggers_ring_in_scenario_order_and_the_rest_wait(game):
    engine, timeline = game
    assert waiting(engine, timeline) == []

    bump_counter(engine, timeline, "a")

    assert who_rings(engine, timeline) == ("ann", "ringing")
    assert waiting(engine, timeline) == [("bob", "bob: a reads 2")]


def test_the_order_of_the_scenario_sets_the_priority(store):
    engine = Engine(store, REVERSED)
    timeline = engine.start_run(seed=1).timeline_id

    bump_counter(engine, timeline, "a")

    assert who_rings(engine, timeline) == ("bob", "ringing")
    assert waiting(engine, timeline) == [("ann", "ann: a reads 2")]


def test_a_trigger_that_is_not_ready_is_neither_ringing_nor_waiting(game):
    engine, timeline = game
    bump_counter(engine, timeline, "a")

    assert "cy" not in [w[0] for w in waiting(engine, timeline)]


def test_hanging_up_rings_the_next_waiting_character_without_a_turn(game):
    engine, timeline = game
    bump_counter(engine, timeline, "a")
    first = engine.current_conversation(timeline)
    engine.answer_conversation(first.id)
    before = turns(engine, timeline)

    engine.close_conversation(first.id, "hung up")

    assert who_rings(engine, timeline) == ("bob", "ringing")
    assert engine.current_conversation(timeline).opening_reason == "bob: a reads 2"
    assert waiting(engine, timeline) == []
    assert turns(engine, timeline) == before


def test_declining_rings_the_next_waiting_character(game):
    engine, timeline = game
    bump_counter(engine, timeline, "a")

    engine.decline_conversation(engine.current_conversation(timeline).id)

    assert who_rings(engine, timeline) == ("bob", "ringing")


def test_a_character_ending_the_call_rings_the_next(game):
    engine, timeline = game
    bump_counter(engine, timeline, "a")
    first = engine.current_conversation(timeline)
    engine.answer_conversation(first.id)

    engine.append_exchange(first.id, [TranscriptLine("participant", "hi"), TranscriptLine("ann", "bye")], close="Character ended")

    assert who_rings(engine, timeline) == ("bob", "ringing")


def test_the_exchange_cap_closing_a_call_rings_the_next(game):
    engine, timeline = game
    bump_counter(engine, timeline, "a")
    first = engine.current_conversation(timeline)
    engine.answer_conversation(first.id)

    engine.append_exchange(first.id, [TranscriptLine("participant", "hi"), TranscriptLine("ann", "ok")], close="exchange cap")

    assert who_rings(engine, timeline) == ("bob", "ringing")


def test_a_trigger_that_became_ready_during_a_call_rings_when_it_ends(game):
    engine, timeline = game
    bump_counter(engine, timeline, "a")
    first = engine.current_conversation(timeline)
    engine.answer_conversation(first.id)
    engine.close_conversation(engine.current_conversation(timeline).id, "hung up")  # not first: bob rings now
    bob = engine.current_conversation(timeline)
    engine.answer_conversation(bob.id)

    # Cy's trigger becomes ready while bob's call is open: a Turn made mid-call, so cy waits.
    bump_counter(engine, timeline, "b")
    assert who_rings(engine, timeline) == ("bob", "open")
    assert waiting(engine, timeline) == [("cy", "cy: b reads 2")]

    engine.close_conversation(bob.id, "hung up")

    assert who_rings(engine, timeline) == ("cy", "ringing")
    assert waiting(engine, timeline) == []


def test_a_character_rings_at_most_once_so_nothing_rings_when_all_have_rung(game):
    engine, timeline = game
    bump_counter(engine, timeline, "a")
    engine.decline_conversation(engine.current_conversation(timeline).id)  # ann
    engine.decline_conversation(engine.current_conversation(timeline).id)  # bob

    assert engine.current_conversation(timeline) is None
    assert waiting(engine, timeline) == []


def test_a_call_the_participant_placed_ending_also_checks_the_triggers(game):
    engine, timeline = game
    call = engine.open_conversation(timeline, "dee")
    bump_counter(engine, timeline, "a")
    assert who_rings(engine, timeline) == ("dee", "open")
    assert waiting(engine, timeline) == [("ann", "ann: a reads 2"), ("bob", "bob: a reads 2")]

    engine.close_conversation(call.id, "hung up")

    assert who_rings(engine, timeline) == ("ann", "ringing")
    assert waiting(engine, timeline) == [("bob", "bob: a reads 2")]


def test_nothing_rings_or_waits_on_an_ended_timeline(store):
    scenario = Scenario(
        "bells", world, (BUMP,), characters=(ANN, BOB, CY, DEE), clock_step=5, turn_cap=2
    )
    engine = Engine(store, scenario)
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.open_conversation(timeline, "dee")
    bump_counter(engine, timeline, "a")
    assert waiting(engine, timeline) == [("ann", "ann: a reads 2"), ("bob", "bob: a reads 2")]
    bump_counter(engine, timeline, "b")  # the turn cap ends the Timeline and closes the call

    assert engine.timeline_status(timeline).status == "ended"
    assert engine.current_conversation(timeline) is None
    assert waiting(engine, timeline) == []
    assert reachable(engine, timeline) == []
    assert engine.conversation(call.id).close_reason == "Timeline ended"


def test_reachable_lists_every_character_when_no_call_is_going(game):
    engine, timeline = game

    assert reachable(engine, timeline) == ["ann", "bob", "cy", "dee"]


def test_reachable_is_empty_while_a_call_rings_or_is_open(game):
    engine, timeline = game
    bump_counter(engine, timeline, "a")
    assert reachable(engine, timeline) == []

    engine.answer_conversation(engine.current_conversation(timeline).id)
    assert reachable(engine, timeline) == []


def test_reachable_returns_after_the_last_call_ends(game):
    engine, timeline = game
    call = engine.open_conversation(timeline, "dee")

    engine.close_conversation(call.id, "hung up")

    assert reachable(engine, timeline) == ["ann", "bob", "cy", "dee"]


def test_a_waiting_character_can_also_be_reached(game):
    engine, timeline = game
    call = engine.open_conversation(timeline, "dee")
    bump_counter(engine, timeline, "a")
    engine.close_conversation(call.id, "hung up")
    # ann is ringing now; bob waits, and nobody can be called until ann's call ends.
    engine.decline_conversation(engine.current_conversation(timeline).id)
    engine.decline_conversation(engine.current_conversation(timeline).id)
    assert reachable(engine, timeline) == ["ann", "bob", "cy", "dee"]


def test_unknown_timeline_raises(game):
    from consequence.engine import UnknownTimeline

    engine, _ = game
    with pytest.raises(UnknownTimeline):
        engine.waiting("nope")
    with pytest.raises(UnknownTimeline):
        engine.reachable("nope")


def test_a_branch_forked_with_a_ready_trigger_rings_in_order_and_its_waiting_list_is_its_own(game):
    engine, timeline = game
    bump_counter(engine, timeline, "a")
    engine.decline_conversation(engine.current_conversation(timeline).id)  # ann rang in the parent after Turn 1

    # Forked at Turn 1: ann's call rang after Turn 1 (after_turn == 1, not < 1), so it is not inherited.
    branch = engine.fork(timeline, 1).timeline_id

    assert who_rings(engine, branch) == ("ann", "ringing")
    assert waiting(engine, branch) == [("bob", "bob: a reads 2")]
    engine.decline_conversation(engine.current_conversation(branch).id)
    assert who_rings(engine, branch) == ("bob", "ringing")
    # The parent's own queue is untouched.
    assert who_rings(engine, timeline) == ("bob", "ringing")


def test_a_branch_does_not_wait_on_characters_whose_calls_it_inherits(game):
    engine, timeline = game
    bump_counter(engine, timeline, "a")
    engine.decline_conversation(engine.current_conversation(timeline).id)  # ann, after Turn 1
    engine.decline_conversation(engine.current_conversation(timeline).id)  # bob, after Turn 1
    bump_counter(engine, timeline, "b")  # Turn 2: cy rings after it, so a Branch at 2 does not inherit that call

    branch = engine.fork(timeline, 2).timeline_id

    assert {c.character for c in engine.conversations(branch)} >= {"ann", "bob"}
    assert who_rings(engine, branch) == ("cy", "ringing")
    assert waiting(engine, branch) == []
