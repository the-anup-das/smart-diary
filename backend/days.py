"""The writer's local day, as a YYYY-MM-DD string."""
from datetime import datetime, timedelta

from fastapi import HTTPException


def utc_today() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d")


def resolve_day(value: str | None) -> str:
    """The day a request is about. No value means today in UTC."""
    if not value:
        return utc_today()
    try:
        day = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=422, detail="date must be a YYYY-MM-DD date.")
    # A writer ahead of UTC can already be on tomorrow.
    if day > datetime.strptime(utc_today(), "%Y-%m-%d").date() + timedelta(days=1):
        raise HTTPException(status_code=422, detail="Cannot write an entry for a future date.")
    return day.isoformat()


def day_anchor(day: str) -> datetime:
    """Noon of the day, so the timestamp stays on that date across time zones."""
    return datetime.strptime(day, "%Y-%m-%d").replace(hour=12)
