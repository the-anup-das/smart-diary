"""What runs once when the app starts, after the database has its tables."""
import os

from sqlalchemy.orm import Session

import models
import server_settings
from llm_router import own_address_replaced, resolve_route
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
    """Save the owner's own local address and model for the whole server, once. Returns whether it did.

    Everyone could choose an address before; now there is one, and the owner's keeps working, with the key from the
    environment file, which went to whatever address that was. If the owner removes the address from the server
    settings later, it does not come back at the next start. An owner who uses the cloud now needs no local server,
    and an old address of theirs could take a working one from the others.
    """
    sources = server_settings.public_view()["sources"]
    if sources["local_base_url"] == "saved" or db.get(models.ServerSetting, _ADOPTED):
        return False
    owner = db.query(models.User.id, models.User.preferences).filter(models.User.role == OWNER).first()
    if not owner or resolve_route(owner.preferences).provider != "local":
        return False
    adopted, secrets = {}, {}
    address = _own_text(owner.preferences, "local_llm_base_url").rstrip("/")
    if address:
        adopted["local_base_url"] = address
        key = os.getenv("LOCAL_LLM_API_KEY", "").strip()
        if key and not server_settings.key_for("local_api_key", address) and not db.get(models.ServerSecret, "local_api_key"):
            secrets["local_api_key"] = key
    model = _own_text(owner.preferences, "local_llm_model")
    if model and sources["local_model"] != "saved":
        adopted["local_model"] = model
    if not adopted:
        return False

    db.add(models.ServerSetting(key=_ADOPTED, value=True, updated_by=owner.id))
    try:
        server_settings.update(db, set_=adopted, unset=[], secrets=secrets, user_id=owner.id)  # commits
    except ValueError as e:
        db.rollback()
        print(f"[settings] The owner's own local AI server is not used: {e} "
              "Set LOCAL_LLM_BASE_URL and LOCAL_LLM_MODEL in the environment file instead, or enter it under Settings, Server.")
        return False
    return True


def _count_replaced_addresses(db: Session) -> None:
    others = [preferences for preferences, in db.query(models.User.preferences).filter(models.User.role != OWNER)]
    count = sum(own_address_replaced(preferences) and resolve_route(preferences).provider == "local" for preferences in others)
    if not count:
        return
    people = "1 person" if count == 1 else f"{count} people"
    if server_settings.has_chosen_local_address():
        what_now = "Their requests go to this server's local address. To use another one, change it under Settings, Server."
    else:
        what_now = ("This server has none of its own. Unless the bundled local model is running, their requests fail; they are not sent "
                    "to the cloud. Enter an address under Settings, Server, or set LOCAL_LLM_BASE_URL in the environment file.")
    print(f"[settings] The local AI address saved for {people} is no longer used. {what_now}")


def _own_text(preferences: dict | None, key: str) -> str:
    value = (preferences or {}).get(key)
    return value.strip() if isinstance(value, str) else ""
