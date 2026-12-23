"""The memory library's configuration: which addresses and keys it gets, whatever is in the environment."""
import os
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest
from mem0.configs.embeddings.base import BaseEmbedderConfig
from mem0.embeddings.openai import OpenAIEmbedding
from mem0.memory import main
from mem0.memory.storage import SQLiteManager
from mem0.utils.factory import LlmFactory
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import memory_service
import models
import server_settings

OPENAI = "https://api.openai.com/v1"
ROUTER = "https://openrouter.ai/api/v1"


@pytest.fixture(autouse=True)
def empty_environment(monkeypatch):
    for name in ("OPENAI_BASE_URL", "OPENAI_API_BASE", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "USE_LOCAL_LLM", "CHAT_MODEL",
                 "LOCAL_LLM_BASE_URL", "EMBEDDING_BASE_URL", "EMBEDDING_API_KEY", "EMBEDDING_MODEL", "EMBEDDING_DIMS"):
        monkeypatch.delenv(name, raising=False)
    memory_service.reset_clients()


@pytest.fixture()
def save():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()

    def _save(set_, secrets=None):
        return server_settings.update(session, set_=set_, unset=[], secrets=secrets or {}, user_id="user-1")

    yield _save
    session.close()
    engine.dispose()


@pytest.fixture()
def built(monkeypatch):
    """The clients mem0 makes for its two uses, without the vector store: (address, key) of the fact model and the embedder."""
    def from_config(config):
        llm = LlmFactory.create(config["llm"]["provider"], config["llm"]["config"])
        embedder = OpenAIEmbedding(BaseEmbedderConfig(**config["embedder"]["config"]))
        return SimpleNamespace(llm=llm, embedding_model=embedder)

    def _built(preferences=None):
        memory = memory_service.get_memory(preferences)
        return [(str(part.client.base_url).rstrip("/"), part.client.api_key) for part in (memory.llm, memory.embedding_model)]

    monkeypatch.setattr(memory_service.Memory, "from_config", from_config)
    return _built


def test_openai_is_named_when_no_address_is_set(built, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    monkeypatch.setenv("OPENAI_API_BASE", "http://other.example/v1")
    assert built() == [(OPENAI, "sk-env"), (OPENAI, "sk-env")]


def test_the_embedder_is_the_saved_cloud_provider(built, save, monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://other.example/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    save({"cloud_base_url": ROUTER}, {"cloud_api_key": "sk-saved"})
    assert built() == [(ROUTER, "sk-saved"), (ROUTER, "sk-saved")]


def test_a_key_for_another_host_is_not_picked_up_from_the_environment(built, save, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    save({"cloud_base_url": ROUTER})
    assert built() == [(ROUTER, "empty"), (ROUTER, "empty")]


def test_the_embedder_has_its_own_address(built, save, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    save({"embedding_base_url": "http://embed:8081/v1", "local_base_url": "http://box:8080/v1"}, {"embedding_api_key": "sk-embed"})
    assert built({"ai_mode": "local"}) == [("http://box:8080/v1", "empty"), ("http://embed:8081/v1", "sk-embed")]


def test_an_openrouter_key_in_the_environment_does_not_redirect_the_diary(built, save, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-env")
    save({"local_base_url": "http://box:8080/v1"})
    assert built({"ai_mode": "local"})[0] == ("http://box:8080/v1", "empty")


def test_model_and_vector_size_come_from_the_settings(save):
    save({"embedding_model": "nomic", "embedding_dims": 768})
    config, _ = memory_service.build_mem0_config({})
    assert config["embedder"]["config"]["model"] == "nomic" and config["embedder"]["config"]["embedding_dims"] == 768
    assert config["vector_store"]["config"]["embedding_model_dims"] == 768
    assert config["vector_store"]["config"]["collection_name"] == "diary_memories_nomic"


@pytest.mark.parametrize("change, secrets", [
    ({"cloud_model": "other"}, {}), ({"cloud_base_url": ROUTER}, {}), ({"embedding_base_url": "http://embed:8081/v1"}, {}),
    ({"embedding_model": "other"}, {}), ({"embedding_dims": 768}, {}), ({}, {"cloud_api_key": "sk-2"}), ({}, {"embedding_api_key": "sk-2"}),
])
def test_a_change_of_settings_is_another_client(save, change, secrets):
    save({}, {"cloud_api_key": "sk-1"})
    _, before = memory_service.build_mem0_config({})
    assert memory_service.build_mem0_config({})[1] == before
    save(change, secrets)
    _, after = memory_service.build_mem0_config({})
    assert after != before and "sk-" not in before + after


def test_a_failure_does_not_log_the_key(save, monkeypatch, capsys):
    save({}, {"cloud_api_key": "sk-secret"})

    def fail(config):
        raise RuntimeError(f"could not start with {config}")

    monkeypatch.setattr(memory_service.Memory, "from_config", fail)
    assert memory_service.get_memory({}) is None
    out = capsys.readouterr().out
    assert "could not start" in out and "sk-secret" not in out


@pytest.mark.parametrize("chosen, expected", [(None, "false False"), ("no", "no False")])
def test_usage_statistics_are_off_unless_the_operator_turns_them_on(chosen, expected):
    """mem0 reads the variable when it is imported, so this needs a process of its own."""
    env = {name: value for name, value in os.environ.items() if name != "MEM0_TELEMETRY"}
    code = "import os, memory_service; from mem0.memory import telemetry; print(os.environ['MEM0_TELEMETRY'], telemetry.MEM0_TELEMETRY)"
    result = subprocess.run([sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True, timeout=120,
                            env=env | ({"MEM0_TELEMETRY": chosen} if chosen else {}))
    assert result.stdout.strip() == expected, result.stderr


# ── mem0 itself, with its model, embedder and store replaced ────────────────

class Store:
    """As much of mem0's Qdrant store as is used here, with its limit of 100 a call."""

    def __init__(self):
        self.rows, self.broken, self.searches = {}, False, 0

    def insert(self, vectors, ids, payloads):
        if self.broken:
            raise RuntimeError("wrong vector size")
        self.rows.update({id_: SimpleNamespace(id=id_, payload=payload, score=0.1) for id_, payload in zip(ids, payloads)})

    def list(self, filters=None, top_k=100):
        return [[row for row in self.rows.values() if row.payload["user_id"] == filters["user_id"]][:top_k]]

    def search(self, query, vectors, top_k=5, filters=None):
        if self.broken:
            raise RuntimeError("wrong vector size")
        self.searches += 1
        return []

    def search_batch(self, queries, vectors_list, top_k=1, filters=None):
        return [[] for _ in queries]

    def get(self, vector_id):
        return self.rows.get(vector_id)

    def delete(self, vector_id):
        del self.rows[vector_id]


REPLACED = SimpleNamespace(base_url="http://replaced/v1", with_options=lambda http_client: REPLACED)  # the OpenAI client that mem0 makes


class Embedder:
    config = SimpleNamespace(embedding_dims=3)
    client = REPLACED

    def __init__(self):
        self.failing, self.seen = (), []

    def embed(self, text, memory_action=None):
        self.seen.append(text)
        if any(word in text for word in self.failing):
            raise RuntimeError("no embedder, key sk-secret")
        return [0.1, 0.2, 0.3]

    def embed_batch(self, texts, memory_action="add"):
        return [self.embed(text) for text in texts]


class Model:
    client = REPLACED

    def __init__(self):
        self.answer = '{"memory": [{"text": "Has a sister"}, {"text": "Fears heights"}]}'
        self.asked = 0

    def generate_response(self, messages, **kwargs):
        self.asked += 1
        self.last = messages
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture()
def mem0(monkeypatch):
    """A real mem0 client with the app's own configuration. Nothing is contacted."""
    parts = SimpleNamespace(store=Store(), embedder=Embedder(), model=Model(), files=[])
    entities = Store()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    monkeypatch.setattr(main.VectorStoreFactory, "create", lambda provider, config: parts.store)
    monkeypatch.setattr(main.EmbedderFactory, "create", lambda provider, config, store: parts.embedder)
    monkeypatch.setattr(main.LlmFactory, "create", lambda provider, config: parts.model)
    monkeypatch.setattr(main.Memory, "entity_store", entities)
    monkeypatch.setattr(main, "SQLiteManager", lambda path: parts.files.append(path) or SQLiteManager(path))
    yield parts
    for client in memory_service._memory_clients.values():
        client.db.close()
    memory_service.reset_clients()


def ingest():
    return memory_service.ingest_diary_entry("user-1", "Dinner with my sister", "2026-12-20")


def test_an_entry_that_was_stored(mem0):
    assert ingest() is True
    assert [(row.payload["data"], row.payload["date"]) for row in mem0.store.rows.values()] == [("Has a sister", "2026-12-20"), ("Fears heights", "2026-12-20")]


def test_mem0_keeps_recent_entries_in_this_process_only(mem0):
    """Each entry is ingested on a thread of its own, and mem0 shows the model the ones before it."""
    answers = []
    for text in ("Dinner with my sister", "A walk"):
        thread = threading.Thread(target=lambda: answers.append(memory_service.ingest_diary_entry("user-1", text, "2026-12-20")))
        thread.start()
        thread.join(10)
    assert answers == [True, True] and mem0.files == [":memory:"]
    assert "Dinner with my sister" in mem0.model.last[-1]["content"]


def test_an_entry_without_lasting_facts_is_no_failure(mem0):
    mem0.model.answer = '{"memory": []}'
    assert ingest() is True and mem0.store.rows == {}


@pytest.mark.parametrize("failure", ["store missing", "embedder", "model", "unreadable answer", "one fact not embedded", "insert"])
def test_an_entry_that_was_not_stored_is_reported(mem0, monkeypatch, capfd, failure):
    """mem0 raises for some of these. For the others it writes to its log and returns as if all were well."""
    if failure == "store missing":
        monkeypatch.setattr(memory_service, "get_memory", lambda preferences: None)
    elif failure == "embedder":
        mem0.embedder.failing = ("Dinner",)
    elif failure == "model":
        mem0.model.answer = RuntimeError("401 for key sk-secret")
    elif failure == "unreadable answer":
        mem0.model.answer = "I cannot help with that"
    elif failure == "one fact not embedded":
        mem0.embedder.failing = ("heights",)
    elif failure == "insert":
        monkeypatch.setattr(mem0.store, "insert", lambda **kwargs: (_ for _ in ()).throw(RuntimeError("wrong vector size")))
    assert ingest() is False
    out, err = capfd.readouterr()
    assert "sk-secret" not in out + err
    assert failure == "store missing" or "Failed to ingest entry" in out
    monkeypatch.undo()


def test_a_failure_is_not_counted_against_the_next_entry(mem0, capfd):
    answer, mem0.model.answer = mem0.model.answer, RuntimeError("down")
    assert ingest() is False
    mem0.model.answer = answer
    assert ingest() is True


def test_all_memories_are_listed_and_deleted_however_many_there_are(mem0):
    def add(user_id, count):
        for number in range(count):
            mem0.store.rows[f"{user_id}-{number}"] = SimpleNamespace(id=f"{user_id}-{number}", payload={"user_id": user_id, "data": "fact"})

    add("user-1", 250)
    add("user-2", 3)
    assert len(memory_service.get_all_memories("user-1")) == 250
    assert memory_service.delete_all_memories("user-1") is True
    assert memory_service.get_all_memories("user-1") == [] and len(memory_service.get_all_memories("user-2")) == 3


def test_memories_that_stay_are_not_reported_as_deleted(mem0, monkeypatch, capfd):
    mem0.store.rows["a"] = SimpleNamespace(id="a", payload={"user_id": "user-1", "data": "fact"})
    monkeypatch.setattr(mem0.store, "delete", lambda vector_id: None)
    assert memory_service.delete_all_memories("user-1") is False


def test_before_a_rebuild_every_part_is_tried(mem0):
    assert memory_service.storing_problem("user-1", "Dinner " * 1000) is None
    assert mem0.store.rows == {} and mem0.store.searches == 1
    assert len(mem0.embedder.seen) == 1 and mem0.embedder.seen[0].startswith("Dinner") and len(mem0.embedder.seen[0]) <= 1000


@pytest.mark.parametrize("failure, problem", [
    ("missing", "the memory store cannot be reached."), ("embedder", "the embedding model did not answer."),
    ("store", "the memory store does not accept what the embedding model returns."), ("model", "the model did not answer."),
])
def test_what_stands_in_the_way_of_a_rebuild(mem0, monkeypatch, capfd, failure, problem):
    if failure == "missing":
        monkeypatch.setattr(memory_service, "get_memory", lambda preferences: None)
    mem0.embedder.failing = ("Dinner",) if failure == "embedder" else ()
    mem0.store.broken = failure == "store"
    if failure == "model":
        mem0.model.answer = RuntimeError("401 for key sk-secret")
    assert memory_service.storing_problem("user-1", "Dinner with my sister") == problem
    out, err = capfd.readouterr()
    assert "sk-secret" not in out + err


@pytest.mark.parametrize("variable", ["LOCAL_LLM_BASE_URL", "EMBEDDING_BASE_URL"])
def test_nothing_is_sent_to_an_address_the_app_cannot_use(mem0, monkeypatch, capfd, variable):
    """The HTTP library is less strict, so mem0 would send to some of them."""
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://box:8080/v1")
    monkeypatch.setenv(variable, "http://box:8080/v 1")
    local = {"ai_mode": "local"}
    assert memory_service.ingest_diary_entry("user-1", "Dinner with my sister", "2026-12-20", local) is False
    problem = "the address of the model cannot be used." if variable == "LOCAL_LLM_BASE_URL" else "the address of the embedding model cannot be used."
    assert memory_service.storing_problem("user-1", "Dinner with my sister", local) == problem
    assert memory_service.search_memories("user-1", "sister", preferences=local) == ""
    assert mem0.embedder.seen == []


NO_CLOUD = "no cloud model is configured on this server."


def test_nothing_is_sent_while_no_cloud_model_is_configured(mem0, monkeypatch, capfd):
    monkeypatch.delenv("OPENAI_API_KEY")
    for preferences in ({"ai_mode": "cloud"}, {"ai_mode": "local"}):  # the embedder is the cloud provider in both
        assert memory_service.search_memories("user-1", "sister", preferences=preferences) == ""
        assert memory_service.ingest_diary_entry("user-1", "Dinner with my sister", "2026-12-20", preferences) is False
        assert memory_service.storing_problem("user-1", "Dinner with my sister", preferences) == NO_CLOUD
    assert mem0.embedder.seen == [] and mem0.model.asked == 0
    assert memory_service.get_all_memories("user-1") == [] and memory_service.delete_all_memories("user-1") is True  # these need neither


@pytest.mark.parametrize("address", ["https://api.openai.com/v1", "https://API.openai.com:443/v1"])
def test_openai_named_as_the_embedder_needs_a_key_too(mem0, monkeypatch, capfd, address):
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.setenv("EMBEDDING_BASE_URL", address)
    assert memory_service.ingest_diary_entry("user-1", "Dinner", "2026-12-20", {"ai_mode": "local"}) is False
    assert mem0.embedder.seen == []


def test_an_embedder_of_its_own_is_searched_without_a_cloud_model(mem0, monkeypatch, capfd):
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://embed-server:8081/v1")
    memory_service.search_memories("user-1", "sister", preferences={"ai_mode": "cloud"})
    assert mem0.embedder.seen == ["sister"]
    assert memory_service.ingest_diary_entry("user-1", "Dinner", "2026-12-20", {"ai_mode": "cloud"}) is False
    assert mem0.embedder.seen == ["sister"] and mem0.model.asked == 0  # the facts would go to the cloud
    assert memory_service.ingest_diary_entry("user-1", "Dinner", "2026-12-20", {"ai_mode": "local"}) is True


@pytest.mark.parametrize("variables", [{"OPENAI_BASE_URL": "http://gateway:4000/v1"}, {"EMBEDDING_API_KEY": "sk-embed"}])
def test_another_server_without_a_key_and_a_key_for_the_embedder_alone(mem0, monkeypatch, capfd, variables):
    monkeypatch.delenv("OPENAI_API_KEY")
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    assert memory_service.ingest_diary_entry("user-1", "Dinner", "2026-12-20", {"ai_mode": "local"}) is True
