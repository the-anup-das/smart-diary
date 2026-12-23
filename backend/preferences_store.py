"""Rules for changing a person's preferences object.

Most keys are settings chosen in the browser. Some hold data the server writes, and a page that
loaded before the server wrote them must not be able to replace or remove them.
"""
from datetime import date, timedelta
from typing import Callable

from sqlalchemy.orm import Session

import models

DAILY_ACTIONS_PREFIX = "energy_micro_actions_"
SERVER_OWNED_PREFIXES = (DAILY_ACTIONS_PREFIX, "daily_intentions_")
SERVER_OWNED_KEYS = ("arrival_moods", "mind_guide", "weekly_review_cache")
# Where a person's text goes. It is their choice on this server, so a backup, which can come from another one, does not change it.
AI_CHOICE_KEYS = ("ai_mode", "local_llm_fallback", "local_llm_base_url", "local_llm_model")


def is_server_owned(key: str) -> bool:
    return key in SERVER_OWNED_KEYS or key.startswith(SERVER_OWNED_PREFIXES)


def merge_client_preferences(existing: dict, incoming: dict) -> dict:
    """The browser's whole preferences object, with the server-owned keys taken from `existing`."""
    chosen = {key: value for key, value in incoming.items() if not is_server_owned(key)}
    kept = {key: value for key, value in existing.items() if is_server_owned(key)}
    return chosen | kept


def apply_preference_patch(existing: dict, set_: dict, unset: list[str]) -> dict:
    """Set and remove individual top-level keys. Raises ValueError if any of them is server-owned."""
    for key in [*set_, *unset]:
        if is_server_owned(key):
            raise ValueError(f"{key} cannot be changed from the browser.")
    merged = existing | set_
    for key in unset:
        merged.pop(key, None)
    return merged


def prune_daily_keys(prefs: dict, today: str, keep_days: int = 7) -> dict:
    """Drop the daily micro-actions dated more than `keep_days` before `today` (YYYY-MM-DD)."""
    cutoff = date.fromisoformat(today) - timedelta(days=keep_days)

    def expired(key: str) -> bool:
        if not key.startswith(DAILY_ACTIONS_PREFIX):
            return False
        try:
            return date.fromisoformat(key.removeprefix(DAILY_ACTIONS_PREFIX)) < cutoff
        except ValueError:
            return False

    return {key: value for key, value in prefs.items() if not expired(key)}


def reader(db: Session, user_id: str, unless_paused: bool = False) -> Callable[[], dict | None]:
    """What reads this person's preferences again, as they are when it is called. It opens a short session of its own, so that
    it can be used from another thread and after `db` is closed.

    It returns None when nothing may be done for them any more: the account is gone or, with `unless_paused`, the AI is paused.
    """
    engine = db.get_bind()

    def read() -> dict | None:
        with Session(engine) as own:
            person = own.query(models.User.preferences).filter(models.User.id == user_id).first()
        if person is None:
            return None
        preferences = person.preferences or {}
        return None if unless_paused and preferences.get("pause_ai") else preferences

    return read
