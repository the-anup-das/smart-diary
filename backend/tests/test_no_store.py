"""No answer of the API may stay in a browser's HTTP cache, where the next person could read it."""
import asyncio
import os
import re
import subprocess
import sys

import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from no_store import NoStoreMiddleware


@pytest.fixture()
def app():
    app = FastAPI()
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(NoStoreMiddleware)

    @app.get("/api/words")
    def words():
        return {"text": "private"}

    @app.get("/api/kept")
    def kept(response: Response):
        response.headers["Cache-Control"] = "max-age=3600"
        return {}

    @app.get("/api/refused")
    def refused():
        raise HTTPException(status_code=401)

    @app.get("/api/broken")
    def broken():
        raise RuntimeError("private words in a message")

    @app.get("/api/stream")
    def stream():
        return StreamingResponse(iter(["one ", "two"]), media_type="text/plain")

    @app.get("/page")
    def page():
        return {}

    return app


@pytest.mark.parametrize("path, status", [
    ("/api/words", 200), ("/api/kept", 200), ("/api/refused", 401), ("/api/nowhere", 404), ("/api/broken", 500), ("/api/stream", 200),
])
def test_every_answer_of_the_api_says_so(app, path, status):
    response = TestClient(app, raise_server_exceptions=False).get(path)
    assert response.status_code == status
    assert response.headers.get_list("cache-control") == ["no-store"]
    assert "private words" not in response.text


def test_other_answers_are_left_alone(app):
    assert "cache-control" not in TestClient(app).get("/page").headers


def test_an_error_still_reaches_the_log(app):
    with pytest.raises(RuntimeError):
        TestClient(app).get("/api/broken")


def test_a_stream_is_passed_on_piece_by_piece():
    sent = []

    async def answer(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        for piece in (b"one", b"two"):
            await send({"type": "http.response.body", "body": piece, "more_body": True})
            assert sent[-1]["body"] == piece  # before the next piece exists

    async def send(message):
        sent.append(message)

    asyncio.run(NoStoreMiddleware(answer)({"type": "http", "path": "/api/chat"}, None, send))
    assert len(sent) == 3


ASK_EVERY_ROUTE = """
import re
import main
from fastapi.testclient import TestClient

api = TestClient(main.app, raise_server_exceptions=False)
asked = 0
for route in main.app.routes:
    if route.path.startswith("/api/"):
        for method in route.methods:
            answer = api.request(method, re.sub("{[^}]+}", "none", route.path))
            asked += 1
            if answer.headers.get("cache-control") != "no-store":
                print("KEPT", method, route.path, answer.status_code)
print("asked", asked)
"""


def test_no_route_of_the_app_is_left_out(tmp_path):
    """The app as it starts, with every route it has. Nobody is signed in, so nothing is changed."""
    result = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", ASK_EVERY_ROUTE], cwd=os.getcwd(), capture_output=True, text=True, timeout=120,
        env={**os.environ, "DATABASE_URL": f"sqlite:///{tmp_path}/diary.db", "RATE_LIMIT_DISABLED": "true", "STT_BASE_URL": "", "QDRANT_HOST": ""},
    )
    assert result.returncode == 0, result.stderr
    assert "KEPT" not in result.stdout, result.stdout
    assert int(re.search(r"asked (\d+)", result.stdout).group(1)) > 50
