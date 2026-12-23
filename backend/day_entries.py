"""Finding and changing the entry that holds a writer's day, for every router that writes one."""
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

import models


def locked(query):
    """Lock the rows until commit, and reread them even if the session has already loaded them."""
    return query.with_for_update().populate_existing()


def entry_for_day(db: Session, user_id: str, day: str, lock: bool = False):
    """The day's live entry, or None."""
    query = db.query(models.JournalEntry).filter(
        models.JournalEntry.user_id == user_id,
        models.JournalEntry.entry_day == day,
        models.JournalEntry.is_deleted == False
    )
    return (locked(query) if lock else query).first()


def next_version(db: Session, user_id: str, day: str) -> int:
    """The version for a new entry. It continues from the day's deleted entries, so a page still open on one of
    them is told that its version is stale instead of writing over the new entry."""
    highest = db.query(func.max(models.JournalEntry.version)).filter(
        models.JournalEntry.user_id == user_id, models.JournalEntry.entry_day == day
    ).scalar()
    return (highest or 0) + 1


def replace_content(entry: models.JournalEntry, content: str) -> None:
    entry.content = content
    entry.version += 1
    entry.updated_at = datetime.utcnow()
