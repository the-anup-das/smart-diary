"""
The AI provider as the settings page sees it, which hosts receive what, and a connection test.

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
from egress import egress_report
from llm_router import NO_CLOUD_MODEL, NO_KEY, is_openai, probe, probe_embedder, provider_summary, resolve_route, shown_host, valid_http_url
from ownership import require_owner
from rate_limit import rate_limit
from request_errors import NoInputInErrors
from server_settings import key_for, plain_address
from . import voice
from .auth import verify_session

router = APIRouter(route_class=NoInputInErrors)

_OTHER_ADDRESS = "The saved key belongs to another address."


def _preferences(user_id: str, db: Session) -> dict:
    user = db.query(models.User).filter(models.User.id == user_id).first()
    return (user.preferences if user else None) or {}


@router.get("/api/ai/config")
def get_ai_config(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    return provider_summary(_preferences(user_id, db))


@router.get("/api/ai/egress")
def get_egress(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    return egress_report(_preferences(user_id, db), voice.STT_BASE_URL)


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
    saved_address, saved_model = _in_force(target)

    # Pages that do not know `target` send the saved address and model along. Those are nothing new.
    address = (payload.base_url or "").strip().rstrip("/")
    address = "" if address == plain_address(saved_address) else address
    model = (payload.model or "").strip()
    typed_key = (payload.api_key or "").strip()
    if address or typed_key or model not in ("", saved_model):
        require_owner(user_id, db)
    if len(typed_key) > 500 or not typed_key.isascii() or not typed_key.isprintable():
        raise HTTPException(422, "API key must be 1 to 500 characters on one line.")
    if typed_key and not (payload.base_url or "").strip():  # the address in use can have changed since the page was loaded
        raise HTTPException(422, "Address is missing: the one this API key was typed for.")
    address = address or saved_address
    if address and not valid_http_url(address):
        return {"ok": False, "error": "Address must start with http:// or https:// and name a server.", "mode": target}

    key = typed_key or key_for(f"{target}_api_key", address)
    if target != "local" and not key and is_openai(address):  # as for every other request: nothing is sent there without a key
        result = {"ok": False, "error": NO_CLOUD_MODEL}
    else:
        test = probe_embedder if target == "embedding" else probe
        result = test(address, model or saved_model, api_key=key or NO_KEY, timeout=15.0)
    result["mode"] = target
    result["host"] = shown_host(address)
    if not key and _has_key_for_another_address(target, address):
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


def _in_force(target: str) -> tuple[str | None, str]:
    """The address (None is OpenAI) and model in use now."""
    settings = server_settings.current()
    if target == "embedding":
        return settings.embedder_endpoint()[0], settings.embedding_model
    if target == "local":
        return settings.local_base_url, settings.local_model
    return settings.cloud_base_url, settings.cloud_model


def _has_key_for_another_address(target: str, address: str | None) -> bool:
    """Asked when no key was found for this address."""
    view = server_settings.public_view()

    def exists(name: str) -> bool:
        return view["sources"][name] in ("saved", "environment") or name in view["other_host"] or name in view["environment"]

    if exists(f"{target}_api_key"):
        return True
    # The embedder can use the cloud provider's key, unless that key is for this address but the provider is not in use.
    return target == "embedding" and exists("cloud_api_key") and not key_for("cloud_api_key", address)
