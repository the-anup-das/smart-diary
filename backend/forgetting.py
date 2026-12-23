"""Removes what the long-term memory holds about people whose account was deleted.

The memory store does not take part in the database's transactions and can be away. A note in the database, written together
with the deletion, therefore says whose memories are still to be removed. The next start does what was left.
"""
import threading
import time
from typing import Callable

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import memory_service
import models

# A row in the table of the server's settings that is no setting, so server_settings ignores it. It holds the person's id only.
_NOTE = "forget_memories:"
_TRIES, _PAUSE_S = 40, 15  # a store that starts together with the app can take minutes


def note(db: Session, user_id: str) -> None:
    """Belongs in the transaction that deletes the account. The caller commits."""
    db.merge(models.ServerSetting(key=_NOTE + user_id, value=True))


def forget(user_id: str, session_factory: Callable[[], Session]) -> None:
    """Remove this person's memories, and the note once they are gone."""
    if not memory_service.forget_person(user_id):
        return
    try:
        with session_factory() as db:
            db.query(models.ServerSetting).filter(models.ServerSetting.key == _NOTE + user_id).delete()
            db.commit()
    except SQLAlchemyError as e:
        print(f"[MemoryService] The memories of {user_id} are gone, but the note about them is not: {type(e).__name__}", flush=True)


def finish_open(session_factory: Callable[[], Session], runner: Callable | None = None) -> None:
    """For start-up: finish what an earlier run could not. `runner` gets the work to do; the default is a thread, so that the
    start does not wait for the store. While the memory is switched off the notes are kept."""
    if not memory_service.is_off():
        (runner or _in_background)(lambda: _finish_open(session_factory))


def _in_background(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True).start()


def _finish_open(session_factory: Callable[[], Session]) -> None:
    try:
        with session_factory() as db:
            notes = [key for key, in db.query(models.ServerSetting.key).filter(models.ServerSetting.key.startswith(_NOTE, autoescape=True))]
    except SQLAlchemyError as e:
        print(f"[MemoryService] It could not be read whose memories are still to be removed: {type(e).__name__}", flush=True)
        return
    for _ in range(_TRIES if notes else 0):
        if memory_service.store_answers():
            break
        time.sleep(_PAUSE_S)
    for key in notes:
        forget(key.removeprefix(_NOTE), session_factory)
