"""The owner of this Notebook: the one account that may change server-wide settings.

The first account to register is the owner. If OWNER_EMAIL is set, only that address can register first.
At start-up ensure_owner() gives the role to the account it names, and names an owner where there is none, as on an
install from before accounts had roles. When the owner's account is deleted, name_next_owner() does the latter
only: no request moves the role to OWNER_EMAIL. Addresses are not verified, so while there are accounts nobody but
the owner can take that address, and no two accounts can take addresses that differ only in case or outer spaces.
"""
import os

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
    """Until the transaction ends, nobody else can register, change their address, leave or choose an owner.
    Take it before locking a user row, or two requests can wait for each other. SQLite has one writer at a time."""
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
    accounts = db.query(models.User.id, models.User.email, models.User.role).all()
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


def same_address(one: str, other: str) -> bool:
    """Without regard to case and surrounding spaces. Addresses are stored as typed."""
    return one.strip().casefold() == other.strip().casefold()


def address_in_use(db: Session, address: str, besides: str | None = None) -> bool:
    """Whether an account, other than the one with the id `besides`, has this address. Ask while holding the lock.

    Checked here and not by the database, because an install can hold look-alike addresses from before this rule.
    """
    return any(same_address(email, address) for id, email in db.query(models.User.id, models.User.email) if id != besides)


def _owner_email() -> str:
    return os.getenv("OWNER_EMAIL", "").strip()


def is_owner_email(address: str) -> bool:
    return bool(_owner_email()) and same_address(address, _owner_email())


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
    if len(matches) == 1:
        return matches[0].id
    # Look-alikes from before address_in_use(). Nothing tells which one is meant, so the role does not move.
    owner = next((account.id for account in matches if account.role == OWNER), None)
    if owner is None:
        print("[accounts] OWNER_EMAIL matches several accounts, apart from case or spaces, so it is not used. "
              "Change the addresses of the others first, then start again.")
    return owner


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
