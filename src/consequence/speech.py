"""Speech providers for the browser's Scribe token and Character reply audio."""

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol
from urllib.parse import quote

import httpx2

ELEVENLABS_API = "https://api.elevenlabs.io/v1"
SCRIBE_URL = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
FLASH_MODEL = "eleven_flash_v2_5"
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

    def synthesize(self, character: str, text: str) -> bytes:
        """Return an MP3 for a Character's line."""
        ...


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
        self, text: str, *, output_format: str, character: str | None = None
    ) -> Iterator[httpx2.Response]:
        """Use the same Flash request for MP3 delivery and the PCM verifier."""
        voice = os.environ.get("ELEVENLABS_VOICE_ID") or DEFAULT_VOICE_ID
        if character is not None:
            suffix = re.sub(r"[^A-Z0-9_]", "_", character.upper())
            voice = os.environ.get(f"ELEVENLABS_VOICE_{suffix}") or voice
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

    def synthesize(self, character: str, text: str) -> bytes:
        with self.stream_speech(text, output_format="mp3_22050_32", character=character) as response:
            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip()
            if content_type and content_type not in {"audio/mpeg", "application/octet-stream"}:
                raise SpeechError("ElevenLabs returned an unexpected audio format.")
            audio = response.read()
        if not audio:
            raise SpeechError("ElevenLabs returned no audio.")
        return audio
