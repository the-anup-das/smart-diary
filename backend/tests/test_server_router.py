"""The server settings endpoint: everyone reads, only the owner changes, and no answer holds a key."""
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import llm_router
import memory_service
import models
import server_settings
from database import get_db
from routers import ai_config, server, users
from routers.auth import verify_session

KEY = "sk-or-123"
ROUTER = "https://openrouter.ai/api/v1"
CHANGED_ELSEWHERE = {"detail": "The address was changed somewhere else. Load the page again and enter the key again."}


@pytest.fixture(autouse=True)
def empty_environment(monkeypatch):
    for name in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "LOCAL_LLM_BASE_URL", "LOCAL_LLM_API_KEY", "EMBEDDING_BASE_URL", "EMBEDDING_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    for role in ("owner", "member"):
        session.add(models.User(id=f"user-{role}", email=f"{role}@x.io", password="x", name=role, role=role))
    session.commit()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def signed_in():
    return SimpleNamespace(id=None)


@pytest.fixture()
def as_owner(signed_in):
    signed_in.id = "user-owner"


@pytest.fixture()
def as_member(signed_in):
    signed_in.id = "user-member"


@pytest.fixture()
def client(db_session, signed_in):
    app = FastAPI()
    for router in (server.router, ai_config.router, users.router):
        app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[verify_session] = lambda: signed_in.id
    return TestClient(app)


def change(client, **body):
    return client.patch("/api/server/settings", json=body)


def test_member_can_read_but_not_change(client, as_member):
    answer = client.get("/api/server/settings").json()
    assert answer == {"role": "member", **server_settings.public_view()}
    r = change(client, set={"cloud_base_url": "http://attacker.example/v1"})
    assert r.status_code == 403
    assert server_settings.current().cloud_base_url is None


def test_reading_and_changing_need_a_session(client):
    del client.app.dependency_overrides[verify_session]
    assert client.get("/api/server/settings").status_code == 401
    assert change(client, unset=["cloud_model"]).status_code == 401


def test_owner_saves_a_provider_and_a_key(client, as_owner):
    r = change(client, set={"cloud_base_url": f"{ROUTER}/", "cloud_model": "some/model"}, secrets={"cloud_api_key": KEY})
    body = r.json()
    assert r.status_code == 200 and body["settings"]["cloud_base_url"] == ROUTER
    assert body["secrets"]["cloud_api_key"] is True and KEY not in r.text
    assert body == client.get("/api/server/settings").json() and body["role"] == "owner"


def test_a_key_for_another_host_is_named(client, as_owner):
    change(client, secrets={"cloud_api_key": KEY})
    body = change(client, set={"cloud_base_url": ROUTER}).json()
    assert body["other_host"] == ["cloud_api_key"] and body["secrets"]["cloud_api_key"] is False


def test_owner_goes_back_to_the_environment(client, as_owner):
    change(client, set={"cloud_model": "some/model"}, secrets={"cloud_api_key": KEY})
    body = change(client, unset=["cloud_model"], secrets={"cloud_api_key": None}).json()
    assert body["sources"]["cloud_model"] != "saved" and body["secrets"]["cloud_api_key"] is False


def test_the_key_appears_in_no_response(client, as_owner):
    change(client, secrets={name: KEY for name in server_settings.SECRET_NAMES})
    assert server_settings.current().local_api_key == KEY
    for path in ("/api/server/settings", "/api/ai/config", "/api/users/me", "/api/users/export"):
        r = client.get(path)
        assert r.status_code == 200 and KEY not in r.text


# ── Refused changes ─────────────────────────────────────────────────────────

def test_bad_value_is_a_422_with_the_reason(client, as_owner):
    r = change(client, set={"embedding_dims": 0, "cloud_model": "some/model"})
    assert r.status_code == 422 and r.json()["detail"] == "Vector size must be a whole number from 1 to 8192."
    assert server_settings.current().cloud_model != "some/model"


@pytest.mark.parametrize("body", [
    {"secrets": {"cloud_api_key": KEY * 100}},
    {"secrets": {"cloud_api_key": f"{KEY}\nsecond line"}},
    {"secrets": {"cloud_api_key": [KEY]}},
    {"secrets": {"cloud_api_key": {"key": KEY}}},
    {"secrets": KEY},
    {"secrets": [KEY]},
    {"unset": [{"cloud_api_key": KEY}]},
    KEY,
    [KEY],
])
def test_a_refused_key_is_not_repeated(client, as_owner, body):
    r = client.patch("/api/server/settings", json=body)
    assert r.status_code == 422 and r.json()["detail"]
    assert KEY not in r.text
    assert server_settings.current().cloud_api_key is None


@pytest.mark.parametrize("content_type", ["application/json", "text/plain"])
def test_a_key_in_a_broken_body_is_not_repeated(client, as_owner, content_type):
    r = client.patch("/api/server/settings", content='{"secrets": {"cloud_api_key": "' + KEY, headers={"Content-Type": content_type})
    assert r.status_code == 422 and KEY not in r.text


def test_a_malformed_request_still_says_what_is_wrong(client, as_owner):
    detail = change(client, secrets={"cloud_api_key": 5}).json()["detail"]
    assert detail == [{"type": "string_type", "loc": ["body", "secrets", "cloud_api_key"], "msg": "Input should be a valid string"}]


# ── A key typed on a page that shows an older address ───────────────────────

@pytest.mark.parametrize("saved, name, seen", [
    ({"cloud_base_url": ROUTER}, "cloud_api_key", None),
    ({"cloud_base_url": ROUTER}, "cloud_api_key", "https://api.openai.com/v1"),
    ({"cloud_base_url": ROUTER}, "cloud_api_key", "http://openrouter.ai/api/v1"),
    ({}, "cloud_api_key", ROUTER),
    ({}, "cloud_api_key", "not an address"),
    ({"local_base_url": "http://nas:8080/v1"}, "local_api_key", "http://nas:1234/v1"),
    ({"embedding_base_url": "http://embed:8081/v1"}, "embedding_api_key", None),
    ({"cloud_base_url": ROUTER}, "embedding_api_key", "https://api.openai.com/v1"),
])
def test_a_key_for_an_address_that_changed_is_not_saved(client, as_owner, db_session, saved, name, seen):
    change(client, set=saved)
    before = client.get("/api/server/settings").json()
    r = change(client, set={"cloud_model": "some/model"}, secrets={name: KEY}, secret_addresses={name: seen})
    assert r.status_code == 409 and r.json() == CHANGED_ELSEWHERE
    assert client.get("/api/server/settings").json() == before
    assert db_session.query(models.ServerSecret).count() == 0 and db_session.query(models.ServerSetting).count() == len(saved)


@pytest.mark.parametrize("saved, name, seen", [
    ({}, "cloud_api_key", None),
    ({}, "cloud_api_key", "https://API.openai.com:443/v1/"),
    ({"cloud_base_url": ROUTER}, "cloud_api_key", "https://openrouter.ai/another/path"),
    ({}, "local_api_key", None),
    ({"local_base_url": "http://nas:8080/v1"}, "local_api_key", "http://nas:8080/v1"),
    ({"cloud_base_url": ROUTER}, "embedding_api_key", None),
    ({"cloud_base_url": ROUTER}, "embedding_api_key", ROUTER),
])
def test_a_key_for_the_address_in_force_is_saved(client, as_owner, saved, name, seen):
    change(client, set=saved)
    r = change(client, secrets={name: KEY}, secret_addresses={name: seen})
    assert r.status_code == 200 and r.json()["secrets"][name] is True


def test_the_address_is_compared_with_the_one_this_change_saves(client, as_owner):
    r = change(client, set={"cloud_base_url": ROUTER}, secrets={"cloud_api_key": KEY}, secret_addresses={"cloud_api_key": ROUTER})
    assert r.status_code == 200 and r.json()["secrets"]["cloud_api_key"] is True
    r = change(client, unset=["cloud_base_url"], secrets={"cloud_api_key": KEY}, secret_addresses={"cloud_api_key": ROUTER})
    assert r.status_code == 409 and server_settings.current().cloud_base_url == ROUTER
    r = change(client, unset=["cloud_base_url"], secrets={"cloud_api_key": KEY}, secret_addresses={"cloud_api_key": None})
    assert r.status_code == 200 and r.json()["secrets"]["cloud_api_key"] is True


def test_a_removed_key_needs_no_address(client, as_owner):
    change(client, set={"cloud_base_url": ROUTER}, secrets={"cloud_api_key": KEY})
    r = change(client, secrets={"cloud_api_key": None}, secret_addresses={"cloud_api_key": "http://older.example/v1"})
    assert r.status_code == 200 and r.json()["secrets"]["cloud_api_key"] is False


def test_an_address_for_an_unknown_key_is_refused(client, as_owner):
    r = change(client, secret_addresses={"nonsense": None})
    assert r.status_code == 422 and r.json()["detail"] == "Unknown secret: nonsense"


def test_the_address_cannot_change_between_the_comparison_and_the_save(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'settings.db').as_posix()}")
    models.Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False)
    first_is_saving, second_is_done = threading.Event(), threading.Event()
    encrypt = server_settings._encrypt

    def slow_first_save(value):
        if value == "first":
            first_is_saving.set()
            second_is_done.wait(0.5)
        return encrypt(value)

    def save(set_, key, seen):
        with session() as db:
            server_settings.update(db, set_=set_, unset=[], secrets={"cloud_api_key": key}, user_id="user-owner",
                                   secret_addresses={"cloud_api_key": seen})

    monkeypatch.setattr(server_settings, "_encrypt", slow_first_save)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(save, {"cloud_base_url": ROUTER}, "first", ROUTER)
        assert first_is_saving.wait(5)
        second = pool.submit(save, {}, "second", None)
        second.add_done_callback(lambda _: second_is_done.set())
        first.result()
        with pytest.raises(server_settings.AddressChanged):
            second.result()
    engine.dispose()
    assert server_settings.current().cloud_api_key == "first"


# ── Clients made with the old settings ──────────────────────────────────────

def test_saving_clears_cached_clients(client, as_owner, monkeypatch):
    cleared = []
    monkeypatch.setattr(llm_router, "reset_caches", lambda: cleared.append(("llm", server_settings.current().cloud_model)))
    monkeypatch.setattr(memory_service, "reset_clients", lambda: cleared.append(("memory", server_settings.current().cloud_model)))
    change(client, set={"embedding_dims": 0})
    assert cleared == []
    change(client, set={"cloud_model": "some/model"})
    assert cleared == [("llm", "some/model"), ("memory", "some/model")]


def test_reset_clients_forgets_every_memory_client(monkeypatch):
    monkeypatch.setattr(memory_service, "_memory_clients", {"a": object()})
    memory_service.reset_clients()
    assert memory_service._memory_clients == {}
