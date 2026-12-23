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
from qdrant_client import QdrantClient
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
    monkeypatch.setattr(memory_service, "QdrantClient", lambda **options: QdrantClient(":memory:"))
    monkeypatch.setattr(memory_service, "_ask_size", lambda *asked: 3)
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


def test_it_is_not_said_while_nothing_is_sent_there(monkeypatch, capsys):
    monkeypatch.setattr(memory_service, "_warned_external_embedder", False)
    memory_service.build_mem0_config({"ai_mode": "local"})
    assert capsys.readouterr().out == ""


def test_a_failure_does_not_log_the_key(save, monkeypatch, capsys):
    save({}, {"cloud_api_key": "sk-secret"})
    monkeypatch.setattr(memory_service, "QdrantClient", lambda **options: QdrantClient(":memory:"))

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


# ── A memory for every vector size ──────────────────────────────────────────

OWN = "http://embed:8081/v1"
NOMIC, NOMIC_3, NOMIC_5 = "diary_memories_nomic", "diary_memories_nomic__3", "diary_memories_nomic__5"


@pytest.fixture()
def nomic(mem0, monkeypatch):
    """An embedder of one's own whose size nobody has set. `embedder.sized` are the times it was asked for its size."""
    monkeypatch.setenv("EMBEDDING_MODEL", "nomic")
    monkeypatch.setenv("EMBEDDING_BASE_URL", OWN)
    monkeypatch.delenv("EMBEDDING_DIMS")
    mem0.model.answer = None  # one fact for each entry
    return mem0


def remember(text="Dinner"):
    return memory_service.ingest_diary_entry("user-1", text, "2026-12-20", {})


def collections(store):
    return {c.name for c in store.get_collections().collections if not c.name.endswith("_entities")}


def set_size(monkeypatch, mem0, dims):
    monkeypatch.setenv("EMBEDDING_DIMS", str(dims))
    mem0.embedder.dims = dims


def restart():
    memory_service._sizes.clear()
    memory_service.reset_clients()


def test_the_size_is_learned_before_the_first_entry_is_stored(nomic):
    assert remember() is True and remember("Lunch") is True
    memory_service.open_memory({}).mem0.entity_store  # mem0 makes the one for names when it needs it
    assert size(nomic.store, NOMIC) == size(nomic.store, f"{NOMIC}_entities") == 3 and collections(nomic.store) == {NOMIC}
    assert nomic.embedder.sized == [(("nomic", None, OWN), "sk-secret")]  # once, with what the environment file pairs with it


@pytest.mark.parametrize("model, plain", [("nomic", NOMIC), ("text-embedding-3-small", "diary_memories")])
def test_an_unusable_collection_from_before_is_left_alone(nomic, monkeypatch, model, plain):
    """It was made with a guessed size, so nothing could be stored in it."""
    monkeypatch.setenv("EMBEDDING_MODEL", model)
    fill(nomic.store, plain, 1536)
    assert remember() is True
    assert collections(nomic.store) == {plain, f"{plain}__3"} and memory_service.count_memories("user-1") == 1


def test_openais_own_model_is_not_asked(mem0, monkeypatch, capfd):
    """Its size is known, and so is one that is set for another model there."""
    monkeypatch.delenv("EMBEDDING_DIMS")
    memory_service.open_memory()
    assert size(mem0.store, "diary_memories") == 1536
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-large")
    monkeypatch.setenv("EMBEDDING_DIMS", "256")
    memory_service.open_memory()
    assert size(mem0.store, "diary_memories_text_embedding_3_large") == 256 and mem0.embedder.sized == []


def test_what_a_server_returns_counts_more_than_what_is_set(nomic, monkeypatch):
    monkeypatch.setenv("EMBEDDING_DIMS", "8")
    assert problem() is None and remember() is True and size(nomic.store, NOMIC) == 3
    restart()
    assert memory_service.count_memories("user-1") == 1  # before it is asked again


def test_an_embedder_that_may_not_be_asked_is_not(nomic, monkeypatch, capfd):
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.setenv("EMBEDDING_BASE_URL", "https://api.openai.com/v1")
    assert memory_service.open_memory({"ai_mode": "local"}) is None and memory_service.count_memories("user-1") == 0
    assert nomic.embedder.sized == [] and collections(nomic.store) == set()


def test_without_an_answer_no_collection_is_made_and_nobody_waits_twice(nomic, monkeypatch, capfd):
    now = [1000.0]
    monkeypatch.setattr(memory_service.time, "monotonic", lambda: now[0])
    nomic.embedder.dims = 0
    assert remember() is False and memory_service.search_memories("user-1", "sister") == ""
    assert problem() == "the embedding model did not answer." and collections(nomic.store) == set()
    assert len(nomic.embedder.sized) == 1
    nomic.embedder.dims = 3
    now[0] += 59
    assert remember() is False
    now[0] += 2
    assert remember() is True and size(nomic.store, NOMIC) == 3 and len(nomic.embedder.sized) == 2


@pytest.mark.parametrize("change", [memory_service.reset_clients, memory_service.learn_size_again])
def test_after_a_change_of_settings_and_for_a_rebuild_it_is_asked_at_once(nomic, capfd, change):
    nomic.embedder.dims = 0
    assert remember() is False
    nomic.embedder.dims = 3
    change()
    assert remember() is True


def test_asking_again_keeps_what_was_known_until_there_is_an_answer(nomic, monkeypatch):
    remember()
    _, before = memory_service.build_mem0_config({})
    during = []
    monkeypatch.setattr(memory_service, "_ask_size", lambda *asked: during.append(memory_service.build_mem0_config({})[1]) or None)
    memory_service.learn_size_again()
    assert during == [before] and memory_service.build_mem0_config({})[1] == before and remember("Lunch") is True


def test_another_size_starts_a_memory_of_its_own_and_going_back_finds_the_first(nomic, monkeypatch):
    found = {}
    for step, dims in enumerate((3, 5, 3, 5)):
        set_size(monkeypatch, nomic, dims)
        assert problem() is None and remember(f"Entry {step}") is True
        found[step] = memory_service.count_memories("user-1")
    assert collections(nomic.store) == {NOMIC, NOMIC_5} and found == {0: 1, 1: 1, 2: 2, 3: 2}


def test_an_existing_memory_of_the_right_size_keeps_its_name(nomic):
    fill(nomic.store, NOMIC, 3, "user-1")
    assert remember() is True and collections(nomic.store) == {NOMIC} and memory_service.count_memories("user-1") == 2


def test_two_models_never_share_a_memory(nomic, monkeypatch):
    """One has the size of the other in its name."""
    fill(nomic.store, NOMIC, 1536)
    assert remember("from nomic") is True
    monkeypatch.setenv("EMBEDDING_MODEL", "nomic-3")
    assert remember("from nomic-3") is True
    assert facts(nomic.store, "user-1", NOMIC_3) == [("Fact: from nomic", "2026-12-20")]
    assert facts(nomic.store, "user-1", "diary_memories_nomic_3") == [("Fact: from nomic-3", "2026-12-20")]


def test_no_model_name_makes_the_separator():
    names = ["nomic--768", "nomic__768", "a" * 39 + "-_768", "__768", "Größe 768", "x" * 38 + "--768"]
    assert not any("__" in memory_service._collection_name(name) for name in names)


def test_counting_asks_the_embedder_nothing(nomic, capfd):
    """The page asks for the number again and again, and the embedder can be away."""
    assert memory_service.count_memories("user-1") == 0
    fill(nomic.store, NOMIC, 3, "user-1")
    assert memory_service.count_memories("user-1") == 1
    fill(nomic.store, NOMIC_5, 5, "user-1", "user-1", count=2)
    assert memory_service.count_memories("user-1") == 4 and nomic.embedder.sized == []  # the one made later
    remember()
    assert memory_service.count_memories("user-1") == 2  # now it is known which


def test_a_deletion_covers_the_memory_in_use_and_an_account_all_of_them(nomic, monkeypatch):
    for dims in (3, 5):
        set_size(monkeypatch, nomic, dims)
        remember()
    assert memory_service.delete_all_memories("user-1") is True
    assert len(facts(nomic.store, "user-1", NOMIC)) == 1 and facts(nomic.store, "user-1", NOMIC_5) == []
    remember()
    monkeypatch.setattr(memory_service, "_forgotten", set())
    assert memory_service.forget_person("user-1") is True
    assert facts(nomic.store, "user-1", NOMIC) == facts(nomic.store, "user-1", NOMIC_5) == []


def test_a_size_that_openai_does_not_return_is_said(mem0, monkeypatch):
    monkeypatch.setenv("EMBEDDING_DIMS", "8")
    assert problem() == "the vector size is not the one of the embedding model. The owner can correct it under Settings, Server, Memory indexing."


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
