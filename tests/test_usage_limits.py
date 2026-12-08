"""Usage limits on the endpoints that spend money: per-client rate limits and daily caps, with fake providers."""

import threading
from concurrent.futures import ThreadPoolExecutor

import httpx2
import pytest
from fastapi.testclient import TestClient

from consequence.api import create_app
from consequence.limits import (
    DAY_SECONDS,
    LLM_CALLS,
    SWEEP_BATCH,
    WINDOW_SECONDS,
    LimitSettings,
    RateLimited,
    UsageLimits,
)
from consequence.llm import ChatReply, ProviderUnavailable, TextReply
from consequence.speech import ElevenLabsSpeechProvider

LEAD = "guest-vip-lead"
REPLY = "Floor 3 works for us."
# Noon UTC on some day, so a few minutes either way stay within it.
NOON = 20_000 * DAY_SECONDS + DAY_SECONDS / 2

def quiet(client, timeline):
    """Decline the calls that ring at Turn 0 (the technician, then the Lee family), so the line is free for the lead."""
    while (call := client.get(f"/timelines/{timeline}/conversation").json()) and call["status"] == "ringing":
        assert client.post(f"/conversations/{call['id']}/decline").status_code == 200
    return timeline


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

    def synthesize(self, character, text, voice=None):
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
    return quiet(client, client.post("/runs", json={"seed": 1}).json()["timeline_id"])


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


def limits_at(clock, **settings):
    return UsageLimits(LimitSettings(**settings), clock=clock)


def test_max_clients_defaults_on_and_reads_from_the_environment():
    assert LimitSettings().max_clients == 10_000
    assert LimitSettings.from_env({}).max_clients == 10_000
    assert LimitSettings.from_env({"CONSEQUENCE_RATE_LIMIT_MAX_CLIENTS": "50"}).max_clients == 50
    assert LimitSettings.from_env({"CONSEQUENCE_RATE_LIMIT_MAX_CLIENTS": "0"}).max_clients == 0
    with pytest.raises(ValueError, match="CONSEQUENCE_RATE_LIMIT_MAX_CLIENTS"):
        LimitSettings.from_env({"CONSEQUENCE_RATE_LIMIT_MAX_CLIENTS": "many"})


def test_at_capacity_a_new_client_is_refused_and_active_buckets_survive():
    clock = Clock()
    limits = limits_at(clock, rate_per_minute=2, max_clients=3)
    for ip in ["a", "b", "c"]:
        limits.spend(ip, LLM_CALLS)
    clock.now += 10

    with pytest.raises(RateLimited) as refused:
        limits.spend("d", LLM_CALLS)
    # The oldest active identity leaves the window 50 seconds from now.
    assert refused.value.retry_after == 50
    # The refusal spent nothing and tracked nothing.
    assert limits._used[LLM_CALLS] == 3
    assert set(limits._calls) == {"a", "b", "c"}
    # Known clients still keep their own buckets: a second call, then their own limit.
    limits.spend("a", LLM_CALLS)
    with pytest.raises(RateLimited):
        limits.spend("a", LLM_CALLS)


def test_a_slot_frees_when_a_clients_window_empties():
    clock = Clock()
    limits = limits_at(clock, rate_per_minute=5, max_clients=2)
    limits.spend("a", LLM_CALLS)
    clock.now += 30
    limits.spend("b", LLM_CALLS)
    clock.now += 31  # "a" is out of the window, "b" is not
    limits.spend("c", LLM_CALLS)
    assert set(limits._calls) == {"b", "c"}
    with pytest.raises(RateLimited):
        limits.spend("a", LLM_CALLS)


def test_a_refused_new_client_does_not_spend_the_daily_cap():
    clock = Clock()
    limits = limits_at(clock, rate_per_minute=5, max_clients=1, daily_llm_calls=10)
    limits.spend("a", LLM_CALLS)
    for ip in ["b", "c"]:
        with pytest.raises(RateLimited):
            limits.spend(ip, LLM_CALLS)
    assert limits._used[LLM_CALLS] == 1


def test_zero_max_clients_tracks_without_a_bound():
    limits = limits_at(Clock(), rate_per_minute=5, max_clients=0)
    for n in range(200):
        limits.spend(f"ip{n}", LLM_CALLS)
    assert len(limits._calls) == 200


def test_max_clients_does_nothing_without_a_rate_limit():
    limits = limits_at(Clock(), max_clients=1)
    for n in range(5):
        limits.spend(f"ip{n}", LLM_CALLS)
    assert limits._calls == {}


def test_each_call_forgets_a_bounded_number_of_idle_clients():
    clock = Clock()
    total = SWEEP_BATCH * 3
    limits = limits_at(clock, rate_per_minute=5, max_clients=total)
    for n in range(total):
        limits.spend(f"ip{n}", LLM_CALLS)
    clock.now += WINDOW_SECONDS + 1

    # At capacity, with every identity idle: the newcomer is admitted after a bounded sweep, not a full scan.
    limits.spend("new", LLM_CALLS)
    assert len(limits._calls) == total - SWEEP_BATCH + 1
    limits.spend("new", LLM_CALLS)
    assert len(limits._calls) == total - 2 * SWEEP_BATCH + 1
    # Recent activity is never swept: the oldest entry is the first one not yet forgotten.
    assert "new" in limits._calls


def test_a_returning_client_moves_behind_idle_ones():
    clock = Clock()
    limits = limits_at(clock, rate_per_minute=5, max_clients=10)
    limits.spend("a", LLM_CALLS)
    clock.now += 1
    limits.spend("b", LLM_CALLS)
    clock.now += 1
    limits.spend("a", LLM_CALLS)
    assert list(limits._calls) == ["b", "a"]


# Concurrency and spent quota (Consequence-76j.4).

WAIT = 10


def app_client(tmp_path, llm=None, speech=None, **settings):
    limits = UsageLimits(LimitSettings(**settings), clock=Clock())
    app = create_app(tmp_path / "api.rl", provider=llm or CountingLLM(), speech=speech or CountingSpeech(), limits=limits)
    return TestClient(by_ip(app), raise_server_exceptions=False)


def in_parallel(count, request):
    """Runs `request(n)` on `count` threads released together, and returns their responses."""
    gate = threading.Barrier(count, timeout=WAIT)

    def go(n):
        gate.wait()
        return request(n)

    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(go, range(count)))


def test_two_concurrent_requests_for_the_last_rate_slot_admit_exactly_one(tmp_path):
    llm = CountingLLM()
    with app_client(tmp_path, llm=llm, rate_per_minute=1) as client:
        t = timeline(client)
        responses = in_parallel(2, lambda _: translate(client, t))
    assert sorted(r.status_code for r in responses) == [200, 429]
    assert llm.calls == 1


def test_two_concurrent_requests_for_the_last_daily_slot_admit_exactly_one(tmp_path):
    speech = CountingSpeech()
    with app_client(tmp_path, speech=speech, daily_speech_tokens=1) as client:
        responses = in_parallel(2, lambda n: token(client, ip=f"10.0.0.{n + 1}"))
    assert sorted(r.status_code for r in responses) == [200, 503]
    assert speech.tokens == 1


def test_many_concurrent_requests_never_pass_the_rate_limit(tmp_path):
    llm = CountingLLM()
    with app_client(tmp_path, llm=llm, rate_per_minute=3) as client:
        t = timeline(client)
        responses = in_parallel(8, lambda _: translate(client, t))
    assert sorted(r.status_code for r in responses) == [200] * 3 + [429] * 5
    assert llm.calls == 3


class FailingLLM(CountingLLM):
    def __init__(self, error) -> None:
        super().__init__()
        self.error = error

    def complete(self, system, user_text, tools):
        self.calls += 1
        raise self.error

    def converse(self, system, messages, tools):
        self.calls += 1
        raise self.error


@pytest.mark.parametrize(("error", "status"), [(ProviderUnavailable("down"), 503), (RuntimeError("boom"), 500)])
def test_a_failed_provider_call_still_uses_up_quota(tmp_path, error, status):
    llm = FailingLLM(error)
    with app_client(tmp_path, llm=llm, rate_per_minute=1) as client:
        t = timeline(client)
        assert translate(client, t).status_code == status
        # The call was dispatched, so its rate slot is gone: the retry is refused before the provider.
        assert translate(client, t).status_code == 429
        assert translate(client, t, ip="10.0.0.2").status_code == status
    assert llm.calls == 2


def test_a_failed_provider_call_still_uses_up_the_daily_cap(tmp_path):
    llm = FailingLLM(RuntimeError("boom"))
    with app_client(tmp_path, llm=llm, daily_llm_calls=1) as client:
        t = timeline(client)
        assert translate(client, t).status_code == 500
        assert translate(client, t, ip="10.0.0.2").status_code == 503
    assert llm.calls == 1


class MeetingLLM(CountingLLM):
    """A Character's reply that waits for every concurrent exchange to be in the provider before returning."""

    def __init__(self, parties) -> None:
        super().__init__()
        self.meeting = threading.Barrier(parties, timeout=WAIT)

    def converse(self, system, messages, tools):
        self.calls += 1
        self.meeting.wait()
        return ChatReply(REPLY)


def test_a_transcript_conflict_after_the_provider_was_called_still_uses_up_quota(tmp_path):
    llm = MeetingLLM(2)
    with app_client(tmp_path, llm=llm, rate_per_minute=2) as client:
        call = open_call(client, timeline(client))
        # Both exchanges are built on the same Transcript and call the provider before either commits.
        responses = in_parallel(2, lambda _: say(client, call))
        assert sorted(r.status_code for r in responses) == [200, 409]
        assert llm.calls == 2
        assert len(client.get(f"/conversations/{call}").json()["transcript"]) == 2

        # The loser's call was spent too: no slot is left for a third line.
        assert say(client, call).status_code == 429
    assert llm.calls == 2
