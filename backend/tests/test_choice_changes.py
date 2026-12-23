"""A choice counts from the moment it is made, also for a request that is already waiting.

The real OpenAI client sends the requests into a transport that answers from a function. That function also changes the
person's choice or the server's settings, as somebody else's click does while a model takes its time.
"""
import json
from types import SimpleNamespace

import httpx
import openai
import pytest
from pydantic import BaseModel
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import http_clients
import llm_router as lr
import memory_service
import models
import server_settings
from preferences_store import reader

ME = "user-1"
ASK = [{"role": "user", "content": "my diary"}]
LOCAL, CLOUD, OTHER_CLOUD, EMBEDDER = "box", "cloud.example.com", "other.example.com", "embed"


class Verdict(BaseModel):
    score: int


KINDS = {
    "structured": lambda router: router.structured(Verdict, ASK).parsed.score,
    "text": lambda router: router.text(ASK)[0],
    "stream": lambda router: "".join(router.stream(ASK)),
}


def completion(content='{"score": 7}'):
    choice = {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}
    return {"id": "1", "object": "chat.completion", "created": 0, "model": "m", "choices": [choice]}


def ok(request, content='{"score": 7}'):
    if not json.loads(request.content).get("stream"):
        return httpx.Response(200, json=completion(content))
    pieces = [{"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m", "choices": [{"index": 0, "delta": {"content": piece}}]}
              for piece in (content[:4], content[4:])]
    return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                          text="".join(f"data: {json.dumps(piece)}\n\n" for piece in pieces) + "data: [DONE]\n\n")


def failing(request=None, message="overloaded"):
    return httpx.Response(500, json={"error": {"message": message}})


@pytest.fixture()
def world(monkeypatch):
    """One person, the server's settings, and the servers. `answers` maps a host to what it does when it is asked."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    for name in ("USE_LOCAL_LLM", "LOCAL_LLM_FALLBACK", "LOCAL_LLM_API_KEY", "EMBEDDING_MODEL", "EMBEDDING_API_KEY", "EMBEDDING_DIMS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", f"http://{LOCAL}:8080/v1")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "slm")
    monkeypatch.setenv("OPENAI_BASE_URL", f"https://{CLOUD}/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-cloud")
    monkeypatch.setenv("EMBEDDING_BASE_URL", f"http://{EMBEDDER}:8081/v1")

    this = SimpleNamespace(asked=[], answers={LOCAL: failing, CLOUD: ok, OTHER_CLOUD: ok}, session=Session)

    def answer(request):
        this.asked.append((request.url.host, request.headers.get("authorization")))
        return this.answers[request.url.host](request)

    real = http_clients.DefaultHttpxClient
    monkeypatch.setattr(http_clients, "DefaultHttpxClient", lambda **options: real(transport=httpx.MockTransport(answer), **options))
    monkeypatch.setattr(openai._base_client.SyncAPIClient, "_sleep_for_retry", lambda self, **options: None)

    def choose(**preferences):
        with Session() as db:
            person = db.get(models.User, ME)
            person.preferences = {**(person.preferences or {}), **preferences}
            db.commit()

    def save(**settings):
        with Session() as db:
            server_settings.update(db, set_=settings, unset=[], secrets={}, user_id=ME)
        lr.reset_caches()
        memory_service.reset_clients()

    def leave():
        with Session() as db:
            db.delete(db.get(models.User, ME))
            db.commit()

    def router(unless_paused=False):
        with Session() as db:
            return lr.get_router(db.get(models.User, ME).preferences, reader(db, ME, unless_paused))

    this.choose, this.save, this.leave, this.router = choose, save, leave, router
    this.hosts = lambda: [host for host, _ in this.asked]
    with Session() as db:
        db.add(models.User(id=ME, email="me@x.io", password="x", preferences={"ai_mode": "local", "local_llm_fallback": True}))
        db.commit()
    lr.reset_caches()
    memory_service.reset_clients()
    yield this
    lr.reset_caches()
    memory_service.reset_clients()
    engine.dispose()


def once(change, then=failing):
    """What a server does that is slow enough for `change` to happen meanwhile."""
    done = []

    def answer(request):
        if not done:
            done.append(True)
            change()
        return then(request)
    return answer


@pytest.fixture(params=KINDS)
def ask(request):
    return KINDS[request.param]


# ── The fallback ────────────────────────────────────────────────────────────

def test_the_fallback_is_used_while_it_is_allowed(world, ask):
    assert "7" in str(ask(world.router()))
    assert world.hosts() == [LOCAL, LOCAL, CLOUD]


@pytest.mark.parametrize("change", [
    lambda world: world.choose(local_llm_fallback=False),
    lambda world: world.leave(),
    lambda world: world.save(cloud_base_url="https://api.openai.com/v1"),  # there is no key for it
])
def test_a_fallback_that_is_gone_by_then_is_not_used(world, ask, change, capsys):
    world.answers[LOCAL] = once(lambda: change(world))
    with pytest.raises(lr.LLMUnavailable):
        ask(world.router())
    assert set(world.hosts()) == {LOCAL}
    out = capsys.readouterr().out
    assert "the cloud model is not used" in out and "using the cloud model" not in out


def test_the_servers_default_counts_for_who_has_not_chosen(world, ask):
    world.choose(local_llm_fallback=None)
    world.answers[LOCAL] = once(lambda: world.save(local_fallback=False))
    with pytest.raises(lr.LLMUnavailable):
        ask(world.router())
    assert set(world.hosts()) == {LOCAL}


def test_a_choice_that_cannot_be_read_allows_nothing(world, ask, capsys):
    allowed = [True]

    def read():
        if not allowed:
            raise ConnectionError("the database is gone: my diary")
        return {"ai_mode": "local", "local_llm_fallback": True}

    world.answers[LOCAL] = once(allowed.clear)
    with pytest.raises(lr.LLMUnavailable):
        ask(lr.get_router(read(), read))
    assert world.hosts() == [LOCAL]
    assert "my diary" not in capsys.readouterr().out


def test_a_fallback_goes_to_the_provider_in_force_with_its_own_key(world, ask):
    world.answers[LOCAL] = once(lambda: world.save(cloud_base_url=f"https://{OTHER_CLOUD}/v1"))
    ask(world.router())
    assert set(world.asked[1:]) <= {(LOCAL, "Bearer empty"), (OTHER_CLOUD, "Bearer empty")} and world.hosts()[-1] == OTHER_CLOUD


def test_a_fallback_waiting_for_its_own_retry_asks_too(world, ask):
    world.answers[CLOUD] = once(lambda: world.choose(local_llm_fallback=False))
    with pytest.raises(lr.LLMUnavailable):
        ask(world.router())
    assert world.hosts().count(CLOUD) == 1


def test_who_changes_to_the_cloud_meanwhile_gets_it_only_if_the_fallback_was_allowed(world, ask):
    world.answers[LOCAL] = once(lambda: world.choose(ai_mode="cloud"))
    ask(world.router())
    assert world.hosts() == [LOCAL, CLOUD]

    world.asked.clear()
    world.choose(ai_mode="local", local_llm_fallback=False)
    world.answers[LOCAL] = once(lambda: world.choose(ai_mode="cloud"))
    with pytest.raises(lr.LLMUnavailable):
        ask(world.router())
    assert world.hosts() == [LOCAL]


# ── A cloud request that waits for its retry ────────────────────────────────

@pytest.mark.parametrize("change", [
    lambda world: world.choose(ai_mode="local"),
    lambda world: world.choose(ai_mode="local", local_llm_fallback=False),
    lambda world: world.leave(),
    lambda world: world.save(cloud_base_url=f"https://{OTHER_CLOUD}/v1"),
])
def test_a_retry_asks_again(world, ask, change):
    world.choose(ai_mode="cloud", local_llm_fallback=False)
    world.answers[CLOUD] = once(lambda: change(world))
    with pytest.raises(lr.LLMUnavailable):
        ask(world.router())
    assert world.hosts() == [CLOUD]


def test_a_refusal_is_final(world, ask):
    """The OpenAI library would wait and try once more, and the choice could have changed back by then."""
    answers = [{}, {"ai_mode": "local", "local_llm_fallback": False}, {}]
    with pytest.raises(lr.LLMUnavailable):
        ask(lr.get_router({}, lambda: answers.pop(0)))  # asked for the route, and before the request
    assert world.hosts() == [] and len(answers) == 1


def test_a_retry_goes_on_when_nothing_changed(world, ask):
    world.choose(ai_mode="cloud")
    replies = [failing, ok]
    world.answers[CLOUD] = lambda request: replies.pop(0)(request)
    ask(world.router())
    assert world.hosts() == [CLOUD, CLOUD]


@pytest.mark.parametrize("unless_paused, requests", [(True, 1), (False, 2)])
def test_a_pause_stops_what_it_is_meant_for(world, ask, unless_paused, requests):
    """Pausing is about the reflection and the reset. Chat, reviews and decisions go on."""
    world.choose(ai_mode="cloud")
    world.answers[CLOUD] = once(lambda: world.choose(pause_ai=True))
    with pytest.raises(lr.LLMUnavailable):
        ask(world.router(unless_paused))
    assert world.hosts() == [CLOUD] * requests


@pytest.mark.parametrize("first", [
    lambda request: ok(request, "no JSON at all"),                                     # the correction that follows
    lambda request: httpx.Response(400, json={"error": {"message": "json_schema is not supported"}}),  # the same in another format
])
def test_the_second_request_of_one_answer_asks_too(world, first):
    world.choose(ai_mode="cloud")
    world.answers[CLOUD] = once(lambda: world.choose(ai_mode="local", local_llm_fallback=False), first)
    with pytest.raises(lr.LLMUnavailable):
        KINDS["structured"](world.router())
    assert world.hosts() == [CLOUD]


# ── Before the first request and between several ────────────────────────────

def test_the_first_request_goes_by_the_choice_of_that_moment(world, ask):
    """Chat first searches the memory, which can take a while."""
    world.answers[LOCAL] = ok
    world.choose(ai_mode="cloud")
    router = world.router()
    world.choose(ai_mode="local", local_llm_fallback=False)
    ask(router)
    assert world.hosts() == [LOCAL]


def test_each_of_several_calls_asks(world):
    """A decision makes one call after the other with the same router."""
    world.answers[LOCAL] = ok
    world.choose(ai_mode="cloud")
    router = world.router()
    for mode in ("cloud", "local", "cloud"):
        world.choose(ai_mode=mode)
        KINDS["structured"](router)
    assert world.hosts() == [CLOUD, LOCAL, CLOUD]


def test_nothing_is_sent_for_an_account_that_is_gone(world, ask):
    router = world.router()
    world.leave()
    with pytest.raises(lr.LLMUnavailable):
        ask(router)
    assert world.hosts() == []


# ── While an answer streams ─────────────────────────────────────────────────

def test_an_answer_that_has_begun_is_finished_without_another_request(world):
    world.choose(ai_mode="cloud")
    stream = world.router().stream(ASK)
    begun = next(stream)
    world.choose(ai_mode="local", local_llm_fallback=False)
    assert begun + "".join(stream) == '{"score": 7}' and world.hosts() == [CLOUD]


# ── The long-term memory ────────────────────────────────────────────────────

@pytest.fixture()
def mem0(world, monkeypatch):
    """mem0's real clients for the model and the embedder, without its store."""
    from mem0.configs.embeddings.base import BaseEmbedderConfig
    from mem0.embeddings.openai import OpenAIEmbedding
    from mem0.llms.openai import OpenAILLM

    class Memory:
        def __init__(self, config):
            self.llm = OpenAILLM(config["llm"]["config"])
            self.embedding_model = OpenAIEmbedding(BaseEmbedderConfig(**config["embedder"]["config"]))

        def add(self, messages, **options):
            self.llm.generate_response(messages)
            self.embedding_model.embed("a fact")
            return {}

        def search(self, query, **options):
            self.embedding_model.embed(query)
            return {}

    monkeypatch.setattr(memory_service.Memory, "from_config", Memory)
    monkeypatch.setattr(memory_service, "_ask_size", lambda *asked: 1)
    store = QdrantClient(":memory:")
    monkeypatch.setattr(memory_service, "QdrantClient", lambda **options: store)
    world.answers[EMBEDDER] = lambda request: httpx.Response(200, json={"object": "list", "model": "m", "data": [{"object": "embedding", "index": 0, "embedding": [0.1]}]})
    world.choose(ai_mode="cloud")
    with world.session() as db:
        now = reader(db, ME, unless_paused=True)
    world.store = lambda: memory_service.ingest_diary_entry(ME, "my diary", "2026-12-20", {}, now)
    return world


def test_an_entry_is_read_for_facts_and_indexed(mem0):
    assert mem0.store() is True and mem0.hosts() == [CLOUD, EMBEDDER]


@pytest.mark.parametrize("change", [
    lambda world: world.choose(ai_mode="local"),
    lambda world: world.choose(pause_ai=True),
    lambda world: world.leave(),
    lambda world: world.save(cloud_base_url=f"https://{OTHER_CLOUD}/v1"),
])
def test_reading_an_entry_for_facts_asks_before_a_retry(mem0, change, capsys):
    mem0.answers[CLOUD] = once(lambda: change(mem0))
    assert mem0.store() is False
    assert mem0.hosts() == [CLOUD]


def test_facts_are_still_indexed_when_the_model_changed_meanwhile(mem0):
    """The index is the server's, whichever model a person chose."""
    mem0.answers[CLOUD] = once(lambda: mem0.choose(ai_mode="local"), ok)
    assert mem0.store() is True and mem0.hosts() == [CLOUD, EMBEDDER]


def test_a_search_for_an_account_that_is_gone_is_not_tried_again(mem0, capsys):
    mem0.answers[EMBEDDER] = once(mem0.leave)
    with mem0.session() as db:
        now = reader(db, ME)
    assert memory_service.search_memories(ME, "my question", preferences={}, preferences_now=now) == "" and mem0.hosts() == [EMBEDDER]


@pytest.mark.parametrize("use", [lambda world: world.store(), lambda world: memory_service.search_memories(ME, "my question", preferences={})])
def test_a_former_embedder_gets_no_retry(mem0, use, capsys):
    mem0.answers[EMBEDDER] = once(lambda: mem0.save(embedding_base_url=f"https://{OTHER_CLOUD}/v1"))
    use(mem0)
    assert mem0.hosts().count(EMBEDDER) == 1 and OTHER_CLOUD not in mem0.hosts()
