"""Earlier versions of an entry, kept so that replaced text can be brought back."""
import html
import re
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

import models

REVISION_MIN_GAP = timedelta(minutes=10)
MAX_REVISIONS = 20
SHRINK_RATIO = 0.5
UNVERSIONED_LOSS = 20
# These may hold the only copy of someone's words, so they are never trimmed.
KEEP_ALWAYS = ("merge", "import", "conflict")


def plain_text(content: str | None) -> str:
    return re.sub(r"<[^>]*>?", "", content or "")


def is_blank(content: str | None) -> bool:
    """No text and no image."""
    text = html.unescape(plain_text(content)).replace("\u200b", "").replace("\ufeff", "")
    return not text.strip() and "<img" not in (content or "").lower()


def lost_chars(old: str, new: str) -> int:
    """How many characters of `old` go when `new` replaces it: what is left between their common start and end."""
    shorter = min(len(old), len(new))
    start = 0
    while start < shorter and old[start] == new[start]:
        start += 1
    end = 0
    while end < shorter - start and old[-1 - end] == new[-1 - end]:
        end += 1
    return len(old) - start - end


def newest_first(db: Session, entry: models.JournalEntry):
    """The entry's revisions. Sessions do not autoflush, so callers flush before running this."""
    return db.query(models.EntryRevision).filter(models.EntryRevision.entry_id == entry.id).order_by(
        models.EntryRevision.created_at.desc(), models.EntryRevision.version.desc()
    )


def _kept_for_good(db: Session, entry: models.JournalEntry, content: str) -> bool:
    """Whether the entry already has this text as a revision that is never trimmed."""
    return newest_first(db, entry).filter(
        models.EntryRevision.content == content, models.EntryRevision.reason.in_(KEEP_ALWAYS)
    ).first() is not None


def snapshot_if_needed(
    db: Session, entry: models.JournalEntry, new_content: str, *,
    force_reason: str | None = None, versioned: bool = True, restoring: models.EntryRevision | None = None,
    now: datetime | None = None,
) -> bool:
    """Keep the entry's current text if replacing it with `new_content` calls for it. Does not commit.

    `versioned` is False for a save that did not name the version it was written on: its writer may never have
    seen the text it replaces. `restoring` is the revision being brought back, which is not trimmed.
    """
    if entry.content == new_content:
        return False
    now = now or datetime.utcnow()
    db.flush()
    # Only these pace new snapshots and are trimmed.
    ordinary = newest_first(db, entry).filter(models.EntryRevision.reason.notin_(KEEP_ALWAYS))

    reason = force_reason
    if not reason:
        old = plain_text(entry.content)
        lost = lost_chars(old, plain_text(new_content))
        if not versioned and lost >= UNVERSIONED_LOSS:
            if _kept_for_good(db, entry, entry.content):
                return False
            reason = "conflict"
        elif lost > SHRINK_RATIO * len(old):
            reason = "shrink"
    if not reason:
        newest = ordinary.first()
        if newest and now - newest.created_at <= REVISION_MIN_GAP:
            return False
        reason = "autosave"

    db.add(models.EntryRevision(
        entry_id=entry.id, content=entry.content, version=entry.version, reason=reason, created_at=now,
    ))
    db.flush()
    for revision in ordinary.offset(MAX_REVISIONS).all():
        if revision is not restoring:
            db.delete(revision)
    return True


def keep_imported_text(
    db: Session, entry: models.JournalEntry, content: str, created_at: datetime | None = None,
) -> bool:
    """Keep text from an archive beside the entry that already holds its day. Does not commit.

    Returns False when there is nothing to keep: the text is blank, or it is already there, as the entry itself or
    as a revision that is never trimmed.
    """
    if entry.content == content or is_blank(content):
        return False
    db.flush()
    if _kept_for_good(db, entry, content):
        return False
    # Version 0: this text was never a version of the entry.
    db.add(models.EntryRevision(
        entry_id=entry.id, content=content, version=0, reason="import", created_at=created_at or datetime.utcnow(),
    ))
    return True
