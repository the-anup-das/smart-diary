"""When speech to text fails, the person sees a plain sentence and the reason goes to the log (routers/voice.py)."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import models
from database import get_db
from routers import auth, voice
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


def test_no_database_connection_is_held_while_speech_is_turned_into_text(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/diary.db", connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(bind=engine)
    with Session(engine) as db:
        db.add(models.User(id="user-1", email="a@x.io", password="x"))
        db.commit()
    held = []

    def session():
        with Session(engine) as db:
            yield db

    def transcribe(**request):
        held.append(engine.pool.checkedout())
        return SimpleNamespace(text="some words", segments=None)

    monkeypatch.setattr(voice, "STT_BASE_URL", "http://stt.internal:8000/v1")
    monkeypatch.setattr(voice, "_client", lambda: SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=transcribe))))
    app = FastAPI()
    app.include_router(voice.router)
    app.dependency_overrides[get_db] = session
    api = TestClient(app)
    audio = {"audio": ("a.webm", b"\0" * 2048, "audio/webm")}
    assert api.post("/api/voice/transcribe", files=audio).status_code == 401
    api.cookies.set("session", auth.create_access_token({"userId": "user-1"}))
    assert api.post("/api/voice/transcribe", files=audio).json() == {"text": "some words"}
    assert api.post("/api/voice/warm").json() == {"ok": True}
    assert held == [0, 0]
    engine.dispose()
