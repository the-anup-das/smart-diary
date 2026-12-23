from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import func
from sqlalchemy.orm.attributes import flag_modified
from datetime import date, datetime, timedelta
from pydantic import BaseModel, Field
from database import get_db
import days
import models
from .auth import verify_session
import openai
import os
import re
import builtins  # the endpoint parameter is named `range`, which shadows the built-in
from wellbeing import WELLBEING_AXES, RUMINATION_TO_CALM, average_axes

from llm_router import LLMUnavailable, get_router, told
from preferences_store import reader

router = APIRouter()


def _get_date_range(range_str: str):
    """Compute start date based on the range filter."""
    now = datetime.utcnow()
    if range_str == "week":
        return now - timedelta(days=7)
    elif range_str == "month":
        return now - timedelta(days=30)
    elif range_str == "year":
        return now - timedelta(days=365)
    else:  # "all"
        return datetime(2000, 1, 1)

def _get_previous_range(range_str: str):
    """Compute start/end date for the PREVIOUS period (for trend comparison)."""
    now = datetime.utcnow()
    if range_str == "week":
        start = now - timedelta(days=14)
        end = now - timedelta(days=7)
    elif range_str == "month":
        start = now - timedelta(days=60)
        end = now - timedelta(days=30)
    elif range_str == "year":
        start = now - timedelta(days=730)
        end = now - timedelta(days=365)
    else:
        return None, None
    return start, end


def _current_period(range_str: str, local_today: date) -> list:
    """Conditions selecting the entries of the chosen range. A day is the viewer's own; longer ranges go by timestamp."""
    if range_str == "day":
        return [models.JournalEntry.entry_day == local_today.isoformat()]
    return [models.JournalEntry.date >= _get_date_range(range_str)]


def _previous_period(range_str: str, local_today: date) -> list:
    """Conditions selecting the period before the chosen range; empty when there is none."""
    if range_str == "day":
        return [models.JournalEntry.entry_day == (local_today - timedelta(days=1)).isoformat()]
    start, end = _get_previous_range(range_str)
    if not start:
        return []
    return [models.JournalEntry.date >= start, models.JournalEntry.date < end]

@router.get("/api/insights")
def get_insights(
    range: str = Query(default="week", pattern="^(day|week|month|year|all)$"),
    tz_offset: int = Query(default=0, ge=-840, le=840, description="Minutes east of UTC for the viewer; used for day and weekday bucketing"),
    user_id: str = Depends(verify_session),
    db: Session = Depends(get_db)
):
    offset = timedelta(minutes=tz_offset)
    local_today = (datetime.utcnow() + offset).date()
    
    user = db.query(models.User).filter(models.User.id == user_id).first()
    prefs = user.preferences or {} if user else {}
    targets = prefs.get("targets", {
        "daily_words": 200,
        "target_mood": 7,
        "weekly_vocab": 10,
        "consistency_streak": 5,
        "weekly_loops": 3,
        "weekly_reframes": 3,
        "sentiment_diversity": 3
    })
    
    # Fetch all entries with feedback in the date range
    entries = (
        db.query(models.JournalEntry)
        .options(joinedload(models.JournalEntry.feedback))
        .filter(
            models.JournalEntry.user_id == user_id,
            *_current_period(range, local_today),
            models.JournalEntry.is_deleted == False
        )
        .order_by(models.JournalEntry.entry_day.asc(), models.JournalEntry.date.asc())
        .all()
    )
    
    # Build timeline data
    timeline = []
    sentiments = {}
    topic_totals = {}
    total_mood = 0
    total_grammar = 0
    analyzed_count = 0
    total_reframes = 0
    all_new_words = []
    total_self_focus = 0
    writing_style_highlights = []
    
    for entry in entries:
        fb = entry.feedback
        if not fb:
            continue
        
        analyzed_count += 1
        total_mood += (fb.mood_score or 0)
        total_grammar += (fb.grammar_score or 0)
        
        if fb.cognitive_reframes:
            total_reframes += len(fb.cognitive_reframes)
        
        # Sentiment distribution
        sent = fb.sentiment or "Unknown"
        sentiments[sent] = sentiments.get(sent, 0) + 1
        
        # Topic aggregation
        if fb.topics:
            for topic, weight in fb.topics.items():
                topic_totals[topic] = topic_totals.get(topic, 0) + weight
        
        # Collect new words
        if fb.new_words:
            all_new_words.extend(fb.new_words)
            
        # Writing Style
        if fb.self_focus_score is not None:
            total_self_focus += fb.self_focus_score
        
        if fb.repetitive_wording and fb.repetitive_wording.get("words"):
            writing_style_highlights.append({
                "date": entry.entry_day,
                "words": fb.repetitive_wording["words"],
                "feedback": fb.repetitive_wording.get("feedback", ""),
                "self_focus_feedback": fb.self_focus_feedback
            })
        
        timeline.append({
            "date": entry.entry_day,
            "moodScore": fb.mood_score,
            "grammarScore": fb.grammar_score,
            "sentiment": fb.sentiment,
            "wordCount": fb.word_count or 0,
            "uniqueWordCount": fb.unique_word_count or 0,
            "newWordCount": len(fb.new_words) if fb.new_words else 0,
        })
    
    # Normalize topic aggregation to percentages
    topic_total_sum = sum(topic_totals.values()) or 1
    topic_aggregation = {k: round(v / topic_total_sum, 3) for k, v in sorted(topic_totals.items(), key=lambda x: -x[1])}
    
    # Compute streak (consecutive days with entries, counting backwards from today)
    streak = 0
    all_user_entries = db.query(models.JournalEntry).options(joinedload(models.JournalEntry.feedback)).filter(
        models.JournalEntry.user_id == user_id,
        models.JournalEntry.is_deleted == False
    ).all()
    if all_user_entries:
        check_date = local_today
        entry_dates = {e.entry_day for e in all_user_entries}
        while check_date.isoformat() in entry_dates:
            streak += 1
            check_date -= timedelta(days=1)
    
    # Total vocabulary across ALL entries
    all_words = set()
    for entry in all_user_entries:
        raw = re.sub(r'<[^>]*>?', '', entry.content or "")
        all_words |= set(re.findall(r'[a-zA-Z]{2,}', raw.lower()))
    
    # --- Mood trend vs. previous period ---
    mood_trend = None
    previous_period = _previous_period(range, local_today)
    if previous_period and analyzed_count > 0:
        prev_entries = (
            db.query(models.JournalEntry)
            .filter(
                models.JournalEntry.user_id == user_id,
                *previous_period,
                models.JournalEntry.is_deleted == False
            )
            .all()
        )
        prev_mood_total = 0
        prev_count = 0
        for pe in prev_entries:
            if pe.feedback and pe.feedback.mood_score:
                prev_mood_total += pe.feedback.mood_score
                prev_count += 1
        if prev_count > 0:
            prev_avg = prev_mood_total / prev_count
            curr_avg = total_mood / analyzed_count
            mood_trend = round(curr_avg - prev_avg, 1)
    
    # --- Top new words (unique, most recent first, capped at 10) ---
    seen = set()
    top_new_words = []
    for w in reversed(all_new_words):
        wl = w.lower()
        if wl not in seen and len(wl) > 3:  # skip tiny words
            seen.add(wl)
            top_new_words.append(w)
            if len(top_new_words) >= 10:
                break
    
    # --- Open loops (tracked entities) ---
    open_loops = (
        db.query(models.OpenLoop)
        .filter(
            models.OpenLoop.user_id == user_id,
            models.OpenLoop.status.in_(["open", "pinned"])
        )
        .order_by(
            # pinned first, then oldest first
            models.OpenLoop.status.desc(),
            models.OpenLoop.detected_at.asc()
        )
        .limit(15)
        .all()
    )
    
    now = datetime.utcnow()
    open_loops_data = []
    for loop in open_loops:
        age_days = (now - loop.detected_at).days
        if age_days >= 7:
            urgency = "urgent"
        elif age_days >= 3:
            urgency = "aging"
        else:
            urgency = "fresh"
        open_loops_data.append({
            "id": loop.id,
            "text": loop.text,
            "status": loop.status,
            "urgency": urgency,
            "ageDays": age_days,
            "detectedAt": loop.detected_at.strftime("%Y-%m-%d"),
        })
    
    # --- Wellbeing profile: six capacities on one 0-100 scale, this period vs. the previous one ---
    current_feedbacks = [e.feedback for e in entries if e.feedback]
    previous_feedbacks = []
    if previous_period:
        previous_feedbacks = [
            pe.feedback for pe in (
                db.query(models.JournalEntry)
                .filter(
                    models.JournalEntry.user_id == user_id,
                    *previous_period,
                    models.JournalEntry.is_deleted == False,
                )
                .all()
            ) if pe.feedback
        ]
    current_profile, profile_entries = average_axes(current_feedbacks)
    previous_profile, previous_profile_entries = average_axes(previous_feedbacks)
    wellbeing = {
        "axes": [
            {
                "key": a["key"],
                "label": a["label"],
                "description": a["description"],
                "value": current_profile.get(a["key"]),
                "previous": previous_profile.get(a["key"]) if previous_profile_entries else None,
            }
            for a in WELLBEING_AXES
        ],
        "entries": profile_entries,
        "previousEntries": previous_profile_entries,
    }

    # --- Patterns: 28-day heatmap, weekday rhythm and overthinking trend, in the viewer's local days ---
    by_local_day: dict = {}
    for e in all_user_entries:
        d = date.fromisoformat(e.entry_day)
        info = by_local_day.setdefault(d, {"mood": None, "battery": None, "rumination": None})
        fb = e.feedback
        if fb:
            if fb.mood_score is not None:
                info["mood"] = fb.mood_score
            energy = fb.energy_data or {}
            if isinstance(energy.get("battery_level"), (int, float)):
                info["battery"] = round(energy["battery_level"])
            if energy.get("rumination_level"):
                info["rumination"] = str(energy["rumination_level"]).lower()
    window_start_utc = datetime.combine(local_today - timedelta(days=27), datetime.min.time()) - offset
    reset_days = {
        (s.started_at + offset).date()
        for s in db.query(models.CalmSession).filter(
            models.CalmSession.user_id == user_id,
            models.CalmSession.completed_at.isnot(None),
            models.CalmSession.started_at >= window_start_utc,
        ).all()
        if s.started_at
    }
    last28 = []
    for i in builtins.range(27, -1, -1):
        d = local_today - timedelta(days=i)
        info = by_local_day.get(d)
        last28.append({
            "date": d.isoformat(),
            "weekday": d.strftime("%a"),
            "hasEntry": info is not None,
            "mood": info["mood"] if info else None,
            "battery": info["battery"] if info else None,
            "rumination": info["rumination"] if info else None,
            "resetDone": d in reset_days,
        })
    weekday_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    weekday_acc = [{"entries": 0, "mood": 0.0, "mood_n": 0, "calm": 0.0, "calm_n": 0} for _ in builtins.range(7)]
    for d, info in by_local_day.items():
        acc = weekday_acc[d.weekday()]
        acc["entries"] += 1
        if info["mood"] is not None:
            acc["mood"] += info["mood"]
            acc["mood_n"] += 1
        if info["rumination"] in RUMINATION_TO_CALM:
            acc["calm"] += RUMINATION_TO_CALM[info["rumination"]]
            acc["calm_n"] += 1
    weekday = [
        {
            "day": weekday_names[i],
            "entries": acc["entries"],
            "avgMood": round(acc["mood"] / acc["mood_n"], 1) if acc["mood_n"] else None,
            "avgCalm": round(acc["calm"] / acc["calm_n"]) if acc["calm_n"] else None,
        }
        for i, acc in enumerate(weekday_acc)
    ]
    analysed28 = [d for d in last28 if d["mood"] is not None]
    looping28 = [d for d in analysed28 if d["rumination"] in ("moderate", "high")]
    patterns = {
        "tzOffset": tz_offset,
        "today": local_today.isoformat(),
        "analysedDays": sum(1 for info in by_local_day.values() if info["mood"] is not None),
        "last28": last28,
        "weekday": weekday,
        "overthinking": {
            "analysedDays": len(analysed28),
            "loopingDays": len(looping28),
            "highDays": sum(1 for d in looping28 if d["rumination"] == "high"),
            "resetDays": sum(1 for d in last28 if d["resetDone"]),
            "loopingDaysWithReset": sum(1 for d in looping28 if d["resetDone"]),
        },
    }

    # Count totals
    total_open = db.query(models.OpenLoop).filter(
        models.OpenLoop.user_id == user_id,
        models.OpenLoop.status.in_(["open", "pinned"])
    ).count()
    total_resolved = db.query(models.OpenLoop).filter(
        models.OpenLoop.user_id == user_id,
        models.OpenLoop.status.in_(["resolved", "dismissed"])
    ).count()
    
    top_sentiment = max(sentiments, key=sentiments.get) if sentiments else "—"

    # Gentle care nudge: sustained low mood over the last two weeks (needs a
    # meaningful sample so one bad day never triggers it)
    fortnight_ago = datetime.utcnow() - timedelta(days=14)
    recent_moods = [
        fb.mood_score
        for entry, fb in (
            db.query(models.JournalEntry, models.FeedbackReport)
            .join(models.FeedbackReport, models.FeedbackReport.journal_entry_id == models.JournalEntry.id)
            .filter(
                models.JournalEntry.user_id == user_id,
                models.JournalEntry.is_deleted == False,
                models.JournalEntry.date >= fortnight_ago,
                models.FeedbackReport.mood_score != None,
            )
            .all()
        )
    ]
    persistent_low_mood = len(recent_moods) >= 7 and (sum(recent_moods) / len(recent_moods)) < 4.5

    return {
        "persistentLowMood": persistent_low_mood,
        "wellbeing": wellbeing,
        "patterns": patterns,
        "summary": {
            "totalEntries": len(entries),
            "analyzedEntries": analyzed_count,
            "avgMood": round(total_mood / analyzed_count, 1) if analyzed_count else 0,
            "avgGrammar": round(total_grammar / analyzed_count, 1) if analyzed_count else 0,
            "moodTrend": mood_trend,
            "totalVocabulary": len(all_words),
            "topSentiment": top_sentiment,
            "currentStreak": streak,
        },
        "timeline": timeline,
        "topicAggregation": topic_aggregation,
        "sentimentDistribution": sentiments,
        "topNewWords": top_new_words,
        "openLoops": {
            "items": open_loops_data,
            "totalOpen": total_open,
            "totalResolved": total_resolved,
        },
        "targets": {
            "daily_words": { "current": sum(e["wordCount"] for e in timeline if e["date"] == local_today.isoformat()), "target": targets["daily_words"] },
            "target_mood": { "current": round(total_mood / analyzed_count, 1) if analyzed_count else 0, "target": targets["target_mood"] },
            "weekly_vocab": { "current": len(set(all_new_words)), "target": targets["weekly_vocab"] },
            "consistency_streak": { "current": streak, "target": targets["consistency_streak"] },
            "weekly_loops": { "current": total_resolved, "target": targets["weekly_loops"] },
            "weekly_reframes": { "current": total_reframes, "target": targets["weekly_reframes"] },
            "sentiment_diversity": { "current": len([s for s in sentiments if s != "—" and s != "Neutral"]), "target": targets["sentiment_diversity"] },
        },
        "writingStyle": {
            "avgSelfFocus": round(total_self_focus / analyzed_count, 1) if analyzed_count else 0,
            "highlights": writing_style_highlights[-5:] # Latest 5 highlights
        }
    }


# --- Weekly AI Review ---
class WeeklyReviewSchema(BaseModel):
    narrative: str = Field(description="A warm, honest 2-3 paragraph narrative of the user's week, written directly to them ('you'). Reference specific days.")
    winsOfTheWeek: list[str] = Field(description="2-4 concrete wins or bright spots pulled from the entries.")
    challenges: list[str] = Field(description="1-3 recurring difficulties or drains, stated gently but honestly.")
    recurringThemes: list[str] = Field(description="2-4 themes that appeared across multiple days (short phrases).")
    moodArc: str = Field(description="One sentence describing how mood moved across the week (e.g. 'Started heavy, lifted after Wednesday').")
    nextWeekFocus: str = Field(description="1-2 sentences suggesting a single meaningful focus for next week, grounded in this week's patterns.")

@router.get("/api/insights/weekly-review")
def get_weekly_review(
    refresh: bool = Query(default=False),
    user_id: str = Depends(verify_session),
    db: Session = Depends(get_db)
):
    """AI-synthesized narrative review of the trailing 7 days, cached per day."""
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    week_start = datetime.utcnow() - timedelta(days=7)
    entries = (
        db.query(models.JournalEntry)
        .filter(
            models.JournalEntry.user_id == user_id,
            models.JournalEntry.date >= week_start,
            models.JournalEntry.is_deleted == False,
        )
        .order_by(models.JournalEntry.entry_day.asc(), models.JournalEntry.date.asc())
        .all()
    )

    if len(entries) < 2:
        return {"available": False, "entryCount": len(entries),
                "reason": "Write at least 2 entries this week to unlock your review."}

    # Cache key ties to today + entry count, so the review regenerates when a
    # new day starts or another entry lands — not on every page visit.
    prefs = user.preferences or {}
    cache_key = f"{datetime.utcnow().strftime('%Y-%m-%d')}:{len(entries)}"
    cached = prefs.get("weekly_review_cache")
    if cached and cached.get("key") == cache_key and not refresh:
        return {"available": True, "review": cached["data"], "entryCount": len(entries), "cached": True}

    digest_lines = []
    for entry in entries:
        fb = entry.feedback
        day = days.day_anchor(entry.entry_day).strftime("%A %b %d")
        mood = f"mood {fb.mood_score}/10, {fb.sentiment}" if fb and fb.mood_score else "not analyzed"
        topics = ", ".join(sorted(fb.topics, key=fb.topics.get, reverse=True)[:3]) if fb and fb.topics else ""
        text = re.sub(r"<[^>]*>?", "", entry.content or "")[:400]
        digest_lines.append(f"### {day} ({mood}){f' — topics: {topics}' if topics else ''}\n{text}")

    try:
        result = get_router(prefs, reader(db, user_id)).structured(
            WeeklyReviewSchema,
            [
                {"role": "system", "content": (
                    "You are a reflective journaling coach writing a weekly review for this user. "
                    "Base everything strictly on their entries below — quote or reference real details. "
                    "Be warm and specific; never invent events that aren't in the text."
                )},
                {"role": "user", "content": "My journal entries from the past week:\n\n" + "\n\n".join(digest_lines)},
            ],
            temperature=0.4,
            max_tokens=1500,
        )
    except LLMUnavailable as e:
        print(f"Weekly review unavailable: {e}", flush=True)
        raise HTTPException(status_code=503, detail=told(e, "The AI model is not available right now. Try again in a moment."))
    review = result.parsed.model_dump()
    review["model"] = result.provenance

    # The model call can take minutes: reread so that changes made meanwhile are kept.
    db.refresh(user, with_for_update=True)
    prefs = dict(user.preferences or {})
    prefs["weekly_review_cache"] = {"key": cache_key, "data": review}
    user.preferences = prefs
    flag_modified(user, "preferences")
    db.commit()

    return {"available": True, "review": review, "entryCount": len(entries), "cached": False}


# --- Open Loop Actions ---
class LoopAction(BaseModel):
    action: str  # "resolve", "dismiss", "pin", "reopen"

@router.get("/api/open-loops")
def get_open_loops(
    user_id: str = Depends(verify_session),
    db: Session = Depends(get_db)
):
    open_loops = (
        db.query(models.OpenLoop)
        .filter(
            models.OpenLoop.user_id == user_id,
            models.OpenLoop.status.in_(["open", "pinned"])
        )
        .order_by(
            models.OpenLoop.status.desc(),
            models.OpenLoop.detected_at.asc()
        )
        .limit(5)
        .all()
    )
    return {"items": [{"id": loop.id, "text": loop.text, "status": loop.status} for loop in open_loops]}


@router.patch("/api/open-loops/{loop_id}")
def update_open_loop(
    loop_id: str,
    data: LoopAction,
    user_id: str = Depends(verify_session),
    db: Session = Depends(get_db)
):
    loop = db.query(models.OpenLoop).filter(
        models.OpenLoop.id == loop_id,
        models.OpenLoop.user_id == user_id
    ).first()
    if not loop:
        raise HTTPException(status_code=404, detail="Loop not found")
    
    if data.action == "resolve":
        loop.status = "resolved"
        loop.resolved_at = datetime.utcnow()
    elif data.action == "dismiss":
        loop.status = "dismissed"
        loop.resolved_at = datetime.utcnow()
    elif data.action == "pin":
        loop.status = "pinned"
        loop.resolved_at = None
    elif data.action == "reopen":
        loop.status = "open"
        loop.resolved_at = None
    else:
        raise HTTPException(status_code=400, detail="Invalid action")
    
    db.commit()
    return {"success": True, "id": loop.id, "status": loop.status}
