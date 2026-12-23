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
import logging
import os
import re
import sqlite3
import threading
from contextlib import contextmanager

import server_settings
from addresses import usable_address
from http_clients import client_staying_at
from llm_router import NO_KEY, OPENAI_BASE_URL, is_openai, refusal, resolve_route, without_keys

# mem0 reads this when it is imported, and sends usage statistics to its makers unless it is off.
os.environ.setdefault("MEM0_TELEMETRY", "false")
from mem0 import Memory  # noqa: E402
from mem0.configs.base import mem0_dir  # noqa: E402
from qdrant_client import QdrantClient, models as qdrant  # noqa: E402

_COLLECTION = "diary_memories"
_DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
_memory_clients: dict[str, Memory] = {}
_warned_external_embedder = False
_forgotten: set[str] = set()  # people whose account was deleted since the start
_HISTORY_WAIT_S = 5.0
_ALL = 100_000  # mem0 lists 20 memories unless it is told how many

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
        return _COLLECTION
    slug = re.sub(r"[^a-z0-9]+", "_", embedding_model.lower()).strip("_")[:40]
    return f"{_COLLECTION}_{slug}"


def _store_address() -> tuple[str, int]:
    return os.getenv("QDRANT_HOST", "qdrant"), int(os.getenv("QDRANT_PORT", "6333"))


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

    host, port = _store_address()
    config = {
        "vector_store": {
            "provider": "qdrant",
            "config": {
                "host": host,
                "port": port,
                "collection_name": _collection_name(embedding_model),
                **({"embedding_model_dims": dims} if dims else {}),
            },
        },
        "llm": {"provider": "openai", "config": llm_config},
        "embedder": {"provider": "openai", "config": embedder_config},
        "custom_fact_extraction_prompt": _FACT_PROMPT,
        "history_db_path": ":memory:",  # else mem0 writes the last entries and every fact to a file, as text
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
            for part in (client.llm, client.embedding_model):  # mem0 makes these itself, and they would follow every redirect
                part.client = part.client.with_options(http_client=client_staying_at(str(part.client.base_url)))
            _memory_clients[key] = client
        except Exception as e:  # noqa: BLE001
            print(f"[MemoryService] Failed to initialize mem0: {_without_our_keys(e)}", flush=True)
            return None
    return client


def _without_our_keys(error: Exception | str) -> str:
    settings = server_settings.current()
    return without_keys(str(error), settings.cloud_api_key, settings.local_api_key, settings.embedding_api_key)


def reset_clients() -> None:
    """Forget the clients, so that the next use builds one from the settings in force."""
    _memory_clients.clear()


def not_sent(preferences: dict | None = None, searching: bool = False) -> str | None:
    """Why no text is sent for the memory now, for the person to read, or None. mem0 does not check this itself.

    Storing an entry sends it to the embedder and to the model, which looks for facts. Searching sends to the embedder
    only, but mem0 needs a usable address for both before it does anything.
    """
    address, key = server_settings.current().embedder_endpoint()
    route = resolve_route(preferences)
    if address and not usable_address(address):
        return "the address of the embedding model cannot be used."
    if route.base_url and not usable_address(route.base_url):
        return "the address of the model cannot be used."
    if (is_openai(address) and not key) or (refusal(route) and not searching):
        return "no cloud model is configured on this server."
    return None


class _LossFilter(logging.Filter):
    """mem0 logs most failures and goes on, so its answer does not tell that something was lost. This notes those
    messages for the thread that asks, which logs them itself, without our keys. All others pass unchanged."""
    _LOSSES = ("LLM extraction failed", "Error parsing extraction response", "Failed to embed memory text", "Failed to insert memory")

    def __init__(self):
        super().__init__()
        self._thread = threading.local()

    @contextmanager
    def noted(self):
        self._thread.losses = losses = []
        try:
            yield losses
        finally:
            self._thread.losses = None

    def filter(self, record: logging.LogRecord) -> bool:
        losses = getattr(self._thread, "losses", None)
        if losses is None or not record.getMessage().startswith(self._LOSSES):
            return True
        losses.append(record.getMessage())
        return False


_loss_filter = _LossFilter()
logging.getLogger("mem0.memory.main").addFilter(_loss_filter)


def ingest_diary_entry(user_id: str, entry_text: str, entry_date: str, preferences: dict | None = None) -> bool:
    """
    Ingests a diary entry into the memory store.
    mem0 automatically extracts key life facts and deduplicates.
    Called after every successful diary analysis.
    Returns whether all of it was stored. An entry without any lasting facts counts as stored.
    """
    if user_id in _forgotten:
        return False
    stored = _ingest(user_id, entry_text, entry_date, preferences)
    if user_id in _forgotten:  # the account was deleted while mem0 was at work, perhaps before it stored the facts
        _delete_from_every_collection(user_id)
        return False
    return stored


def _ingest(user_id: str, entry_text: str, entry_date: str, preferences: dict | None) -> bool:
    problem = not_sent(preferences)
    if problem:
        print(f"[MemoryService] Entry not ingested: {problem}", flush=True)
        return False
    memory = get_memory(preferences)
    if not memory:
        return False
    
    try:
        messages = [{"role": "user", "content": entry_text}]
        with _loss_filter.noted() as losses:
            result = memory.add(messages, user_id=user_id, metadata={"date": entry_date})
        if losses:
            print(f"[MemoryService] Failed to ingest entry: {_without_our_keys('; '.join(losses))}", flush=True)
            return False
        added = len(result.get("results", []))
        print(f"[MemoryService] Ingested entry for {user_id}: {added} memories extracted.", flush=True)
        return True
    except Exception as e:
        print(f"[MemoryService] Failed to ingest entry: {_without_our_keys(e)}", flush=True)
        return False


def storing_problem(user_id: str, entry_text: str, preferences: dict | None = None) -> str | None:
    """Why this entry could not be stored now, for the person to read, or None. It stores nothing.

    It tries what mem0 needs for an entry: the embedder, a search with its vector (which the store refuses if the
    size is wrong) and a short answer from the model as a JSON object.
    """
    problem = not_sent(preferences)
    if problem:
        return problem
    memory = get_memory(preferences)
    if not memory:
        return "the memory store cannot be reached."
    problem = "the embedding model did not answer."
    try:
        vector = memory.embedding_model.embed(entry_text[:1000], "search")  # one long entry must not stop the others
        problem = "the memory store does not accept what the embedding model returns."
        memory.vector_store.search(query=entry_text[:1000], vectors=vector, filters={"user_id": user_id})
        problem = "the model did not answer."
        memory.llm.generate_response(
            messages=[{"role": "user", "content": 'Reply with this JSON object: {"ok": true}'}], response_format={"type": "json_object"})
    except Exception as e:  # noqa: BLE001
        print(f"[MemoryService] Cannot store entries: {_without_our_keys(e)}", flush=True)
        return problem
    return None


def search_memories(user_id: str, query: str, limit: int = 8, preferences: dict | None = None) -> str:
    """
    Searches the memory store for facts relevant to a decision topic.
    Returns a formatted string ready to inject into the agent prompt.
    """
    problem = not_sent(preferences, searching=True)
    if problem:
        print(f"[MemoryService] Memories not searched: {problem}", flush=True)
        return ""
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


def _list_memories(memory: Memory, user_id: str) -> list:
    try:
        result = memory.get_all(user_id=user_id, limit=_ALL)
    except (ValueError, TypeError) as api_change:
        if "filters" not in str(api_change):
            raise
        result = memory.get_all(filters={"user_id": user_id}, top_k=_ALL)
    return result.get("results", [])


def get_all_memories(user_id: str, preferences: dict | None = None) -> list:
    """Returns all stored memories for a user (for display in settings)."""
    memory = get_memory(preferences)
    if not memory:
        return []
    try:
        return _list_memories(memory, user_id)
    except Exception as e:
        print(f"[MemoryService] get_all failed: {_without_our_keys(e)}", flush=True)
        return []


def delete_all_memories(user_id: str, preferences: dict | None = None) -> bool:
    """Deletes all memories for a user (privacy control)."""
    memory = get_memory(preferences)
    if not memory:
        return False
    try:
        left = len(_list_memories(memory, user_id))
        while left:
            memory.delete_all(user_id=user_id)  # 100 at most
            before, left = left, len(_list_memories(memory, user_id))
            if left >= before:
                raise RuntimeError(f"{left} memories are still there")
        return True
    except Exception as e:
        print(f"[MemoryService] delete_all failed: {_without_our_keys(e)}", flush=True)
        return False


def forget_person(user_id: str) -> None:
    """Remove everything the memory holds about someone whose account is gone. It needs neither the embedder nor a model."""
    _forgotten.add(user_id)  # first, so that an entry being stored now is removed by whoever comes last
    reset_clients()          # mem0 keeps recent entries in its clients
    _delete_from_every_collection(user_id)


def _delete_from_every_collection(user_id: str) -> None:
    """There is a collection for every embedder that was ever used, and one more for the names in its facts."""
    person = qdrant.Filter(must=[qdrant.FieldCondition(key="user_id", match=qdrant.MatchValue(value=user_id))])
    failed = []
    try:
        store = _store()
        try:
            for name in [collection.name for collection in store.get_collections().collections]:
                if name == _COLLECTION or name.startswith(f"{_COLLECTION}_"):
                    try:
                        store.delete(name, points_selector=qdrant.FilterSelector(filter=person))
                    except Exception:  # noqa: BLE001
                        failed.append(name)
        finally:
            store.close()
    except Exception:  # noqa: BLE001 - the account is gone either way
        failed = [f"{_COLLECTION}*"]
    if failed:
        host, port = _store_address()
        print(f"[MemoryService] The account {user_id} was deleted, but its memories are still in Qdrant, in {', '.join(failed)}. To remove them, "
              f"POST to http://{host}:{port}/collections/<name>/points/delete for each of these collections: "
              f'{{"filter": {{"must": [{{"key": "user_id", "match": {{"value": "{user_id}"}}}}]}}}}', flush=True)


def _store() -> QdrantClient:
    host, port = _store_address()
    return QdrantClient(host=host, port=port, timeout=5, check_compatibility=False)


def empty_old_history() -> None:
    """For start-up: remove the diary text from the file that mem0 wrote before its history was kept in this process.

    In a container the file is this app's own. Elsewhere other programs that use mem0 write to the same one, and its
    facts do not say whose they are, so it is only named in the log.
    """
    path = os.path.join(mem0_dir, "history.db")
    if not os.path.exists(path):
        return
    advice = f"{path} is no longer used. It holds the last diary entries and the facts learned from them, as text."
    if not _in_container():
        print(f"[MemoryService] {advice} Delete it, unless another program here uses mem0.", flush=True)
        return
    try:
        db = sqlite3.connect(path, timeout=_HISTORY_WAIT_S, isolation_level=None)
        try:
            db.execute("PRAGMA secure_delete = ON")  # overwrites what is deleted, also if the next step fails
            tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")} & {"messages", "history"}
            removed = sum(db.execute(f"DELETE FROM {table}").rowcount for table in tables)
            if removed:
                db.execute("VACUUM")  # and what was deleted before
                print(f"[MemoryService] Removed {removed} rows of diary text from {path}, which is no longer used.", flush=True)
        finally:
            db.close()
    except sqlite3.Error as e:
        print(f"[MemoryService] {advice} It could not be emptied ({e}). Delete it.", flush=True)


def _in_container() -> bool:
    return os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")
