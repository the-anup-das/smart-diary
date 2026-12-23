"""Reflection, the energy page, daily prompts and the mood check-in use the writer's local day."""
import threading
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import days
import models
from database import get_db
from routers import analyze, calm, entries, users
from routers.auth import verify_session
from tests.test_analyze_routing import LOCAL, TEST_USER, FakeRouter, db_session  # noqa: F401  (fixture)

UTC_DAY = "2026-12-23"
LOCAL_DAY = "2026-12-24"  # a writer ahead of UTC, after their midnight
ACTIONS_KEY = f"energy_micro_actions_{LOCAL_DAY}"


@pytest.fixture(autouse=True)
def fixed_utc_day(monkeypatch):
    monkeypatch.setattr(days, "utc_today", lambda: UTC_DAY)


@pytest.fixture()
def ingested(monkeypatch):
    calls, done = [], threading.Event()

    def record(*args):
        calls.append(args)
        done.set()

    monkeypatch.setattr(analyze, "ingest_diary_entry", record)
    return calls, done


@pytest.fixture()
def fake_llm(monkeypatch, ingested):
    router = FakeRouter(LOCAL)
    monkeypatch.setattr(analyze, "get_router", lambda prefs=None: router)
    monkeypatch.setattr(analyze, "resolve_route", lambda prefs=None: router.route)
    return router


@pytest.fixture()
def client(db_session):
    app = FastAPI()
    for module in (entries, analyze, users):
        app.include_router(module.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[verify_session] = lambda: TEST_USER
    return TestClient(app)


def _write(client, words, day=None):
    body = {"content": "<p>" + f"{words} " * 5 + "</p>"}
    if day:
        body["date"] = day
    assert client.post("/api/entries", json=body).status_code == 200


def _preferences(db):
    db.expire_all()
    return db.get(models.User, TEST_USER).preferences


def _set_preferences(db, preferences):
    db.get(models.User, TEST_USER).preferences = preferences
    db.commit()


def _change_preferences_during_model_call(db, router):
    """Another request commits a preference while the model is still answering."""
    answer = router.structured

    def structured(*args, **kwargs):
        other = sessionmaker(bind=db.get_bind())()
        user = other.get(models.User, TEST_USER)
        user.preferences = {**user.preferences, "theme": "dark"}
        other.commit()
        other.close()
        return answer(*args, **kwargs)

    router.structured = structured


def test_analyze_reads_the_entry_for_the_sent_day(client, fake_llm, ingested):
    _write(client, "after midnight words", LOCAL_DAY)
    r = client.post("/api/analyze", json={"date": LOCAL_DAY})
    assert r.status_code == 200 and r.json()["success"] is True
    calls, done = ingested
    assert done.wait(5) and calls[0][2] == LOCAL_DAY and callable(calls[0][4])  # reads the preferences again when its turn comes


def test_analyze_without_a_body_still_works(client, fake_llm):  # old cached browser
    _write(client, "plain words today")
    assert client.post("/api/analyze").status_code == 200
    assert client.post("/api/analyze", headers={"Content-Type": "application/json"}).status_code == 200


def test_micro_actions_are_stored_under_the_sent_day_and_old_ones_pruned(client, fake_llm, db_session):
    _set_preferences(db_session, {"energy_micro_actions_2026-12-01": {"actions": []}})
    _write(client, "after midnight words", LOCAL_DAY)
    assert client.post("/api/analyze", json={"date": LOCAL_DAY}).status_code == 200
    prefs = _preferences(db_session)
    assert ACTIONS_KEY in prefs and "energy_micro_actions_2026-12-01" not in prefs


def test_energy_page_and_action_toggle_use_the_sent_day(client, fake_llm, db_session):
    _write(client, "after midnight words", LOCAL_DAY)
    client.post("/api/analyze", json={"date": LOCAL_DAY})
    assert client.get("/api/energy/today").json()["success"] is False  # nothing written on the UTC day
    assert client.patch("/api/energy/actions/1").status_code == 404
    toggled = client.patch(f"/api/energy/actions/1?date={LOCAL_DAY}")
    assert toggled.status_code == 200
    energy = client.get(f"/api/energy/today?date={LOCAL_DAY}").json()["energy_data"]
    assert [a["id"] for a in energy["micro_actions"] if a["completed"]] == ["1"]


@pytest.mark.parametrize("now, tz_offset, today, sessions, counted", [
    # 09:00 on the 24th, 13 hours ahead: 08:00 that day counts, 22:00 the evening before does not.
    (datetime(2026, 12, 23, 20), 780, LOCAL_DAY, [datetime(2026, 12, 23, 19), datetime(2026, 12, 23, 9)], 1),
    # 17:00 on the 23rd, 10 hours behind: 02:00 and 16:00 that day count, 22:00 the evening before does not.
    (datetime(2026, 12, 24, 3), -600, UTC_DAY,
     [datetime(2026, 12, 23, 12), datetime(2026, 12, 24, 2), datetime(2026, 12, 23, 8)], 2),
    # A page that does not send its offset: the UTC day, as before.
    (datetime(2026, 12, 23, 20), None, LOCAL_DAY, [datetime(2026, 12, 23, 19), datetime(2026, 12, 23, 9)], 2),
])
def test_resets_are_counted_in_the_viewers_day(client, db_session, monkeypatch, now, tz_offset, today, sessions, counted):
    class Clock(datetime):
        utcnow = classmethod(lambda cls: now)

    monkeypatch.setattr(calm, "datetime", Clock)
    entry = models.JournalEntry(user_id=TEST_USER, content="x", entry_day=today)
    db_session.add(entry)
    db_session.flush()
    db_session.add(models.FeedbackReport(journal_entry_id=entry.id, energy_data={"battery_level": 50}))
    for started in sessions:
        db_session.add(models.CalmSession(user_id=TEST_USER, started_at=started, completed_at=started))
    db_session.commit()

    offset = "" if tz_offset is None else f"&tz_offset={tz_offset}"
    energy = client.get(f"/api/energy/today?date={today}{offset}").json()["energy_data"]
    assert energy["calm_resets_today"] == counted


def test_preferences_changed_during_analysis_are_kept(client, fake_llm, db_session):
    _write(client, "plain words today")
    _change_preferences_during_model_call(db_session, fake_llm)
    assert client.post("/api/analyze").status_code == 200
    prefs = _preferences(db_session)
    assert prefs["theme"] == "dark" and f"energy_micro_actions_{UTC_DAY}" in prefs


def test_preferences_changed_while_prompts_are_generated_are_kept(client, fake_llm, db_session):
    _change_preferences_during_model_call(db_session, fake_llm)
    assert client.get("/api/analyze/intentions?time_of_day=evening").json()["cached"] is False
    prefs = _preferences(db_session)
    assert prefs["theme"] == "dark" and prefs["daily_intentions_evening"]["date"] == UTC_DAY


def test_intentions_are_cached_for_the_sent_day(client, fake_llm, db_session):
    url = "/api/analyze/intentions?time_of_day=night"
    client.get(url)
    assert client.get(f"{url}&date={LOCAL_DAY}").json()["cached"] is False
    assert client.get(f"{url}&date={LOCAL_DAY}").json()["cached"] is True
    assert _preferences(db_session)["daily_intentions_night"]["date"] == LOCAL_DAY


def test_checkin_records_the_sent_day(client, db_session):
    assert client.post("/api/users/checkin", json={"mood": 7, "date": LOCAL_DAY}).status_code == 200
    assert _preferences(db_session)["arrival_moods"] == {LOCAL_DAY: 7}


def test_checkin_without_a_date_records_the_utc_day(client, db_session):
    assert client.post("/api/users/checkin", json={"mood": 4}).status_code == 200
    assert _preferences(db_session)["arrival_moods"] == {UTC_DAY: 4}


@pytest.mark.parametrize("method, url, body", [
    ("POST", "/api/analyze", {"date": "tomorrow"}),
    ("GET", "/api/analyze/intentions?date=tomorrow", None),
    ("GET", "/api/energy/today?date=tomorrow", None),
    ("PATCH", "/api/energy/actions/1?date=tomorrow", None),
    ("POST", "/api/users/checkin", {"mood": 5, "date": "tomorrow"}),
])
def test_a_malformed_day_is_rejected(client, fake_llm, method, url, body):
    assert client.request(method, url, json=body).status_code == 422


def test_a_micro_action_completed_during_analysis_stays_completed(client, fake_llm, db_session):
    _write(client, "plain words today")
    key = f"energy_micro_actions_{UTC_DAY}"
    _set_preferences(db_session, {key: {"actions": [{"id": "1", "text": "Stretch", "completed": False}]}})
    answer = fake_llm.structured

    def structured(*args, **kwargs):
        other = sessionmaker(bind=db_session.get_bind())()
        user = other.get(models.User, TEST_USER)
        user.preferences = {**user.preferences, key: {"actions": [{"id": "1", "text": "Stretch", "completed": True}]}}
        other.commit()
        other.close()
        return answer(*args, **kwargs)

    fake_llm.structured = structured
    assert client.post("/api/analyze").status_code == 200
    actions = _preferences(db_session)[key]["actions"]
    assert [a["completed"] for a in actions if a["id"] == "1"] == [True]
