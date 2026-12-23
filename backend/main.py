from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from database import SessionLocal, engine
import models

import os

# Self-healing schema bootstrap (Alembic), polling while Postgres boots in Docker
from run_migrations import ensure_schema_or_exit, migrate_on_startup

migrate_on_startup()
allow_stale = os.getenv("ALLOW_STALE_SCHEMA", "false").lower() == "true"
ensure_schema_or_exit(engine, allow_stale=allow_stale)

from sqlalchemy.exc import SQLAlchemyError
from startup import run_startup

with SessionLocal() as db:
    try:
        run_startup(db)
    except SQLAlchemyError as e:
        if not allow_stale:
            raise
        print(f"[settings] Starting without the saved server settings: {type(e).__name__}")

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

from routers import auth, entries, analyze, insights, users, decisions, voice, chat, feedback, ai_config, calm, focus, server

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
@app.get("/api/health")
async def health_check():
    return {"status": "operational", "engine": "FastAPI"}
