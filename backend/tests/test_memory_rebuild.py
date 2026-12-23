"""Rebuilding a person's long-term memory from their analysed entries, and what the status says meanwhile."""
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import memory_rebuild
import memory_service
import models
import rate_limit
import server_settings
from database import get_db
from memory_rebuild import start_rebuild, status
from routers import memory
from routers.auth import verify_session

ME = "user-1"
IDLE = {"state": "idle", "done": 0, "total": 0, "error": None, "failed_entries": 0}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk")
    for name in ("OPENAI_BASE_URL", "EMBEDDING_BASE_URL", "EMBEDDING_MODEL", "USE_LOCAL_LLM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(memory_rebuild, "_rebuilds", {})


@pytest.fixture()
def new_session(tmp_path):
    """Sessions with a connection each, as in the app: one sees only what another has committed."""
    engine = create_engine(f"sqlite:///{(tmp_path / 'diary.db').as_posix()}")
    models.Base.metadata.create_all(bind=engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False)
    engine.dispose()


@pytest.fixture()
def db_session(new_session):
    with new_session() as db:
        for id_ in (ME, "user-2"):
            db.add(models.User(id=id_, email=f"{id_}@x.io", password="x", preferences={"ai_mode": "cloud"}))
        # Stored in another order than the days they are about. "raw" was never analysed, "gone" was deleted.
        for id_, day, analysed, deleted in (("late", "2026-12-20", True, False), ("raw", "2026-12-10", False, False),
                                            ("gone", "2026-12-05", True, True), ("early", "2026-12-01", True, False)):
            add_entry(db, id_, day, analysed, deleted)
        add_entry(db, "theirs", "2026-12-02", user_id="user-2")
        yield db


def add_entry(db, id_, day, analysed=True, deleted=False, user_id=ME, content=None):
    db.add(models.JournalEntry(id=id_, user_id=user_id, entry_day=day, content=content or f"<p>Text of <b>{id_}</b></p>", is_deleted=deleted,
                               date=datetime(2026, 12, 23)))
    if analysed:
        db.add(models.FeedbackReport(journal_entry_id=id_))
    db.commit()


@pytest.fixture()
def fakes(monkeypatch):
    """The memory as recorded functions. `during` runs while an entry is ingested, and can raise or return False."""
    fake = SimpleNamespace(calls=[], problem=None, deleted=True, during=lambda text: True, count=3)

    def storing_problem(memory, text, preferences=None):
        fake.calls.append(("probe", text))
        return fake.problem

    def delete_all_memories(user_id, embedder=None):
        fake.calls.append(("delete", user_id))
        return fake.deleted

    def store_entry(user_id, read):
        turn = read()
        if turn is None:
            return None
        fake.calls.append(("ingest", user_id, turn.text, turn.day, turn.preferences["ai_mode"]))
        return fake.during(turn.text)

    monkeypatch.setattr(memory_service, "storing_problem", storing_problem)
    monkeypatch.setattr(memory_service, "delete_all_memories", delete_all_memories)
    monkeypatch.setattr(memory_service, "store_entry", store_entry)
    monkeypatch.setattr(memory_service, "open_memory", lambda preferences=None: memory_service.OpenMemory(None, memory_service.embedder_in_use(), memory_service.build_mem0_config(preferences)[1]))
    monkeypatch.setattr(memory_service, "count_memories", lambda user_id: fake.count)
    fake.ingested = lambda: [call[3] for call in fake.calls if call[0] == "ingest"]
    fake.kinds = lambda: [call[0] for call in fake.calls]
    return fake


def rebuild(new_session, user_id=ME):
    return start_rebuild(user_id, new_session, runner=lambda work: work())


def change(new_session, change_it):
    """What another request does meanwhile."""
    with new_session() as other:
        change_it(other)
        other.commit()


# ── What is rebuilt ─────────────────────────────────────────────────────────

def test_rebuild_ingests_every_analysed_entry_oldest_first(db_session, new_session, fakes):
    assert rebuild(new_session) is True
    assert [call for call in fakes.calls if call[0] == "ingest"] == [
        ("ingest", ME, "Text of early", "2026-12-01", "cloud"), ("ingest", ME, "Text of late", "2026-12-20", "cloud")]
    assert status(ME) == {"state": "done", "done": 2, "total": 2, "error": None, "failed_entries": 0}
    assert status("user-2") == IDLE


def test_rebuild_clears_this_persons_memories_first(db_session, new_session, fakes):
    rebuild(new_session)
    assert fakes.kinds() == ["probe", "delete", "ingest", "ingest"] and fakes.calls[1] == ("delete", ME)
    assert fakes.calls[0] == ("probe", "Text of early")


def test_without_analysed_entries_only_the_old_memories_go(db_session, new_session, fakes):
    """There is nothing to store, so it does not matter whether that would work."""
    for id_ in ("early", "late"):
        db_session.get(models.JournalEntry, id_).is_deleted = True
    db_session.commit()
    assert rebuild(new_session) is True
    assert fakes.calls == [("delete", ME)] and status(ME) == IDLE | {"state": "done"}


def test_old_memories_that_stay_without_entries_are_a_failure(db_session, new_session, fakes):
    db_session.query(models.FeedbackReport).delete()
    db_session.commit()
    fakes.deleted = False
    rebuild(new_session)
    assert status(ME)["state"] == "failed" and status(ME)["error"] == HALFWAY


def test_when_all_entries_are_deleted_meanwhile_the_old_memories_go(db_session, new_session, fakes):
    waiting = []
    start_rebuild(ME, new_session, runner=waiting.append)
    change(new_session, lambda db: db.query(models.JournalEntry).update({"is_deleted": True}))
    waiting[0]()
    assert fakes.calls == [("delete", ME)] and status(ME)["state"] == "done"


def test_an_entry_emptied_since_its_analysis_is_no_failure(db_session, new_session, fakes):
    db_session.get(models.JournalEntry, "early").content = "<p> </p>"
    db_session.commit()
    rebuild(new_session)
    assert fakes.ingested() == ["2026-12-20"] and status(ME) == {"state": "done", "done": 2, "total": 2, "error": None, "failed_entries": 0}


# ── When something fails ────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["raises", "says so"])
def test_a_failing_entry_does_not_stop_the_rest(db_session, new_session, fakes, how, capsys):
    def during(text):
        if "early" in text and how == "raises":
            raise RuntimeError("broken")
        return "early" not in text

    fakes.during = during
    rebuild(new_session)
    assert fakes.ingested() == ["2026-12-01", "2026-12-20"]
    assert status(ME) == {"state": "done", "done": 2, "total": 2, "error": None, "failed_entries": 1}


def test_when_every_entry_fails_the_rebuild_failed(db_session, new_session, fakes):
    fakes.during = lambda text: False
    rebuild(new_session)
    assert status(ME) == {"state": "failed", "done": 2, "total": 2, "error": "none of your entries could be stored." + INCOMPLETE, "failed_entries": 2}


def test_a_memory_that_could_not_be_filled_again_is_not_emptied(db_session, new_session, fakes):
    fakes.problem = "the embedder did not answer."
    rebuild(new_session)
    assert fakes.kinds() == ["probe"]
    assert status(ME) == {"state": "failed", "done": 0, "total": 2, "failed_entries": 0,
                          "error": "the embedder did not answer. Your memory was left as it is."}


INCOMPLETE = " Your memory is incomplete now. Start the rebuild again."
HALFWAY = "some of your old memories may already be gone." + INCOMPLETE
WRONG_SIZE = "the vector size is not the one of the embedding model. The owner can correct it under Settings, Server, Memory indexing."


def test_a_wrong_vector_size_is_said(db_session, new_session, fakes):
    fakes.problem = WRONG_SIZE
    rebuild(new_session)
    assert fakes.kinds() == ["probe"] and status(ME)["error"] == WRONG_SIZE + " Your memory was left as it is."


def test_nothing_is_added_to_memories_that_could_not_be_removed(db_session, new_session, fakes):
    fakes.deleted = False
    rebuild(new_session)
    assert fakes.kinds() == ["probe", "delete"]
    assert status(ME)["state"] == "failed" and status(ME)["error"] == HALFWAY


def test_an_unexpected_error_ends_the_rebuild_and_is_not_shown(db_session, new_session, fakes, monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise RuntimeError("sk-secret at http://me:pw@box")

    monkeypatch.setattr(memory_service, "storing_problem", broken)
    rebuild(new_session)
    assert status(ME)["state"] == "failed" and status(ME)["error"] == "something went wrong. The server's log says more. Your memory was left as it is."
    out = capsys.readouterr().out
    assert "RuntimeError" in out and "sk-secret" not in out
    assert rebuild(new_session) is True  # it can be started again


# ── What changes meanwhile ──────────────────────────────────────────────────

def test_second_rebuild_while_running_is_refused(db_session, new_session, fakes):
    waiting = []
    assert start_rebuild(ME, new_session, runner=waiting.append) is True
    assert status(ME) == {"state": "running", "done": 0, "total": 2, "error": None, "failed_entries": 0}
    assert start_rebuild(ME, new_session, runner=waiting.append) is False and len(waiting) == 1
    assert start_rebuild("user-2", new_session, runner=waiting.append) is True  # someone else's is their own
    waiting[0]()
    assert status(ME)["state"] == "done" and rebuild(new_session) is True


def test_a_rebuild_that_could_not_be_started_is_not_running(db_session, new_session, fakes):
    def no_thread(work):
        raise RuntimeError("can't start new thread")

    with pytest.raises(RuntimeError):
        start_rebuild(ME, new_session, runner=no_thread)
    assert status(ME) == IDLE and rebuild(new_session) is True


def test_an_entry_deleted_meanwhile_is_skipped(db_session, new_session, fakes):
    def during(text):
        change(new_session, lambda db: setattr(db.get(models.JournalEntry, "late"), "is_deleted", True))
        return True

    fakes.during = during
    rebuild(new_session)
    assert fakes.ingested() == ["2026-12-01"] and status(ME) == {"state": "done", "done": 2, "total": 2, "error": None, "failed_entries": 0}


def test_text_and_choice_of_model_are_read_when_an_entrys_turn_comes(db_session, new_session, fakes):
    def edit(db):
        db.get(models.JournalEntry, "late").content = "<p>New text</p>"
        db.get(models.User, ME).preferences = {"ai_mode": "local"}

    fakes.during = lambda text: change(new_session, edit) or True
    rebuild(new_session)
    assert fakes.calls[-1] == ("ingest", ME, "New text", "2026-12-20", "local")


def test_deleting_the_account_stops_the_rebuild(db_session, new_session, fakes):
    fakes.during = lambda text: change(new_session, lambda db: db.delete(db.get(models.User, ME))) or True
    rebuild(new_session)
    assert fakes.ingested() == ["2026-12-01"] and status(ME) == IDLE


def test_pausing_the_ai_stops_the_rebuild(db_session, new_session, fakes):
    fakes.during = lambda text: change(new_session, lambda db: setattr(db.get(models.User, ME), "preferences", {"pause_ai": True})) or True
    rebuild(new_session)
    assert fakes.ingested() == ["2026-12-01"]
    assert status(ME)["state"] == "failed" and status(ME)["error"] == "AI analysis is paused in your settings." + INCOMPLETE


def test_another_embedder_stops_the_rebuild(db_session, new_session, fakes):
    """Its memories are kept apart, so the rest would land in a memory that was neither emptied nor complete."""
    def other_embedder(text):
        with new_session() as db:
            server_settings.update(db, set_={"embedding_model": "nomic"}, unset=[], secrets={}, user_id="user-2")
        return True

    fakes.during = other_embedder
    rebuild(new_session)
    assert fakes.ingested() == ["2026-12-01"]
    assert status(ME)["state"] == "failed" and status(ME)["error"] == "the embedding model was changed." + INCOMPLETE


# ── The endpoints ───────────────────────────────────────────────────────────

@pytest.fixture()
def client(db_session, new_session, monkeypatch):
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_DISABLED", True)
    monkeypatch.setattr(memory, "SessionLocal", new_session)
    monkeypatch.setattr(memory_rebuild, "_in_background", lambda work: work())
    app = FastAPI()
    app.include_router(memory.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[verify_session] = lambda: ME
    return TestClient(app)


def test_status_endpoint_counts(client, fakes):
    assert client.get("/api/memory/status").json() == {
        "embedding_model": "text-embedding-3-small", "embedding_host": "api.openai.com", "memories": 3, "enabled": True, "available": True,
        "analysed_entries": 2, "rebuild": IDLE}


def test_the_status_says_when_the_store_cannot_be_reached(client, fakes):
    fakes.count = None
    answer = client.get("/api/memory/status").json()
    assert answer["enabled"] is True and answer["available"] is False and answer["memories"] == 0 and answer["analysed_entries"] == 2


def test_the_status_shows_no_login_of_the_embedder(client, fakes, monkeypatch):
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://me:secret@embed-server:8081/v1")
    assert client.get("/api/memory/status").json()["embedding_host"] == "embed-server:8081"


def test_the_endpoint_starts_a_rebuild(client, fakes):
    answer = client.post("/api/memory/rebuild")
    assert answer.status_code == 202 and answer.json() == {"started": True, "total": 2}
    assert client.get("/api/memory/status").json()["rebuild"] == {"state": "done", "done": 2, "total": 2, "error": None, "failed_entries": 0}


def test_the_endpoint_refuses_a_second_rebuild(client, fakes, monkeypatch):
    monkeypatch.setattr(memory_rebuild, "_in_background", lambda work: None)
    client.post("/api/memory/rebuild")
    answer = client.post("/api/memory/rebuild")
    assert answer.status_code == 409 and answer.json() == {"detail": "A rebuild is already running."}


OFF = "Long-term memory is switched off on this server."


@pytest.mark.parametrize("host", ["", "  "])
def test_a_server_without_a_store_says_so_and_refuses_a_rebuild(client, monkeypatch, host):
    monkeypatch.setenv("QDRANT_HOST", host)
    answer = client.get("/api/memory/status").json()
    assert answer["enabled"] is False and answer["available"] is False and answer["memories"] == 0 and answer["analysed_entries"] == 2
    answer = client.post("/api/memory/rebuild")
    assert answer.status_code == 503 and answer.json() == {"detail": OFF}
    assert client.get("/api/memory/status").json()["rebuild"] == IDLE


def test_a_failed_rebuild_can_be_tried_again_several_times(client, fakes, monkeypatch):
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_DISABLED", False)
    monkeypatch.setattr(rate_limit, "_hits", type(rate_limit._hits)(rate_limit._hits.default_factory))
    assert [client.post("/api/memory/rebuild").status_code for _ in range(11)] == [202] * 10 + [429]


def test_the_endpoints_need_a_session():
    app = FastAPI()
    app.include_router(memory.router)
    assert TestClient(app).get("/api/memory/status").status_code == 401
    assert TestClient(app).post("/api/memory/rebuild").status_code == 401


def test_the_default_runner_is_a_daemon_thread(db_session, new_session, fakes):
    import threading
    seen = []
    done = threading.Event()

    def during(text):
        seen.append(threading.current_thread().daemon)
        if "late" in text:
            done.set()
        return True

    fakes.during = during
    assert start_rebuild(ME, new_session) is True
    assert done.wait(10) and seen == [True, True] and threading.current_thread().daemon is False
