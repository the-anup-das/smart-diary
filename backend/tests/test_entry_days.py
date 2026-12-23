"""Tests for the stored local day: one live entry per writer per day, and a version on each entry."""
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import days
import models
from database import get_db
from routers import entries
from routers.auth import verify_session

TEST_USER = "user-1"


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    session.add(models.User(id=TEST_USER, email="t@example.com", password="x", name="Test", preferences={}))
    session.commit()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def client(db_session):
    app = FastAPI()
    app.include_router(entries.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[verify_session] = lambda: TEST_USER
    return TestClient(app)


def test_resolve_day_accepts_tomorrow_utc(monkeypatch):
    monkeypatch.setattr(days, "utc_today", lambda: "2026-12-23")
    assert days.resolve_day("2026-12-24") == "2026-12-24"   # writer ahead of UTC
    with pytest.raises(HTTPException) as e:
        days.resolve_day("2026-12-25")
    assert e.value.status_code == 422


def test_resolve_day_rejects_malformed():
    with pytest.raises(HTTPException) as e:
        days.resolve_day("24-12-2026")
    assert e.value.status_code == 422


def test_resolve_day_returns_the_canonical_form(monkeypatch):
    monkeypatch.setattr(days, "utc_today", lambda: "2031-01-01")
    assert days.resolve_day("2026-1-5") == "2026-01-05"   # days are matched as strings
    assert days.resolve_day(None) == days.resolve_day("") == "2031-01-01"


def test_entry_day_defaults_from_the_date(db_session, monkeypatch):
    monkeypatch.setattr(days, "utc_today", lambda: "2031-01-01")
    past = models.JournalEntry(user_id=TEST_USER, content="a", date=datetime(2026, 3, 4, 23, 30))
    now = models.JournalEntry(user_id=TEST_USER, content="b")
    db_session.add_all([past, now])
    db_session.commit()
    assert (past.entry_day, past.version) == ("2026-03-04", 1)
    assert now.entry_day == now.date.strftime("%Y-%m-%d")
    # With no timestamp on the row, the day is today in UTC.
    assert models._entry_day_default(SimpleNamespace(get_current_parameters=dict)) == "2031-01-01"


def test_save_uses_the_sent_local_day(client, monkeypatch):
    monkeypatch.setattr(days, "utc_today", lambda: "2026-12-23")
    r = client.post("/api/entries", json={"content": "<p>after midnight</p>", "date": "2026-12-24"})
    assert r.status_code == 200 and r.json()["day"] == "2026-12-24" and r.json()["version"] == 1
    got = client.get("/api/entries/today", params={"date": "2026-12-24"}).json()
    assert got["user_id"] == TEST_USER
    assert got["content"] == "<p>after midnight</p>" and got["version"] == 1
    assert client.get("/api/entries/today", params={"date": "2026-12-23"}).json() == {
        "content": "", "id": None, "version": 0, "day": "2026-12-23", "user_id": TEST_USER}


def test_second_save_updates_the_same_entry(client):
    a = client.post("/api/entries", json={"content": "<p>one</p>", "date": "2026-12-20"}).json()
    b = client.post("/api/entries", json={"content": "<p>two</p>", "date": "2026-12-20"}).json()
    assert a["id"] == b["id"] and b["version"] == 2
    same = client.post("/api/entries", json={"content": "<p>two</p>", "date": "2026-12-20"}).json()
    assert same["version"] == 2   # nothing changed


def test_database_refuses_two_live_entries_for_one_day(db_session):
    db_session.add(models.JournalEntry(user_id="user-1", content="a", entry_day="2026-12-20"))
    db_session.commit()
    db_session.add(models.JournalEntry(user_id="user-1", content="b", entry_day="2026-12-20"))
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_delete_then_write_again_same_day(client):
    first = client.post("/api/entries", json={"content": "<p>a</p>", "date": "2026-12-20"}).json()
    assert client.delete(f"/api/entries/{first['id']}").status_code == 200
    again = client.post("/api/entries", json={"content": "<p>b</p>", "date": "2026-12-20"}).json()
    assert again["id"] != first["id"] and again["version"] == first["version"] + 1


def test_a_page_open_since_before_a_delete_cannot_overwrite_the_new_entry(client):
    def write(content, base):
        return client.post("/api/entries", json={"content": content, "date": "2026-12-20", "base_version": base})
    old = write("<p>old</p>", 0).json()
    client.delete(f"/api/entries/{old['id']}")
    again = write("<p>rewritten on the phone</p>", 0).json()
    r = write("<p>old, more</p>", old["version"])
    assert r.status_code == 409 and r.json()["detail"]["content"] == "<p>rewritten on the phone</p>"
    # Deleted twice: still never a version the day has had.
    client.delete(f"/api/entries/{again['id']}")
    assert write("<p>third</p>", 0).json()["version"] == 3


def test_text_of_another_account_is_refused(client, db_session):
    """A page left open while someone else signs in still sends the first person's text."""
    day = {"content": "<p>private</p>", "date": "2026-12-20"}
    assert client.post("/api/entries", json={**day, "user_id": "user-2"}).status_code == 401
    assert db_session.query(models.JournalEntry).count() == 0
    assert client.post("/api/entries", json={**day, "user_id": TEST_USER}).status_code == 200


@pytest.mark.parametrize("address", ["/api/entries", "/api/entries/versioned"])
def test_both_save_addresses_behave_the_same(client, monkeypatch, address):
    """Pages save to the second address, which releases that ignore the version do not have."""
    monkeypatch.setattr(entries, "MAX_ENTRY_CHARS", 20)
    def save(content, **more):
        r = client.post(address, json={"content": content, "date": "2026-12-20", **more})
        return r.status_code, r.json()
    status, first = save("<p>a</p>", base_version=0, user_id=TEST_USER)
    assert status == 200 and first == {"success": True, "id": first["id"], "version": 1, "day": "2026-12-20"}
    assert save("<p>b</p>", base_version=1) == (200, {**first, "version": 2})
    assert save("<p>c</p>", base_version=1) == (409, {"detail": {
        "code": "stale_entry", "id": first["id"], "version": 2, "content": "<p>b</p>"}})
    assert save("<p>c</p>") == (200, {**first, "version": 3})   # without a version it overwrites
    assert save("<p>d</p>", user_id="user-2")[0] == 401
    assert save("x" * 21)[0] == 422
    assert client.get("/api/entries/by-date", params={"date": "2026-12-20"}).json()["content"] == "<p>c</p>"


def test_the_versioned_address_needs_a_session(client):
    client.app.dependency_overrides.pop(verify_session)
    assert client.post("/api/entries/versioned", json={"content": "<p>a</p>"}).status_code == 401


def test_versions_continue_only_within_one_writers_day(client, db_session):
    for user, day in (("user-2", "2026-12-20"), (TEST_USER, "2026-12-19")):
        db_session.add(models.JournalEntry(user_id=user, content="x", entry_day=day, version=7, is_deleted=True))
    db_session.commit()
    assert client.post("/api/entries", json={"content": "<p>a</p>", "date": "2026-12-20"}).json()["version"] == 1


def test_lost_insert_race_is_a_conflict_not_a_crash(client, db_session, monkeypatch):
    # Simulate the other tab winning between the lookup and the insert.
    real = entries.entry_for_day
    calls = {"n": 0}
    def flaky(db, user_id, day, lock=False):
        calls["n"] += 1
        if calls["n"] == 1:
            db.add(models.JournalEntry(user_id=user_id, content="<p>other tab</p>", entry_day=day)); db.commit()
            return None
        return real(db, user_id, day, lock)
    monkeypatch.setattr(entries, "entry_for_day", flaky)
    r = client.post("/api/entries", json={"content": "<p>mine</p>", "date": "2026-12-20"})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "stale_entry" and detail["content"] == "<p>other tab</p>" and detail["version"] == 1
    assert db_session.query(models.JournalEntry).filter_by(entry_day="2026-12-20", is_deleted=False).count() == 1


def test_oversized_entry_is_rejected(client, monkeypatch):
    monkeypatch.setattr(entries, "MAX_ENTRY_CHARS", 10)
    r = client.post("/api/entries", json={"content": "x" * 11})
    assert r.status_code == 422 and r.json()["detail"] == "Entry is too long to save."


def test_history_and_search_report_the_entry_day(client, db_session):
    # A writer ahead of UTC can have a day that differs from the timestamp's date.
    db_session.add(models.JournalEntry(user_id=TEST_USER, content="<p>x</p>", date=datetime(2026, 12, 19, 20), entry_day="2026-12-20"))
    db_session.commit()
    assert client.get("/api/entries/history").json()["entries"][0]["date"] == "2026-12-20"
    assert client.get("/api/entries/search").json()["results"][0]["date"] == "2026-12-20"
