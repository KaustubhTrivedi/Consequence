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
    TimelineEnded,
    TranscriptLine,
    UnknownConversation,
    UnknownTimeline,
)
from consequence import turn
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


def test_a_trigger_never_rings_while_another_call_is_open_and_rings_when_it_ends(game):
    engine, timeline = game
    placed = engine.open_conversation(timeline, "porter")

    bump_a(engine, timeline)  # The keeper's trigger now holds, but a call is open.

    assert engine.current_conversation(timeline) == placed
    engine.close_conversation(placed.id, "hung up")
    # Triggers are checked after Turns and when a call ends, with no Turn between.

    ringing = engine.current_conversation(timeline)
    assert (ringing.character, ringing.status, ringing.after_turn) == ("keeper", "ringing", 1)
    assert ringing.opening_reason == "Counter a reads 2 at T+5"


def test_the_participant_can_call_someone_else_while_a_call_rings_but_not_the_caller(game):
    """A ringing call waits in the queue; it doesn't block the line. Calling its own Character is refused (answer
    it instead), and nobody can be called while a call is open."""
    engine, timeline = game
    bump_a(engine, timeline)
    ringing = engine.current_conversation(timeline)

    with pytest.raises(ConversationOpen) as refused:
        engine.open_conversation(timeline, "keeper")
    assert refused.value.conversation_id == ringing.id

    placed = engine.open_conversation(timeline, "porter")

    assert engine.current_conversation(timeline) == placed
    assert [(w.uid, w.conversation_id, w.status) for w in engine.waiting(timeline)] == [("keeper", ringing.id, "ringing")]
    with pytest.raises(ConversationOpen) as busy:
        engine.open_conversation(timeline, "keeper")
    assert busy.value.conversation_id == placed.id


def test_every_ready_character_rings_and_the_first_in_scenario_order_is_current(store):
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

    engine.submit(timeline, "bump", {"counter": "b"})  # Now the porter's holds too, and the porter comes first.
    porter = engine.current_conversation(timeline)
    assert (porter.character, porter.status, porter.after_turn) == ("porter", "ringing", 2)
    # The keeper's call is stored, still ringing behind the porter's: it waits in the queue.
    assert [(w.uid, w.conversation_id) for w in engine.waiting(timeline)] == [("keeper", keeper.id)]
    # Declining the porter leaves the keeper's call current, with no Turn and no new call. Its reason is the one its
    # trigger gives now: it was refreshed when the Turn passed while it rang.
    engine.decline_conversation(porter.id)

    still = engine.current_conversation(timeline)
    assert (still.id, still.status, still.opening_reason) == (keeper.id, "ringing", "Counter a reads 2 at T+2")
    assert keeper.opening_reason == "Counter a reads 2 at T+1"
    assert engine.waiting(timeline) == []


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


def test_a_branch_forked_at_the_ringing_turn_rings_its_own_call_at_creation(game):
    engine, main = game
    bump_a(engine, main)
    call = engine.current_conversation(main)
    engine.decline_conversation(call.id)

    # The fork at Turn 1 comes before anything between Turns 1 and 2, so the call that rang after Turn 1
    # is not inherited; the Branch's triggers run at creation and ring its own.
    branch = engine.fork(main, 1).timeline_id

    own = engine.current_conversation(branch)
    assert own.id == f"{branch}-conv-1"
    assert (own.timeline_id, own.character, own.status, own.after_turn) == (branch, "keeper", "ringing", 1)
    assert own.opening_reason == call.opening_reason
    assert [c.id for c in engine.conversations(branch)] == [own.id]
    assert engine.conversation(call.id).outcome == "declined"


def test_a_branch_forked_after_the_ringing_turn_inherits_the_call_and_is_not_rung_again(game):
    engine, main = game
    bump_a(engine, main)
    call = engine.current_conversation(main)
    engine.decline_conversation(call.id)
    bump_a(engine, main)

    branch = engine.fork(main, 2).timeline_id

    assert calls(engine, branch) == [(call.id, "keeper", "scenario", "closed", "declined", 1)]
    bump_a(engine, branch)
    assert engine.current_conversation(branch) is None
    assert len(engine.conversations(branch)) == 1


def test_a_call_still_ringing_at_the_fork_is_inherited_ringing_but_is_not_the_branchs_call(game):
    engine, main = game
    bump_a(engine, main)
    ringing = engine.current_conversation(main)
    bump_a(engine, main)  # Calls are not modal: Turn 2 happens while it rings.

    branch = engine.fork(main, 2).timeline_id
    seen = engine.conversations(branch)

    # The parent's call is inherited as it stood, ringing. Nobody had picked it up, so it spends nothing in the
    # Branch: the Branch's own trigger rings its own call, which is the Branch's current call.
    own = engine.current_conversation(branch)
    assert [(c.id, c.status, c.outcome) for c in seen] == [(ringing.id, "ringing", None), (own.id, "ringing", None)]
    assert (own.timeline_id, own.character) == (branch, "keeper")
    # The parent answers it later; the Branch still sees it as it stood at the fork.
    engine.answer_conversation(ringing.id)
    engine.append_exchange(ringing.id, [TranscriptLine("participant", "Sorry, busy.")])
    assert engine.conversations(branch) == seen
    # The inherited call can't be answered from the Branch's side: it is the parent's. The Branch answers its own.
    assert engine.answer_conversation(own.id).timeline_id == branch


def test_a_branch_forked_where_a_call_blocked_the_trigger_rings_at_creation(game):
    engine, main = game
    placed = engine.open_conversation(main, "porter")
    bump_a(engine, main)  # The keeper's trigger holds, but the porter call blocks it.
    assert engine.current_conversation(main) == placed

    branch = engine.fork(main, 1).timeline_id

    ringing = engine.current_conversation(branch)
    assert (ringing.timeline_id, ringing.character, ringing.status, ringing.after_turn) == (branch, "keeper", "ringing", 1)
    # The porter call opened before Turn 1, so it is inherited, but open or not it is the parent's.
    assert [c.id for c in engine.conversations(branch)] == [placed.id, ringing.id]


def test_branches_of_branches_inherit_calls_through_their_lineage(game):
    engine, main = game
    bump_a(engine, main)
    call = engine.current_conversation(main)
    engine.decline_conversation(call.id)
    bump_a(engine, main)
    child = engine.fork(main, 2).timeline_id
    bump_a(engine, child)

    assert [c.id for c in engine.conversations(engine.fork(child, 2).timeline_id)] == [call.id]
    assert [c.id for c in engine.conversations(engine.fork(child, 3).timeline_id)] == [call.id]
    # Forked at the ringing Turn, through the child: rung afresh.
    at_ring = engine.fork(child, 1).timeline_id
    assert [(c.timeline_id, c.status) for c in engine.conversations(at_ring)] == [(at_ring, "ringing")]
    grandchild_before = engine.fork(engine.fork(main, 0).timeline_id, 0).timeline_id
    assert engine.conversations(grandchild_before) == []
    bump_a(engine, grandchild_before)
    assert engine.current_conversation(grandchild_before).status == "ringing"


def lines(engine, conversation_id, *texts):
    engine.append_exchange(conversation_id, [TranscriptLine("participant", t) for t in texts])


def test_an_inherited_call_is_clipped_to_how_it_stood_at_the_fork(game):
    engine, main = game
    bump_a(engine, main)  # Turn 1: the keeper rings.
    call = engine.answer_conversation(engine.current_conversation(main).id)
    lines(engine, call.id, "before Turn 2")
    # Turn 2 is agreed in the call.
    assert engine.submit(main, "bump", {"counter": "b"}, conversation_id=call.id).status == "accepted"
    lines(engine, call.id, "after Turn 2")

    branch = engine.fork(main, 2).timeline_id
    [seen] = engine.conversations(branch)

    # Answered and spoken before the fork; what was said after Turn 2 is past the fork.
    assert (seen.id, seen.status, seen.outcome, seen.close_reason) == (call.id, "open", "answered", None)
    assert seen.transcript == [TranscriptLine("participant", "before Turn 2")]
    # Still going at the fork, it has no recap there, whatever the parent's says once it closes.
    assert seen.recap is None
    # The agreement committed in Turn 2 itself is in the Branch's history.
    assert engine.history(branch).turns[1].action.conversation_id == call.id

    # The parent goes on: more lines, another agreement, hanging up.
    lines(engine, call.id, "more")
    assert engine.submit(main, "bump", {"counter": "b"}, conversation_id=call.id).status == "accepted"
    assert engine.submit(main, "bump", {"counter": 7}, conversation_id=call.id).status == "rejected"
    engine.close_conversation(call.id, "hung up")

    assert engine.conversations(branch) == [seen]
    history = engine.history(branch)
    assert [t.number for t in history.turns] == [1, 2]
    assert history.rejected_after == []
    assert engine.current_conversation(branch) is None
    # The parent's own view has it all.
    parent = engine.conversation(call.id)
    assert (parent.status, parent.close_reason, len(parent.transcript)) == ("closed", "hung up", 4)  # 3 lines, 1 note
    assert parent.recap is not None


def test_an_inherited_call_closed_before_the_fork_shows_closed(game):
    engine, main = game
    placed = engine.open_conversation(main, "porter")
    lines(engine, placed.id, "hello")
    engine.close_conversation(placed.id, "hung up")
    bump_a(engine, main)
    engine.decline_conversation(engine.current_conversation(main).id)

    branch = engine.fork(main, 1).timeline_id

    [inherited, own] = engine.conversations(branch)
    assert (inherited.id, inherited.status, inherited.close_reason) == (placed.id, "closed", "hung up")
    assert inherited.transcript == [TranscriptLine("participant", "hello")]
    # Its recap was fixed when it closed, before the fork, from the history the Branch shares.
    assert inherited.recap == engine.conversation(placed.id).recap == "Nothing was agreed."
    assert (own.timeline_id, own.status) == (branch, "ringing")


def test_calls_with_no_stamps_read_as_at_open(game, store):
    engine, main = game
    bump_a(engine, main)
    call = engine.answer_conversation(engine.current_conversation(main).id)
    bump_a(engine, main)
    lines(engine, call.id, "said after Turn 2")
    engine.close_conversation(call.id, "hung up")
    # A store from before the stamps: no answer or close stamp, and Transcript lines without one.
    store.run(
        lambda tx: tx.execute(
            "MATCH (c:Conversation {id: $c}) REMOVE c.answered_after_turn, c.closed_after_turn "
            "SET c.transcript_json = $j",
            {"c": call.id, "j": '[{"speaker": "participant", "text": "said after Turn 2"}]'},
        )
    )

    [seen] = engine.conversations(engine.fork(main, 2).timeline_id)

    assert (seen.status, seen.close_reason) == ("closed", "hung up")
    assert seen.transcript == [TranscriptLine("participant", "said after Turn 2")]


def test_the_ending_turn_closes_the_call_in_its_own_transaction(game, store):
    engine, main = game
    bump_a(engine, main)
    call = engine.answer_conversation(engine.current_conversation(main).id)
    for _ in range(BELLS.turn_cap - 2):
        bump_a(engine, main)

    # The ending Turn alone, with no follow-up afterwards, leaves no live call on the ended Timeline.
    store.run(lambda tx: turn.run_turn(
            tx,
            BELLS,
            cascade_limit=50,
            timeline_id=main,
            action_type="bump",
            params={"counter": "a"},
            input_text=None,
            actor="participant",
        ))

    closed = engine.conversation(call.id)
    assert (closed.status, closed.close_reason) == ("closed", "Timeline ended")
    # A Branch forked at the ending Turn is ended too, and sees the call closed with it.
    at_end = engine.fork(main, BELLS.turn_cap).timeline_id
    assert [(c.status, c.close_reason) for c in engine.conversations(at_end)] == [("closed", "Timeline ended")]
    assert engine.conversations(at_end)[0].recap == closed.recap is not None
    before_end = engine.fork(main, BELLS.turn_cap - 1).timeline_id
    assert [(c.status, c.outcome, c.recap) for c in engine.conversations(before_end)] == [("open", "answered", None)]


def test_a_ringing_call_cannot_be_answered_or_declined_on_an_ended_timeline(game, store):
    engine, main = game
    bump_a(engine, main)
    ringing = engine.current_conversation(main)
    # An ended Timeline that kept a ringing call, as an older store could.
    store.run(lambda tx: tx.execute("MATCH (t:Timeline {id: $t}) SET t.status = 'ended'", {"t": main}))

    with pytest.raises(TimelineEnded):
        engine.answer_conversation(ringing.id)
    with pytest.raises(TimelineEnded):
        engine.decline_conversation(ringing.id)
    assert engine.conversation(ringing.id).status == "ringing"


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
