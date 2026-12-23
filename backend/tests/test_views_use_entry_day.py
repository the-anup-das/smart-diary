"""Streak, Focus, Insights, search, memories, chat and the calm reset count an entry on the writer's local day."""
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import days
import models
from database import get_db
from llm_router import LLMUnavailable
from routers import calm, chat, entries, focus, insights
from routers.auth import verify_session
from tests.test_analyze_routing import TEST_USER, db_session  # noqa: F401  (fixture)

UTC_DAY = "2026-12-23"
LOCAL_DAY = "2026-12-24"  # a writer ahead of UTC, after their midnight


class FrozenDatetime(datetime):
    @classmethod
    def utcnow(cls):
        return cls(2026, 12, 23, 20, 0)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(days, "utc_today", lambda: UTC_DAY)
    for module in (calm, chat, entries, focus, insights):
        monkeypatch.setattr(module, "datetime", FrozenDatetime)


@pytest.fixture()
def client(db_session):
    app = FastAPI()
    for module in (calm, chat, entries, focus, insights):
        app.include_router(module.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[verify_session] = lambda: TEST_USER
    return TestClient(app)


def _entry(db, entry_day, date=None, mood=9, sentiment="Calm", text="a quiet walk"):
    entry = models.JournalEntry(
        user_id=TEST_USER, content=f"<p>{text}</p>", entry_day=entry_day, date=date or days.day_anchor(entry_day),
    )
    db.add(entry)
    db.commit()
    db.add(models.FeedbackReport(
        journal_entry_id=entry.id, mood_score=mood, sentiment=sentiment, grammar_score=8, word_count=3,
        repetitive_wording={"words": ["walk"]}, cognition_data={"fogOrAttention": True},
    ))
    db.commit()
    return entry


def _moved_entry(db, **kwargs):
    """An entry whose timestamp is five days away from the day it was written for."""
    return _entry(db, UTC_DAY, date=datetime(2026, 12, 18, 12), **kwargs)


def _assert_views_report(client, day, tz_offset):
    streak = client.get(f"/api/entries/streak?tz_offset={tz_offset}").json()
    assert streak == {"streak": 1, "wroteToday": True}

    mind_days = client.get(f"/api/focus/overview?tz_offset={tz_offset}").json()["mind"]["days"]
    assert [d["date"] for d in mind_days if d["fog"]] == [day]

    data = client.get(f"/api/insights?range=week&tz_offset={tz_offset}").json()
    assert data["summary"]["currentStreak"] == 1
    assert [p["date"] for p in data["patterns"]["last28"] if p["hasEntry"]] == [day]
    assert [t["date"] for t in data["timeline"]] == [day]
    assert [h["date"] for h in data["writingStyle"]["highlights"]] == [day]
    assert data["targets"]["daily_words"]["current"] == 3


@pytest.mark.parametrize("day, tz_offset", [(LOCAL_DAY, 780), (UTC_DAY, -600)])
def test_an_entry_written_today_counts_today(client, db_session, day, tz_offset):
    _entry(db_session, day)
    _assert_views_report(client, day, tz_offset)


def test_streak_focus_and_insights_follow_the_entry_day_not_the_timestamp(client, db_session):
    _moved_entry(db_session)
    _assert_views_report(client, UTC_DAY, 0)


def test_search_labels_and_filters_by_the_entry_day(client, db_session):
    _moved_entry(db_session)
    result = client.get(f"/api/entries/search?date_from={UTC_DAY}&date_to={UTC_DAY}").json()["results"]
    assert [(r["date"], r["displayDate"]) for r in result] == [(UTC_DAY, "December 23, 2026")]
    assert client.get("/api/entries/search?date_to=2026-12-18").json()["total"] == 0
    assert client.get("/api/entries/search?date_from=2026-12-3").json()["total"] == 1  # unpadded day
    for bad in ("date_from=soon", "date_to=2026-13-01"):
        assert client.get(f"/api/entries/search?{bad}").status_code == 422


def test_on_this_day_matches_the_entry_day(client, db_session):
    _entry(db_session, "2026-12-16", date=datetime(2026, 12, 14, 12))  # a week before today
    memories = client.get("/api/entries/on-this-day").json()["memories"]
    assert [(m["label"], m["date"]) for m in memories] == [("1 week ago", "December 16, 2026")]


def test_bright_spot_is_labelled_with_the_entry_day(client, db_session):
    _entry(db_session, "2026-12-10", date=datetime(2026, 12, 8, 12))
    spot = client.get("/api/entries/bright-spot").json()
    assert (spot["date"], spot["displayDate"]) == ("2026-12-10", "December 10, 2026")


def test_echo_is_labelled_with_the_entry_day(client, db_session):
    _entry(db_session, UTC_DAY)
    _entry(db_session, "2026-11-30", date=datetime(2026, 12, 1, 12))
    assert client.get("/api/entries/echoes").json()["echo"]["date"] == "November 30, 2026"


# 17:00 on the 23rd for someone ten hours behind UTC, where it is already the 24th.
WEST_NOW = datetime(2026, 12, 24, 3)


@pytest.fixture()
def west_of_utc(monkeypatch):
    monkeypatch.setattr(FrozenDatetime, "utcnow", classmethod(lambda cls: WEST_NOW))
    monkeypatch.setattr(days, "utc_today", lambda: "2026-12-24")


def test_on_this_day_looks_back_from_the_viewers_day(client, db_session, west_of_utc):
    _entry(db_session, "2026-12-16", text="a week before the 23rd")
    _entry(db_session, "2026-12-17", text="a week before the 24th")

    def previews(query=""):
        return [m["preview"] for m in client.get(f"/api/entries/on-this-day{query}").json()["memories"]]

    assert previews("?date=2026-12-23") == ["a week before the 23rd"]
    assert previews() == ["a week before the 24th"]
    assert client.get("/api/entries/on-this-day?date=today").status_code == 422


def test_bright_spot_is_from_before_the_viewers_day(client, db_session, west_of_utc):
    _entry(db_session, "2026-12-23")
    assert client.get("/api/entries/bright-spot?date=2026-12-23").json() == {"found": False}
    assert client.get("/api/entries/bright-spot").json()["date"] == "2026-12-23"
    assert client.get("/api/entries/bright-spot?date=today").status_code == 422


def test_chat_knows_the_viewers_day_and_the_week_before_it(client, db_session, monkeypatch, west_of_utc):
    _entry(db_session, "2026-12-16")
    _entry(db_session, "2026-12-15")
    prompts = []

    def stream(messages, **kwargs):
        prompts.append(messages[0]["content"])
        yield "ok"

    monkeypatch.setattr(chat, "get_router", lambda prefs=None: SimpleNamespace(stream=stream))
    monkeypatch.setattr(chat, "search_memories", lambda **kwargs: "")

    def ask(**body):
        response = client.post("/api/chat", json={"question": "Am I well?", **body})
        return [s["date"] for s in json.loads(response.text.split("\n", 1)[0])["sources"]]

    assert ask(date="2026-12-23") == ["2026-12-16"] and "Today is December 23, 2026." in prompts[-1]
    assert ask() == [] and "Today is December 24, 2026." in prompts[-1]
    assert client.post("/api/chat", json={"question": "Am I well?", "date": "today"}).status_code == 422


def test_chat_shows_and_prompts_with_the_entry_day(client, db_session, monkeypatch):
    _moved_entry(db_session)
    prompts = []

    def stream(messages, **kwargs):
        prompts.append(messages[0]["content"])
        yield "ok"

    monkeypatch.setattr(chat, "get_router", lambda prefs=None: SimpleNamespace(stream=stream))
    monkeypatch.setattr(chat, "search_memories", lambda **kwargs: "")
    response = client.post("/api/chat", json={"question": "How was my walk?"})
    source = json.loads(response.text.split("\n", 1)[0])["sources"][0]
    assert (source["date"], source["displayDate"]) == (UTC_DAY, "December 23, 2026")
    assert "[December 23, 2026 (mood 9/10)]" in prompts[0]


@pytest.mark.parametrize("body, day", [({"date": LOCAL_DAY}, LOCAL_DAY), ({}, UTC_DAY)])
def test_calm_session_attaches_to_the_entry_of_the_sent_day(client, db_session, monkeypatch, body, day):
    written = {d: _entry(db_session, d).id for d in (UTC_DAY, LOCAL_DAY)}
    monkeypatch.setattr(calm, "_safe_memories", lambda user_id, text, preferences: "")
    monkeypatch.setattr(calm, "build_reset_plan", lambda *args: (dict(calm.GENERIC_PLAN), {}))
    session = client.post("/api/calm/sessions", json=body).json()["session"]
    assert session["entryId"] == written[day]


def test_calm_session_rejects_a_malformed_day(client):
    assert client.post("/api/calm/sessions", json={"date": "tomorrow"}).status_code == 422


class _ReviewRouter:
    """Another request commits a preference while the model is still answering."""

    def __init__(self, db):
        self.db = db
        self.messages = None

    def structured(self, schema, messages, **kwargs):
        self.messages = messages
        other = sessionmaker(bind=self.db.get_bind())()
        user = other.get(models.User, TEST_USER)
        user.preferences = {**user.preferences, "theme": "dark"}
        other.commit()
        other.close()
        parsed = schema(
            narrative="n", winsOfTheWeek=[], challenges=[], recurringThemes=[], moodArc="m", nextWeekFocus="f",
        )
        return SimpleNamespace(parsed=parsed, provenance="fake")


def test_weekly_review_names_entry_days_and_keeps_preferences_changed_meanwhile(client, db_session, monkeypatch):
    _moved_entry(db_session)
    _entry(db_session, "2026-12-22")
    router = _ReviewRouter(db_session)
    monkeypatch.setattr(insights, "get_router", lambda prefs=None: router)

    assert client.get("/api/insights/weekly-review").status_code == 200

    assert "### Wednesday Dec 23" in router.messages[1]["content"]
    db_session.expire_all()
    preferences = db_session.get(models.User, TEST_USER).preferences
    assert preferences["theme"] == "dark"
    assert preferences["weekly_review_cache"]["data"]["narrative"] == "n"


def test_weekly_review_without_a_model_shows_a_calm_message(client, db_session, monkeypatch, capsys):
    _entry(db_session, UTC_DAY)
    _entry(db_session, "2026-12-22")

    def structured(*args, **kwargs):
        raise LLMUnavailable("connection refused")

    monkeypatch.setattr(insights, "get_router", lambda prefs=None: SimpleNamespace(structured=structured))
    response = client.get("/api/insights/weekly-review")
    assert response.status_code == 503
    assert response.json()["detail"] == "The AI model is not available right now. Try again in a moment."
    assert "connection refused" in capsys.readouterr().out


@pytest.mark.parametrize("now, tz_offset, today, yesterday", [
    (datetime(2026, 12, 24, 3), -600, "2026-12-23", "2026-12-22"),  # 17:00 local, UTC already on the next day
    (datetime(2026, 12, 23, 20), 780, "2026-12-24", "2026-12-23"),  # 09:00 local, UTC still on the day before
])
def test_the_day_range_is_the_viewers_own_day(client, db_session, monkeypatch, now, tz_offset, today, yesterday):
    monkeypatch.setattr(FrozenDatetime, "utcnow", classmethod(lambda cls: now))
    _entry(db_session, today, mood=8)
    _entry(db_session, yesterday, mood=5)

    data = client.get(f"/api/insights?range=day&tz_offset={tz_offset}").json()

    assert [t["date"] for t in data["timeline"]] == [today]
    assert data["targets"]["daily_words"]["current"] == 3
    assert data["summary"]["moodTrend"] == 3.0
    assert (data["wellbeing"]["entries"], data["wellbeing"]["previousEntries"]) == (1, 1)


def test_deleted_entries_do_not_count_in_the_mood_trend(client, db_session):
    _entry(db_session, UTC_DAY, mood=8)
    _entry(db_session, "2026-12-13", mood=6)
    deleted = _entry(db_session, "2026-12-12", mood=1)
    deleted.is_deleted = True
    db_session.commit()
    assert client.get("/api/insights?range=week").json()["summary"]["moodTrend"] == 2.0


def test_timeline_and_weekly_review_run_in_entry_day_order(client, db_session, monkeypatch):
    _entry(db_session, "2026-12-22", date=datetime(2026, 12, 18, 12))   # the later day has the earlier timestamp
    _entry(db_session, "2026-12-20", date=datetime(2026, 12, 21, 12))
    router = _ReviewRouter(db_session)
    monkeypatch.setattr(insights, "get_router", lambda prefs=None: router)

    timeline = client.get("/api/insights?range=week").json()["timeline"]
    assert [t["date"] for t in timeline] == ["2026-12-20", "2026-12-22"]

    assert client.get("/api/insights/weekly-review").status_code == 200
    headings = [line for line in router.messages[1]["content"].splitlines() if line.startswith("###")]
    assert [h.split(" (")[0] for h in headings] == ["### Sunday Dec 20", "### Tuesday Dec 22"]
