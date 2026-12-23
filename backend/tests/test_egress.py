"""Which hosts receive what. The settings page tells people from this where their diary goes, so it must never say too little."""
from types import SimpleNamespace

import langsmith.run_trees
import langsmith.utils
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import egress
import models
import server_settings
from database import get_db
from egress import egress_report, is_private_host
from llm_router import provider_summary
from routers import ai_config, voice
from routers.auth import verify_session

STT = "http://stt-server:8000/v1"
EMBEDDER = "http://embed-server:8081/v1"
LOCAL = {"ai_mode": "local", "local_llm_fallback": False}


@pytest.mark.parametrize("address, key, available", [
    ("", "sk-1", True), ("", "", False), ("https://openrouter.ai/api/v1", "", True),
    ("http://box:808O/v1", "sk-1", False), ("not a url", "sk-1", False), ("http://spa ced/v1", "sk-1", False),
])
def test_the_page_and_the_list_agree_on_whether_there_is_a_cloud_model(monkeypatch, address, key, available):
    monkeypatch.setenv("OPENAI_BASE_URL", address)
    monkeypatch.setenv("OPENAI_API_KEY", key)
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://nas:8080/v1")
    listed = [flow["id"] for flow in egress_report({"ai_mode": "cloud"}, None)["flows"]]
    fallback = provider_summary({"ai_mode": "local", "local_llm_fallback": True})
    assert provider_summary({"ai_mode": "cloud"})["cloud_available"] is available is ("reflection" in listed)
    assert fallback["fallback_to_cloud"] is available
    assert ("fallback" in [flow["id"] for flow in egress_report({"ai_mode": "local", "local_llm_fallback": True}, None)["flows"]]) is available


@pytest.fixture(autouse=True)
def empty_environment(monkeypatch):
    for name in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "USE_LOCAL_LLM", "LOCAL_LLM_BASE_URL", "LOCAL_LLM_FALLBACK", "LOCAL_LLM_MODEL",
                 "EMBEDDING_BASE_URL", "EMBEDDING_API_KEY", "QDRANT_HOST", "SMTP_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(egress.telemetry, "MEM0_TELEMETRY", False)
    monkeypatch.setattr(langsmith.utils, "tracing_is_enabled", lambda: False)
    monkeypatch.setattr(egress.database, "engine", create_engine("postgresql://u:p@db:5432/diary"))


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    session.add(models.User(id="cloud", email="c@x.io", password="x", preferences={"ai_mode": "cloud"}))
    session.add(models.User(id="local", email="l@x.io", password="x", preferences=LOCAL))
    session.commit()
    yield session
    session.close()
    engine.dispose()


def leaving(report):
    return [flow["id"] for flow in report["flows"] if flow["leaves"]]


def flow(report, id_):
    return next(flow for flow in report["flows"] if flow["id"] == id_)


# ── Hosts ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("host, private", [
    ("localhost", True), ("llm-server:8080", True), ("nas.local", True), ("192.168.1.10:8080", True), ("10.0.0.5", True), ("127.0.0.1", True),
    ("api.openai.com", False), ("openrouter.ai", False), ("8.8.8.8", False), ("my-server.example.com", False),
    ("box.lan:1", True), ("box.internal", True), ("box.home.arpa", True), ("NAS.Local.", True), ("169.254.1.1", True),
    ("[::1]:8080", True), ("::1", True), ("[fe80::1]", True), ("fd00::1", True), ("[2606:4700::1111]:443", False),
    ("[::ffff:8.8.8.8]", False), ("[::ffff:10.0.0.5]", True),  # an IPv4 address written as IPv6
    ("100.64.0.1", True), ("100.101.102.103:8080", True), ("100.127.255.255", True), ("100.63.255.255", False), ("100.128.0.1", False),  # Tailscale
    ("notlocal.com", False), ("mylan.com", False), ("8.8.8.8:80", False),
    ("134744072", False), ("0x08080808", False),               # other spellings of 8.8.8.8
    ("api。openai。com", False), ("", False),                    # the HTTP library reads these dots as ordinary ones
])
def test_is_private_host(host, private):
    assert is_private_host(host) is private


# ── The report ──────────────────────────────────────────────────────────────

def test_cloud_mode_reports_what_leaves(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk")
    report = egress_report({"ai_mode": "cloud"}, STT)
    assert report == {"all_local": False, "flows": [
        {"id": "reflection", "label": "Reflections, chat, reviews and decisions", "host": "api.openai.com", "leaves": True, "note": None},
        {"id": "memory_facts", "label": "Building long-term memory", "host": "api.openai.com", "leaves": True, "note": None},
        {"id": "memory_embeddings", "label": "Indexing long-term memory", "host": "api.openai.com", "leaves": True, "note": None},
        {"id": "voice", "label": "Voice recordings", "host": "stt-server:8000", "leaves": False, "note": None},
    ]}


def test_local_mode_with_cloud_embedder_is_not_all_local(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk")
    report = egress_report(LOCAL, None)
    assert report["all_local"] is False and leaving(report) == ["memory_embeddings"]


def test_the_embedder_is_the_cloud_provider_in_use(monkeypatch):  # which may need no key
    monkeypatch.setenv("OPENAI_BASE_URL", "https://openrouter.ai/api/v1")
    assert flow(egress_report(LOCAL, None), "memory_embeddings")["host"] == "openrouter.ai"


def test_fully_local(monkeypatch):
    monkeypatch.setenv("EMBEDDING_BASE_URL", EMBEDDER)
    report = egress_report(LOCAL, STT)
    assert report["all_local"] is True and leaving(report) == []
    assert [f["host"] for f in report["flows"]] == ["llm-server:8080", "llm-server:8080", "embed-server:8081", "stt-server:8000"]


def test_a_local_model_on_a_public_host_leaves(monkeypatch):
    monkeypatch.setenv("EMBEDDING_BASE_URL", EMBEDDER)
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "https://gpu.example.com/v1")
    assert leaving(egress_report(LOCAL, None)) == ["reflection", "memory_facts"]


def test_fallback_is_listed_with_its_note(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk")
    monkeypatch.setenv("EMBEDDING_BASE_URL", EMBEDDER)
    report = egress_report({"ai_mode": "local", "local_llm_fallback": True}, None)
    assert [f["id"] for f in report["flows"]] == ["reflection", "fallback", "memory_facts", "memory_embeddings"]
    assert flow(report, "fallback")["host"] == "api.openai.com" and flow(report, "fallback")["note"] == "Only when your own model fails."
    assert report["all_local"] is False and leaving(report) == ["fallback"]


def test_no_fallback_without_a_cloud_key(monkeypatch):
    monkeypatch.setenv("EMBEDDING_BASE_URL", EMBEDDER)
    report = egress_report({"ai_mode": "local", "local_llm_fallback": True}, None)
    assert report["all_local"] is True and "fallback" not in [f["id"] for f in report["flows"]]


def test_on_a_fresh_install_with_nothing_configured_nothing_leaves():
    """Nothing is sent without a cloud model, and voice is off. The page takes the empty list to mean just that."""
    assert egress_report({}, None) == {"all_local": True, "flows": []}
    assert [f["id"] for f in egress_report({}, STT)["flows"]] == ["voice"]


def test_a_local_model_alone_builds_no_memory():
    """Without an embedder nothing is stored, so the model is not asked for facts either."""
    report = egress_report(LOCAL, None)
    assert report["all_local"] is True and [f["id"] for f in report["flows"]] == ["reflection"]


def test_an_embedder_alone_is_still_searched(monkeypatch):
    """The question is indexed to search the memory, before the missing cloud model is noticed."""
    monkeypatch.setenv("EMBEDDING_BASE_URL", EMBEDDER)
    assert [f["id"] for f in egress_report({"ai_mode": "cloud"}, None)["flows"]] == ["memory_embeddings"]


def test_a_login_in_an_address_is_not_shown(monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://me:secret@box:8080/v1")
    assert "secret" not in str(egress_report(LOCAL, "http://me:secret@stt-server:8000/v1"))


# ── What else can leave ─────────────────────────────────────────────────────

@pytest.fixture()
def last_flow(monkeypatch):
    """The last flow for a person whose AI features are all local, once a test has turned something else on."""
    monkeypatch.setenv("EMBEDDING_BASE_URL", EMBEDDER)
    assert egress_report(LOCAL, STT)["all_local"] is True

    def last():
        report = egress_report(LOCAL, STT)
        assert report["all_local"] is not report["flows"][-1]["leaves"]
        return report["flows"][-1]

    return last


def test_usage_statistics_of_the_memory_library(last_flow, monkeypatch):
    monkeypatch.setattr(egress.telemetry, "MEM0_TELEMETRY", True)
    assert last_flow() == {"id": "memory_usage_data", "label": "Usage statistics of the memory library (mem0)", "host": "us.i.posthog.com",
                           "leaves": True, "note": "Turn it off with MEM0_TELEMETRY=false."}


@pytest.mark.parametrize("host, leaves", [("smtp.example.com", True), ("mailpit", False)])
def test_password_reset_mail(last_flow, monkeypatch, host, leaves):
    monkeypatch.setenv("SMTP_HOST", host)
    assert last_flow() == {"id": "password_reset_mail", "label": "Password reset emails", "host": host, "leaves": leaves,
                           "note": "Your email address and a reset link, only when a reset is requested."}


@pytest.fixture()
def langsmith_settings(monkeypatch):
    """Sets LangSmith's variables. The library remembers what it has read, so that is forgotten before and after."""
    def _set(**variables):
        for name in ("LANGSMITH_ENDPOINT", "LANGCHAIN_ENDPOINT", "LANGSMITH_RUNS_ENDPOINTS", "LANGCHAIN_RUNS_ENDPOINTS"):
            monkeypatch.setenv(name, variables.get(name, ""))
        langsmith.utils.get_env_var.cache_clear()
        langsmith.run_trees._parse_write_replicas_from_env_var.cache_clear()

    yield _set
    monkeypatch.undo()
    langsmith.utils.get_env_var.cache_clear()
    langsmith.run_trees._parse_write_replicas_from_env_var.cache_clear()


def test_traces_of_a_decision(last_flow, monkeypatch, langsmith_settings):
    monkeypatch.setattr(langsmith.utils, "tracing_is_enabled", lambda: True)
    langsmith_settings()
    assert last_flow() == {"id": "decision_traces", "label": "Traces of your decisions (LangSmith)", "host": "api.smith.langchain.com",
                           "leaves": True, "note": "Turn it off with LANGSMITH_TRACING_V2=false."}


EU, OWN = "https://eu.api.smith.langchain.com", "http://langsmith:1984"


@pytest.mark.parametrize("variables, hosts", [
    ({"LANGSMITH_ENDPOINT": EU}, ["eu.api.smith.langchain.com"]),
    ({"LANGSMITH_RUNS_ENDPOINTS": f'[{{"api_url": "{EU}", "api_key": "sk-1"}}, {{"api_url": "{OWN}", "api_key": "sk-2"}}]'},
     ["eu.api.smith.langchain.com", "langsmith:1984"]),
    ({"LANGSMITH_RUNS_ENDPOINTS": f'{{"{OWN}": "sk-1"}}'}, ["langsmith:1984"]),
    ({"LANGCHAIN_ENDPOINT": EU, "LANGCHAIN_RUNS_ENDPOINTS": f'[{{"api_url": "{OWN}", "api_key": "sk-2"}}]'}, ["langsmith:1984"]),
    ({"LANGSMITH_RUNS_ENDPOINTS": f'[{{"api_url": "{EU}", "api_key": "a"}}, {{"api_url": "{EU}/", "api_key": "b"}}]'}, ["eu.api.smith.langchain.com"]),
    ({"LANGSMITH_RUNS_ENDPOINTS": "not json"}, ["api.smith.langchain.com"]),
    ({"LANGSMITH_ENDPOINT": EU, "LANGSMITH_RUNS_ENDPOINTS": f'{{"{OWN}": "sk-1"}}'}, ["eu.api.smith.langchain.com"]),  # refused by LangSmith
])
def test_every_endpoint_that_gets_the_traces_is_listed(monkeypatch, langsmith_settings, variables, hosts):
    monkeypatch.setattr(langsmith.utils, "tracing_is_enabled", lambda: True)
    langsmith_settings(**variables)
    report = egress_report(LOCAL, None)
    traces = [flow for flow in report["flows"] if flow["label"] == "Traces of your decisions (LangSmith)"]
    assert [flow["host"] for flow in traces] == hosts and "sk-" not in str(report)
    assert [flow["leaves"] for flow in traces] == [host != "langsmith:1984" for host in hosts]
    assert [flow["id"] for flow in traces] == ["decision_traces", "decision_traces_2"][:len(hosts)]


def test_the_switch_in_that_note_turns_the_traces_off(monkeypatch):
    monkeypatch.undo()  # the library's own check
    for name in ("LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING", "LANGSMITH_TRACING"):
        monkeypatch.setenv(name, "true")
    seen = []
    for switch in ("true", "false"):
        monkeypatch.setenv("LANGSMITH_TRACING_V2", switch)
        langsmith.utils.get_env_var.cache_clear()
        seen.append(langsmith.utils.tracing_is_enabled())
    monkeypatch.undo()
    langsmith.utils.get_env_var.cache_clear()
    assert seen == [True, False]


def test_stores_on_another_network(last_flow, monkeypatch):
    monkeypatch.setenv("QDRANT_HOST", "qdrant.example.com")
    assert last_flow() == {"id": "memory_storage", "label": "Storing long-term memory", "host": "qdrant.example.com", "leaves": True, "note": None}
    monkeypatch.setattr(egress.database, "engine", create_engine("postgresql://me:secret@db.example.com/diary"))
    assert last_flow() == {"id": "diary_storage", "label": "Storing your diary and account", "host": "db.example.com", "leaves": True, "note": None}


@pytest.mark.parametrize("host", ["", "  "])
def test_without_a_memory_store_no_memory_flow_is_listed(monkeypatch, host):
    monkeypatch.setenv("OPENAI_API_KEY", "sk")
    monkeypatch.setenv("QDRANT_HOST", host)
    monkeypatch.setattr(egress.telemetry, "MEM0_TELEMETRY", True)  # sent only by a memory client
    assert [f["id"] for f in egress_report({"ai_mode": "cloud"}, STT)["flows"]] == ["reflection", "voice"]
    assert egress_report(LOCAL, STT)["all_local"] is True


# ── The endpoint ────────────────────────────────────────────────────────────

def test_the_endpoint_reports_for_the_person_who_is_signed_in(db_session, monkeypatch):
    monkeypatch.setattr(voice, "STT_BASE_URL", STT)
    server_settings.update(db_session, set_={"local_base_url": "http://box:8080/v1", "embedding_base_url": EMBEDDER}, unset=[],
                           secrets={"cloud_api_key": "sk-secret"}, user_id="cloud")
    signed_in = SimpleNamespace(id="cloud")
    app = FastAPI()
    app.include_router(ai_config.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[verify_session] = lambda: signed_in.id
    client = TestClient(app)

    answer = client.get("/api/ai/egress")
    assert answer.status_code == 200 and leaving(answer.json()) == ["reflection", "memory_facts"]
    assert flow(answer.json(), "voice")["host"] == "stt-server:8000" and "sk-secret" not in answer.text
    signed_in.id = "local"
    assert client.get("/api/ai/egress").json()["all_local"] is True


def test_the_endpoint_needs_a_session():
    app = FastAPI()
    app.include_router(ai_config.router)
    assert TestClient(app).get("/api/ai/egress").status_code == 401
