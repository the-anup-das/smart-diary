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
from tests.in_process_memory import facts, fill, install, size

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


def test_local_mode_says_once_how_to_keep_the_memory_local_too(built, monkeypatch, capsys):
    monkeypatch.setattr(memory_service, "_warned_external_embedder", False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    built({"ai_mode": "local"})
    built({"ai_mode": "local", "local_llm_fallback": False})
    out = capsys.readouterr().out
    assert out.count("under Settings, Server") == 1 and "EMBEDDING_BASE_URL" in out
    assert "docker compose" not in out  # not every setup has the embedder that comes with Notebook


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

@pytest.fixture()
def mem0(monkeypatch):
    """A real mem0 client with the app's own configuration. Nothing is contacted."""
    parts = install(monkeypatch)
    parts.model.answer = '{"memory": [{"text": "Has a sister"}, {"text": "Fears heights"}]}'
    parts.files = []
    monkeypatch.setenv("EMBEDDING_DIMS", "3")
    monkeypatch.setattr(main, "SQLiteManager", lambda path: parts.files.append(path) or SQLiteManager(path))
    yield parts
    memory_service.reset_clients()


def ingest():
    return memory_service.ingest_diary_entry("user-1", "Dinner with my sister", "2026-12-20")


def test_an_entry_that_was_stored(mem0):
    assert ingest() is True
    assert facts(mem0.store) == [("Fears heights", "2026-12-20"), ("Has a sister", "2026-12-20")]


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
    assert ingest() is True and facts(mem0.store) == []


@pytest.mark.parametrize("failure", ["store missing", "embedder", "model", "unreadable answer", "one fact not embedded", "insert"])
def test_an_entry_that_was_not_stored_is_reported(mem0, monkeypatch, capfd, failure):
    """mem0 raises for some of these. For the others it writes to its log and returns as if all were well."""
    if failure == "store missing":
        monkeypatch.setattr(memory_service, "open_memory", lambda preferences: None)
    elif failure == "embedder":
        mem0.embedder.failing = ("Dinner",)
    elif failure == "model":
        mem0.model.answer = RuntimeError("401 for key sk-secret")
    elif failure == "unreadable answer":
        mem0.model.answer = "I cannot help with that"
    elif failure == "one fact not embedded":
        mem0.embedder.failing = ("heights",)
    elif failure == "insert":
        monkeypatch.setattr(mem0.store, "upsert", lambda **kwargs: (_ for _ in ()).throw(RuntimeError("wrong vector size")))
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


def test_all_memories_are_counted_and_deleted_however_many_there_are(mem0):
    fill(mem0.store, "diary_memories", 3, "user-1", "user-2", count=250)
    fill(mem0.store, "diary_memories_entities", 3, "user-1", "user-2")
    fill(mem0.store, "diary_memories_nomic", 3, "user-1")
    assert memory_service.count_memories("user-1") == 250
    assert memory_service.delete_all_memories("user-1") is True
    assert memory_service.count_memories("user-1") == 0 and memory_service.count_memories("user-2") == 250
    assert len(facts(mem0.store, "user-1", "diary_memories_entities")) == 0 and len(facts(mem0.store, "user-2", "diary_memories_entities")) == 1
    assert len(facts(mem0.store, "user-1", "diary_memories_nomic")) == 1  # another embedder's


def test_counting_creates_nothing(mem0, monkeypatch, capsys):
    assert memory_service.count_memories("user-1") == 0
    assert mem0.store.get_collections().collections == []

    def unreachable(**options):
        raise ConnectionError("refused")

    monkeypatch.setattr(memory_service, "QdrantClient", unreachable)
    assert memory_service.count_memories("user-1") is None
    assert memory_service.delete_all_memories("user-1") is False


def problem(text="Dinner with my sister", preferences=None):
    return memory_service.storing_problem(memory_service.open_memory(preferences), text, preferences)


def test_before_a_rebuild_every_part_is_tried(mem0):
    assert problem("Dinner " * 1000) is None
    assert facts(mem0.store) == [] and mem0.model.asked == 1
    assert len(mem0.embedder.seen) == 1 and mem0.embedder.seen[0].startswith("Dinner") and len(mem0.embedder.seen[0]) <= 1000


@pytest.mark.parametrize("failure, expected", [
    ("missing", "the memory store cannot be reached."), ("embedder", "the embedding model did not answer."),
    ("store", "the memory store cannot be reached."), ("model", "the model did not answer."),
])
def test_what_stands_in_the_way_of_a_rebuild(mem0, monkeypatch, capfd, failure, expected):
    mem0.embedder.failing = ("Dinner",) if failure == "embedder" else ()
    if failure == "model":
        mem0.model.answer = RuntimeError("401 for key sk-secret")
    memory = memory_service.open_memory()
    if failure == "missing":
        memory = None
    if failure == "store":
        monkeypatch.setattr(mem0.store, "get_collection", lambda name: (_ for _ in ()).throw(ConnectionError("gone")))
    assert memory_service.storing_problem(memory, "Dinner with my sister") == expected
    out, err = capfd.readouterr()
    assert "sk-secret" not in out + err


# ── A collection of another vector size ─────────────────────────────────────

def test_an_empty_collection_of_another_size_is_made_again(mem0, monkeypatch):
    """The first use makes a collection before it is known what the embedder returns, unless its size is set."""
    monkeypatch.delenv("EMBEDDING_DIMS")
    memory_service.open_memory().mem0.entity_store
    assert size(mem0.store, "diary_memories") == size(mem0.store, "diary_memories_entities") == 1536
    assert problem() is None
    assert size(mem0.store, "diary_memories") == size(mem0.store, "diary_memories_entities") == 3
    assert ingest() is True and len(facts(mem0.store)) == 2


def test_the_collection_for_names_gets_the_same_size(mem0, monkeypatch):
    monkeypatch.delenv("EMBEDDING_DIMS")
    assert problem() is None
    assert size(mem0.store, "diary_memories_entities") == 3


@pytest.mark.parametrize("whose", ["user-1", "user-2"])
def test_a_collection_of_another_size_that_holds_memories_stays(mem0, whose):
    fill(mem0.store, "diary_memories", 5, whose)
    assert problem() == "the memory was made with another vector size. Correct it under Server, Memory indexing."
    assert size(mem0.store, "diary_memories") == 5 and len(facts(mem0.store, whose)) == 1


def test_a_probe_that_fails_makes_nothing_again(mem0, monkeypatch, capfd):
    monkeypatch.delenv("EMBEDDING_DIMS")
    mem0.model.answer = RuntimeError("down")
    assert problem() == "the model did not answer." and size(mem0.store, "diary_memories") == 1536


@pytest.mark.parametrize("variable", ["LOCAL_LLM_BASE_URL", "EMBEDDING_BASE_URL"])
def test_nothing_is_sent_to_an_address_the_app_cannot_use(mem0, monkeypatch, capfd, variable):
    """The HTTP library is less strict, so mem0 would send to some of them."""
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://box:8080/v1")
    monkeypatch.setenv(variable, "http://box:8080/v 1")
    local = {"ai_mode": "local"}
    assert memory_service.ingest_diary_entry("user-1", "Dinner with my sister", "2026-12-20", local) is False
    expected = "the address of the model cannot be used." if variable == "LOCAL_LLM_BASE_URL" else "the address of the embedding model cannot be used."
    assert problem("Dinner with my sister", local) == expected
    assert memory_service.search_memories("user-1", "sister", preferences=local) == ""
    assert mem0.embedder.seen == []


NO_CLOUD = "no cloud model is configured on this server."


def test_nothing_is_sent_while_no_cloud_model_is_configured(mem0, monkeypatch, capfd):
    monkeypatch.delenv("OPENAI_API_KEY")
    for preferences in ({"ai_mode": "cloud"}, {"ai_mode": "local"}):  # the embedder is the cloud provider in both
        assert memory_service.search_memories("user-1", "sister", preferences=preferences) == ""
        assert memory_service.ingest_diary_entry("user-1", "Dinner with my sister", "2026-12-20", preferences) is False
        assert problem("Dinner with my sister", preferences) == NO_CLOUD
    assert mem0.embedder.seen == [] and mem0.model.asked == 0
    assert memory_service.count_memories("user-1") == 0 and memory_service.delete_all_memories("user-1") is True  # these need neither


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


@pytest.mark.parametrize("host", ["", "  "])
def test_an_empty_store_address_switches_the_memory_off(mem0, monkeypatch, capfd, host):
    monkeypatch.setenv("QDRANT_HOST", host)
    monkeypatch.setenv("QDRANT_PORT", host)
    monkeypatch.setattr(memory_service.Memory, "from_config", lambda config: pytest.fail("no client is built"))
    monkeypatch.setattr(memory_service, "QdrantClient", lambda **options: pytest.fail("no store is asked"))
    assert memory_service.get_memory() is None and memory_service.open_memory() is None
    assert memory_service.search_memories("user-1", "sister") == "" and ingest() is False
    assert memory_service.count_memories("user-1") is None
    assert problem() == "long-term memory is switched off on this server."
    assert mem0.embedder.seen == [] and mem0.model.asked == 0
    assert capfd.readouterr().out == ""  # it was chosen, so it is no news on every request


def test_without_the_variable_the_store_is_called_qdrant(monkeypatch):
    monkeypatch.delenv("QDRANT_HOST", raising=False)
    assert memory_service.build_mem0_config({})[0]["vector_store"]["config"]["host"] == "qdrant" and not memory_service.is_off()
