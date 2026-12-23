"""What a person's long-term memory holds, and building it again with the embedder in use."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

import memory_rebuild
import memory_service
import server_settings
from database import SessionLocal, get_db
from llm_router import shown_host
from rate_limit import rate_limit
from .auth import verify_session

router = APIRouter()


@router.get("/api/memory/status")
def memory_status(user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    settings = server_settings.current()
    memories = memory_service.count_memories(user_id)
    return {
        "embedding_model": settings.embedding_model,
        "embedding_host": shown_host(settings.embedder_endpoint()[0]),
        "enabled": not memory_service.is_off(),
        "available": memories is not None,  # whether the store could be asked
        "memories": memories or 0,
        "analysed_entries": memory_rebuild.analysed_entries(db, user_id).count(),
        "rebuild": memory_rebuild.status(user_id),
    }


# One runs at a time for each person. The limit leaves room to try again after one that failed.
@router.post("/api/memory/rebuild", status_code=202, dependencies=[Depends(rate_limit("memory_rebuild", 10, 3600))])
def rebuild_memory(user_id: str = Depends(verify_session)):
    if memory_service.is_off():
        raise HTTPException(503, "Long-term memory is switched off on this server.")
    if not memory_rebuild.start_rebuild(user_id, SessionLocal):
        raise HTTPException(409, "A rebuild is already running.")
    return {"started": True, "total": memory_rebuild.status(user_id)["total"]}
