"""
memory_service.py: mem0-powered long-term memory for Smart Diary

  - Every diary entry ingested -> mem0 extracts and stores key life facts per user
  - At decision or chat time -> search memories relevant to the topic -> inject as grounded context
  - Vector store: Qdrant (self-hosted in Docker)
  - Fact extraction LLM: whatever the person's AI route resolves to (cloud or local), see llm_router.py
  - Embedder: from the server settings. Without an address of its own it is the cloud provider, also in
    local mode; the log says so once.

mem0 fills in what it is not told from variables of its own, so every address and key is passed to it.
"""

import hashlib
import json
import os
import re

import server_settings
from llm_router import NO_KEY, OPENAI_BASE_URL, resolve_route, without_keys

# mem0 reads this when it is imported, and sends usage statistics to its makers unless it is off.
os.environ.setdefault("MEM0_TELEMETRY", "false")
from mem0 import Memory  # noqa: E402

_DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
_memory_clients: dict[str, Memory] = {}
_warned_external_embedder = False

_FACT_PROMPT = (
    "Extract important, durable facts about this person's life from their diary entry. "
    "Focus on: values they express, fears they mention, family/relationship context, "
    "career situation, financial concerns, health, goals, recurring struggles, "
    "and significant life events or decisions. "
    "Ignore trivial day-to-day events (e.g., 'had coffee') unless they reveal patterns. "
    "Each memory should be a clear, specific, standalone statement."
)


def _collection_name(embedding_model: str) -> str:
    """One collection per embedder: vectors from different models have different sizes and meanings."""
    if embedding_model == _DEFAULT_EMBEDDING_MODEL:
        return "diary_memories"
    slug = re.sub(r"[^a-z0-9]+", "_", embedding_model.lower()).strip("_")[:40]
    return f"diary_memories_{slug}"


def build_mem0_config(preferences: dict | None = None) -> tuple[dict, str]:
    """The mem0 config for this person's route, and a cache key that differs when anything in it does. It holds no API key."""
    global _warned_external_embedder
    route = resolve_route(preferences)
    llm_config = {"model": route.model, "api_key": route.api_key, "openai_base_url": route.base_url or OPENAI_BASE_URL}

    settings = server_settings.current()
    embedder_address, embedder_key = settings.embedder_endpoint()
    embedding_model, dims = settings.embedding_model, settings.embedding_dims
    embedder_config = {"model": embedding_model, "api_key": embedder_key or NO_KEY, "openai_base_url": embedder_address or OPENAI_BASE_URL}
    if dims:
        embedder_config["embedding_dims"] = dims
    if route.provider == "local" and not settings.embedding_base_url and not _warned_external_embedder:
        _warned_external_embedder = True
        print("[MemoryService] Local AI mode, but memories are still embedded by the cloud provider. "
              "Set EMBEDDING_BASE_URL (for example the embed-server compose profile) to keep embeddings local.", flush=True)

    config = {
        "vector_store": {
            "provider": "qdrant",
            "config": {
                "host": os.getenv("QDRANT_HOST", "qdrant"),
                "port": int(os.getenv("QDRANT_PORT", "6333")),
                "collection_name": _collection_name(embedding_model),
                **({"embedding_model_dims": dims} if dims else {}),
            },
        },
        "llm": {"provider": "openai", "config": llm_config},
        "embedder": {"provider": "openai", "config": embedder_config},
        "custom_fact_extraction_prompt": _FACT_PROMPT,
    }
    return config, hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


def get_memory(preferences: dict | None = None) -> Memory | None:
    """The Memory client for this person's route, or None if the store is unavailable."""
    config, key = build_mem0_config(preferences)
    client = _memory_clients.get(key)
    if client is None:
        # With this variable set, mem0 sends the diary to OpenRouter whatever address it is given. Nothing else here uses it.
        os.environ.pop("OPENROUTER_API_KEY", None)
        try:
            client = Memory.from_config(config)
            _memory_clients[key] = client
        except Exception as e:  # noqa: BLE001
            print(f"[MemoryService] Failed to initialize mem0: {_without_our_keys(e)}", flush=True)
            return None
    return client


def _without_our_keys(error: Exception) -> str:
    settings = server_settings.current()
    return without_keys(str(error), settings.cloud_api_key, settings.local_api_key, settings.embedding_api_key)


def reset_clients() -> None:
    """Forget the clients, so that the next use builds one from the settings in force."""
    _memory_clients.clear()


def ingest_diary_entry(user_id: str, entry_text: str, entry_date: str, preferences: dict | None = None) -> None:
    """
    Ingests a diary entry into the memory store.
    mem0 automatically extracts key life facts and deduplicates.
    Called after every successful diary analysis.
    """
    memory = get_memory(preferences)
    if not memory:
        return
    
    try:
        messages = [{"role": "user", "content": entry_text}]
        result = memory.add(messages, user_id=user_id, metadata={"date": entry_date})
        added = len(result.get("results", []))
        print(f"[MemoryService] Ingested entry for {user_id}: {added} memories extracted.", flush=True)
    except Exception as e:
        print(f"[MemoryService] Failed to ingest entry: {_without_our_keys(e)}", flush=True)


def search_memories(user_id: str, query: str, limit: int = 8, preferences: dict | None = None) -> str:
    """
    Searches the memory store for facts relevant to a decision topic.
    Returns a formatted string ready to inject into the agent prompt.
    """
    memory = get_memory(preferences)
    if not memory:
        return ""
    
    try:
        # mem0 changed its API: older releases take user_id=, newer ones want filters={"user_id": ...}.
        try:
            results = memory.search(query, user_id=user_id, limit=limit)
        except (ValueError, TypeError) as api_change:
            if "filters" not in str(api_change):
                raise
            results = memory.search(query, filters={"user_id": user_id}, limit=limit)
        memories = results.get("results", [])
        
        if not memories:
            return ""
        
        lines = ["## Relevant memories from this user's past diary entries:"]
        for m in memories:
            score = m.get("score", 0)
            text = m.get("memory", "")
            date = m.get("metadata", {}).get("date", "")
            date_str = f" [{date}]" if date else ""
            lines.append(f"- {text}{date_str}  (relevance: {score:.2f})")
        
        return "\n".join(lines)
    except Exception as e:
        print(f"[MemoryService] Search failed: {_without_our_keys(e)}", flush=True)
        return ""


def get_all_memories(user_id: str, preferences: dict | None = None) -> list:
    """Returns all stored memories for a user (for display in settings)."""
    memory = get_memory(preferences)
    if not memory:
        return []
    try:
        try:
            result = memory.get_all(user_id=user_id)
        except (ValueError, TypeError) as api_change:
            if "filters" not in str(api_change):
                raise
            result = memory.get_all(filters={"user_id": user_id})
        return result.get("results", [])
    except Exception as e:
        print(f"[MemoryService] get_all failed: {_without_our_keys(e)}", flush=True)
        return []


def delete_all_memories(user_id: str, preferences: dict | None = None) -> bool:
    """Deletes all memories for a user (privacy control)."""
    memory = get_memory(preferences)
    if not memory:
        return False
    try:
        memory.delete_all(user_id=user_id)
        return True
    except Exception as e:
        print(f"[MemoryService] delete_all failed: {_without_our_keys(e)}", flush=True)
        return False
