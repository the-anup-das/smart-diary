"""The list of hosts is the truth: whatever the settings are, it names the hosts that requests go to, and no others.

Every combination of a person's preferences, the environment file and the saved settings is tried. Where requests go is not
worked out here: the real router, mem0's real clients and the voice client send them, into a transport that notes the host
and refuses, or sends the request on to another host or to its own encrypted address.
"""
from itertools import chain, product

import httpx
import langsmith.utils
import openai
import pytest
from mem0.configs.embeddings.base import BaseEmbedderConfig
from mem0.embeddings import openai as mem0_embedder
from mem0.llms import openai as mem0_llm
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import egress
import http_clients
import llm_router
import memory_service
import models
import server_settings
from egress import egress_report
from routers import voice

NAS, SAVED, OWN = "http://nas:8080/v1", "http://saved:8080/v1", "http://desk:1234/v1"
RENTED, ROUTER, GATEWAY = "https://gpu.example.com/v1", "https://openrouter.ai/api/v1", "http://gateway:4000/v1"
EMBEDDER, STT = "http://embed-server:8081/v1", "http://stt-server:8000/v1"
TYPING_ERROR, NO_ADDRESS = "http://box:808O/v1", "not a url"
MOVED, MOVED_TOO = "http://moved:8080/v1", "http://moved-too:8080/v1"  # these answer with another host
ENCRYPTS = "http://encrypts:8080/v1"  # and this one with https on its own name
SPACE = "http://spaced:8080/v 1"  # the HTTP library would send to it

LEAVES = {
    "api.openai.com": True, "openrouter.ai": True, "gpu.example.com": True, "gateway:4000": False, "llm-server:8080": False, "nas:8080": False,
    "saved:8080": False, "embed-server:8081": False,
    "moved:8080": False, "moved-too:8080": False, "encrypts:8080": False, "stt-server:8000": False,
}
QUESTION = [{"role": "user", "content": "x"}]

PEOPLE = [
    {"ai_mode": mode, "local_llm_base_url": address, "local_llm_model": model, "local_llm_fallback": fallback}
    for mode, (address, model), fallback in product(
        (None, "cloud", "local"), ((None, None), (OWN, None), (NO_ADDRESS, None), (None, "own-model")), (None, True, False))
]
CLOUDS = [(None, None), (None, "sk-1"), (ROUTER, "sk-1"), (GATEWAY, None), (TYPING_ERROR, "sk-1"), (MOVED_TOO, "sk-1")]  # address, key
EMBEDDERS = [(None, None), (None, "sk-2"), (EMBEDDER, None), (SPACE, None), (MOVED, None), (ENCRYPTS, None)]  # address, key of its own
LOCAL_MODELS = [(None, None), ("env-model", None), (None, "saved-model")]  # in the environment, saved


@pytest.fixture()
def save():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    with sessionmaker(bind=engine, autoflush=False, autocommit=False)() as session:
        def _save(settings):
            unset = [key for key in server_settings.PUBLIC_KEYS if key not in settings]
            server_settings.update(session, set_=settings, unset=unset, secrets={}, user_id="1")
        yield _save
    engine.dispose()


@pytest.fixture()
def environment(monkeypatch):
    for name in ("LOCAL_LLM_API_KEY", "LOCAL_LLM_FALLBACK", "LOCAL_LLM_TIMEOUT", "OPENAI_TIMEOUT", "OPENROUTER_API_KEY",
                 "EMBEDDING_MODEL", "EMBEDDING_DIMS", "QDRANT_HOST", "SMTP_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(egress.telemetry, "MEM0_TELEMETRY", False)
    monkeypatch.setattr(langsmith.utils, "tracing_is_enabled", lambda: False)
    monkeypatch.setattr(egress.database, "engine", create_engine("postgresql://u:p@db/diary"))

    def set_(**variables):
        for name, value in variables.items():
            monkeypatch.setenv(name, value or "")
    return set_


@pytest.fixture()
def sent(monkeypatch):
    """The hosts that get a request, in order, when each of them refuses: for a reflection, for facts and for an embedding."""
    contacted, known = {}, {}

    def answer(request):
        contacted.setdefault(request.url.host, request.url.netloc.decode())  # a name counts once, whichever port it sends on to
        if request.url.host.startswith("moved"):
            return httpx.Response(307, headers={"Location": "https://elsewhere.example.com/v1"})
        if request.url.host == "encrypts" and request.url.scheme == "http":
            return httpx.Response(308, headers={"Location": f"https://encrypts{request.url.path}"})
        return httpx.Response(400, json={"error": {"message": "no"}})

    transport, real = httpx.MockTransport(answer), http_clients.DefaultHttpxClient
    monkeypatch.setattr(http_clients, "DefaultHttpxClient", lambda **options: real(transport=transport, **options))
    monkeypatch.setattr(openai._base_client.SyncAPIClient, "_sleep_for_retry", lambda self, **options: None)
    certificates = httpx.create_ssl_context()  # reading them for every client would take minutes
    monkeypatch.setattr("httpx._transports.default.create_ssl_context", lambda **options: certificates)
    llm_router.reset_caches()

    class Memory:
        """mem0 without its store. Storing an entry only asks for the facts here, because searching shows where embeddings go."""

        def __init__(self, config):
            self.llm = mem0_llm.OpenAILLM(config["llm"]["config"])
            self.embedding_model = mem0_embedder.OpenAIEmbedding(BaseEmbedderConfig(**config["embedder"]["config"]))

        def add(self, messages, **options):
            self.llm.generate_response(messages)

        def search(self, query, **options):
            self.embedding_model.embed(query)

    monkeypatch.setattr(memory_service.Memory, "from_config", Memory)
    monkeypatch.setattr(memory_service, "_ask_size", lambda *asked: 1)
    store = QdrantClient(":memory:")
    monkeypatch.setattr(memory_service, "QdrantClient", lambda **options: store)

    def hosts(send):
        contacted.clear()
        try:
            send()
        except (llm_router.LLMUnavailable, openai.OpenAIError):
            pass
        return tuple(contacted.values())

    def _sent(person):
        route = llm_router.resolve_route(person)
        decides = route, llm_router.cloud_route(), server_settings.current().embedder_endpoint()
        if decides not in known:
            known[decides] = (hosts(lambda: llm_router.LLMRouter(route).text(QUESTION)),
                              hosts(lambda: memory_service.ingest_diary_entry("1", "x", "2026-12-20", person)),
                              hosts(lambda: memory_service.search_memories("1", "x", preferences=person)))
        return known[decides]

    _sent.recording = lambda: hosts(lambda: voice._client().audio.transcriptions.create(model="m", file=("a.wav", b"x")))
    yield _sent
    llm_router.reset_caches()
    memory_service.reset_clients()


def check(person, sent, case):
    reflection, facts, embedding = sent(person)
    report = egress_report(person, STT)
    case = (person, case, sent(person), report)

    expected = {id_: (hosts[0], LEAVES[hosts[0]]) for id_, hosts in (
        ("reflection", reflection[:1]), ("fallback", reflection[1:]), ("memory_facts", facts), ("memory_embeddings", embedding)) if hosts}
    if llm_router.wants_local(person) and not llm_router.valid_http_url(server_settings.current().local_base_url):
        if reflection:  # the first one was the fallback
            expected["fallback"] = expected.pop("reflection")
        expected["reflection"] = ("an unusable address", False)
    expected["voice"] = ("stt-server:8000", False)

    assert {flow["id"]: (flow["host"], flow["leaves"]) for flow in report["flows"]} == expected, case
    assert len(report["flows"]) == len(expected), case
    assert report["all_local"] is not any(leaves for _, leaves in expected.values()), case


def test_the_report_names_the_hosts_that_requests_go_to(save, environment, sent, capsys):
    kinds, seen = set(), set()
    addresses = None, NAS, RENTED, TYPING_ERROR, SPACE, MOVED, ENCRYPTS
    # Who chose which local model decides about the fallback, not about the embedder: that is tried with two of them only.
    for env_address, saved_address, (env_model, saved_model), cloud, embedder, local_by_default in chain(
        product(addresses, (None, SAVED), LOCAL_MODELS, CLOUDS, EMBEDDERS[:1] + EMBEDDERS[2:3], (False, True)),
        product(addresses, (None,), LOCAL_MODELS[:1], CLOUDS, EMBEDDERS, (False, True)),
    ):
        environment(LOCAL_LLM_BASE_URL=env_address, LOCAL_LLM_MODEL=env_model, OPENAI_BASE_URL=cloud[0], OPENAI_API_KEY=cloud[1],
                    EMBEDDING_BASE_URL=embedder[0], EMBEDDING_API_KEY=embedder[1], USE_LOCAL_LLM="true" if local_by_default else None)
        save({key: value for key, value in (("local_base_url", saved_address), ("local_model", saved_model)) if value})
        in_force = server_settings.current(), server_settings.has_chosen_local_address(), server_settings.has_chosen_local_model()
        if in_force in seen:  # nothing else about the server decides where requests go
            continue
        seen.add(in_force)
        for person in PEOPLE:
            if local_by_default and person["ai_mode"]:  # the server's default is for those who have not chosen
                continue
            check(person, sent, (in_force, cloud))
            kinds.add(tuple(map(len, sent(person))))
    # What the combinations covered: one host for everything, a fallback, nothing at all, no memory, and only a search.
    assert {(1, 1, 1), (2, 1, 1), (0, 0, 0), (1, 0, 0), (0, 0, 1)} <= kinds


@pytest.mark.parametrize("address, hosts", [
    (STT, ("stt-server:8000",)), (MOVED, ("moved:8080",)), (ENCRYPTS, ("encrypts:8080",)), (RENTED, ("gpu.example.com",)),
])
def test_recordings_go_where_the_report_says(environment, sent, monkeypatch, address, hosts):
    monkeypatch.setattr(voice, "STT_BASE_URL", address)
    monkeypatch.setattr(voice, "_stt_client", None)
    assert sent.recording() == hosts
    listed = [(flow["host"], flow["leaves"]) for flow in egress_report({}, address)["flows"] if flow["id"] == "voice"]
    assert listed == [(hosts[0], LEAVES[hosts[0]])]
