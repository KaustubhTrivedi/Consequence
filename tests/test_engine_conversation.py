"""Engine seam: a Participant-opened Conversation with a Character, and its Transcript (ADR-0004).

Talking changes nothing in the world and takes no Turn. Uses a tiny keepers Scenario so engine
behaviour stays independent of the hotel.
"""

import pytest
from pydantic import BaseModel

from consequence.engine import (
    ConversationClosed,
    ConversationOpen,
    Engine,
    TimelineEnded,
    TranscriptLine,
    UnknownCharacter,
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
            EntitySpec("keeper", "Person", {"name": "Keeper"}),
        ],
        [],
    )


def bump(world, params):
    value = world.entity(params.counter)["value"]
    return [EventSpec("bumped", f"bumped {params.counter}", [SetProperty(params.counter, "value", value + 1)])]


def keeper_briefing(world, history):
    return f"Counter a reads {world.entity('a')['value']} at T+{world.sim_time}."


BUMP = ActionType("bump", "Raise a counter", Target, bump)
KEEPER = Character("keeper", "Keeper", persona="A careful keeper of counters.", briefing=keeper_briefing)
KEEPERS = Scenario("keepers", world, (BUMP,), characters=(KEEPER,), clock_step=5, turn_cap=3)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "conversation.rl"


@pytest.fixture
def store(path):
    s = GraphStore(path)
    yield s
    s.close()


@pytest.fixture
def game(store):
    engine = Engine(store, KEEPERS)
    return engine, engine.start_run(seed=1).timeline_id


def links(store, conversation_id):
    """The Conversation's HELD_IN (timeline, after_turn) and WITH (uid, timeline of the entity node)."""
    def read(tx):
        held = tx.execute(
            "MATCH (:Conversation {id: $c})-[h:HELD_IN]->(t:Timeline) RETURN t.id AS t, h.after_turn AS after",
            {"c": conversation_id},
        )
        with_ = tx.execute(
            "MATCH (:Conversation {id: $c})-[:WITH]->(n:Entity) RETURN n.uid AS uid, n.timeline_id AS t",
            {"c": conversation_id},
        )
        return [(r["t"], r["after"]) for r in held], [(r["uid"], r["t"]) for r in with_]

    return store.run(read)


def test_the_participant_opens_a_conversation_held_in_the_timeline_with_the_characters_entity(game, store):
    engine, timeline = game

    conversation = engine.open_conversation(timeline, "keeper")

    assert conversation.timeline_id == timeline
    assert conversation.character == "keeper"
    assert conversation.opened_by == "participant"
    assert conversation.opening_reason is None
    assert conversation.status == "open"
    assert conversation.outcome == "answered"
    assert conversation.close_reason is None
    assert conversation.after_turn == 0
    assert conversation.transcript == []
    assert links(store, conversation.id) == ([(timeline, 0)], [("keeper", timeline)])
    assert engine.conversation(conversation.id) == conversation
    assert engine.current_conversation(timeline) == conversation


def test_a_conversation_records_the_turn_it_opened_after(game, store):
    engine, timeline = game
    engine.submit(timeline, "bump", {"counter": "a"})
    engine.submit(timeline, "bump", {"counter": "a"})

    conversation = engine.open_conversation(timeline, "keeper")

    assert conversation.after_turn == 2
    assert links(store, conversation.id)[0] == [(timeline, 2)]


def test_only_one_conversation_is_open_per_timeline(game):
    engine, timeline = game
    first = engine.open_conversation(timeline, "keeper")

    with pytest.raises(ConversationOpen) as refused:
        engine.open_conversation(timeline, "keeper")
    assert refused.value.conversation_id == first.id

    # A Branch is its own Timeline, so it may hold its own call.
    branch = engine.fork(timeline, 0).timeline_id
    assert engine.open_conversation(branch, "keeper").timeline_id == branch

    engine.close_conversation(first.id, "hung up")
    assert engine.current_conversation(timeline) is None
    second = engine.open_conversation(timeline, "keeper")
    assert second.id != first.id
    assert engine.current_conversation(timeline) == second


def test_opening_is_refused_for_an_unknown_character_timeline_or_an_ended_timeline(game):
    engine, timeline = game

    with pytest.raises(UnknownCharacter, match="nobody"):
        engine.open_conversation(timeline, "nobody")
    # An entity that exists but no Character speaks for.
    with pytest.raises(UnknownCharacter, match="'a'"):
        engine.open_conversation(timeline, "a")
    with pytest.raises(UnknownTimeline):
        engine.open_conversation("run-404-t1", "keeper")

    for _ in range(KEEPERS.turn_cap):
        engine.submit(timeline, "bump", {"counter": "a"})
    with pytest.raises(TimelineEnded):
        engine.open_conversation(timeline, "keeper")
    assert engine.current_conversation(timeline) is None


def test_exchanges_append_to_the_transcript_in_order(game):
    engine, timeline = game
    conversation = engine.open_conversation(timeline, "keeper")

    engine.append_exchange(conversation.id, [TranscriptLine("participant", "Hello?"), TranscriptLine("keeper", "Hi.")])
    after = engine.append_exchange(conversation.id, [TranscriptLine("participant", "How is a?"),
                                                    TranscriptLine("keeper", "Fine.")])

    assert after.transcript == [
        TranscriptLine("participant", "Hello?"),
        TranscriptLine("keeper", "Hi."),
        TranscriptLine("participant", "How is a?"),
        TranscriptLine("keeper", "Fine."),
    ]
    assert engine.conversation(conversation.id) == after


def test_only_the_participant_and_the_character_speak_in_a_conversation(game):
    engine, timeline = game
    conversation = engine.open_conversation(timeline, "keeper")

    with pytest.raises(ValueError, match="stranger"):
        engine.append_exchange(conversation.id, [TranscriptLine("stranger", "Hi")])
    assert engine.conversation(conversation.id).transcript == []


def test_the_transcript_persists_per_exchange_and_survives_closing_and_reopening_the_store(path):
    store = GraphStore(path)
    engine = Engine(store, KEEPERS)
    timeline = engine.start_run(seed=1).timeline_id
    conversation = engine.open_conversation(timeline, "keeper")
    engine.append_exchange(conversation.id, [TranscriptLine("participant", "One"), TranscriptLine("keeper", "Two")])
    store.close()

    # A restart mid-call loses nothing: the call is still open with its Transcript.
    store = GraphStore(path)
    engine = Engine(store, KEEPERS)
    reopened = engine.current_conversation(timeline)
    assert reopened is not None and reopened.id == conversation.id
    assert reopened.transcript == [TranscriptLine("participant", "One"), TranscriptLine("keeper", "Two")]
    engine.append_exchange(conversation.id, [TranscriptLine("participant", "Three"), TranscriptLine("keeper", "Four")])
    engine.close_conversation(conversation.id, "hung up")
    store.close()

    store = GraphStore(path)
    engine = Engine(store, KEEPERS)
    closed = engine.conversation(conversation.id)
    assert closed.status == "closed"
    assert [line.text for line in closed.transcript] == ["One", "Two", "Three", "Four"]
    store.close()


def test_closing_records_the_reason_and_a_closed_conversation_takes_no_more_lines(game):
    engine, timeline = game
    conversation = engine.open_conversation(timeline, "keeper")
    engine.append_exchange(conversation.id, [TranscriptLine("participant", "Bye")])

    closed = engine.close_conversation(conversation.id, "hung up")

    assert closed.status == "closed"
    assert closed.close_reason == "hung up"
    assert closed.outcome == "answered"
    assert closed.transcript == [TranscriptLine("participant", "Bye")]
    with pytest.raises(ConversationClosed):
        engine.append_exchange(conversation.id, [TranscriptLine("participant", "Wait")])
    with pytest.raises(ConversationClosed):
        engine.close_conversation(conversation.id, "hung up")
    assert engine.conversation(conversation.id) == closed


def test_an_unknown_conversation_is_reported(game):
    engine, timeline = game
    with pytest.raises(UnknownConversation):
        engine.conversation("nope")
    with pytest.raises(UnknownConversation):
        engine.append_exchange("nope", [TranscriptLine("participant", "Hi")])
    with pytest.raises(UnknownConversation):
        engine.close_conversation("nope", "hung up")
    with pytest.raises(UnknownTimeline):
        engine.current_conversation("run-404-t1")


def test_talking_takes_no_turn_and_changes_no_world_state(game):
    engine, timeline = game
    engine.submit(timeline, "bump", {"counter": "a"})
    world, history, status = engine.world_view(timeline), engine.history(timeline), engine.timeline_status(timeline)

    conversation = engine.open_conversation(timeline, "keeper")
    engine.append_exchange(conversation.id, [TranscriptLine("participant", "Bump a"), TranscriptLine("keeper", "No.")])
    engine.close_conversation(conversation.id, "hung up")

    assert engine.world_view(timeline) == world
    assert engine.history(timeline) == history
    assert engine.timeline_status(timeline) == status


def test_a_characters_briefing_reads_the_timelines_current_world(game):
    engine, timeline = game
    assert engine.character_briefing(timeline, "keeper") == "Counter a reads 1 at T+0."

    engine.submit(timeline, "bump", {"counter": "a"})

    assert engine.character_briefing(timeline, "keeper") == "Counter a reads 2 at T+5."
    with pytest.raises(UnknownCharacter):
        engine.character_briefing(timeline, "a")


def test_a_character_without_a_briefing_knows_nothing_of_the_world(store):
    silent = Scenario("silent", world, (BUMP,), characters=(Character("keeper", "Keeper"),))
    engine = Engine(store, silent)
    timeline = engine.start_run(seed=1).timeline_id
    assert engine.character_briefing(timeline, "keeper") == ""
