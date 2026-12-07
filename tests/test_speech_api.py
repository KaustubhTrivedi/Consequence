"""Speech through the HTTP API, with temporary stores and no network."""

import json
import os
from dataclasses import replace

import httpx2
import pytest
from fastapi.testclient import TestClient

from consequence import api, speech
from consequence.api import create_app
from consequence.llm import ChatReply
from consequence.scenarios.hotel import HOTEL

API_KEY = "server-only-test-secret"
LEAD = "guest-vip-lead"
REPLY = "Floor 3 works for us."
AUDIO = b"fake mp3 bytes"
# The voices the README documents, written out so a swapped or mistyped id in the Scenario fails the URL tests.
VOICES = {
    "staff-maintenance": "nPczCjzI2devNBz1zQrb",
    "guest-lee": "cgSgspJ2msm6clMCkdW9",
    "staff-housekeeper": "pFZP5JQG7iQjIQuC4Bku",
    "guest-vip-lead": "onwK4e9ZLuTAKqWW03F9",
}

def quiet(client, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := client.get(f"/timelines/{timeline}/conversation").json()) and call["status"] == "ringing":
        assert client.post(f"/conversations/{call['id']}/decline").status_code == 200
    return timeline


class FakeSpeech:
    available = True

    def mint_token(self):
        return "sutkn_example"

    def synthesize(self, character, text, voice=None):
        assert (character, text, voice) == (LEAD, REPLY, VOICES[LEAD])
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


def open_call(client, character=LEAD):
    timeline = quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])
    response = client.post(f"/timelines/{timeline}/conversations", json={"character": character})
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
    for name in list(os.environ):
        if name.startswith("ELEVENLABS_VOICE_"):
            monkeypatch.delenv(name)

    def connect(handler, on_body=None):
        transport = httpx2.MockTransport(handler)
        monkeypatch.setattr(speech, "elevenlabs_client", lambda: httpx2.Client(transport=transport))
        app = create_app(tmp_path / "api.rl", provider=FakeChat())
        if on_body is None:
            return TestClient(app)

        async def observe(scope, receive, send):
            async def inspect(message):
                if scope.get("path") == "/speech/synthesize" and message["type"] == "http.response.body":
                    on_body(message["body"])
                await send(message)

            await app(scope, receive, inspect)

        return TestClient(observe)

    return connect


def test_synthesis_forwards_first_chunk_before_reading_the_rest(elevenlabs):
    sent = []
    closed = []

    class Mp3(httpx2.SyncByteStream):
        def __iter__(self):
            yield b"first"
            assert sent == [b"first"]
            assert not closed
            yield b"second"

        def close(self):
            closed.append(True)

    def render(_):
        return httpx2.Response(200, stream=Mp3(), headers={"content-type": "audio/mpeg"})

    with elevenlabs(render, sent.append) as client:
        conversation = open_call(client)
        say(client, conversation)
        response = synthesize(client, conversation, REPLY)
    assert response.content == b"firstsecond"
    assert response.headers["x-accel-buffering"] == "no"
    assert closed == [True]


def test_empty_speech_stream_is_reported_before_sending_audio_headers(elevenlabs):
    with elevenlabs(lambda _: httpx2.Response(200, content=b"", headers={"content-type": "audio/mpeg"})) as client:
        conversation = open_call(client)
        say(client, conversation)
        response = synthesize(client, conversation, REPLY)
    assert response.status_code == 502
    assert "no audio" in response.json()["detail"]


def test_speech_stream_read_failure_before_first_chunk_is_reported_safely(elevenlabs):
    class Unavailable(httpx2.SyncByteStream):
        def __iter__(self):
            raise httpx2.ReadError(API_KEY)

    def render(_):
        return httpx2.Response(200, stream=Unavailable(), headers={"content-type": "audio/mpeg"})

    with elevenlabs(render) as client:
        conversation = open_call(client)
        say(client, conversation)
        response = synthesize(client, conversation, REPLY)
    assert response.status_code == 502
    assert API_KEY not in response.text


def test_speech_stream_read_failure_after_first_chunk_ends_without_traceback(elevenlabs, caplog):
    class Interrupted(httpx2.SyncByteStream):
        def __iter__(self):
            yield b"first"
            raise httpx2.ReadError(API_KEY)

    def render(_):
        return httpx2.Response(200, stream=Interrupted(), headers={"content-type": "audio/mpeg"})

    with elevenlabs(render) as client:
        conversation = open_call(client)
        say(client, conversation)
        response = synthesize(client, conversation, REPLY)
    assert response.status_code == 200
    assert response.content == b"first"
    records = [record for record in caplog.records if record.name == api.__name__]
    assert len(records) == 1
    assert records[0].exc_info is None
    assert API_KEY not in caplog.text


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


def tts_handler(expected_voice):
    def render(request):
        assert request.method == "POST"
        assert request.url.path == f"/v1/text-to-speech/{expected_voice}/stream"
        assert request.url.params["output_format"] == "mp3_22050_32"
        assert request.headers["xi-api-key"] == API_KEY
        assert json.loads(request.content) == {"text": REPLY, "model_id": "eleven_flash_v2_5"}
        return httpx2.Response(200, content=AUDIO, headers={"xi-api-key": API_KEY, "content-type": "audio/mpeg"})

    return render


def test_every_character_has_its_own_voice():
    assert {character.entity: character.voice for character in HOTEL.characters} == VOICES
    voices = list(VOICES.values())
    assert len(set(voices)) == len(voices)
    # The fallback, used by Characters without a voice and the speech check script, sounds like none of them.
    assert speech.DEFAULT_VOICE_ID not in voices


@pytest.mark.parametrize("character", sorted(VOICES))
def test_each_character_speaks_in_its_own_voice(elevenlabs, character):
    with elevenlabs(tts_handler(VOICES[character])) as client:
        conversation = open_call(client, character)
        say(client, conversation)
        response = synthesize(client, conversation, REPLY)
        assert response.status_code == 200
        assert response.content == AUDIO
        assert API_KEY not in str(response.headers)


@pytest.mark.parametrize(
    ("character_voice", "default_voice", "expected_voice"),
    [(None, None, VOICES[LEAD]), (None, "fallback", VOICES[LEAD]), ("lead", "fallback", "lead")],
)
def test_an_environment_override_wins_over_the_characters_voice(
    elevenlabs, monkeypatch, character_voice, default_voice, expected_voice
):
    if character_voice:
        monkeypatch.setenv("ELEVENLABS_VOICE_GUEST_VIP_LEAD", character_voice)
    if default_voice:
        monkeypatch.setenv("ELEVENLABS_VOICE_ID", default_voice)

    with elevenlabs(tts_handler(expected_voice)) as client:
        conversation = open_call(client)
        say(client, conversation)
        assert synthesize(client, conversation, REPLY).status_code == 200


@pytest.mark.parametrize(
    ("character", "voice", "env", "expected"),
    [
        ("guest-lee", "lee-voice", {}, "lee-voice"),
        ("guest-lee", "lee-voice", {"ELEVENLABS_VOICE_GUEST_LEE": "override"}, "override"),
        ("guest-lee", "lee-voice", {"ELEVENLABS_VOICE_ID": "fallback"}, "lee-voice"),
        ("guest-lee", None, {"ELEVENLABS_VOICE_ID": "fallback"}, "fallback"),
        ("unknown-character", None, {}, speech.DEFAULT_VOICE_ID),
        (None, None, {}, speech.DEFAULT_VOICE_ID),
        (None, None, {"ELEVENLABS_VOICE_ID": "fallback"}, "fallback"),
        ("staff.odd uid", None, {"ELEVENLABS_VOICE_STAFF_ODD_UID": "odd"}, "odd"),
    ],
)
def test_voice_resolution_order(monkeypatch, character, voice, env, expected):
    for name in list(os.environ):
        if name.startswith("ELEVENLABS_VOICE_"):
            monkeypatch.delenv(name)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    assert speech.voice_for(character, voice) == expected


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, speech.DEFAULT_VOICE_ID),
        ({"ELEVENLABS_VOICE_ID": "fallback"}, "fallback"),
        ({"ELEVENLABS_VOICE_ID": "fallback", "ELEVENLABS_VOICE_GUEST_VIP_LEAD": "lead"}, "lead"),
    ],
)
def test_a_saved_line_still_plays_after_its_character_leaves_the_scenario(elevenlabs, monkeypatch, env, expected):
    with elevenlabs(tts_handler(VOICES[LEAD])) as client:
        conversation = open_call(client)
        say(client, conversation)

    without_lead = tuple(character for character in HOTEL.characters if character.entity != LEAD)
    monkeypatch.setattr(api, "HOTEL", replace(HOTEL, characters=without_lead))
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    with elevenlabs(tts_handler(expected)) as client:
        assert synthesize(client, conversation, "Never said.").status_code == 403
        response = synthesize(client, conversation, REPLY)
        assert response.status_code == 200
        assert response.content == AUDIO


def test_a_uid_that_normalises_to_id_never_reads_the_global_fallback_as_its_override(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "fallback")

    assert speech.voice_override_variable("id") is None
    assert speech.voice_for("id", "own") == "own"
    assert speech.voice_for("i.d") == "fallback"


@pytest.mark.parametrize("uids", [("guest-lee", "guest_lee"), ("Guest Lee", "guest-lee"), ("id",), ("ID", "other")])
def test_override_variables_must_name_each_character_alone(uids):
    with pytest.raises(ValueError):
        speech.check_voice_overrides(uids)


def test_the_hotel_cast_has_one_override_variable_each():
    speech.check_voice_overrides(VOICES)
    assert [speech.voice_override_variable(uid) for uid in VOICES] == [
        "ELEVENLABS_VOICE_STAFF_MAINTENANCE",
        "ELEVENLABS_VOICE_GUEST_LEE",
        "ELEVENLABS_VOICE_STAFF_HOUSEKEEPER",
        "ELEVENLABS_VOICE_GUEST_VIP_LEAD",
    ]


def test_an_unknown_character_falls_back_to_the_default_voice(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", API_KEY)
    for name in list(os.environ):
        if name.startswith("ELEVENLABS_VOICE_"):
            monkeypatch.delenv(name)
    transport = httpx2.MockTransport(tts_handler(speech.DEFAULT_VOICE_ID))
    monkeypatch.setattr(speech, "elevenlabs_client", lambda: httpx2.Client(transport=transport))

    assert speech.ElevenLabsSpeechProvider().synthesize("unknown-character", REPLY) == AUDIO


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
