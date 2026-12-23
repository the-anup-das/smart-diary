"""A page says whose it is (X-Diary-User), so that what it changes cannot land in the account of whoever has signed in since."""
import os
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models
import rate_limit
from database import get_db
from routers import auth, calm, chat, decisions, entries, focus, server, users

SOMEONE_ELSE = {"detail": "Someone else is signed in."}
DIARY = {"entries": [{"id": "e1", "date": "2026-12-01T10:00:00", "content": "<p>A whole diary</p>"}], "openLoops": [], "preferences": {"theme": "dark"}}
CHANGES = [
    ("POST", "/api/users/import", DIARY),
    ("PATCH", "/api/users/me/preferences", {"set": {"ai_mode": "cloud"}}),
    ("PUT", "/api/users/me", {"name": "Not them", "preferences": {"ai_mode": "cloud"}}),
    ("DELETE", "/api/users/me", None),
    ("POST", "/api/users/checkin", {"mood": 2}),
    ("POST", "/api/entries", {"content": "<p>words</p>"}),
    ("POST", "/api/chat", {"question": "How was my week?"}),
    ("POST", "/api/decisions", {"topic": "Move to the sea"}),
    ("POST", "/api/focus/plans", {"behaviour": "gaming"}),
    ("POST", "/api/focus/mind/builders", {"date": "2026-12-01", "builder": "sleep"}),
    ("POST", "/api/calm/sessions", {"source": "manual"}),
    ("PATCH", "/api/server/settings", {"set": {"cloud_model": "other"}}),
    ("POST", "/api/auth/logout-all", None),
]


@pytest.fixture()
def people(monkeypatch):
    """Two accounts in one browser. The second one is signed in now."""
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_DISABLED", True)
    monkeypatch.delenv("OWNER_EMAIL", raising=False)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    with sessionmaker(bind=engine, autoflush=False, autocommit=False)() as db:
        app = FastAPI()
        for module in (auth, calm, chat, decisions, entries, focus, server, users):
            app.include_router(module.router)
        app.dependency_overrides[get_db] = lambda: db
        browser = TestClient(app)
        first, second = (browser.post("/api/auth/register", json={"email": f"{name}@x.io", "password": "secret1", "name": name}).json()["userId"]
                         for name in ("ada", "bob"))
        yield browser, db, first, second
    engine.dispose()


def everything(db):
    db.rollback()
    db.expire_all()
    return {table.name: sorted(map(repr, db.execute(table.select()).fetchall())) for table in models.Base.metadata.sorted_tables}


@pytest.mark.parametrize("method, path, body", CHANGES)
def test_the_page_of_someone_who_is_no_longer_signed_in_changes_nothing(people, method, path, body):
    browser, db, first, second = people
    before = everything(db)
    answer = browser.request(method, path, json=body, headers={"X-Diary-User": first})
    assert (answer.status_code, answer.json()) == (401, SOMEONE_ELSE)
    assert everything(db) == before


@pytest.mark.parametrize("method, path, body", [change for change in CHANGES if change[1] not in ("/api/chat", "/api/server/settings")])
@pytest.mark.parametrize("named", [True, False])
def test_the_right_name_and_an_older_page_without_one_work_as_before(people, method, path, body, named):
    browser, db, first, second = people
    before = everything(db)
    answer = browser.request(method, path, json=body, headers={"X-Diary-User": second} if named else {})
    assert answer.status_code == 200, answer.text
    assert everything(db) != before


def test_a_name_does_not_replace_a_session(people):
    browser, db, first, second = people
    browser.cookies.clear()
    answer = browser.patch("/api/users/me/preferences", json={"set": {"a": 1}}, headers={"X-Diary-User": second})
    assert (answer.status_code, answer.json()) == (401, {"detail": "Unauthorized"})


def test_an_empty_name_is_nobodys(people):
    """As in the `user_id` of an entry. A page that does not know its person leaves the header out."""
    browser, *_ = people
    assert browser.post("/api/users/checkin", json={"mood": 2}, headers={"X-Diary-User": ""}).status_code == 401


ASK_EVERY_ROUTE = """
import re
import main
from fastapi.testclient import TestClient

api = TestClient(main.app, raise_server_exceptions=False)
api.post("/api/auth/register", json={"email": "me@x.io", "password": "secret1", "name": "Me"})
session = api.cookies["session"]
asked = 0
for route in main.app.routes:
    for method in sorted(getattr(route, "methods", None) or ()):
        if route.path.startswith("/api/") and method in ("POST", "PUT", "PATCH", "DELETE"):
            api.cookies.clear()  # one of them signs out
            api.cookies.set("session", session)
            answer = api.request(method, re.sub("{[^}]+}", "none", route.path), headers={"X-Diary-User": "someone-else"})
            asked += 1
            if answer.status_code != 401 or answer.json() != {"detail": "Someone else is signed in."}:
                print("OPEN", method, route.path)
print("asked", asked)
"""

NEEDS_NO_SESSION = {"/api/auth/register", "/api/auth/login", "/api/auth/logout", "/api/auth/forgot-password", "/api/auth/reset-password"}


def test_no_route_that_changes_something_is_left_out(tmp_path):
    result = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", ASK_EVERY_ROUTE], cwd=os.getcwd(), capture_output=True, text=True, timeout=120,
        env={**os.environ, "DATABASE_URL": f"sqlite:///{tmp_path.as_posix()}/diary.db", "RATE_LIMIT_DISABLED": "true", "STT_BASE_URL": "",
             "QDRANT_HOST": "", "OWNER_EMAIL": ""},
    )
    assert result.returncode == 0, result.stderr
    assert {line.split()[2] for line in result.stdout.splitlines() if line.startswith("OPEN")} == NEEDS_NO_SESSION, result.stdout
    assert int(result.stdout.split("asked ")[1]) > 25
