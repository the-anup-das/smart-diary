"""What runs once when the app starts, after the database has its tables."""
import os

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import memory_service
import models
import server_settings
from llm_router import own_choice_replaced, own_local_address, own_local_model, wants_local
from ownership import OWNER, ensure_owner

# Not a setting, so server_settings ignores it: a row that says it was decided whether the owner's old choice is taken over.
_DECIDED = "local_prefs_decided"


def run_startup(db: Session, allow_stale: bool = False) -> None:
    """With `allow_stale` the database may lack changes this version needs: a step that fails on that is left out."""
    # The settings come first, so that nothing can keep them from being used: they say where diary text may go.
    ready = [_run(step, db, allow_stale) for step in (server_settings.load, _name_owner)]
    if all(ready):
        _run(_replace_personal_choices, db, allow_stale)


def _run(step, db: Session, allow_stale: bool) -> bool:
    try:
        step(db)
        return True
    except SQLAlchemyError as e:
        if not allow_stale:
            raise
        db.rollback()
        print(f"[settings] A step of the start was left out, because the database is not up to date: {type(e).__name__}")
        return False


def _name_owner(db: Session) -> None:
    ensure_owner(db)
    db.commit()


def _replace_personal_choices(db: Session) -> None:
    """Everyone could choose a local server before. Now there is one, and the people this moves are counted in the log."""
    before = server_settings.current().local_base_url
    adopt_legacy_local_prefs(db)
    others = [preferences for preferences, in db.query(models.User.preferences).filter(models.User.role != OWNER) if wants_local(preferences)]
    if server_settings.current().local_base_url != before:
        _say_who_is_moved(sum(not own_local_address(preferences) for preferences in others))
    _say_whose_choice_is_replaced(sum(map(own_choice_replaced, others)))


def adopt_legacy_local_prefs(db: Session) -> bool:
    """Save the owner's own local address and model for the whole server. Returns whether it did.

    The owner's own model keeps working like this, with the key from the environment file, which went to whatever
    address that was. It is decided at the first start that has an owner and never again, so that a later start does
    not replace what everyone uses with an old address. An owner who uses the cloud at that start needs no local
    server, and theirs could take a working one from the others.
    """
    if db.get(models.ServerSetting, _DECIDED):
        return False
    owner = db.query(models.User.id, models.User.preferences).filter(models.User.role == OWNER).first()
    if not owner:
        return False

    address, reason = own_local_address(owner.preferences), ""
    adopted, secrets = _what_to_adopt(db, owner.preferences)
    db.add(models.ServerSetting(key=_DECIDED, value=True, updated_by=owner.id))
    if adopted:
        try:
            server_settings.update(db, set_=adopted, unset=[], secrets=secrets, user_id=owner.id)  # commits
            return True
        except ValueError as e:
            db.rollback()
            db.add(models.ServerSetting(key=_DECIDED, value=True, updated_by=owner.id))
            reason = f" {e}"
    db.commit()
    if reason or (address and address != server_settings.current().local_base_url):
        print(f"[settings] The owner's own local AI address is not used.{reason} "
              "It can be entered under Settings, Server, or set as LOCAL_LLM_BASE_URL in the environment file.")
    return False


def _what_to_adopt(db: Session, preferences) -> tuple[dict, dict]:
    sources = server_settings.public_view()["sources"]
    if sources["local_base_url"] == "saved" or not wants_local(preferences):
        return {}, {}
    adopted, secrets = {}, {}
    address, model = own_local_address(preferences), own_local_model(preferences)
    if address:
        adopted["local_base_url"] = address
        key = os.getenv("LOCAL_LLM_API_KEY", "").strip()
        if key and not server_settings.key_for("local_api_key", address) and not db.get(models.ServerSecret, "local_api_key"):
            secrets["local_api_key"] = key
    if model and sources["local_model"] != "saved":
        adopted["local_model"] = model
    return adopted, secrets


def _people(count: int) -> str:
    return "1 person" if count == 1 else f"{count} people"


def _say_who_is_moved(count: int) -> None:
    if count:
        print(f"[settings] The owner's own local AI address is now the one for everyone. It replaces the server's earlier one for {_people(count)}. "
              "To go back to that, change the address under Settings, Server.")


def _say_whose_choice_is_replaced(count: int) -> None:
    if not count:
        return
    missing = [
        (what, variable) for what, variable, chosen in (
            ("address", "LOCAL_LLM_BASE_URL", server_settings.has_chosen_local_address()),
            ("model", "LOCAL_LLM_MODEL", server_settings.has_chosen_local_model()),
        ) if not chosen
    ]
    if missing:
        names, variables = (" and ".join(parts) for parts in zip(*missing))
        what_now = (f"Nobody has chosen a local {names} for this server, so when the local model fails they get an error: their requests "
                    f"do not fall back to the cloud model. Enter the local {names} under Settings, Server, or set {variables} in the environment file.")
        if not server_settings.current().embedding_base_url and not memory_service.not_sent({"ai_mode": "local"}):
            what_now += " Memory indexing still uses the cloud provider, until an address for it is set there too."
    else:
        what_now = "Their requests go to this server's local address and model. To use others, change them under Settings, Server."
    print(f"[settings] The local AI address or model that {_people(count)} chose is no longer used. {what_now}")
