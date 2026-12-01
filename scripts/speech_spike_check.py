"""Verify ElevenLabs TTS and token-only Scribe without a microphone."""

import base64
import os
import re
import sys
from time import perf_counter

import httpx2
from httpx2.websockets import HTTPXWSException, WebSocketSession, WebSocketUpgradeError

from consequence.speech_spike import (
    SCRIBE_URL,
    SpeechError,
    elevenlabs_client,
    mint_scribe_token,
    stream_speech,
)

SENTENCE = "The quick brown fox jumps over the lazy dog and runs back home."
SAMPLE_RATE = 16_000
CHUNK_SECONDS = 0.1
CHUNK_BYTES = int(SAMPLE_RATE * CHUNK_SECONDS) * 2
SCRIBE_TIMEOUT = 15


def synthesize_pcm(client: httpx2.Client, key: str) -> tuple[bytes, float]:
    started = perf_counter()
    with stream_speech(client, key, SENTENCE, "pcm_16000") as response:
        chunks = response.iter_bytes()
        first = next(chunks, b"")
        first_byte_ms = (perf_counter() - started) * 1000
        pcm = first + b"".join(chunks)
    if not pcm or len(pcm) % 2:
        raise SpeechError("TTS returned empty or incomplete PCM16 audio.")
    return pcm, first_byte_ms


def scribe_message(socket: WebSocketSession, timeout: float) -> dict:
    message = socket.receive_json(timeout=timeout)
    kind = message.get("message_type") if isinstance(message, dict) else None
    if not isinstance(kind, str):
        raise SpeechError("Scribe returned an unexpected message.")
    if kind not in {"session_started", "partial_transcript", "committed_transcript", "warning"}:
        # Report the event type only. An upstream error can contain request details.
        if re.fullmatch(r"[a-z_]{1,48}", kind):
            raise SpeechError(f"Scribe returned {kind}.")
        raise SpeechError("Scribe returned an unexpected message.")
    if kind in {"partial_transcript", "committed_transcript"} and not isinstance(
        message.get("text"), str
    ):
        raise SpeechError("Scribe returned an invalid transcript.")
    return message


def transcribe(
    client: httpx2.Client, token: str, pcm: bytes
) -> tuple[str, float | None, float]:
    with client.websocket(
        SCRIBE_URL,
        params={
            "token": token,
            "model_id": "scribe_v2_realtime",
            "audio_format": "pcm_16000",
            "commit_strategy": "manual",
            "language_code": "en",
        },
    ) as socket:
        if scribe_message(socket, SCRIBE_TIMEOUT)["message_type"] != "session_started":
            raise SpeechError("Scribe did not start a transcription session.")

        started = next_chunk_at = perf_counter()
        deadline = started + len(pcm) / (SAMPLE_RATE * 2) + SCRIBE_TIMEOUT
        offset = 0
        first_partial_ms = None
        while (now := perf_counter()) < deadline:
            if offset < len(pcm) and now >= next_chunk_at:
                chunk = pcm[offset : offset + CHUNK_BYTES]
                offset += len(chunk)
                socket.send_json({
                    "message_type": "input_audio_chunk",
                    "audio_base_64": base64.b64encode(chunk.ljust(CHUNK_BYTES, b"\0")).decode("ascii"),
                    "sample_rate": SAMPLE_RATE,
                    "commit": offset == len(pcm),
                })
                next_chunk_at = perf_counter() + CHUNK_SECONDS
                continue

            wait_until = next_chunk_at if offset < len(pcm) else deadline
            try:
                message = scribe_message(socket, wait_until - now)
            except TimeoutError:
                continue
            elapsed_ms = (perf_counter() - started) * 1000
            kind = message["message_type"]
            if kind == "partial_transcript" and message.get("text") and first_partial_ms is None:
                first_partial_ms = elapsed_ms
            if kind == "committed_transcript":
                return message["text"], first_partial_ms, elapsed_ms
    raise SpeechError("Timed out waiting for a committed Scribe transcript.")


def main() -> int:
    key = os.environ.get("ELEVENLABS_API_KEY")
    if not key:
        print("Set ELEVENLABS_API_KEY in the server-side environment.", file=sys.stderr)
        return 1

    try:
        with elevenlabs_client() as client:
            pcm, first_byte_ms = synthesize_pcm(client, key)
            print(f"TTS time to first byte: {first_byte_ms:.0f} ms", flush=True)

            started = perf_counter()
            token = mint_scribe_token(client, key)
            print(f"Token mint: {(perf_counter() - started) * 1000:.0f} ms", flush=True)

            transcript, first_partial_ms, committed_ms = transcribe(client, token, pcm)
        print(f"Committed transcript: {transcript}")
        if first_partial_ms is not None:
            print(f"Time to first partial transcript: {first_partial_ms:.0f} ms")
        print(f"Time to committed transcript: {committed_ms:.0f} ms")
        if first_partial_ms is None:
            raise SpeechError("Scribe sent no nonempty partial transcript.")
        if re.findall(r"\w+", transcript.casefold()) != re.findall(r"\w+", SENTENCE.casefold()):
            raise SpeechError("The committed transcript did not match the synthesized sentence.")
    except SpeechError as err:
        print(f"Speech verification failed: {err}", file=sys.stderr)
        return 1
    except WebSocketUpgradeError as err:
        print(f"Scribe WebSocket upgrade failed (HTTP {err.response.status_code}).", file=sys.stderr)
        return 1
    except (HTTPXWSException, httpx2.HTTPError, TimeoutError, ValueError):
        # Avoid dumping a WebSocket URL containing the single-use token.
        print("Scribe WebSocket failed, timed out, or returned malformed JSON.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
