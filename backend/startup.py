"""What runs once when the app starts, after the database has its tables."""
from sqlalchemy.orm import Session

import models
import server_settings
from llm_router import resolve_route
from ownership import OWNER, ensure_owner

# Not a setting, so server_settings ignores it: a row that says the owner's old address was taken over before.
_ADOPTED = "local_prefs_adopted"


def run_startup(db: Session) -> None:
    ensure_owner(db)
    db.commit()
    server_settings.load(db)
    adopt_legacy_local_prefs(db)
    _count_replaced_addresses(db)


def adopt_legacy_local_prefs(db: Session) -> bool:
    """Save the owner's own local address for the whole server, once. Returns whether it did.

    Everyone could choose an address before; now there is one, and the owner's keeps working. If the owner removes
    it from the server settings later, it does not come back at the next start.
    """
    sources = server_settings.public_view()["sources"]
    if sources["local_base_url"] == "saved" or db.get(models.ServerSetting, _ADOPTED):
        return False
    owner = db.query(models.User.id, models.User.preferences).filter(models.User.role == OWNER).first()
    if not owner:
        return False
    adopted = {"local_base_url": _own_text(owner.preferences, "local_llm_base_url")}
    if not adopted["local_base_url"]:
        return False
    model = _own_text(owner.preferences, "local_llm_model")
    if model and sources["local_model"] != "saved":
        adopted["local_model"] = model

    db.add(models.ServerSetting(key=_ADOPTED, value=True, updated_by=owner.id))
    try:
        server_settings.update(db, set_=adopted, unset=[], secrets={}, user_id=owner.id)  # commits
    except ValueError as e:
        db.rollback()
        print(f"[settings] The owner's own local AI address is not used: {e}")
        return False
    return True


def _count_replaced_addresses(db: Session) -> None:
    in_force = server_settings.current().local_base_url
    replaced = 0
    for preferences, in db.query(models.User.preferences).filter(models.User.role != OWNER):
        own = _own_text(preferences, "local_llm_base_url")
        replaced += bool(own) and own != in_force and resolve_route(preferences).provider == "local"
    if replaced:
        print(f"[settings] People whose own local AI address is no longer used, but this server's: {replaced}")


def _own_text(preferences: dict | None, key: str) -> str:
    value = (preferences or {}).get(key)
    return value.strip().rstrip("/") if isinstance(value, str) else ""
