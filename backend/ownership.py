"""The owner of this Notebook: the one account that may change server-wide settings.

The first account to register is the owner. ensure_owner() names one where there is none, on an install
from before accounts had roles or after the owner's account is deleted. OWNER_EMAIL overrides both.
"""
import os
from datetime import datetime

from fastapi import Depends, HTTPException
from sqlalchemy import func, text
from sqlalchemy.orm import Session

import models
from database import get_db
from routers.auth import verify_session

OWNER = "owner"
MEMBER = "member"
_LOCK_KEY = 6_068_532  # any number that no other advisory lock in this database uses


def lock_owner_choice(db: Session) -> None:
    """Until the transaction ends, nobody else can register, leave or choose an owner. SQLite has one writer at a time."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("select pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})


def ensure_owner(db: Session) -> str | None:
    """Make sure that one account is the owner, and return its id. The caller commits."""
    lock_owner_choice(db)
    accounts = db.query(models.User.id, models.User.email, models.User.role, models.User.created_at).all()
    owner_id = (
        _named_in_environment(accounts)
        or next((account.id for account in accounts if account.role == OWNER), None)
        or (accounts[0].id if len(accounts) == 1 else _earliest_writer(db))
    )
    if owner_id is None:
        if accounts:
            print("[accounts] No owner could be chosen. Set OWNER_EMAIL to the owner's address and start again.")
        return None

    if [account.id for account in accounts if account.role == OWNER] != [owner_id]:
        db.query(models.User).filter(models.User.role == OWNER, models.User.id != owner_id).update({"role": MEMBER})
        db.query(models.User).filter(models.User.id == owner_id).update({"role": OWNER})
    return owner_id


def _named_in_environment(accounts) -> str | None:
    wanted = os.getenv("OWNER_EMAIL", "").strip()
    if not wanted:
        return None
    matches = [account for account in accounts if account.email.strip().casefold() == wanted.casefold()]
    if not matches:
        print("[accounts] OWNER_EMAIL does not name an account here, so it is not used.")
        return None
    # Addresses are stored as typed, so two accounts can differ in case only. A later one does not take over.
    first = min(matches, key=lambda a: (a.role != OWNER, a.email != wanted, a.created_at or datetime.min, a.id))
    return first.id


def _earliest_writer(db: Session) -> str | None:
    written = func.min(func.coalesce(models.JournalEntry.date, models.JournalEntry.created_at))
    return (
        db.query(models.JournalEntry.user_id)
        .group_by(models.JournalEntry.user_id)
        .having(written.isnot(None))
        .order_by(written, models.JournalEntry.user_id)
        .limit(1)
        .scalar()
    )


def role_of(db: Session, user_id: str) -> str:
    return db.query(models.User.role).filter(models.User.id == user_id).scalar() or MEMBER


def require_owner(user_id: str = Depends(verify_session), db: Session = Depends(get_db)) -> str:
    if role_of(db, user_id) != OWNER:
        raise HTTPException(403, "Only the owner of this Notebook can change this.")
    return user_id
