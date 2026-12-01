"""The Character service against a tiny keepers Scenario and a scripted provider: how the Transcript becomes
messages, how replies are held to the line limit, and how concurrent exchanges are refused."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from consequence.character_service import (
    CALL_CONNECTED,
    MAX_LINE_CHARS,
    CharacterService,
)
from consequence.engine import (
    ConversationChanged,
    Engine,
    TranscriptLine,
    UnknownCharacter,
)
from consequence.graph_store import GraphStore
from consequence.llm import ChatMessage, ChatReply, ClaudeProvider, ToolCall
from consequence.scenario import ActionType, Character, EntitySpec, Scenario, World


class Target(BaseModel):
    counter: str


def world() -> World:
    return World([EntitySpec("a", "Counter", {"value": 1}), EntitySpec("keeper", "Person")], [])


KEEPER = Character("keeper", "Keeper", ("poke",), persona="A keeper.")
KEEPERS = Scenario(
    "keepers",
    world,
    (
        ActionType("bump", "Raise a counter.", Target, lambda w, p: []),
        ActionType("poke", "Poke a counter.", Target, lambda w, p: [], performer="character"),
    ),
    characters=(KEEPER,),
)


class Scripted:
    def __init__(self, *script, during=None):
        self.script = list(script)
        self.calls = []
        # Run while the reply is being "generated", to stand in for a concurrent request.
        self.during = during

    def converse(self, system, messages, tools):
        self.calls.append((system, list(messages), list(tools)))
        if self.during:
            self.during()
        return self.script.pop(0) if self.script else ChatReply("Fine.")


@pytest.fixture
def store(tmp_path):
    s = GraphStore(tmp_path / "service.rl")
    yield s
    s.close()


@pytest.fixture
def call(store):
    engine = Engine(store, KEEPERS)
    timeline = engine.start_run(seed=1).timeline_id
    return engine, engine.open_conversation(timeline, "keeper").id


def test_a_transcript_the_character_starts_opens_with_a_placeholder_for_the_participant(call):
    engine, conversation = call
    engine.append_exchange(conversation, [TranscriptLine("keeper", "Hello, keeper here.")])
    provider = Scripted()

    CharacterService(provider).say(engine, conversation, "Hi")

    assert provider.calls[0][1] == [
        ChatMessage("user", CALL_CONNECTED),
        ChatMessage("assistant", "Hello, keeper here."),
        ChatMessage("user", "Hi"),
    ]


def test_consecutive_lines_on_one_side_are_merged_so_roles_alternate(call):
    engine, conversation = call
    engine.append_exchange(conversation, [
        TranscriptLine("participant", "One"),
        TranscriptLine("keeper", "Two"),
        TranscriptLine("keeper", "Three"),
        TranscriptLine("system", "A note."),
    ])
    provider = Scripted()

    CharacterService(provider).say(engine, conversation, "Four")

    assert provider.calls[0][1] == [
        ChatMessage("user", "One"),
        ChatMessage("assistant", "Two\n\nThree"),
        ChatMessage("user", "[System note] A note.\n\nFour"),
    ]


def test_an_exchange_is_refused_if_the_transcript_changed_while_the_character_replied(call):
    engine, conversation = call
    interloper = [TranscriptLine("participant", "Me first"), TranscriptLine("keeper", "Hello first.")]
    provider = Scripted(during=lambda: engine.append_exchange(conversation, interloper))

    with pytest.raises(ConversationChanged):
        CharacterService(provider).say(engine, conversation, "Hi")

    # The reply generated without the other exchange is never saved.
    assert engine.conversation(conversation).transcript == interloper


def test_append_exchange_checks_the_length_it_was_built_on(call):
    engine, conversation = call
    engine.append_exchange(conversation, [TranscriptLine("participant", "One")], after=0)
    with pytest.raises(ConversationChanged):
        engine.append_exchange(conversation, [TranscriptLine("participant", "Two")], after=0)
    assert len(engine.conversation(conversation).transcript) == 1


def test_a_silent_reply_is_saved_as_an_ellipsis(call):
    engine, conversation = call
    reply = CharacterService(Scripted(ChatReply("   "))).say(engine, conversation, "Hello?")
    assert reply.text == "…"
    assert engine.conversation(conversation).transcript[-1] == TranscriptLine("keeper", "…")


def test_a_reply_is_held_to_the_line_limit_without_ending_mid_word(call):
    engine, conversation = call
    long = "word " * 400

    reply = CharacterService(Scripted(ChatReply(long))).say(engine, conversation, "Talk")

    assert len(reply.text) <= MAX_LINE_CHARS
    assert reply.text.endswith("word…")
    assert engine.conversation(conversation).transcript[-1].text == reply.text


def test_a_reply_cut_off_by_the_token_limit_drops_its_last_partial_word_and_any_tool_call(call):
    engine, conversation = call
    cut = ChatReply("I can agree to poke the coun", None, cut_off=True)

    reply = CharacterService(Scripted(cut)).say(engine, conversation, "Poke a?")

    assert reply.text == "I can agree to poke the…"
    assert reply.proposal is None


def test_a_characters_own_and_the_participants_tool_calls_carry_their_actors(call):
    engine, conversation = call
    provider = Scripted(
        ChatReply("I'll poke it.", ToolCall("poke", {"counter": "a", "paraphrase": "Keeper pokes a."})),
        ChatReply("You'll bump it.", ToolCall("bump", {"counter": "a", "paraphrase": "You bump a."})),
    )
    service = CharacterService(provider)

    own = service.say(engine, conversation, "Poke a?").proposal
    conceded = service.say(engine, conversation, "I'll bump a.").proposal

    assert (own.type, own.params, own.actor, own.paraphrase) == ("poke", {"counter": "a"}, "keeper", "Keeper pokes a.")
    assert (conceded.type, conceded.actor) == ("bump", "participant")
    assert [t.name for t in provider.calls[0][2]] == ["poke", "bump", "end_conversation"]


def test_a_conversation_with_a_character_the_scenario_no_longer_has_is_unknown_character(store, call):
    _, conversation = call
    without = Engine(store, replace(KEEPERS, characters=()))
    with pytest.raises(UnknownCharacter):
        CharacterService(Scripted()).say(without, conversation, "Hi")


class FakeMessages:
    def __init__(self, response):
        self.response, self.kwargs = response, None

    def create(self, **kwargs):
        self.kwargs = kwargs
        return self.response


def claude_with(response):
    provider = ClaudeProvider()
    messages = FakeMessages(response)
    provider._client = SimpleNamespace(messages=messages)
    return provider, messages


def test_claude_converse_with_empty_content_is_an_empty_reply():
    provider, _ = claude_with(SimpleNamespace(content=[], stop_reason="end_turn"))
    assert provider.converse("s", [ChatMessage("user", "Hi")], []) == ChatReply("")


def test_claude_converse_uses_a_small_token_limit_and_reports_a_cut_off_reply_without_its_tool_call():
    blocks = [
        SimpleNamespace(type="text", text="I agree to"),
        SimpleNamespace(type="tool_use", name="poke", input={"counter": "a"}),
    ]
    provider, messages = claude_with(SimpleNamespace(content=blocks, stop_reason="max_tokens"))

    reply = provider.converse("s", [ChatMessage("user", "Hi")], [])

    assert reply == ChatReply("I agree to", None, cut_off=True)
    assert messages.kwargs["max_tokens"] <= 400
