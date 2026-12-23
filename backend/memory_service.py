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
import math
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from typing import Callable

import server_settings
from addresses import usable_address
from http_clients import client_staying_at, directly_at_home
from llm_router import NO_KEY, OPENAI_BASE_URL, ChoiceChanged, is_openai, refusal, resolve_route, without_keys

# mem0 reads this when it is imported, and sends usage statistics to its makers unless it is off.
os.environ.setdefault("MEM0_TELEMETRY", "false")
from mem0 import Memory  # noqa: E402
from mem0.configs.base import mem0_dir  # noqa: E402
from openai import OpenAI  # noqa: E402
from qdrant_client import QdrantClient, models as qdrant  # noqa: E402

_COLLECTION = "diary_memories"
_DEFAULT_EMBEDDING_MODEL, _DEFAULT_SIZE = "text-embedding-3-small", 1536
_memory_clients: dict[str, Memory] = {}
_warned_external_embedder = False
_forgotten: set[str] = set()  # people whose account was deleted since the start
_people: dict[str, "_Person"] = {}
_sizes: dict[tuple, int] = {}  # what embedders were found to return since the start, by embedder_in_use()
_unanswered: dict[tuple, float] = {}  # when one was last asked for that in vain
_ASK_AGAIN_S, _SIZE_WAIT_S = 60, 60  # a model at home can take a while to load
WRONG_SIZE = "the vector size is not the one of the embedding model. The owner can correct it under Settings, Server, Memory indexing."
_HISTORY_WAIT_S = 5.0

_FACT_PROMPT = (
    "Extract important, durable facts about this person's life from their diary entry. "
    "Focus on: values they express, fears they mention, family/relationship context, "
    "career situation, financial concerns, health, goals, recurring struggles, "
    "and significant life events or decisions. "
    "Ignore trivial day-to-day events (e.g., 'had coffee') unless they reveal patterns. "
    "Each memory should be a clear, specific, standalone statement."
)


def _collection_name(embedding_model: str) -> str:
    """One collection per embedder: vectors from different models have different sizes and meanings. See _collection_for()."""
    if embedding_model == _DEFAULT_EMBEDDING_MODEL:
        return _COLLECTION
    slug = re.sub(r"[^a-z0-9]+", "_", embedding_model.lower()).strip("_")[:40]
    return f"{_COLLECTION}_{slug}"


def _collection_for(store: QdrantClient, embedder: tuple) -> str:
    """The collection of this embedder. Its name holds the size only where the plain name was taken by another size first, so
    that the memories from before sizes were kept apart keep their name. No model's name leads to two underscores in a row.

    It asks the embedder nothing. While the size is not known, it is one that holds something: the one of the size that is set, or
    else the last one made.
    """
    plain, size = _collection_name(embedder[0]), _known_size(embedder)
    if size is None:
        made = [name for name in _collections_of(store, embedder) if store.count(name).count]
        return next((name for name in made if _size_of(store, name) == embedder[1]), made[-1] if made else plain)
    with_size = f"{plain}__{size}"
    if store.collection_exists(with_size):
        return with_size
    return plain if not store.collection_exists(plain) or _size_of(store, plain) == size else with_size


def _collections_of(store: QdrantClient, embedder: tuple) -> list[str]:
    """What there is of this embedder in any size, the plain name first: the others were made after it."""
    plain = re.escape(_collection_name(embedder[0]))
    return sorted(collection.name for collection in store.get_collections().collections if re.fullmatch(rf"{plain}(__\d+)?", collection.name))


def _size_of(store: QdrantClient, collection: str) -> int:
    return store.get_collection(collection).config.params.vectors.size


def _known_size(embedder: tuple) -> int | None:
    """The size of an embedder's vectors: the one it was found to have or, at OpenAI itself, the one that is set or its usual
    model's. Any other server can call its model what it likes and return another size than it was asked for."""
    model, dims, address = embedder
    if embedder in _sizes or not is_openai(address):
        return _sizes.get(embedder)
    return dims or (_DEFAULT_SIZE if model == _DEFAULT_EMBEDDING_MODEL else None)


def _learn_size(embedder: tuple, again: bool = False) -> int | None:
    """The same. If it is not known yet, or was found out and is asked for again, the embedder is asked. None if it may not be asked
    or does not answer, which is kept in mind for a while, so that not everybody waits for a server that is away."""
    size = None if again and embedder in _sizes else _known_size(embedder)
    address, key = server_settings.current().embedder_endpoint()
    if size or embedder != embedder_in_use() or (address and not usable_address(address)) or (is_openai(address) and not key):
        return size
    if time.monotonic() - _unanswered.get(embedder, -math.inf) < _ASK_AGAIN_S:
        return None
    size = _ask_size(embedder, key or NO_KEY)
    if size:
        _sizes[embedder] = size
    else:
        _unanswered[embedder] = time.monotonic()
    return size


def _ask_size(embedder: tuple, key: str) -> int | None:
    """Has one word embedded in the way mem0 does it, by a client that goes where the entries go."""
    model, dims, address = embedder
    http_client = client_staying_at(address, before_each=partial(_check_embedder, address), timeout=_SIZE_WAIT_S)
    try:
        with OpenAI(api_key=key, base_url=address, timeout=_SIZE_WAIT_S, max_retries=0, http_client=http_client) as client:
            answer = client.embeddings.create(model=model, input="ok", encoding_format="float", **({"dimensions": dims} if dims else {}))
        return len(answer.data[0].embedding) or None
    except Exception as e:  # noqa: BLE001 - any server can be at the address
        print(f"[MemoryService] The embedding model did not answer, so nothing is stored or found now: {_without_our_keys(e)[:300]}", flush=True)
        return None


def learn_size_again() -> None:
    """Before a rebuild: the server at the same address may have another model now, or be back. Until it answers, what was known
    holds, because somebody else's rebuild can be under way."""
    _unanswered.pop(embedder_in_use(), None)
    _learn_size(embedder_in_use(), again=True)


def is_off() -> bool:
    """An empty QDRANT_HOST switches the memory off, for installs without a store. Without the variable it is on."""
    return not _store_address()[0]


def _store_address() -> tuple[str, int]:
    return os.getenv("QDRANT_HOST", "qdrant").strip(), int(os.getenv("QDRANT_PORT", "").strip() or 6333)


def build_mem0_config(preferences: dict | None = None) -> tuple[dict, str]:
    """The mem0 config for this person's route, and a cache key that differs when anything in it does. It holds no API key."""
    global _warned_external_embedder
    route = resolve_route(preferences)
    llm_config = {"model": route.model, "api_key": route.api_key, "openai_base_url": route.base_url or OPENAI_BASE_URL}

    settings = server_settings.current()
    embedder_address, embedder_key = settings.embedder_endpoint()
    embedding_model, dims = settings.embedding_model, settings.embedding_dims
    size = _known_size((embedding_model, dims, embedder_address or OPENAI_BASE_URL)) or dims
    embedder_config = {"model": embedding_model, "api_key": embedder_key or NO_KEY, "openai_base_url": embedder_address or OPENAI_BASE_URL}
    if dims:
        embedder_config["embedding_dims"] = dims
    if route.provider == "local" and not settings.embedding_base_url and not _warned_external_embedder and not not_sent(preferences, searching=True):
        _warned_external_embedder = True
        print("[MemoryService] Local AI mode, but memories are still embedded by the cloud provider. "
              "To keep them local, enter the address of an embedding server of your own under Settings, Server, or set it as "
              "EMBEDDING_BASE_URL in the environment file. README.md says how, under Keep the Long-Term Memory Local.", flush=True)

    host, port = _store_address()
    config = {
        "vector_store": {
            "provider": "qdrant",
            "config": {
                "host": host,
                "port": port,
                "collection_name": _collection_name(embedding_model),
                **({"embedding_model_dims": size} if size else {}),
            },
        },
        "llm": {"provider": "openai", "config": llm_config},
        "embedder": {"provider": "openai", "config": embedder_config},
        "custom_fact_extraction_prompt": _FACT_PROMPT,
        "history_db_path": ":memory:",  # else mem0 writes the last entries and every fact to a file, as text
    }
    return config, hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class OpenMemory:
    """A mem0 client, and the embedder it was made for: model, vector size and address. Its memories are of no use with another.
    `made_for` differs with everything else in its configuration too: the model, the keys and the store."""
    mem0: Memory
    embedder: tuple
    made_for: str


def embedder_in_use() -> tuple:
    settings = server_settings.current()
    return settings.embedding_model, settings.embedding_dims, settings.embedder_endpoint()[0] or OPENAI_BASE_URL


def get_memory(preferences: dict | None = None) -> Memory | None:
    """The Memory client for this person's route, or None if the store is unavailable."""
    memory = open_memory(preferences)
    return memory.mem0 if memory else None


def open_memory(preferences: dict | None = None) -> OpenMemory | None:
    """The same, with its embedder. If the settings change later, this client still belongs to the one it was made for."""
    if is_off():
        return None
    if _learn_size(embedder_in_use()) is None:  # a collection of a guessed size would take no entry
        return None
    config, key = build_mem0_config(preferences)
    client = _memory_clients.get(key)
    if client is None:
        # With this variable set, mem0 sends the diary to OpenRouter whatever address it is given. Nothing else here uses it.
        os.environ.pop("OPENROUTER_API_KEY", None)
        try:
            store = _store()  # mem0 would make one that can use a proxy
            embedder = config["embedder"]["config"]
            name = _collection_for(store, (embedder["model"], embedder.get("embedding_dims"), embedder["openai_base_url"]))
            config["vector_store"]["config"].update(client=store, collection_name=name)
            client = Memory.from_config(config)
            # mem0 makes these itself. They would follow every redirect, and try again whatever was chosen meanwhile.
            for part, kind, check in ((client.llm, "llm", _check_model), (client.embedding_model, "embedder", _check_embedder)):
                made_for = config[kind]["config"]["openai_base_url"]
                part.client = part.client.with_options(http_client=client_staying_at(made_for, before_each=partial(check, made_for)))
            _memory_clients[key] = client
        except Exception as e:  # noqa: BLE001
            print(f"[MemoryService] Failed to initialize mem0: {_without_our_keys(e)}", flush=True)
            return None
    embedder = config["embedder"]["config"]
    return OpenMemory(client, (embedder["model"], embedder.get("embedding_dims"), embedder["openai_base_url"]), key)


def _without_our_keys(error: Exception | str) -> str:
    settings = server_settings.current()
    return without_keys(str(error), settings.cloud_api_key, settings.local_api_key, settings.embedding_api_key)


def reset_clients() -> None:
    """Forget the clients, so that the next use builds one from the settings in force. A new key or address may get an answer."""
    _memory_clients.clear()
    _unanswered.clear()


def not_sent(preferences: dict | None = None, searching: bool = False) -> str | None:
    """Why no text is sent for the memory now, for the person to read, or None. mem0 does not check this itself.

    Storing an entry sends it to the embedder and to the model, which looks for facts. Searching sends to the embedder
    only, but mem0 needs a usable address for both before it does anything.
    """
    if is_off():
        return "long-term memory is switched off on this server."
    address, key = server_settings.current().embedder_endpoint()
    route = resolve_route(preferences)
    if address and not usable_address(address):
        return "the address of the embedding model cannot be used."
    if route.base_url and not usable_address(route.base_url):
        return "the address of the model cannot be used."
    if (is_openai(address) and not key) or (refusal(route) and not searching):
        return "no cloud model is configured on this server."
    return None


# ── Before every request ────────────────────────────────────────────────────

_preferences_now: ContextVar[Callable[[], dict | None] | None] = ContextVar("preferences_now", default=None)  # of whose entry is being sent


@contextmanager
def asking(preferences_now: Callable[[], dict | None]):
    """What this thread sends in the block is somebody's entry. `preferences_now` is asked before every request, and the request is
    not sent if it returns None or fails."""
    token = _preferences_now.set(preferences_now)
    try:
        yield
    finally:
        _preferences_now.reset(token)


def _asked() -> dict | None:
    """The preferences of the person whose entry is being sent, as they are now, or None if no entry is."""
    ask = _preferences_now.get()
    if ask is None:
        return None
    try:
        preferences = ask()
    except Exception as e:  # noqa: BLE001 - a rebuild says with one why it has to stop
        raise ChoiceChanged(f"it is not known whether this may still be sent ({type(e).__name__})") from e
    if preferences is None:
        raise ChoiceChanged("the AI was paused or the account was deleted meanwhile")
    return preferences


def _check_model(address: str) -> None:
    preferences = _asked()
    if preferences is None:  # a test of the model, without any text of the diary
        return
    route = resolve_route(preferences)
    if refusal(route) or (route.base_url or OPENAI_BASE_URL) != address:
        raise ChoiceChanged("another model was chosen meanwhile")


def _check_embedder(address: str) -> None:
    _asked()
    in_force, key = server_settings.current().embedder_endpoint()  # the server's, whatever a person chose
    if (in_force or OPENAI_BASE_URL) != address or (is_openai(address) and not key):
        raise ChoiceChanged("another embedding model was chosen meanwhile")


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


class _Person:
    """Entries are stored one at a time for each person, so that a rebuild can empty the memory between two of them."""

    def __init__(self):
        self.lock = threading.Lock()
        self.stored: set | None = None  # during a rebuild: the entries stored since the memory was emptied


def _person(user_id: str) -> _Person:
    return _people.setdefault(user_id, _Person())


@dataclass(frozen=True)
class Turn:
    """An entry to store, with what holds when its turn has come."""
    text: str
    day: str
    preferences: dict | None
    embedder: tuple | None = None  # the only one it may be stored for
    preferences_now: Callable[[], dict | None] | None = None  # asked again before every request; without it `preferences` holds on


class EmbedderChanged(Exception):
    """An entry was meant for the memory of another embedder than the one in use now. It was not stored."""


def ingest_diary_entry(user_id: str, entry_text: str, entry_date: str, preferences: dict | None = None,
                       preferences_now: Callable[[], dict | None] | None = None) -> bool:
    """
    Ingests a diary entry into the memory store.
    mem0 automatically extracts key life facts and deduplicates.
    Called after every successful diary analysis.
    It can wait for another entry of the same person. `preferences_now` then says what they have chosen meanwhile, or
    None if nothing may be stored for them any more.
    Returns whether all of it was stored. An entry without any lasting facts counts as stored.
    """
    def read() -> Turn | None:
        latest = preferences_now() if preferences_now else preferences or {}
        return None if latest is None else Turn(entry_text, entry_date, latest, preferences_now=preferences_now)

    return bool(store_entry(user_id, read))


def store_entry(user_id: str, read: Callable[[], Turn | None]) -> bool | None:
    """Store one entry of this person. `read` is asked for it when no other one is being stored, so that nothing it says
    is out of date. Returns whether it was stored, or None if there was nothing to store."""
    person = _person(user_id)
    with person.lock:
        if user_id in _forgotten:
            return False
        turn = read()
        if turn is None:
            return None
        stored = _ingest(user_id, turn, person.stored)
        if user_id in _forgotten:  # the account was deleted while mem0 was at work, perhaps before it stored the facts
            _delete_from_every_collection(user_id)
            return False
        return stored


def _ingest(user_id: str, turn: Turn, already: set | None) -> bool:
    """`already` holds what was stored during a rebuild, because an entry analysed meanwhile comes twice."""
    if is_off():
        return False
    problem = not_sent(turn.preferences)
    if problem:
        print(f"[MemoryService] Entry not ingested: {problem}", flush=True)
        return False
    memory = open_memory(turn.preferences)
    if not memory:
        return False
    if turn.embedder and memory.embedder != turn.embedder:
        raise EmbedderChanged
    entry = memory.embedder, turn.day, hashlib.sha256(turn.text.strip().encode()).digest()  # each embedder has a memory of its own
    if already and entry in already:
        return True

    try:
        messages = [{"role": "user", "content": turn.text}]
        with _loss_filter.noted() as losses, asking(turn.preferences_now or (lambda: turn.preferences or {})):
            result = memory.mem0.add(messages, user_id=user_id, metadata={"date": turn.day})
        if losses:
            print(f"[MemoryService] Failed to ingest entry: {_without_our_keys('; '.join(losses))}", flush=True)
            return False
        added = len(result.get("results", []))
        print(f"[MemoryService] Ingested entry for {user_id}: {added} memories extracted.", flush=True)
        if already is not None:
            already.add(entry)
        return True
    except Exception as e:
        print(f"[MemoryService] Failed to ingest entry: {_without_our_keys(e)}", flush=True)
        return False


def storing_problem(memory: OpenMemory | None, entry_text: str, preferences: dict | None = None) -> str | None:
    """Why this entry could not be stored in this memory now, for the person to read, or None. It stores nothing.

    It tries what mem0 needs for an entry: the embedder, a short answer from the model as a JSON object, and a
    collection for vectors of the size that the embedder returns.
    """
    problem = not_sent(preferences)
    if problem:
        return problem
    if not memory:
        return "the embedding model did not answer." if _known_size(embedder_in_use()) is None else "the memory store cannot be reached."
    try:
        problem = "the embedding model did not answer."
        size = len(memory.mem0.embedding_model.embed(entry_text[:1000], "search"))  # one long entry must not stop the others
        problem = "the model did not answer."
        memory.mem0.llm.generate_response(
            messages=[{"role": "user", "content": 'Reply with this JSON object: {"ok": true}'}], response_format={"type": "json_object"})
        problem = "the memory store cannot be reached."
        collection = memory.mem0.vector_store
        return None if _size_of(collection.client, collection.collection_name) == size else WRONG_SIZE
    except Exception as e:  # noqa: BLE001
        print(f"[MemoryService] Cannot store entries: {_without_our_keys(e)}", flush=True)
        return problem


def search_memories(user_id: str, query: str, limit: int = 8, preferences: dict | None = None,
                    preferences_now: Callable[[], dict | None] | None = None) -> str:
    """
    Searches the memory store for facts relevant to a decision topic.
    Returns a formatted string ready to inject into the agent prompt.
    `preferences_now` is asked before every request, as in Turn.
    """
    if is_off():
        return ""
    problem = not_sent(preferences, searching=True)
    if problem:
        print(f"[MemoryService] Memories not searched: {problem}", flush=True)
        return ""
    memory = get_memory(preferences)
    if not memory:
        return ""
    
    try:
        # mem0 changed its API: older releases take user_id=, newer ones want filters={"user_id": ...}.
        with asking(preferences_now or (lambda: preferences or {})):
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


def count_memories(user_id: str) -> int | None:
    """How many memories the embedder in use has about someone, or None if the store cannot be reached. It creates nothing."""
    if is_off():
        return None
    try:
        with _open_store() as store:
            name = _collection_for(store, embedder_in_use())
            return store.count(name, count_filter=_about(user_id)).count if store.collection_exists(name) else 0
    except Exception as e:  # noqa: BLE001
        print(f"[MemoryService] The memories could not be counted: {type(e).__name__}", flush=True)
        return None


def delete_all_memories(user_id: str, embedder: tuple | None = None) -> bool:
    """Deletes what the memory of one embedder, by default the one in use, holds about someone. False if some may be left."""
    try:
        with _open_store() as store:
            embedder = embedder or embedder_in_use()
            # With entries to store the size is known by now. Without any, nothing should be left in any of them.
            names = [_collection_for(store, embedder)] if _known_size(embedder) else _collections_of(store, embedder)
            for collection in [name + end for name in names for end in ("", "_entities")]:
                if store.collection_exists(collection):
                    store.delete(collection, points_selector=qdrant.FilterSelector(filter=_about(user_id)))
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[MemoryService] Not all memories could be deleted: {type(e).__name__}", flush=True)
        return False


class NotEmptied(Exception):
    """Some of the old memories may be gone, and some may be left."""


@contextmanager
def emptied(user_id: str, embedder: tuple, check: Callable[[], None]):
    """For a rebuild: empties the memory of this embedder, and until the end nobody stores an entry in it twice.

    It waits for an entry that is being stored. One that comes later, or was read from the database before, is known.
    `check` runs after the wait and right before the delete, and raises if that must not happen.
    """
    person = _person(user_id)
    with person.lock:
        check()
        if not delete_all_memories(user_id, embedder):
            raise NotEmptied
        person.stored = set()
    try:
        yield
    finally:
        person.stored = None


def store_answers() -> bool:
    try:
        with _open_store() as store:
            store.get_collections()
        return True
    except Exception:  # noqa: BLE001
        return False


def forget_person(user_id: str) -> bool:
    """Remove everything the memory holds about someone whose account is gone. It needs neither the embedder nor a model.
    Returns whether it is all gone for good. It is not while an entry is being stored, which is removed after that."""
    _forgotten.add(user_id)  # first, so that an entry being stored now is removed by whoever comes last
    storing = _person(user_id).lock.locked()
    reset_clients()          # mem0 keeps recent entries in its clients
    return _delete_from_every_collection(user_id) and not storing


def _delete_from_every_collection(user_id: str) -> bool:
    """There is a collection for every embedder that was ever used, and one more for the names in its facts. False if some may be left."""
    if is_off():
        print(f"[MemoryService] The account {user_id} was deleted. Long-term memory is switched off, so no store was asked: if one was "
              "used before, it still holds what it knew about this account. That is removed at the first start with the memory on.", flush=True)
        return False
    failed = []
    try:
        with _open_store() as store:
            for name in [collection.name for collection in store.get_collections().collections]:
                if name == _COLLECTION or name.startswith(f"{_COLLECTION}_"):
                    try:
                        store.delete(name, points_selector=qdrant.FilterSelector(filter=_about(user_id)))
                    except Exception:  # noqa: BLE001
                        failed.append(name)
    except Exception:  # noqa: BLE001 - the account is gone either way
        failed = [f"{_COLLECTION}*"]
    if failed:
        host, port = _store_address()
        print(f"[MemoryService] The account {user_id} was deleted, but its memories are still in Qdrant, in {', '.join(failed)}. The next start tries again. To remove them now, "
              f"POST to http://{host}:{port}/collections/<name>/points/delete for each of these collections: "
              f'{{"filter": {{"must": [{{"key": "user_id", "match": {{"value": "{user_id}"}}}}]}}}}', flush=True)
    return not failed


def _about(user_id: str) -> qdrant.Filter:
    return qdrant.Filter(must=[qdrant.FieldCondition(key="user_id", match=qdrant.MatchValue(value=user_id))])


@contextmanager
def _open_store():
    """The store itself, for what needs neither the embedder nor a model."""
    store = _store()
    try:
        yield store
    finally:
        store.close()


def _store() -> QdrantClient:
    host, port = _store_address()
    return QdrantClient(host=host, port=port, timeout=5, check_compatibility=False, **directly_at_home(host))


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
