"""When speech to text fails, the person sees a plain sentence and the reason goes to the log (routers/voice.py)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import voice
from routers.auth import verify_session

REASON = "bad gateway at http://stt.internal:8000"
MESSAGE = "Voice input is not working right now. Try again in a moment."


@pytest.fixture()
def client(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError(REASON)

    monkeypatch.setattr(voice, "STT_BASE_URL", "http://stt.internal:8000/v1")
    monkeypatch.setattr(voice, "_client", fail)
    monkeypatch.setattr(voice.httpx, "AsyncClient", fail)
    app = FastAPI()
    app.include_router(voice.router)
    app.dependency_overrides[verify_session] = lambda: "user-1"
    return TestClient(app)


def test_status(client, capsys):
    assert client.get("/api/voice/status").json()["error_detail"] == MESSAGE
    assert REASON in capsys.readouterr().out


def test_warm(client, capsys):
    assert client.post("/api/voice/warm").json() == {"ok": False, "reason": MESSAGE}
    assert REASON in capsys.readouterr().out


def test_transcribe(client, capsys):
    response = client.post("/api/voice/transcribe", files={"audio": ("a.webm", b"\0" * 2048, "audio/webm")})
    assert response.status_code == 500 and response.json()["detail"] == MESSAGE
    assert REASON in capsys.readouterr().out
