"""Closing sign-up, signing out, and what ends a session. Everything here goes through the real verify_session."""
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import bcrypt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jose import jwt
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models
import rate_limit
import server_settings
from database import get_db
from routers import auth, users
from routers.auth import ALGORITHM, SECRET_KEY

CLOSED = "Sign-up is closed on this Notebook."
PASSWORD = "secret1"


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_DISABLED", True)
    for name in ("ALLOW_REGISTRATION", "OWNER_EMAIL", "SMTP_HOST"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def new_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False)
    engine.dispose()


@pytest.fixture()
def db_session(new_session):
    with new_session() as session:
        yield session


@pytest.fixture()
def app(new_session):
    """The API with a session per request, as in the app."""
    def session():
        with new_session() as db:
            yield db

    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(users.router)
    app.dependency_overrides[get_db] = session
    return app


@pytest.fixture()
def client(app):
    return TestClient(app)


@pytest.fixture()
def other_client(app):
    return TestClient(app)


def register(client, letter="a"):
    return client.post("/api/auth/register", json={"email": f"{letter}@x.io", "password": PASSWORD, "name": letter.upper()})


def login(client, password=PASSWORD, letter="a"):
    return client.post("/api/auth/login", json={"email": f"{letter}@x.io", "password": password})


def me(client):
    return client.get("/api/users/me").status_code


@pytest.fixture()
def registered(client):
    """The id of an account that `client` is signed in to."""
    return register(client).json()["userId"]


@pytest.fixture()
def reset_token(monkeypatch):
    """Asks for a password reset and returns the token in the link."""
    links = []
    monkeypatch.setattr(auth, "_send_reset_link", lambda email, url: links.append(url))

    def ask(client, letter="a"):
        client.post("/api/auth/forgot-password", json={"email": f"{letter}@x.io"})
        return parse_qs(urlsplit(links[-1]).query)["token"][0]

    return ask


# ── Closing sign-up ─────────────────────────────────────────────────────────

def test_signup_is_open_unless_it_was_closed(client, other_client, registered):
    assert client.get("/api/auth/options").json() == {"registration_open": True}
    assert register(other_client, "b").status_code == 201


def test_closed_signup_still_allows_the_first_account(client, monkeypatch):
    monkeypatch.setenv("ALLOW_REGISTRATION", "false")
    assert client.get("/api/auth/options").json() == {"registration_open": True}
    assert register(client, "a").status_code == 201
    assert client.get("/api/auth/options").json() == {"registration_open": False}
    r = register(client, "b")
    assert r.status_code == 403 and r.json()["detail"] == CLOSED


def test_the_switch_in_settings_closes_and_opens_signup(client, other_client, db_session, registered):
    server_settings.update(db_session, set_={"allow_registration": False}, unset=[], secrets={}, user_id=registered)
    assert other_client.get("/api/auth/options").json() == {"registration_open": False}
    assert register(other_client, "b").status_code == 403
    server_settings.update(db_session, set_={"allow_registration": True}, unset=[], secrets={}, user_id=registered)
    assert register(other_client, "b").status_code == 201


def test_closed_signup_does_not_say_which_addresses_have_an_account(client, other_client, registered, monkeypatch):
    monkeypatch.setenv("ALLOW_REGISTRATION", "false")
    known, unknown = register(other_client, "a"), register(other_client, "b")
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json()) == (403, {"detail": CLOSED})


def test_an_address_can_still_have_only_one_account(client, other_client, registered):
    assert register(other_client, "a").status_code == 409


def test_closed_signup_with_a_named_owner_lets_in_only_that_address_and_then_nobody(client, other_client, monkeypatch):
    monkeypatch.setenv("ALLOW_REGISTRATION", "false")
    monkeypatch.setenv("OWNER_EMAIL", "Boss@x.io")
    refused = register(other_client, "stranger")
    assert refused.status_code == 403 and "OWNER_EMAIL" in refused.json()["detail"]
    assert register(client, "boss").status_code == 201
    for address in ("stranger", "boss", "BOSS"):
        r = register(other_client, address)
        assert (r.status_code, r.json()) == (403, {"detail": CLOSED})
    assert client.get("/api/auth/options").json() == {"registration_open": False}


# ── Another spelling of the address ─────────────────────────────────────────

@pytest.fixture()
def links(monkeypatch):
    """The reset links that were sent, with the address each went to."""
    sent = []
    monkeypatch.setattr(auth, "_send_reset_link", lambda email, url: sent.append((email, url)))
    return sent


def add_account(db, address, password):
    db.add(models.User(id=address, email=address, password=bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode()))
    db.commit()


def sign_in(client, address, password):
    return client.post("/api/auth/login", json={"email": address, "password": password})


def ask_for_link(client, address):
    return client.post("/api/auth/forgot-password", json={"email": address})


@pytest.mark.parametrize("typed", ["ann@x.io", "ANN@X.IO", "  Ann@x.io "])
def test_the_only_account_with_an_address_is_found_however_it_is_typed(client, db_session, links, typed):
    add_account(db_session, "Ann@x.io", "secret1")
    assert sign_in(client, typed, "secret1").json() == {"success": True, "userId": "Ann@x.io"}
    ask_for_link(client, typed)
    [(address, _)] = links
    assert address == "Ann@x.io"  # the account's own address, never the one that was typed


def test_with_look_alikes_only_the_exact_address_counts(client, db_session, links):
    add_account(db_session, "Ann@x.io", "secret1")
    add_account(db_session, "ann@x.io", "secret2")
    assert sign_in(client, "Ann@x.io", "secret1").json()["userId"] == "Ann@x.io"
    assert sign_in(client, "ann@x.io", "secret2").json()["userId"] == "ann@x.io"
    assert sign_in(client, "ann@x.io", "secret1").status_code == 401
    ask_for_link(client, "ann@x.io")
    assert [address for address, _ in links] == ["ann@x.io"]
    # A third spelling could mean either of them, and is answered like an address nobody has.
    assert sign_in(client, "ANN@x.io", "secret1").json() == sign_in(client, "nobody@x.io", "secret1").json()
    assert ask_for_link(client, "ANN@x.io").json() == ask_for_link(client, "nobody@x.io").json() == ask_for_link(client, "ann@x.io").json()
    assert [address for address, _ in links] == ["ann@x.io", "ann@x.io"]


# ── Signing out ─────────────────────────────────────────────────────────────

def test_logout_clears_the_cookie(client, registered):
    assert me(client) == 200
    r = client.post("/api/auth/logout")
    assert (r.status_code, r.json()) == (200, {"success": True})
    assert "session" not in client.cookies
    assert me(client) == 401


def test_logout_needs_no_valid_session(client, registered):
    client.cookies.clear()
    assert client.post("/api/auth/logout").status_code == 200
    client.cookies.set("session", "not a token")
    r = client.post("/api/auth/logout")
    assert r.status_code == 200 and 'session=""' in r.headers["set-cookie"]


def test_logout_leaves_other_sessions_alone(client, other_client, registered):
    login(other_client)
    client.post("/api/auth/logout")
    assert me(other_client) == 200


def test_logout_all_ends_other_sessions(client, other_client, registered):
    login(other_client)
    assert me(other_client) == 200
    r = client.post("/api/auth/logout-all")
    assert (r.status_code, r.json()) == (200, {"success": True})
    assert "session" not in client.cookies
    assert [me(client), me(other_client)] == [401, 401]
    # Signing in again works, also a second time after another sign-out everywhere.
    assert login(other_client).status_code == 200 and me(other_client) == 200
    other_client.post("/api/auth/logout-all")
    assert login(client).status_code == 200 and me(client) == 200


def test_logout_all_leaves_other_people_alone(client, other_client, registered):
    register(other_client, "b")
    client.post("/api/auth/logout-all")
    assert me(other_client) == 200


def test_logout_all_needs_a_session(client, other_client, registered):
    assert other_client.post("/api/auth/logout-all").status_code == 401
    assert me(client) == 200


# ── What ends a session ─────────────────────────────────────────────────────

def test_password_reset_ends_existing_sessions(client, other_client, registered, reset_token):
    token = reset_token(other_client)
    assert me(client) == 200  # asking for a link changes nothing
    r = other_client.post("/api/auth/reset-password", json={"token": token, "new_password": "secret2"})
    assert r.status_code == 200
    assert me(client) == 401
    assert login(client).status_code == 401
    assert login(client, "secret2").status_code == 200 and me(client) == 200


def test_a_failed_password_reset_ends_nothing(client, other_client, registered):
    r = other_client.post("/api/auth/reset-password", json={"token": "not a token", "new_password": "secret2"})
    assert r.status_code == 400
    assert me(client) == 200


def token_for(user_id, **claims):
    return jwt.encode({"userId": user_id, "exp": datetime.utcnow() + timedelta(days=1), **claims}, SECRET_KEY, algorithm=ALGORITHM)


def test_token_from_before_the_upgrade_stays_valid(client, other_client, registered):
    other_client.cookies.set("session", token_for(registered))  # without an epoch
    assert me(other_client) == 200
    client.post("/api/auth/logout-all")
    assert me(other_client) == 401


def test_deleted_account_is_signed_out(client, other_client, registered):
    login(other_client)
    assert client.delete("/api/users/me").status_code == 200
    assert me(other_client) == 401


def test_reset_token_is_not_a_session(client, other_client, registered, reset_token):
    other_client.cookies.set("session", reset_token(client))
    assert me(other_client) == 401


def test_deleting_an_account_can_name_it_so_that_no_other_one_goes(client, other_client, registered):
    """A page can still show one person's settings when somebody else has signed in over them."""
    ben = register(other_client, "b").json()["userId"]
    client.cookies.set("session", other_client.cookies["session"])
    refused = client.delete(f"/api/users/me?user_id={registered}")
    assert (refused.status_code, refused.json()) == (401, {"detail": "Someone else is signed in."})
    assert me(other_client) == 200
    assert client.delete(f"/api/users/me?user_id={ben}").status_code == 200
    assert me(other_client) == 401
