"""What runs once when the app starts: an owner, the saved settings, and the owner's old local address."""
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import memory_service
import models
import server_settings
import startup
from egress import egress_report
from llm_router import resolve_route
from startup import adopt_legacy_local_prefs, run_startup

BOX = "http://box:8080/v1"
OLD_CHOICE = {"ai_mode": "local", "local_llm_base_url": BOX, "local_llm_model": "slm"}


@pytest.fixture(autouse=True)
def empty_environment(monkeypatch):
    for name in ("OWNER_EMAIL", "LOCAL_LLM_FALLBACK", "LOCAL_LLM_TIMEOUT", "EMBEDDING_BASE_URL", "EMBEDDING_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_KEY", "USE_LOCAL_LLM", "LOCAL_LLM_BASE_URL", "LOCAL_LLM_MODEL", "LOCAL_LLM_API_KEY"):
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
    assert db_session.get(models.ServerSetting, "local_base_url").updated_by == "adopted:user-a"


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
    assert (secret.name, secret.host) == ("local_api_key", "http://box:8080") and "sk-local" not in secret.ciphertext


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
    assert server_settings.current().local_base_url == DEFAULT and db_session.query(models.ServerSecret).count() == 0
    assert resolve_route(OLD_CHOICE).fallback_to_cloud is False  # an error is shown, and the diary stays off the cloud
    out = capsys.readouterr().out
    assert "API key must" in out and "LOCAL_LLM_BASE_URL" in out and "kkk" not in out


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


def test_an_address_the_owner_does_not_use_now_is_not_adopted(new_session, monkeypatch, capsys):
    """It can be a server that is long gone, and the others' requests would go there instead of to the one that works."""
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", NAS)
    monkeypatch.setenv("LOCAL_LLM_MODEL", "env-model")
    with new_session() as db:
        add_user(db, "a", role="owner", **{**OLD_CHOICE, "ai_mode": "cloud"})
        assert adopt_legacy_local_prefs(db) is False
        out = capsys.readouterr().out
        assert out.count("\n") == 1 and "can be entered under Settings, Server" in out and "box" not in out
        db.query(models.User).update({"preferences": OLD_CHOICE})  # a later start does not change its mind
        assert adopt_legacy_local_prefs(db) is False
    assert capsys.readouterr().out == ""
    route = resolve_route({"ai_mode": "local"})
    assert (route.base_url, route.model) == (NAS, "env-model")


def test_what_the_owner_gets_later_is_not_adopted(db_session):
    """An old page or a restored backup can still write the old preference."""
    add_user(db_session, "a", role="owner")
    run_startup(db_session)
    db_session.query(models.User).update({"preferences": OLD_CHOICE})
    run_startup(db_session)
    assert server_settings.public_view()["sources"]["local_base_url"] == "default"


def test_nothing_is_decided_before_there_is_an_owner(db_session):
    run_startup(db_session)
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    run_startup(db_session)
    assert server_settings.current().local_base_url == BOX


@pytest.mark.parametrize("address", ["http://box:808O/v1", "http://box:port/v1", "not a url"])
def test_the_owners_address_is_adopted_over_an_unusable_one_in_the_environment(db_session, monkeypatch, address):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", address)
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    run_startup(db_session)
    assert resolve_route(OLD_CHOICE).base_url == BOX


@pytest.mark.parametrize("preferences", [
    {"ai_mode": 5, "local_llm_base_url": BOX}, {"ai_mode": ["local"]}, {"ai_mode": "local", "local_llm_base_url": {"a": 1}, "local_llm_model": 7},
    ["a", "list"], "text", 5,
])
def test_malformed_preferences_do_not_stop_the_start(new_session, monkeypatch, preferences):
    monkeypatch.setenv("USE_LOCAL_LLM", "true")
    with new_session() as db:
        for name, role in (("a", "owner"), ("b", "member")):
            db.add(models.User(id=name, email=f"{name}@x.io", password="x", name=name, role=role, preferences=preferences))
        db.commit()
        run_startup(db)
        run_startup(db)
    assert resolve_route(preferences).provider == "local"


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


# ── The role moves to someone else ──────────────────────────────────────────

BOSS = "http://boss-desk:1234/v1"


@pytest.fixture()
def wrong_owner(new_session, monkeypatch, capsys):
    """The first start chose user-a, whose old address everyone uses since. `correct` starts again with OWNER_EMAIL for the boss."""
    monkeypatch.setenv("LOCAL_LLM_API_KEY", "sk-local")

    def start():
        server_settings.reset()
        with new_session() as db:
            run_startup(db)
        return capsys.readouterr().out

    def prepare(**preferences):
        with new_session() as db:
            add_user(db, "a", role="owner", **OLD_CHOICE)
            add_user(db, "boss", **preferences)
        start()
        assert (server_settings.current().local_base_url, server_settings.current().local_api_key) == (BOX, "sk-local")

    def correct():
        monkeypatch.setenv("OWNER_EMAIL", "boss@x.io")
        return start()

    return SimpleNamespace(prepare=prepare, start=start, correct=correct, session=new_session)


def lines_about_the_move(out):
    return [line for line in out.splitlines() if "another owner" in line]


def test_a_corrected_owners_own_address_replaces_the_earlier_ones(wrong_owner):
    wrong_owner.prepare(ai_mode="local", local_llm_base_url=BOSS, local_llm_model="bm")
    out = wrong_owner.correct()
    settings = server_settings.current()
    assert (settings.local_base_url, settings.local_model, settings.local_api_key) == (BOSS, "bm", "sk-local")
    with wrong_owner.session() as db:
        assert [secret.host for secret in db.query(models.ServerSecret)] == ["http://boss-desk:1234"]
    assert len(lines_about_the_move(out)) == 1 and "The new owner's own is used" in out and "Settings, Server" in out
    assert "box" not in out and "boss" not in out and "It replaces the server's earlier one" not in out
    assert not lines_about_the_move(wrong_owner.start()) and server_settings.current().local_base_url == BOSS


@pytest.mark.parametrize("environment, address, model", [({}, DEFAULT, "smart-diary-slm"), ({"LOCAL_LLM_BASE_URL": NAS, "LOCAL_LLM_MODEL": "env-model"}, NAS, "env-model")])
@pytest.mark.parametrize("preferences, says", [
    ({}, ""), ({"ai_mode": "local"}, ""),
    ({"ai_mode": "cloud", "local_llm_base_url": BOSS}, "own local AI address is not used"),
    ({"ai_mode": "local", "local_llm_base_url": "http://boss-desk:12E4/v1"}, "Address must start with"),
])
def test_without_an_address_that_the_new_owner_uses_the_environment_decides_again(wrong_owner, monkeypatch, environment, address, model, preferences, says):
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    wrong_owner.prepare(**preferences)
    out = wrong_owner.correct()
    assert (server_settings.current().local_base_url, server_settings.current().local_model) == (address, model)
    assert {server_settings.public_view()["sources"][key] for key in ("local_base_url", "local_model")} == {"environment" if environment else "default"}
    with wrong_owner.session() as db:
        assert db.query(models.ServerSecret).count() == 0
    [line] = lines_about_the_move(out)
    assert "environment file" in line and says in line and "Settings, Server" in line and out.count("own local AI address is not used") <= 1
    assert not lines_about_the_move(wrong_owner.start())


@pytest.mark.parametrize("address", [BOX, "http://chosen:8080/v1"])
def test_an_address_that_was_saved_by_hand_since_stays(wrong_owner, address):
    wrong_owner.prepare(ai_mode="local", local_llm_base_url=BOSS, local_llm_model="bm")
    with wrong_owner.session() as db:
        server_settings.update(db, set_={"local_base_url": address}, unset=[], secrets={}, user_id="user-a")
    out = wrong_owner.correct()
    assert (server_settings.current().local_base_url, server_settings.current().local_model) == (address, "slm") and not lines_about_the_move(out)


def test_a_key_that_was_saved_by_hand_stays_for_its_host(wrong_owner):
    wrong_owner.prepare(ai_mode="local", local_llm_base_url=BOSS)
    with wrong_owner.session() as db:
        server_settings.update(db, set_={}, unset=[], secrets={"local_api_key": "sk-typed"}, user_id="user-a")
    wrong_owner.correct()
    assert server_settings.current().local_base_url == BOSS and server_settings.current().local_api_key is None
    assert server_settings.key_for("local_api_key", BOX) == "sk-typed"


def test_an_address_that_was_removed_since_is_not_decided_again(wrong_owner):
    wrong_owner.prepare(ai_mode="local", local_llm_base_url=BOSS)
    with wrong_owner.session() as db:
        server_settings.update(db, set_={}, unset=["local_base_url", "local_model"], secrets={}, user_id="user-a")
    assert not lines_about_the_move(wrong_owner.correct()) and server_settings.current().local_base_url == DEFAULT


def test_the_address_stays_while_the_owner_does(wrong_owner, monkeypatch):
    wrong_owner.prepare(ai_mode="local", local_llm_base_url=BOSS)
    monkeypatch.setenv("OWNER_EMAIL", "a@x.io")
    assert not lines_about_the_move(wrong_owner.start()) and server_settings.current().local_base_url == BOX


def test_the_role_and_the_address_move_together(wrong_owner, monkeypatch):
    """A start that stops in between is made up for by the next one."""
    wrong_owner.prepare(ai_mode="local", local_llm_base_url=BOSS)
    with monkeypatch.context() as stopping:
        stopping.setattr(startup, "_replace_personal_choices", lambda db, taken_back: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            wrong_owner.correct()
    assert server_settings.current().local_base_url == DEFAULT
    wrong_owner.start()
    assert server_settings.current().local_base_url == BOSS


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


def test_the_log_counts_the_people_whose_own_choice_is_no_longer_used(db_session, capsys, monkeypatch):
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    add_user(db_session, "same", ai_mode="local", local_llm_base_url=f"{BOX}/", local_llm_model="slm")
    add_user(db_session, "cloud", ai_mode="cloud", local_llm_base_url="http://desk:1234/v1")
    run_startup(db_session)
    assert capsys.readouterr().out == ""
    add_user(db_session, "desk", ai_mode="local", local_llm_base_url="http://desk:1234/v1")
    add_user(db_session, "attic", ai_mode="local", local_llm_model="attic-model")
    run_startup(db_session)
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "2 people" in out and "Their requests go to this server's local address and model" in out
    assert "desk" not in out and "attic" not in out


@pytest.mark.parametrize("environment, missing, chosen", [
    ({}, ["LOCAL_LLM_BASE_URL", "LOCAL_LLM_MODEL"], []),
    ({"LOCAL_LLM_BASE_URL": NAS}, ["LOCAL_LLM_MODEL"], ["LOCAL_LLM_BASE_URL"]),
    ({"LOCAL_LLM_MODEL": "env-model"}, ["LOCAL_LLM_BASE_URL"], ["LOCAL_LLM_MODEL"]),
])
def test_the_log_says_what_to_do_when_nobody_chose_a_local_server(db_session, capsys, monkeypatch, environment, missing, chosen):
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    add_user(db_session, "a", role="owner")
    add_user(db_session, "desk", ai_mode="local", local_llm_base_url="http://desk:1234/v1")
    run_startup(db_session)
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "1 person" in out and "do not fall back to the cloud model" in out and "Settings, Server" in out
    assert all(name in out for name in missing) and not any(name in out for name in chosen) and "desk" not in out


def test_the_example_key_is_ignored_and_said_once(db_session, capsys, monkeypatch):
    """A fresh install that never changed the example: nothing is sent, and the owner's old server does not get the example."""
    for name in ("OPENAI_API_KEY", "LOCAL_LLM_API_KEY"):
        monkeypatch.setenv(name, "sk-proj-your-key-here")
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    run_startup(db_session)
    out = capsys.readouterr().out
    assert [out.count(f"{name} in the environment file is still the example") for name in ("OPENAI_API_KEY", "LOCAL_LLM_API_KEY")] == [1, 1]
    assert db_session.query(models.ServerSecret).count() == 0 and server_settings.current().local_base_url == BOX
    assert egress_report({"ai_mode": "cloud"}, None) == {"all_local": True, "flows": []}


@pytest.mark.parametrize("environment, uses_the_cloud", [
    ({"OPENAI_API_KEY": "sk-1"}, True),
    ({"OPENAI_BASE_URL": "https://openrouter.ai/api/v1"}, True),
    ({"EMBEDDING_API_KEY": "sk-embed"}, True),  # a key for the embedder alone, and no cloud model
    ({"OPENAI_API_KEY": "sk-1", "EMBEDDING_BASE_URL": "http://embed:8081/v1"}, False),
    ({"OPENAI_API_KEY": "sk-1", "LOCAL_LLM_BASE_URL": "http://box:808O/v1"}, False),  # mem0 needs an address for the model too
    ({"OPENAI_API_KEY": "sk-1", "QDRANT_HOST": ""}, False),  # the memory is off
    ({}, False),
])
def test_the_log_says_when_memory_still_uses_the_cloud(db_session, capsys, monkeypatch, environment, uses_the_cloud):
    """The log, the list of hosts in Settings and what is sent agree."""
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    add_user(db_session, "a", role="owner")
    add_user(db_session, "desk", ai_mode="local", local_llm_base_url="http://desk:1234/v1")
    run_startup(db_session)
    out = capsys.readouterr().out
    assert ("Memory indexing still uses the cloud provider" in out) is uses_the_cloud

    person = db_session.get(models.User, "user-desk").preferences
    listed = [flow["host"] for flow in egress_report(person, None)["flows"] if flow["id"] == "memory_embeddings"]
    searched = []
    monkeypatch.setattr(memory_service, "get_memory", lambda preferences: SimpleNamespace(search=lambda query, **options: searched.append(query) or {}))
    memory_service.search_memories("user-desk", "my question", preferences=person)
    embeds = uses_the_cloud or "EMBEDDING_BASE_URL" in environment
    assert bool(searched) is embeds and len(listed) == embeds and (listed == ["embed:8081"]) is ("EMBEDDING_BASE_URL" in environment)
    assert "do not fall back to the cloud model" in out and "text is not sent" not in out


def test_people_who_are_moved_to_the_owners_address_are_counted_once(db_session, capsys, monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", NAS)
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    add_user(db_session, "b", ai_mode="local")
    add_user(db_session, "c", ai_mode="local", local_llm_base_url=" ")
    add_user(db_session, "cloud", ai_mode="cloud")
    run_startup(db_session)
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "2 people" in out and "The owner's own" in out and "Settings, Server" in out
    assert "box" not in out and "nas" not in out
    run_startup(db_session)
    assert capsys.readouterr().out == ""


def test_nobody_is_moved_when_the_owners_address_is_the_one_in_use(db_session, capsys, monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", BOX)
    add_user(db_session, "a", role="owner", **OLD_CHOICE)
    add_user(db_session, "b", ai_mode="local")
    run_startup(db_session)
    assert capsys.readouterr().out == ""


# ── A database without the newest changes ───────────────────────────────────

def test_the_saved_settings_are_loaded_when_no_owner_can_be_named(db_session, monkeypatch, capsys):
    server_settings.update(db_session, set_={"local_base_url": NAS}, unset=[], secrets={}, user_id="user-a")
    server_settings.reset()

    def fail(db):
        raise OperationalError("select role from users", {}, Exception("no such column"))

    monkeypatch.setattr(startup, "ensure_owner", fail)
    with pytest.raises(OperationalError):
        run_startup(db_session)
    server_settings.reset()
    run_startup(db_session, allow_stale=True)
    assert server_settings.current().local_base_url == NAS
    assert "OperationalError" in capsys.readouterr().out


def test_main_runs_the_start(tmp_path):
    """main.py runs the start on import, so it is imported in a process of its own."""
    url = f"sqlite:///{(tmp_path / 'new.db').as_posix()}"
    engine = create_engine(url)
    (tmp_path / "history.db").write_bytes(b"")
    env = {**os.environ, "DATABASE_URL": url, "MEM0_DIR": str(tmp_path)}

    def start(code="import main"):
        result = subprocess.run([sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True, timeout=120, env=env)
        assert result.returncode == 0, result.stderr
        return result.stdout

    assert str(tmp_path / "history.db") in start()  # what mem0 kept in a file is dealt with
    with sessionmaker(bind=engine)() as db:
        add_user(db, "a", **OLD_CHOICE)
    assert start("import main, server_settings; print(server_settings.current().local_base_url)").strip().endswith(BOX)
    with engine.connect() as c:
        assert c.exec_driver_sql("select role from users").scalar() == "owner"
    engine.dispose()
