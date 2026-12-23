"""One live entry per writer per day, for databases that are older than that rule. Revision 0010 runs these.

The columns are listed here instead of taken from models.py: updating through a model also refreshes updated_at,
which decides which entry keeps the day. Contents are copied inside the database, not sent back as parameters:
the parameters of a failed statement end up in the logs.
"""
import uuid
from datetime import datetime

import sqlalchemy as sa

entries = sa.table(
    "journal_entries",
    sa.column("id", sa.String), sa.column("user_id", sa.String), sa.column("content", sa.Text),
    sa.column("date", sa.DateTime), sa.column("entry_day", sa.String), sa.column("version", sa.Integer),
    sa.column("created_at", sa.DateTime), sa.column("updated_at", sa.DateTime),
    sa.column("is_deleted", sa.Boolean), sa.column("deleted_at", sa.DateTime),
)
revisions = sa.table(
    "entry_revisions",
    sa.column("id", sa.String), sa.column("entry_id", sa.String), sa.column("content", sa.Text),
    sa.column("version", sa.Integer), sa.column("reason", sa.String), sa.column("created_at", sa.DateTime),
)


def backfill_entry_days(conn: sa.Connection) -> int:
    """Give every entry without a day the UTC date it was written for, and a version. Returns how many got a day."""
    now = datetime.utcnow()
    undated = conn.execute(
        sa.select(entries.c.id, entries.c.date, entries.c.created_at).where(entries.c.entry_day.is_(None))
    ).all()
    if undated:
        conn.execute(
            sa.update(entries).where(entries.c.id == sa.bindparam("row_id")).values(entry_day=sa.bindparam("day")),
            [{"row_id": row.id, "day": (row.date or row.created_at or now).date().isoformat()} for row in undated],
        )
    conn.execute(sa.update(entries).where(entries.c.version.is_(None)).values(version=1))
    return len(undated)


def dedupe_live_entries(conn: sa.Connection) -> int:
    """Leave one live entry per writer and day: the one saved last.

    The text of each other entry becomes a revision of the one that stays, and the entry itself is soft-deleted
    with its text and its report still in place. Returns how many were merged.
    """
    now = datetime.utcnow()
    live = entries.c.is_deleted == sa.false()
    shared_days = conn.execute(
        sa.select(entries.c.user_id, entries.c.entry_day).where(live)
        .group_by(entries.c.user_id, entries.c.entry_day).having(sa.func.count() > 1)
    ).all()

    merged = 0
    for user_id, day in shared_days:
        rows = conn.execute(
            sa.select(entries.c.id, entries.c.created_at, entries.c.updated_at,
                      sa.func.length(entries.c.content).label("length"))
            .where(live, entries.c.user_id == user_id, entries.c.entry_day == day)
        ).all()
        # Ranked here because PostgreSQL and SQLite sort missing times differently.
        kept, *others = sorted(
            rows, key=lambda row: (row.updated_at or row.created_at or datetime.min, row.length, row.id), reverse=True,
        )
        for row in others:
            conn.execute(sa.insert(revisions).from_select(
                ["id", "entry_id", "content", "version", "reason", "created_at"],
                sa.select(
                    sa.literal(str(uuid.uuid4())), sa.literal(kept.id), entries.c.content,
                    sa.literal(0), sa.literal("merge"), sa.literal(row.updated_at or row.created_at or now, sa.DateTime),
                ).where(entries.c.id == row.id),
            ))
            conn.execute(sa.update(entries).where(entries.c.id == row.id).values(is_deleted=True, deleted_at=now))
        merged += len(others)
    return merged
