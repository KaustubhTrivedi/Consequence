"""Opt-in ElevenLabs spike. The API key stays in the server process."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated
from urllib.parse import quote

import httpx2
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, StringConstraints

ELEVENLABS_API = "https://api.elevenlabs.io/v1"
SCRIBE_URL = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
FLASH_MODEL = "eleven_flash_v2_5"
DEFAULT_VOICE_ID = "JBFqnCBsd6RMkjVDRZzb"

router = APIRouter(prefix="/speech")


class SpeechError(Exception):
    """A provider failure with a message safe to return to the client."""


class SynthesisRequest(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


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


def mint_scribe_token(client: httpx2.Client, key: str) -> str:
    with provider_errors("token minting"):
        response = client.post(
            f"{ELEVENLABS_API}/single-use-token/realtime_scribe",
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
    client: httpx2.Client, key: str, text: str, output_format: str
) -> Iterator[httpx2.Response]:
    voice = os.environ.get("ELEVENLABS_VOICE_ID") or DEFAULT_VOICE_ID
    with provider_errors("speech synthesis"):
        with client.stream(
            "POST",
            f"{ELEVENLABS_API}/text-to-speech/{quote(voice, safe='')}/stream",
            params={"output_format": output_format},
            headers={"xi-api-key": key},
            json={"text": text, "model_id": FLASH_MODEL},
        ) as response:
            response.raise_for_status()
            yield response


def require_key() -> str:
    key = os.environ.get("ELEVENLABS_API_KEY")
    if not key:
        raise HTTPException(503, "Speech is unavailable because ELEVENLABS_API_KEY is not configured.")
    return key


@router.post("/token")
def token(response: Response) -> dict[str, str]:
    key = require_key()
    try:
        with elevenlabs_client() as client:
            value = mint_scribe_token(client, key)
    except SpeechError as err:
        raise HTTPException(502, str(err)) from None
    response.headers["Cache-Control"] = "no-store"
    return {"token": value}


@router.post("/synthesize", response_class=Response)
def synthesize(body: SynthesisRequest) -> Response:
    key = require_key()
    try:
        with elevenlabs_client() as client, stream_speech(
            client, key, body.text, "mp3_22050_32"
        ) as upstream:
            audio = upstream.read()
            if not audio:
                raise SpeechError("ElevenLabs returned no audio.")
    except SpeechError as err:
        raise HTTPException(502, str(err)) from None
    return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
