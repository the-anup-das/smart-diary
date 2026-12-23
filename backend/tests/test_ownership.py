"""Who owns this Notebook: the first account, OWNER_EMAIL, and who follows when the owner leaves."""
from datetime import datetime

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models
import rate_limit
from database import get_db
from ownership import ensure_owner, name_next_owner, require_owner, role_of
from routers import auth, users
from routers.auth import verify_session


@pytest.fixture(autouse=True)
def no_owner_email(monkeypatch):
    monkeypatch.delenv("OWNER_EMAIL", raising=False)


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


@pytest.mark.parametrize("value", ["b@x.io", "B@X.IO"])
@pytest.mark.parametrize("newer_is_owner", [False, True])
@pytest.mark.parametrize("older_created_at", [datetime(2025, 1, 1), None])  # None: from before accounts had a date
def test_of_two_accounts_that_differ_only_in_case_the_older_is_the_owner(
        db_session, monkeypatch, capsys, value, newer_is_owner, older_created_at):
    """Addresses are stored as typed, so someone can have signed up with the owner's address in capitals."""
    add_user(db_session, "a", email="B@X.IO", role="owner" if newer_is_owner else "member")
    add_user(db_session, "b")
    db_session.query(models.User).filter_by(id="user-a").update({"created_at": datetime(2026, 1, 1)})
    db_session.query(models.User).filter_by(id="user-b").update({"created_at": older_created_at})
    monkeypatch.setenv("OWNER_EMAIL", value)
    assert ensure_owner(db_session) == "user-b"
    assert roles(db_session) == {"user-a": "member", "user-b": "owner"}
    [line] = capsys.readouterr().out.splitlines()
    assert "OWNER_EMAIL" in line and "@" not in line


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
    assert member.put("/api/users/me", json={"email": "B@x.io"}).status_code == 409
    assert db_session.query(models.User.name, models.User.email).filter_by(id="user-b").one() == ("Bea", "b@x.io")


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
