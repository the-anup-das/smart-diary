"""Self-healing schema bootstrap, called at backend startup.

Strategy:
  * Fresh database (no `users` table): create_all() builds the full current
    schema, then we stamp to head so future ALTER-style revisions apply.
  * Existing database without alembic: stamp baseline, then upgrade to head —
    revision 0002 idempotently repairs any half-applied legacy migrations.
  * Existing alembic-managed database: plain upgrade to head.

A failed migration raises; main.py logs it. ensure_schema_or_exit() then decides
whether the app may start: without the changes it checks for, saving an entry
fails, and a stopped app is easier to notice than a diary that no longer saves.
"""
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from database import engine, Base
import models  # noqa: F401 — register tables on Base.metadata
import os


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


def schema_problems(engine) -> list[str]:
    """What this version cannot work without and the database does not have."""
    inspector = sa.inspect(engine)
    has_entries = inspector.has_table("journal_entries")
    columns = {c["name"] for c in inspector.get_columns("journal_entries")} if has_entries else set()
    indexes = {i["name"] for i in inspector.get_indexes("journal_entries")} if has_entries else set()

    problems = []
    if "entry_day" not in columns:
        problems.append("the column journal_entries.entry_day is missing")
    if "uq_journal_entries_user_day_live" not in indexes:
        problems.append("the index uq_journal_entries_user_day_live is missing")
    if not inspector.has_table("entry_revisions"):
        problems.append("the table entry_revisions is missing")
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
        print("Your data has not been changed. Restore the previous image version, "
              "or set ALLOW_STALE_SCHEMA=true to start anyway.")
        raise SystemExit(1)
