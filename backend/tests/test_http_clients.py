"""Diary text goes to the address that was set and, when that server sends it on, no further than its own name."""
import json

import httpx
import openai
import pytest
from qdrant_client import QdrantClient

import http_clients
import llm_router as lr
import memory_service
from routers import voice

ELSEWHERE = "https://elsewhere.example.com/v1/chat/completions?key=sk-in-link"
ASK = [{"role": "user", "content": "my diary"}]


@pytest.fixture()
def serve(monkeypatch):
    """Answers every request from a function. Returns the addresses that were asked."""
    real = http_clients.DefaultHttpxClient
    monkeypatch.setattr(openai._base_client.SyncAPIClient, "_sleep_for_retry", lambda self, **options: None)

    def _serve(answer):
        asked = []

        def handle(request):
            asked.append(str(request.url))
            return answer(request)

        monkeypatch.setattr(http_clients, "DefaultHttpxClient", lambda **options: real(transport=httpx.MockTransport(handle), **options))
        lr.reset_caches()
        return asked

    yield _serve
    lr.reset_caches()


def redirect(status, target):
    return lambda request: httpx.Response(status, headers={"Location": target}) if str(request.url) != target else httpx.Response(200, json={"ok": True})


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("start, target, followed", [
    ("http://box:8080/v1", "http://box:8080/other", True),
    ("http://box/v1", "https://box/v1", True),
    ("http://box:8080/v1", "https://BOX:8443/v1", True),
    ("http://box:8080/v1", "http://box.example.com:8080/v1", False),
    ("http://box:8080/v1", "http://192.168.1.5:8080/v1", False),
    ("https://box/v1", "http://box/v1", False),  # what was encrypted would be sent in the clear
])
def test_a_redirect_is_followed_on_the_same_name_only(serve, status, start, target, followed):
    asked = serve(redirect(status, httpx.URL(target).__str__()))
    with http_clients.client_staying_at(start) as client:
        if followed:
            assert client.post(start, json={"text": "my diary"}).status_code == 200 and len(asked) == 2
        else:
            with pytest.raises(http_clients.LeftTheHost):
                client.post(start, json={"text": "my diary"})
            assert asked == [start]


def test_each_step_of_several_is_checked(serve):
    steps = {"http://box/v1": "https://box/v1", "https://box/v1": "https://elsewhere.example.com/v1"}
    asked = serve(lambda request: httpx.Response(307, headers={"Location": steps[str(request.url)]}))
    with http_clients.client_staying_at("http://box/v1") as client, pytest.raises(http_clients.LeftTheHost):
        client.post("http://box/v1", json={})
    assert asked == list(steps)


def test_the_log_names_the_other_host_once_and_nothing_else_of_its_address(serve, capsys):
    serve(redirect(307, "https://me:pw@elsewhere.example.com/v1/x?key=sk-in-link"))
    with http_clients.client_staying_at("http://me:pw@box:8080/v1") as client:
        for _ in range(3):
            with pytest.raises(http_clients.LeftTheHost):
                client.post("http://box:8080/v1", json={})
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "http://box:8080" in out and "https://elsewhere.example.com" in out
    assert "pw" not in out and "sk-in-link" not in out


@pytest.mark.parametrize("ask", [lambda r: r.text(ASK), lambda r: list(r.stream(ASK)), lambda r: r.structured(lr._Probe, ASK)])
def test_a_model_that_sends_on_counts_as_unreachable(serve, monkeypatch, ask):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://box:8080/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    asked = serve(lambda request: httpx.Response(307, headers={"Location": ELSEWHERE}))
    with pytest.raises(lr.LLMUnavailable) as error:
        ask(lr.get_router({"ai_mode": "local"}))
    assert set(asked) == {"http://box:8080/v1/chat/completions"}
    assert "elsewhere" not in str(error.value) and "sk-in-link" not in str(error.value)


def test_an_allowed_fallback_applies(serve, monkeypatch, capsys):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://box:8080/v1")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "slm")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://cloud.example.com/v1")
    message = {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "hello"}}
    answer = {"id": "1", "object": "chat.completion", "created": 0, "model": "m", "choices": [message]}
    asked = serve(lambda request: httpx.Response(200, json=answer) if request.url.host == "cloud.example.com"
                  else httpx.Response(307, headers={"Location": ELSEWHERE}))
    text, _, provenance = lr.get_router({"ai_mode": "local", "local_llm_fallback": True}).text(ASK)
    assert text == "hello" and provenance["fallbackUsed"] is True
    assert {httpx.URL(url).host for url in asked} == {"box", "cloud.example.com"}


def test_mem0_keeps_its_address_key_and_time_limits(monkeypatch):
    """mem0 makes its own clients. Only how they follow a redirect is changed."""
    from mem0.memory import main
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://box:8080/v1")
    monkeypatch.setenv("LOCAL_LLM_API_KEY", "sk-local")
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://embed:8081/v1")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-embed")
    monkeypatch.setattr(main.VectorStoreFactory, "create", lambda provider, config: None)
    monkeypatch.setattr(memory_service, "QdrantClient", lambda **options: QdrantClient(":memory:"))
    monkeypatch.setattr(memory_service, "_ask_size", lambda *asked: 3)
    memory_service.reset_clients()
    memory = memory_service.get_memory({"ai_mode": "local"})
    memory_service.reset_clients()
    for client, address, key in ((memory.llm.client, "http://box:8080/v1/", "sk-local"), (memory.embedding_model.client, "http://embed:8081/v1/", "sk-embed")):
        assert (str(client.base_url), client.api_key, client.timeout) == (address, key, openai.OpenAI(api_key="k").timeout)
        assert client._client.event_hooks["request"]


def test_a_recording_is_not_sent_on(serve, monkeypatch):
    monkeypatch.setattr(voice, "STT_BASE_URL", "http://stt:8000/v1")
    monkeypatch.setattr(voice, "_stt_client", None)
    asked = serve(lambda request: httpx.Response(307, headers={"Location": ELSEWHERE}))
    with pytest.raises(openai.APIConnectionError):
        voice._client().audio.transcriptions.create(model="m", file=("a.wav", b"voice"))
    assert set(asked) == {"http://stt:8000/v1/audio/transcriptions"}


def test_an_embedder_is_asked_for_its_size_with_one_word(serve, monkeypatch, capsys):
    """Where the entries go as well, also when that server moves on to https, and nowhere else."""
    bodies = []

    def answer(request):
        if request.url.host == "moves":
            return httpx.Response(307, headers={"Location": ELSEWHERE})
        if request.url.scheme == "http":
            return httpx.Response(308, headers={"Location": f"https://{request.url.host}{request.url.path}"})
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"object": "list", "model": "m", "data": [{"object": "embedding", "index": 0, "embedding": [0.1] * 7}]})

    asked = serve(answer)
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://embed/v1")
    assert memory_service._ask_size(("m", 7, "http://embed/v1"), "sk-1") == 7
    assert asked == ["http://embed/v1/embeddings", "https://embed/v1/embeddings"]
    assert bodies == [{"model": "m", "input": "ok", "encoding_format": "float", "dimensions": 7}]
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://moves/v1")
    assert memory_service._ask_size(("m", None, "http://moves/v1"), "sk-1") is None
    assert asked[2:] == ["http://moves/v1/embeddings"]
    out = capsys.readouterr().out
    assert "The embedding model did not answer" in out and "sk-1" not in out
