"""
The AI provider as the settings page sees it, and a connection test.

Everyone chooses between the cloud and the local model, and can test what is saved. Which servers those are
is up to the owner (routers/server.py), so only the owner can have the backend connect to an address that is
not saved yet.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

import models
import server_settings
from database import get_db
from llm_router import NO_KEY, probe, probe_embedder, provider_summary, resolve_route, shown_address, shown_host, valid_http_url
from ownership import require_owner
from rate_limit import rate_limit
from request_errors import NoInputInErrors
from server_settings import address_host
from .auth import verify_session

router = APIRouter(route_class=NoInputInErrors)

_OTHER_ADDRESS = "The saved key belongs to another address."


def _preferences(user_id: str, db: Session) -> dict:
    user = db.query(models.User).filter(models.User.id == user_id).first()
    return (user.preferences if user else None) or {}


@router.get("/api/ai/config")
def get_ai_config(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    return provider_summary(_preferences(user_id, db))


class TestRequest(BaseModel):
    target: Literal["cloud", "local", "embedding"] | None = None  # defaults to the person's own route
    base_url: str | None = None   # unsaved values from the server settings form
    model: str | None = None
    api_key: str | None = None    # defaults to the saved key, if it belongs to that address
    mode: str | None = None       # "local" | "cloud", from pages that do not know `target`


@router.post("/api/ai/test", dependencies=[Depends(rate_limit("ai_test", 5, 60))])
def test_ai_connection(payload: TestRequest | None = None, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    payload = payload or TestRequest()
    target = _target(payload, _preferences(user_id, db))
    saved_address, saved_model, saved_key = _in_force(target)

    # Pages that do not know `target` send the saved address and model along. Those are nothing new.
    address = (payload.base_url or "").strip().rstrip("/")
    address = "" if address == shown_address(saved_address) else address
    model = (payload.model or "").strip()
    typed_key = (payload.api_key or "").strip()
    if address or typed_key or model not in ("", saved_model):
        require_owner(user_id, db)
    if len(typed_key) > 500 or not typed_key.isascii() or not typed_key.isprintable():
        raise HTTPException(422, "api_key must be a key of 1 to 500 characters on one line.")
    if address and not valid_http_url(address):
        return {"ok": False, "error": "That is not a valid http(s) URL.", "mode": target}

    key = typed_key or (_saved_key_for(target, address) if address else saved_key)
    address = address or saved_address
    test = probe_embedder if target == "embedding" else probe
    result = test(address, model or saved_model, api_key=key or NO_KEY, timeout=15.0)
    result["mode"] = target
    result["host"] = shown_host(address)
    if not key and _has_key(target):
        result["note"] = _OTHER_ADDRESS
        if not result["ok"]:
            result["error"] = f"{_OTHER_ADDRESS} {result['error']}"
    return result


def _target(payload: TestRequest, preferences: dict) -> str:
    if payload.target:
        return payload.target
    if payload.mode:
        return "local" if payload.mode.strip().lower() == "local" else "cloud"
    return "local" if payload.base_url else resolve_route(preferences).provider


def _in_force(target: str) -> tuple[str | None, str, str | None]:
    """The address (None is OpenAI), model and key in use now."""
    settings = server_settings.current()
    if target == "embedding":
        address, key = settings.embedder_endpoint()
        return address, settings.embedding_model, key
    if target == "local":
        return settings.local_base_url, settings.local_model, settings.local_api_key
    return settings.cloud_base_url, settings.cloud_model, settings.cloud_api_key


def _saved_key_for(target: str, address: str) -> str | None:
    """The key in use now, if this address is on the host it is used for."""
    # An embedder on the cloud provider's host uses the cloud key.
    for owner_of_key in (target, "cloud") if target == "embedding" else (target,):
        used_for, _, key = _in_force(owner_of_key)
        if key and address_host(address) == address_host(used_for):
            return key
    return None


def _has_key(target: str) -> bool:
    name, view = f"{target}_api_key", server_settings.public_view()
    return bool(_in_force(target)[2]) or name in view["other_host"] or name in view["environment"]
