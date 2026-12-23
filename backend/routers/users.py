from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status, Response
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.attributes import flag_modified
from database import get_db
from day_entries import entry_for_day, next_version, replace_content
import forgetting
import llm_router
import memory_service
import models
import server_settings
import days
from ownership import (
    OWNER, address_in_use, is_owner_email, lock_owner_choice, name_next_owner, role_of, same_address,
)
from preferences_store import AI_CHOICE_KEYS, apply_preference_patch, merge_client_preferences
from revisions import KEEP_ALWAYS, is_blank, keep_imported_text
from .auth import verify_session
from pydantic import BaseModel
from typing import Dict, Any, Optional, List

router = APIRouter()

class UserUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    preferences: Optional[Dict[str, Any]] = None

class FeedbackImport(BaseModel):
    moodScore: Optional[int] = None
    sentiment: Optional[str] = None
    topics: Optional[Any] = None
    cognitiveReframes: Optional[Any] = None
    grammarFixes: Optional[Any] = None
    openLoops: Optional[Any] = None
    energyData: Optional[Any] = None
    stimulationData: Optional[Any] = None
    cognitionData: Optional[Any] = None

class EarlierVersionImport(BaseModel):
    content: str
    created_at: Optional[Any] = None  # a value that is not a date does not stop the import

class EntryImport(BaseModel):
    id: str
    date: Optional[str] = None
    entryDay: Optional[Any] = None  # the writer's local day; without a usable one, the date decides
    content: str
    isDeleted: Optional[bool] = None
    earlierVersions: Optional[List[EarlierVersionImport]] = None
    feedback: Optional[FeedbackImport] = None

class OpenLoopImport(BaseModel):
    id: str
    text: str
    status: str
    detected_at: Optional[str] = None

class CalmSessionImport(BaseModel):
    entry_id: Optional[str] = None
    source: Optional[str] = "manual"
    rumination_level: Optional[str] = None
    rumination_type: Optional[str] = None
    loop_thought: Optional[str] = None
    plan: Optional[Any] = None
    personalized: Optional[bool] = False
    mind_before: Optional[int] = None
    mind_after: Optional[int] = None
    steps_completed: Optional[int] = 0
    duration_seconds: Optional[int] = 0
    note: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None

class FocusCheckinImport(BaseModel):
    date: str
    urges: Optional[int] = 0
    gave_in: Optional[bool] = False
    sleep_ok: Optional[bool] = None
    note: Optional[str] = None
    created_at: Optional[str] = None

class FocusPlanImport(BaseModel):
    id: Optional[str] = None
    behaviour: str
    category: Optional[str] = None
    objectives: Optional[str] = None
    problems: Optional[str] = None
    abstinence_days: Optional[int] = 7
    start_date: str
    status: Optional[str] = "active"
    rules: Optional[Any] = None
    replacements: Optional[Any] = None
    created_at: Optional[str] = None
    completed_at: Optional[str] = None
    checkins: Optional[List[FocusCheckinImport]] = None

class FocusUrgeImport(BaseModel):
    plan_id: Optional[str] = None
    logged_at: Optional[str] = None
    intensity: Optional[int] = None
    acted: Optional[bool] = False
    trigger: Optional[str] = None
    note: Optional[str] = None

class MindLogImport(BaseModel):
    date: str
    builder: str
    source: Optional[str] = "manual"
    created_at: Optional[str] = None

class ImportPayload(BaseModel):
    entries: List[EntryImport]
    openLoops: List[OpenLoopImport]
    calmSessions: Optional[List[CalmSessionImport]] = None
    focusPlans: Optional[List[FocusPlanImport]] = None
    focusUrges: Optional[List[FocusUrgeImport]] = None
    mindLogs: Optional[List[MindLogImport]] = None
    preferences: Optional[Dict[str, Any]] = None

@router.get("/api/users/me")
def get_me(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "preferences": user.preferences or {}
    }

@router.put("/api/users/me")
def update_me(data: UserUpdate, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    if data.email is not None:
        lock_owner_choice(db)  # nobody can take the address between the check and the commit
    user = db.query(models.User).filter(models.User.id == user_id).with_for_update().populate_existing().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if data.name is not None:
        user.name = data.name
    if data.email is not None:
        if data.email != user.email:
            own = same_address(data.email, user.email)  # only its case or spaces change
            if not own and is_owner_email(data.email) and role_of(db, user_id) != OWNER:
                raise HTTPException(status_code=409, detail="This address is reserved for the owner.")
            if address_in_use(db, data.email, besides=user_id):
                raise HTTPException(status_code=400, detail="Email already in use")
        user.email = data.email
    if data.preferences is not None:
        user.preferences = merge_client_preferences(user.preferences or {}, data.preferences)
        flag_modified(user, "preferences")
    
    db.commit()
    db.refresh(user)
    return {"success": True}

class PreferencesPatch(BaseModel):
    set: Optional[Dict[str, Any]] = None
    unset: Optional[List[str]] = None

@router.patch("/api/users/me/preferences")
def patch_preferences(data: PreferencesPatch, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.id == user_id).with_for_update().populate_existing().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    try:
        user.preferences = apply_preference_patch(user.preferences or {}, data.set or {}, data.unset or [])
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    flag_modified(user, "preferences")
    db.commit()
    return {"success": True, "preferences": user.preferences}

@router.delete("/api/users/me")
def delete_me(
    response: Response,
    later: BackgroundTasks,
    named: Optional[str] = Query(None, alias="user_id"),  # whose account the page shows; old pages do not say
    user_id: str = Depends(verify_session),
    db: Session = Depends(get_db),
):
    if named is not None and named != user_id:
        raise HTTPException(status_code=401, detail="Someone else is signed in.")
    lock_owner_choice(db)  # first, so that two people leaving at once wait here and not for each other's rows
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    was_owner = role_of(db, user_id) == OWNER
    db.delete(user)
    forgetting.note(db, user_id)
    db.flush()
    if was_owner:
        name_next_owner(db)  # the people who stay are not left without an owner
    if db.query(models.User.id).first():
        db.commit()
    else:  # whoever signs up next is a stranger and becomes the owner
        server_settings.forget_keys(db)
        llm_router.reset_caches()
        memory_service.reset_clients()
    # After the answer: the memory store can take seconds, and until then the page cannot tell the other tabs.
    later.add_task(forgetting.forget, user_id, sessionmaker(bind=db.get_bind()))
    response.delete_cookie("session")
    return {"success": True}

@router.get("/api/users/export")
def export_data(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    entries = db.query(models.JournalEntry).filter(models.JournalEntry.user_id == user_id).all()
    loops = db.query(models.OpenLoop).filter(models.OpenLoop.user_id == user_id).all()
    
    export_payload = {
        "profile": {
            "name": user.name,
            "email": user.email,
        },
        "preferences": dict(user.preferences or {}),
        "entries": [],
        "openLoops": [],
        "calmSessions": [],
        "focusPlans": [],
        "focusUrges": [],
        "mindLogs": [],
    }
    
    # Text that may exist nowhere else, by entry, newest first. Ordinary earlier versions are not exported.
    earlier_versions: Dict[str, list] = {}
    for r in db.query(models.EntryRevision).join(models.JournalEntry, models.JournalEntry.id == models.EntryRevision.entry_id).filter(
        models.JournalEntry.user_id == user_id, models.EntryRevision.reason.in_(KEEP_ALWAYS)
    ).order_by(models.EntryRevision.created_at.desc(), models.EntryRevision.version.desc()).all():
        earlier_versions.setdefault(r.entry_id, []).append({
            "content": r.content, "reason": r.reason, "created_at": r.created_at.isoformat(),
        })

    for entry in entries:
        fb = entry.feedback
        entry_data = {
            "id": entry.id,
            "date": entry.date.isoformat() if entry.date else None,
            "entryDay": entry.entry_day,
            "content": entry.content,
            "feedback": None
        }
        if entry.is_deleted:
            entry_data["isDeleted"] = True
        if entry.id in earlier_versions:
            entry_data["earlierVersions"] = earlier_versions[entry.id]
        if fb:
            entry_data["feedback"] = {
                "moodScore": fb.mood_score,
                "sentiment": fb.sentiment,
                "topics": fb.topics,
                "cognitiveReframes": fb.cognitive_reframes,
                "grammarFixes": fb.grammar_fixes,
                "openLoops": fb.open_loops,
                "energyData": fb.energy_data,
                "stimulationData": fb.stimulation_data,
                "cognitionData": fb.cognition_data,
            }
        export_payload["entries"].append(entry_data)
        
    for loop in loops:
        export_payload["openLoops"].append({
            "id": loop.id,
            "text": loop.text,
            "status": loop.status,
            "detected_at": loop.detected_at.isoformat() if loop.detected_at else None
        })
        
    calm_sessions = db.query(models.CalmSession).filter(models.CalmSession.user_id == user_id).all()
    for s in calm_sessions:
        export_payload["calmSessions"].append({
            "entry_id": s.entry_id,
            "source": s.source,
            "rumination_level": s.rumination_level,
            "rumination_type": s.rumination_type,
            "loop_thought": s.loop_thought,
            "plan": s.plan,
            "personalized": bool(s.personalized),
            "mind_before": s.mind_before,
            "mind_after": s.mind_after,
            "steps_completed": s.steps_completed,
            "duration_seconds": s.duration_seconds,
            "note": s.note,
            "started_at": s.started_at.isoformat() if s.started_at else None,
            "completed_at": s.completed_at.isoformat() if s.completed_at else None,
        })

    def _iso(ts):
        return ts.isoformat() if ts else None

    checkins_by_plan: Dict[str, list] = {}
    for c in db.query(models.FocusCheckin).filter(models.FocusCheckin.user_id == user_id).order_by(models.FocusCheckin.date).all():
        checkins_by_plan.setdefault(c.plan_id, []).append({
            "date": c.date, "urges": c.urges, "gave_in": bool(c.gave_in), "sleep_ok": c.sleep_ok, "note": c.note, "created_at": _iso(c.created_at),
        })
    for p in db.query(models.FocusPlan).filter(models.FocusPlan.user_id == user_id).order_by(models.FocusPlan.created_at).all():
        export_payload["focusPlans"].append({
            "id": p.id, "behaviour": p.behaviour, "category": p.category, "objectives": p.objectives, "problems": p.problems,
            "abstinence_days": p.abstinence_days, "start_date": p.start_date, "status": p.status, "rules": p.rules or [],
            "replacements": p.replacements or [], "created_at": _iso(p.created_at), "completed_at": _iso(p.completed_at),
            "checkins": checkins_by_plan.get(p.id, []),
        })
    for u in db.query(models.FocusUrge).filter(models.FocusUrge.user_id == user_id).order_by(models.FocusUrge.logged_at).all():
        export_payload["focusUrges"].append({
            "plan_id": u.plan_id, "logged_at": _iso(u.logged_at), "intensity": u.intensity, "acted": bool(u.acted), "trigger": u.trigger, "note": u.note,
        })
    for m in db.query(models.MindLog).filter(models.MindLog.user_id == user_id).order_by(models.MindLog.date).all():
        export_payload["mindLogs"].append({"date": m.date, "builder": m.builder, "source": m.source or "manual", "created_at": _iso(m.created_at)})

    return export_payload

@router.post("/api/users/import")
def import_data(payload: ImportPayload, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    # Map old IDs to new objects to maintain relations
    entry_id_map = {}
    entries_imported = 0
    earlier_versions_imported = 0
    
    from datetime import datetime, timezone

    def _parse(ts):
        try:
            return datetime.fromisoformat(ts) if ts else None
        except Exception:
            return None

    for entry_data in payload.entries:
        try:
            own_day = days.day_anchor(entry_data.entryDay)
        except (TypeError, ValueError):
            own_day = None
        entry_date = _parse(entry_data.date) or own_day or datetime.utcnow()
        entry_day = (own_day or entry_date).strftime("%Y-%m-%d")
        # A day holds one live entry. If it has one, the imported text is kept as an earlier version of it,
        # or takes its place when it is blank.
        # An entry that was deleted when it was exported stays deleted and has no say in who holds the day.
        entry = None if entry_data.isDeleted else entry_for_day(db, user_id, entry_day, lock=True)
        if entry and is_blank(entry.content) and not is_blank(entry_data.content):
            replace_content(entry, entry_data.content)
            stored = True
        elif entry:
            stored = keep_imported_text(db, entry, entry_data.content)
            earlier_versions_imported += stored
        else:
            entry = models.JournalEntry(
                user_id=user_id,
                content=entry_data.content,
                date=entry_date,
                entry_day=entry_day,
                version=next_version(db, user_id, entry_day),
                is_deleted=bool(entry_data.isDeleted),
                deleted_at=datetime.utcnow() if entry_data.isDeleted else None,
            )
            db.add(entry)
            stored = True
        db.flush() # Get the new ID, and let later rows for this day find what this one added
        
        entry_id_map[entry_data.id] = entry.id
        entries_imported += stored
        for earlier in (entry_data.earlierVersions or []):
            created_at = _parse(earlier.created_at)
            if created_at and created_at.tzinfo:
                created_at = created_at.astimezone(timezone.utc).replace(tzinfo=None)  # stored as UTC without an offset
            earlier_versions_imported += keep_imported_text(db, entry, earlier.content, created_at)
        
        has_feedback = db.query(models.FeedbackReport.id).filter(models.FeedbackReport.journal_entry_id == entry.id).first()
        if entry_data.feedback and not has_feedback:
            fb = entry_data.feedback
            new_fb = models.FeedbackReport(
                journal_entry_id=entry.id,
                mood_score=fb.moodScore,
                sentiment=fb.sentiment,
                topics=fb.topics,
                cognitive_reframes=fb.cognitiveReframes,
                grammar_fixes=fb.grammarFixes,
                open_loops=fb.openLoops,
                energy_data=fb.energyData,
                stimulation_data=fb.stimulationData,
                cognition_data=fb.cognitionData,
            )
            db.add(new_fb)

    for loop_data in payload.openLoops:
        try:
            detected_at = datetime.fromisoformat(loop_data.detected_at) if loop_data.detected_at else datetime.utcnow()
        except Exception:
            detected_at = datetime.utcnow()
            
        import hashlib
        text_hash = hashlib.sha256(loop_data.text.encode()).hexdigest()
        
        new_loop = models.OpenLoop(
            user_id=user_id,
            text=loop_data.text,
            text_hash=text_hash,
            status=loop_data.status,
            detected_at=detected_at
        )
        db.add(new_loop)

    for s in (payload.calmSessions or []):
        db.add(models.CalmSession(
            user_id=user_id,
            entry_id=entry_id_map.get(s.entry_id) if s.entry_id else None,
            source=s.source or "manual",
            rumination_level=s.rumination_level,
            rumination_type=s.rumination_type,
            loop_thought=s.loop_thought,
            plan=s.plan,
            personalized=bool(s.personalized),
            mind_before=s.mind_before,
            mind_after=s.mind_after,
            steps_completed=s.steps_completed or 0,
            duration_seconds=s.duration_seconds or 0,
            note=s.note,
            started_at=_parse(s.started_at) or datetime.utcnow(),
            completed_at=_parse(s.completed_at),
        ))

    # Focus plans keep their check-ins. Only one plan may be active; any further active one is recorded as abandoned.
    has_active = db.query(models.FocusPlan).filter(models.FocusPlan.user_id == user_id, models.FocusPlan.status == "active").first() is not None
    plan_id_map: Dict[str, str] = {}
    for p in (payload.focusPlans or []):
        status_value = p.status or "active"
        if status_value == "active":
            if has_active:
                status_value = "abandoned"
            has_active = True
        new_plan = models.FocusPlan(
            user_id=user_id, behaviour=p.behaviour, category=p.category, objectives=p.objectives, problems=p.problems,
            abstinence_days=p.abstinence_days or 7, start_date=p.start_date, status=status_value,
            rules=p.rules or [], replacements=p.replacements or [],
            created_at=_parse(p.created_at) or datetime.utcnow(), completed_at=_parse(p.completed_at),
        )
        db.add(new_plan)
        db.flush()
        if p.id:
            plan_id_map[p.id] = new_plan.id
        for c in (p.checkins or []):
            db.add(models.FocusCheckin(
                user_id=user_id, plan_id=new_plan.id, date=c.date, urges=c.urges or 0, gave_in=bool(c.gave_in),
                sleep_ok=c.sleep_ok, note=c.note, created_at=_parse(c.created_at) or datetime.utcnow(),
            ))
    for u in (payload.focusUrges or []):
        db.add(models.FocusUrge(
            user_id=user_id, plan_id=plan_id_map.get(u.plan_id) if u.plan_id else None,
            logged_at=_parse(u.logged_at) or datetime.utcnow(), intensity=u.intensity, acted=bool(u.acted), trigger=u.trigger, note=u.note,
        ))

    existing_logs = {(m.date, m.builder, m.source or "manual") for m in db.query(models.MindLog).filter(models.MindLog.user_id == user_id).all()}
    mind_logs_imported = 0
    for m in (payload.mindLogs or []):
        key = (m.date, m.builder, m.source or "manual")
        if key in existing_logs:
            continue
        existing_logs.add(key)
        db.add(models.MindLog(user_id=user_id, date=m.date, builder=m.builder, source=m.source or "manual", created_at=_parse(m.created_at) or datetime.utcnow()))
        mind_logs_imported += 1

    # Preferences from the backup fill in what this account has not set; nothing already chosen is overwritten.
    if payload.preferences:
        user = db.query(models.User).filter(models.User.id == user_id).first()
        if user:
            merged = {key: value for key, value in payload.preferences.items() if key not in AI_CHOICE_KEYS}
            merged.update(user.preferences or {})
            user.preferences = merged

    db.commit()
    return {
        "success": True,
        "entries_imported": entries_imported,
        "earlier_versions_imported": earlier_versions_imported,
        "loops_imported": len(payload.openLoops),
        "calm_sessions_imported": len(payload.calmSessions or []),
        "focus_plans_imported": len(payload.focusPlans or []),
        "focus_urges_imported": len(payload.focusUrges or []),
        "mind_logs_imported": mind_logs_imported,
    }

class MoodCheckin(BaseModel):
    mood: int  # 1-10, how the user feels *before* writing
    date: Optional[str] = None  # the writer's local day

@router.post("/api/users/checkin")
def mood_checkin(payload: MoodCheckin, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    """Record arrival mood for today — compared against the post-writing AI
    mood score to show whether journaling actually lifts the writer."""
    if not 1 <= payload.mood <= 10:
        raise HTTPException(status_code=422, detail="mood must be between 1 and 10")
    day = days.resolve_day(payload.date)
    user = db.query(models.User).filter(models.User.id == user_id).with_for_update().populate_existing().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    prefs = dict(user.preferences or {})
    moods = dict(prefs.get("arrival_moods", {}))
    moods[day] = payload.mood
    # Keep only the most recent 30 days
    prefs["arrival_moods"] = dict(sorted(moods.items())[-30:])
    user.preferences = prefs
    db.commit()
    return {"success": True}
