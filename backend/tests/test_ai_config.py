"""The AI settings endpoints: the resolved provider for the person, and the connection test with unsaved values."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models
import rate_limit
import server_settings
from database import get_db
from routers import ai_config
from routers.auth import verify_session

BOX = "http://box:8080/v1"
ROUTER = "https://openrouter.ai/api/v1"
OTHER_ADDRESS = "The saved key belongs to another address."


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    for role in ("owner", "member"):
        session.add(models.User(id=f"user-{role}", email=f"{role}@x.io", password="x", name=role, role=role,
                                preferences={"ai_mode": "local", "local_llm_base_url": "http://own:1/v1", "local_llm_model": "own", "local_llm_fallback": True}))
    session.commit()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def save(db_session):
    def _save(set_=None, secrets=None):
        server_settings.update(db_session, set_=set_ or {}, unset=[], secrets=secrets or {}, user_id="user-owner")
    return _save


@pytest.fixture()
def signed_in():
    return SimpleNamespace(id="user-owner")


@pytest.fixture()
def as_owner(signed_in):
    signed_in.id = "user-owner"


@pytest.fixture()
def as_member(signed_in):
    signed_in.id = "user-member"


@pytest.fixture()
def client(db_session, signed_in, save, monkeypatch):
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_DISABLED", True)
    for var in ("USE_LOCAL_LLM", "OPENAI_BASE_URL", "CHAT_MODEL", "LOCAL_LLM_BASE_URL", "LOCAL_LLM_MODEL", "LOCAL_LLM_API_KEY",
                "EMBEDDING_BASE_URL", "EMBEDDING_API_KEY", "EMBEDDING_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    save({"local_base_url": BOX, "local_model": "slm"})
    app = FastAPI()
    app.include_router(ai_config.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[verify_session] = lambda: signed_in.id
    return TestClient(app)


@pytest.fixture()
def probed(monkeypatch):
    """Every connection test that is made, as (kind, address, model, key). No server is contacted."""
    calls = []

    def fake(kind, answer):
        def _probe(base_url, model, api_key="empty", timeout=15.0):
            calls.append((kind, base_url, model, api_key))
            return dict(answer)
        return _probe

    monkeypatch.setattr(ai_config, "probe", fake("chat", {"ok": True, "latency_ms": 12, "error": None}))
    monkeypatch.setattr(ai_config, "probe_embedder", fake("embedding", {"ok": True, "dims": 768, "latency_ms": 5, "error": None}))
    return calls


def try_connection(client, **body):
    return client.post("/api/ai/test", json=body)





def test_config_reflects_the_persons_route(client):
    data = client.get("/api/ai/config").json()
    assert data["mode"] == "local" and data["host"] == "box:8080" and data["chat_model"] == "slm"
    assert data["fallback_to_cloud"] is True and data["cloud_available"] is True and data["server_defaults"]["local_model"]


# ── Who may test what ───────────────────────────────────────────────────────

@pytest.mark.parametrize("body", [
    {"target": "local", "base_url": "http://169.254.169.254/v1", "model": "x"},
    {"base_url": "http://169.254.169.254/v1"},
    {"mode": "local", "base_url": "http://own:1/v1", "model": "own"},
    {"target": "cloud", "base_url": "not a url"},
    {"target": "cloud", "model": "expensive"},
    {"target": "embedding", "base_url": "http://169.254.169.254/v1"},
    {"target": "cloud", "api_key": "sk-1"},
])
def test_member_cannot_test_an_address(client, as_member, probed, body):
    r = try_connection(client, **body)
    assert r.status_code == 403 and probed == []


def test_member_can_test_their_saved_route(client, as_member, probed):
    r = client.post("/api/ai/test")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert r.json()["mode"] == "local" and r.json()["host"] == "box:8080"
    assert probed == [("chat", BOX, "slm", "empty")]


def test_member_can_test_each_target_as_it_is_saved(client, as_member, probed):
    for target in ("cloud", "local", "embedding"):
        assert try_connection(client, target=target, base_url=None, model="").status_code == 200
    assert probed == [("chat", None, "gpt-4o-mini", "sk-test"), ("chat", BOX, "slm", "empty"),
                      ("embedding", None, "text-embedding-3-small", "sk-test")]


def test_a_page_from_before_can_still_test(client, as_member, probed):
    """It sends the mode, and in local mode always the server's own address and model."""
    defaults = client.get("/api/ai/config").json()["server_defaults"]
    r = try_connection(client, mode="local", base_url=defaults["local_base_url"], model=defaults["local_model"])
    assert r.status_code == 200 and r.json()["mode"] == "local"
    assert try_connection(client, mode="cloud").json()["mode"] == "cloud"
    assert probed == [("chat", BOX, "slm", "empty"), ("chat", None, "gpt-4o-mini", "sk-test")]


# ── Unsaved values ──────────────────────────────────────────────────────────

def test_owner_tests_unsaved_values(client, as_owner, probed):
    data = try_connection(client, base_url="http://other:1234/v1/", model="gemma").json()
    assert data["ok"] and data["mode"] == "local" and data["host"] == "other:1234"
    data = try_connection(client, target="cloud", base_url=ROUTER, model="m", api_key=" sk-typed ").json()
    assert data["ok"] and data["mode"] == "cloud" and data["host"] == "openrouter.ai"
    assert probed == [("chat", "http://other:1234/v1", "gemma", "empty"), ("chat", ROUTER, "m", "sk-typed")]


def test_owner_tests_unsaved_values_with_the_saved_key(client, as_owner, probed, save):
    save({"cloud_base_url": ROUTER}, {"cloud_api_key": "sk-saved"})
    data = try_connection(client, target="cloud", base_url="https://openrouter.ai/other/path", model="new").json()
    assert probed == [("chat", "https://openrouter.ai/other/path", "new", "sk-saved")] and "note" not in data
    try_connection(client, target="cloud", model="new")
    assert probed[1] == ("chat", ROUTER, "new", "sk-saved")


@pytest.mark.parametrize("body", [
    {"target": "cloud", "base_url": ROUTER}, {"target": "cloud", "base_url": "http://api.openai.com/v1"}, {"target": "embedding", "base_url": "http://embed:1/v1"},
])
def test_a_saved_key_is_not_sent_to_another_address(client, as_owner, probed, monkeypatch, body):
    data = try_connection(client, **body).json()
    assert probed[0][1] == body["base_url"] and probed[0][3] == "empty"
    assert data["ok"] is True and data["note"] == OTHER_ADDRESS

    for name in ("probe", "probe_embedder"):
        monkeypatch.setattr(ai_config, name, lambda *a, **k: {"ok": False, "error": "AuthenticationError: no key"})
    assert try_connection(client, **body).json()["error"] == f"{OTHER_ADDRESS} AuthenticationError: no key"


def test_a_saved_key_is_found_for_its_own_host_when_another_is_in_use(client, as_owner, probed, save):
    save(secrets={"cloud_api_key": "sk-saved"})
    save({"cloud_base_url": ROUTER})
    data = try_connection(client, target="cloud", base_url="https://api.openai.com/v1").json()
    assert probed == [("chat", "https://api.openai.com/v1", "gpt-4o-mini", "sk-saved")] and "note" not in data


def test_the_environments_key_is_found_for_its_own_host_when_another_is_in_use(client, as_owner, probed, save, monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://nas:8080/v1")
    monkeypatch.setenv("LOCAL_LLM_API_KEY", "sk-nas")
    save({"cloud_base_url": ROUTER})
    assert "note" not in try_connection(client, target="cloud", base_url="https://api.openai.com/v1").json()
    assert "note" not in try_connection(client, target="local", base_url="http://nas:8080/v1").json()
    assert [key for _, _, _, key in probed] == ["sk-test", "sk-nas"]


def test_the_embedder_is_not_sent_the_cloud_key_of_a_provider_that_is_not_in_use(client, as_owner, probed, save):
    """Saving this address would not use that key either. It belongs to this very host, so nothing is said about another."""
    save({"cloud_base_url": ROUTER, "embedding_base_url": "http://embed:8081/v1"})
    data = try_connection(client, target="embedding", base_url="https://api.openai.com/v1").json()
    assert probed == [] and "note" not in data and data["error"] == NO_CLOUD_MODEL


NO_CLOUD_MODEL = "No cloud model is configured on this server."


@pytest.mark.parametrize("body", [{}, {"mode": "cloud"}, {"target": "cloud"}, {"target": "embedding"}])
def test_openai_is_not_contacted_without_a_key(client, as_member, probed, save, monkeypatch, db_session, body):
    """Nothing else is sent there without one, and the list of hosts says so."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    db_session.get(models.User, "user-member").preferences = {"ai_mode": "cloud"}
    db_session.commit()
    data = try_connection(client, **body).json()
    assert (data["ok"], data["error"], data["host"]) == (False, NO_CLOUD_MODEL, "api.openai.com") and probed == []


def test_a_key_that_is_typed_is_tested(client, as_owner, probed, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert try_connection(client, target="cloud", base_url="https://api.openai.com/v1", api_key="sk-typed").json()["ok"] is True
    assert probed[0][3] == "sk-typed"


def test_a_saved_key_that_moved_out_of_use_is_mentioned(client, as_owner, probed, save):
    save(secrets={"cloud_api_key": "sk-saved"})
    save({"cloud_base_url": ROUTER})
    data = try_connection(client, target="cloud").json()
    assert probed == [("chat", ROUTER, "gpt-4o-mini", "empty")] and data["note"] == OTHER_ADDRESS


def test_without_any_key_none_is_mentioned(client, as_owner, probed, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    for body in ({"target": "cloud", "base_url": ROUTER}, {"target": "local", "base_url": "http://other:1/v1"}, {"target": "embedding"}):
        assert "note" not in try_connection(client, **body).json()


def test_a_typed_key_needs_the_address_it_was_typed_for(client, as_owner, probed):
    """The address in use can have changed since the page was loaded."""
    for base_url in (None, " "):
        r = try_connection(client, target="cloud", api_key="sk-typed", base_url=base_url)
        assert r.status_code == 422 and r.json()["detail"].startswith("Address is missing") and "sk-typed" not in r.text
    assert probed == []
    assert try_connection(client, target="local", api_key="sk-typed", base_url=BOX).status_code == 200
    assert probed == [("chat", BOX, "slm", "sk-typed")]


def test_an_unusable_address_in_the_environment_is_not_contacted(client, as_member, probed, monkeypatch, db_session):
    server_settings.update(db_session, set_={}, unset=["local_base_url"], secrets={}, user_id="user-owner")
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://box:808O/v1")
    data = client.post("/api/ai/test").json()
    assert data["ok"] is False and data["error"] == "Address must start with http:// or https:// and name a server." and data["mode"] == "local" and probed == []


@pytest.mark.parametrize("address", ["nope", "ftp://box/v1", "http://box:port/v1", "http:///v1"])
def test_an_address_that_is_none(client, as_owner, probed, address):
    data = try_connection(client, target="cloud", base_url=address).json()
    assert data["ok"] is False and data["error"] == "Address must start with http:// or https:// and name a server." and data["mode"] == "cloud" and probed == []


# ── The embedder ────────────────────────────────────────────────────────────

def test_embedding_target_uses_probe_embedder(client, as_owner, probed, save):
    save({"embedding_base_url": "http://embed:8081/v1", "embedding_model": "nomic"}, {"embedding_api_key": "sk-embed"})
    data = try_connection(client, target="embedding").json()
    assert data["ok"] is True and data["dims"] == 768 and data["host"] == "embed:8081" and data["mode"] == "embedding"
    assert probed == [("embedding", "http://embed:8081/v1", "nomic", "sk-embed")]


def test_going_back_to_the_cloud_provider_uses_its_key(client, as_owner, probed, save):
    save({"embedding_base_url": "http://embed:8081/v1", "cloud_base_url": ROUTER}, {"embedding_api_key": "sk-embed", "cloud_api_key": "sk-cloud"})
    data = try_connection(client, target="embedding", base_url=ROUTER, model="m").json()
    assert probed == [("embedding", ROUTER, "m", "sk-cloud")] and "note" not in data


# ── What the answer must not hold ───────────────────────────────────────────

@pytest.mark.parametrize("body", [
    {"api_key": ["sk-typed"]}, {"api_key": {"key": "sk-typed"}}, {"api_key": "sk-typed\nsecond line"}, {"api_key": "sk-typed" * 100},
    {"api_key": "sk-typed-é"}, {"target": "sk-typed"}, "sk-typed", ["sk-typed"],
])
def test_a_refused_key_is_not_repeated(client, as_owner, probed, body):
    r = client.post("/api/ai/test", json=body)
    assert r.status_code == 422 and r.json()["detail"] and "sk-typed" not in r.text and probed == []


def test_a_login_in_the_environments_address_is_not_shown(client, as_member, probed, monkeypatch, db_session):
    server_settings.update(db_session, set_={}, unset=["local_base_url"], secrets={}, user_id="user-owner")
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://me:secret@nas:8080/v1")
    r = client.post("/api/ai/test")
    assert probed[0][1] == "http://me:secret@nas:8080/v1" and r.json()["host"] == "nas:8080" and "secret" not in r.text
    defaults = client.get("/api/ai/config").json()["server_defaults"]
    assert try_connection(client, mode="local", base_url=defaults["local_base_url"], model=defaults["local_model"]).status_code == 200
