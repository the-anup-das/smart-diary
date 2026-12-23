"""Self-healing schema bootstrap, called at backend startup.

Strategy:
  * Fresh database (no `users` table): create_all() builds the full current
    schema, then we stamp to head so future ALTER-style revisions apply.
  * Existing database without alembic: stamp baseline, then upgrade to head —
    revision 0002 idempotently repairs any half-applied legacy migrations.
  * Existing alembic-managed database: plain upgrade to head.

migrate_on_startup() prints why a migration failed and carries on. Then
ensure_schema_or_exit() decides whether the app may start: without the changes it
checks for, signing in or saving an entry fails, and a stopped app is easier to notice than a
diary that no longer saves.
"""
import time

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import OperationalError, StatementError

from database import engine, Base
import models  # noqa: F401 — register tables on Base.metadata
import os

STARTUP_ATTEMPTS = 15
LOCK_RETRIES = 3
LOCK_ERRORS = ("40P01", "55P03")  # PostgreSQL: deadlock detected, lock timeout


def run_migrations() -> None:
    alembic_cfg = Config(os.path.join(os.path.dirname(__file__), "alembic.ini"))
    alembic_cfg.set_main_option(
        "script_location", os.path.join(os.path.dirname(__file__), "alembic")
    )

    inspector = sa.inspect(engine)
    tables = set(inspector.get_table_names())

    if "users" not in tables:
        Base.metadata.create_all(bind=engine)
        command.stamp(alembic_cfg, "head")
        print("[migrations] Fresh database: schema created, stamped to head.")
        return

    if "alembic_version" not in tables:
        command.stamp(alembic_cfg, "0001_baseline")
        print("[migrations] Existing database adopted at baseline.")

    command.upgrade(alembic_cfg, "head")
    # Safety net for brand-new model tables not yet covered by a revision.
    Base.metadata.create_all(bind=engine)
    print("[migrations] Schema is up to date.")


def _cause(error: Exception) -> str:
    """The error without the statement's parameters or the rows PostgreSQL quotes: both can hold diary text."""
    if not isinstance(error, StatementError):
        return str(error)
    reason = (str(error.orig).splitlines() or [""])[0]
    statement = f"\n[SQL: {error.statement}]" if error.statement else ""
    return f"{type(error.orig).__name__}: {reason}{statement}"


def _pgcode(error: Exception) -> str | None:
    """PostgreSQL's code for the error. A connection that failed or was lost has none."""
    return getattr(getattr(error, "orig", None), "pgcode", None)


def _database_is_down(error: Exception) -> bool:
    if not isinstance(error, OperationalError):
        return False
    if error.statement is None and _pgcode(error) is None:  # it was not there a moment ago
        return True
    try:
        with engine.connect():
            return False
    except OperationalError:
        return True


def migrate_on_startup() -> None:
    """Migrate, waiting while the database comes up. Prints a failure instead of raising it."""
    lock_retries = LOCK_RETRIES
    for _ in range(STARTUP_ATTEMPTS):
        try:
            run_migrations()
            return
        except Exception as e:
            error = e
        if _database_is_down(error):
            print("Waiting for Postgres Docker Network to map...")
        elif _pgcode(error) in LOCK_ERRORS and lock_retries:
            lock_retries -= 1
            print("[migrations] Another connection holds a lock the migration needs. Trying again.")
        else:
            break
        time.sleep(2)
    print(f"[migrations] WARNING: migration failed: {_cause(error)}")


def schema_problems(engine) -> list[str]:
    """What this version cannot work without and the database does not have."""
    inspector = sa.inspect(engine)
    has_entries = inspector.has_table("journal_entries")
    columns = {c["name"] for c in inspector.get_columns("journal_entries")} if has_entries else set()
    indexes = {i["name"] for i in inspector.get_indexes("journal_entries")} if has_entries else set()
    user_columns = {c["name"] for c in inspector.get_columns("users")} if inspector.has_table("users") else set()

    problems = []
    if "entry_day" not in columns:
        problems.append("the column journal_entries.entry_day is missing")
    if "uq_journal_entries_user_day_live" not in indexes:
        problems.append("the index uq_journal_entries_user_day_live is missing")
    if "role" not in user_columns:
        problems.append("the column users.role is missing")
    for table in ("entry_revisions", "server_settings", "server_secrets"):
        if not inspector.has_table(table):
            problems.append(f"the table {table} is missing")
    return problems


def ensure_schema_or_exit(engine, allow_stale: bool) -> None:
    problems = schema_problems(engine)
    if not problems:
        return
    if allow_stale:
        print("[migrations] WARNING: ALLOW_STALE_SCHEMA=true, starting without changes this version needs:")
    else:
        print("[migrations] The database is missing changes this version needs, so the app will not start:")
    for problem in problems:
        print(f"  - {problem}")
    if not allow_stale:
        print("Your data has not been changed. If a reason is given above, put it right and start again. "
              "Otherwise restore the previous version of both the backend and the frontend image "
              "and reload open pages, or set ALLOW_STALE_SCHEMA=true to start anyway.")
        raise SystemExit(1)
