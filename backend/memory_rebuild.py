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
_CHANGED = "the embedding model was changed."


class _Stopped(Exception):
    """Why a rebuild cannot go on, for the person to read after "The rebuild stopped:". What became of the memory is added."""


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


def start_rebuild(user_id: str, session_factory: Callable[[], Session], runner: Callable | None = None) -> bool:
    """Start one unless it is already running for this person. `runner` gets the work to do; the default is a thread."""
    with _starting:
        if status(user_id)["state"] == "running":
            return False
        entry_ids = _entry_ids(user_id, session_factory)
        _rebuilds[user_id] = progress = _progress("running", len(entry_ids))
    try:
        (runner or _in_background)(_Rebuild(user_id, entry_ids, session_factory, progress).run)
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


class _Rebuild:
    def __init__(self, user_id: str, entry_ids: list[str], session_factory: Callable[[], Session], progress: dict):
        self.user_id, self.entry_ids, self.session_factory, self.progress = user_id, entry_ids, session_factory, progress
        self.embedder: tuple | None = None  # whose memory is emptied and filled
        self.made_for: str | None = None    # what was tried, if anything has to be stored
        self.deleting = False               # or already deleted: from here on the old memories can be gone

    def run(self) -> None:
        try:
            self._work()
            self.progress["state"] = "done"
        except _AccountGone:
            _rebuilds.pop(self.user_id, None)
        except _Stopped as reason:
            self._fail(str(reason))
        except Exception as e:  # noqa: BLE001
            print(f"[MemoryService] A rebuild ended with {type(e).__name__}.", flush=True)  # its text can hold a key or the diary
            self._fail("something went wrong. The server's log says more.")

    def _fail(self, reason: str) -> None:
        memory = "Your memory is incomplete now. Start the rebuild again." if self.deleting else "Your memory was left as it is."
        self.progress.update(state="failed", error=f"{reason} {memory}")

    def _may_go_on(self) -> dict:
        """The one check of whether the rebuild can go on: at the start, right before the delete and for every entry.
        Returns the person's preferences as they are now."""
        with self.session_factory() as db:
            person = db.get(models.User, self.user_id)
            if person is None:
                raise _AccountGone
            preferences = person.preferences or {}
        if preferences.get("pause_ai"):
            raise _Stopped("AI analysis is paused in your settings.")
        if self.embedder and memory_service.embedder_in_use() != self.embedder:  # each has a memory of its own
            raise _Stopped(_CHANGED)
        problem = memory_service.not_sent(preferences)
        if problem and (self.made_for or memory_service.is_off()):
            raise _Stopped(problem)
        if self.made_for and not self.deleting and memory_service.build_mem0_config(preferences)[1] != self.made_for:
            raise _Stopped("the model was changed.")  # after the delete it may: the memories stay of use
        return preferences

    def _work(self) -> None:
        self._try()
        any_stored = False
        try:
            with memory_service.emptied(self.user_id, self.embedder, self._check_and_delete):
                self.entry_ids = _entry_ids(self.user_id, self.session_factory)  # again: what was stored until now is gone
                self.progress["total"] = len(self.entry_ids)
                for entry_id in self.entry_ids:
                    stored = self._store(entry_id)
                    any_stored = any_stored or bool(stored)
                    self.progress["failed_entries"] += stored is False
                    self.progress["done"] += 1
        except memory_service.NotEmptied:
            raise _Stopped("some of your old memories may already be gone.")
        if memory_service.embedder_in_use() != self.embedder:  # during the last entry
            raise _Stopped(_CHANGED)
        if self.progress["failed_entries"] and not any_stored:
            raise _Stopped("none of your entries could be stored.")

    def _try(self) -> None:
        """Before anything is deleted, so that a wrong address cannot empty a memory that works."""
        preferences = self._may_go_on()
        text = next(filter(None, (self._read(entry_id)[0] for entry_id in self.entry_ids)), None)
        if text is None:  # nothing has to be stored, so only the store is needed
            self.embedder = memory_service.embedder_in_use()
            if memory_service.count_memories(self.user_id) is None:
                raise _Stopped("the memory store cannot be reached.")
            return
        memory_service.learn_size_again()
        memory = memory_service.open_memory(preferences)
        with memory_service.asking(self._may_go_on):
            problem = memory_service.storing_problem(memory, text, preferences)
        if problem:
            self._may_go_on()  # says it better if something was changed meanwhile
            raise _Stopped(problem)
        self.embedder, self.made_for = memory.embedder, memory.made_for

    def _check_and_delete(self) -> None:
        self._may_go_on()
        self.deleting = True

    def _read(self, entry_id: str) -> tuple[str, str | None]:
        """An entry's text, as the analysis reads it, and its day. The text is empty if the entry is gone."""
        with self.session_factory() as db:
            entry = analysed_entries(db, self.user_id).filter(models.JournalEntry.id == entry_id).with_entities(
                models.JournalEntry.content, models.JournalEntry.entry_day).first()
        return (re.sub(r"<[^>]*>?", "", entry.content).strip(), entry.entry_day) if entry else ("", None)

    def _store(self, entry_id: str) -> bool | None:
        def read() -> memory_service.Turn | None:
            preferences = self._may_go_on()
            text, day = self._read(entry_id)
            return memory_service.Turn(text, day, preferences, self.embedder, self._may_go_on) if text else None

        try:
            return memory_service.store_entry(self.user_id, read)
        except (_Stopped, _AccountGone):
            raise
        except memory_service.EmbedderChanged:
            raise _Stopped(_CHANGED)
        except Exception as e:  # noqa: BLE001
            print(f"[MemoryService] An entry could not be stored: {type(e).__name__}", flush=True)
            return False
