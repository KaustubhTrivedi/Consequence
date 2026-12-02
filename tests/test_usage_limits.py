"""Usage limits on the endpoints that spend money: per-client rate limits and daily caps, with fake providers."""

import httpx2
import pytest
from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.limits import DAY_SECONDS, LimitSettings, UsageLimits
from consequence.llm import ChatReply, TextReply
from consequence.speech import ElevenLabsSpeechProvider

LEAD = "guest-vip-lead"
REPLY = "Floor 3 works for us."
# Noon UTC on some day, so a few minutes either way stay within it.
NOON = 20_000 * DAY_SECONDS + DAY_SECONDS / 2


class Clock:
    def __init__(self, now: float = NOON) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class CountingLLM:
    available = True

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, system, user_text, tools):
        self.calls += 1
        return TextReply("Please rephrase.")

    def converse(self, system, messages, tools):
        self.calls += 1
        return ChatReply(REPLY)


class CountingSpeech:
    available = True

    def __init__(self) -> None:
        self.tokens = 0
        self.chars = 0

    def mint_token(self):
        self.tokens += 1
        return "sutkn_example"

    def synthesize(self, character, text):
        self.chars += len(text)
        return b"mp3"


def by_ip(app):
    """The app as seen from the client IP in the `x-test-ip` header, so one store serves several clients."""

    async def asgi(scope, receive, send):
        if scope["type"] == "http":
            ip = dict(scope["headers"]).get(b"x-test-ip")
            if ip:
                scope = {**scope, "client": (ip.decode(), 50000)}
        await app(scope, receive, send)

    return asgi


@pytest.fixture
def setup(tmp_path):
    clock = Clock()
    llm = CountingLLM()
    speech = CountingSpeech()
    clients = []

    def start(**settings):
        limits = UsageLimits(LimitSettings(**settings), clock=clock)
        client = TestClient(by_ip(create_app(tmp_path / "api.rl", provider=llm, speech=speech, limits=limits)))
        clients.append(client.__enter__())
        return client

    yield start, clock, llm, speech
    for client in clients:
        client.__exit__(None, None, None)


def timeline(client):
    return client.post("/runs", json={"seed": 1}).json()["timeline_id"]


def translate(client, timeline_id, ip="10.0.0.1"):
    return client.post(
        f"/timelines/{timeline_id}/translate", json={"text": "move the Lees"}, headers={"x-test-ip": ip}
    )


def open_call(client, timeline_id):
    response = client.post(f"/timelines/{timeline_id}/conversations", json={"character": LEAD})
    assert response.status_code == 201
    return response.json()["id"]


def say(client, conversation, ip="10.0.0.1"):
    return client.post(f"/conversations/{conversation}/say", json={"text": "Can you use floor 3?"}, headers={"x-test-ip": ip})


def token(client, ip="10.0.0.1"):
    return client.post("/speech/token", headers={"x-test-ip": ip})


def synthesize(client, conversation, text=REPLY, ip="10.0.0.1"):
    return client.post(
        "/speech/synthesize", json={"conversation_id": conversation, "text": text}, headers={"x-test-ip": ip}
    )


def test_unset_limits_are_unlimited(setup):
    start, _, llm, speech = setup
    client = start()
    t = timeline(client)
    call = open_call(client, t)

    for _ in range(30):
        assert translate(client, t).status_code == 200
        assert token(client).status_code == 200
    assert say(client, call).status_code == 200
    assert synthesize(client, call).status_code == 200
    assert llm.calls == 31
    assert speech.tokens == 30


def test_settings_read_from_the_environment():
    assert LimitSettings.from_env({}) == LimitSettings()
    assert LimitSettings.from_env(
        {
            "CONSEQUENCE_RATE_LIMIT_PER_MINUTE": "20",
            "CONSEQUENCE_DAILY_LLM_CALLS": "500",
            "CONSEQUENCE_DAILY_SPEECH_CHARS": "0",
            "CONSEQUENCE_DAILY_SPEECH_TOKENS": " ",
        }
    ) == LimitSettings(rate_per_minute=20, daily_llm_calls=500)
    for bad in ["-1", "ten", "1.5"]:
        with pytest.raises(ValueError, match="CONSEQUENCE_DAILY_LLM_CALLS"):
            LimitSettings.from_env({"CONSEQUENCE_DAILY_LLM_CALLS": bad})


def test_over_the_per_client_limit_is_429_and_reaches_no_provider(setup):
    start, _, llm, speech = setup
    client = start(rate_per_minute=3)
    t = timeline(client)
    call = open_call(client, t)

    assert translate(client, t).status_code == 200
    assert say(client, call).status_code == 200
    assert token(client).status_code == 200
    calls, tokens = llm.calls, speech.tokens

    for response in [translate(client, t), say(client, call), token(client), synthesize(client, call)]:
        assert response.status_code == 429
        assert int(response.headers["retry-after"]) >= 1
        assert "Too many requests" in response.json()["detail"]
    assert (llm.calls, speech.tokens, speech.chars) == (calls, tokens, 0)
    # The refused line was never said: only the first exchange is in the Transcript.
    assert len(client.get(f"/conversations/{call}").json()["transcript"]) == 2


def test_each_client_ip_has_its_own_bucket(setup):
    start, _, llm, _ = setup
    client = start(rate_per_minute=1)
    t = timeline(client)

    assert translate(client, t, ip="10.0.0.1").status_code == 200
    assert translate(client, t, ip="10.0.0.1").status_code == 429
    assert translate(client, t, ip="10.0.0.2").status_code == 200
    assert llm.calls == 2


def test_the_window_slides_open_again(setup):
    start, clock, _, _ = setup
    client = start(rate_per_minute=2)
    t = timeline(client)

    assert translate(client, t).status_code == 200
    clock.now += 30
    assert translate(client, t).status_code == 200
    refused = translate(client, t)
    assert refused.status_code == 429
    # The first call leaves the window 30 seconds from now.
    assert refused.headers["retry-after"] == "30"

    clock.now += 30
    assert translate(client, t).status_code == 200
    assert translate(client, t).status_code == 429
    clock.now += 60
    assert translate(client, t).status_code == 200


def test_refused_requests_cost_nothing(setup):
    start, _, llm, speech = setup
    client = start(rate_per_minute=1, daily_llm_calls=1, daily_speech_chars=len(REPLY))
    t = timeline(client)
    call = open_call(client, t)

    # Refused before any provider is called: unknown Timeline, unknown call, a line the Character never said,
    # a closed call.
    assert translate(client, "run-404-t1").status_code == 404
    assert say(client, "unknown-conversation").status_code == 404
    assert synthesize(client, call, "never said").status_code == 403
    closed = open_call(client, timeline(client))
    assert client.post(f"/conversations/{closed}/close").status_code == 200
    assert say(client, closed).status_code == 409
    assert llm.calls == 0

    assert say(client, call).status_code == 200
    assert synthesize(client, call, ip="10.0.0.2").status_code == 200
    assert (llm.calls, speech.chars) == (1, len(REPLY))


def test_daily_llm_cap_is_503_and_flips_capabilities(setup):
    start, clock, llm, _ = setup
    client = start(daily_llm_calls=2)
    t = timeline(client)
    call = open_call(client, t)

    assert client.get("/capabilities").json() == {"voice": True, "character_llm": True}
    assert translate(client, t, ip="10.0.0.1").status_code == 200
    assert say(client, call, ip="10.0.0.2").status_code == 200
    assert client.get("/capabilities").json() == {"voice": True, "character_llm": False}

    refused = translate(client, t, ip="10.0.0.3")
    assert refused.status_code == 503
    assert refused.json()["detail"].startswith("Natural-language actions are unavailable")
    refused = say(client, call, ip="10.0.0.4")
    assert refused.status_code == 503
    assert refused.json()["detail"].startswith("Conversations are unavailable")
    assert llm.calls == 2
    assert len(client.get(f"/conversations/{call}").json()["transcript"]) == 2

    # The next UTC day starts afresh.
    clock.now += DAY_SECONDS / 2
    assert client.get("/capabilities").json()["character_llm"] is True
    assert translate(client, t).status_code == 200


def test_daily_speech_token_cap_is_503_and_turns_voice_off(setup):
    start, clock, _, speech = setup
    client = start(daily_speech_tokens=1)

    assert token(client, ip="10.0.0.1").status_code == 200
    refused = token(client, ip="10.0.0.2")
    assert refused.status_code == 503
    assert refused.json() == {"detail": "Speech is unavailable."}
    assert speech.tokens == 1
    assert client.get("/capabilities").json() == {"voice": False, "character_llm": True}

    clock.now += DAY_SECONDS
    assert client.get("/capabilities").json()["voice"] is True
    assert token(client).status_code == 200


def test_daily_speech_character_cap_is_never_exceeded(setup):
    start, clock, _, speech = setup
    client = start(daily_speech_chars=len(REPLY) + 5)
    t = timeline(client)
    call = open_call(client, t)
    assert say(client, call).status_code == 200

    assert synthesize(client, call).status_code == 200
    # A second reading would go past the cap, so it is refused whole, while 5 characters are left.
    refused = synthesize(client, call)
    assert refused.status_code == 503
    assert refused.json() == {"detail": "Speech is unavailable."}
    assert speech.chars == len(REPLY)

    clock.now += DAY_SECONDS
    assert synthesize(client, call).status_code == 200


def test_capabilities_still_report_a_missing_key(setup):
    start, _, llm, speech = setup
    llm.available = False
    speech.available = False
    client = start(daily_llm_calls=10, daily_speech_tokens=10)
    assert client.get("/capabilities").json() == {"voice": False, "character_llm": False}


@pytest.mark.parametrize(("seconds", "expected"), [(60, "60"), (None, None)])
def test_scribe_tokens_carry_the_session_duration_limit(monkeypatch, tmp_path, seconds, expected):
    from consequence import speech

    monkeypatch.setenv("ELEVENLABS_API_KEY", "server-only-test-secret")
    seen = []

    def mint(request):
        seen.append(request.url.params.get("max_session_duration_seconds"))
        return httpx2.Response(200, json={"token": "sutkn_example"})

    transport = httpx2.MockTransport(mint)
    monkeypatch.setattr(speech, "elevenlabs_client", lambda: httpx2.Client(transport=transport))
    provider = ElevenLabsSpeechProvider(max_session_seconds=seconds)
    with TestClient(create_app(tmp_path / "api.rl", provider=CountingLLM(), speech=provider)) as client:
        assert client.post("/speech/token").status_code == 200
    assert seen == [expected]
