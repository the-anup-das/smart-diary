"""What goes to the own network goes there directly. A proxy named in the environment, as on many machines at work, would see it."""
import json
from types import SimpleNamespace

import httpcore
import httpx
import openai
import pytest
import qdrant_client

import http_clients
import llm_router
import memory_service
import mem0.vector_stores.qdrant as mem0_store
from routers import voice

ASK = [{"role": "user", "content": "my diary"}]


def answer(request):
    path, body = request.url.path, json.loads(request.content or b"{}") if "json" in request.headers.get("content-type", "") else {}
    if path.endswith("/embeddings"):
        return {"object": "list", "model": "m", "data": [{"object": "embedding", "index": i, "embedding": [0.1, 0.1, 0.1]} for i in range(len(body["input"]))]}
    if path.endswith("/chat/completions"):
        message = {"role": "assistant", "content": '{"memory": [{"text": "They run"}]}'}
        return {"id": "1", "object": "chat.completion", "created": 0, "model": "m", "choices": [{"index": 0, "finish_reason": "stop", "message": message}]}
    if path.endswith("/exists"):
        return {"result": {"exists": True}, "status": "ok", "time": 0}
    if path.endswith("/points/count"):
        return {"result": {"count": 3}, "status": "ok", "time": 0}
    if path.endswith("/models"):
        return {"object": "list", "data": []}
    if path.endswith("/transcriptions"):
        return {"text": "words"}
    if path.endswith("/collections"):
        result = {"collections": []}
    elif path.endswith(("/query", "/scroll")):
        result = {"points": []}
    elif "/points" in path or path.endswith("/index"):
        result = {"operation_id": 1, "status": "completed"}
    else:
        result = True  # a collection was made
    return {"result": result, "status": "ok", "time": 0}


@pytest.fixture()
def went(monkeypatch, no_network, no_memory_store):
    """Which hosts were asked, and whether through the proxy, whichever library asked."""
    seen = set()

    def note(transport, request):
        seen.add((request.url.host, isinstance(transport._pool, (httpcore.HTTPProxy, httpcore.AsyncHTTPProxy))))
        return httpx.Response(200, json=answer(request), request=request)

    async def note_async(transport, request):
        return note(transport, request)

    certificates = httpx.create_ssl_context()  # reading them for every client takes long
    monkeypatch.setattr("httpx._transports.default.create_ssl_context", lambda **options: certificates)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", note)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", note_async)
    monkeypatch.setattr(memory_service, "QdrantClient", qdrant_client.QdrantClient)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name.lower(), raising=False)
        monkeypatch.setenv(name, "http://proxy.example.com:3128")
    monkeypatch.setenv("NO_PROXY", "")
    for name in ("OPENAI_BASE_URL", "EMBEDDING_API_KEY", "EMBEDDING_MODEL", "LOCAL_LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EMBEDDING_DIMS", "3")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-1")
    monkeypatch.setattr(voice, "_stt_client", None)
    llm_router.reset_caches()
    memory_service.reset_clients()
    yield seen
    llm_router.reset_caches()
    memory_service.reset_clients()


def use_everything(monkeypatch, address, store):
    """Everything that sends text, recordings or keys, with the hosts it should ask."""
    host = httpx.URL(address).host
    for name in ("LOCAL_LLM_BASE_URL", "EMBEDDING_BASE_URL"):
        monkeypatch.setenv(name, address)
    monkeypatch.setenv("QDRANT_HOST", store)
    monkeypatch.setattr(voice, "STT_BASE_URL", address)
    local = {"ai_mode": "local", "local_llm_fallback": False}
    return {
        "a reflection": (lambda: llm_router.get_router(local).text(ASK), {host}),
        "a connection test": (lambda: llm_router.probe(address, "m", "sk-typed"), {host}),
        "a test of the embedder": (lambda: llm_router.probe_embedder(address, "m", "sk-typed"), {host}),
        "an entry for the memory": (lambda: memory_service.ingest_diary_entry("user-1", "my diary", "2026-12-20", local), {host, store}),
        "a search in the memory": (lambda: memory_service.search_memories("user-1", "my question", preferences=local), {host, store}),
        "the memory's store": (lambda: memory_service.count_memories("user-1"), {store}),
        "a recording": (lambda: voice._client().audio.transcriptions.create(model="m", file=("a.wav", b"voice")), {host}),
    }


@pytest.mark.parametrize("address, store", [
    ("http://box:8080/v1", "qdrant"), ("https://box.lan/v1", "store.local"), ("http://192.168.1.5:8080/v1", "192.168.1.6"),
    ("http://100.100.1.1:8080/v1", "10.0.0.7"), ("http://localhost:8080/v1", "127.0.0.1"),
])
def test_requests_to_the_own_network_go_there_directly(went, monkeypatch, capsys, address, store):
    for what, (send, hosts) in use_everything(monkeypatch, address, store).items():
        went.clear()
        send()
        assert went == {(host, False) for host in hosts}, what


def test_requests_to_the_outside_use_the_proxy_as_before(went, monkeypatch, capsys):
    for what, (send, hosts) in use_everything(monkeypatch, "https://gpu.example.com/v1", "qdrant.example.com").items():
        went.clear()
        send()
        assert went == {(host, True) for host in hosts}, what


@pytest.mark.parametrize("address, proxied", [("http://stt:8000/v1", False), ("https://stt.example.com/v1", True)])
def test_the_question_whether_speech_works_goes_the_same_way(went, monkeypatch, address, proxied):
    import asyncio
    monkeypatch.setattr(voice, "STT_BASE_URL", address)
    assert asyncio.run(voice.voice_status("user-1"))["error_detail"] is None
    assert went == {(httpx.URL(address).host, proxied)}


def test_a_certificate_of_the_own_network_still_counts(monkeypatch, went):
    """Leaving the environment aside altogether would also ignore SSL_CERT_FILE."""
    assert http_clients.client_staying_at("https://box.lan/v1").trust_env is True
