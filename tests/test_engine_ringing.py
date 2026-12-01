"""Engine seam: Scenario-opened calls (ADR-0004). A Character's opening trigger rings the Participant;
the call is answered or declined, closes when the Timeline ends, and Branches inherit it by lineage.

Uses a tiny bells Scenario so engine behaviour stays independent of the hotel.
"""

import pytest
from pydantic import BaseModel

from consequence.engine import (
    ConversationClosed,
    ConversationNotRinging,
    ConversationOpen,
    Engine,
    TranscriptLine,
    UnknownConversation,
    UnknownTimeline,
)
from consequence.graph_store import GraphStore
from consequence.scenario import (
    ActionType,
    Character,
    EntitySpec,
    EventSpec,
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
            EntitySpec("porter", "Person", {"name": "Porter"}),
        ],
        [],
    )


def bump(world, params):
    value = world.entity(params.counter)["value"]
    return [EventSpec("bumped", f"bumped {params.counter}", [SetProperty(params.counter, "value", value + 1)])]


def rings_at(counter: str, threshold: int):
    def trigger(world):
        value = world.entity(counter)["value"]
        return f"Counter {counter} reads {value} at T+{world.sim_time}" if value >= threshold else None

    return trigger


BUMP = ActionType("bump", "Raise a counter", Target, bump)
# The keeper rings once counter a reaches 2, which the first bump of a does.
KEEPER = Character("keeper", "Keeper", opening_trigger=rings_at("a", 2))
PORTER = Character("porter", "Porter")
BELLS = Scenario("bells", world, (BUMP,), characters=(KEEPER, PORTER), clock_step=5, turn_cap=4)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "ringing.rl"


@pytest.fixture
def store(path):
    s = GraphStore(path)
    yield s
    s.close()


@pytest.fixture
def game(store):
    engine = Engine(store, BELLS)
    return engine, engine.start_run(seed=1).timeline_id


def bump_a(engine, timeline):
    assert engine.submit(timeline, "bump", {"counter": "a"}).status == "accepted"


def calls(engine, timeline):
    """The Timeline's Conversations, inherited ones included: (id, character, opened_by, status, outcome, after_turn)."""
    return [(c.id, c.character, c.opened_by, c.status, c.outcome, c.after_turn) for c in engine.conversations(timeline)]


def test_a_trigger_rings_after_the_turn_whose_world_meets_it(game, store):
    engine, timeline = game
    assert engine.current_conversation(timeline) is None

    bump_a(engine, timeline)

    ringing = engine.current_conversation(timeline)
    assert ringing is not None
    assert ringing.id == f"{timeline}-conv-1"
    assert ringing.character == "keeper"
    assert ringing.opened_by == "scenario"
    assert ringing.opening_reason == "Counter a reads 2 at T+5"
    assert ringing.status == "ringing"
    assert ringing.outcome is None
    assert ringing.close_reason is None
    assert ringing.after_turn == 1
    assert ringing.transcript == []
    held = store.run(
        lambda tx: tx.execute(
            "MATCH (c:Conversation {id: $c})-[h:HELD_IN]->(t:Timeline), (c)-[:WITH]->(n:Entity) "
            "RETURN t.id AS t, h.after_turn AS after, n.uid AS uid, n.timeline_id AS nt",
            {"c": ringing.id},
        )
    )
    assert held == [{"t": timeline, "after": 1, "uid": "keeper", "nt": timeline}]


def test_a_trigger_already_met_at_the_start_rings_at_turn_0(store):
    eager = Scenario("eager", world, (BUMP,), characters=(Character("keeper", "Keeper", opening_trigger=rings_at("a", 1)),))
    engine = Engine(store, eager)
    timeline = engine.start_run(seed=1).timeline_id

    ringing = engine.current_conversation(timeline)
    assert ringing is not None
    assert (ringing.status, ringing.after_turn, ringing.opening_reason) == ("ringing", 0, "Counter a reads 1 at T+0")


def test_answering_connects_the_call(game):
    engine, timeline = game
    bump_a(engine, timeline)
    ringing = engine.current_conversation(timeline)

    answered = engine.answer_conversation(ringing.id)

    assert (answered.status, answered.outcome, answered.close_reason) == ("open", "answered", None)
    assert answered.opened_by == "scenario"
    assert answered.opening_reason == ringing.opening_reason
    assert engine.current_conversation(timeline) == answered
    talked = engine.append_exchange(answered.id, [TranscriptLine("participant", "Hello?"), TranscriptLine("keeper", "a moved.")])
    assert len(talked.transcript) == 2
    with pytest.raises(ConversationNotRinging):
        engine.answer_conversation(ringing.id)
    with pytest.raises(ConversationNotRinging):
        engine.decline_conversation(ringing.id)


def test_declining_closes_the_call_and_records_it(game):
    engine, timeline = game
    bump_a(engine, timeline)
    ringing = engine.current_conversation(timeline)

    declined = engine.decline_conversation(ringing.id)

    assert (declined.status, declined.outcome, declined.close_reason) == ("closed", "declined", "declined")
    assert engine.current_conversation(timeline) is None
    assert engine.conversation(ringing.id) == declined
    with pytest.raises(ConversationNotRinging):
        engine.answer_conversation(ringing.id)
    with pytest.raises(ConversationNotRinging):
        engine.decline_conversation(ringing.id)


def test_a_ringing_call_takes_no_lines_and_cannot_be_hung_up_only_declined(game):
    engine, timeline = game
    bump_a(engine, timeline)
    ringing = engine.current_conversation(timeline)

    with pytest.raises(ConversationClosed, match="ringing"):
        engine.append_exchange(ringing.id, [TranscriptLine("participant", "Hello?")])
    with pytest.raises(ConversationClosed, match="ringing"):
        engine.close_conversation(ringing.id, "hung up")
    assert engine.conversation(ringing.id) == ringing


def test_unknown_calls_cannot_be_answered_or_declined(game):
    engine, _ = game
    with pytest.raises(UnknownConversation):
        engine.answer_conversation("nope")
    with pytest.raises(UnknownConversation):
        engine.decline_conversation("nope")
    with pytest.raises(UnknownTimeline):
        engine.conversations("run-404-t1")


@pytest.mark.parametrize("ending", ["declined", "answered and hung up"])
def test_a_trigger_fires_at_most_once_per_character_per_timeline(game, ending):
    engine, timeline = game
    bump_a(engine, timeline)
    ringing = engine.current_conversation(timeline)
    if ending == "declined":
        engine.decline_conversation(ringing.id)
    else:
        engine.answer_conversation(ringing.id)
        engine.close_conversation(ringing.id, "hung up")

    # The trigger still holds after every later Turn, but the keeper never rings again.
    bump_a(engine, timeline)
    bump_a(engine, timeline)

    assert engine.current_conversation(timeline) is None
    assert [c[:3] for c in calls(engine, timeline)] == [(ringing.id, "keeper", "scenario")]


def test_a_participant_call_does_not_use_up_the_trigger(game):
    engine, timeline = game
    placed = engine.open_conversation(timeline, "keeper")
    engine.close_conversation(placed.id, "hung up")

    bump_a(engine, timeline)

    ringing = engine.current_conversation(timeline)
    assert ringing is not None and ringing.opened_by == "scenario"


def test_a_trigger_never_rings_while_another_call_is_open_and_rings_after_the_next_turn(game):
    engine, timeline = game
    placed = engine.open_conversation(timeline, "porter")

    bump_a(engine, timeline)  # The keeper's trigger now holds, but a call is open.

    assert engine.current_conversation(timeline) == placed
    engine.close_conversation(placed.id, "hung up")
    # Triggers are checked after Turns, not when a call closes.
    assert engine.current_conversation(timeline) is None

    engine.submit(timeline, "bump", {"counter": "b"})

    ringing = engine.current_conversation(timeline)
    assert (ringing.character, ringing.status, ringing.after_turn) == ("keeper", "ringing", 2)
    assert ringing.opening_reason == "Counter a reads 2 at T+10"


def test_the_participant_cannot_place_a_call_while_one_is_ringing(game):
    engine, timeline = game
    bump_a(engine, timeline)
    ringing = engine.current_conversation(timeline)

    with pytest.raises(ConversationOpen) as refused:
        engine.open_conversation(timeline, "porter")
    assert refused.value.conversation_id == ringing.id
    assert engine.current_conversation(timeline) == ringing


def test_only_one_character_rings_at_a_time_in_scenario_order(store):
    both = Scenario(
        "both",
        world,
        (BUMP,),
        characters=(
            Character("porter", "Porter", opening_trigger=rings_at("b", 2)),
            Character("keeper", "Keeper", opening_trigger=rings_at("a", 2)),
        ),
    )
    engine = Engine(store, both)
    timeline = engine.start_run(seed=1).timeline_id
    bump_a(engine, timeline)
    # Only the keeper's trigger holds: the keeper rings.
    keeper = engine.current_conversation(timeline)
    assert keeper.character == "keeper"

    engine.submit(timeline, "bump", {"counter": "b"})  # Now the porter's holds too, but the keeper is ringing.
    assert engine.current_conversation(timeline) == keeper
    engine.decline_conversation(keeper.id)
    engine.submit(timeline, "bump", {"counter": "b"})

    porter = engine.current_conversation(timeline)
    assert (porter.character, porter.after_turn) == ("porter", 3)


def test_the_timeline_ending_closes_an_open_call(game):
    engine, timeline = game
    bump_a(engine, timeline)
    call = engine.answer_conversation(engine.current_conversation(timeline).id)

    for _ in range(BELLS.turn_cap - 1):
        bump_a(engine, timeline)

    closed = engine.conversation(call.id)
    assert (closed.status, closed.outcome, closed.close_reason) == ("closed", "answered", "Timeline ended")
    assert engine.current_conversation(timeline) is None


def test_the_timeline_ending_closes_a_ringing_call_as_missed(game):
    engine, timeline = game
    bump_a(engine, timeline)
    ringing = engine.current_conversation(timeline)

    for _ in range(BELLS.turn_cap - 1):
        bump_a(engine, timeline)

    closed = engine.conversation(ringing.id)
    assert (closed.status, closed.outcome, closed.close_reason) == ("closed", "missed", "Timeline ended")
    assert engine.current_conversation(timeline) is None


def test_a_trigger_met_on_the_ending_turn_does_not_ring(store):
    late = Scenario(
        "late", world, (BUMP,), characters=(Character("keeper", "Keeper", opening_trigger=rings_at("a", 2)),), turn_cap=1
    )
    engine = Engine(store, late)
    timeline = engine.start_run(seed=1).timeline_id

    bump_a(engine, timeline)

    assert engine.timeline_status(timeline).status == "ended"
    assert engine.current_conversation(timeline) is None
    assert engine.conversations(timeline) == []


def test_a_branch_forked_before_the_call_gets_it_again_deterministically(game):
    engine, main = game
    bump_a(engine, main)
    first = engine.current_conversation(main)
    engine.decline_conversation(first.id)

    branch = engine.fork(main, 0).timeline_id
    assert engine.current_conversation(branch) is None
    assert engine.conversations(branch) == []

    bump_a(engine, branch)

    again = engine.current_conversation(branch)
    assert again.id == f"{branch}-conv-1"
    assert (again.timeline_id, again.status, again.after_turn) == (branch, "ringing", 1)
    assert again.opening_reason == first.opening_reason
    # The parent keeps its own declined call.
    assert engine.conversation(first.id).outcome == "declined"


def test_a_branch_forked_at_or_after_the_call_inherits_it_and_is_not_rung_again(game):
    engine, main = game
    bump_a(engine, main)
    call = engine.current_conversation(main)
    engine.decline_conversation(call.id)
    bump_a(engine, main)

    for at in (1, 2):
        branch = engine.fork(main, at).timeline_id
        assert calls(engine, branch) == [(call.id, "keeper", "scenario", "closed", "declined", 1)]
        bump_a(engine, branch)
        assert engine.current_conversation(branch) is None
        assert len(engine.conversations(branch)) == 1


def test_a_call_still_ringing_or_open_at_the_fork_is_history_in_the_branch_not_its_current_call(game):
    engine, main = game
    bump_a(engine, main)
    ringing = engine.current_conversation(main)

    branch = engine.fork(main, 1).timeline_id

    # The Branch inherits the parent's call as it stands, but it is the parent's call, not the Branch's.
    assert engine.current_conversation(branch) is None
    assert [c.id for c in engine.conversations(branch)] == [ringing.id]
    # The Branch may place its own call; the parent's is untouched.
    placed = engine.open_conversation(branch, "keeper")
    assert placed.timeline_id == branch
    assert engine.current_conversation(main) == ringing


def test_a_branch_forked_where_a_call_blocked_the_trigger_rings_at_creation(game):
    engine, main = game
    placed = engine.open_conversation(main, "porter")
    bump_a(engine, main)  # The keeper's trigger holds, but the porter call blocks it.
    assert engine.current_conversation(main) == placed

    branch = engine.fork(main, 1).timeline_id

    ringing = engine.current_conversation(branch)
    assert (ringing.timeline_id, ringing.character, ringing.status, ringing.after_turn) == (branch, "keeper", "ringing", 1)
    # The porter call was inherited, but closed or not it is the parent's.
    assert [c.id for c in engine.conversations(branch)] == [placed.id, ringing.id]


def test_branches_of_branches_inherit_calls_through_their_lineage(game):
    engine, main = game
    bump_a(engine, main)
    call = engine.current_conversation(main)
    engine.decline_conversation(call.id)
    bump_a(engine, main)
    child = engine.fork(main, 2).timeline_id
    bump_a(engine, child)

    assert [c.id for c in engine.conversations(engine.fork(child, 1).timeline_id)] == [call.id]
    grandchild_before = engine.fork(engine.fork(main, 0).timeline_id, 0).timeline_id
    assert engine.conversations(grandchild_before) == []
    bump_a(engine, grandchild_before)
    assert engine.current_conversation(grandchild_before).status == "ringing"


def test_the_same_decisions_ring_the_same_calls_in_separate_stores(tmp_path):
    def play(path):
        store = GraphStore(path)
        try:
            engine = Engine(store, BELLS)
            main = engine.start_run(seed=7).timeline_id
            bump_a(engine, main)
            engine.decline_conversation(engine.current_conversation(main).id)
            branch = engine.fork(main, 0).timeline_id
            bump_a(engine, branch)
            engine.answer_conversation(engine.current_conversation(branch).id)
            for _ in range(BELLS.turn_cap - 1):
                bump_a(engine, branch)
            return engine.conversations(main), engine.conversations(branch)
        finally:
            store.close()

    first = play(tmp_path / "one.rl")
    assert first == play(tmp_path / "two.rl")
    assert [c.close_reason for c in first[1]] == ["Timeline ended"]
