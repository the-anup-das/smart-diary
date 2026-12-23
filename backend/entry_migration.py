"""One live entry per writer per day, for databases that are older than that rule. Revision 0010 runs these.

The columns are listed here instead of taken from models.py: updating through a model also refreshes updated_at,
which helps decide which entry keeps the day. Contents are copied inside the database and never sent as parameters,
because errors can quote those.
"""
import os
import uuid
from datetime import datetime, time, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa

# An import saves every entry within moments, so times this close do not say which text is the current one.
SAVED_TOGETHER = timedelta(seconds=60)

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


def diary_timezone() -> tzinfo:
    """The zone in which old entries were written: DIARY_TIMEZONE, or UTC, by which the app used to count days."""
    name = (os.getenv("DIARY_TIMEZONE") or "").strip()
    if not name:
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        # Not UTC instead: the days are given once and cannot be worked out again afterwards.
        raise ValueError(f"DIARY_TIMEZONE {name!r} is not a known time zone. Correct it, for example "
                         "DIARY_TIMEZONE=Asia/Kolkata, or leave it empty for UTC.") from None


def _day_of(stamp: datetime, zone: tzinfo) -> str:
    # The app used to give an entry for a past day exactly noon of that day, whatever the zone.
    if stamp.time() != time(12):
        stamp = stamp.replace(tzinfo=timezone.utc).astimezone(zone)
    return stamp.date().isoformat()


def backfill_entry_days(conn: sa.Connection, zone: tzinfo = timezone.utc) -> int:
    """Give every entry without a day the date it was written for, and a version. Returns how many got a day."""
    now = datetime.utcnow()
    undated = conn.execute(
        sa.select(entries.c.id, entries.c.date, entries.c.created_at).where(entries.c.entry_day.is_(None))
    ).all()
    if undated:
        conn.execute(
            sa.update(entries).where(entries.c.id == sa.bindparam("row_id")).values(entry_day=sa.bindparam("day")),
            [{"row_id": row.id, "day": _day_of(row.date or row.created_at or now, zone)} for row in undated],
        )
    conn.execute(sa.update(entries).where(entries.c.version.is_(None)).values(version=1))
    return len(undated)


def _entry_to_keep(rows):
    """Chosen here and not in SQL, because PostgreSQL and SQLite sort missing times differently."""
    def saved_at(row):
        return row.updated_at or row.created_at or datetime.min

    newest = max(map(saved_at, rows))
    together = [row for row in rows if newest - saved_at(row) <= SAVED_TOGETHER]
    return max(together, key=lambda row: (row.length, saved_at(row), row.id))


def dedupe_live_entries(conn: sa.Connection) -> int:
    """Leave one live entry per writer and day: the one saved last, or the longest of those saved together with it.

    The text of each other entry becomes a revision of the one that stays, unless it is the same text. The entry
    itself is soft-deleted with its text and its report still in place. Returns how many were merged.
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
        kept = _entry_to_keep(rows)
        kept_content = sa.select(entries.c.content).where(entries.c.id == kept.id).correlate(None).scalar_subquery()
        for row in rows:
            if row is kept:
                continue
            conn.execute(sa.insert(revisions).from_select(
                ["id", "entry_id", "content", "version", "reason", "created_at"],
                sa.select(
                    sa.literal(str(uuid.uuid4())), sa.literal(kept.id), entries.c.content,
                    sa.literal(0), sa.literal("merge"), sa.literal(row.updated_at or row.created_at or now, sa.DateTime),
                ).where(entries.c.id == row.id, entries.c.content != kept_content),
            ))
            conn.execute(sa.update(entries).where(entries.c.id == row.id).values(is_deleted=True, deleted_at=now))
            merged += 1
    return merged
