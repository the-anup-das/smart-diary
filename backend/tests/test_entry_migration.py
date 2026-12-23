"""Tests for bringing an existing database to the current schema, above all to one live entry per writer per day, and for
refusing a stale one."""
import logging.config
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.pool import StaticPool

import database
import models
import run_migrations
from entry_migration import backfill_entry_days, dedupe_live_entries, diary_timezone
from run_migrations import ensure_schema_or_exit, schema_problems

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = "2026-12-20"
MORNING = datetime(2026, 12, 20, 9)
EVENING = datetime(2026, 12, 20, 21)
UNIQUE_INDEX = "uq_journal_entries_user_day_live"
USER_COLUMNS = ("role", "session_epoch", "created_at")
SETTINGS_TABLES = ("server_settings", "server_secrets")


# ── Building databases ──────────────────────────────────────────────────────

def add_user(conn, user_id="user-1"):
    """Insert only the named columns, as every version of the app can."""
    row = {"id": user_id, "email": f"{user_id}@example.com", "password": "x"}
    conn.execute(sa.table("users", *map(sa.column, row)).insert().values(row))


def add_entry(conn, id, content, **values):
    """Insert only the named columns, so that no model default fills in what a test leaves out."""
    row = {"id": id, "user_id": "user-1", "content": content, "date": MORNING, "created_at": MORNING,
           "updated_at": MORNING, "is_deleted": False, **values}
    types = models.JournalEntry.__table__.c
    conn.execute(sa.table("journal_entries", *(sa.column(name, types[name].type) for name in row)).insert().values(row))


def add_day_entry(conn, id, content, **values):
    add_entry(conn, id, content, **{"entry_day": DAY, "version": 1, **values})


def make_old_schema(conn):
    """Take away what the models have gained since revision 0009."""
    conn.execute(text(f"drop index {UNIQUE_INDEX}"))
    conn.execute(text("drop index ix_journal_entries_entry_day"))
    conn.execute(text("alter table journal_entries drop column entry_day"))
    conn.execute(text("alter table journal_entries drop column version"))
    conn.execute(text("drop table entry_revisions"))
    for column in USER_COLUMNS:
        conn.execute(text(f"alter table users drop column {column}"))
    for table in SETTINGS_TABLES:
        conn.execute(text(f"drop table {table}"))


def rows(conn, sql):
    return [tuple(row) for row in conn.execute(text(sql))]


def revision_stamps(conn):
    return conn.execute(sa.select(models.EntryRevision.created_at)).scalars().all()


@pytest.fixture()
def engine():
    engine = sa.create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def engine_without_index(engine):
    with engine.begin() as c:
        c.execute(text(f"drop index {UNIQUE_INDEX}"))
    return engine


@pytest.fixture()
def engine_without_role(engine):
    with engine.begin() as c:
        c.execute(text("alter table users drop column role"))
    return engine


@pytest.fixture()
def engine_without_settings_tables(engine):
    with engine.begin() as c:
        for table in SETTINGS_TABLES:
            c.execute(text(f"drop table {table}"))
    return engine


@pytest.fixture()
def empty_conn(engine_without_index):
    with engine_without_index.connect() as c:
        add_user(c)
        add_user(c, "user-2")
        yield c


@pytest.fixture()
def conn(empty_conn):
    """One day with two live entries."""
    add_day_entry(empty_conn, "old", "old text", updated_at=MORNING)
    add_day_entry(empty_conn, "new", "new text", updated_at=EVENING)
    return empty_conn


@pytest.fixture()
def legacy_conn(engine):
    """The old table with the two new columns just added, still empty."""
    with engine.connect() as c:
        make_old_schema(c)
        c.execute(text("alter table journal_entries add column entry_day varchar(10)"))
        c.execute(text("alter table journal_entries add column version integer"))
        add_user(c)
        yield c


# ── Filling in the day ──────────────────────────────────────────────────────

def test_backfill_sets_day_from_utc_date(legacy_conn):
    add_entry(legacy_conn, "a", "one", date=datetime(2026, 12, 19, 23, 59, 59))
    add_entry(legacy_conn, "b", "two", date=datetime(2026, 12, 20, 0, 0, 0))
    assert backfill_entry_days(legacy_conn) == 2
    assert rows(legacy_conn, "select id, entry_day, version from journal_entries order by id") == [
        ("a", "2026-12-19", 1), ("b", "2026-12-20", 1),
    ]


def test_backfill_without_a_date_uses_created_at_then_today(legacy_conn):
    add_entry(legacy_conn, "a", "one", date=None, created_at=datetime(2025, 3, 4, 5))
    add_entry(legacy_conn, "b", "two", date=None, created_at=None)
    before = datetime.utcnow().date().isoformat()
    assert backfill_entry_days(legacy_conn) == 2
    after = datetime.utcnow().date().isoformat()
    days = dict(rows(legacy_conn, "select id, entry_day from journal_entries"))
    assert days["a"] == "2025-03-04"
    assert days["b"] in (before, after)


def test_backfill_covers_rows_that_are_not_live(legacy_conn):
    add_entry(legacy_conn, "deleted", "one", is_deleted=True)
    add_entry(legacy_conn, "unknown", "two", is_deleted=None)
    assert backfill_entry_days(legacy_conn) == 2


def test_backfill_keeps_what_is_already_there(legacy_conn):
    add_entry(legacy_conn, "a", "one", entry_day="2026-01-01", version=7, updated_at=EVENING)
    before = rows(legacy_conn, "select * from journal_entries")
    assert backfill_entry_days(legacy_conn) == 0
    assert rows(legacy_conn, "select * from journal_entries") == before


def test_backfill_does_not_touch_updated_at(legacy_conn):
    add_entry(legacy_conn, "a", "one", updated_at=EVENING)
    before = rows(legacy_conn, "select updated_at from journal_entries")
    backfill_entry_days(legacy_conn)
    assert rows(legacy_conn, "select updated_at from journal_entries") == before


@pytest.mark.parametrize("zone, written_at, day", [
    ("America/New_York", datetime(2026, 12, 21, 1, 30), "2026-12-20"),  # 20:30 in winter
    ("America/New_York", datetime(2026, 7, 21, 0, 30), "2026-07-20"),   # 20:30 in summer
    ("Asia/Kolkata", datetime(2026, 12, 19, 20, 30), "2026-12-20"),     # 02:00
    ("Pacific/Kiritimati", datetime(2026, 12, 20, 12, 0, 0), "2026-12-20"),     # written for a past day
    ("Pacific/Kiritimati", datetime(2026, 12, 20, 12, 0, 0, 1), "2026-12-21"),  # just a time close to noon
    ("", datetime(2026, 12, 21, 1, 30), "2026-12-21"),
])
def test_backfill_uses_the_diary_time_zone(legacy_conn, monkeypatch, zone, written_at, day):
    monkeypatch.setenv("DIARY_TIMEZONE", zone)
    add_entry(legacy_conn, "a", "one", date=written_at)
    assert backfill_entry_days(legacy_conn, diary_timezone()) == 1
    assert rows(legacy_conn, "select entry_day from journal_entries") == [(day,)]


def test_the_diary_time_zone_is_utc_when_unset(monkeypatch, capsys):
    monkeypatch.delenv("DIARY_TIMEZONE", raising=False)
    assert diary_timezone() is timezone.utc
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("name", ["Asia/Kolkatta", "Mars", "America", "../etc/passwd", "/etc/localtime", "bad\0name"])
def test_an_unknown_time_zone_is_refused(monkeypatch, name):
    monkeypatch.setattr(os, "getenv", lambda key, default=None: name)  # os.environ cannot hold every bad name
    with pytest.raises(ValueError, match="DIARY_TIMEZONE.* is not a known time zone.*DIARY_TIMEZONE=Asia/Kolkata"):
        diary_timezone()


# ── Merging days that hold several entries ──────────────────────────────────

def test_dedupe_keeps_latest_and_preserves_the_rest(conn):
    assert dedupe_live_entries(conn) == 1
    assert rows(conn, "select id, content from journal_entries where is_deleted = 0") == [("new", "new text")]
    assert rows(conn, "select entry_id, content, reason, version from entry_revisions") == [
        ("new", "old text", "merge", 0),
    ]
    assert revision_stamps(conn) == [MORNING]
    # The other row is deleted the way the app deletes, with its text still in it.
    assert rows(conn, "select content, deleted_at is not null from journal_entries where is_deleted = 1") == [
        ("old text", 1),
    ]


def test_dedupe_merges_every_extra_entry_of_a_day(conn):
    add_day_entry(conn, "third", "third text", updated_at=datetime(2026, 12, 20, 12))
    assert dedupe_live_entries(conn) == 2
    assert rows(conn, "select content from journal_entries where is_deleted = 0") == [("new text",)]
    assert rows(conn, "select content from entry_revisions order by created_at") == [("old text",), ("third text",)]


def test_dedupe_tie_keeps_the_longest_text_then_the_highest_id(empty_conn):
    add_day_entry(empty_conn, "z", "short")
    add_day_entry(empty_conn, "a", "much longer")
    add_day_entry(empty_conn, "b", "same length")
    assert dedupe_live_entries(empty_conn) == 2
    assert rows(empty_conn, "select id from journal_entries where is_deleted = 0") == [("b",)]


def test_dedupe_keeps_the_fuller_text_of_entries_saved_together(empty_conn):
    """An import stamps every row as it goes, so which one came last says nothing: here it is a deleted draft."""
    imported = datetime(2026, 12, 21, 10, 0, 0)
    add_day_entry(empty_conn, "real", "the entry as it was finished", updated_at=imported, created_at=imported)
    add_day_entry(empty_conn, "draft", "a draft", updated_at=imported + timedelta(seconds=2),
                  created_at=imported + timedelta(seconds=2))
    assert dedupe_live_entries(empty_conn) == 1
    assert rows(empty_conn, "select id from journal_entries where is_deleted = 0") == [("real",)]
    assert rows(empty_conn, "select entry_id, content from entry_revisions") == [("real", "a draft")]


@pytest.mark.parametrize("seconds, kept", [(60, "longer"), (61, "newest")])
def test_dedupe_counts_a_minute_as_together(empty_conn, seconds, kept):
    add_day_entry(empty_conn, "longer", "the longer text", updated_at=EVENING - timedelta(seconds=seconds))
    add_day_entry(empty_conn, "newest", "short", updated_at=EVENING)
    dedupe_live_entries(empty_conn)
    assert rows(empty_conn, "select id from journal_entries where is_deleted = 0") == [(kept,)]


def test_dedupe_measures_together_from_the_newest_entry_only(empty_conn):
    # Each is within a minute of the next, but the longest is not within a minute of the newest.
    add_day_entry(empty_conn, "first", "the longest text of all", updated_at=EVENING - timedelta(seconds=100))
    add_day_entry(empty_conn, "second", "a longer text", updated_at=EVENING - timedelta(seconds=50))
    add_day_entry(empty_conn, "third", "short", updated_at=EVENING)
    dedupe_live_entries(empty_conn)
    assert rows(empty_conn, "select id from journal_entries where is_deleted = 0") == [("second",)]


def test_dedupe_does_not_store_a_text_the_kept_entry_already_has(conn):
    add_day_entry(conn, "copy", "new text", updated_at=MORNING)
    assert dedupe_live_entries(conn) == 2
    assert rows(conn, "select id from journal_entries where is_deleted = 0") == [("new",)]
    assert rows(conn, "select content from entry_revisions") == [("old text",)]


def test_dedupe_leaves_single_entries_and_deleted_rows_alone(empty_conn):
    add_day_entry(empty_conn, "single", "a day of its own", entry_day="2026-12-19")
    add_day_entry(empty_conn, "other-writer", "someone else's day", user_id="user-2")
    add_day_entry(empty_conn, "live", "the one live entry")
    add_day_entry(empty_conn, "deleted", "thrown away", is_deleted=True, updated_at=EVENING)
    add_day_entry(empty_conn, "unknown", "neither", is_deleted=None, updated_at=EVENING)
    before = rows(empty_conn, "select * from journal_entries order by id")
    assert dedupe_live_entries(empty_conn) == 0
    assert rows(empty_conn, "select * from journal_entries order by id") == before
    assert rows(empty_conn, "select * from entry_revisions") == []


def test_dedupe_is_idempotent(conn):
    dedupe_live_entries(conn)
    before = rows(conn, "select * from journal_entries order by id"), rows(conn, "select * from entry_revisions")
    assert dedupe_live_entries(conn) == 0
    assert (rows(conn, "select * from journal_entries order by id"), rows(conn, "select * from entry_revisions")) == before


def test_dedupe_dates_a_row_without_updated_at_by_created_at_then_now(empty_conn):
    add_day_entry(empty_conn, "kept", "kept", updated_at=EVENING)
    add_day_entry(empty_conn, "created", "has created_at", updated_at=None, created_at=MORNING)
    add_day_entry(empty_conn, "undated", "has no time at all", updated_at=None, created_at=None)
    start = datetime.utcnow()
    assert dedupe_live_entries(empty_conn) == 2
    assert rows(empty_conn, "select id from journal_entries where is_deleted = 0") == [("kept",)]
    created, undated = sorted(revision_stamps(empty_conn))
    assert created == MORNING
    assert start <= undated <= datetime.utcnow()


def test_dedupe_leaves_reports_where_they_are(conn):
    conn.execute(sa.insert(models.FeedbackReport.__table__).values(id="report", journal_entry_id="old", mood_score=8))
    dedupe_live_entries(conn)
    assert rows(conn, "select id, journal_entry_id, mood_score from feedback_reports") == [("report", "old", 8)]


# ── The revision itself ─────────────────────────────────────────────────────

def alembic_config():
    config = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(BACKEND_DIR, "alembic"))
    return config


def file_engine(path):
    return sa.create_engine(f"sqlite:///{path.as_posix()}")


@pytest.fixture()
def old_database(tmp_path, monkeypatch):
    """A database as revision 0009 left it, with two live entries for one day; the app's engine points at it."""
    engine = file_engine(tmp_path / "old.db")
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(run_migrations, "engine", engine)
    monkeypatch.setattr(logging.config, "fileConfig", lambda *args, **kwargs: None)  # would outlive the test
    models.Base.metadata.create_all(bind=engine)
    with engine.begin() as c:
        make_old_schema(c)
        add_user(c)
        add_entry(c, "old", "old text", updated_at=MORNING)
        add_entry(c, "new", "new text", updated_at=EVENING)
    command.stamp(alembic_config(), "0009")
    yield engine
    engine.dispose()


def describe(engine):
    """The parts of the schema the revision builds, without column order."""
    inspector = sa.inspect(engine)
    with engine.connect() as c:
        index_sql = dict(rows(c, "select name, sql from sqlite_master where type = 'index' and sql is not null"))
    return {
        table: {
            "columns": {c["name"]: (str(c["type"]), c["nullable"], c["default"], c["primary_key"])
                        for c in inspector.get_columns(table)},
            "indexes": {i["name"]: (i["column_names"], bool(i["unique"]), index_sql[i["name"]].partition(" WHERE ")[2])
                        for i in inspector.get_indexes(table)},
            "foreign_keys": [(k["constrained_columns"], k["referred_table"], k["referred_columns"], k["options"])
                             for k in inspector.get_foreign_keys(table)],
        }
        for table in ("journal_entries", "entry_revisions", "users", *SETTINGS_TABLES)
    }


def contents(engine):
    with engine.connect() as c:
        return {table: rows(c, f"select * from {table} order by 1")
                for table in ("journal_entries", "entry_revisions", "feedback_reports", "users", *SETTINGS_TABLES, "alembic_version")}


def test_migrating_an_old_database(old_database):
    assert len(schema_problems(old_database)) == 6
    run_migrations.run_migrations()
    with old_database.connect() as c:
        assert rows(c, "select version_num from alembic_version") == [("0011",)]
        assert rows(c, "select content, entry_day, version from journal_entries where is_deleted = 0") == [
            ("new text", DAY, 1),
        ]
        assert rows(c, "select entry_id, content, reason from entry_revisions") == [("new", "old text", "merge")]
    assert schema_problems(old_database) == []


def test_an_unknown_time_zone_stops_the_app_and_changes_nothing(old_database):
    def state():
        with old_database.connect() as c:
            return describe_old(old_database), sa.inspect(old_database).get_table_names(), rows(c, "select * from journal_entries")

    before = state()
    result = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", "import main"], cwd=BACKEND_DIR, capture_output=True, text=True, timeout=120,
        env={**os.environ, "DATABASE_URL": str(old_database.url), "DIARY_TIMEZONE": "Asia/Kolkatta"},
    )
    assert result.returncode == 1, result.stderr
    cause, refusal = result.stdout.index("'Asia/Kolkatta' is not a known time zone"), result.stdout.index("the app will not start")
    assert cause < refusal
    assert state() == before


def test_the_time_zone_is_not_read_again_after_the_upgrade(old_database, monkeypatch):
    run_migrations.run_migrations()
    monkeypatch.setenv("DIARY_TIMEZONE", "Asia/Kolkatta")
    run_migrations.run_migrations()


def test_the_migration_reads_the_diary_time_zone(old_database, monkeypatch):
    monkeypatch.setenv("DIARY_TIMEZONE", "Asia/Kolkata")
    with old_database.begin() as c:
        c.execute(text("delete from journal_entries"))
        add_entry(c, "night", "written at 02:00 in Kolkata", date=datetime(2026, 12, 19, 20, 30))
    run_migrations.run_migrations()
    with old_database.connect() as c:
        assert rows(c, "select entry_day from journal_entries") == [("2026-12-20",)]


def test_migrated_schema_matches_a_fresh_one(old_database, tmp_path):
    run_migrations.run_migrations()
    fresh = file_engine(tmp_path / "fresh.db")
    models.Base.metadata.create_all(bind=fresh)
    try:
        expected = describe(fresh)
        assert expected["journal_entries"]["indexes"][UNIQUE_INDEX][2] == "is_deleted = 0"
        assert describe(old_database) == expected
    finally:
        fresh.dispose()


def test_running_the_revision_again_changes_nothing(old_database):
    run_migrations.run_migrations()
    before = describe(old_database), contents(old_database)
    command.stamp(alembic_config(), "0009")
    run_migrations.run_migrations()
    assert (describe(old_database), contents(old_database)) == before


def test_revision_completes_a_revisions_table_that_already_exists(old_database):
    models.EntryRevision.__table__.create(bind=old_database)
    run_migrations.run_migrations()
    assert schema_problems(old_database) == []
    with old_database.connect() as c:
        assert rows(c, "select content from entry_revisions") == [("old text",)]


@pytest.fixture()
def empty_database(tmp_path, monkeypatch):
    engine = file_engine(tmp_path / "empty.db")
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(run_migrations, "engine", engine)
    monkeypatch.setattr(logging.config, "fileConfig", lambda *args, **kwargs: None)  # would outlive the test
    yield engine
    engine.dispose()


def current_tables(conn):
    """A fresh install that stopped between creating its tables and noting the revision."""
    models.Base.metadata.create_all(bind=conn)


def tables_of_0009(conn):
    """Tables that already have the indexes revision 0005 adds."""
    models.Base.metadata.create_all(bind=conn)
    make_old_schema(conn)


def tables_of_the_first_release(conn):
    """No decisions table, and reports without most of their columns."""
    with open(os.path.join(BACKEND_DIR, "tests", "fixtures", "schema_v0_0_1.sql"), encoding="utf-8") as f:
        for statement in f.read().split(";"):
            if statement.strip():
                conn.execute(text(statement))


@pytest.mark.parametrize("make_tables", [current_tables, tables_of_0009, tables_of_the_first_release])
def test_tables_without_a_revision_reach_the_current_schema(empty_database, make_tables):
    with empty_database.begin() as c:
        make_tables(c)
        add_user(c)
        for id, day in (("a", 19), ("b", 20)):
            entry_day = {"entry_day": f"2026-12-{day}", "version": 1} if make_tables is current_tables else {}
            add_entry(c, id, f"text of {id}", date=datetime(2026, 12, day, 12), **entry_day)
        c.execute(text("insert into feedback_reports (id, journal_entry_id, mood_score) values ('report', 'a', 8)"))
    run_migrations.run_migrations()

    assert schema_problems(empty_database) == []
    inspector = sa.inspect(empty_database)
    for table in models.Base.metadata.sorted_tables:
        assert {c["name"] for c in inspector.get_columns(table.name)} == set(table.c.keys())
        assert {i.name for i in table.indexes} <= {i["name"] for i in inspector.get_indexes(table.name)}
    with empty_database.connect() as c:
        assert rows(c, "select version_num from alembic_version") == [("0011",)]
        assert rows(c, "select id, content, entry_day, version, is_deleted from journal_entries order by id") == [
            ("a", "text of a", "2026-12-19", 1, 0), ("b", "text of b", "2026-12-20", 1, 0)]
        assert rows(c, "select id, journal_entry_id, mood_score from feedback_reports") == [("report", "a", 8)]


def test_accounts_become_members_until_an_owner_is_chosen(old_database):
    run_migrations.run_migrations()
    with old_database.begin() as c:
        add_user(c, "from-the-previous-version")  # it does not know the new columns
        assert rows(c, "select id, role, session_epoch, created_at from users order by id") == [
            ("from-the-previous-version", "member", 0, None), ("user-1", "member", 0, None)]


def test_the_previous_version_can_still_save(old_database):
    """It does not know the two new columns, so its inserts leave them out."""
    run_migrations.run_migrations()
    before = datetime.utcnow().date().isoformat()
    with old_database.begin() as c:
        add_entry(c, "later", "written after going back")
        [(day, version)] = rows(c, "select entry_day, version from journal_entries where id = 'later'")
    assert before <= day <= datetime.utcnow().date().isoformat()
    assert version == 1


def test_downgrade_restores_the_old_schema(old_database):
    before = describe_old(old_database)
    run_migrations.run_migrations()
    command.downgrade(alembic_config(), "0009")
    assert describe_old(old_database) == before
    assert not sa.inspect(old_database).has_table("entry_revisions")
    assert not {*SETTINGS_TABLES} & {*sa.inspect(old_database).get_table_names()}


def describe_old(engine):
    inspector = sa.inspect(engine)
    return ({c["name"] for c in inspector.get_columns("users")},
            {c["name"] for c in inspector.get_columns("journal_entries")},
            {i["name"] for i in inspector.get_indexes("journal_entries")})


# ── Refusing a stale schema ─────────────────────────────────────────────────

def test_schema_problems_empty_on_a_current_schema(engine):
    assert schema_problems(engine) == []


def test_schema_problems_names_the_missing_index(engine_without_index):
    problems = schema_problems(engine_without_index)
    assert len(problems) == 1 and UNIQUE_INDEX in problems[0]


def test_schema_problems_names_a_missing_role_column(engine_without_role):
    [problem] = schema_problems(engine_without_role)
    assert "users.role" in problem


def test_schema_problems_names_missing_settings_tables(engine_without_settings_tables):
    problems = schema_problems(engine_without_settings_tables)
    assert len(problems) == 2
    for table in SETTINGS_TABLES:
        assert any(table in problem for problem in problems)


def test_schema_problems_names_everything_missing(engine):
    with engine.begin() as c:
        make_old_schema(c)
    problems = schema_problems(engine)
    assert len(problems) == 6
    for name in ("journal_entries.entry_day", UNIQUE_INDEX, "entry_revisions", "users.role", *SETTINGS_TABLES):
        assert any(name in problem for problem in problems)


def test_schema_problems_on_an_empty_database():
    engine = sa.create_engine("sqlite://", poolclass=StaticPool)
    assert len(schema_problems(engine)) == 6
    engine.dispose()


def test_ensure_schema_exits_unless_allowed(engine_without_index, capsys):
    with pytest.raises(SystemExit) as stop:
        ensure_schema_or_exit(engine_without_index, allow_stale=False)
    assert stop.value.code == 1
    [problem] = schema_problems(engine_without_index)
    assert capsys.readouterr().out == (
        "[migrations] The database is missing changes this version needs, so the app will not start:\n"
        f"  - {problem}\n"
        "Your data has not been changed. If a reason is given above, put it right and start again. "
        "Otherwise restore the previous version of both the backend and the frontend image "
        "and reload open pages, or set ALLOW_STALE_SCHEMA=true to start anyway.\n"
    )

    ensure_schema_or_exit(engine_without_index, allow_stale=True)  # no raise
    allowed = capsys.readouterr().out
    assert problem in allowed and "will not start" not in allowed


def test_ensure_schema_is_silent_on_a_current_schema(engine, capsys):
    ensure_schema_or_exit(engine, allow_stale=False)
    assert capsys.readouterr().out == ""


def test_an_unreachable_database_is_not_reported_as_a_stale_schema(tmp_path):
    with pytest.raises(OperationalError):
        ensure_schema_or_exit(file_engine(tmp_path / "no-such-folder" / "x.db"), allow_stale=False)


@pytest.mark.parametrize("setting, exit_code", [("false", 1), ("true", 0)])
def test_the_app_starts_on_a_stale_schema_only_when_told_to(old_database, setting, exit_code):
    """main.py runs its checks on import, so it is imported in a process of its own."""
    command.stamp(alembic_config(), "head")  # up to date according to Alembic, but without the changes
    result = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", "import main; print('started')"], cwd=BACKEND_DIR,
        capture_output=True, text=True, timeout=120,
        env={**os.environ, "DATABASE_URL": str(old_database.url), "ALLOW_STALE_SCHEMA": setting, "MEM0_TELEMETRY": "false"},
    )
    assert result.returncode == exit_code, result.stderr
    assert UNIQUE_INDEX in result.stdout
    assert ("started" in result.stdout) == (exit_code == 0)


def test_the_app_says_why_it_does_not_start(old_database):
    with old_database.begin() as c:
        c.execute(text("update alembic_version set version_num = 'from-a-newer-version'"))
    result = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", "import main"], cwd=BACKEND_DIR,
        capture_output=True, text=True, timeout=120, env={**os.environ, "DATABASE_URL": str(old_database.url)},
    )
    assert result.returncode == 1, result.stderr
    cause, refusal = result.stdout.index("from-a-newer-version"), result.stdout.index("the app will not start")
    assert cause < refusal


# ── Trying the migration at startup ─────────────────────────────────────────

class ServerError(Exception):
    """An error as psycopg2 raises it: the reason, then details that can quote a row."""
    def __init__(self, reason, pgcode=None):
        super().__init__(f"{reason}\nDETAIL:  Failing row contains (a, private words).\n")
        self.pgcode = pgcode


def failed_statement(reason, pgcode, kind=OperationalError):
    return kind("INSERT INTO entry_revisions VALUES (%(content)s)", {"content": "private words"}, ServerError(reason, pgcode))


def failed_connection():
    return OperationalError(None, None, ServerError("connection refused"))


@pytest.fixture()
def startup(engine, monkeypatch):
    """Runs the startup migration with these outcomes, the last one repeating. Returns how often it was tried."""
    def run(*outcomes, connects=True):
        tried = []

        def fake_migration():
            outcome = outcomes[min(len(tried), len(outcomes) - 1)]
            tried.append(outcome)
            if outcome:
                raise outcome

        def refuse():
            raise failed_connection()

        monkeypatch.setattr(run_migrations, "engine", engine if connects else sa.create_engine("sqlite://", creator=refuse))
        monkeypatch.setattr(run_migrations, "run_migrations", fake_migration)
        monkeypatch.setattr(run_migrations.time, "sleep", lambda seconds: None)
        run_migrations.migrate_on_startup()
        return len(tried)

    return run


@pytest.mark.parametrize("kind", [OperationalError, IntegrityError])
def test_a_failed_statement_is_reported_once_without_its_parameters(startup, capsys, kind):
    assert startup(failed_statement("could not extend file: No space left on device", "53100", kind)) == 1
    out = capsys.readouterr().out
    assert "No space left on device" in out and "INSERT INTO entry_revisions" in out
    assert "private words" not in out
    assert "Waiting" not in out


def test_a_failed_commit_is_not_taken_for_a_database_that_is_down(startup, capsys):
    assert startup(OperationalError(None, None, ServerError("No space left on device", "53100"))) == 1
    assert "No space left on device" in capsys.readouterr().out


def test_the_cause_is_shown_before_the_refusal(startup, engine_without_index, capsys):
    startup(failed_statement("out of memory", "53200"))
    with pytest.raises(SystemExit):
        ensure_schema_or_exit(engine_without_index, allow_stale=False)
    out = capsys.readouterr().out
    assert out.index("out of memory") < out.index("the app will not start")


def test_startup_waits_quietly_for_the_database(startup, capsys):
    # The database can come up between the attempt that failed and the next look at it.
    assert startup(failed_connection(), failed_connection(), None) == 3
    assert "failed" not in capsys.readouterr().out


def test_startup_waits_when_the_connection_was_lost(startup, capsys):
    assert startup(failed_statement("server closed the connection unexpectedly", None), None, connects=False) == 2
    assert "failed" not in capsys.readouterr().out


def test_startup_says_why_it_could_not_connect(startup, capsys):
    assert startup(failed_connection(), connects=False) == 15
    assert "connection refused" in capsys.readouterr().out


@pytest.mark.parametrize("reason, pgcode", [("deadlock detected", "40P01"), ("canceling statement due to lock timeout", "55P03")])
def test_a_lock_that_is_not_released_is_retried_three_times(startup, capsys, reason, pgcode):
    assert startup(failed_statement(reason, pgcode)) == 4
    out = capsys.readouterr().out
    assert reason in out and "private words" not in out
    assert startup(failed_statement(reason, pgcode), None) == 2


def test_unique_index_compiles_for_postgresql():
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex
    index = next(i for i in models.JournalEntry.__table__.indexes if i.name == UNIQUE_INDEX)
    sql = str(CreateIndex(index).compile(dialect=postgresql.dialect()))
    assert "CREATE UNIQUE INDEX" in sql and "WHERE is_deleted = false" in sql
