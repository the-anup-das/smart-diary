"""Settings for the whole server. Everyone who is signed in can read them; only the owner changes them. Keys are never returned."""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

import llm_router
import memory_service
import server_settings
from database import get_db
from ownership import require_owner, role_of
from request_errors import NoInputInErrors
from .auth import verify_session

router = APIRouter(route_class=NoInputInErrors)


class ServerSettingsPatch(BaseModel):
    set: dict[str, Any] | None = None
    unset: list[str] | None = None
    secrets: dict[str, str | None] | None = None           # null removes the saved key
    secret_addresses: dict[str, str | None] | None = None  # the address shown when the key was typed; null is the default one


@router.get("/api/server/settings")
def get_server_settings(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    return {"role": role_of(db, user_id), **server_settings.public_view()}


@router.patch("/api/server/settings")
def patch_server_settings(payload: ServerSettingsPatch, user_id: str = Depends(require_owner), db: Session = Depends(get_db)):
    try:
        server_settings.update(
            db, set_=payload.set or {}, unset=payload.unset or [], secrets=payload.secrets or {}, user_id=user_id,
            secret_addresses=payload.secret_addresses,
        )
    except ValueError as e:
        raise HTTPException(422, str(e))
    except server_settings.AddressChanged as e:
        raise HTTPException(409, str(e))
    llm_router.reset_caches()
    memory_service.reset_clients()
    return get_server_settings(user_id, db)
