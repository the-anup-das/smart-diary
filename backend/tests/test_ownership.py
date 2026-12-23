"""Who owns this Notebook: the first account, OWNER_EMAIL, and who follows when the owner leaves."""
from datetime import datetime

import bcrypt
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import llm_router
import models
import ownership
import rate_limit
import server_settings
from database import get_db
from ownership import ensure_owner, name_next_owner, require_owner, role_of
from routers import auth, users
from routers.auth import verify_session


@pytest.fixture(autouse=True)
def no_owner_email(monkeypatch):
    monkeypatch.delenv("OWNER_EMAIL", raising=False)
    llm_router.reset_caches()


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def auth_client(db_session, monkeypatch):
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_DISABLED", True)
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(users.router)
    app.dependency_overrides[get_db] = lambda: db_session
    return TestClient(app)


def signed_in(client, user_id):
    client.app.dependency_overrides[verify_session] = lambda: user_id
    return client


def add_user(db, letter, role="member", first_entry=None, email=None):
    """An account whose first entry, if any, was stored at that time."""
    user_id = f"user-{letter}"
    db.add(models.User(id=user_id, email=email or f"{letter}@x.io", password="x", name=letter.upper(), role=role))
    if first_entry:
        for stored_at in (first_entry, datetime(2026, 12, 1)):
            db.add(models.JournalEntry(user_id=user_id, content="words", date=stored_at, created_at=stored_at))
    db.commit()


def roles(db):
    return {user_id: role for user_id, role in db.query(models.User.id, models.User.role)}


# ── Signing up ──────────────────────────────────────────────────────────────

def register(client, letter, **extra):
    return client.post("/api/auth/register", json={"email": f"{letter}@x.io", "password": "secret1", "name": letter, **extra})


def test_first_registered_account_is_owner(auth_client, db_session):
    register(auth_client, "a")
    register(auth_client, "b")
    assert {u.email: u.role for u in db_session.query(models.User)} == {"a@x.io": "owner", "b@x.io": "member"}


def test_a_new_account_has_the_first_session_epoch_and_a_date(auth_client, db_session):
    before = datetime.utcnow()
    register(auth_client, "a")
    user = db_session.query(models.User).one()
    assert user.session_epoch == 0
    assert before <= user.created_at <= datetime.utcnow()


# ── One address, one account ────────────────────────────────────────────────

LOOK_ALIKES = ["a@x.io", "A@X.io", " a@x.io", "a@x.io  "]


@pytest.mark.parametrize("address", LOOK_ALIKES)
def test_nobody_can_register_an_address_like_one_in_use(auth_client, db_session, address):
    add_user(db_session, "a", role="owner")
    answer = auth_client.post("/api/auth/register", json={"email": address, "password": "secret1", "name": "x"})
    assert (answer.status_code, answer.json()["detail"]) == (409, "User already exists")
    assert db_session.query(models.User).count() == 1


@pytest.mark.parametrize("address", LOOK_ALIKES)
def test_nobody_can_change_to_an_address_like_one_in_use(auth_client, db_session, address):
    add_user(db_session, "a", role="owner")
    add_user(db_session, "b")
    answer = signed_in(auth_client, "user-b").put("/api/users/me", json={"email": address})
    assert (answer.status_code, answer.json()["detail"]) == (400, "Email already in use")
    db_session.rollback()
    assert db_session.query(models.User.email).filter_by(id="user-b").scalar() == "b@x.io"


def test_anyone_can_change_the_case_of_their_own_address(auth_client, db_session):
    add_user(db_session, "a", role="owner")
    add_user(db_session, "b")
    assert signed_in(auth_client, "user-b").put("/api/users/me", json={"email": "B@x.io"}).status_code == 200
    assert db_session.query(models.User.email).filter_by(id="user-b").scalar() == "B@x.io"


def test_look_alike_accounts_from_before_keep_working(auth_client, db_session):
    password = bcrypt.hashpw(b"secret1", bcrypt.gensalt(4)).decode()
    add_user(db_session, "a", role="owner")
    add_user(db_session, "b", email="A@x.io")
    db_session.query(models.User).update({"password": password})
    db_session.commit()
    for user_id, address, other in (("user-a", "a@x.io", "A@x.io"), ("user-b", "A@x.io", "a@x.io")):
        answer = auth_client.post("/api/auth/login", json={"email": address, "password": "secret1"})
        assert (answer.status_code, answer.json()["userId"]) == (200, user_id)
        person = signed_in(auth_client, user_id)
        assert person.put("/api/users/me", json={"name": "New", "email": address, "preferences": {"theme": "dark"}}).status_code == 200
        assert person.put("/api/users/me", json={"email": other}).status_code == 400
        db_session.rollback()
    assert signed_in(auth_client, "user-b").put("/api/users/me", json={"email": "b@x.io"}).status_code == 200
    assert {(u.name, u.email) for u in db_session.query(models.User)} == {("New", "a@x.io"), ("New", "b@x.io")}


def test_the_password_is_hashed_before_others_have_to_wait(auth_client, monkeypatch):
    steps = []
    hashpw, lock = bcrypt.hashpw, ownership.lock_owner_choice
    monkeypatch.setattr(bcrypt, "hashpw", lambda *args: steps.append("hash") or hashpw(*args))
    monkeypatch.setattr(ownership, "lock_owner_choice", lambda db: steps.append("lock") or lock(db))
    assert register(auth_client, "a").status_code == 201
    assert steps == ["hash", "lock"]


# ── Choosing an owner ───────────────────────────────────────────────────────

def test_ensure_owner_picks_the_only_account(db_session):
    add_user(db_session, "a")
    assert ensure_owner(db_session) == "user-a"
    assert roles(db_session) == {"user-a": "owner"}


def test_ensure_owner_picks_the_earliest_writer(db_session):
    add_user(db_session, "a", first_entry=datetime(2026, 1, 1))
    add_user(db_session, "b", first_entry=datetime(2025, 1, 1))
    add_user(db_session, "c")
    assert ensure_owner(db_session) == "user-b"
    assert roles(db_session) == {"user-a": "member", "user-b": "owner", "user-c": "member"}


def add_entry_without_times(db, user_id, **times):
    entry = models.JournalEntry(user_id=user_id, content="old")
    db.add(entry)
    db.flush()
    db.query(models.JournalEntry).filter_by(id=entry.id).update({"created_at": None, "date": None, **times})
    db.commit()


def test_the_day_an_entry_is_written_for_does_not_count(db_session):
    add_user(db_session, "a", first_entry=datetime(2025, 1, 1))
    add_user(db_session, "b")
    db_session.add(models.JournalEntry(user_id="user-b", content="about long ago", date=datetime(1990, 1, 1)))
    db_session.commit()
    assert ensure_owner(db_session) == "user-a"


def test_an_entry_without_a_stored_time_counts_by_its_date(db_session):
    add_user(db_session, "a", first_entry=datetime(2025, 1, 1))
    add_user(db_session, "b")
    add_entry_without_times(db_session, "user-b", date=datetime(2024, 1, 1))
    assert ensure_owner(db_session) == "user-b"


def test_a_writer_whose_entries_have_no_time_at_all_comes_last(db_session):
    add_user(db_session, "a")
    add_user(db_session, "b")
    add_entry_without_times(db_session, "user-b")
    assert name_next_owner(db_session) == "user-b"  # the only one who has written
    db_session.rollback()
    db_session.add(models.JournalEntry(user_id="user-a", content="today"))
    db_session.commit()
    assert name_next_owner(db_session) == "user-a"


def test_an_import_cannot_make_someone_the_earliest_writer(auth_client, db_session):
    add_user(db_session, "a", first_entry=datetime(2025, 1, 1))
    add_user(db_session, "b")
    early = "1990-01-01T00:00:00"
    entry = {"id": "x", "content": "<p>old</p>", "date": early, "entryDay": "1990-01-01", "created_at": early, "createdAt": early,
             "earlierVersions": [{"content": "<p>older</p>", "created_at": early}]}
    before = datetime.utcnow()
    answer = signed_in(auth_client, "user-b").post("/api/users/import", json={"entries": [entry], "openLoops": []})
    assert answer.status_code == 200, answer.text
    [stored] = db_session.query(models.JournalEntry).filter_by(user_id="user-b")
    assert stored.date.year == 1990 and stored.created_at >= before
    assert ensure_owner(db_session) == "user-a"


def test_ensure_owner_keeps_an_existing_owner(db_session, capsys):
    add_user(db_session, "a", first_entry=datetime(2025, 1, 1))
    add_user(db_session, "b", role="owner")
    assert ensure_owner(db_session) == "user-b"
    assert roles(db_session) == {"user-a": "member", "user-b": "owner"}
    assert capsys.readouterr().out == ""


def test_ensure_owner_with_no_way_to_choose_returns_none(db_session, capsys):
    add_user(db_session, "a")
    add_user(db_session, "b")
    assert ensure_owner(db_session) is None
    assert roles(db_session) == {"user-a": "member", "user-b": "member"}
    [line] = capsys.readouterr().out.splitlines()
    assert "OWNER_EMAIL" in line


def test_ensure_owner_without_accounts_has_nothing_to_say(db_session, capsys):
    assert ensure_owner(db_session) is None
    assert capsys.readouterr().out == ""


def test_ensure_owner_leaves_the_commit_to_the_caller(db_session):
    add_user(db_session, "a")
    ensure_owner(db_session)
    db_session.rollback()
    assert roles(db_session) == {"user-a": "member"}


# ── OWNER_EMAIL ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value", ["b@x.io", "  B@X.io "])
def test_owner_email_overrides(db_session, monkeypatch, value):
    add_user(db_session, "a", role="owner")
    add_user(db_session, "b")
    monkeypatch.setenv("OWNER_EMAIL", value)
    assert ensure_owner(db_session) == "user-b"
    assert [u.role for u in db_session.query(models.User).order_by(models.User.email)] == ["member", "owner"]


def test_owner_email_that_names_no_account_is_logged_and_passed_over(db_session, monkeypatch, capsys):
    add_user(db_session, "a", role="owner")
    add_user(db_session, "b")
    monkeypatch.setenv("OWNER_EMAIL", "nobody@x.io")
    assert ensure_owner(db_session) == "user-a"
    [line] = capsys.readouterr().out.splitlines()
    assert "OWNER_EMAIL" in line


# Accounts whose addresses differ only in case can no longer be made, but an install can hold some from before.

@pytest.mark.parametrize("value", ["b@x.io", "B@X.IO"])
@pytest.mark.parametrize("other_created_at", [datetime(2025, 1, 1), None])  # None: from before accounts had a date
def test_the_owner_stays_when_an_older_account_has_a_look_alike_address(db_session, monkeypatch, capsys, value, other_created_at):
    add_user(db_session, "a", email="B@X.IO", first_entry=datetime(2025, 1, 1))
    add_user(db_session, "b", role="owner")
    db_session.query(models.User).filter_by(id="user-a").update({"created_at": other_created_at})
    monkeypatch.setenv("OWNER_EMAIL", value)
    assert ensure_owner(db_session) == "user-b"
    assert roles(db_session) == {"user-a": "member", "user-b": "owner"}
    assert capsys.readouterr().out == ""


def test_owner_email_is_not_applied_when_it_matches_several_members(db_session, monkeypatch, capsys):
    add_user(db_session, "a", role="owner")
    add_user(db_session, "b", first_entry=datetime(2025, 1, 1))
    add_user(db_session, "c", email="B@x.io")
    monkeypatch.setenv("OWNER_EMAIL", "b@x.io")
    assert ensure_owner(db_session) == "user-a"
    assert roles(db_session) == {"user-a": "owner", "user-b": "member", "user-c": "member"}
    [line] = capsys.readouterr().out.splitlines()
    assert "OWNER_EMAIL" in line and "@" not in line


@pytest.mark.parametrize("writer, owner", [("user-a", "user-a"), ("user-b", "user-b"), (None, None)])
def test_the_first_start_after_an_upgrade_with_two_look_alikes(db_session, monkeypatch, capsys, writer, owner):
    """Neither account has a date or a role, so OWNER_EMAIL does not say which it means, and the other rules decide."""
    add_user(db_session, "a", email="B@x.io", first_entry=datetime(2025, 1, 1) if writer == "user-a" else None)
    add_user(db_session, "b", first_entry=datetime(2025, 1, 1) if writer == "user-b" else None)
    db_session.query(models.User).update({"created_at": None})
    monkeypatch.setenv("OWNER_EMAIL", "b@x.io")
    assert ensure_owner(db_session) == owner
    assert [user_id for user_id, role in roles(db_session).items() if role == "owner"] == ([owner] if owner else [])
    out = capsys.readouterr().out
    assert "several accounts" in out and "@" not in out


@pytest.mark.parametrize("set_before", [True, False])
def test_an_older_member_cannot_take_the_role_with_a_look_alike_address(auth_client, db_session, monkeypatch, set_before):
    add_user(db_session, "a", role="owner", email="boss@x.io")
    add_user(db_session, "b", first_entry=datetime(2025, 1, 1))
    db_session.query(models.User).filter_by(id="user-b").update({"created_at": None})
    db_session.commit()
    if set_before:
        monkeypatch.setenv("OWNER_EMAIL", "boss@x.io")
    for address in ("Boss@x.io", " boss@x.io", "boss@x.io"):
        answer = signed_in(auth_client, "user-b").put("/api/users/me", json={"email": address})
        assert answer.status_code == (409 if set_before else 400), address
    db_session.rollback()
    monkeypatch.setenv("OWNER_EMAIL", "boss@x.io")  # and the server starts
    assert ensure_owner(db_session) == "user-a"
    assert roles(db_session) == {"user-a": "owner", "user-b": "member"}


RESERVED = "This address is reserved for the owner."
RESERVED_AT_SIGN_UP = "This address is reserved. Create the account first, then set OWNER_EMAIL."


def test_a_member_cannot_become_owner_through_an_unused_owner_email(auth_client, db_session, monkeypatch):
    """One person with two accounts tries to take the address, then to have the owner chosen again."""
    monkeypatch.setenv("OWNER_EMAIL", " Boss@x.io")
    add_user(db_session, "a", role="owner", first_entry=datetime(2026, 1, 1))
    add_user(db_session, "b", first_entry=datetime(2025, 1, 1))
    add_user(db_session, "c")
    for address in ("boss@x.io", "BOSS@X.IO", " boss@x.io "):
        answer = signed_in(auth_client, "user-b").put("/api/users/me", json={"name": "Boss", "email": address})
        assert (answer.status_code, answer.json()["detail"]) == (409, RESERVED)
        answer = auth_client.post("/api/auth/register", json={"email": address, "password": "secret1", "name": "Boss"})
        assert (answer.status_code, answer.json()["detail"]) == (409, RESERVED_AT_SIGN_UP)
    db_session.rollback()
    assert {(u.name, u.email) for u in db_session.query(models.User)} == {("A", "a@x.io"), ("B", "b@x.io"), ("C", "c@x.io")}
    assert signed_in(auth_client, "user-c").delete("/api/users/me").status_code == 200
    assert roles(db_session) == {"user-a": "owner", "user-b": "member"}


def test_deleting_an_account_does_not_apply_owner_email(auth_client, db_session, monkeypatch):
    """It is read at start-up only. Here someone had the address before the variable was set."""
    monkeypatch.setenv("OWNER_EMAIL", "b@x.io")
    add_user(db_session, "a", role="owner")
    add_user(db_session, "b")
    add_user(db_session, "c", first_entry=datetime(2025, 1, 1))
    add_user(db_session, "d")
    assert signed_in(auth_client, "user-d").delete("/api/users/me").status_code == 200
    assert roles(db_session) == {"user-a": "owner", "user-b": "member", "user-c": "member"}
    assert signed_in(auth_client, "user-a").delete("/api/users/me").status_code == 200
    assert roles(db_session) == {"user-b": "member", "user-c": "owner"}
    assert ensure_owner(db_session) == "user-b"


def test_the_owner_may_take_the_owner_email(auth_client, db_session, monkeypatch):
    monkeypatch.setenv("OWNER_EMAIL", "boss@x.io")
    add_user(db_session, "a", role="owner")
    assert signed_in(auth_client, "user-a").put("/api/users/me", json={"email": "Boss@x.io"}).status_code == 200
    assert db_session.query(models.User.email).scalar() == "Boss@x.io"


def test_a_member_who_already_has_the_owner_email_keeps_it(auth_client, db_session, monkeypatch):
    monkeypatch.setenv("OWNER_EMAIL", "B@x.io")
    add_user(db_session, "a", role="owner")
    add_user(db_session, "b")
    member = signed_in(auth_client, "user-b")
    assert member.put("/api/users/me", json={"name": "Bea", "email": "b@x.io"}).status_code == 200
    assert member.put("/api/users/me", json={"email": "B@x.io"}).status_code == 200  # still their own
    assert db_session.query(models.User.name, models.User.email).filter_by(id="user-b").one() == ("Bea", "B@x.io")
    assert role_of(db_session, "user-b") == "member"


OWNER_FIRST = "The owner signs up first on this Notebook, with the address set in OWNER_EMAIL."


def test_only_the_owner_email_can_sign_up_first(auth_client, db_session, monkeypatch):
    monkeypatch.setenv("OWNER_EMAIL", " Boss@x.io")
    answer = register(auth_client, "a")
    assert (answer.status_code, answer.json()["detail"]) == (403, OWNER_FIRST)
    assert "session" not in answer.cookies
    assert roles(db_session) == {}
    assert register(auth_client, "boss").status_code == 201
    assert register(auth_client, "a").status_code == 201
    assert {u.email: u.role for u in db_session.query(models.User)} == {"boss@x.io": "owner", "a@x.io": "member"}


def test_only_the_owner_email_can_sign_up_after_the_last_account_was_deleted(auth_client, db_session, monkeypatch):
    monkeypatch.setenv("OWNER_EMAIL", "boss@x.io")
    add_user(db_session, "b", role="owner")
    assert signed_in(auth_client, "user-b").delete("/api/users/me").status_code == 200
    assert register(auth_client, "a").status_code == 403
    assert register(auth_client, "boss").status_code == 201
    assert [u.role for u in db_session.query(models.User)] == ["owner"]


# ── Asking for the owner ────────────────────────────────────────────────────

def test_require_owner_rejects_a_member(db_session):
    add_user(db_session, "a", role="owner")
    add_user(db_session, "b")
    with pytest.raises(HTTPException) as e:
        require_owner(user_id="user-b", db=db_session)
    assert e.value.status_code == 403
    assert e.value.detail == "Only the owner of this Notebook can change this."
    assert require_owner(user_id="user-a", db=db_session) == "user-a"


def test_role_of(db_session):
    add_user(db_session, "a", role="owner")
    add_user(db_session, "b")
    assert [role_of(db_session, user_id) for user_id in ("user-a", "user-b", "no-such-user")] == ["owner", "member", "member"]


# ── Leaving ─────────────────────────────────────────────────────────────────

def test_deleting_the_owner_names_another(auth_client, db_session):
    add_user(db_session, "a", role="owner", first_entry=datetime(2024, 1, 1))
    add_user(db_session, "b", first_entry=datetime(2026, 1, 1))
    add_user(db_session, "c", first_entry=datetime(2025, 1, 1))
    assert signed_in(auth_client, "user-a").delete("/api/users/me").status_code == 200
    db_session.rollback()  # only what the request committed
    assert roles(db_session) == {"user-b": "member", "user-c": "owner"}


def test_deleting_a_member_leaves_the_owner(auth_client, db_session):
    add_user(db_session, "a", role="owner")
    add_user(db_session, "b", first_entry=datetime(2025, 1, 1))
    assert signed_in(auth_client, "user-b").delete("/api/users/me").status_code == 200
    assert roles(db_session) == {"user-a": "owner"}


def test_deleting_a_member_does_not_name_an_owner(auth_client, db_session):
    """Where there is none, whoever runs the server decides at the next start."""
    add_user(db_session, "a")
    add_user(db_session, "b", first_entry=datetime(2025, 1, 1))
    add_user(db_session, "c")
    assert signed_in(auth_client, "user-a").delete("/api/users/me").status_code == 200
    assert roles(db_session) == {"user-b": "member", "user-c": "member"}


def test_the_last_account_can_be_deleted_and_the_next_is_the_owner(auth_client, db_session):
    add_user(db_session, "a", role="owner")
    assert signed_in(auth_client, "user-a").delete("/api/users/me").status_code == 200
    register(auth_client, "b")
    assert [u.role for u in db_session.query(models.User)] == ["owner"]


# ── No request sets a role ──────────────────────────────────────────────────

def test_no_request_can_set_a_role(auth_client, db_session):
    add_user(db_session, "a", role="owner")
    register(auth_client, "b", role="owner")
    user_id = db_session.query(models.User.id).filter(models.User.email == "b@x.io").scalar()
    member = signed_in(auth_client, user_id)
    claim = {"role": "owner"}
    for answer in (
        member.put("/api/users/me", json={"name": "B", "preferences": claim, **claim}),
        member.patch("/api/users/me/preferences", json={"set": claim, **claim}),
        member.post("/api/users/import", json={"entries": [], "openLoops": [], "preferences": claim,
                                               "profile": {"email": "b@x.io", **claim}, **claim}),
    ):
        assert answer.status_code == 200, answer.text
        assert role_of(db_session, user_id) == "member"


# ── The last account goes ───────────────────────────────────────────────────

@pytest.fixture()
def saved_keys(db_session, monkeypatch):
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "LOCAL_LLM_API_KEY", "EMBEDDING_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    server_settings.update(db_session, set_={"cloud_model": "chosen"}, unset=[], user_id="user-a",
                           secrets={"cloud_api_key": "sk-cloud", "local_api_key": "sk-local"})
    llm_router._client_for(llm_router.cloud_route())  # a client keeps the key it was made with
    return lambda: (server_settings.current().cloud_api_key, server_settings.current().local_api_key,
                    db_session.query(models.ServerSecret).count(), len(llm_router._clients))


def test_the_last_account_takes_the_saved_keys_with_it(auth_client, db_session, saved_keys):
    """Whoever signs up next becomes the owner, and could spend them."""
    add_user(db_session, "a", role="owner")
    assert signed_in(auth_client, "user-a").delete("/api/users/me").status_code == 200
    assert saved_keys() == (None, None, 0, 0)
    assert server_settings.current().cloud_model == "chosen"
    auth_client.app.dependency_overrides.pop(verify_session)
    assert auth_client.post("/api/auth/register", json={"email": "new@x.io", "password": "secret1", "name": "N"}).status_code == 201
    assert llm_router.cloud_available() is False


def test_the_keys_stay_while_somebody_does(auth_client, db_session, saved_keys):
    for letter, role in (("a", "owner"), ("b", "member")):
        add_user(db_session, letter, role=role)
    assert signed_in(auth_client, "user-a").delete("/api/users/me").status_code == 200
    assert saved_keys() == ("sk-cloud", "sk-local", 2, 1)


def test_keys_stay_in_force_if_the_last_account_cannot_be_deleted(auth_client, db_session, saved_keys, monkeypatch):
    add_user(db_session, "a", role="owner")
    with monkeypatch.context() as failing:
        failing.setattr(db_session, "commit", lambda: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            signed_in(auth_client, "user-a").delete("/api/users/me")
    db_session.rollback()
    assert saved_keys() == ("sk-cloud", "sk-local", 2, 1)
