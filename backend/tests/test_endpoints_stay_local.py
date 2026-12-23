"""Whoever chose Local without the fallback reaches no other host, whichever part of the app they use.

The whole app answers real requests with a real session. Only the wires are replaced: every library that can send something
ends in `sent`, which notes the host. The server's default is the cloud and there is a cloud key, so an endpoint that does not
pass on the person's choice is noticed.
"""
import ast
import importlib
import json
import socket
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

import httpx
import mem0.vector_stores.qdrant as mem0_store
import openai
import pytest
import requests
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import create_engine

import database
import llm_router
import memory_rebuild
import memory_service
import models
import rate_limit
import run_migrations
from routers import analyze, voice
from tests.test_ai_contracts import _good_report

BACKEND = Path(__file__).resolve().parent.parent
MODEL, EMBEDDER, SPEECH, CLOUD = "box", "embed", "stt", "cloud.example.com"
TODAY = datetime.utcnow().strftime("%Y-%m-%d")
DECIDE = {"context": "I would earn more and see my family less."}


# ── Every endpoint that uses a model ────────────────────────────────────────

@dataclass(frozen=True)
class Endpoint:
    call: Callable                       # asks it as a browser does; gets the client and what `person` made
    hosts: set                           # who is asked when all is well
    covers: tuple = ()                   # the functions of the app that this tests, see test_no_use_of_a_model_is_left_out
    needs_a_model_now: bool = True       # and so asks again if the choice changes meanwhile
    hosts_if_it_fails: set | None = None  # the same when the model does not work, if that is different
    complete: Callable = lambda answer: True  # whether an answer with status 200 has all it should


def chat(api, made):
    return api.post("/api/chat", json={"question": "How was my running?", "date": TODAY})


def reflected(answer):
    feedback = answer.json()["feedback"]
    return feedback["sentiment"] == "Tired" and len(feedback["energyData"]["micro_actions"]) == 3 and answer.json()["model"]["provider"] == "local"


def decided(answer):
    """All three rounds: the paths and factors, each path against each factor, and the summary."""
    analysis = json.loads(answer.json()["analysis_result"])
    weighed = [factor for path in analysis["paths"] for factor in path["factors"]]
    return (len(analysis["paths"]) == 2 and len(weighed) == 4 and all(factor["positive_impact"] and factor["negative_impact"] for factor in weighed)
            and analysis["summary"] and analysis["recommendation"] and len(analysis["blindspots"]) == 2)


def rebuilt(answer):
    status = memory_rebuild.status(next(iter(memory_rebuild._rebuilds)))
    return (status["state"], status["done"], status["failed_entries"]) == ("done", 1, 0)


ENDPOINTS = {
    "reflection": Endpoint(lambda api, made: api.post("/api/analyze", json={"date": TODAY}), {MODEL, EMBEDDER},
                           ("routers/analyze.py analyze_entry",), hosts_if_it_fails={MODEL}, complete=reflected),
    "prompts": Endpoint(lambda api, made: api.get("/api/analyze/intentions"), {MODEL}, ("routers/analyze.py get_intentions",),
                        complete=lambda answer: "error" not in answer.json() and answer.json()["intentions"] == ["Some words"] * 2),
    "chat": Endpoint(chat, {MODEL, EMBEDDER}, ("routers/chat.py chat_with_diary",),
                     complete=lambda answer: answer.text.split("\n", 1)[1] == "Some words"),
    "decision": Endpoint(lambda api, made: api.post(f"/api/decisions/{made.decision}/simulate", json=DECIDE), {MODEL, EMBEDDER},
                         ("routers/decisions.py run_agent_simulation",), complete=decided),
    "weekly review": Endpoint(lambda api, made: api.get("/api/insights/weekly-review?refresh=true"), {MODEL}, ("routers/insights.py get_weekly_review",),
                              complete=lambda answer: answer.json()["review"]["narrative"] == "Some words" and answer.json()["cached"] is False),
    "reset": Endpoint(lambda api, made: api.post("/api/calm/sessions", json={"source": "entry", "date": TODAY}), {MODEL, EMBEDDER},
                      ("routers/calm.py create_calm_session", "routers/calm.py _safe_memories"),
                      complete=lambda answer: answer.json()["session"]["personalized"] is True and answer.json()["session"]["loopThought"] == "Some words"),
    "rebuild of the memory": Endpoint(lambda api, made: api.post("/api/memory/rebuild"), {MODEL, EMBEDDER}, ("routers/memory.py rebuild_memory",),
                                      complete=rebuilt),
    "connection test": Endpoint(lambda api, made: api.post("/api/ai/test", json={}), {MODEL}, needs_a_model_now=False,
                                complete=lambda answer: answer.json()["ok"] is True and answer.json()["json_schema"] is not None),
    "voice": Endpoint(lambda api, made: api.post("/api/voice/transcribe", files={"audio": ("a.webm", b"x" * 2000, "audio/webm")}), {SPEECH},
                      needs_a_model_now=False, complete=lambda answer: answer.json() == {"text": "Some words"}),
}

# These take a router or make one for the scripts in evals/ and scratch/. Every endpoint passes them its own.
WITH_A_ROUTER_FROM_THE_ENDPOINT = {
    "routers/analyze.py perform_ai_analysis", "routers/calm.py build_reset_plan", "skills/decision_agent.py run_decision_agent",
    "skills/decision_agent.py _ask",
}
ENTRANCES = {"get_router", "LLMRouter", "search_memories", "ingest_diary_entry", "store_entry", "open_memory", "get_memory", "start_rebuild"}
THEMSELVES = {"llm_router.py", "memory_service.py", "memory_rebuild.py"}


def uses():
    """Every function of the app that names one of the entrances, with the calls it makes to them."""
    found = {}
    for path in BACKEND.rglob("*.py"):
        name = path.relative_to(BACKEND).as_posix()
        if name.split("/")[0] in (".venv", "tests", "evals", "scratch", "alembic") or name in THEMSELVES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        inside = {id(node): function.name for function in functions for node in ast.walk(function)}
        for node in ast.walk(tree):
            used = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None
            if used in ENTRANCES:
                found.setdefault(f"{name} {inside.get(id(node), 'at the top')}", []).append(used)
    return found


def test_no_use_of_a_model_is_left_out():
    """If this fails, something new sends diary text: add its endpoint to ENDPOINTS."""
    covered = {function for endpoint in ENDPOINTS.values() for function in endpoint.covers}
    assert set(uses()) - WITH_A_ROUTER_FROM_THE_ENDPOINT == covered


def test_only_the_known_files_make_their_own_clients():
    """A client made anywhere else would not be noticed above, and could follow a redirect or try again after a change of mind."""
    makers = {path.relative_to(BACKEND).as_posix() for path in BACKEND.rglob("*.py")
              if path.relative_to(BACKEND).parts[0] not in (".venv", "tests", "evals", "scratch")
              and any(isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] in
                      ("OpenAI", "AsyncOpenAI", "ChatOpenAI", "Client", "AsyncClient", "DefaultHttpxClient", "from_config", "QdrantClient")
                      for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))))}
    assert makers == {"http_clients.py", "llm_router.py", "memory_service.py", "routers/voice.py"}


# ── The servers ─────────────────────────────────────────────────────────────

def example(schema, definitions):
    """Some value that fits a JSON schema."""
    if "$ref" in schema:
        return example(definitions[schema["$ref"].rpartition("/")[2]], definitions)
    if "enum" in schema or "const" in schema:
        return schema.get("const", schema.get("enum", [None])[0])
    if "anyOf" in schema:
        return example(schema["anyOf"][0], definitions)
    kind = schema.get("type")
    if kind == "object":
        return {name: example(part, definitions) for name, part in schema.get("properties", {}).items()}
    if kind == "array":
        return [example(schema["items"], definitions)] * 2
    return {"integer": 5, "number": 0.5, "boolean": False}.get(kind, "Some words")


def reply(request):
    """What a model, an embedder or a speech server answers when it works."""
    if request.url.path.endswith("/audio/transcriptions"):
        return httpx.Response(200, json={"text": "Some words"})
    if request.url.path.endswith("/models"):
        return httpx.Response(200, json={"object": "list", "data": []})
    body = json.loads(request.content)
    if request.url.path.endswith("/embeddings"):
        texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
        return httpx.Response(200, json={"object": "list", "model": "m", "data": [
            {"object": "embedding", "index": number, "embedding": [0.1, 0.2, 0.3]} for number in range(len(texts))]})
    if body.get("stream"):
        chunk = {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m", "choices": [{"index": 0, "delta": {"content": "Some words"}}]}
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
    wanted = (body.get("response_format") or {}).get("json_schema")
    if wanted and wanted["name"] == "FeedbackReportSchema":
        content = _good_report().model_dump_json()
    elif wanted:
        content = json.dumps(example(wanted["schema"], wanted["schema"].get("$defs", {})))
    else:
        content = '{"memory": [{"text": "They run"}]}'
    choice = {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}
    return httpx.Response(200, json={"id": "1", "object": "chat.completion", "created": 0, "model": "m", "choices": [choice]})


def broken(request):
    return httpx.Response(500, json={"error": {"message": "out of memory"}})


@pytest.fixture()
def sent(monkeypatch, no_network):
    """Every request, whichever library sends it. `model` is what the local model does."""
    this = SimpleNamespace(hosts=[], model=reply)

    def answer(request):
        this.hosts.append(request.url.host)
        request.read()
        return this.model(request) if request.url.host == MODEL else reply(request)

    async def answer_async(transport, request):
        this.hosts.append(request.url.host)
        await request.aread()
        return reply(request)

    def refuse(adapter, request, **options):
        this.hosts.append(httpx.URL(request.url).host)
        raise requests.ConnectionError("no network in tests", request=request)

    connect = socket.socket.connect

    def connect_here(connection, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            this.hosts.append(address[0])
        return connect(connection, address)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda transport, request: answer(request))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", answer_async)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", refuse)
    monkeypatch.setattr(socket.socket, "connect", connect_here)
    monkeypatch.setattr(openai._base_client.SyncAPIClient, "_sleep_for_retry", lambda self, **options: None)
    return this


# ── The app ─────────────────────────────────────────────────────────────────

@pytest.fixture()
def app(tmp_path, monkeypatch, sent):
    for name in ("OWNER_EMAIL", "LOCAL_LLM_API_KEY", "EMBEDDING_API_KEY", "EMBEDDING_MODEL", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        "OPENAI_API_KEY": "sk-cloud", "OPENAI_BASE_URL": f"https://{CLOUD}/v1", "USE_LOCAL_LLM": "false", "LOCAL_LLM_FALLBACK": "true",
        "LOCAL_LLM_BASE_URL": f"http://{MODEL}:8080/v1", "LOCAL_LLM_MODEL": "slm", "QDRANT_HOST": "qdrant",
        "EMBEDDING_BASE_URL": f"http://{EMBEDDER}:8081/v1", "EMBEDDING_DIMS": "3",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(voice, "STT_BASE_URL", f"http://{SPEECH}:8000/v1")
    monkeypatch.setattr(voice, "_stt_client", None)
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_DISABLED", True)

    engine = create_engine(f"sqlite:///{(tmp_path / 'diary.db').as_posix()}", connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(engine)
    monkeypatch.setitem(database.SessionLocal.kw, "bind", engine)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(run_migrations, "migrate_on_startup", lambda: None)
    monkeypatch.setattr(run_migrations, "ensure_schema_or_exit", lambda *args, **options: None)

    store = QdrantClient(":memory:")
    monkeypatch.setattr(store, "close", lambda: None)
    for module in (memory_service, mem0_store):
        monkeypatch.setattr(module, "QdrantClient", lambda **options: store)

    # What the app does after its answer happens before the test looks.
    class AtOnce:
        def __init__(self, target, args=(), daemon=None):
            self.start = lambda: target(*args)

    monkeypatch.setattr(analyze, "threading", SimpleNamespace(Thread=AtOnce))
    monkeypatch.setattr(memory_rebuild, "_in_background", lambda work: work())
    monkeypatch.setattr(memory_rebuild, "_rebuilds", {})
    monkeypatch.setattr(memory_service, "_people", {})
    llm_router.reset_caches()
    memory_service.reset_clients()
    monkeypatch.delitem(sys.modules, "main", raising=False)
    yield importlib.import_module("main").app
    llm_router.reset_caches()
    memory_service.reset_clients()
    sys.modules.pop("main", None)
    engine.dispose()


@pytest.fixture()
def person(app, sent):
    """Somebody who is signed in, has written on two days and has a decision to make. Returns the client and what they have."""
    api = TestClient(app)
    user_id = api.post("/api/auth/register", json={"email": "me@x.io", "password": "secret1", "name": "Me"}).json()["userId"]
    yesterday = datetime.utcnow() - timedelta(days=1)
    with database.SessionLocal() as db:
        # The first one has a reflection already, so that a rebuild has something to read.
        earlier = models.JournalEntry(user_id=user_id, entry_day=yesterday.strftime("%Y-%m-%d"), date=yesterday, content="<p>I went for a long run.</p>")
        today = models.JournalEntry(user_id=user_id, entry_day=TODAY, date=datetime.utcnow(), content="<p>I thought about the new job again.</p>")
        decision = models.Decision(user_id=user_id, topic="Whether to take the new job")
        db.add_all([earlier, today, decision])
        db.flush()
        db.add(models.FeedbackReport(journal_entry_id=earlier.id, mood_score=6))
        db.commit()
        made = SimpleNamespace(decision=decision.id)

    def choose(**preferences):
        assert api.patch("/api/users/me/preferences", json={"set": preferences}).status_code == 200

    sent.hosts.clear()
    return SimpleNamespace(api=api, made=made, choose=choose)


def leaves(person):
    return {flow["host"] for flow in person.api.get("/api/ai/egress").json()["flows"] if flow["leaves"]}


@pytest.mark.parametrize("name", ENDPOINTS)
@pytest.mark.parametrize("model", [reply, broken])
def test_local_without_the_fallback_reaches_local_hosts_only(person, sent, name, model, capsys):
    person.choose(ai_mode="local", local_llm_fallback=False)
    sent.model = model
    endpoint = ENDPOINTS[name]
    answer = endpoint.call(person.api, person.made)
    if model is reply:  # otherwise nothing shows that all requests of the endpoint were made
        assert answer.status_code in (200, 202) and endpoint.complete(answer), answer.text
    assert set(sent.hosts) == (endpoint.hosts if model is reply else endpoint.hosts_if_it_fails or endpoint.hosts), (answer.text, sent.hosts)
    assert leaves(person) == set()


@pytest.mark.parametrize("name", [name for name, endpoint in ENDPOINTS.items() if endpoint.needs_a_model_now])
def test_turning_the_fallback_off_reaches_a_request_that_is_running(person, sent, name, capsys):
    person.choose(ai_mode="local", local_llm_fallback=True)
    turned_off = []

    def slow_and_broken(request):
        if not turned_off:
            turned_off.append(True)
            person.choose(local_llm_fallback=False)
        return broken(request)

    sent.model = slow_and_broken
    _call(ENDPOINTS[name], person)
    assert turned_off and set(sent.hosts) == (ENDPOINTS[name].hosts_if_it_fails or ENDPOINTS[name].hosts), sent.hosts


@pytest.mark.parametrize("name", [name for name, endpoint in ENDPOINTS.items() if endpoint.needs_a_model_now and name != "rebuild of the memory"])
def test_the_cloud_would_be_noticed(person, sent, name, capsys):
    """The same with the fallback on: the cloud is reached, and the list says so."""
    person.choose(ai_mode="local", local_llm_fallback=True)
    sent.model = broken
    _call(ENDPOINTS[name], person)
    assert set(sent.hosts) == ENDPOINTS[name].hosts | {CLOUD} and leaves(person) == {CLOUD}


def _call(endpoint, person):
    return endpoint.call(person.api, person.made).text


NO_MODEL = "No AI model is set up on this server. The owner can choose one under Settings, Server."


@pytest.mark.parametrize("name, status, where", [
    ("reflection", 503, "detail"), ("decision", 503, "detail"), ("weekly review", 503, "detail"), ("reset", 200, "notice"), ("chat", 200, None),
])
def test_without_a_model_the_person_reads_what_helps(person, sent, monkeypatch, capsys, name, status, where):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("OPENAI_BASE_URL", "")
    answer = ENDPOINTS[name].call(person.api, person.made)
    said = answer.json()[where] if where else answer.text.split("\n", 1)[1]
    assert (answer.status_code, said) == (status, NO_MODEL) and set(sent.hosts) <= {EMBEDDER}


@pytest.mark.parametrize("name, status, where, said", [
    ("reflection", 503, "detail", "The AI model is not available right now. Your entry is saved; try again in a moment."),
    ("decision", 503, "detail", "The AI model is not available right now. Try again in a moment."),
    ("reset", 200, "notice", None),
])
def test_a_model_that_is_down_is_worth_another_try(person, sent, capsys, name, status, where, said):
    person.choose(ai_mode="local", local_llm_fallback=False)
    sent.model = broken
    answer = ENDPOINTS[name].call(person.api, person.made)
    assert (answer.status_code, answer.json()[where]) == (status, said)
