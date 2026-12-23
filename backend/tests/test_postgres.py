"""The migration and the row locks on a real PostgreSQL, where SQLite cannot stand in for it.

Skipped unless TEST_POSTGRES_URL names a server on which databases may be created, for example
postgresql://postgres:test@localhost:5432/postgres. Each test gets a database of its own.
"""
import json
import logging.config
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import database
import entry_migration
import models
import rate_limit
import run_migrations
import server_settings
from database import get_db
from ownership import lock_owner_choice
from routers import analyze, auth, entries, users
from startup import run_startup

SERVER_URL = os.getenv("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not SERVER_URL, reason="TEST_POSTGRES_URL is not set")

BACKEND_DIR = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
DAY = "2026-12-20"


def at(hour):
    return datetime(2026, 12, 20, hour)


# ── Databases ───────────────────────────────────────────────────────────────

@pytest.fixture()
def new_database():
    """Makes empty databases, and drops them after the test."""
    server = sa.create_engine(SERVER_URL, isolation_level="AUTOCOMMIT")
    made = []

    def make():
        name = f"notebook_test_{uuid.uuid4().hex}"
        with server.connect() as c:
            c.execute(text(f"create database {name}"))
        # The timeouts turn a deadlock into a failed test.
        engine = sa.create_engine(
            sa.make_url(SERVER_URL).set(database=name),
            connect_args={"options": "-c lock_timeout=15s -c statement_timeout=20s"},
        )
        made.append((name, engine))
        return engine

    yield make
    for name, engine in made:
        engine.dispose()
        with server.connect() as c:
            c.execute(text(f"drop database {name} with (force)"))
    server.dispose()


@pytest.fixture()
def migrate(monkeypatch):
    """run_migrations() as the app runs it at startup, on the given database."""
    monkeypatch.setattr(logging.config, "fileConfig", lambda *args, **kwargs: None)  # would outlive the test

    def run(engine):
        monkeypatch.setattr(database, "engine", engine)
        monkeypatch.setattr(run_migrations, "engine", engine)
        run_migrations.run_migrations()

    return run


def alembic_config():
    config = Config(BACKEND_DIR / "alembic.ini")
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return config


def load(engine, fixture):
    with engine.begin() as c:
        c.exec_driver_sql((FIXTURES / fixture).read_text(encoding="utf-8"))


def add_user(conn, id, **values):
    """Insert only the named columns, as every version of the app can."""
    row = {"id": id, "email": f"{id}@example.com", "password": "x", **values}
    conn.execute(sa.table("users", *map(sa.column, row)).insert().values(row))


def add_entry(conn, id, content, **values):
    """Insert only the named columns, which every version of the table has."""
    row = {"id": id, "user_id": "user-1", "content": content, "date": at(12), "created_at": at(8), "updated_at": at(8),
           "is_deleted": False, **values}
    types = models.JournalEntry.__table__.c
    conn.execute(sa.table("journal_entries", *(sa.column(name, types[name].type) for name in row)).insert().values(row))


def rows(engine, sql):
    with engine.connect() as c:
        return [tuple(row) for row in c.execute(text(sql))]


def schema(engine, *tables):
    """Columns, indexes and constraints of the named tables, or of all, without the order of the columns."""
    found = {
        "columns": rows(engine, """
            select table_name, column_name, data_type, character_maximum_length, is_nullable, column_default
            from information_schema.columns where table_schema = 'public' order by 1, 2"""),
        "indexes": rows(engine, "select tablename, indexname, indexdef from pg_indexes where schemaname = 'public' order by 1, 2"),
        "constraints": rows(engine, """
            select conrelid::regclass::text, conname, pg_get_constraintdef(oid) from pg_constraint
            where connamespace = 'public'::regnamespace order by 1, 2"""),
    }
    return {kind: [row for row in found[kind] if not tables or row[0] in tables] for kind in found}


def everything(engine):
    """The whole database: its schema and every row."""
    tables = [name for (name,) in rows(engine, "select tablename from pg_tables where schemaname = 'public' order by 1")]
    return schema(engine), {table: rows(engine, f"select * from {table} order by 1") for table in tables}


# ── Migrating ───────────────────────────────────────────────────────────────

TEXTS = {
    "morning": "<p>सुबह की चाय, naïve café 🙂</p>",
    "evening": "<p>100% \\ 'quoted' \"double\" %(id)s :name</p>\n<p>second line</p>",
    "never-updated": "<p>no updated_at</p>",
    "undated": "<p>no date</p>",
    "no-times": "<p>no time at all</p>",
    "unknown": "<p>is_deleted is NULL</p>",
    "deleted": "<p>thrown away</p>",
    "other-writer": "<p>someone else's day</p>",
}
TEXTS["copy"] = TEXTS["evening"]


@pytest.fixture()
def old_database(new_database):
    """A database at revision 0009 in which user-1 has five live entries for one day, two of them the same."""
    engine = new_database()
    load(engine, "schema_0009.sql")
    with engine.begin() as c:
        c.execute(text("create table alembic_version (version_num varchar(32) constraint alembic_version_pkc primary key)"))
        c.execute(text("insert into alembic_version values ('0009')"))
        add_user(c, "user-1")
        add_user(c, "user-2")
        add_entry(c, "morning", TEXTS["morning"], updated_at=at(9))
        add_entry(c, "evening", TEXTS["evening"], updated_at=at(21))
        add_entry(c, "never-updated", TEXTS["never-updated"], updated_at=None, created_at=at(7))
        add_entry(c, "undated", TEXTS["undated"], date=None, created_at=at(6), updated_at=at(10))
        add_entry(c, "no-times", TEXTS["no-times"], date=None, created_at=None, updated_at=None)
        add_entry(c, "unknown", TEXTS["unknown"], is_deleted=None, updated_at=at(22))
        add_entry(c, "deleted", TEXTS["deleted"], is_deleted=True, updated_at=at(23), deleted_at=at(23))
        add_entry(c, "other-writer", TEXTS["other-writer"], user_id="user-2")
        add_entry(c, "copy", TEXTS["copy"], updated_at=at(20))
        c.execute(sa.insert(models.FeedbackReport.__table__).values(
            id="report", journal_entry_id="morning", mood_score=8, topics=["चाय"], created_at=at(9)))
    return engine


def test_migrating_an_old_database_keeps_every_word(old_database, migrate):
    before = datetime.utcnow().date().isoformat()
    migrate(old_database)
    today = {before, datetime.utcnow().date().isoformat()}

    assert dict(rows(old_database, "select id, content from journal_entries")) == TEXTS
    assert set(rows(old_database, "select id from journal_entries where is_deleted = false")) == {
        ("evening",), ("no-times",), ("other-writer",)}
    assert rows(old_database, "select entry_id, content, version, reason, created_at from entry_revisions order by created_at") == [
        ("evening", TEXTS["never-updated"], 0, "merge", at(7)),
        ("evening", TEXTS["morning"], 0, "merge", at(9)),
        ("evening", TEXTS["undated"], 0, "merge", at(10)),
    ]
    stored_days = dict(rows(old_database, "select id, entry_day from journal_entries"))
    assert stored_days.pop("no-times") in today
    assert set(stored_days.values()) == {DAY}
    assert rows(old_database, "select id, is_deleted, deleted_at from journal_entries where id in ('unknown', 'deleted') order by id") == [
        ("deleted", True, at(23)), ("unknown", None, None)]
    assert rows(old_database, "select id, journal_entry_id, mood_score, topics from feedback_reports") == [
        ("report", "morning", 8, ["चाय"])]


@pytest.mark.parametrize("server_zone", ["Pacific/Kiritimati", "Pacific/Pago_Pago"])
def test_the_previous_version_can_still_save(old_database, migrate, server_zone):
    """Its inserts leave out the two new columns. At any moment, one of these zones is on another day than UTC."""
    migrate(old_database)
    with old_database.begin() as c:
        c.execute(text(f"set time zone '{server_zone}'"))
        before = datetime.utcnow().date().isoformat()
        add_entry(c, "later", "written after going back", user_id="user-2")
        after = datetime.utcnow().date().isoformat()
    [(day, version)] = rows(old_database, "select entry_day, version from journal_entries where id = 'later'")
    assert before <= day <= after
    assert version == 1


def test_old_entries_get_the_day_of_the_diary_time_zone(new_database, migrate, monkeypatch):
    monkeypatch.setenv("DIARY_TIMEZONE", "Asia/Kolkata")
    engine = new_database()
    load(engine, "schema_0009.sql")
    with engine.begin() as c:
        add_user(c, "user-1")
        add_entry(c, "night", "02:00 on the 20th", date=datetime(2026, 12, 19, 20, 30))
        add_entry(c, "past-day", "written later, for the 18th", date=datetime(2026, 12, 18, 12))
    migrate(engine)
    assert rows(engine, "select id, entry_day from journal_entries order by id") == [
        ("night", "2026-12-20"), ("past-day", "2026-12-18")]


def test_an_unknown_time_zone_changes_nothing(old_database, migrate, monkeypatch):
    before = everything(old_database)
    monkeypatch.setenv("DIARY_TIMEZONE", "Asia/Kolkatta")
    with pytest.raises(ValueError, match="'Asia/Kolkatta' is not a known time zone"):
        migrate(old_database)
    assert everything(old_database) == before

    monkeypatch.setenv("DIARY_TIMEZONE", "Asia/Kolkata")
    migrate(old_database)
    assert run_migrations.schema_problems(old_database) == []


def test_a_migrated_database_matches_a_fresh_one(old_database, new_database, migrate):
    migrate(old_database)
    fresh = new_database()
    migrate(fresh)
    assert schema(old_database) == schema(fresh)
    assert run_migrations.schema_problems(old_database) == []


def test_migrating_again_changes_nothing(old_database, migrate):
    migrate(old_database)
    before = everything(old_database)
    migrate(old_database)
    assert everything(old_database) == before

    # And when the revision itself runs a second time.
    command.stamp(alembic_config(), "0009")
    migrate(old_database)
    assert everything(old_database) == before


@pytest.fixture()
def database_at_0010(new_database, migrate, monkeypatch):
    """A database that the previous version of the app left behind, with two accounts."""
    engine = new_database()
    load(engine, "schema_0009.sql")
    monkeypatch.setattr(database, "engine", engine)
    command.stamp(alembic_config(), "0009")
    command.upgrade(alembic_config(), "0010")
    with engine.begin() as c:
        add_user(c, "user-1", name="पहला")
        add_user(c, "user-2")
        add_entry(c, "evening", TEXTS["evening"], entry_day=DAY, version=3)
    return engine


ACCOUNTS = "select id, email, password, name, role, session_epoch, created_at from users order by id"


def test_accounts_from_the_previous_version_become_members(database_at_0010, new_database, migrate):
    assert len(run_migrations.schema_problems(database_at_0010)) == 3
    migrate(database_at_0010)
    assert run_migrations.schema_problems(database_at_0010) == []
    assert rows(database_at_0010, ACCOUNTS) == [
        ("user-1", "user-1@example.com", "x", "पहला", "member", 0, None), ("user-2", "user-2@example.com", "x", None, "member", 0, None)]
    assert rows(database_at_0010, "select id, content, version from journal_entries") == [("evening", TEXTS["evening"], 3)]
    fresh = new_database()
    migrate(fresh)
    assert schema(database_at_0010) == schema(fresh)


def test_the_owner_revision_twice_and_down_and_up_again(database_at_0010, migrate):
    before = everything(database_at_0010)
    migrate(database_at_0010)
    migrated = everything(database_at_0010)
    command.stamp(alembic_config(), "0010")
    migrate(database_at_0010)
    assert everything(database_at_0010) == migrated

    command.downgrade(alembic_config(), "0010")
    assert everything(database_at_0010) == before
    migrate(database_at_0010)
    assert everything(database_at_0010) == migrated


def test_the_previous_version_can_still_create_accounts(database_at_0010, migrate):
    """Its inserts leave out the new columns."""
    migrate(database_at_0010)
    with database_at_0010.begin() as c:
        add_user(c, "user-3")
    assert rows(database_at_0010, ACCOUNTS)[2] == ("user-3", "user-3@example.com", "x", None, "member", 0, None)


def test_a_fresh_database_is_ready_to_use(new_database, migrate):
    engine = new_database()
    migrate(engine)
    assert rows(engine, "select version_num from alembic_version") == [("0011",)]
    assert run_migrations.schema_problems(engine) == []
    with engine.begin() as c:
        add_user(c, "user-1")
    assert save(client(engine), "<p>first words</p>", base=0).status_code == 200


def test_a_database_older_than_alembic(new_database, migrate):
    """One on which the script that added soft deletion never ran, so all its entries are live."""
    engine = new_database()
    load(engine, "schema_before_alembic.sql")
    with engine.begin() as c:
        c.execute(text("alter table journal_entries drop column is_deleted, drop column deleted_at"))
        add_user(c, "user-1")
        for id, hour in (("morning", 9), ("evening", 21)):
            c.execute(text("insert into journal_entries (id, user_id, content, date, updated_at) values (:id, 'user-1', :content, :date, :date)"),
                      {"id": id, "content": TEXTS[id], "date": at(hour)})
    migrate(engine)

    assert rows(engine, "select version_num from alembic_version") == [("0011",)]
    assert run_migrations.schema_problems(engine) == []
    assert rows(engine, "select id, content from journal_entries where is_deleted = false") == [("evening", TEXTS["evening"])]
    assert rows(engine, "select content from entry_revisions") == [(TEXTS["morning"],)]
    fresh = new_database()
    migrate(fresh)
    expected = schema(fresh, "entry_revisions", "journal_entries")
    # Revision 0002 gives this column a default that the models do not have.
    expected["columns"] = [(*row[:5], "false") if row[1] == "is_deleted" else row for row in expected["columns"]]
    assert schema(engine, "entry_revisions", "journal_entries") == expected


@pytest.mark.parametrize("tables", ["current", "schema_0009.sql", "schema_v0_0_1.sql"])
def test_tables_without_a_revision_reach_the_current_schema(new_database, migrate, tables):
    """An install that stopped before the revision was noted, one that has the indexes of 0005, and the first release."""
    engine = new_database()
    current = tables == "current"
    if current:
        models.Base.metadata.create_all(bind=engine)
    else:
        load(engine, tables)
    with engine.begin() as c:
        add_user(c, "user-1")
        add_entry(c, "evening", TEXTS["evening"], updated_at=at(21), **({"entry_day": DAY, "version": 1} if current else {}))
        if not current:
            add_entry(c, "morning", TEXTS["morning"], updated_at=at(9))
        c.execute(text("insert into feedback_reports (id, journal_entry_id, mood_score) values ('report', 'evening', 8)"))
    migrate(engine)

    assert rows(engine, "select version_num from alembic_version") == [("0011",)]
    assert run_migrations.schema_problems(engine) == []
    assert rows(engine, "select id, content, entry_day from journal_entries where is_deleted = false") == [
        ("evening", TEXTS["evening"], DAY)]
    assert rows(engine, "select content from entry_revisions") == ([] if current else [(TEXTS["morning"],)])
    assert rows(engine, "select id, journal_entry_id, mood_score from feedback_reports") == [("report", "evening", 8)]

    fresh = new_database()
    migrate(fresh)
    checked = ("journal_entries", "entry_revisions", "decisions") if tables == "schema_v0_0_1.sql" else ()
    assert schema(engine, *checked) == schema(fresh, *checked)


def test_a_migration_that_fails_halfway_leaves_the_database_as_it_was(old_database, migrate, monkeypatch):
    before = everything(old_database)
    with monkeypatch.context() as broken:
        # The days are filled in but not merged, so PostgreSQL refuses the unique index, the last step.
        broken.setattr(entry_migration, "dedupe_live_entries", lambda conn: 0)
        with pytest.raises(IntegrityError, match="uq_journal_entries_user_day_live"):
            migrate(old_database)
    assert everything(old_database) == before
    assert len(run_migrations.schema_problems(old_database)) == 6

    migrate(old_database)
    assert run_migrations.schema_problems(old_database) == []


def test_a_lock_that_stays_is_named_and_nothing_changes(old_database, migrate, monkeypatch, capsys):
    before = everything(old_database)
    impatient = sa.create_engine(old_database.url, connect_args={"options": "-c lock_timeout=100ms"})
    monkeypatch.setattr(database, "engine", impatient)
    monkeypatch.setattr(run_migrations, "engine", impatient)
    monkeypatch.setattr(run_migrations.time, "sleep", lambda seconds: None)
    with old_database.connect() as holder:
        holder.execute(text("select 1 from journal_entries"))  # an open transaction is enough to block ALTER TABLE
        run_migrations.migrate_on_startup()
    impatient.dispose()
    out = capsys.readouterr().out
    assert out.count("Trying again") == 3
    assert "LockNotAvailable: canceling statement due to lock timeout" in out
    assert everything(old_database) == before


# ── Requests that overlap ───────────────────────────────────────────────────

@pytest.fixture()
def engine(new_database):
    engine = new_database()
    models.Base.metadata.create_all(bind=engine)
    with engine.begin() as c:
        add_user(c, "user-1")
    return engine


def client(engine, before_commit=None, after_flush=None, user_id="user-1", loaded=False):
    """The API for one person who is signed in, with a database session per request as in the app.
    With `loaded`, that session already holds the account when the route starts."""
    def session():
        with Session(engine, autoflush=False) as db:
            if before_commit:
                event.listen(db, "before_commit", before_commit)
            if after_flush:
                event.listen(db, "after_flush", after_flush)
            if loaded:
                db.info["account"] = db.get(models.User, user_id)  # held here, or the session would forget it
            yield db

    app = FastAPI()
    app.include_router(analyze.router)
    app.include_router(auth.router)
    app.include_router(entries.router)
    app.include_router(users.router)
    app.dependency_overrides[get_db] = session
    return TestClient(app, cookies={"session": auth.create_access_token({"userId": user_id})})


def save(api, content, base):
    return api.post("/api/entries", json={"content": content, "date": DAY, "base_version": base})


def wait_until_blocked(engine, count):
    """Wait until this many connections to the database are waiting for a lock."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        [(waiting,)] = rows(engine, """
            select count(*) from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock'""")
        if waiting == count:
            return
        time.sleep(0.02)
    pytest.fail(f"{waiting} of {count} requests waited for a lock")


def overlapping(engine, lock, *requests):
    """Send the requests at once, holding `lock` until every one of them waits for it."""
    with ThreadPoolExecutor(len(requests)) as pool, engine.connect() as holder:
        holder.execute(text(lock))
        answers = [pool.submit(request) for request in requests]
        wait_until_blocked(engine, len(requests))
        holder.rollback()
        return [answer.result() for answer in answers]


def one_won(answers):
    """The answer that saved and the one that was refused."""
    assert sorted(a.status_code for a in answers) == [200, 409], [a.text for a in answers]
    return sorted(answers, key=lambda a: a.status_code)


def sent(answer):
    return json.loads(answer.request.content)["content"]


def test_two_saves_of_the_same_version(engine):
    assert save(client(engine), "<p>the text both started from</p>", base=0).status_code == 200
    saved, refused = one_won(overlapping(
        engine, "select 1 from journal_entries for update",
        lambda: save(client(engine), "<p>one browser</p>", base=1),
        lambda: save(client(engine), "<p>another browser</p>", base=1),
    ))
    assert rows(engine, "select content, version from journal_entries") == [(sent(saved), 2)]
    assert saved.json()["version"] == 2
    # The refused browser still has its own text, and is given the one that was stored.
    detail = refused.json()["detail"]
    assert (detail["code"], detail["content"], detail["version"]) == ("stale_entry", sent(saved), 2)
    assert rows(engine, "select content, version from entry_revisions") == [("<p>the text both started from</p>", 1)]


def test_two_first_saves_of_a_day(engine):
    # This lock lets both requests find that the day is empty, and stops both at the insert.
    saved, refused = one_won(overlapping(
        engine, "lock table journal_entries in share mode",
        lambda: save(client(engine), "<p>one browser</p>", base=0),
        lambda: save(client(engine), "<p>another browser</p>", base=0),
    ))
    assert rows(engine, "select id, content, version from journal_entries") == [(saved.json()["id"], sent(saved), 1)]
    detail = refused.json()["detail"]
    assert (detail["code"], detail["content"], detail["version"]) == ("stale_entry", sent(saved), 1)


def test_a_save_that_waits_for_a_delete_starts_a_new_entry(engine):
    old_id = save(client(engine), "<p>deleted in another tab</p>", base=0).json()["id"]
    deleted, finish = threading.Event(), threading.Event()

    def pause(session):
        session.flush()
        deleted.set()
        finish.wait(10)

    with ThreadPoolExecutor(2) as pool:
        deleting = pool.submit(client(engine, before_commit=pause).delete, f"/api/entries/{old_id}")
        try:
            assert deleted.wait(10)
            saving = pool.submit(save, client(engine), "<p>still being written</p>", 1)
            wait_until_blocked(engine, 1)
        finally:
            finish.set()
        assert deleting.result().status_code == 200
        saved = saving.result()

    assert saved.status_code == 200, saved.text
    assert saved.json()["id"] != old_id
    assert rows(engine, "select id, content, version from journal_entries where is_deleted = false") == [
        (saved.json()["id"], "<p>still being written</p>", 2)]
    assert rows(engine, "select id, content from journal_entries where is_deleted = true") == [
        (old_id, "<p>deleted in another tab</p>")]


def test_two_preference_patches_both_survive(engine):
    def patch(key, value):
        return client(engine).patch("/api/users/me/preferences", json={"set": {key: value}})

    answers = overlapping(
        engine, "select 1 from users for update", lambda: patch("theme", "dark"), lambda: patch("goal", 300))
    assert [a.status_code for a in answers] == [200, 200]
    assert rows(engine, "select preferences from users") == [({"theme": "dark", "goal": 300},)]


@pytest.mark.parametrize("change", [
    lambda api: api.patch("/api/users/me/preferences", json={"set": {"theme": "dark"}}),
    lambda api: api.put("/api/users/me", json={"preferences": {"theme": "dark"}}),
    lambda api: api.post("/api/users/checkin", json={"mood": 7, "date": DAY}),
    lambda api: api.patch(f"/api/energy/actions/one?date={DAY}"),
], ids=["one setting", "the whole profile", "mood check-in", "energy action"])
def test_a_change_made_while_a_request_waits_survives_it(engine, change):
    """The request read the account before it waited for the lock, and must not write that copy back."""
    actions = {f"energy_micro_actions_{DAY}": {"actions": [{"id": "one", "completed": False}]}}
    store = text("update users set preferences = cast(:preferences as json)")
    with engine.begin() as c:
        c.execute(store, {"preferences": json.dumps(actions)})
    with ThreadPoolExecutor(1) as pool, engine.connect() as other:
        other.execute(text("select 1 from users for update"))
        answer = pool.submit(change, client(engine, loaded=True))
        wait_until_blocked(engine, 1)
        other.execute(store, {"preferences": json.dumps(actions | {"mind_guide": "written meanwhile"})})
        other.commit()
        assert answer.result().status_code == 200, answer.result().text
    [(preferences,)] = rows(engine, "select preferences from users")
    assert preferences["mind_guide"] == "written meanwhile"
    assert preferences != actions | {"mind_guide": "written meanwhile"}  # and the request's own change is there


def test_two_people_registering_at_once_make_one_owner(new_database, monkeypatch):
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_DISABLED", True)
    monkeypatch.delenv("OWNER_EMAIL", raising=False)
    engine = new_database()
    models.Base.metadata.create_all(bind=engine)

    def register(name):
        return client(engine).post("/api/auth/register", json={"email": f"{name}@example.com", "password": "secret1", "name": name})

    # This lock lets a request find that there are no accounts, and stops it at the insert.
    answers = overlapping(engine, "lock table users in share mode", lambda: register("a"), lambda: register("b"))
    assert [a.status_code for a in answers] == [201, 201]
    assert sorted(rows(engine, "select role from users")) == [("member",), ("owner",)]


def test_two_people_registering_at_once_while_signup_is_closed(new_database, monkeypatch):
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_DISABLED", True)
    monkeypatch.setenv("ALLOW_REGISTRATION", "false")
    monkeypatch.delenv("OWNER_EMAIL", raising=False)
    engine = new_database()
    models.Base.metadata.create_all(bind=engine)

    def register(name):
        return client(engine).post("/api/auth/register", json={"email": f"{name}@example.com", "password": "secret1", "name": name})

    answers = overlapping(engine, "lock table users in share mode", lambda: register("a"), lambda: register("b"))
    assert sorted(a.status_code for a in answers) == [201, 403]
    assert rows(engine, "select role from users") == [("owner",)]


@pytest.mark.parametrize("order, answers", [(("boss", "other"), [201, 201]), (("other", "boss"), [403, 201])])
def test_the_named_owner_registering_at_the_same_moment_as_someone_else(new_database, monkeypatch, order, answers):
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_DISABLED", True)
    monkeypatch.setenv("OWNER_EMAIL", "Boss@example.com")
    engine = new_database()
    models.Base.metadata.create_all(bind=engine)

    def register(name):
        return client(engine).post("/api/auth/register", json={"email": f"{name}@example.com", "password": "secret1", "name": name})

    with ThreadPoolExecutor(2) as pool, Session(engine) as holder:
        lock_owner_choice(holder)
        sent = []
        for waiting, name in enumerate(order, start=1):  # they get the lock in the order in which they ask for it
            sent.append(pool.submit(register, name))
            wait_until_blocked(engine, waiting)
        holder.rollback()
        assert [answer.result().status_code for answer in sent] == answers
    assert rows(engine, "select email from users where role = 'owner'") == [("boss@example.com",)]


def test_two_look_alike_addresses_at_the_same_moment(engine, monkeypatch):
    """One person signs up with the address that another is changing theirs to."""
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_DISABLED", True)
    monkeypatch.delenv("OWNER_EMAIL", raising=False)

    def register(address):
        return client(engine).post("/api/auth/register", json={"email": address, "password": "secret1", "name": "x"})

    # This lock lets a request look the address up, and stops it when it writes.
    answers = overlapping(engine, "lock table users in share mode",
                          lambda: register("New@example.com"), lambda: register("new@example.com"),
                          lambda: client(engine).put("/api/users/me", json={"email": " new@example.com"}))
    assert sorted(a.status_code == 201 or a.status_code == 200 for a in answers) == [False, False, True], [a.text for a in answers]
    assert rows(engine, "select count(*) from users where lower(trim(email)) = 'new@example.com'") == [(1,)]


def test_the_next_in_line_changing_their_address_while_the_owner_leaves(engine):
    with engine.begin() as c:
        c.execute(text("update users set role = 'owner'"))
        add_user(c, "user-2")
    deleted, finish = threading.Event(), threading.Event()

    def pause(session, flush_context):
        deleted.set()
        finish.wait(10)

    with ThreadPoolExecutor(2) as pool:
        leaving = pool.submit(client(engine, after_flush=pause, user_id="user-1").delete, "/api/users/me")
        try:
            assert deleted.wait(10)
            changing = pool.submit(client(engine, user_id="user-2").put, "/api/users/me", json={"email": "new@example.com"})
            wait_until_blocked(engine, 1)
        finally:
            finish.set()
        assert [leaving.result().status_code, changing.result().status_code] == [200, 200]
    assert rows(engine, "select id, email, role from users") == [("user-2", "new@example.com", "owner")]


def test_the_owner_and_the_next_in_line_leaving_at_once(engine):
    with engine.begin() as c:
        c.execute(text("update users set role = 'owner'"))
        for id, day in (("user-2", 1), ("user-3", 2)):
            add_user(c, id)
            add_entry(c, f"of-{id}", "<p>words</p>", user_id=id, date=datetime(2026, 12, day))

    deleted, finish = threading.Event(), threading.Event()

    def pause(session, flush_context):
        deleted.set()
        finish.wait(10)

    with ThreadPoolExecutor(2) as pool:
        next_in_line = pool.submit(client(engine, after_flush=pause, user_id="user-2").delete, "/api/users/me")
        try:
            assert deleted.wait(10)
            owner = pool.submit(client(engine, user_id="user-1").delete, "/api/users/me")
            wait_until_blocked(engine, 1)
        finally:
            finish.set()
        assert [next_in_line.result().status_code, owner.result().status_code] == [200, 200]
    assert rows(engine, "select id, role from users") == [("user-3", "owner")]


# ── Server settings ─────────────────────────────────────────────────────────

def test_server_settings_are_saved_changed_and_removed(engine, monkeypatch):
    monkeypatch.delenv("LOCAL_LLM_API_KEY", raising=False)

    def update(**changes):
        with Session(engine, autoflush=False) as db:
            server_settings.update(db, **{"set_": {}, "unset": [], "secrets": {}, "user_id": "user-1", **changes})

    values = {"cloud_base_url": "https://openrouter.ai/api/v1", "local_default": True, "embedding_dims": 768, "price_in_per_m": 0.5}
    update(set_=values, secrets={"cloud_api_key": "sk-one", "local_api_key": "sk-local"})
    update(set_={"embedding_dims": 1024}, unset=["price_in_per_m"], secrets={"cloud_api_key": "sk-two", "local_api_key": None})

    server_settings.reset()
    with Session(engine) as db:
        settings = server_settings.load(db)
    assert (settings.cloud_base_url, settings.local_default, settings.embedding_dims) == ("https://openrouter.ai/api/v1", True, 1024)
    assert (settings.cloud_api_key, settings.local_api_key) == ("sk-two", None)
    assert rows(engine, "select key from server_settings order by key") == [("cloud_base_url",), ("embedding_dims",), ("local_default",)]
    assert rows(engine, "select name, host from server_secrets") == [("cloud_api_key", "https://openrouter.ai:443")]


def test_the_start_names_the_owner_and_adopts_their_address(engine, monkeypatch):
    for name in ("OWNER_EMAIL", "LOCAL_LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    with engine.begin() as c:
        c.execute(text("update users set preferences = :own"), {"own": json.dumps({"ai_mode": "local", "local_llm_base_url": "http://box:8080/v1"})})
    for _ in range(2):
        with Session(engine, autoflush=False) as db:
            run_startup(db)
    assert rows(engine, "select id, role from users") == [("user-1", "owner")]
    assert server_settings.current().local_base_url == "http://box:8080/v1"


def test_the_tokens_of_a_reset_count_for_the_model_that_wrote_it(engine):
    """The model stands inside a JSON column, which every database reads in its own way."""
    with Session(engine) as db:
        for plan in ({"model": {"provider": "local"}}, {"model": {"provider": "cloud"}}, {}, None):
            db.add(models.CalmSession(user_id="user-1", plan=plan, total_tokens=10))
        db.commit()
        usage = analyze.get_user_usage("user-1", db)["usage"]
    assert (usage["local_tokens"], usage["cloud_tokens"]) == (10, 30)
