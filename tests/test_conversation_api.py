"""A Participant-opened text Conversation through the HTTP API, with a fake multi-turn provider: no network."""

from types import SimpleNamespace

import anthropic
import pytest
from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.llm import ChatMessage, ChatReply, ClaudeProvider, ProviderUnavailable, ToolCall, ToolSpec

LEAD = "guest-vip-lead"

def quiet(client, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := client.get(f"/timelines/{timeline}/conversation").json()) and call["status"] == "ringing":
        assert client.post(f"/conversations/{call['id']}/decline").status_code == 200
    return timeline


class FakeChat:
    """Replies with numbered lines and records every exchange it is asked for."""

    available = True

    def __init__(self):
        self.calls = []

    def converse(self, system, messages, tools):
        self.calls.append((system, list(messages), list(tools)))
        return ChatReply(f"Reply {len(self.calls)}.")

    def complete(self, system, user_text, tools):
        raise AssertionError("the Translator is not used in a Conversation")


class UnavailableChat:
    available = False

    def converse(self, system, messages, tools):
        raise ProviderUnavailable("no key")


def started(client):
    timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
    return timeline


def test_the_scenarios_characters_are_listed(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=FakeChat())) as client:
        assert client.get("/characters").json() == [
            {"uid": "staff-maintenance", "name": "Maintenance technician"},
            {"uid": "guest-lee", "name": "Lee family"},
            {"uid": "staff-housekeeper", "name": "Housekeeper"},
            {"uid": LEAD, "name": "Wedding party lead"},
        ]


def test_open_say_close(tmp_path):
    provider = FakeChat()
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline = started(client)
        world = client.get(f"/timelines/{timeline}/world").json()
        assert client.get(f"/timelines/{timeline}/conversation").json() is None

        opened = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD})
        assert opened.status_code == 201
        conversation = opened.json()
        assert conversation == {
            # The technician's and the Lees' Turn-0 calls, declined, came first.
            "id": f"{timeline}-conv-3",
            "timeline_id": timeline,
            "character": LEAD,
            "opened_by": "participant",
            "opening_reason": None,
            "status": "open",
            "outcome": "answered",
            "close_reason": None,
            "recap": None,
            "after_turn": 0,
            "transcript": [],
        }
        assert client.get(f"/timelines/{timeline}/conversation").json() == conversation
        url = f"/conversations/{conversation['id']}"

        first = client.post(f"{url}/say", json={"text": "  Hello, this is the duty manager.  "})
        assert first.status_code == 200
        assert first.json() == {"reply": "Reply 1.", "proposal": None, "ended": False, "close_reason": None}
        second = client.post(f"{url}/say", json={"text": "Would floor 3 work?"})
        assert second.json() == {"reply": "Reply 2.", "proposal": None, "ended": False, "close_reason": None}

        # The Transcript so far goes to the model as the conversation, rebuilt server-side.
        assert provider.calls[0][1] == [ChatMessage("user", 'Participant said: "Hello, this is the duty manager."')]
        assert provider.calls[1][1] == [
            ChatMessage("user", 'Participant said: "Hello, this is the duty manager."'),
            ChatMessage("assistant", "Reply 1."),
            ChatMessage("user", 'Participant said: "Would floor 3 work?"'),
        ]
        # The Participant's line goes in the messages, never the system prompt.
        assert all("duty manager" not in system and "Would floor 3 work?" not in system for system, _, _ in provider.calls)

        assert client.get(url).json()["transcript"] == [
            {"speaker": "participant", "text": "Hello, this is the duty manager."},
            {"speaker": LEAD, "text": "Reply 1."},
            {"speaker": "participant", "text": "Would floor 3 work?"},
            {"speaker": LEAD, "text": "Reply 2."},
        ]

        closed = client.post(f"{url}/close")
        assert closed.status_code == 200
        assert closed.json()["status"] == "closed"
        assert closed.json()["close_reason"] == "hung up"
        assert len(closed.json()["transcript"]) == 4
        assert client.get(f"/timelines/{timeline}/conversation").json() is None

        # Talking took no Turn and changed nothing.
        assert client.get(f"/timelines/{timeline}/history").json()["turns"] == []
        assert client.get(f"/timelines/{timeline}/world").json() == world
        assert client.get(f"/timelines/{timeline}").json()["turn"] == 0

        # A closed call takes no more lines and makes no LLM call.
        assert client.post(f"{url}/say", json={"text": "Hello?"}).status_code == 409
        assert client.post(f"{url}/close").status_code == 409
        assert len(provider.calls) == 2


def test_the_prompt_holds_the_persona_and_briefing_and_nothing_else_of_the_world(tmp_path):
    provider = FakeChat()
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline = started(client)
        conversation = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD}).json()
        client.post(f"/conversations/{conversation['id']}/say", json={"text": "Hi"})

        engine = client.app.state.engine
        lead = next(c for c in engine.scenario.characters if c.entity == LEAD)
        briefing = engine.character_briefing(timeline, LEAD)
        system = provider.calls[0][0]

    assert briefing and briefing in system
    assert lead.persona in system
    # Nothing from the world beyond the briefing: no other guests, staff, budget or satisfaction.
    for unknown in ("Lee family", "Ana", "Okafor", "Duarte", "Duty manager", "Housekeeper",
                    "5000", "budget", "satisfaction", "reputation", "guest-lee", "staff-"):
        assert unknown not in system, unknown


def test_the_briefing_is_rebuilt_from_the_current_world_for_each_exchange(tmp_path):
    provider = FakeChat()
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline = started(client)
        conversation = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD}).json()
        url = f"/conversations/{conversation['id']}/say"
        client.post(url, json={"text": "Hi"})
        # The Participant acts mid-call; the lead hears about the time left, not the Action.
        client.post(f"/timelines/{timeline}/actions", json={"type": "call_contractor", "params": {"urgency": "standard"}})
        client.post(url, json={"text": "Still there?"})

    assert "60 minutes" in provider.calls[0][0]
    assert "50 minutes" in provider.calls[1][0]


def test_opening_is_refused_clearly(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=FakeChat())) as client:
        timeline = started(client)
        url = f"/timelines/{timeline}/conversations"

        assert client.post(url, json={"character": "guest-ana"}).status_code == 422
        assert client.post("/timelines/run-404-t1/conversations", json={"character": LEAD}).status_code == 404
        assert client.get("/timelines/run-404-t1/conversation").status_code == 404
        assert client.get("/conversations/nope").status_code == 404
        assert client.post("/conversations/nope/say", json={"text": "Hi"}).status_code == 404
        assert client.post("/conversations/nope/close").status_code == 404

        first = client.post(url, json={"character": LEAD}).json()
        again = client.post(url, json={"character": LEAD})
        assert again.status_code == 409
        assert first["id"] in again.json()["detail"]


def test_a_line_is_one_to_a_thousand_characters(tmp_path):
    provider = FakeChat()
    with TestClient(create_app(tmp_path / "c.rl", provider=provider)) as client:
        timeline = started(client)
        conversation = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD}).json()
        url = f"/conversations/{conversation['id']}/say"

        assert client.post(url, json={"text": ""}).status_code == 422
        assert client.post(url, json={"text": "   "}).status_code == 422
        assert client.post(url, json={"text": "x" * 1001}).status_code == 422
        assert client.post(url, json={"text": "x" * 1000}).status_code == 200
        assert len(provider.calls) == 1


def test_say_is_503_when_the_llm_is_unavailable_and_the_transcript_is_unchanged(tmp_path):
    with TestClient(create_app(tmp_path / "c.rl", provider=UnavailableChat())) as client:
        timeline = started(client)
        conversation = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD}).json()

        response = client.post(f"/conversations/{conversation['id']}/say", json={"text": "Hello?"})

        assert response.status_code == 503
        assert "unavailable" in response.json()["detail"]
        assert client.get(f"/conversations/{conversation['id']}").json()["transcript"] == []
        assert client.post(f"/conversations/{conversation['id']}/close").status_code == 200


class FakeMessages:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.kwargs = response, error, None

    def create(self, **kwargs):
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.response


def claude_with(messages):
    provider = ClaudeProvider()
    provider._client = SimpleNamespace(messages=messages)
    return provider


def test_claude_converse_maps_the_conversation_onto_the_messages_api():
    text = SimpleNamespace(type="text", text="Floor 3 is fine.")
    messages = FakeMessages(SimpleNamespace(content=[text]))
    history = [ChatMessage("user", "Hi"), ChatMessage("assistant", "Hello."), ChatMessage("user", "Floor 3?")]

    reply = claude_with(messages).converse("be the lead", history, [])

    assert reply == ChatReply("Floor 3 is fine.")
    assert messages.kwargs["model"] == "claude-sonnet-5-5"
    assert messages.kwargs["system"] == "be the lead"
    assert messages.kwargs["messages"] == [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello."},
        {"role": "user", "content": "Floor 3?"},
    ]
    # No tools offered: no tool parameters sent.
    assert "tools" not in messages.kwargs and "tool_choice" not in messages.kwargs


def test_claude_converse_returns_text_and_at_most_one_tool_call():
    blocks = [
        SimpleNamespace(type="text", text="Let me end this."),
        SimpleNamespace(type="tool_use", name="end_conversation", input={"why": "done"}),
    ]
    messages = FakeMessages(SimpleNamespace(content=blocks))
    tool = ToolSpec("end_conversation", "End the call.", {"type": "object", "properties": {}})

    reply = claude_with(messages).converse("s", [ChatMessage("user", "Bye")], [tool])

    assert reply == ChatReply("Let me end this.", ToolCall("end_conversation", {"why": "done"}))
    assert messages.kwargs["tools"] == [
        {"name": "end_conversation", "description": "End the call.", "input_schema": tool.input_schema}
    ]
    assert messages.kwargs["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}


def test_claude_converse_failures_are_provider_unavailable(monkeypatch):
    error = anthropic.APIConnectionError(request=SimpleNamespace(method="POST", url="https://x"))
    with pytest.raises(ProviderUnavailable, match="APIConnectionError"):
        claude_with(FakeMessages(error=error)).converse("s", [ChatMessage("user", "Hi")], [])

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ProviderUnavailable, match="ANTHROPIC_API_KEY"):
        ClaudeProvider().converse("s", [ChatMessage("user", "Hi")], [])
