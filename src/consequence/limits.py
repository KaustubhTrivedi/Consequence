"""Usage limits on the calls that spend money: a per-client rate limit and daily caps across all clients.

Only a call that is about to reach a provider is counted, so a request refused before then (validation, an
unknown id, a 409, a provenance refusal) costs nothing. The providers are wrapped per request, with the
client's key, and the wrapper spends just before it calls through.

- Per client (its IP): at most `rate_per_minute` such calls in any 60 seconds, across the costly endpoints
  together. Over it, RateLimited (a 429 with Retry-After); nothing is spent.
- Daily, across all clients (UTC day): LLM calls, synthesized characters and Scribe tokens. A call that would
  go past a cap raises DailyCapReached, a ProviderUnavailable, so it is answered exactly as if the provider
  were missing and the existing fallbacks take over. A provider reports itself unavailable while its cap is
  used up.

- Tracked client identities are bounded (`max_clients`, default 10,000). At capacity a client not already
  tracked is refused with the same 429, and the buckets of active clients are kept. Idle clients are forgotten
  from the oldest end, a bounded number per call, so no call scans the whole map under the lock.

Counters live in this process's memory (one process, ADR-0002) and reset on restart. 0 means unlimited.
"""

import math
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, fields

from consequence.llm import ChatMessage, ChatReply, LLMProvider, ProviderUnavailable, TextReply, ToolCall, ToolSpec
from consequence.speech import SpeechProvider

DAY_SECONDS = 86_400
WINDOW_SECONDS = 60
# The most idle clients one call forgets, so the admission lock is never held for an unbounded scan.
SWEEP_BATCH = 64

LLM_CALLS = "llm_calls"
SPEECH_CHARS = "speech_chars"
SPEECH_TOKENS = "speech_tokens"
# How each kind reads in a refusal the client sees.
KIND_NAMES = {LLM_CALLS: "AI calls", SPEECH_CHARS: "speech", SPEECH_TOKENS: "speech sessions"}

Clock = Callable[[], float]


def env_count(environ: Mapping[str, str], name: str) -> int:
    """A non-negative whole number from the environment. Unset or blank is 0."""
    raw = environ.get(name, "").strip()
    if not raw:
        return 0
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number, got {raw!r}") from None
    if value < 0:
        raise ValueError(f"{name} must not be negative, got {value}")
    return value


@dataclass(frozen=True)
class LimitSettings:
    """0 is unlimited, the default."""

    rate_per_minute: int = 0
    daily_llm_calls: int = 0
    daily_speech_chars: int = 0
    daily_speech_tokens: int = 0
    # Whenever the per-client limit is on: how many client identities are tracked at once. 0 is unbounded.
    max_clients: int = 10_000

    ENV = {
        "rate_per_minute": "CONSEQUENCE_RATE_LIMIT_PER_MINUTE",
        "daily_llm_calls": "CONSEQUENCE_DAILY_LLM_CALLS",
        "daily_speech_chars": "CONSEQUENCE_DAILY_SPEECH_CHARS",
        "daily_speech_tokens": "CONSEQUENCE_DAILY_SPEECH_TOKENS",
        "max_clients": "CONSEQUENCE_RATE_LIMIT_MAX_CLIENTS",
    }

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> "LimitSettings":
        # A blank or unset variable keeps the field's default (unlimited for most, 10,000 for max_clients).
        values = {
            f.name: env_count(environ, cls.ENV[f.name])
            for f in fields(cls)
            if environ.get(cls.ENV[f.name], "").strip()
        }
        return cls(**values)


class RateLimited(Exception):
    """The client has made too many costly calls in the last minute."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"Too many requests from your address. Try again in {retry_after} seconds.")
        self.retry_after = retry_after


class DailyCapReached(ProviderUnavailable):
    """Today's cap for this kind of call has been reached, across all clients."""


class UsageLimits:
    """Thread-safe in-memory counters. `clock` gives Unix time in seconds."""

    def __init__(self, settings: LimitSettings | None = None, clock: Clock = time.time) -> None:
        self.settings = settings or LimitSettings()
        self._clock = clock
        self._lock = threading.Lock()
        self._caps = {
            LLM_CALLS: self.settings.daily_llm_calls,
            SPEECH_CHARS: self.settings.daily_speech_chars,
            SPEECH_TOKENS: self.settings.daily_speech_tokens,
        }
        self._day = -1
        self._used: dict[str, int] = {}
        # Each client's call times within the last window, oldest first. The dict itself is ordered by each
        # client's latest call (a client moves to the end whenever it is admitted), so idle ones sit at the front.
        self._calls: dict[str, deque[float]] = {}

    def _roll(self, now: float) -> None:
        day = math.floor(now / DAY_SECONDS)
        if day != self._day:
            self._day = day
            self._used = dict.fromkeys(self._caps, 0)

    def exhausted(self, kind: str) -> bool:
        """Whether today's cap for `kind` is used up."""
        cap = self._caps[kind]
        if not cap:
            return False
        with self._lock:
            self._roll(self._clock())
            return self._used[kind] >= cap

    def spend(self, client: str, kind: str, amount: int = 1) -> None:
        """Record one call by `client` costing `amount` of `kind`, or refuse it and record nothing.

        Raises DailyCapReached if it would take `kind` past today's cap, else RateLimited if the client is
        over its rate."""
        with self._lock:
            now = self._clock()
            self._roll(now)
            cap = self._caps[kind]
            if cap and self._used[kind] + amount > cap:
                raise DailyCapReached(f"today's limit on {KIND_NAMES[kind]} has been reached")
            if self.settings.rate_per_minute:
                self._admit(client, now)
            self._used[kind] += amount

    def _admit(self, client: str, now: float) -> None:
        """Count a call by `client` against its rate, or raise RateLimited and change nothing for it."""
        self._forget_idle(now)
        calls = self._calls.get(client)
        if calls is None:
            limit = self.settings.max_clients
            if limit and len(self._calls) >= limit:
                oldest = next(iter(self._calls.values()))[-1]
                raise RateLimited(max(1, math.ceil(oldest + WINDOW_SECONDS - now)))
            calls = deque()
        else:
            while calls and calls[0] <= now - WINDOW_SECONDS:
                calls.popleft()
        if len(calls) >= self.settings.rate_per_minute:
            raise RateLimited(max(1, math.ceil(calls[0] + WINDOW_SECONDS - now)))
        calls.append(now)
        # Re-insert at the end, keeping the dict ordered by latest call.
        self._calls.pop(client, None)
        self._calls[client] = calls

    def _forget_idle(self, now: float) -> None:
        """Forget up to SWEEP_BATCH clients with no call in the window, oldest first."""
        for _ in range(SWEEP_BATCH):
            client = next(iter(self._calls), None)
            if client is None or self._calls[client][-1] > now - WINDOW_SECONDS:
                return
            del self._calls[client]

    def llm(self, provider: LLMProvider, client: str) -> "MeteredLLM":
        return MeteredLLM(provider, self, client)

    def speech(self, provider: SpeechProvider, client: str) -> "MeteredSpeech":
        return MeteredSpeech(provider, self, client)


class MeteredLLM:
    """An LLMProvider that spends one LLM call for `client` before each call through."""

    def __init__(self, provider: LLMProvider, limits: UsageLimits, client: str) -> None:
        self._provider = provider
        self._limits = limits
        self._client = client

    @property
    def available(self) -> bool:
        return self._provider.available and not self._limits.exhausted(LLM_CALLS)

    def complete(self, system: str, user_text: str, tools: list[ToolSpec]) -> ToolCall | TextReply:
        self._limits.spend(self._client, LLM_CALLS)
        return self._provider.complete(system, user_text, tools)

    def converse(self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]) -> ChatReply:
        self._limits.spend(self._client, LLM_CALLS)
        return self._provider.converse(system, messages, tools)


class MeteredSpeech:
    """A SpeechProvider that spends a Scribe token, or the line's characters, for `client` before calling through."""

    def __init__(self, provider: SpeechProvider, limits: UsageLimits, client: str) -> None:
        self._provider = provider
        self._limits = limits
        self._client = client

    @property
    def available(self) -> bool:
        return (
            self._provider.available
            and not self._limits.exhausted(SPEECH_TOKENS)
            and not self._limits.exhausted(SPEECH_CHARS)
        )

    def mint_token(self) -> str:
        self._limits.spend(self._client, SPEECH_TOKENS)
        return self._provider.mint_token()

    @contextmanager
    def stream_mp3(self, character: str, text: str, voice: str | None = None) -> Iterator[Iterator[bytes]]:
        self._limits.spend(self._client, SPEECH_CHARS, len(text))
        stream = getattr(self._provider, "stream_mp3", None)
        if stream is None:
            yield iter((self._provider.synthesize(character, text, voice),))
        else:
            with stream(character, text, voice) as chunks:
                yield chunks
