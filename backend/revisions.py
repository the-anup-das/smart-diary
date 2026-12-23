"""Earlier versions of an entry, kept so that replaced text can be brought back."""
import re
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

import models

REVISION_MIN_GAP = timedelta(minutes=10)
MAX_REVISIONS = 20
SHRINK_RATIO = 0.5
# These may hold the only copy of someone's words, so they are never trimmed.
KEEP_ALWAYS = ("merge", "import", "conflict")


def plain_text(content: str | None) -> str:
    return re.sub(r"<[^>]*>?", "", content or "")


def newest_first(db: Session, entry: models.JournalEntry):
    """The entry's revisions. Sessions do not autoflush, so callers flush before running this."""
    return db.query(models.EntryRevision).filter(models.EntryRevision.entry_id == entry.id).order_by(
        models.EntryRevision.created_at.desc(), models.EntryRevision.version.desc()
    )


def snapshot_if_needed(
    db: Session, entry: models.JournalEntry, new_content: str, *,
    force_reason: str | None = None, now: datetime | None = None,
) -> bool:
    """Keep the entry's current text if replacing it with `new_content` calls for it. Does not commit."""
    if entry.content == new_content:
        return False
    now = now or datetime.utcnow()
    db.flush()
    # The entry's own earlier text, which paces new snapshots and is trimmed; the rest came from elsewhere.
    own = newest_first(db, entry).filter(models.EntryRevision.reason.notin_(KEEP_ALWAYS))

    reason = force_reason
    if not reason and len(plain_text(new_content)) < SHRINK_RATIO * len(plain_text(entry.content)):
        reason = "shrink"
    if not reason:
        newest = own.first()
        if newest and now - newest.created_at <= REVISION_MIN_GAP:
            return False
        reason = "autosave"

    db.add(models.EntryRevision(
        entry_id=entry.id, content=entry.content, version=entry.version, reason=reason, created_at=now,
    ))
    db.flush()
    for old in own.offset(MAX_REVISIONS).all():
        db.delete(old)
    return True


def keep_imported_text(db: Session, entry: models.JournalEntry, content: str) -> bool:
    """Keep text from an archive beside the entry that already holds its day. Does not commit.

    Returns False when the text is already there: as the entry itself, or as a revision that is never trimmed.
    """
    if entry.content == content:
        return False
    db.flush()
    if newest_first(db, entry).filter(
        models.EntryRevision.content == content, models.EntryRevision.reason.in_(KEEP_ALWAYS)
    ).first():
        return False
    # Version 0: this text was never a version of the entry.
    db.add(models.EntryRevision(entry_id=entry.id, content=content, version=0, reason="import"))
    return True
