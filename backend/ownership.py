"""The owner of this Notebook: the one account that may change server-wide settings.

The first account to register is the owner. If OWNER_EMAIL is set, only that address can register first.
At start-up ensure_owner() gives the role to the account it names, and names an owner where there is none, as on an
install from before accounts had roles. When the owner's account is deleted, name_next_owner() does the latter
only: no request moves the role to OWNER_EMAIL. Addresses are not verified, so while there are accounts nobody but
the owner can take that address.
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
    """For start-up: make the account that OWNER_EMAIL names the only owner. If it names none, do as
    name_next_owner(). Returns the owner's id. The caller commits."""
    return _settle_owner(db, _named_in_environment)


def name_next_owner(db: Session) -> str | None:
    """Keep the owner there is, or name one if there is none, and return its id. The caller commits."""
    return _settle_owner(db, lambda accounts: None)


def _settle_owner(db: Session, named) -> str | None:
    lock_owner_choice(db)
    accounts = db.query(models.User.id, models.User.email, models.User.role, models.User.created_at).all()
    owner_id = (
        named(accounts)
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


def _owner_email() -> str:
    return os.getenv("OWNER_EMAIL", "").strip()


def is_owner_email(address: str) -> bool:
    """Whether OWNER_EMAIL is this address, without regard to case and surrounding spaces."""
    wanted = _owner_email()
    return bool(wanted) and address.strip().casefold() == wanted.casefold()


def may_sign_up_first(address: str) -> bool:
    """Whether this address can have the first account, which is the owner's."""
    return not _owner_email() or is_owner_email(address)


def _named_in_environment(accounts) -> str | None:
    if not _owner_email():
        return None
    matches = [account for account in accounts if is_owner_email(account.email)]
    if not matches:
        print("[accounts] OWNER_EMAIL does not name an account here, so it is not used.")
        return None
    if len(matches) > 1:  # addresses are stored as typed
        print(f"[accounts] OWNER_EMAIL matches {len(matches)} accounts, apart from case. The oldest of them is the owner.")
    # An account without a date is from before accounts had one. Between two of those, the owner stays.
    return min(matches, key=lambda a: (a.created_at or datetime.min, a.role != OWNER, a.id)).id


def _earliest_writer(db: Session) -> str | None:
    """Whose first entry was stored first. The time it was stored is set here, while its date is the writer's to choose.

    The app has always recorded that time, so only rows that came from elsewhere lack it. They count by their date,
    and those without either come last.
    """
    stored = func.min(func.coalesce(models.JournalEntry.created_at, models.JournalEntry.date))
    return (
        db.query(models.JournalEntry.user_id)
        .group_by(models.JournalEntry.user_id)
        .order_by(stored.nulls_last(), models.JournalEntry.user_id)
        .limit(1)
        .scalar()
    )


def role_of(db: Session, user_id: str) -> str:
    return db.query(models.User.role).filter(models.User.id == user_id).scalar() or MEMBER


def require_owner(user_id: str = Depends(verify_session), db: Session = Depends(get_db)) -> str:
    if role_of(db, user_id) != OWNER:
        raise HTTPException(403, "Only the owner of this Notebook can change this.")
    return user_id
