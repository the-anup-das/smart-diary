"""Deleting an account also removes what the AI remembered about that person.

The store is the Qdrant library's own in-process one, which keeps its data in this process and contacts nothing.
"""
import threading
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient, models as qdrant
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import forgetting
import memory_service
import models
import server_settings
from database import get_db
from routers import users
from routers.auth import verify_session

ME, OTHER = "user-1", "user-2"
OURS = ["diary_memories", "diary_memories_entities", "diary_memories_nomic", "diary_memories_nomic_entities"]


@pytest.fixture()
def store(monkeypatch):
    client = QdrantClient(":memory:")
    for number, name in enumerate([*OURS, "someone_elses", "diary_memoriesx"]):
        client.create_collection(name, vectors_config=qdrant.VectorParams(size=2 + number % 2, distance=qdrant.Distance.COSINE))
        client.upsert(name, [qdrant.PointStruct(id=i, vector=[0.1] * (2 + number % 2), payload={"user_id": user, "data": "a fact"})
                             for i, user in enumerate([ME, OTHER, ME] + [ME] * 200)])
    monkeypatch.setattr(memory_service, "_store", lambda: client)
    monkeypatch.setattr(memory_service, "_forgotten", set())
    monkeypatch.setattr(client, "close", lambda: None)
    return client


def left(client, user_id):
    condition = qdrant.Filter(must=[qdrant.FieldCondition(key="user_id", match=qdrant.MatchValue(value=user_id))])
    return {c.name: client.count(c.name, count_filter=condition).count for c in client.get_collections().collections}


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    with sessionmaker(bind=engine, autoflush=False, autocommit=False)() as session:
        for id_ in (ME, OTHER):
            session.add(models.User(id=id_, email=f"{id_}@x.io", password="x"))
        session.commit()
        yield session
    engine.dispose()


@pytest.fixture()
def client(db_session):
    app = FastAPI()
    app.include_router(users.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[verify_session] = lambda: ME
    return TestClient(app)


def test_deleting_the_account_removes_the_persons_memories_of_every_embedder(client, db_session, store, monkeypatch):
    monkeypatch.setattr(memory_service, "get_memory", lambda *a: pytest.fail("needs no embedder and no model"))
    assert client.delete("/api/users/me").status_code == 200
    assert left(store, ME) == dict.fromkeys(OURS, 0) | {"someone_elses": 202, "diary_memoriesx": 202}
    assert set(left(store, OTHER).values()) == {1}
    assert [user.id for user in db_session.query(models.User)] == [OTHER]


def test_the_memories_go_only_after_the_account_is_gone(client, db_session, monkeypatch):
    seen = []
    monkeypatch.setattr(memory_service, "forget_person", lambda user_id: seen.append((user_id, db_session.in_transaction(), db_session.query(models.User).count())))
    assert client.delete("/api/users/me").status_code == 200
    assert seen == [(ME, False, 1)]


def test_an_account_that_could_not_be_deleted_keeps_its_memories(client, db_session, monkeypatch):
    monkeypatch.setattr(memory_service, "forget_person", lambda user_id: pytest.fail("too early"))
    monkeypatch.setattr(db_session, "commit", lambda: (_ for _ in ()).throw(RuntimeError("database gone")))
    with pytest.raises(RuntimeError):
        client.delete("/api/users/me")


def test_the_account_goes_even_if_the_store_cannot_be_reached(client, db_session, monkeypatch, capsys):
    monkeypatch.setattr(memory_service, "_forgotten", set())
    monkeypatch.setenv("QDRANT_HOST", "store")

    def unreachable():
        raise ConnectionError("refused")

    monkeypatch.setattr(memory_service, "_store", unreachable)
    assert client.delete("/api/users/me").status_code == 200
    assert db_session.get(models.User, ME) is None
    lines = [line for line in capsys.readouterr().out.splitlines() if ME in line]
    assert len(lines) == 1 and "@x.io" not in lines[0]
    assert 'http://store:6333/collections/<name>/points/delete' in lines[0]
    assert '{"filter": {"must": [{"key": "user_id", "match": {"value": "user-1"}}]}}' in lines[0]


def test_one_collection_that_fails_does_not_keep_the_others(store, monkeypatch, capsys):
    delete = store.delete

    def failing(collection_name, **options):
        if collection_name == "diary_memories":
            raise RuntimeError("locked")
        return delete(collection_name, **options)

    monkeypatch.setattr(store, "delete", failing)
    memory_service.forget_person(ME)
    assert {name: count for name, count in left(store, ME).items() if name in OURS} == dict.fromkeys(OURS, 0) | {"diary_memories": 202}
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "diary_memories." in out and "nomic" not in out


# ── An entry being stored at that moment ────────────────────────────────────

@pytest.fixture()
def slow_memory(store, monkeypatch):
    """A memory client that waits in the middle of storing an entry, and then stores two facts or fails after them."""
    slow = SimpleNamespace(started=threading.Event(), go_on=threading.Event(), error=None, calls=0)

    def add(messages, user_id, metadata):
        slow.calls += 1
        slow.started.set()
        assert slow.go_on.wait(10)
        store.upsert("diary_memories", [qdrant.PointStruct(id=1000 + i, vector=[0.1, 0.1], payload={"user_id": user_id}) for i in range(2)])
        if slow.error:
            raise slow.error
        return {"results": [1, 2]}

    monkeypatch.setenv("OPENAI_API_KEY", "sk")
    monkeypatch.setattr(memory_service, "open_memory", lambda preferences: memory_service.OpenMemory(SimpleNamespace(add=add), (), ""))
    return slow


@pytest.mark.parametrize("error", [None, RuntimeError("lost the connection")])
def test_an_entry_being_stored_leaves_nothing_behind(store, slow_memory, error, capsys):
    slow_memory.error = error
    answers = []
    storing = threading.Thread(target=lambda: answers.append(memory_service.ingest_diary_entry(ME, "text", "2026-12-20", {})))
    storing.start()
    assert slow_memory.started.wait(10)
    memory_service.forget_person(ME)
    assert left(store, ME)["diary_memories"] == 0
    slow_memory.go_on.set()
    storing.join(10)
    assert left(store, ME)["diary_memories"] == 0 and answers == [False]


def test_nothing_is_stored_for_someone_who_is_gone(store, slow_memory, capsys):
    slow_memory.go_on.set()
    memory_service.forget_person(ME)
    assert memory_service.ingest_diary_entry(ME, "text", "2026-12-20", {}) is False and slow_memory.calls == 0
    assert memory_service.ingest_diary_entry(OTHER, "text", "2026-12-20", {}) is True


def test_what_mem0_kept_in_this_process_goes_too(store, monkeypatch):
    monkeypatch.setattr(memory_service, "_memory_clients", {"a": object()})
    memory_service.forget_person(ME)
    assert memory_service._memory_clients == {}


def test_without_a_store_nothing_is_asked(client, db_session, monkeypatch, capsys):
    monkeypatch.setenv("QDRANT_HOST", "")
    monkeypatch.setattr(memory_service, "_forgotten", set())
    monkeypatch.setattr(memory_service, "_store", lambda: pytest.fail("there is none"))
    assert client.delete("/api/users/me").status_code == 200
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and ME in out and "switched off" in out


def test_the_store_is_the_one_in_the_environment(monkeypatch):
    seen = []
    monkeypatch.setenv("QDRANT_HOST", "store")
    monkeypatch.setenv("QDRANT_PORT", "7000")
    monkeypatch.setattr(memory_service, "QdrantClient", lambda **options: seen.append(options))
    memory_service._store()
    assert (seen[0]["host"], seen[0]["port"]) == ("store", 7000) and seen[0]["timeout"] <= 10
    config, _ = memory_service.build_mem0_config({})
    assert (config["vector_store"]["config"]["host"], config["vector_store"]["config"]["port"]) == ("store", 7000)


def test_the_answer_does_not_wait_for_the_store(db_session, client, monkeypatch):
    """Until it comes, the page that deleted the account cannot tell the other tabs, which already find the session over."""
    seen = []

    class Answers:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            async def noted(message):
                await send(message)
                if message["type"] == "http.response.body":
                    seen.append("answered")
            await self.app(scope, receive, noted)

    client.app.add_middleware(Answers)
    monkeypatch.setattr(memory_service, "forget_person", lambda user_id: seen.append(f"forgot {user_id}"))
    assert client.delete("/api/users/me").status_code == 200
    assert seen == ["answered", f"forgot {ME}"]


def test_an_account_that_is_not_deleted_keeps_its_memories(client, db_session, store):
    before = left(store, ME), left(store, OTHER)
    assert client.delete(f"/api/users/me?user_id={OTHER}").status_code == 401  # the page of someone who is no longer signed in
    assert (left(store, ME), left(store, OTHER)) == before
    assert db_session.query(models.User).count() == 2


# ── When the process stops first ────────────────────────────────────────────

@pytest.fixture()
def notes(db_session):
    """Whose memories the database says are still to be removed."""
    def read():
        db_session.rollback()
        return [row.key for row in db_session.query(models.ServerSetting)]
    return read


@pytest.fixture()
def new_session(db_session):
    return sessionmaker(bind=db_session.get_bind(), autoflush=False, autocommit=False)


def next_start(new_session):
    """What main.py does. A new process has forgotten who was deleted."""
    memory_service._forgotten.clear()
    forgetting.finish_open(new_session, runner=lambda work: work())


def test_a_note_is_gone_with_the_memories(client, notes, store):
    assert client.delete("/api/users/me").status_code == 200
    assert notes() == [] and left(store, ME)["diary_memories"] == 0


def test_memories_that_were_left_are_removed_at_the_next_start(client, db_session, notes, new_session, store, monkeypatch):
    with monkeypatch.context() as stopped:
        stopped.setattr(memory_service, "forget_person", lambda user_id: False)
        assert client.delete("/api/users/me").status_code == 200
    assert notes() == [f"forget_memories:{ME}"] and left(store, ME)["diary_memories"] > 0
    next_start(new_session)
    assert notes() == [] and [left(store, ME)[name] for name in OURS] == [0] * 4 and set(left(store, OTHER).values()) == {1}


def test_the_note_holds_the_id_only_and_is_no_setting(client, db_session, notes, monkeypatch):
    monkeypatch.setattr(memory_service, "forget_person", lambda user_id: False)
    client.delete("/api/users/me")
    row = db_session.query(models.ServerSetting).one()
    assert (row.key, row.value, row.updated_by) == (f"forget_memories:{ME}", True, None)
    server_settings.load(db_session)
    assert ME not in str(server_settings.public_view())


def test_a_deletion_that_failed_leaves_no_note(client, db_session, notes, monkeypatch):
    with monkeypatch.context() as failing:
        failing.setattr(db_session, "commit", lambda: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            client.delete("/api/users/me")
    assert notes() == [] and db_session.get(models.User, ME) is not None


def test_the_note_stays_while_the_store_is_away(client, notes, new_session, store, monkeypatch, capsys):
    """A store that starts together with the app is waited for. One that never answers is asked again at the start after this one."""
    waits = []
    monkeypatch.setattr(forgetting.time, "sleep", waits.append)
    with monkeypatch.context() as away:
        away.setattr(memory_service, "_store", lambda: 1 / 0)
        client.delete("/api/users/me")
        next_start(new_session)
        assert notes() == [f"forget_memories:{ME}"] and 60 <= sum(waits) <= 3600
        assert "The next start tries again" in capsys.readouterr().out
        away.setattr(forgetting.time, "sleep", lambda seconds: away.setattr(memory_service, "_store", lambda: store))
        next_start(new_session)
    assert notes() == [] and left(store, ME)["diary_memories"] == 0


def test_the_note_stays_while_the_memory_is_off(client, notes, new_session, store, monkeypatch, capsys):
    with monkeypatch.context() as off:
        off.setenv("QDRANT_HOST", "")
        client.delete("/api/users/me")
        capsys.readouterr()
        next_start(new_session)
        assert notes() == [f"forget_memories:{ME}"] and capsys.readouterr().out == ""
    next_start(new_session)
    assert notes() == []


def test_an_entry_being_stored_keeps_the_note(store, slow_memory, db_session, notes, new_session, capsys):
    """Its facts are removed when it is done. If the process stops before that, only the note knows about them."""
    forgetting.note(db_session, ME)
    db_session.commit()
    storing = threading.Thread(target=lambda: memory_service.ingest_diary_entry(ME, "text", "2026-12-20", {}))
    storing.start()
    assert slow_memory.started.wait(10)
    forgetting.forget(ME, new_session)
    assert notes() == [f"forget_memories:{ME}"]
    slow_memory.go_on.set()
    storing.join(10)
    next_start(new_session)
    assert notes() == []


def test_the_start_does_not_wait(new_session, db_session, store, monkeypatch):
    forgetting.note(db_session, ME)
    db_session.commit()
    go_on, seen = threading.Event(), threading.Event()
    monkeypatch.setattr(memory_service, "store_answers", lambda: go_on.wait(10))
    monkeypatch.setattr(forgetting, "forget", lambda user_id, session_factory: seen.set())
    forgetting.finish_open(new_session)
    assert not seen.is_set()
    go_on.set()
    assert seen.wait(10)


def test_a_start_without_the_table_goes_on(tmp_path, capsys):
    """An install that is told to run on an old schema."""
    engine = create_engine(f"sqlite:///{tmp_path}/old.db")
    forgetting.finish_open(sessionmaker(bind=engine), runner=lambda work: work())
    assert "OperationalError" in capsys.readouterr().out
    engine.dispose()
