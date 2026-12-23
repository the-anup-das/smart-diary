from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified
from datetime import datetime
from pydantic import BaseModel, Field
from typing import Literal
from database import get_db
import models
import days
import server_settings
from preferences_store import prune_daily_keys, reader
from .auth import verify_session
import os
import re
import hashlib
import threading
from memory_service import ingest_diary_entry
from llm_router import LLMRouter, LLMUnavailable, get_router, resolve_route, told

router = APIRouter()

from ai_contracts.analysis import (  # noqa: F401  (schema names re-exported for existing imports)
    FeedbackReportSchema, EnergyAnalysisSchema, StimulationSignalsSchema, CognitionSignalsSchema,
    build_analysis_system_prompt, check_business_rules, PROMPT_VERSION,
)

# Entries longer than this are cut before analysis: the local model has a fixed context, and a
# report on the first 12k characters beats a failed request.
MAX_ANALYSIS_CHARS = int(os.getenv("MAX_ANALYSIS_CHARS", "12000"))


def _tokenize(text: str) -> set[str]:
    """Extract lowercase alphabetic words from text."""
    return set(re.findall(r'[a-zA-Z]{2,}', text.lower()))

def _compute_vocab_stats(user_id: str, current_text: str, current_entry_id: str, db: Session):
    """Compute vocabulary metrics by diffing current entry against all prior entries."""
    current_words = _tokenize(current_text)
    
    # Fetch all prior entries for this user (excluding current)
    prior_entries = db.query(models.JournalEntry.content).filter(
        models.JournalEntry.user_id == user_id,
        models.JournalEntry.id != current_entry_id
    ).all()
    
    historical_words = set()
    for (content,) in prior_entries:
        raw = re.sub(r'<[^>]*>?', '', content or "")
        historical_words |= _tokenize(raw)
    
    new_words = sorted(current_words - historical_words)
    all_vocab = historical_words | current_words
    
    return {
        "word_count": len(re.findall(r'[a-zA-Z]{2,}', current_text)),
        "unique_word_count": len(current_words),
        "new_words": new_words[:50],  # Cap at 50 to avoid huge payloads
        "total_vocabulary": len(all_vocab)
    }

def perform_ai_analysis(text: str, preferences: dict = {}, router: LLMRouter | None = None) -> tuple[FeedbackReportSchema, dict, dict]:
    """
    Core AI logic, extracted for testing and evaluation.
    Returns (parsed_report, usage, meta) where meta says which model produced it.
    Raises LLMUnavailable when neither the configured model nor the fallback answered.
    """
    router = router or get_router(preferences)
    custom_persona = preferences.get("custom_persona_prompt", "")
    system_prompt = build_analysis_system_prompt(custom_persona)
    result = router.structured(
        FeedbackReportSchema,
        [{"role": "system", "content": system_prompt}, {"role": "user", "content": text[:MAX_ANALYSIS_CHARS]}],
        temperature=0.2,
        max_tokens=2048,
        rules=check_business_rules,
    )
    if result.rule_problems:
        print(f"[analyze] accepted with unresolved rule problems: {result.rule_problems}", flush=True)
    meta = {**result.provenance, "promptVersion": PROMPT_VERSION, "attempts": result.attempts}
    return result.parsed, result.usage, meta

def _build_response(feedback, cached: bool = False, fallback_used: bool = False):
    """Standard response builder for feedback data."""
    return {
        "success": True,
        "cached": cached,
        "model": {
            "provider": feedback.model_provider,
            "name": feedback.model_name,
            "promptVersion": feedback.prompt_version,
            "fallbackUsed": fallback_used,
        },
        "feedback": {
            "id": feedback.id,
            "model": {"provider": feedback.model_provider, "name": feedback.model_name, "promptVersion": feedback.prompt_version, "fallbackUsed": fallback_used},
            "moodScore": feedback.mood_score,
            "energyData": feedback.energy_data,
            "stimulation": feedback.stimulation_data,
            "cognition": feedback.cognition_data,
            "sentiment": feedback.sentiment,
            "grammarScore": feedback.grammar_score,
            "grammarFixes": feedback.grammar_fixes,
            "openLoops": feedback.open_loops,
            "cognitiveReframes": feedback.cognitive_reframes,
            "topics": feedback.topics,
            "wordCount": feedback.word_count,
            "uniqueWordCount": feedback.unique_word_count,
            "newWords": feedback.new_words,
            "selfFocusScore": feedback.self_focus_score,
            "selfFocusFeedback": feedback.self_focus_feedback,
            "repetitiveWording": feedback.repetitive_wording,
            "detectedDecision": feedback.detected_decision,
            "emotionLabels": feedback.emotion_labels,
            "distressFlag": feedback.distress_flag,
        }
    }


class AnalyzeRequest(BaseModel):
    date: str | None = None  # the writer's local day


@router.post("/api/analyze")
def analyze_entry(payload: AnalyzeRequest | None = None, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    day = days.resolve_day(payload.date if payload else None)

    user = db.query(models.User).filter(models.User.id == user_id).first()
    preferences = user.preferences or {} if user else {}
    
    if preferences.get("pause_ai", False):
        return {"success": True, "paused": True, "feedback": None}
    
    entry = db.query(models.JournalEntry).filter(
        models.JournalEntry.user_id == user_id,
        models.JournalEntry.entry_day == day,
        models.JournalEntry.is_deleted == False
    ).first()
    
    raw_text = re.sub(r'<[^>]*>?', '', entry.content) if entry else ""
    
    if not entry or len(raw_text.strip()) < 10:
        raise HTTPException(status_code=400, detail="Entry is too short for meaningful analysis. Write a bit more!")
    
    # Compute SHA-256 hash of the stripped text
    content_hash = hashlib.sha256(raw_text.strip().encode('utf-8')).hexdigest()
    
    # Check if we already have a cached analysis for this exact content
    existing_feedback = db.query(models.FeedbackReport).filter(
        models.FeedbackReport.journal_entry_id == entry.id
    ).first()
    
    # A stored report is reused only when the text, the prompt version and the model all match,
    # so switching models or changing the prompt re-analyses instead of serving stale output.
    route = resolve_route(preferences)
    if (
        existing_feedback
        and existing_feedback.content_hash == content_hash
        and existing_feedback.prompt_version == PROMPT_VERSION
        and existing_feedback.model_name == route.model
    ):
        print(f"Cache HIT: returning stored analysis (hash: {content_hash[:12]}...)", flush=True)
        return _build_response(existing_feedback, cached=True)

    print(f"Cache MISS: asking {route.model} on {route.host} (hash: {content_hash[:12]}...)", flush=True)
    
    # Compute vocabulary stats
    vocab_stats = _compute_vocab_stats(user_id, raw_text, entry.id, db)
    
    try:
        preferences_now = reader(db, user_id, unless_paused=True)
        parsed, usage, meta = perform_ai_analysis(raw_text, preferences, get_router(preferences, preferences_now))
        print(f"Parsed analysis successfully: {parsed.sentiment} (Tokens: {usage['total_tokens']}, {meta['provider']}/{meta['model']})", flush=True)
        
        # Process Micro-actions persistence
        # The model call can take minutes: reread so that changes made meanwhile are kept.
        db.refresh(user, with_for_update=True)
        current_prefs = user.preferences or {}
        micro_actions_cache_key = f"energy_micro_actions_{day}"
        cached_actions_data = current_prefs.get(micro_actions_cache_key, {})
        
        existing_actions = cached_actions_data.get("actions", [])
        completed_actions = [a for a in existing_actions if a.get("completed")]
        completed_action_ids = {a.get("id") for a in completed_actions}
        
        new_actions = []
        for act in parsed.energyAnalysis.microActions:
            if act.id not in completed_action_ids:
                 new_actions.append({"id": act.id, "text": act.text, "completed": False})
                 
        final_actions = completed_actions + new_actions
        
        # Update preferences with merged actions
        new_prefs = dict(current_prefs)
        new_prefs[micro_actions_cache_key] = {"actions": final_actions}
        user.preferences = prune_daily_keys(new_prefs, day)
        
        # Battery Formula
        num_chargers = len(parsed.energyAnalysis.chargers)
        num_drainers = len(parsed.energyAnalysis.drainers)
        charger_ratio = num_chargers / (num_chargers + num_drainers) if (num_chargers + num_drainers) > 0 else 0.5
        
        num_controllables = len(parsed.energyAnalysis.controllables)
        num_uncontrollables = len(parsed.energyAnalysis.uncontrollables)
        agency_ratio = num_controllables / (num_controllables + num_uncontrollables) if (num_controllables + num_uncontrollables) > 0 else 0.5
        
        coherence_score = parsed.grammarScore / 10.0
        engagement_bonus = min(vocab_stats["word_count"] / 300.0, 1.0)
        completed_bonus = min(len(completed_actions) * 3, 15)
        
        battery_level = (
            (parsed.moodScore / 10.0) * 35
            + charger_ratio * 20
            + agency_ratio * 15
            + ((10 - parsed.selfFocusScore) / 10.0) * 15
            + coherence_score * 10
            + engagement_bonus * 5
        ) + completed_bonus
        
        # Topic Stress Amplifier
        high_stakes = ["finances", "mental_health", "family", "relationships"]
        if parsed.topics:
            dominant_topic = max(parsed.topics, key=lambda t: t.weight)
            if dominant_topic.topic in high_stakes and parsed.moodScore < 5:
                battery_level *= 0.93
                
        battery_level = max(0, min(100, battery_level))
        
        energy_data = {
            "battery_level": round(battery_level, 1),
            "chargers": parsed.energyAnalysis.chargers,
            "drainers": parsed.energyAnalysis.drainers,
            "controllables": [c.model_dump() for c in parsed.energyAnalysis.controllables],
            "uncontrollables": [u.model_dump() for u in parsed.energyAnalysis.uncontrollables],
            "rumination_level": parsed.energyAnalysis.ruminationLevel,
            "rumination_coaching": parsed.energyAnalysis.ruminationCoaching,
            "micro_actions": final_actions,
            "tomorrow_focus": getattr(parsed.energyAnalysis, 'tomorrowFocus', "Focus on resting and resetting for a fresh start tomorrow.")
        }

        feedback_data = {
            "mood_score": parsed.moodScore,
            "sentiment": parsed.sentiment,
            "grammar_score": parsed.grammarScore,
            "grammar_fixes": [f.model_dump() for f in parsed.grammarFixes],
            "open_loops": parsed.openLoops,
            "cognitive_reframes": [c.model_dump() for c in parsed.cognitiveReframes],
            "content_hash": content_hash,
            "topics": {t.topic: t.weight for t in parsed.topics},
            "word_count": vocab_stats["word_count"],
            "unique_word_count": vocab_stats["unique_word_count"],
            "new_words": vocab_stats["new_words"],
            "self_focus_score": parsed.selfFocusScore,
            "self_focus_feedback": parsed.selfFocusFeedback,
            "repetitive_wording": {
                "words": parsed.repetitiveWords,
                "feedback": parsed.repetitiveWordingFeedback
            },
            "detected_decision": parsed.detectedDecision,
            "emotion_labels": parsed.emotionLabels[:3],
            "distress_flag": parsed.distressFlag,
            "energy_data": energy_data,
            "stimulation_data": parsed.stimulation.model_dump(),
            "cognition_data": parsed.cognition.model_dump(),
            "prompt_tokens": usage["prompt_tokens"],
            "completion_tokens": usage["completion_tokens"],
            "total_tokens": usage["total_tokens"],
            "model_provider": meta["provider"],
            "model_name": meta["model"],
            "prompt_version": PROMPT_VERSION,
        }

        if existing_feedback:
            for key, value in feedback_data.items():
                setattr(existing_feedback, key, value)
            db.commit()
            db.refresh(existing_feedback)
            feedback = existing_feedback
        else:
            feedback = models.FeedbackReport(
                journal_entry_id=entry.id,
                **feedback_data
            )
            db.add(feedback)
            db.commit()
            db.refresh(feedback)
        
        # Persist open loops as tracked entities (deduplicate by hash)
        for loop_text in parsed.openLoops:
            loop_hash = hashlib.sha256(loop_text.strip().lower().encode('utf-8')).hexdigest()[:16]
            existing_loop = db.query(models.OpenLoop).filter(
                models.OpenLoop.user_id == user_id,
                models.OpenLoop.text_hash == loop_hash,
                models.OpenLoop.status.in_(["open", "pinned"])
            ).first()
            if not existing_loop:
                db.add(models.OpenLoop(
                    user_id=user_id,
                    text=loop_text.strip(),
                    text_hash=loop_hash,
                    source_entry_id=entry.id,
                    status="open"
                ))
        db.commit()
        
        # Trigger background memory ingestion
        threading.Thread(
            target=ingest_diary_entry,
            args=(user_id, raw_text, entry.entry_day, preferences, preferences_now),
            daemon=True
        ).start()

        return _build_response(feedback, fallback_used=bool(meta.get("fallbackUsed")))
    except LLMUnavailable as e:
        print(f"Analysis unavailable: {e}", flush=True)
        raise HTTPException(status_code=503, detail=told(e, "The AI model is not available right now. Your entry is saved; try again in a moment."))
    except HTTPException:
        raise
    except Exception:
        import traceback
        print("Analysis Error Traceback:", traceback.format_exc(), flush=True)
        raise HTTPException(status_code=500, detail="The reflection could not be finished. Your entry is saved; try again in a moment.")

class DailyIntentionsSchema(BaseModel):
    intentions: list[str] = Field(description="List of 3 journaling prompts.")

TIME_OF_DAY_CONFIG = {
    "morning": {
        "persona": "You are a serene morning journaling assistant. Generate exactly 3 insightful, energising journaling prompts to help the user set clear intentions and start their day with purpose.",
        "cache_key": "morning",
    },
    "afternoon": {
        "persona": "You are a midday check-in journaling coach. Generate exactly 3 reflective journaling prompts to help the user assess their progress, refocus energy, and stay grounded through the rest of the day.",
        "cache_key": "afternoon",
    },
    "evening": {
        "persona": "You are a calming evening journaling guide. Generate exactly 3 warm, reflective journaling prompts to help the user wind down, appreciate the day's moments, and process their emotions before nightfall.",
        "cache_key": "evening",
    },
    "night": {
        "persona": "You are a gentle night journaling companion. Generate exactly 3 peaceful, introspective journaling prompts to help the user release the day's weight, find gratitude, and ease into restful sleep.",
        "cache_key": "night",
    },
}

@router.get("/api/analyze/intentions")
def get_intentions(
    time_of_day: str = "morning",
    date: str | None = None,
    user_id: str = Depends(verify_session),
    db: Session = Depends(get_db)
):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Normalise and fallback
    tod = time_of_day.lower() if time_of_day.lower() in TIME_OF_DAY_CONFIG else "morning"
    config = TIME_OF_DAY_CONFIG[tod]

    day = days.resolve_day(date)
    prefs = user.preferences or {}

    # Cache key is per-slot-per-day e.g. "daily_intentions_evening"
    cache_field = f"daily_intentions_{config['cache_key']}"
    cached = prefs.get(cache_field, {})
    if cached.get("date") == day and "prompts" in cached:
        return {"intentions": cached["prompts"], "cached": True, "time_of_day": tod}

    # Fetch Open Loops for personalisation
    open_loops_objects = (
        db.query(models.OpenLoop)
        .filter(models.OpenLoop.user_id == user_id, models.OpenLoop.status.in_(["open", "pinned"]))
        .order_by(models.OpenLoop.status.desc(), models.OpenLoop.detected_at.asc())
        .limit(3)
        .all()
    )
    loop_texts = [l.text for l in open_loops_objects]

    system_instruction = config["persona"]
    if loop_texts:
        system_instruction += f" Where relevant, weave in these unresolved thoughts/tasks the user has been carrying: {', '.join(loop_texts)}."

    try:
        result = get_router(prefs, reader(db, user_id)).structured(
            DailyIntentionsSchema,
            [{"role": "system", "content": system_instruction}],
            temperature=0.7,
            max_tokens=400,
        )
        prompts = [p for p in result.parsed.intentions if p][:3]
        if not prompts:
            raise ValueError("no prompts returned")

        db.refresh(user, with_for_update=True)
        new_prefs = dict(user.preferences or {})
        new_prefs[cache_field] = {"date": day, "prompts": prompts}
        user.preferences = new_prefs
        db.commit()

        return {"intentions": prompts, "cached": False, "time_of_day": tod}
    except Exception as e:
        print("Intentions generation failed:", e)
        fallbacks = {
            "morning": [
                "What intention do I want to set for today?",
                "What am I looking forward to most this morning?",
                "What would make today feel meaningful?",
            ],
            "afternoon": [
                "How has my energy shifted since this morning?",
                "What's one thing I can let go of to refocus?",
                "What small win can I celebrate from the first half of today?",
            ],
            "evening": [
                "What moments from today am I grateful for?",
                "How did I show up for myself or others today?",
                "What do I want to feel before I sleep tonight?",
            ],
            "night": [
                "What thought do I want to release before I sleep?",
                "What is one thing that went well today, however small?",
                "What gentle intention do I want to carry into tomorrow?",
            ],
        }
        return {"intentions": fallbacks[tod], "cached": False, "time_of_day": tod, "error": "The AI model is not available right now."}

@router.get("/api/energy/today")
def get_energy_today(
    date: str | None = None,
    tz_offset: int | None = Query(default=None, ge=-840, le=840, description="Minutes east of UTC for the viewer"),
    user_id: str = Depends(verify_session),
    db: Session = Depends(get_db),
):
    day = days.resolve_day(date)

    entry = db.query(models.JournalEntry).filter(
        models.JournalEntry.user_id == user_id,
        models.JournalEntry.entry_day == day,
        models.JournalEntry.is_deleted == False
    ).first()
    
    if not entry:
        return {"success": False, "detail": "No entry today"}
        
    feedback = db.query(models.FeedbackReport).filter(
        models.FeedbackReport.journal_entry_id == entry.id
    ).first()
    
    if not feedback or not feedback.energy_data:
        return {"success": False, "detail": "No energy data found for today"}
        
    energy_data = dict(feedback.energy_data)
    
    # Sync micro-actions from cache to maintain completion state across reloads
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if user and user.preferences:
        cache_key = f"energy_micro_actions_{day}"
        if cache_key in user.preferences:
            cached_actions = user.preferences[cache_key].get("actions", [])
            if cached_actions:
                old_completed = sum(1 for a in energy_data.get("micro_actions", []) if a.get("completed", False))
                new_completed = sum(1 for a in cached_actions if a.get("completed", False))
                
                # Update battery level optimistically if actions were completed after analysis
                bonus_diff = (new_completed - old_completed) * 3
                energy_data["micro_actions"] = cached_actions
                energy_data["battery_level"] = min(100, max(0, energy_data.get("battery_level", 0) + bonus_diff))
                
    # A completed 3-Minute Reset today tops up the battery, the same way completed micro-actions do.
    from .calm import completed_resets_today, CALM_ENERGY_BONUS
    resets_today = completed_resets_today(user_id, db, day, tz_offset)
    if resets_today:
        energy_data["battery_level"] = min(100, round(energy_data.get("battery_level", 0) + CALM_ENERGY_BONUS, 1))
    energy_data["calm_resets_today"] = resets_today

    return {"success": True, "energy_data": energy_data}

@router.patch("/api/energy/actions/{action_id}")
def toggle_micro_action(action_id: str, date: str | None = None, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    day = days.resolve_day(date)
    user = db.query(models.User).filter(models.User.id == user_id).with_for_update().populate_existing().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
        
    preferences = user.preferences or {}
    cache_key = f"energy_micro_actions_{day}"
    
    actions_data = preferences.get(cache_key, {})
    actions = actions_data.get("actions", [])
    
    action_found = False
    for action in actions:
        if action.get("id") == action_id:
            action["completed"] = not action.get("completed", False)
            action_found = True
            break
            
    if not action_found:
        raise HTTPException(status_code=404, detail="Action not found or expired")
        
    new_prefs = dict(preferences)
    new_prefs[cache_key] = {"actions": actions}
    user.preferences = new_prefs
    flag_modified(user, "preferences")
    db.commit()
    
    return {"success": True, "actions": actions}

@router.get("/api/energy/domain-history")
def get_domain_history(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    seven_days_ago = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0) - __import__('datetime').timedelta(days=7)
    
    reports = db.query(models.FeedbackReport).join(models.JournalEntry).filter(
        models.JournalEntry.user_id == user_id,
        models.JournalEntry.date >= seven_days_ago,
        models.JournalEntry.is_deleted == False
    ).all()
    
    domain_agg = {}
    for report in reports:
        if report.topics:
            for topic, weight in report.topics.items():
                domain_agg[topic] = domain_agg.get(topic, 0) + weight
                
    total_weight = sum(domain_agg.values())
    
    history = []
    if total_weight > 0:
        for topic, weight in domain_agg.items():
            history.append({
                "topic": topic.replace("_", " ").title(),
                "percentage": round((weight / total_weight) * 100)
            })
            
    # Sort by highest percentage
    history = sorted(history, key=lambda x: x["percentage"], reverse=True)
    
    return {"success": True, "history": history}

@router.get("/api/user/usage")
def get_user_usage(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    def feedback_sums(local: bool):
        provider_filter = models.FeedbackReport.model_provider == "local" if local else (
            (models.FeedbackReport.model_provider != "local") | (models.FeedbackReport.model_provider.is_(None))
        )
        return db.query(
            func.sum(models.FeedbackReport.prompt_tokens).label("prompt"),
            func.sum(models.FeedbackReport.completion_tokens).label("completion"),
            func.sum(models.FeedbackReport.total_tokens).label("total"),
            func.count(models.FeedbackReport.id).label("count"),
        ).join(models.JournalEntry).filter(models.JournalEntry.user_id == user_id, provider_filter).first()

    def reset_sums(local: bool):
        """The 3-Minute Reset spends tokens too. Its plan says which model wrote it; one from before it did counts as cloud."""
        provider = models.CalmSession.plan[("model", "provider")].as_string()
        return db.query(
            func.sum(models.CalmSession.prompt_tokens).label("prompt"),
            func.sum(models.CalmSession.completion_tokens).label("completion"),
            func.sum(models.CalmSession.total_tokens).label("total"),
        ).filter(models.CalmSession.user_id == user_id, provider == "local" if local else (provider != "local") | provider.is_(None)).first()

    cloud, local = feedback_sums(False), feedback_sums(True)
    cloud_resets, local_resets = reset_sums(False), reset_sums(True)

    cloud_prompt = (cloud.prompt or 0) + (cloud_resets.prompt or 0)
    cloud_completion = (cloud.completion or 0) + (cloud_resets.completion or 0)
    cloud_total = (cloud.total or 0) + (cloud_resets.total or 0)
    local_total = (local.total or 0) + (local_resets.total or 0)

    settings = server_settings.current()
    price_in, price_out = settings.price_in_per_m, settings.price_out_per_m
    cost_known = price_in is not None and price_out is not None
    sources = server_settings.public_view()["sources"]
    from_environment = sources["price_in_per_m"] == sources["price_out_per_m"] == "environment"
    cost = round((cloud_prompt * price_in + cloud_completion * price_out) / 1_000_000, 4) if cost_known else 0.0  # a number, for pages that do not know cost_known

    return {
        "success": True,
        "usage": {
            "prompt_tokens": cloud_prompt + (local.prompt or 0) + (local_resets.prompt or 0),
            "completion_tokens": cloud_completion + (local.completion or 0) + (local_resets.completion or 0),
            "total_tokens": cloud_total + local_total,
            "cloud_tokens": cloud_total,
            "local_tokens": local_total,
            "analysis_count": (cloud.count or 0) + (local.count or 0),
            "local_analysis_count": local.count or 0,
            "cost_known": cost_known,
            "estimated_cost_usd": cost,
            "cost_note": (
                "No prices are saved for this model, so no estimate is shown." if not cost_known
                else "Estimated from the prices in the environment file, for cloud tokens only." if from_environment
                else "Estimated from the prices saved in Server settings, for cloud tokens only."
            ),
        }
    }
