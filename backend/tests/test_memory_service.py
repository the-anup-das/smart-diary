"""The memory library's configuration: which addresses and keys it gets, whatever is in the environment."""
import os
import subprocess
import sys

import pytest
from mem0.configs.embeddings.base import BaseEmbedderConfig
from mem0.embeddings.openai import OpenAIEmbedding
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
        return [(str(part.client.base_url).rstrip("/"), part.client.api_key) for part in (llm, embedder)]

    monkeypatch.setattr(memory_service.Memory, "from_config", from_config)
    return memory_service.get_memory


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
