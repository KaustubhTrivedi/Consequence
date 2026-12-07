"""Speech providers for the browser's Scribe token and Character reply audio."""

import os
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Protocol
from urllib.parse import quote

import httpx2

ELEVENLABS_API = "https://api.elevenlabs.io/v1"
SCRIBE_URL = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
FLASH_MODEL = "eleven_flash_v2_5"
# George, an ElevenLabs premade voice. The fallback for Characters without a voice and for the speech check script, so
# a Scenario's Character voices should all differ from it.
DEFAULT_VOICE_ID = "JBFqnCBsd6RMkjVDRZzb"


class SpeechError(Exception):
    """A provider failure with a message safe to send to the client."""


class SpeechProvider(Protocol):
    @property
    def available(self) -> bool:
        """Whether speech is configured."""
        ...

    def mint_token(self) -> str:
        """Mint one short-lived token for a Scribe Realtime session."""
        ...

    def synthesize(self, character: str, text: str, voice: str | None = None) -> bytes:
        """Return an MP3 for a Character's line, spoken in `voice_for(character, voice)`; `voice` is the Character's
        own voice from its Scenario."""
        ...


FALLBACK_VOICE_VARIABLE = "ELEVENLABS_VOICE_ID"


def voice_override_variable(character: str) -> str | None:
    """The environment variable that overrides a Character's voice: ELEVENLABS_VOICE_ plus its uid, uppercased, with
    every character other than A-Z, 0-9 and _ replaced by an underscore. None for a uid that would name the global
    fallback, ELEVENLABS_VOICE_ID, which is never one Character's override."""
    name = "ELEVENLABS_VOICE_" + re.sub(r"[^A-Z0-9_]", "_", character.upper())
    return None if name == FALLBACK_VOICE_VARIABLE else name


def check_voice_overrides(characters: Iterable[str]) -> None:
    """Raise ValueError unless each Character uid has an override variable of its own: no two uids may normalise to
    the same name, and none may normalise to ELEVENLABS_VOICE_ID."""
    seen: dict[str, str] = {}
    for uid in characters:
        name = voice_override_variable(uid)
        if name is None:
            raise ValueError(f"Character {uid!r} would read {FALLBACK_VOICE_VARIABLE} as its voice override")
        if name in seen:
            raise ValueError(f"Characters {seen[name]!r} and {uid!r} would share the voice override {name}")
        seen[name] = uid


def voice_for(character: str | None, voice: str | None = None) -> str:
    """The voice id a line is spoken in, first set wins: the Character's ELEVENLABS_VOICE_<UID> override, the
    Character's own `voice` (from its Scenario), ELEVENLABS_VOICE_ID, then DEFAULT_VOICE_ID."""
    name = voice_override_variable(character) if character is not None else None
    override = os.environ.get(name) if name is not None else None
    return override or voice or os.environ.get(FALLBACK_VOICE_VARIABLE) or DEFAULT_VOICE_ID


def elevenlabs_client() -> httpx2.Client:
    return httpx2.Client(timeout=15.0)


@contextmanager
def provider_errors(operation: str) -> Iterator[None]:
    try:
        yield
    except httpx2.HTTPStatusError as err:
        raise SpeechError(f"ElevenLabs {operation} failed (HTTP {err.response.status_code}).") from None
    except httpx2.RequestError:
        raise SpeechError(f"Could not reach ElevenLabs for {operation}.") from None


class ElevenLabsSpeechProvider:
    def __init__(self, max_session_seconds: int | None = None) -> None:
        # Closes a Scribe session after this many seconds, so one token can't stream for its whole 15-minute
        # life. None leaves it to ElevenLabs.
        self.max_session_seconds = max_session_seconds or None

    @property
    def available(self) -> bool:
        return bool(os.environ.get("ELEVENLABS_API_KEY"))

    def _key(self) -> str:
        key = os.environ.get("ELEVENLABS_API_KEY")
        if not key:
            raise SpeechError("Speech is unavailable because ELEVENLABS_API_KEY is not configured.")
        return key

    def mint_token(self) -> str:
        key = self._key()
        params = {}
        if self.max_session_seconds:
            # A query parameter, for realtime_scribe tokens only (ElevenLabs API reference, checked 2026-12-02).
            params["max_session_duration_seconds"] = self.max_session_seconds
        with elevenlabs_client() as client, provider_errors("token minting"):
            response = client.post(
                f"{ELEVENLABS_API}/single-use-token/realtime_scribe",
                params=params,
                headers={"xi-api-key": key},
            )
            response.raise_for_status()
        try:
            body = response.json()
        except ValueError:
            body = None
        token = body.get("token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token or key in token:
            raise SpeechError("ElevenLabs returned an invalid Scribe token.")
        return token

    @contextmanager
    def stream_speech(
        self, text: str, *, output_format: str, character: str | None = None, voice: str | None = None
    ) -> Iterator[httpx2.Response]:
        """Use the same Flash request for MP3 delivery and the PCM verifier."""
        voice = voice_for(character, voice)
        with elevenlabs_client() as client, provider_errors("speech synthesis"):
            with client.stream(
                "POST",
                f"{ELEVENLABS_API}/text-to-speech/{quote(voice, safe='')}/stream",
                params={"output_format": output_format},
                headers={"xi-api-key": self._key()},
                json={"text": text, "model_id": FLASH_MODEL},
            ) as response:
                response.raise_for_status()
                yield response

    @contextmanager
    def stream_mp3(self, character: str, text: str, voice: str | None = None) -> Iterator[Iterator[bytes]]:
        with self.stream_speech(text, output_format="mp3_22050_32", character=character, voice=voice) as response:
            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip()
            if content_type and content_type not in {"audio/mpeg", "application/octet-stream"}:
                raise SpeechError("ElevenLabs returned an unexpected audio format.")
            yield self._audio_chunks(response)

    @staticmethod
    def _audio_chunks(response: httpx2.Response) -> Iterator[bytes]:
        with provider_errors("speech synthesis"):
            yield from response.iter_bytes()

    def synthesize(self, character: str, text: str, voice: str | None = None) -> bytes:
        with self.stream_mp3(character, text, voice) as chunks:
            audio = b"".join(chunks)
        if not audio:
            raise SpeechError("ElevenLabs returned no audio.")
        return audio
