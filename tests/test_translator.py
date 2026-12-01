"""Translator through the provider seam, with a fake provider: no network, never writes."""

import pytest
from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.engine import Engine
from consequence.graph_store import GraphStore
from consequence.llm import ClaudeProvider, ProviderUnavailable, TextReply, ToolCall
from consequence.scenarios.hotel import HOTEL
from consequence.translator import CannotMap, Proposal, Translator


class FakeProvider:
    available = True

    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def complete(self, system, user_text, tools):
        self.calls.append((system, user_text, tools))
        return self.reply


class UnavailableProvider:
    available = False

    def complete(self, system, user_text, tools):
        raise ProviderUnavailable("no key")


@pytest.fixture
def game(tmp_path):
    store = GraphStore(tmp_path / "translator.rl")
    engine = Engine(store, HOTEL)
    yield engine, engine.start_run(seed=1).timeline_id
    store.close()


def translate(game, reply, text="move the Lees"):
    engine, timeline = game
    provider = FakeProvider(reply)
    return Translator(provider).translate(engine, timeline, text), provider


def test_a_tool_call_becomes_a_proposal_with_validated_params(game):
    reply = ToolCall(
        "relocate_guest",
        {"guest": "guest-lee", "room": "room-303", "paraphrase": "Move the Lee family to Room 303."},
    )

    result, provider = translate(game, reply)

    assert result == Proposal(
        "relocate_guest",
        {"guest": "guest-lee", "room": "room-303"},
        "Move the Lee family to Room 303.",
    )
    system, user_text, tools = provider.calls[0]
    assert user_text == "move the Lees"
    assert "guest-lee" in system and "room-303" in system
    # The Participant's own Action types only: a Character's are never offered.
    assert {t.name for t in tools} == {a.name for a in HOTEL.action_types if a.performer == "participant"}
    assert "accept_room_change" not in {t.name for t in tools}
    relocate = next(t for t in tools if t.name == "relocate_guest")
    assert relocate.description == "Move a guest into a different room."
    assert set(relocate.input_schema["properties"]) == {"guest", "room", "paraphrase"}
    assert "paraphrase" in relocate.input_schema["required"]


def test_text_only_reply_is_cannot_map(game):
    result, _ = translate(game, TextReply("Which guest do you mean?"))
    assert result == CannotMap("Which guest do you mean?")
    assert translate(game, TextReply("  "))[0].message.endswith("Please rephrase.")


def test_schema_invalid_arguments_are_caught(game):
    bad = ToolCall("compensate_guest", {"guest": "guest-lee", "kind": "pony", "amount": -5, "paraphrase": "x"})
    assert isinstance(translate(game, bad)[0], CannotMap)
    missing = ToolCall("relocate_guest", {"guest": "guest-lee", "paraphrase": "x"})
    assert isinstance(translate(game, missing)[0], CannotMap)


def test_a_character_action_type_is_never_proposed_to_the_participant(game):
    reply = ToolCall("accept_room_change", {"reservation": "res-202", "room": "room-303", "paraphrase": "x"})
    assert isinstance(translate(game, reply)[0], CannotMap)


def test_unknown_tool_name_is_caught(game):
    assert isinstance(translate(game, ToolCall("launch_rocket", {"paraphrase": "x"}))[0], CannotMap)


def test_translating_never_submits_or_records_anything(game):
    engine, timeline = game
    world, history, status = engine.world_view(timeline), engine.history(timeline), engine.timeline_status(timeline)

    translate(game, ToolCall("relocate_guest", {"guest": "guest-lee", "room": "room-303", "paraphrase": "p"}))
    translate(game, ToolCall("relocate_guest", {"guest": "guest-lee", "room": "room-201", "paraphrase": "p"}))
    translate(game, TextReply("huh"))

    assert engine.world_view(timeline) == world
    assert engine.history(timeline) == history
    assert engine.timeline_status(timeline) == status


def test_translate_endpoint_returns_proposal_or_cannot_map(tmp_path):
    reply = ToolCall("call_contractor", {"urgency": "emergency", "paraphrase": "Call the emergency contractor."})
    with TestClient(create_app(tmp_path / "t1.rl", provider=FakeProvider(reply))) as client:
        timeline_id = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        url = f"/timelines/{timeline_id}/translate"

        response = client.post(url, json={"text": "get the contractor here fast"})
        assert response.status_code == 200
        assert response.json() == {
            "status": "proposal",
            "type": "call_contractor",
            "params": {"urgency": "emergency"},
            "paraphrase": "Call the emergency contractor.",
        }
        # Proposing changed nothing.
        assert client.get(f"/timelines/{timeline_id}/history").json()["turns"] == []

        assert client.post("/timelines/run-404-t1/translate", json={"text": "hi"}).status_code == 404
        assert client.post(url, json={"text": ""}).status_code == 422
        assert client.post(url, json={"text": "x" * 1000}).status_code == 200
        assert client.post(url, json={"text": "x" * 1001}).status_code == 422

    with TestClient(create_app(tmp_path / "t2.rl", provider=FakeProvider(TextReply("Say more?")))) as client:
        timeline_id = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        response = client.post(f"/timelines/{timeline_id}/translate", json={"text": "?"})
        assert response.json() == {"status": "cannot_map", "message": "Say more?"}


def test_translate_is_503_when_the_provider_is_unavailable_and_the_rest_still_works(tmp_path):
    with TestClient(create_app(tmp_path / "t3.rl", provider=UnavailableProvider())) as client:
        timeline_id = client.post("/runs", json={"seed": 1}).json()["timeline_id"]
        response = client.post(f"/timelines/{timeline_id}/translate", json={"text": "move the Lees"})
        assert response.status_code == 503
        assert "unavailable" in response.json()["detail"]
        assert client.get(f"/timelines/{timeline_id}/suggestions").status_code == 200


def test_claude_provider_without_a_key_is_unavailable_and_makes_no_request(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ProviderUnavailable, match="ANTHROPIC_API_KEY"):
        ClaudeProvider().complete("system", "text", [])
