"""What runs once when the app starts: an owner, the saved settings, and the owner's old local address."""
import os
import subprocess
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import models
import server_settings
from llm_router import resolve_route
from startup import adopt_legacy_local_prefs, run_startup

BOX = "http://box:8080/v1"
OLD_CHOICE = {"ai_mode": "local", "local_llm_base_url": BOX, "local_llm_model": "slm"}


@pytest.fixture(autouse=True)
def empty_environment(monkeypatch):
    for name in ("OWNER_EMAIL", "LOCAL_LLM_FALLBACK", "LOCAL_LLM_TIMEOUT", "OPENAI_BASE_URL", "OPENAI_API_KEY", "USE_LOCAL_LLM", "LOCAL_LLM_BASE_URL", "LOCAL_LLM_MODEL", "LOCAL_LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def new_session(tmp_path):
    """Sessions with a connection each, so that one sees only what another has committed."""
    engine = create_engine(f"sqlite:///{(tmp_path / 'diary.db').as_posix()}")
    models.Base.metadata.create_all(bind=engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False)
    engine.dispose()


@pytest.fixture()
def db_session(new_session):
    with new_session() as session:
        yield session


def add_user(db, name, role="member", **preferences):
    db.add(models.User(id=f"user-{name}", email=f"{name}@x.io", password="x", name=name, role=role, preferences=preferences))
    db.commit()


# ── The owner's old address ─────────────────────────────────────────────────

def test_owners_local_address_is_adopted_once(db_session):
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    assert adopt_legacy_local_prefs(db_session) is True
    assert server_settings.current().local_base_url == BOX and server_settings.current().local_model == "slm"
    assert resolve_route({"ai_mode": "local"}).base_url == BOX
    assert adopt_legacy_local_prefs(db_session) is False


def test_the_owner_sees_the_adopted_address_in_settings(db_session):
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    adopt_legacy_local_prefs(db_session)
    view = server_settings.public_view()
    assert view["settings"]["local_base_url"] == BOX and view["sources"]["local_base_url"] == "saved"
    assert db_session.get(models.ServerSetting, "local_base_url").updated_by == "user-a"


def test_the_owners_address_wins_over_the_environment_as_before(db_session, monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://nas:8080/v1")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "env-model")
    add_user(db_session, "a", role="owner", ai_mode="local", local_llm_base_url=f" {BOX}/ ", local_llm_model=" ")
    assert adopt_legacy_local_prefs(db_session) is True
    assert server_settings.current().local_base_url == BOX and server_settings.current().local_model == "env-model"


NAS = "http://nas:8080/v1"
DEFAULT = "http://llm-server:8080/v1"


@pytest.mark.parametrize("key", [None, "sk-local"])
@pytest.mark.parametrize("fallback", [None, True, False])
@pytest.mark.parametrize("environment, own_address, own_model, address, model", [
    (NAS, "http://nas:8080/v1", "slm", NAS, "slm"),
    (NAS, "http://nas:8080/other/v1", None, "http://nas:8080/other/v1", "env-model"),
    (NAS, BOX, "slm", BOX, "slm"),
    (NAS, "https://nas/v1", "slm", "https://nas/v1", "slm"),
    (NAS, None, "slm", NAS, "slm"),
    (NAS, None, None, NAS, "env-model"),
    (None, BOX, "slm", BOX, "slm"),
    (None, None, "slm", DEFAULT, "slm"),
])
def test_the_owners_route_is_the_same_after_the_upgrade(new_session, monkeypatch, environment, own_address, own_model, address, model, fallback, key):
    """What the version before did with these: a person's own address and model won, and the key went to whatever address that was."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-cloud")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "env-model")
    if environment:
        monkeypatch.setenv("LOCAL_LLM_BASE_URL", environment)
    if key:
        monkeypatch.setenv("LOCAL_LLM_API_KEY", key)
    preferences = {"ai_mode": "local", "local_llm_base_url": own_address, "local_llm_model": own_model, "local_llm_fallback": fallback}
    with new_session() as db:
        add_user(db, "a", **preferences)
    for start in ("first", "second"):
        server_settings.reset()
        with new_session() as db:
            run_startup(db)
        route = resolve_route(preferences)
        assert (route.provider, route.base_url, route.model, route.api_key, route.fallback_to_cloud) == (
            "local", address, model, key or "empty", fallback is not False), start


def test_the_adopted_key_is_saved_for_the_adopted_host_only_when_it_is_needed(db_session, monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_API_KEY", "sk-local")
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    adopt_legacy_local_prefs(db_session)
    secret = db_session.query(models.ServerSecret).one()
    assert (secret.name, secret.host) == ("local_api_key", "box:8080") and "sk-local" not in secret.ciphertext


def test_no_key_is_saved_when_the_environments_reaches_the_adopted_address(db_session, monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_API_KEY", "sk-local")
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://box:8080/another")
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    adopt_legacy_local_prefs(db_session)
    assert db_session.query(models.ServerSecret).count() == 0


def test_a_key_that_cannot_be_saved_leaves_nothing_half_adopted(db_session, monkeypatch, capsys):
    monkeypatch.setenv("LOCAL_LLM_API_KEY", "k" * 501)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-cloud")
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    assert adopt_legacy_local_prefs(db_session) is False
    assert db_session.query(models.ServerSetting).count() == 0
    assert resolve_route(OLD_CHOICE).fallback_to_cloud is False  # an error is shown, and the diary stays off the cloud
    out = capsys.readouterr().out
    assert "local_api_key" in out and "LOCAL_LLM_BASE_URL" in out and "kkk" not in out


def test_an_address_the_owner_removed_does_not_come_back(new_session):
    with new_session() as db:
        add_user(db, "a", role="owner", **OLD_CHOICE)
        run_startup(db)
        server_settings.update(db, set_={}, unset=["local_base_url"], secrets={}, user_id="user-a")
    server_settings.reset()
    with new_session() as db:
        run_startup(db)
        assert adopt_legacy_local_prefs(db) is False
    assert server_settings.public_view()["sources"]["local_base_url"] == "default"


def test_saved_values_are_not_replaced(db_session):
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    server_settings.update(db_session, set_={"local_model": "chosen"}, unset=[], secrets={}, user_id="user-a")
    adopt_legacy_local_prefs(db_session)
    assert (server_settings.current().local_base_url, server_settings.current().local_model) == (BOX, "chosen")


def test_a_saved_address_is_not_replaced(db_session):
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    server_settings.update(db_session, set_={"local_base_url": "http://nas:8080/v1"}, unset=[], secrets={}, user_id="user-a")
    assert adopt_legacy_local_prefs(db_session) is False
    assert server_settings.current().local_base_url == "http://nas:8080/v1"


def test_an_address_the_owner_does_not_use_now_is_not_adopted(new_session, monkeypatch):
    """It can be a server that is long gone, and the others' requests would go there instead of to the one that works."""
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", NAS)
    monkeypatch.setenv("LOCAL_LLM_MODEL", "env-model")
    with new_session() as db:
        add_user(db, "a", role="owner", **{**OLD_CHOICE, "ai_mode": "cloud"})
        assert adopt_legacy_local_prefs(db) is False
    route = resolve_route({"ai_mode": "local"})
    assert (route.base_url, route.model) == (NAS, "env-model")


def test_a_members_address_is_not_adopted(db_session):
    add_user(db_session, "a", role="owner", ai_mode="local")
    add_user(db_session, "b", **OLD_CHOICE)
    assert adopt_legacy_local_prefs(db_session) is False
    assert resolve_route(OLD_CHOICE).base_url == "http://llm-server:8080/v1"


@pytest.mark.parametrize("address", ["not a url", "ftp://box/v1", "http://me:secret@box:8080/v1", 5, ["http://box"], None, "  "])
def test_an_unusable_address_does_not_stop_the_start(new_session, address, capsys):
    with new_session() as db:
        add_user(db, "a", role="owner", ai_mode="local", local_llm_base_url=address)
        run_startup(db)
    assert server_settings.public_view()["sources"]["local_base_url"] == "default"
    out = capsys.readouterr().out
    assert "secret" not in out and "box" not in out


# ── The whole start ─────────────────────────────────────────────────────────

def test_run_startup_names_an_owner_and_loads_settings(new_session):
    with new_session() as db:
        add_user(db, "a")
        server_settings.update(db, set_={"cloud_model": "saved-model"}, unset=[], secrets={}, user_id="user-a")
    server_settings.reset()
    with new_session() as db:
        run_startup(db)
    assert server_settings.current().cloud_model == "saved-model"
    with new_session() as db:
        assert db.query(models.User.role).scalar() == "owner"


def test_an_old_install_keeps_its_local_address(new_session):
    """Nobody has a role yet, so the owner must be named before the address is looked for."""
    with new_session() as db:
        add_user(db, "a", **OLD_CHOICE)
        run_startup(db)
    server_settings.reset()
    with new_session() as db:
        run_startup(db)
    assert resolve_route({"ai_mode": "local"}).base_url == BOX


def test_an_empty_database_starts(db_session, capsys):
    run_startup(db_session)
    assert capsys.readouterr().out == ""


def test_the_log_counts_the_people_whose_own_address_is_no_longer_used(db_session, capsys):
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    add_user(db_session, "same", ai_mode="local", local_llm_base_url=f"{BOX}/")
    add_user(db_session, "cloud", ai_mode="cloud", local_llm_base_url="http://desk:1234/v1")
    add_user(db_session, "none", ai_mode="local")
    run_startup(db_session)
    assert capsys.readouterr().out == ""
    add_user(db_session, "desk", ai_mode="local", local_llm_base_url="http://desk:1234/v1")
    add_user(db_session, "attic", ai_mode="local", local_llm_base_url="http://attic:1234/v1")
    run_startup(db_session)
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "for 2 people" in out and "Their requests go to this server's local address" in out
    assert "desk" not in out and "attic" not in out


def test_the_log_says_what_to_do_when_the_server_has_no_local_address(db_session, capsys, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-cloud")
    add_user(db_session, "a", role="owner")
    add_user(db_session, "desk", ai_mode="local", local_llm_base_url="http://desk:1234/v1")
    run_startup(db_session)
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "for 1 person" in out and "are not sent to the cloud" in out
    assert "Settings, Server" in out and "LOCAL_LLM_BASE_URL" in out and "desk" not in out


def test_main_runs_the_start(tmp_path):
    """main.py runs the start on import, so it is imported in a process of its own."""
    url = f"sqlite:///{(tmp_path / 'new.db').as_posix()}"
    engine = create_engine(url)
    env = {**os.environ, "DATABASE_URL": url}

    def start(code="import main"):
        result = subprocess.run([sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True, timeout=120, env=env)
        assert result.returncode == 0, result.stderr
        return result.stdout

    start()
    with sessionmaker(bind=engine)() as db:
        add_user(db, "a", **OLD_CHOICE)
    assert start("import main, server_settings; print(server_settings.current().local_base_url)").strip().endswith(BOX)
    with engine.connect() as c:
        assert c.exec_driver_sql("select role from users").scalar() == "owner"
    engine.dispose()
