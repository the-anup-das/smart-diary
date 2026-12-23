from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from database import SessionLocal, engine
from no_store import NoStoreMiddleware
import models

import os

# Self-healing schema bootstrap (Alembic), polling while Postgres boots in Docker
from run_migrations import ensure_schema_or_exit, migrate_on_startup

migrate_on_startup()
allow_stale = os.getenv("ALLOW_STALE_SCHEMA", "false").lower() == "true"
ensure_schema_or_exit(engine, allow_stale=allow_stale)

from memory_service import empty_old_history
from startup import run_startup
import forgetting

with SessionLocal() as db:
    run_startup(db, allow_stale=allow_stale)
empty_old_history()
forgetting.finish_open(SessionLocal)

app = FastAPI(title="AI Diary Core API", version="1.0")

# Allow Next.js frontend to securely hit the API natively via CORS.
# Override for production deployments via CORS_ORIGINS (comma-separated list).
cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(NoStoreMiddleware)

from routers import auth, entries, analyze, insights, users, decisions, voice, chat, feedback, ai_config, calm, focus, server, memory

app.include_router(auth.router)
app.include_router(entries.router)
app.include_router(analyze.router)
app.include_router(insights.router)
app.include_router(users.router)
app.include_router(decisions.router)
app.include_router(voice.router)
app.include_router(chat.router)
app.include_router(feedback.router)
app.include_router(ai_config.router)
app.include_router(calm.router)
app.include_router(focus.router)
app.include_router(server.router)
app.include_router(memory.router)
@app.get("/api/health")
async def health_check():
    return {"status": "operational", "engine": "FastAPI"}
