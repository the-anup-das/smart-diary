"""Server settings: the environment file, overlaid by what the owner saved, and which host each key may reach."""
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models
import server_settings

OPENAI = "https://api.openai.com/v1"
ROUTER = "https://openrouter.ai/api/v1"
EMBEDDER = "http://embed-server:8081/v1"


@pytest.fixture(autouse=True)
def empty_environment(monkeypatch):
    for name in ("OPENAI_BASE_URL", "CHAT_MODEL", "OPENAI_API_KEY", "OPENAI_TIMEOUT", "LOCAL_LLM_BASE_URL", "LOCAL_LLM_MODEL",
                 "LOCAL_LLM_API_KEY", "USE_LOCAL_LLM", "LOCAL_LLM_FALLBACK", "LOCAL_LLM_TIMEOUT", "EMBEDDING_BASE_URL",
                 "EMBEDDING_MODEL", "EMBEDDING_DIMS", "EMBEDDING_API_KEY", "ALLOW_REGISTRATION", "CLOUD_PRICE_IN_PER_M",
                 "CLOUD_PRICE_OUT_PER_M", "JWT_SECRET"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def save(db_session):
    def save(unset=(), secrets=None, **settings):
        return server_settings.update(db_session, set_=settings, unset=list(unset), secrets=secrets or {}, user_id="user-1")
    return save


# ── The environment file ────────────────────────────────────────────────────

def test_defaults_without_an_environment():
    assert server_settings.current() == server_settings.ServerSettings(
        cloud_base_url=None, cloud_model="gpt-4o-mini", cloud_api_key=None, cloud_timeout_s=90.0,
        local_base_url="http://llm-server:8080/v1", local_model="smart-diary-slm", local_api_key=None,
        local_default=False, local_fallback=True, local_timeout_s=180.0,
        embedding_base_url=None, embedding_model="text-embedding-3-small", embedding_dims=None, embedding_api_key=None,
        allow_registration=True, price_in_per_m=None, price_out_per_m=None,
    )
    view = server_settings.public_view()
    assert view["sources"] == {**dict.fromkeys(server_settings.PUBLIC_KEYS, "default"), **dict.fromkeys(server_settings.SECRET_NAMES, "none")}
    assert view["environment"] == []


def test_every_value_can_come_from_the_environment(monkeypatch):
    for name, value in {
        "OPENAI_BASE_URL": f"{ROUTER}/", "CHAT_MODEL": "chat", "OPENAI_API_KEY": "sk-cloud", "OPENAI_TIMEOUT": "30",
        "LOCAL_LLM_BASE_URL": "http://nas:8080/v1/", "LOCAL_LLM_MODEL": "slm", "LOCAL_LLM_API_KEY": "sk-local",
        "USE_LOCAL_LLM": "true", "LOCAL_LLM_FALLBACK": "false", "LOCAL_LLM_TIMEOUT": "240",
        "EMBEDDING_BASE_URL": f"{EMBEDDER}/", "EMBEDDING_MODEL": "nomic", "EMBEDDING_DIMS": "768", "EMBEDDING_API_KEY": "sk-embed",
        "ALLOW_REGISTRATION": "false", "CLOUD_PRICE_IN_PER_M": "0.15", "CLOUD_PRICE_OUT_PER_M": "0.6",
    }.items():
        monkeypatch.setenv(name, value)
    assert server_settings.current() == server_settings.ServerSettings(
        cloud_base_url=ROUTER, cloud_model="chat", cloud_api_key="sk-cloud", cloud_timeout_s=30.0,
        local_base_url="http://nas:8080/v1", local_model="slm", local_api_key="sk-local",
        local_default=True, local_fallback=False, local_timeout_s=240.0,
        embedding_base_url=EMBEDDER, embedding_model="nomic", embedding_dims=768, embedding_api_key="sk-embed",
        allow_registration=False, price_in_per_m=0.15, price_out_per_m=0.6,
    )
    view = server_settings.public_view()
    names = [*server_settings.PUBLIC_KEYS, *server_settings.SECRET_NAMES]
    assert view["sources"] == dict.fromkeys(names, "environment")
    assert view["environment"] == names
    assert set(view["secrets"].values()) == {True}
    assert "sk-" not in json.dumps(view)


def test_a_blank_variable_is_not_a_value(monkeypatch):
    for name in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "EMBEDDING_DIMS", "ALLOW_REGISTRATION", "OPENAI_TIMEOUT"):
        monkeypatch.setenv(name, " ")
    s = server_settings.current()
    assert (s.cloud_base_url, s.cloud_api_key, s.embedding_dims, s.allow_registration, s.cloud_timeout_s) == (None, None, None, True, 90.0)


def test_a_blank_fallback_still_means_no_fallback(monkeypatch):
    """As before: otherwise an upgrade would start to send failed requests to the cloud."""
    monkeypatch.setenv("LOCAL_LLM_FALLBACK", "")
    assert server_settings.current().local_fallback is False
    assert server_settings.public_view()["sources"]["local_fallback"] == "environment"


@pytest.mark.parametrize("name, key, values, default", [
    ("OPENAI_TIMEOUT", "cloud_timeout_s", ("soon", "nan", "inf", "0", "-5"), 90.0),
    ("LOCAL_LLM_TIMEOUT", "local_timeout_s", ("soon", "nan", "inf", "0", "-5"), 180.0),
    ("EMBEDDING_DIMS", "embedding_dims", ("many", "7.5", "0"), None),
    ("CLOUD_PRICE_IN_PER_M", "price_in_per_m", ("free", "nan", "inf", "-1", "10001"), None),
    ("CLOUD_PRICE_OUT_PER_M", "price_out_per_m", ("free", "nan", "-inf", "-1", "10001"), None),
])
def test_an_unusable_number_counts_as_not_set_and_is_named_once(monkeypatch, capsys, name, key, values, default):
    for value in values:
        server_settings.reset()
        monkeypatch.setenv(name, value)
        for _ in range(2):
            assert getattr(server_settings.current(), key) == default
            view = server_settings.public_view()
            assert view["environment"] == [] and view["sources"].get(key, "default") == "default"
        [line] = capsys.readouterr().out.splitlines()
        assert name in line and value not in line.replace(name, "")


def test_settings_can_be_saved_beside_an_unusable_number(save, monkeypatch):
    monkeypatch.setenv("OPENAI_TIMEOUT", "soon")
    assert save(cloud_model="m").cloud_model == server_settings.current().cloud_model == "m"


# ── Saved values ────────────────────────────────────────────────────────────

def test_saved_value_wins_and_unset_falls_back(save, monkeypatch):
    monkeypatch.setenv("CHAT_MODEL", "env-model")
    assert server_settings.current().cloud_model == "env-model"
    assert save(cloud_model="saved-model").cloud_model == "saved-model"
    assert server_settings.current().cloud_model == "saved-model"
    assert server_settings.public_view()["sources"]["cloud_model"] == "saved"
    save(unset=["cloud_model"])
    assert server_settings.current().cloud_model == "env-model"
    assert server_settings.public_view()["sources"]["cloud_model"] == "environment"


def test_a_saved_no_wins_over_the_environment(save, monkeypatch):
    monkeypatch.setenv("USE_LOCAL_LLM", "true")
    save(local_default=False, price_in_per_m=0)
    assert server_settings.current().local_default is False
    assert server_settings.current().price_in_per_m == 0


def test_saved_values_survive_a_reload(save, db_session):
    save(cloud_base_url=f" {ROUTER}/ ", cloud_model=" m ", embedding_dims=768, price_in_per_m=0.5, allow_registration=False)
    saved = server_settings.current()
    server_settings.reset()
    assert server_settings.current().cloud_model == "gpt-4o-mini"
    assert server_settings.load(db_session) == server_settings.current() == saved
    assert (saved.cloud_base_url, saved.cloud_model, saved.embedding_dims, saved.price_in_per_m, saved.allow_registration) == (
        ROUTER, "m", 768, 0.5, False)
    assert {row.updated_by for row in db_session.query(models.ServerSetting)} == {"user-1"}


SAID = {  # the names on the page, not the ones in the code
    "cloud_base_url": "^Address must", "local_base_url": "^Address must", "embedding_base_url": "^Address must", "embedding_dims": "^Vector size must",
    "price_in_per_m": "^Input price per million tokens must", "price_out_per_m": "^Output price per million tokens must",
    "local_default": "^Use the local model by default must", "allow_registration": "^Allow new people to sign up must",
    "cloud_model": "^Model name must", "local_model": "^Model name must", "embedding_model": "^Model name must",
    "nonsense": "nonsense", "cloud_api_key": "cloud_api_key",  # no page sends these
}


@pytest.mark.parametrize("bad", [
    {"cloud_base_url": "ftp://x"}, {"cloud_base_url": "not a url"}, {"cloud_base_url": "http://"}, {"cloud_base_url": None},
    {"local_base_url": "http://box:port/v1"}, {"local_base_url": "http://two words/v1"}, {"local_base_url": "http://[::1/v1"},
    {"embedding_base_url": ""}, {"embedding_base_url": "https://name:password@host/v1"}, {"embedding_base_url": "https://host/v1?key=abc"},
    {"embedding_dims": 0}, {"embedding_dims": 8193}, {"embedding_dims": True}, {"embedding_dims": 7.5}, {"embedding_dims": "768"},
    {"price_in_per_m": -1}, {"price_out_per_m": 10001}, {"price_in_per_m": float("nan")}, {"price_in_per_m": True}, {"price_in_per_m": "1"},
    {"local_default": "yes"}, {"allow_registration": 1}, {"nonsense": 1}, {"cloud_api_key": "sk"},
    {"cloud_model": ""}, {"cloud_model": "  "}, {"local_model": "m" * 201}, {"embedding_model": 5},
])
def test_update_rejects_bad_values(save, db_session, bad):
    [key] = bad
    with pytest.raises(ValueError, match=SAID[key]):
        save(**{"price_out_per_m": 1, **bad})
    assert db_session.query(models.ServerSetting).count() == 0  # the good value beside it is not saved either
    assert server_settings.public_view()["sources"]["price_out_per_m"] == "default"


def test_the_limits_themselves_are_allowed(save):
    s = save(embedding_dims=8192, price_in_per_m=0, price_out_per_m=10000, cloud_model="m" * 200)
    assert (s.embedding_dims, s.price_in_per_m, s.price_out_per_m, len(s.cloud_model)) == (8192, 0, 10000, 200)


def test_unknown_names_are_refused(save):
    with pytest.raises(ValueError, match="^Unknown setting: nonsense$"):
        save(nonsense=1)
    with pytest.raises(ValueError, match="^Unknown setting: nonsense$"):
        save(unset=["nonsense"])
    with pytest.raises(ValueError, match="^Unknown secret: nonsense$"):
        save(secrets={"nonsense": "x"})


def test_nothing_is_saved_when_the_result_cannot_be_read_back(save, db_session, monkeypatch):
    save(cloud_model="before")

    def fail(db):
        raise RuntimeError("no connection")

    monkeypatch.setattr(server_settings, "_read", fail)
    with pytest.raises(RuntimeError):
        save(cloud_model="after")
    db_session.rollback()
    assert db_session.query(models.ServerSetting.value).scalar() == server_settings.current().cloud_model == "before"


def test_a_change_that_is_slow_to_finish_does_not_undo_a_later_one(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'settings.db').as_posix()}")
    models.Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False)
    first_is_saved, second_is_done = threading.Event(), threading.Event()

    def pause(db):
        first_is_saved.set()
        second_is_done.wait(0.5)

    def change(settings, after_commit=None):
        with session() as db:
            if after_commit:
                event.listen(db, "after_commit", after_commit)
            server_settings.update(db, set_=settings, unset=[], secrets={}, user_id="user-1")

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(change, {"cloud_model": "one"}, pause)
        assert first_is_saved.wait(5)
        second = pool.submit(change, {"local_model": "two"})
        second.add_done_callback(lambda _: second_is_done.set())
        first.result(), second.result()
    engine.dispose()
    assert (server_settings.current().cloud_model, server_settings.current().local_model) == ("one", "two")


# ── Secrets ─────────────────────────────────────────────────────────────────

def test_secret_is_stored_encrypted_and_never_in_the_public_view(save, db_session):
    save(secrets={"cloud_api_key": " sk-live-123 "})
    assert server_settings.current().cloud_api_key == "sk-live-123"
    stored = db_session.query(models.ServerSecret).one().ciphertext
    assert "sk-live-123" not in stored
    view = server_settings.public_view()
    assert view["secrets"] == {"cloud_api_key": True, "local_api_key": False, "embedding_api_key": False}
    assert "sk-live-123" not in json.dumps(view)


def test_printing_the_settings_does_not_show_a_key(save):
    settings = save(secrets={name: "sk-live-123" for name in server_settings.SECRET_NAMES})
    assert settings.local_api_key == "sk-live-123"
    assert "sk-live-123" not in repr(settings) + repr(server_settings._saved)


def test_secret_survives_a_reload(save, db_session):
    save(secrets={"cloud_api_key": "sk-live-123"})
    server_settings.reset()
    assert server_settings.current().cloud_api_key is None
    server_settings.load(db_session)
    assert server_settings.current().cloud_api_key == "sk-live-123"


def test_changed_jwt_secret_makes_the_key_unreadable_not_fatal(save, db_session, monkeypatch):
    save(secrets={"cloud_api_key": "sk-live-123"})
    monkeypatch.setenv("JWT_SECRET", "a-different-secret")
    server_settings.reset()
    server_settings.load(db_session)
    assert server_settings.current().cloud_api_key is None
    view = server_settings.public_view()
    assert view["unreadable"] == ["cloud_api_key"] and view["other_host"] == []
    assert view["secrets"]["cloud_api_key"] is False
    save(secrets={"cloud_api_key": "sk-again"})
    assert server_settings.current().cloud_api_key == "sk-again"
    assert server_settings.public_view()["unreadable"] == []


def test_removing_a_secret(save, db_session, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    save(secrets={"cloud_api_key": "sk-live-123"})
    assert server_settings.current().cloud_api_key == "sk-live-123"
    save(secrets={"cloud_api_key": None})
    assert server_settings.current().cloud_api_key == "sk-env"
    assert db_session.query(models.ServerSecret).count() == 0


@pytest.mark.parametrize("bad", ["", "   ", "x" * 501, 5, "sk-one\nsk-two", "sk-…"])
def test_a_bad_secret_is_refused_without_quoting_it(save, db_session, bad):
    with pytest.raises(ValueError, match="^API key must") as error:
        save(cloud_model="m", secrets={"cloud_api_key": bad})
    assert "sk-" not in str(error.value)
    assert db_session.query(models.ServerSetting).count() == 0


def key_state(name="cloud_api_key"):
    view = server_settings.public_view()
    return view["secrets"][name], view["sources"][name], name in view["environment"], name in view["other_host"]


def test_the_public_view_says_where_the_key_in_use_comes_from(save, monkeypatch):
    assert key_state() == (False, "none", False, False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    assert key_state() == (True, "environment", True, False)
    save(secrets={"cloud_api_key": "sk-saved"})
    assert key_state() == (True, "saved", True, False)
    save(cloud_base_url=ROUTER)  # neither key belongs there
    assert key_state() == (False, "none", True, True)
    save(secrets={"cloud_api_key": "sk-or"})
    save(unset=["cloud_base_url"])  # the saved key belongs to the other address, the environment's to this one
    assert key_state() == (True, "environment", True, True)


def test_an_environment_key_stands_in_for_one_that_cannot_be_read(save, db_session, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    save(secrets={"cloud_api_key": "sk-saved"})
    monkeypatch.setenv("JWT_SECRET", "a-different-secret")
    server_settings.load(db_session)
    assert server_settings.current().cloud_api_key == "sk-env"
    assert key_state() == (True, "environment", True, False)
    assert server_settings.public_view()["unreadable"] == ["cloud_api_key"]


@pytest.mark.parametrize("embedder", [OPENAI, EMBEDDER])
def test_the_view_says_when_an_embedder_is_sent_the_cloud_key(monkeypatch, embedder):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    monkeypatch.setenv("EMBEDDING_BASE_URL", embedder)
    assert server_settings.current().embedding_api_key == "sk-env"
    assert key_state("embedding_api_key") == (True, "cloud", False, False)


def test_the_view_says_when_a_saved_embedder_is_sent_the_saved_cloud_key(save):
    save(cloud_base_url=ROUTER, embedding_base_url=f"{ROUTER}/embed", secrets={"cloud_api_key": "sk-or"})
    assert server_settings.current().embedding_api_key == "sk-or"
    assert key_state("embedding_api_key") == (True, "cloud", False, False)


def test_when_the_cloud_provider_embeds_the_view_is_about_the_embedders_own_key(save, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    assert server_settings.current().embedding_api_key == "sk-env"
    assert key_state("embedding_api_key") == (False, "none", False, False)
    save(secrets={"embedding_api_key": "sk-embed"})
    assert key_state("embedding_api_key") == (True, "saved", False, False)


def test_the_view_names_what_the_environment_sets_under_a_saved_value(save, monkeypatch):
    monkeypatch.setenv("CHAT_MODEL", "env-model")
    monkeypatch.setenv("EMBEDDING_MODEL", " ")
    save(cloud_model="saved-model", local_model="saved-model")
    view = server_settings.public_view()
    assert view["environment"] == ["cloud_model"]
    assert view["sources"]["cloud_model"] == view["sources"]["local_model"] == "saved"


@pytest.mark.parametrize("address, shown", [
    ("https://me:hunter2@proxy.example/v1", "https://proxy.example/v1"),
    ("https://proxy.example:8443/v1?key=hunter2", "https://proxy.example:8443/v1"),
    ("https://proxy.example/v1#hunter2", "https://proxy.example/v1"),
    ("https://me:hunter2@proxy.example/v1?key=hunter2@x#hunter2", "https://proxy.example/v1"),
    ("https://me:hunter2/@proxy.example/v1", "proxy.example/v1"),  # cannot be read as an address
    ("proxy.example/v1?key=hunter2", "proxy.example/v1"),
    ("http://llm-server:8080/v1", "http://llm-server:8080/v1"),
])
def test_only_the_plain_part_of_an_environment_address_is_shown(monkeypatch, address, shown):
    monkeypatch.setenv("OPENAI_BASE_URL", address)
    assert server_settings.current().cloud_base_url == address
    assert server_settings.public_view()["settings"]["cloud_base_url"] == shown


# ── A key goes only to the host it was entered for ──────────────────────────

ADDRESS_OF = {"cloud_api_key": "cloud_base_url", "local_api_key": "local_base_url", "embedding_api_key": "embedding_base_url"}


@pytest.mark.parametrize("secret, address", ADDRESS_OF.items())
def test_a_saved_key_stays_with_its_host(save, secret, address):
    def key():
        return getattr(server_settings.current(), secret)

    save(**{address: "http://one.example/v1"}, secrets={secret: "sk-one"})
    save(**{address: "http://ONE.example/other/path"})
    assert key() == "sk-one"

    for other in ("http://two.example/v1", "http://one.example:8080/v1", "https://one.example/v1", "http://one.example.evil.example/v1"):
        save(**{address: other})
        view = server_settings.public_view()
        assert key() is None
        assert (view["secrets"][secret], view["other_host"], view["unreadable"]) == (False, [secret], [])

    save(**{address: "http://one.example:80/v1"})
    assert key() == "sk-one"
    assert server_settings.public_view()["secrets"][secret] is True and server_settings.public_view()["other_host"] == []


def test_the_scheme_belongs_to_the_host_of_a_key(save):
    save(cloud_base_url="https://proxy.example:8443/v1", secrets={"cloud_api_key": "sk-1"})
    assert save(cloud_base_url="http://proxy.example:8443/v1").cloud_api_key is None
    assert save(cloud_base_url="https://proxy.example:8443/v2").cloud_api_key == "sk-1"


@pytest.mark.parametrize("address", ["http://büro_pc:8080/v1", "http://box:808O/v1", "http://box:99999/v1", "http://[::1/v1", "http:///v1", "http://a box/v1"])
def test_an_address_that_the_http_library_refuses_is_not_saved(save, address):
    with pytest.raises(ValueError, match="^Address must start with http:// or https:// and name a server.$"):
        save(local_base_url=address)


@pytest.mark.parametrize("address", ["http://bücher.example/v1", "http://buero_pc:8080/v1", "http://[::1]:8080/v1", "http://192.168.1.10:8080"])
def test_unusual_addresses_that_work_are_saved(save, address):
    assert save(local_base_url=address).local_base_url == address


@pytest.mark.parametrize("address", ["http://me:12/secret@box:8080/v1", "http://secret/12@box/v1"])
def test_a_login_with_a_slash_is_not_saved_as_an_address(save, address):
    with pytest.raises(ValueError, match="must not contain a password"):
        save(local_base_url=address)


def test_key_for_an_address_that_is_not_in_force(save, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    save(local_base_url="http://nas:8080/v1", secrets={"local_api_key": "sk-nas"})
    save(cloud_base_url=ROUTER, local_base_url="http://box:8080/v1")
    assert server_settings.current().cloud_api_key is None and server_settings.current().local_api_key is None
    key_for = server_settings.key_for
    assert key_for("cloud_api_key", OPENAI) == key_for("cloud_api_key", None) == "sk-env"
    assert key_for("local_api_key", "http://NAS:8080/other") == "sk-nas"
    assert key_for("local_api_key", "http://nas:9090/v1") is None and key_for("cloud_api_key", "http://api.openai.com/v1") is None


def test_key_for_is_the_key_that_saving_the_address_would_use(save, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    monkeypatch.setenv("EMBEDDING_BASE_URL", EMBEDDER)
    addresses = {"cloud_api_key": "cloud_base_url", "local_api_key": "local_base_url", "embedding_api_key": "embedding_base_url"}
    save(cloud_base_url=ROUTER, secrets={"cloud_api_key": "sk-router", "local_api_key": "sk-local"})
    for name, setting in addresses.items():
        for address in (OPENAI, ROUTER, EMBEDDER, "http://llm-server:8080/v1", "http://elsewhere:1/v1"):
            expected = server_settings.key_for(name, address)
            saved = save(**{setting: address})
            assert getattr(saved, name) == expected, (name, address)
            save(unset=[] if setting == "cloud_base_url" else [setting], cloud_base_url=ROUTER)


def test_a_key_belongs_to_the_address_saved_with_it(save, db_session):
    save(cloud_base_url="http://old.example/v1")
    save(cloud_base_url=ROUTER, secrets={"cloud_api_key": "sk-or"})
    assert server_settings.current().cloud_api_key == "sk-or"
    assert db_session.query(models.ServerSecret).one().host == "https://openrouter.ai:443"
    save(unset=["cloud_base_url"], secrets={"cloud_api_key": "sk-openai"})
    assert server_settings.current().cloud_api_key == "sk-openai"
    assert db_session.query(models.ServerSecret).one().host == "https://api.openai.com:443"


@pytest.mark.parametrize("environment, secret, address", [
    ({"OPENAI_API_KEY": "sk-env"}, "cloud_api_key", OPENAI),
    ({"OPENAI_API_KEY": "sk-env", "OPENAI_BASE_URL": "http://box:1234/v1"}, "cloud_api_key", "http://box:1234/v2"),
    ({"LOCAL_LLM_API_KEY": "sk-env"}, "local_api_key", "http://llm-server:8080/v1"),
    ({"LOCAL_LLM_API_KEY": "sk-env", "LOCAL_LLM_BASE_URL": "http://nas:8080/v1"}, "local_api_key", "http://nas:8080/v2"),
    ({"EMBEDDING_API_KEY": "sk-env", "EMBEDDING_BASE_URL": EMBEDDER}, "embedding_api_key", "http://embed-server:8081/v2"),
])
def test_an_environment_key_stays_with_the_environments_host(save, monkeypatch, environment, secret, address):
    def key():
        return getattr(server_settings.current(), secret)

    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    assert key() == "sk-env"
    save(**{ADDRESS_OF[secret]: ROUTER})
    assert key() is None
    save(**{ADDRESS_OF[secret]: address})  # the environment's own host, saved
    assert key() == "sk-env"
    save(unset=[ADDRESS_OF[secret]])
    assert key() == "sk-env"


def test_a_saved_key_for_another_host_gives_way_to_the_environments(save, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    save(cloud_base_url=ROUTER, secrets={"cloud_api_key": "sk-or"})
    save(unset=["cloud_base_url"])
    assert server_settings.current().cloud_api_key == "sk-env"
    assert server_settings.public_view()["other_host"] == ["cloud_api_key"]


# ── The embedder ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("environment, address, key", [
    ({}, None, None),
    ({"OPENAI_API_KEY": "sk-cloud"}, None, "sk-cloud"),
    ({"OPENAI_API_KEY": "sk-cloud", "OPENAI_BASE_URL": ROUTER}, ROUTER, "sk-cloud"),
    ({"OPENAI_API_KEY": "sk-cloud", "EMBEDDING_BASE_URL": EMBEDDER}, EMBEDDER, "sk-cloud"),
    ({"OPENAI_API_KEY": "sk-cloud", "EMBEDDING_BASE_URL": EMBEDDER, "EMBEDDING_API_KEY": "sk-embed"}, EMBEDDER, "sk-embed"),
    ({"OPENAI_API_KEY": "sk-cloud", "OPENAI_BASE_URL": ROUTER, "EMBEDDING_API_KEY": "sk-embed"}, ROUTER, "sk-embed"),
])
def test_with_nothing_saved_the_embedder_is_as_before(monkeypatch, environment, address, key):
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    assert server_settings.current().embedder_endpoint() == (address, key)
    assert server_settings.current().embedding_api_key == key


def test_without_its_own_address_the_embedder_is_the_cloud_provider(save, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-env-embed")
    save(cloud_base_url=ROUTER, secrets={"cloud_api_key": "sk-or"})
    assert server_settings.current().embedding_base_url is None
    assert server_settings.current().embedder_endpoint() == (ROUTER, "sk-or")
    save(secrets={"cloud_api_key": None})
    assert server_settings.current().embedder_endpoint() == (ROUTER, None)


def test_a_saved_embedder_gets_the_cloud_key_only_on_the_same_host(save, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    save(embedding_base_url=EMBEDDER)
    assert server_settings.current().embedder_endpoint() == (EMBEDDER, None)
    save(embedding_base_url=OPENAI)
    assert server_settings.current().embedder_endpoint() == (OPENAI, "sk-env")
    save(cloud_base_url=ROUTER, secrets={"cloud_api_key": "sk-or"})
    assert server_settings.current().embedder_endpoint() == (OPENAI, None)


def test_the_environments_embedder_keeps_its_key_when_a_cloud_provider_is_saved(save, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    monkeypatch.setenv("EMBEDDING_BASE_URL", EMBEDDER)
    save(cloud_base_url=ROUTER, secrets={"cloud_api_key": "sk-or"})
    assert server_settings.current().embedder_endpoint() == (EMBEDDER, "sk-env")


def test_saving_the_environments_embedder_address_keeps_its_key(save, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    monkeypatch.setenv("EMBEDDING_BASE_URL", EMBEDDER)
    save(embedding_base_url=EMBEDDER, cloud_base_url=ROUTER, secrets={"cloud_api_key": "sk-or"})
    assert server_settings.current().embedder_endpoint() == (EMBEDDER, "sk-env")
    save(embedding_base_url="http://elsewhere:8081/v1")
    assert server_settings.current().embedder_endpoint() == ("http://elsewhere:8081/v1", None)
    assert key_state("embedding_api_key") == (False, "none", False, False)


def test_a_cloud_address_on_the_embedders_host_does_not_take_its_key(save, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    monkeypatch.setenv("EMBEDDING_BASE_URL", EMBEDDER)
    save(cloud_base_url="http://embed-server:8081/chat/v1")
    assert server_settings.current().cloud_api_key is None
    assert server_settings.current().embedder_endpoint() == (EMBEDDER, "sk-env")
    assert key_state("embedding_api_key") == (True, "cloud", False, False)


def test_a_key_for_the_embedders_own_server_does_not_follow_it_to_the_cloud(save):
    save(embedding_base_url=EMBEDDER, secrets={"embedding_api_key": "sk-embed", "cloud_api_key": "sk-cloud"})
    assert server_settings.current().embedder_endpoint() == (EMBEDDER, "sk-embed")
    save(unset=["embedding_base_url"])
    assert server_settings.current().embedder_endpoint() == (None, "sk-cloud")
    view = server_settings.public_view()
    assert view["secrets"]["embedding_api_key"] is False and view["other_host"] == ["embedding_api_key"]


# ── The keys from the example files ─────────────────────────────────────────

EXAMPLES = ["sk-proj-...", "sk-proj-your-key-here"]
KEY_VARIABLES = {"cloud_api_key": "OPENAI_API_KEY", "local_api_key": "LOCAL_LLM_API_KEY", "embedding_api_key": "EMBEDDING_API_KEY"}


@pytest.mark.parametrize("example", [*EXAMPLES, f"  {EXAMPLES[0]} "])
@pytest.mark.parametrize("secret", KEY_VARIABLES)
def test_an_example_key_counts_as_not_set(monkeypatch, capsys, secret, example):
    monkeypatch.setenv(KEY_VARIABLES[secret], example)
    for _ in range(2):
        view = server_settings.public_view()
        assert getattr(server_settings.current(), secret) is None and server_settings.key_for(secret, None) is None
        assert view["sources"][secret] == "none" and view["secrets"][secret] is False and secret not in view["environment"]
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and KEY_VARIABLES[secret] in out and "example" in out  # said once


def test_an_example_key_does_not_go_with_the_environments_embedder(monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", EXAMPLES[0])
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://embed:8081/v1")
    assert server_settings.current().embedding_api_key is None


@pytest.mark.parametrize("key", ["sk-proj-abc...", "sk-proj-....", "sk-proj-", "my-sk-proj-...", "SK-PROJ-..."])
def test_only_exactly_these_texts_are_examples(monkeypatch, capsys, key):
    monkeypatch.setenv("OPENAI_API_KEY", key)
    assert server_settings.current().cloud_api_key == key and capsys.readouterr().out == ""


def test_the_example_files_hold_no_other_key():
    root = Path(__file__).resolve().parents[2]
    for name in (".env.example", "deployment/omv/notebook.env.example"):
        keys = re.findall(r"^(?:OPENAI|LOCAL_LLM|EMBEDDING)_API_KEY=(.*)$", (root / name).read_text(encoding="utf-8"), re.MULTILINE)
        assert keys and all(key.strip().strip('"') in ("", *EXAMPLES) for key in keys), name
