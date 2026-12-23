from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from datetime import datetime
from pydantic import BaseModel
from database import get_db
import days
import models
from revisions import newest_first, plain_text, snapshot_if_needed
from .auth import verify_session
import os
import re as _re

router = APIRouter()

MAX_ENTRY_CHARS = int(os.getenv("MAX_ENTRY_CHARS", "500000"))

class EntryUpdate(BaseModel):
    content: str
    date: str | None = None  # the writer's local day, YYYY-MM-DD; omitted = today in UTC
    base_version: int | None = None  # the version this text was written on (0 = no entry yet); omitted = overwrite
    user_id: str | None = None  # whose text it is; refused when someone else is signed in by now


def _locked(query):
    """Lock the rows until commit, and reread them even if the session has already loaded them."""
    return query.with_for_update().populate_existing()


def _entry_for_day(db: Session, user_id: str, day: str, lock: bool = False):
    query = db.query(models.JournalEntry).filter(
        models.JournalEntry.user_id == user_id,
        models.JournalEntry.entry_day == day,
        models.JournalEntry.is_deleted == False
    )
    return (_locked(query) if lock else query).first()


def _own_entry(db: Session, user_id: str, entry_id: str, lock: bool = False):
    query = db.query(models.JournalEntry).filter(
        models.JournalEntry.id == entry_id,
        models.JournalEntry.user_id == user_id,
        models.JournalEntry.is_deleted == False
    )
    entry = (_locked(query) if lock else query).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")
    return entry


def _next_version(db: Session, user_id: str, day: str) -> int:
    """The version for a new entry. It continues from the day's deleted entries, so a page still open on one of
    them is told that its version is stale instead of writing over the new entry."""
    highest = db.query(func.max(models.JournalEntry.version)).filter(
        models.JournalEntry.user_id == user_id, models.JournalEntry.entry_day == day
    ).scalar()
    return (highest or 0) + 1


def _replace_content(entry: models.JournalEntry, content: str) -> None:
    entry.content = content
    entry.version += 1
    entry.updated_at = datetime.utcnow()


def _stale_entry(entry: models.JournalEntry) -> HTTPException:
    return HTTPException(status_code=409, detail={
        "code": "stale_entry", "id": entry.id, "version": entry.version, "content": entry.content,
    })


def _day_response(db: Session, user_id: str, day: str) -> dict:
    entry = _entry_for_day(db, user_id, day)
    if not entry:
        return {"content": "", "id": None, "version": 0, "day": day}
    return {"content": entry.content, "id": entry.id, "version": entry.version, "day": day}


@router.get("/api/entries/today")
def get_today_entry(date: str | None = None, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    return _day_response(db, user_id, days.resolve_day(date))

@router.get("/api/entries/by-date")
def get_entry_by_date(date: str, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    """Load the entry for a specific past day (backfill editing)."""
    return _day_response(db, user_id, days.resolve_day(date))

@router.post("/api/entries")
def upsert_entry(data: EntryUpdate, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    if data.user_id is not None and data.user_id != user_id:
        raise HTTPException(status_code=401, detail="Someone else is signed in.")
    if len(data.content) > MAX_ENTRY_CHARS:
        raise HTTPException(status_code=422, detail="Entry is too long to save.")
    day = days.resolve_day(data.date)

    # Locked, so two saves at once cannot both start from the same version.
    entry = _entry_for_day(db, user_id, day, lock=True)
    if entry:
        if data.base_version is not None and data.base_version != entry.version:
            raise _stale_entry(entry)
        if entry.content != data.content:
            snapshot_if_needed(db, entry, data.content, versioned=data.base_version is not None)
            _replace_content(entry, data.content)
    else:
        entry = models.JournalEntry(
            user_id=user_id, content=data.content, entry_day=day, date=days.day_anchor(day),
            version=_next_version(db, user_id, day),
        )
        db.add(entry)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            winner = _entry_for_day(db, user_id, day)
            if not winner:
                raise
            raise _stale_entry(winner)

    # Read before the commit: after it another save can change the row, and its version is not the one saved here.
    saved = {"success": True, "id": entry.id, "version": entry.version, "day": day}
    db.commit()
    return saved

@router.get("/api/entries/history")
def get_entry_history(skip: int = 0, limit: int = 50, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    """Return entries with feedback summaries for the history timeline."""
    import re
    entries = (
        db.query(models.JournalEntry)
        .options(joinedload(models.JournalEntry.feedback))
        .filter(models.JournalEntry.user_id == user_id, models.JournalEntry.is_deleted == False)
        .order_by(models.JournalEntry.date.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    
    result = []
    for entry in entries:
        # Strip HTML for preview
        raw = re.sub(r'<[^>]*>?', '', entry.content or "")
        preview = raw[:200].strip()
        word_count = len(re.findall(r'[a-zA-Z]{2,}', raw))
        
        fb = entry.feedback
        result.append({
            "id": entry.id,
            "date": entry.entry_day,
            "preview": preview,
            "wordCount": word_count,
            "content": entry.content,
            "feedback": {
                "moodScore": fb.mood_score,
                "sentiment": fb.sentiment,
                "grammarScore": fb.grammar_score,
                "topics": fb.topics,
                "openLoops": fb.open_loops,
                "grammarFixes": fb.grammar_fixes,
                "cognitiveReframes": fb.cognitive_reframes,
            } if fb else None,
        })
    
    return {"entries": result}

@router.get("/api/entries/context")
def get_entry_context(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    """Fetch lightweight context for the layout (e.g. latest mood score for theming)."""
    # Find the most recent entry that has a feedback score
    latest_with_feedback = (
        db.query(models.JournalEntry)
        .options(joinedload(models.JournalEntry.feedback))
        .filter(models.JournalEntry.user_id == user_id, models.JournalEntry.is_deleted == False)
        .join(models.FeedbackReport)
        .filter(models.FeedbackReport.mood_score.isnot(None))
        .order_by(models.JournalEntry.date.desc())
        .first()
    )
    
    mood_score = 7 # Default to "Good/Green" if no history
    if latest_with_feedback and latest_with_feedback.feedback:
        mood_score = latest_with_feedback.feedback.mood_score
        
    return {"latest_mood": mood_score}

from datetime import timedelta

@router.get("/api/entries/echoes")
def get_entry_echoes(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    """Finds an older entry that shares a similar mood/topic with recent entries."""
    recent_limit = datetime.utcnow() - timedelta(days=3)
    recent_entries = (
        db.query(models.JournalEntry)
        .options(joinedload(models.JournalEntry.feedback))
        .filter(models.JournalEntry.user_id == user_id, models.JournalEntry.date >= recent_limit, models.JournalEntry.is_deleted == False)
        .join(models.FeedbackReport)
        .all()
    )
    
    if not recent_entries:
        return {"echo": None}

    recent_sentiments = [e.feedback.sentiment for e in recent_entries if e.feedback and e.feedback.sentiment]
    if not recent_sentiments:
        return {"echo": None}
        
    dominant_sentiment = max(set(recent_sentiments), key=recent_sentiments.count)
    
    echo_threshold = datetime.utcnow() - timedelta(days=7)
    echo_entry = (
        db.query(models.JournalEntry)
        .options(joinedload(models.JournalEntry.feedback))
        .filter(
            models.JournalEntry.user_id == user_id,
            models.JournalEntry.date < echo_threshold,
            models.JournalEntry.is_deleted == False
        )
        .join(models.FeedbackReport)
        .filter(models.FeedbackReport.sentiment == dominant_sentiment)
        .order_by(models.JournalEntry.date.desc())
        .first()
    )
    
    if not echo_entry:
        return {"echo": None}
        
    import re
    preview = re.sub(r'<[^>]*>?', '', echo_entry.content or "")[:300].strip() + "..."
        
    return {
        "echo": {
            "id": echo_entry.id,
            "date": days.day_anchor(echo_entry.entry_day).strftime("%B %d, %Y"),
            "content": preview,
            "sentiment": dominant_sentiment,
            "similarity_reason": f"You also felt '{dominant_sentiment}' on this day."
        }
    }

@router.get("/api/entries/search")
def search_entries(
    q: str = "",
    mood_min: int = None,
    mood_max: int = None,
    sentiment: str = None,
    topic: str = None,
    date_from: str = None,
    date_to: str = None,
    user_id: str = Depends(verify_session),
    db: Session = Depends(get_db),
):
    """Full-text search over entries with optional mood/sentiment/topic/date filters."""
    import re

    query = (
        db.query(models.JournalEntry)
        .options(joinedload(models.JournalEntry.feedback))
        .filter(models.JournalEntry.user_id == user_id, models.JournalEntry.is_deleted == False)
    )
    q = (q or "").strip()
    if q:
        # Escape LIKE wildcards so "100%" or "_" match literally instead of everything.
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.filter(models.JournalEntry.content.ilike(f"%{escaped}%", escape="\\"))

    def _parse_date(value: str, label: str) -> str:
        try:
            return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=422, detail=f"{label} must be a YYYY-MM-DD date.")

    if date_from:
        query = query.filter(models.JournalEntry.entry_day >= _parse_date(date_from, "date_from"))
    if date_to:
        query = query.filter(models.JournalEntry.entry_day <= _parse_date(date_to, "date_to"))

    entries = query.order_by(models.JournalEntry.date.desc()).limit(500).all()

    # Feedback-based filters run in Python: per-user entry counts are tiny (one
    # entry a day), and the topics column is generic JSON we can't index into portably.
    results = []
    for entry in entries:
        fb = entry.feedback
        if mood_min is not None and (not fb or fb.mood_score is None or fb.mood_score < mood_min):
            continue
        if mood_max is not None and (not fb or fb.mood_score is None or fb.mood_score > mood_max):
            continue
        if sentiment and (not fb or fb.sentiment != sentiment):
            continue
        if topic and (not fb or not fb.topics or topic not in fb.topics):
            continue

        raw = re.sub(r"<[^>]*>?", "", entry.content or "")
        # Build a snippet centred on the first match so users see the hit in context
        snippet = raw[:200].strip()
        if q:
            pos = raw.lower().find(q.lower())
            if pos >= 0:
                start = max(0, pos - 90)
                end = min(len(raw), pos + len(q) + 90)
                snippet = ("…" if start > 0 else "") + raw[start:end].strip() + ("…" if end < len(raw) else "")

        results.append({
            "id": entry.id,
            "date": entry.entry_day,
            "displayDate": days.day_anchor(entry.entry_day).strftime("%B %d, %Y"),
            "snippet": snippet,
            "content": entry.content,
            "moodScore": fb.mood_score if fb else None,
            "sentiment": fb.sentiment if fb else None,
            "topics": fb.topics if fb else None,
        })
        if len(results) >= 50:
            break

    return {"results": results, "total": len(results)}

@router.get("/api/entries/on-this-day")
def get_on_this_day(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    """Resurface entries written exactly 1 week / 1 month / 6 months / 1 year ago."""
    import re
    today = datetime.utcnow().date()
    lookbacks = [
        ("1 week ago", today - timedelta(days=7)),
        ("1 month ago", today - timedelta(days=30)),
        ("6 months ago", today - timedelta(days=182)),
        ("1 year ago", today - timedelta(days=365)),
    ]

    memories = []
    for label, target in lookbacks:
        entry = (
            db.query(models.JournalEntry)
            .filter(
                models.JournalEntry.user_id == user_id,
                models.JournalEntry.is_deleted == False,
                models.JournalEntry.entry_day == target.isoformat(),
            )
            .first()
        )
        if entry:
            raw = re.sub(r"<[^>]*>?", "", entry.content or "")
            memories.append({
                "id": entry.id,
                "label": label,
                "date": days.day_anchor(entry.entry_day).strftime("%B %d, %Y"),
                "preview": raw[:280].strip() + ("…" if len(raw) > 280 else ""),
                "moodScore": entry.feedback.mood_score if entry.feedback else None,
            })

    return {"memories": memories}

@router.get("/api/entries/{entry_id}/revisions")
def list_revisions(entry_id: str, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    """Earlier versions of an entry, newest first."""
    entry = _own_entry(db, user_id, entry_id)
    revisions = []
    for revision in newest_first(db, entry).all():
        text = plain_text(revision.content)
        revisions.append({
            "id": revision.id,
            "version": revision.version,
            "reason": revision.reason,
            "created_at": revision.created_at.isoformat(),
            "words": len(_re.findall(r"[a-zA-Z]{2,}", text)),  # counted as in the history list
            "preview": text[:160].strip(),
        })
    return {"revisions": revisions}

@router.post("/api/entries/{entry_id}/revisions/{revision_id}/restore")
def restore_revision(entry_id: str, revision_id: str, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    """Make an earlier version the current text. The text it replaces becomes a revision itself."""
    entry = _own_entry(db, user_id, entry_id, lock=True)
    revision = db.query(models.EntryRevision).filter(
        models.EntryRevision.id == revision_id, models.EntryRevision.entry_id == entry.id
    ).first()
    if not revision:
        raise HTTPException(status_code=404, detail="Version not found")
    if entry.content != revision.content:
        snapshot_if_needed(db, entry, revision.content, force_reason="restore", restoring=revision)
        _replace_content(entry, revision.content)
    restored = {"success": True, "id": entry.id, "version": entry.version, "content": entry.content}  # as in upsert_entry
    db.commit()
    return restored

@router.delete("/api/entries/{id}")
def soft_delete_entry(id: str, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    entry = db.query(models.JournalEntry).filter(models.JournalEntry.id == id, models.JournalEntry.user_id == user_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")
    
    entry.is_deleted = True
    entry.deleted_at = datetime.utcnow()
    db.commit()
    return {"success": True}

@router.get("/api/entries/bright-spot")
def get_bright_spot(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    """A randomly chosen past high-mood entry — surfaced on heavy days as a
    savoring exercise ('a good day worth revisiting')."""
    from sqlalchemy import func as sa_func
    import re as _re

    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    for threshold in (8, 7):
        row = (
            db.query(models.JournalEntry, models.FeedbackReport)
            .join(models.FeedbackReport, models.FeedbackReport.journal_entry_id == models.JournalEntry.id)
            .filter(
                models.JournalEntry.user_id == user_id,
                models.JournalEntry.is_deleted == False,
                models.JournalEntry.date < today_start,
                models.FeedbackReport.mood_score >= threshold,
            )
            .order_by(sa_func.random())
            .first()
        )
        if row:
            entry, fb = row
            text = _re.sub(r"<[^>]*>?", "", entry.content or "")
            return {
                "found": True,
                "date": entry.entry_day,
                "displayDate": days.day_anchor(entry.entry_day).strftime("%B %d, %Y"),
                "moodScore": fb.mood_score,
                "snippet": text[:220].strip(),
            }
    return {"found": False}


@router.get("/api/entries/vocabulary")
def get_vocabulary(
    limit: int = Query(default=4000, ge=100, le=10000),
    user_id: str = Depends(verify_session),
    db: Session = Depends(get_db),
):
    """
    Words the writer has used before, most frequent first, for the editor's Tab completion.
    Only words of four letters or more are worth completing; a trailing possessive is folded
    into the base word so "manager's" strengthens "manager".
    """
    rows = db.query(models.JournalEntry.content).filter(
        models.JournalEntry.user_id == user_id,
        models.JournalEntry.is_deleted == False,
    ).all()
    counts: dict = {}
    for (content,) in rows:
        text = _re.sub(r"<[^>]*>?", " ", content or "")
        for token in _re.findall(r"[A-Za-z][A-Za-z']{3,}", text):
            word = _re.sub(r"'s?$", "", token.lower())
            if len(word) >= 4:
                counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return {"words": [{"w": w, "n": n} for w, n in ranked], "total": len(counts)}


@router.get("/api/entries/streak")
def get_streak(
    tz_offset: int = Query(default=0, ge=-840, le=840, description="Minutes east of UTC for the viewer"),
    user_id: str = Depends(verify_session),
    db: Session = Depends(get_db),
):
    """Consecutive days with an entry, in the viewer's local days, and whether today has one yet."""
    from datetime import timedelta as _timedelta
    today = (datetime.utcnow() + _timedelta(minutes=tz_offset)).date()
    written_days = {
        day
        for (day,) in db.query(models.JournalEntry.entry_day).filter(
            models.JournalEntry.user_id == user_id,
            models.JournalEntry.is_deleted == False,
        ).all()
    }
    wrote_today = today.isoformat() in written_days
    streak = 0
    cursor = today if wrote_today else today - _timedelta(days=1)
    while cursor.isoformat() in written_days:
        streak += 1
        cursor -= _timedelta(days=1)
    return {"streak": streak, "wroteToday": wrote_today}
