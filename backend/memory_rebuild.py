"""Builds a person's long-term memory again from their analysed entries, for example after a change of embedder.

Progress is kept in this process, so a restart ends a rebuild and forgets it.
"""
import re
import threading
from typing import Callable

from sqlalchemy.orm import Session

import memory_service
import models
import server_settings

_rebuilds: dict[str, dict] = {}  # by person: the running or last rebuild
_starting = threading.Lock()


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
        with session_factory() as db:
            entries = analysed_entries(db, user_id).order_by(models.JournalEntry.entry_day, models.JournalEntry.created_at)
            entry_ids = [id_ for id_, in entries]
        _rebuilds[user_id] = progress = _progress("running", len(entry_ids))
    try:
        (runner or _in_background)(lambda: _run(user_id, preferences, entry_ids, session_factory, progress))
    except Exception:
        _rebuilds.pop(user_id, None)
        raise
    return True


def _in_background(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True).start()


def _run(user_id: str, preferences: dict, entry_ids: list[str], session_factory: Callable[[], Session], progress: dict) -> None:
    try:
        _ingest_all(user_id, preferences, entry_ids, session_factory, progress)
        progress["state"] = "done"
    except _AccountGone:
        _rebuilds.pop(user_id, None)
    except _Stopped as reason:
        progress.update(state="failed", error=str(reason))
    except Exception as e:  # noqa: BLE001
        print(f"[MemoryService] A rebuild ended with {type(e).__name__}.", flush=True)  # its text can hold a key or the diary
        progress.update(state="failed", error="something went wrong. The server's log says more.")


def _ingest_all(user_id: str, preferences: dict, entry_ids: list[str], session_factory: Callable[[], Session], progress: dict) -> None:
    embedder = _embedder()
    emptied = any_stored = False
    for entry_id in entry_ids:
        # Read now, because this can take hours: the entry may be gone or changed, and the person may have chosen another model.
        with session_factory() as db:
            person = db.get(models.User, user_id)
            if person is None:
                raise _AccountGone
            latest = person.preferences or {}
            entry = analysed_entries(db, user_id).filter(models.JournalEntry.id == entry_id).with_entities(
                models.JournalEntry.content, models.JournalEntry.entry_day).first()
        if latest.get("pause_ai"):
            raise _Stopped("AI analysis is paused in your settings.")

        text = _plain_text(entry.content) if entry else ""
        if text:
            if not emptied:
                _check_that_entries_can_be_stored(user_id, text, preferences)
                _empty_memory(user_id, preferences)
                emptied = True
            if _ingest(user_id, text, entry.entry_day, latest):
                any_stored = True
            else:
                progress["failed_entries"] += 1
        progress["done"] += 1
        if _embedder() != embedder:  # each has a memory of its own, and the new one was not emptied
            raise _Stopped("the embedding model was changed. Start again.")
    if not emptied:  # no entries are left, so nothing has to be stored
        _empty_memory(user_id, preferences)
    if progress["failed_entries"] and not any_stored:
        raise _Stopped("none of your entries could be stored.")


def _embedder() -> tuple:
    settings = server_settings.current()
    return settings.embedding_model, settings.embedding_dims, settings.embedder_endpoint()[0]


def _plain_text(content: str) -> str:
    """As the analysis reads an entry."""
    return re.sub(r"<[^>]*>?", "", content).strip()


def _check_that_entries_can_be_stored(user_id: str, first_text: str, preferences: dict) -> None:
    """Before the old memories go, so that a wrong address cannot empty a memory that works."""
    problem = memory_service.storing_problem(user_id, first_text, preferences)
    if problem:
        raise _Stopped(f"{problem} Your memory was left as it is.")


def _empty_memory(user_id: str, preferences: dict) -> None:
    if not memory_service.delete_all_memories(user_id, preferences):
        raise _Stopped("your old memories could not be removed.")


def _ingest(user_id: str, text: str, day: str, preferences: dict) -> bool:
    try:
        return memory_service.ingest_diary_entry(user_id, text, day, preferences)
    except Exception as e:  # noqa: BLE001
        print(f"[MemoryService] An entry could not be stored: {type(e).__name__}", flush=True)
        return False
