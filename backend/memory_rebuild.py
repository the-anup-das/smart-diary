"""Builds a person's long-term memory again from their analysed entries, for example after a change of embedder.

Progress is kept in this process, so a restart ends a rebuild and forgets it.
"""
import re
import threading
from typing import Callable

from sqlalchemy.orm import Session

import memory_service
import models

_rebuilds: dict[str, dict] = {}  # by person: the running or last rebuild
_starting = threading.Lock()
_CHANGED = "the embedding model was changed. Start again."


class _Stopped(Exception):
    """Why a rebuild cannot go on, for the person to read after "The rebuild stopped:"."""


class _AccountGone(Exception):
    pass


def _progress(state: str, total: int = 0) -> dict:
    return {"state": state, "done": 0, "total": total, "error": None, "failed_entries": 0}


def status(user_id: str) -> dict:
    """`done` counts the entries that had their turn, `failed_entries` those of them that were not stored."""
    return dict(_rebuilds.get(user_id) or _progress("idle"))


def analysed_entries(db: Session, user_id: str):
    """The live entries that have a reflection: those that were read into the memory."""
    return db.query(models.JournalEntry.id).join(models.FeedbackReport).filter(
        models.JournalEntry.user_id == user_id, models.JournalEntry.is_deleted == False)


def start_rebuild(user_id: str, preferences: dict, session_factory: Callable[[], Session], runner: Callable | None = None) -> bool:
    """Start one unless it is already running for this person. `runner` gets the work to do; the default is a thread."""
    with _starting:
        if status(user_id)["state"] == "running":
            return False
        entry_ids = _entry_ids(user_id, session_factory)
        _rebuilds[user_id] = progress = _progress("running", len(entry_ids))
    try:
        (runner or _in_background)(lambda: _run(user_id, preferences, entry_ids, session_factory, progress))
    except Exception:
        _rebuilds.pop(user_id, None)
        raise
    return True


def _entry_ids(user_id: str, session_factory: Callable[[], Session]) -> list[str]:
    with session_factory() as db:
        entries = analysed_entries(db, user_id).order_by(models.JournalEntry.entry_day, models.JournalEntry.created_at)
        return [id_ for id_, in entries]


def _in_background(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True).start()


def _run(user_id: str, preferences: dict, entry_ids: list[str], session_factory: Callable[[], Session], progress: dict) -> None:
    try:
        _rebuild(user_id, preferences, entry_ids, session_factory, progress)
        progress["state"] = "done"
    except _AccountGone:
        _rebuilds.pop(user_id, None)
    except _Stopped as reason:
        progress.update(state="failed", error=str(reason))
    except Exception as e:  # noqa: BLE001
        print(f"[MemoryService] A rebuild ended with {type(e).__name__}.", flush=True)  # its text can hold a key or the diary
        progress.update(state="failed", error="something went wrong. The server's log says more.")


def _rebuild(user_id: str, preferences: dict, entry_ids: list[str], session_factory: Callable[[], Session], progress: dict) -> None:
    embedder = _check_that_it_can_work(user_id, preferences, entry_ids, session_factory)
    any_stored = False
    try:
        with memory_service.emptied(user_id, embedder):
            entry_ids = _entry_ids(user_id, session_factory)  # again: what was stored until now is gone
            progress["total"] = len(entry_ids)
            for entry_id in entry_ids:
                text, day, latest = _read(user_id, entry_id, session_factory)
                if text:
                    if _ingest(user_id, text, day, latest, embedder):
                        any_stored = True
                    else:
                        progress["failed_entries"] += 1
                progress["done"] += 1
    except memory_service.EmbedderChanged:
        raise _Stopped(_CHANGED)
    except memory_service.NotEmptied:
        raise _Stopped("some of your old memories may already be gone. Start the rebuild again.")
    if memory_service.embedder_in_use() != embedder:
        raise _Stopped(_CHANGED)
    if progress["failed_entries"] and not any_stored:
        raise _Stopped("none of your entries could be stored.")


def _check_that_it_can_work(user_id: str, preferences: dict, entry_ids: list[str], session_factory: Callable[[], Session]) -> tuple:
    """Before anything is deleted, so that a wrong address cannot empty a memory that works. Returns the embedder that was tried."""
    text = next(filter(None, (_read(user_id, entry_id, session_factory)[0] for entry_id in entry_ids)), None)
    if text is None:  # nothing has to be stored, so only the store is needed
        problem = "the memory store cannot be reached." if memory_service.count_memories(user_id) is None else None
        embedder = memory_service.embedder_in_use()
    else:
        memory = memory_service.open_memory(preferences)
        problem = memory_service.storing_problem(memory, text, preferences)
        embedder = memory.embedder if memory else None
    if problem == memory_service.WRONG_SIZE:
        raise _Stopped(problem)
    if problem:
        raise _Stopped(f"{problem} Your memory was left as it is.")
    return embedder


def _read(user_id: str, entry_id: str, session_factory: Callable[[], Session]) -> tuple[str, str | None, dict]:
    """An entry's text, its day and the person's preferences as they are now, because a rebuild can take hours. The text is
    empty if the entry is gone."""
    with session_factory() as db:
        person = db.get(models.User, user_id)
        if person is None:
            raise _AccountGone
        latest = person.preferences or {}
        entry = analysed_entries(db, user_id).filter(models.JournalEntry.id == entry_id).with_entities(
            models.JournalEntry.content, models.JournalEntry.entry_day).first()
    if latest.get("pause_ai"):
        raise _Stopped("AI analysis is paused in your settings.")
    if not entry:
        return "", None, latest
    return re.sub(r"<[^>]*>?", "", entry.content).strip(), entry.entry_day, latest  # as the analysis reads it


def _ingest(user_id: str, text: str, day: str, preferences: dict, embedder: tuple) -> bool:
    memory = memory_service.open_memory(preferences)  # the person may have chosen another model meanwhile
    if memory is None:
        return False
    if memory.embedder != embedder:
        raise _Stopped(_CHANGED)
    try:
        return memory_service.ingest_diary_entry(user_id, text, day, preferences, memory)
    except Exception as e:  # noqa: BLE001
        print(f"[MemoryService] An entry could not be stored: {type(e).__name__}", flush=True)
        return False
