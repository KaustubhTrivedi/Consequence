"""Speech through the HTTP API, with temporary stores and no network."""

import json

import httpx2
import pytest
from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.llm import ChatReply

API_KEY = "server-only-test-secret"
LEAD = "guest-vip-lead"
REPLY = "Floor 3 works for us."
AUDIO = b"fake mp3 bytes"

def quiet(client, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := client.get(f"/timelines/{timeline}/conversation").json()) and call["status"] == "ringing":
        assert client.post(f"/conversations/{call['id']}/decline").status_code == 200
    return timeline


class FakeSpeech:
    available = True

    def mint_token(self):
        return "sutkn_example"

    def synthesize(self, character, text):
        assert (character, text) == (LEAD, REPLY)
        return AUDIO


class FakeChat:
    available = True

    def converse(self, system, messages, tools):
        return ChatReply(REPLY)

    def complete(self, system, user_text, tools):
        raise AssertionError("the Translator is not used in a Conversation")


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "api.rl", provider=FakeChat(), speech=FakeSpeech())) as client:
        yield client


def open_call(client):
    timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
    response = client.post(f"/timelines/{timeline}/conversations", json={"character": LEAD})
    assert response.status_code == 201
    return response.json()["id"]


def say(client, conversation, text="Can you use floor 3?"):
    response = client.post(f"/conversations/{conversation}/say", json={"text": text})
    assert response.status_code == 200
    assert response.json()["reply"] == REPLY


def synthesize(client, conversation, text):
    return client.post("/speech/synthesize", json={"conversation_id": conversation, "text": text})


def test_capabilities_and_token(client):
    assert client.get("/capabilities").json() == {"voice": True, "character_llm": True}
    response = client.post("/speech/token")
    assert response.status_code == 200
    assert response.json() == {"token": "sutkn_example"}
    assert response.headers["cache-control"] == "no-store"


def test_synthesis_reads_the_character_line_from_the_requested_conversation(client):
    first = open_call(client)
    second = open_call(client)
    participant = "I can put you on floor 3."
    say(client, first, participant)

    for conversation, line in [
        (first, participant),
        (first, REPLY + " "),
        (second, REPLY),
        ("unknown-conversation", REPLY),
    ]:
        assert synthesize(client, conversation, line).status_code == 403

    # A reply from the exchange that ends a call remains eligible to play.
    assert client.post(f"/conversations/{first}/close").status_code == 200
    response = synthesize(client, first, REPLY)
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.headers["cache-control"] == "no-store"
    assert response.content == AUDIO


@pytest.mark.parametrize("voice", [False, True])
@pytest.mark.parametrize("character_llm", [False, True])
def test_default_capabilities_reflect_configured_keys(tmp_path, monkeypatch, voice, character_llm):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    if voice:
        monkeypatch.setenv("ELEVENLABS_API_KEY", API_KEY)
    if character_llm:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "unused-llm-key")

    with TestClient(create_app(tmp_path / "api.rl")) as client:
        response = client.get("/capabilities")
        assert response.json() == {"voice": voice, "character_llm": character_llm}
        if not voice:
            assert client.post("/speech/token").status_code == 503
            assert synthesize(client, "unused", REPLY).status_code == 503


@pytest.fixture
def elevenlabs(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", API_KEY)
    monkeypatch.delenv("ELEVENLABS_VOICE_ID", raising=False)
    monkeypatch.delenv("ELEVENLABS_VOICE_GUEST_VIP_LEAD", raising=False)

    def connect(handler):
        from consequence import speech

        transport = httpx2.MockTransport(handler)
        monkeypatch.setattr(speech, "elevenlabs_client", lambda: httpx2.Client(transport=transport))
        return TestClient(create_app(tmp_path / "api.rl", provider=FakeChat()))

    return connect


def test_elevenlabs_token_response_exposes_only_the_single_use_token(elevenlabs):
    def mint(request):
        assert request.method == "POST"
        assert request.url.path == "/v1/single-use-token/realtime_scribe"
        assert request.headers["xi-api-key"] == API_KEY
        return httpx2.Response(200, json={"token": "sutkn_example", "debug": API_KEY})

    with elevenlabs(mint) as client:
        response = client.post("/speech/token")
        assert response.status_code == 200
        assert response.json() == {"token": "sutkn_example"}
        assert API_KEY not in str(response.headers)


@pytest.mark.parametrize(
    ("character_voice", "default_voice", "expected_voice"),
    [(None, None, "JBFqnCBsd6RMkjVDRZzb"), (None, "fallback", "fallback"), ("lead", "fallback", "lead")],
)
def test_elevenlabs_uses_flash_and_the_configured_voice(
    elevenlabs, monkeypatch, character_voice, default_voice, expected_voice
):
    if character_voice:
        monkeypatch.setenv("ELEVENLABS_VOICE_GUEST_VIP_LEAD", character_voice)
    if default_voice:
        monkeypatch.setenv("ELEVENLABS_VOICE_ID", default_voice)

    def render(request):
        assert request.method == "POST"
        assert request.url.path == f"/v1/text-to-speech/{expected_voice}/stream"
        assert request.url.params["output_format"] == "mp3_22050_32"
        assert request.headers["xi-api-key"] == API_KEY
        assert json.loads(request.content) == {"text": REPLY, "model_id": "eleven_flash_v2_5"}
        return httpx2.Response(200, content=AUDIO, headers={"xi-api-key": API_KEY, "content-type": "audio/mpeg"})

    with elevenlabs(render) as client:
        conversation = open_call(client)
        say(client, conversation)
        response = synthesize(client, conversation, REPLY)
        assert response.status_code == 200
        assert response.content == AUDIO
        assert API_KEY not in str(response.headers)


@pytest.mark.parametrize("operation", ["token", "synthesize"])
def test_upstream_failure_hides_the_response_body(elevenlabs, operation):
    with elevenlabs(lambda _: httpx2.Response(401, text=API_KEY)) as client:
        if operation == "token":
            response = client.post("/speech/token")
        else:
            conversation = open_call(client)
            say(client, conversation)
            response = synthesize(client, conversation, REPLY)

        assert response.status_code == 502
        assert "HTTP 401" in response.json()["detail"]
        assert API_KEY not in response.text


@pytest.mark.parametrize("body", [{"token": API_KEY}, {"token": ""}, {"token": 123}])
def test_invalid_token_response_is_rejected(elevenlabs, body):
    with elevenlabs(lambda _: httpx2.Response(200, json=body)) as client:
        response = client.post("/speech/token")
        assert response.status_code == 502
        assert API_KEY not in response.text


def test_non_audio_synthesis_body_is_never_forwarded(elevenlabs):
    with elevenlabs(lambda _: httpx2.Response(200, json={"debug": API_KEY})) as client:
        conversation = open_call(client)
        say(client, conversation)
        response = synthesize(client, conversation, REPLY)
        assert response.status_code == 502
        assert API_KEY not in response.text


def test_synthesis_refuses_text_longer_than_any_saved_line(client):
    conversation = open_call(client)

    response = synthesize(client, conversation, "x" * 1001)

    assert response.status_code == 422
