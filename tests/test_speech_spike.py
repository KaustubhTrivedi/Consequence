import json

import httpx2
import pytest
from fastapi.testclient import TestClient

from consequence.api import create_app

API_KEY = "server-only-test-secret"


@pytest.mark.parametrize("path", ["/speech/token", "/speech/synthesize"])
def test_speech_routes_are_opt_in(monkeypatch, tmp_path, path):
    monkeypatch.delenv("CONSEQUENCE_SPEECH_SPIKE", raising=False)
    with TestClient(create_app(tmp_path / "api.rl")) as client:
        assert client.post(path, json={"text": "Hello"}).status_code == 404


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("CONSEQUENCE_SPEECH_SPIKE", "1")
    monkeypatch.setenv("ELEVENLABS_API_KEY", API_KEY)
    monkeypatch.delenv("ELEVENLABS_VOICE_ID", raising=False)
    with TestClient(create_app(tmp_path / "api.rl")) as client:
        yield client


def mock_elevenlabs(monkeypatch, handler):
    from consequence import speech_spike

    transport = httpx2.MockTransport(handler)
    monkeypatch.setattr(speech_spike, "elevenlabs_client", lambda: httpx2.Client(transport=transport))


@pytest.mark.parametrize("path", ["/speech/token", "/speech/synthesize"])
def test_missing_key_returns_503(client, monkeypatch, path):
    monkeypatch.delenv("ELEVENLABS_API_KEY")

    def reject_request(_request):
        pytest.fail("A missing key must not call ElevenLabs")

    mock_elevenlabs(monkeypatch, reject_request)
    response = client.post(path, json={"text": "Hello"})
    assert response.status_code == 503
    assert "ELEVENLABS_API_KEY is not configured" in response.json()["detail"]


def test_token_request_returns_only_the_single_use_token(client, monkeypatch):
    def mint(request):
        assert request.method == "POST"
        assert str(request.url) == "https://api.elevenlabs.io/v1/single-use-token/realtime_scribe"
        assert request.headers["xi-api-key"] == API_KEY
        return httpx2.Response(200, json={"token": "sutkn_example", "debug": API_KEY})

    mock_elevenlabs(monkeypatch, mint)
    response = client.post("/speech/token")
    assert response.status_code == 200
    assert response.json() == {"token": "sutkn_example"}
    assert response.headers["cache-control"] == "no-store"
    assert API_KEY not in str(response.headers)


@pytest.mark.parametrize("voice_id", [None, "custom-voice"])
def test_speech_request_returns_mp3(client, monkeypatch, voice_id):
    if voice_id is not None:
        monkeypatch.setenv("ELEVENLABS_VOICE_ID", voice_id)
    expected_voice = voice_id or "JBFqnCBsd6RMkjVDRZzb"

    def synthesize(request):
        assert request.method == "POST"
        assert str(request.url) == (
            f"https://api.elevenlabs.io/v1/text-to-speech/{expected_voice}/stream"
            "?output_format=mp3_22050_32"
        )
        assert request.headers["xi-api-key"] == API_KEY
        assert json.loads(request.content) == {"text": "Hello", "model_id": "eleven_flash_v2_5"}
        return httpx2.Response(200, content=b"fake mp3 bytes", headers={"xi-api-key": API_KEY})

    mock_elevenlabs(monkeypatch, synthesize)
    response = client.post("/speech/synthesize", json={"text": " Hello "})
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.content == b"fake mp3 bytes"
    assert API_KEY not in str(response.headers)


@pytest.mark.parametrize("path", ["/speech/token", "/speech/synthesize"])
def test_upstream_failure_hides_the_response_body(client, monkeypatch, path):
    mock_elevenlabs(monkeypatch, lambda _: httpx2.Response(401, text=API_KEY))
    response = client.post(path, json={"text": "Hello"})
    assert response.status_code == 502
    assert "HTTP 401" in response.json()["detail"]
    assert API_KEY not in response.text


@pytest.mark.parametrize("body", [{"token": API_KEY}, {"token": ""}, {"token": 123}])
def test_invalid_token_response_is_rejected(client, monkeypatch, body):
    mock_elevenlabs(monkeypatch, lambda _: httpx2.Response(200, json=body))
    response = client.post("/speech/token")
    assert response.status_code == 502
    assert API_KEY not in response.text
