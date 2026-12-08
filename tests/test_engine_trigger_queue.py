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


def test_reachable_leaves_out_ringing_callers_and_is_empty_while_a_call_is_open(game):
    """A ringing call waits in the queue without blocking the line: its Character is answered rather than called."""
    engine, timeline = game
    bump_counter(engine, timeline, "a")
    assert reachable(engine, timeline) == ["cy", "dee"]

    engine.answer_conversation(engine.current_conversation(timeline).id)
    assert reachable(engine, timeline) == []


def test_reachable_returns_after_the_last_call_ends(game):
    engine, timeline = game
    call = engine.open_conversation(timeline, "dee")

    engine.close_conversation(call.id, "hung up")

    assert reachable(engine, timeline) == ["ann", "bob", "cy", "dee"]


def test_declining_every_ringing_call_makes_every_character_reachable_again(game):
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


# --- A call with a Character covers that Character's trigger (AGENTS.md, owner decision 2026-12-03) ---


def test_a_character_on_the_line_is_not_waiting(game):
    engine, timeline = game
    engine.open_conversation(timeline, "ann")

    bump_counter(engine, timeline, "a")  # ann's own trigger and bob's become ready

    assert waiting(engine, timeline) == [("bob", "bob: a reads 2")]


def test_the_call_covers_the_trigger_so_the_character_does_not_ring_back(game):
    engine, timeline = game
    call = engine.open_conversation(timeline, "ann")
    bump_counter(engine, timeline, "a")

    engine.close_conversation(call.id, "hung up")

    # Bob was waiting and rings; ann, whose trigger was ready during her own call, does not ring back.
    assert who_rings(engine, timeline) == ("bob", "ringing")
    engine.decline_conversation(engine.current_conversation(timeline).id)
    assert engine.current_conversation(timeline) is None
    assert waiting(engine, timeline) == []
    # Later Turns don't ring her either: her trigger fired once, and the call covered it.
    bump_counter(engine, timeline, "a")
    assert engine.current_conversation(timeline) is None


def test_a_call_that_ends_by_any_route_covers_the_trigger(game):
    engine, timeline = game
    for reason in ("Character ended", "exchange cap"):
        branch = engine.fork(timeline, 0).timeline_id
        call = engine.open_conversation(branch, "ann")
        bump_counter(engine, branch, "a")
        engine.append_exchange(call.id, [TranscriptLine("participant", "hi"), TranscriptLine("ann", "ok")], close=reason)
        assert who_rings(engine, branch) == ("bob", "ringing"), reason
        assert waiting(engine, branch) == [], reason


def test_a_trigger_that_is_not_ready_when_the_call_ends_is_not_covered(store):
    ready = {"on": True}
    scenario = Scenario(
        "bells", world, (BUMP,),
        characters=(Character("ann", "Ann", opening_trigger=lambda w: "ann" if ready["on"] else None),),
        clock_step=5, turn_cap=6,
    )
    engine = Engine(store, scenario)
    ready["on"] = False
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.open_conversation(timeline, "ann")
    engine.close_conversation(call.id, "hung up")  # not ready at the close: nothing is covered

    ready["on"] = True
    bump_counter(engine, timeline, "a")

    assert who_rings(engine, timeline) == ("ann", "ringing")


def test_a_branch_forked_before_the_close_does_not_see_the_covered_mark(game):
    engine, timeline = game
    call = engine.open_conversation(timeline, "ann")
    bump_counter(engine, timeline, "a")  # Turn 1: ann's and bob's triggers are ready
    bump_counter(engine, timeline, "a")  # Turn 2
    engine.close_conversation(call.id, "hung up")  # closes between Turns 2 and 3, covering ann's trigger
    assert who_rings(engine, timeline) == ("bob", "ringing")
    bump_counter(engine, timeline, "a")  # Turn 3

    # Forked at Turn 2, before the close: the call is inherited still open, with no cover, so ann rings in
    # the Branch. Bob's call rang at Turn 1, so it is inherited, but still ringing: nobody had picked it up, so it
    # spends nothing and bob rings in the Branch too.
    early = engine.fork(timeline, 2).timeline_id
    assert [c.status for c in engine.conversations(early)] == ["open", "ringing", "ringing", "ringing"]  # inherited, then its own
    assert who_rings(engine, early) == ("ann", "ringing")
    assert waiting(engine, early) == [("bob", "bob: a reads 3")]

    # Forked at Turn 3, after the close: the call is inherited closed and covering ann, so ann doesn't ring in the
    # Branch. Bob's call is inherited still ringing, so bob rings his own call there, and nobody else waits.
    late = engine.fork(timeline, 3).timeline_id
    assert [c.status for c in engine.conversations(late)] == ["closed", "ringing", "ringing"]
    assert who_rings(engine, late) == ("bob", "ringing")
    assert waiting(engine, late) == []


# --- A failing trigger check after a commit never fails the commit ---


def test_a_trigger_that_raises_after_a_turn_does_not_fail_the_turn_and_is_retried(store, caplog):
    boom = {"on": True}

    def flaky(w):
        if boom["on"]:
            raise RuntimeError("bad trigger")
        return "ann: rings" if w.entity("a")["value"] >= 2 else None

    scenario = Scenario(
        "bells", world, (BUMP,), characters=(Character("ann", "Ann", opening_trigger=flaky),), clock_step=5, turn_cap=6
    )
    engine = Engine(store, scenario)
    boom["on"] = False
    timeline = engine.start_run(seed=1).timeline_id
    boom["on"] = True

    result = engine.submit(timeline, "bump", {"counter": "a"})

    assert result.status == "accepted"
    assert turns(engine, timeline) == 1
    assert engine.current_conversation(timeline) is None
    assert "bad trigger" in caplog.text
    boom["on"] = False
    bump_counter(engine, timeline, "b")
    assert who_rings(engine, timeline) == ("ann", "ringing")


def test_a_trigger_that_raises_when_a_call_ends_does_not_fail_the_close(store, caplog):
    boom = {"on": False}

    def flaky(w):
        if boom["on"]:
            raise RuntimeError("bad trigger")
        return None

    scenario = Scenario(
        "bells", world, (BUMP,),
        characters=(Character("ann", "Ann", opening_trigger=flaky), Character("dee", "Dee")), clock_step=5, turn_cap=6,
    )
    engine = Engine(store, scenario)
    timeline = engine.start_run(seed=1).timeline_id
    call = engine.open_conversation(timeline, "dee")
    boom["on"] = True

    closed = engine.close_conversation(call.id, "hung up")
    declined_target = engine.open_conversation(timeline, "dee")
    engine.append_exchange(declined_target.id, [TranscriptLine("participant", "hi")], close="exchange cap")

    assert closed.status == "closed"
    assert engine.conversation(declined_target.id).status == "closed"
    assert "bad trigger" in caplog.text


# --- One read: current, waiting and reachable together ---


def test_calls_gives_current_waiting_and_reachable_in_one_read(game):
    engine, timeline = game
    idle = engine.calls(timeline)
    assert (idle.current, idle.waiting) == (None, [])
    assert [(c.uid, c.available) for c in idle.reachable] == [
        ("ann", True), ("bob", True), ("cy", True), ("dee", True)
    ]

    bump_counter(engine, timeline, "a")
    ringing = engine.calls(timeline)
    assert (ringing.current.character, ringing.current.status) == ("ann", "ringing")
    assert [w.uid for w in ringing.waiting] == ["bob"]
    # Ringing callers are answered, not called; the others can still be called while nothing is open.
    assert [(c.uid, c.available) for c in ringing.reachable] == [
        ("ann", False), ("bob", False), ("cy", True), ("dee", True)
    ]
    engine.answer_conversation(ringing.current.id)
    assert [c.available for c in engine.calls(timeline).reachable] == [False] * 4


def test_calls_of_an_ended_timeline_has_nothing_available(store):
    scenario = Scenario("bells", world, (BUMP,), characters=(ANN, DEE), clock_step=5, turn_cap=1)
    engine = Engine(store, scenario)
    timeline = engine.start_run(seed=1).timeline_id
    bump_counter(engine, timeline, "a")

    calls = engine.calls(timeline)

    assert calls.current is None and calls.waiting == []
    assert [c.available for c in calls.reachable] == [False, False]


def test_calls_of_an_unknown_timeline_raises(game):
    from consequence.engine import UnknownTimeline

    engine, _ = game
    with pytest.raises(UnknownTimeline):
        engine.calls("nope")
