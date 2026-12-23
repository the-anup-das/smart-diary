"""mem0 and the Qdrant library as the app uses them, but inside the test's process: no server, no model, no embedder."""
from types import SimpleNamespace

import mem0.vector_stores.qdrant as mem0_store
from mem0.memory import main
from qdrant_client import QdrantClient, models as qdrant

import memory_service


class Embedder:
    def __init__(self, dims=3):
        self.config, self.client = SimpleNamespace(embedding_dims=dims), _REPLACED
        self.dims, self.failing, self.seen, self.sized = dims, (), [], []

    def embed(self, text, memory_action=None):
        self.seen.append(text)
        if any(word in text for word in self.failing):
            raise RuntimeError("no embedder, key sk-secret")
        return [0.1] * self.dims

    def embed_batch(self, texts, memory_action="add"):
        return [self.embed(text) for text in texts]


class Model:
    """Answers with the facts in `answer`, or with one fact that repeats the entry. `during` runs before each answer."""

    def __init__(self):
        self.client, self.answer, self.asked, self.last = _REPLACED, None, 0, []
        self.during = lambda text: None

    def generate_response(self, messages, **kwargs):
        self.asked += 1
        self.last = messages
        self.during(messages[-1]["content"])
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is not None:
            return self.answer
        new = messages[-1]["content"].rpartition("## New Messages")[2].partition("user: ")[2].splitlines()
        return '{"memory": [{"text": "Fact: %s"}]}' % (new[0].strip() if new else "")


_REPLACED = SimpleNamespace(base_url="http://replaced/v1", with_options=lambda http_client: _REPLACED)  # the OpenAI client that mem0 makes


def install(monkeypatch, dims=3):
    """Returns the store, the embedder and the model that every mem0 client then gets."""
    parts = SimpleNamespace(store=QdrantClient(":memory:"), embedder=Embedder(dims), model=Model())
    monkeypatch.setattr(parts.store, "close", lambda: None)
    monkeypatch.setattr(mem0_store, "QdrantClient", lambda **options: parts.store)
    monkeypatch.setattr(memory_service, "QdrantClient", lambda **options: parts.store)
    monkeypatch.setattr(main.EmbedderFactory, "create", lambda provider, config, store: parts.embedder)
    monkeypatch.setattr(main.LlmFactory, "create", lambda provider, config: parts.model)
    monkeypatch.setattr(memory_service, "_ask_size", lambda *asked: parts.embedder.sized.append(asked) or parts.embedder.dims or None)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    memory_service.reset_clients()
    return parts


def facts(store, user_id="user-1", collection="diary_memories"):
    """What the store holds about someone, as (text, day)."""
    if not store.collection_exists(collection):
        return []
    condition = qdrant.Filter(must=[qdrant.FieldCondition(key="user_id", match=qdrant.MatchValue(value=user_id))])
    points, _ = store.scroll(collection, scroll_filter=condition, limit=10_000)
    return sorted((point.payload.get("data"), point.payload.get("date")) for point in points)


def fill(store, collection, dims, *people, count=1):
    """A collection as it is after some use."""
    if not store.collection_exists(collection):
        store.create_collection(collection, vectors_config=qdrant.VectorParams(size=dims, distance=qdrant.Distance.COSINE))
    for number, user_id in enumerate(people):
        store.upsert(collection, [qdrant.PointStruct(id=1000 * number + i, vector=[0.1] * dims, payload={"user_id": user_id, "data": "old fact"})
                                  for i in range(count)])


def size(store, collection):
    return store.get_collection(collection).config.params.vectors.size
