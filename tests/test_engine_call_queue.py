"""Engine seam: the call queue. Every ready trigger rings as a stored call; at most one call is open; answering a
ringing call or resuming a held one puts the open call on hold; a ringing call whose reason has passed is withdrawn;
and, when the Scenario's callers grow impatient, every Turn a caller waits is an Event in the world.

Uses a tiny bells Scenario so engine behaviour stays independent of the hotel.
"""

from dataclasses import replace

import pytest
from pydantic import BaseModel

from consequence.engine import (
    WITHDRAWN,
    ConversationChanged,
    ConversationClosed,
    ConversationNotHeld,
    ConversationNotRinging,
    ConversationOpen,
    Engine,
    TimelineEnded,
    TranscriptLine,
)
from consequence.graph_store import GraphStore
from consequence.scenario import (
    CALLER_WAITING,
    CLOCK_ADVANCED,
    IMPATIENCE,
    ActionType,
    Character,
    EntitySpec,
    EventSpec,
    Rule,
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
            EntitySpec("keeper", "Person", {"name": "Keeper", "mood": 10}),
            EntitySpec("porter", "Person", {"name": "Porter", "mood": 10}),
            EntitySpec("cook", "Person", {"name": "Cook", "mood": 10}),
        ],
        [],
    )


def bump(world, params):
    value = world.entity(params.counter)["value"]
    return [EventSpec("bumped", f"bumped {params.counter}", [SetProperty(params.counter, "value", value + 1)])]


def drop(world, params):
    value = world.entity(params.counter)["value"]
    return [EventSpec("dropped", f"dropped {params.counter}", [SetProperty(params.counter, "value", value - 1)])]


def rings_at(counter: str, threshold: int):
    def trigger(world):
        value = world.entity(counter)["value"]
        return f"{counter} reads {value}" if value >= threshold else None

    return trigger


def sulks(world, event):
    """A caller kept waiting past one Turn loses a point of mood each further Turn."""
    who = event.data["character"]
    if event.data["impatience"] <= 1:
        return []
    mood = world.entity(who)["mood"]
    return [EventSpec("sulked", f"{who} sulks", [SetProperty(who, "mood", mood - 1)])]


BUMP = ActionType("bump", "Raise a counter", Target, bump)
DROP = ActionType("drop", "Lower a counter", Target, drop)
KEEPER = Character("keeper", "Keeper", opening_trigger=rings_at("a", 2))
PORTER = Character("porter", "Porter", opening_trigger=rings_at("b", 2))
COOK = Character("cook", "Cook")
BELLS = Scenario(
    "bells", world, (BUMP, DROP), rules=(Rule(CALLER_WAITING, sulks),), characters=(KEEPER, PORTER, COOK),
    clock_step=5, turn_cap=6, callers_grow_impatient=True,
)


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "queue.rl")
    yield s
    s.close()


@pytest.fixture
def game(store):
    engine = Engine(store, BELLS)
    return engine, engine.start_run(seed=1).timeline_id


def both_ring(engine, timeline):
    """Turns 1 and 2: the keeper's trigger, then the porter's, is ready. Both ring; the keeper comes first."""
    engine.submit(timeline, "bump", {"counter": "a"})
    engine.submit(timeline, "bump", {"counter": "b"})
    calls = engine.calls(timeline)
    keeper, porter = calls.current, engine.conversation(calls.waiting[0].conversation_id)
    assert (keeper.character, porter.character) == ("keeper", "porter")
    return keeper, porter


def queue(engine, timeline):
    calls = engine.calls(timeline)
    current = (calls.current.character, calls.current.status) if calls.current else None
    return current, [(w.uid, w.status) for w in calls.waiting], [(h.uid, h.status) for h in calls.held]


# --- switching ---


def test_answering_a_waiting_call_puts_the_open_call_on_hold_and_resuming_swaps_back(game):
    engine, timeline = game
    keeper, porter = both_ring(engine, timeline)
    engine.answer_conversation(keeper.id)
    assert queue(engine, timeline) == (("keeper", "open"), [("porter", "ringing")], [])

    switched = engine.answer_conversation(porter.id)

    assert switched.status == "open"
    assert engine.conversation(keeper.id).status == "held"
    assert queue(engine, timeline) == (("porter", "open"), [], [("keeper", "held")])

    engine.resume_conversation(keeper.id)

    assert queue(engine, timeline) == (("keeper", "open"), [], [("porter", "held")])
    # Answered once: resuming keeps the answer, and the Transcript is the call's own.
    assert engine.conversation(keeper.id).outcome == "answered"


def test_a_held_call_takes_no_lines_and_nothing_can_be_agreed_in_it_until_it_is_resumed(game):
    engine, timeline = game
    keeper, porter = both_ring(engine, timeline)
    engine.answer_conversation(keeper.id)
    engine.append_exchange(keeper.id, [TranscriptLine("participant", "One moment.")])
    engine.answer_conversation(porter.id)

    with pytest.raises(ConversationClosed, match="held"):
        engine.append_exchange(keeper.id, [TranscriptLine("participant", "Still there?")])
    with pytest.raises(ConversationClosed, match="held"):
        engine.submit(timeline, "bump", {"counter": "a"}, None, "participant", keeper.id)
    with pytest.raises(ConversationClosed, match="held"):
        engine.dry_run(timeline, "bump", {"counter": "a"}, "participant", keeper.id)

    engine.resume_conversation(keeper.id)
    accepted = engine.submit(timeline, "bump", {"counter": "a"}, None, "participant", keeper.id, agreed_at=1)
    assert accepted.status == "accepted"
    assert [x.text for x in engine.conversation(keeper.id).transcript] == ["One moment."]


def test_hold_resume_and_hang_up_check_the_calls_status(game):
    engine, timeline = game
    keeper, porter = both_ring(engine, timeline)

    with pytest.raises(ConversationClosed):
        engine.hold_conversation(keeper.id)  # still ringing
    with pytest.raises(ConversationNotHeld):
        engine.resume_conversation(keeper.id)
    with pytest.raises(ConversationClosed):
        engine.close_conversation(keeper.id, "hung up")  # a ringing call is declined, not hung up

    engine.answer_conversation(keeper.id)
    held = engine.hold_conversation(keeper.id)
    assert held.status == "held"
    # Nothing is open now: the porter's ringing call is current, and the keeper waits on hold.
    assert queue(engine, timeline) == (("porter", "ringing"), [], [("keeper", "held")])
    # A held call can be hung up directly.
    closed = engine.close_conversation(keeper.id, "hung up")
    assert (closed.status, closed.outcome, closed.close_reason) == ("closed", "answered", "hung up")
    assert queue(engine, timeline) == (("porter", "ringing"), [], [])


def test_the_participant_can_place_a_call_while_others_ring_or_hold_but_not_while_one_is_open(game):
    engine, timeline = game
    keeper, porter = both_ring(engine, timeline)
    engine.answer_conversation(keeper.id)
    with pytest.raises(ConversationOpen) as busy:
        engine.open_conversation(timeline, "cook")
    assert busy.value.conversation_id == keeper.id

    engine.hold_conversation(keeper.id)
    with pytest.raises(ConversationOpen) as theirs:
        engine.open_conversation(timeline, "keeper")  # resume it instead
    assert theirs.value.conversation_id == keeper.id
    cook = engine.open_conversation(timeline, "cook")

    assert queue(engine, timeline) == (("cook", "open"), [("porter", "ringing")], [("keeper", "held")])
    assert [(c.uid, c.available) for c in engine.calls(timeline).reachable] == [
        ("keeper", False), ("porter", False), ("cook", False)
    ]
    assert cook.status == "open"


def test_the_timeline_ending_closes_every_live_call(store):
    engine = Engine(store, replace(BELLS, turn_cap=3))
    timeline = engine.start_run(seed=1).timeline_id
    keeper, porter = both_ring(engine, timeline)
    engine.answer_conversation(keeper.id)
    engine.answer_conversation(porter.id)  # the keeper goes on hold

    ending = engine.submit(timeline, "bump", {"counter": "a"}, None, "participant", porter.id)

    assert ending.ended
    assert [(c.character, c.status, c.outcome, c.close_reason) for c in engine.conversations(timeline)] == [
        ("keeper", "closed", "answered", "Timeline ended"),
        ("porter", "closed", "answered", "Timeline ended"),
    ]
    assert engine.calls(timeline).held == [] and engine.current_conversation(timeline) is None


def test_a_held_call_cannot_be_resumed_or_held_once_the_timeline_has_ended(store):
    engine = Engine(store, replace(BELLS, turn_cap=3))
    timeline = engine.start_run(seed=1).timeline_id
    keeper, porter = both_ring(engine, timeline)
    engine.answer_conversation(keeper.id)
    engine.hold_conversation(keeper.id)
    engine.submit(timeline, "bump", {"counter": "a"})  # Turn 3 ends the Timeline

    assert engine.conversation(keeper.id).status == "closed"
    with pytest.raises(ConversationNotHeld):
        engine.resume_conversation(keeper.id)
    with pytest.raises(TimelineEnded):
        engine.open_conversation(timeline, "cook")


# --- stored ringing ---


def test_a_caller_stays_in_the_queue_until_answered_then_withdraws_only_once_its_reason_has_passed(game):
    engine, timeline = game
    keeper, porter = both_ring(engine, timeline)
    engine.answer_conversation(keeper.id)
    engine.submit(timeline, "bump", {"counter": "a"})  # Turn 3: the porter still waits, his reason stands
    assert [w.conversation_id for w in engine.waiting(timeline)] == [porter.id]

    engine.submit(timeline, "drop", {"counter": "b"})  # Turn 4: b is back to 1, so the porter's reason has passed

    gone = engine.conversation(porter.id)
    assert (gone.status, gone.outcome, gone.close_reason) == ("closed", "withdrawn", WITHDRAWN)
    assert gone.recap  # recorded like any closed call
    assert engine.waiting(timeline) == []
    # A held or open call is never withdrawn: the keeper's reason passing changes nothing for an answered call.
    engine.hold_conversation(keeper.id)
    engine.submit(timeline, "drop", {"counter": "a"})
    assert engine.conversation(keeper.id).status == "held"


def test_a_branch_sees_a_call_held_only_from_the_fork_after_it_went_on_hold(game):
    engine, timeline = game
    keeper, _ = both_ring(engine, timeline)  # the keeper's call rang after Turn 1
    engine.answer_conversation(keeper.id)
    engine.submit(timeline, "bump", {"counter": "a"})  # Turn 3
    engine.hold_conversation(keeper.id)  # between Turns 3 and 4
    engine.submit(timeline, "bump", {"counter": "a"})  # Turn 4

    before = engine.fork(timeline, 3).timeline_id
    after = engine.fork(timeline, 4).timeline_id

    assert [c.status for c in engine.conversations(before) if c.id == keeper.id] == ["open"]
    assert [c.status for c in engine.conversations(after) if c.id == keeper.id] == ["held"]
    # Inherited calls are history: never the Branch's own queue.
    assert all(w.conversation_id != keeper.id for w in [*engine.waiting(after), *engine.held(after)])


# --- impatience ---


def test_every_turn_records_an_impatience_event_for_each_caller_ringing_or_on_hold(game):
    engine, timeline = game
    keeper, porter = both_ring(engine, timeline)
    engine.answer_conversation(keeper.id)
    engine.answer_conversation(porter.id)  # keeper on hold, porter open

    turn = engine.submit(timeline, "bump", {"counter": "a"}, None, "participant", porter.id)

    clock = next(e for e in turn.cascade if e.type == CLOCK_ADVANCED)
    waited = [e for e in turn.cascade if e.type == CALLER_WAITING]
    # Only the keeper waits: the porter is on the line.
    assert [(e.cause, [(c.entity, c.property, c.before, c.after) for c in e.changes]) for e in waited] == [
        (clock.id, [("keeper", IMPATIENCE, 1, 2)]),
    ]
    assert waited[0].summary == "Keeper kept on hold another 5 min (impatience 2)"
    # Past one Turn of waiting, the Scenario's Rule makes the keeper sulk: a consequence of the wait.
    sulk = next(e for e in turn.cascade if e.type == "sulked")
    assert sulk.cause == waited[0].id
    assert {e.id: e.props.get(IMPATIENCE) for e in engine.world_view(timeline).entities}["keeper"] == 2
    assert "keeper" in turn.highlight
    # The wait is traceable in the graph to the call that waited, and back to the Action through the clock.
    edges = engine._store.run(lambda tx: tx.execute(
        "MATCH (e:Event {type: $t})-[:KEPT_WAITING]->(c:Conversation) RETURN e.id AS e, c.id AS c ORDER BY e.id",
        {"t": CALLER_WAITING},
    ))
    assert (waited[0].id, keeper.id) in [(r["e"], r["c"]) for r in edges]
    chain = [e.type for e in engine.explain(sulk.id).chain]
    assert chain == [CLOCK_ADVANCED, CALLER_WAITING, "sulked"]
    held = engine.held(timeline)
    assert [(h.uid, h.impatience, h.since_turn) for h in held] == [("keeper", 2, 2)]


def test_a_ringing_caller_grows_impatient_from_the_turn_after_it_rang(game):
    engine, timeline = game
    engine.submit(timeline, "bump", {"counter": "a"})  # the keeper rings after Turn 1
    first = engine.submit(timeline, "bump", {"counter": "b"})  # Turn 2: the keeper waited through it

    assert [(e.summary, e.changes[0].after) for e in first.cascade if e.type == CALLER_WAITING] == [
        ("Keeper kept waiting on the line another 5 min (impatience 1)", 1),
    ]
    second = engine.submit(timeline, "bump", {"counter": "b"})
    assert sorted((e.changes[0].entity, e.changes[0].after) for e in second.cascade if e.type == CALLER_WAITING) == [
        ("keeper", 2), ("porter", 1),
    ]
    assert [(w.uid, w.impatience) for w in engine.calls(timeline).waiting] == [("porter", 1)]
    assert engine.calls(timeline).current.character == "keeper"


def test_a_scenario_whose_callers_never_grow_impatient_records_no_waiting(store):
    engine = Engine(store, replace(BELLS, callers_grow_impatient=False))
    timeline = engine.start_run(seed=1).timeline_id
    keeper, porter = both_ring(engine, timeline)

    turn = engine.submit(timeline, "bump", {"counter": "a"})

    assert [e.type for e in turn.cascade] == ["bumped", CLOCK_ADVANCED]
    assert [w.impatience for w in engine.waiting(timeline)] == [0]


# --- review regressions ---


def test_a_branch_replays_holds_and_resumes_to_the_fork_however_often_the_call_switched(store):
    engine = Engine(store, replace(BELLS, turn_cap=12))
    timeline = engine.start_run(seed=1).timeline_id
    keeper, _ = both_ring(engine, timeline)  # Turns 1 and 2
    engine.answer_conversation(keeper.id)
    engine.hold_conversation(keeper.id)  # held after Turn 2
    engine.submit(timeline, "bump", {"counter": "a"})  # Turn 3
    engine.submit(timeline, "bump", {"counter": "a"})  # Turn 4
    engine.resume_conversation(keeper.id)  # resumed after Turn 4
    engine.submit(timeline, "bump", {"counter": "a"})  # Turn 5
    engine.hold_conversation(keeper.id)  # held again after Turn 5
    engine.submit(timeline, "bump", {"counter": "a"})  # Turn 6
    engine.close_conversation(keeper.id, "hung up")  # hung up on hold after Turn 6
    engine.submit(timeline, "bump", {"counter": "a"})  # Turn 7

    def at_fork(turn):
        branch = engine.fork(timeline, turn).timeline_id
        return next(c.status for c in engine.conversations(branch) if c.id == keeper.id)

    assert [at_fork(n) for n in (3, 4, 5, 6, 7)] == ["held", "held", "open", "held", "closed"]


def test_a_caller_whose_reason_passed_before_the_queue_caught_up_is_withdrawn_not_answered(game, monkeypatch):
    engine, timeline = game
    keeper, porter = both_ring(engine, timeline)
    # The Turn that clears the porter's reason commits, but the calls haven't been brought up to date after it yet.
    monkeypatch.setattr(engine, "_update_calls", lambda timeline_id: None)
    engine.submit(timeline, "drop", {"counter": "b"})
    assert engine.conversation(porter.id).status == "ringing"

    with pytest.raises(ConversationNotRinging, match="withdrawn"):
        engine.answer_conversation(porter.id)

    gone = engine.conversation(porter.id)
    assert (gone.status, gone.outcome, gone.close_reason) == ("closed", "withdrawn", WITHDRAWN)
    # Nothing was put on hold for it, and the keeper still rings.
    assert queue(engine, timeline) == (("keeper", "ringing"), [], [])


def test_an_exchange_begun_before_a_hold_is_not_saved_after_the_call_is_picked_up_again(game):
    engine, timeline = game
    keeper, porter = both_ring(engine, timeline)
    began = engine.answer_conversation(keeper.id)
    engine.answer_conversation(porter.id)
    engine.resume_conversation(keeper.id)

    with pytest.raises(ConversationChanged, match="on hold and picked up again"):
        engine.append_exchange(keeper.id, [TranscriptLine("participant", "Still there?")], after=0,
                               activation=began.activation)
    with pytest.raises(ConversationChanged, match="on hold and picked up again"):
        engine.submit(timeline, "bump", {"counter": "a"}, None, "participant", keeper.id, activation=began.activation)
    assert engine.history(timeline).turns[-1].number == 2
    now = engine.conversation(keeper.id)
    assert now.activation == began.activation + 1
    engine.append_exchange(keeper.id, [TranscriptLine("participant", "Back now.")], after=0, activation=now.activation)


def test_a_branchs_inherited_call_keeps_its_activation_as_of_the_fork(store):
    engine = Engine(store, replace(BELLS, turn_cap=12))
    timeline = engine.start_run(seed=1).timeline_id
    keeper, _ = both_ring(engine, timeline)
    engine.answer_conversation(keeper.id)
    engine.hold_conversation(keeper.id)
    engine.submit(timeline, "bump", {"counter": "a"})  # Turn 3
    branch = engine.fork(timeline, 3).timeline_id

    def inherited():
        return next(c for c in engine.conversations(branch) if c.id == keeper.id)

    before = inherited()
    engine.resume_conversation(keeper.id)  # the parent picks it up again later
    after = inherited()
    assert (before.status, before.activation) == ("held", 1)
    assert (after.status, after.activation) == ("held", 1)
    assert engine.conversation(keeper.id).activation == 2
