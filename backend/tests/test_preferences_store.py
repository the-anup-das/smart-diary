"""Offline tests for preference merging (preferences_store.py) and the endpoints that use it (routers/users.py)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models
from database import get_db
from preferences_store import apply_preference_patch, is_server_owned, merge_client_preferences, prune_daily_keys
from routers import users
from routers.auth import verify_session

TEST_USER = "user-1"

SERVER_KEYS = ["arrival_moods", "mind_guide", "weekly_review_cache", "energy_micro_actions_2026-12-23", "daily_intentions_morning"]


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    stored = {key: {"kept": key} for key in SERVER_KEYS} | {"typography": "serif", "hide_mood": True}
    session.add(models.User(id=TEST_USER, email="t@example.com", password="x", name="Test", preferences=stored))
    session.commit()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def client(db_session):
    app = FastAPI()
    app.include_router(users.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[verify_session] = lambda: TEST_USER
    return TestClient(app)


def _stored(client):
    return client.get("/api/users/me").json()["preferences"]


def test_put_from_a_stale_page_cannot_wipe_todays_actions():
    existing = {"typography": "serif", "energy_micro_actions_2026-12-23": {"actions": [{"id": "a", "completed": True}]}}
    stale_page = {"typography": "sans"}  # loaded before the analysis ran
    out = merge_client_preferences(existing, stale_page)
    assert out == {"typography": "sans", "energy_micro_actions_2026-12-23": {"actions": [{"id": "a", "completed": True}]}}


@pytest.mark.parametrize("key", SERVER_KEYS)
def test_put_keeps_the_stored_value_of_server_owned_keys(key):
    assert is_server_owned(key)
    assert merge_client_preferences({key: "stored"}, {key: "stale"}) == {key: "stored"}


@pytest.mark.parametrize("key", SERVER_KEYS)
def test_put_cannot_inject_server_owned_keys(key):
    assert key not in merge_client_preferences({}, {key: {"2026-12-23": 9}})


def test_patch_changes_only_named_keys():
    existing = {"a": 1, "b": 2, "c": 3}
    out = apply_preference_patch(existing, {"b": 20}, ["c", "never_set"])
    assert out == {"a": 1, "b": 20}
    assert existing == {"a": 1, "b": 2, "c": 3}


@pytest.mark.parametrize("key", SERVER_KEYS)
def test_patch_refuses_server_owned_keys(key):
    with pytest.raises(ValueError, match=key):
        apply_preference_patch({}, {key: {}}, [])
    with pytest.raises(ValueError, match=key):
        apply_preference_patch({key: {}}, {}, [key])


def test_prune_keeps_a_week():
    prefs = {f"energy_micro_actions_2026-12-{d:02d}": {} for d in range(10, 24)} | {"typography": "serif"}
    out = prune_daily_keys(prefs, "2026-12-23")
    assert sorted(k for k in out if k.startswith("energy_"))[0] == "energy_micro_actions_2026-12-16"
    assert out["typography"] == "serif"


def test_prune_leaves_keys_that_are_not_dated_actions():
    prefs = {"daily_intentions_morning": {}, "energy_micro_actions_unknown": {}, "arrival_moods": {}}
    assert prune_daily_keys(prefs, "2026-12-23") == prefs


def test_patch_endpoint(client):
    res = client.patch("/api/users/me/preferences", json={"set": {"typography": "sans"}, "unset": ["hide_mood"]})
    assert res.status_code == 200, res.text
    assert res.json() == {"success": True, "preferences": _stored(client)}
    assert _stored(client)["typography"] == "sans"
    assert "hide_mood" not in _stored(client)
    assert all(_stored(client)[key] == {"kept": key} for key in SERVER_KEYS)


@pytest.mark.parametrize("key", SERVER_KEYS)
def test_patch_endpoint_refuses_server_owned_keys_and_changes_nothing(client, key):
    before = _stored(client)
    for body in ({"set": {"typography": "sans", key: {}}}, {"set": {"typography": "sans"}, "unset": [key]}):
        res = client.patch("/api/users/me/preferences", json=body)
        assert res.status_code == 422
        assert res.json()["detail"] == f"{key} cannot be changed from the browser."
    assert _stored(client) == before


def test_put_endpoint_keeps_server_owned_keys(client):
    res = client.put("/api/users/me", json={"preferences": {"typography": "sans", "arrival_moods": {}}})
    assert res.status_code == 200, res.text
    assert _stored(client) == {key: {"kept": key} for key in SERVER_KEYS} | {"typography": "sans"}


def _user_select(db_session, send):
    """The SQL, as PostgreSQL would receive it, of the first statement a request issues."""
    issued = []

    def record(state):
        issued.append(str(state.statement.compile(dialect=postgresql.dialect())))

    event.listen(db_session, "do_orm_execute", record)
    try:
        assert send().status_code == 200
    finally:
        event.remove(db_session, "do_orm_execute", record)
    assert "FROM users" in issued[0]
    return issued[0]


def test_preference_writes_lock_the_user_row_and_reads_do_not(client, db_session):
    body = {"preferences": {"typography": "sans"}}
    assert "FOR UPDATE" in _user_select(db_session, lambda: client.put("/api/users/me", json=body))
    assert "FOR UPDATE" in _user_select(db_session, lambda: client.patch("/api/users/me/preferences", json={"set": {}}))
    assert "FOR UPDATE" not in _user_select(db_session, lambda: client.get("/api/users/me"))
