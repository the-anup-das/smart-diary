"""A rebuild on the real mem0, while something else happens at the same time. Store, model and embedder are in this process."""
import threading
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import memory_rebuild
import memory_service
import models
import server_settings
from preferences_store import reader
from tests.in_process_memory import facts, fill, install, size

ME = "user-1"
INCOMPLETE = " Your memory is incomplete now. Start the rebuild again."
CHANGED = "the embedding model was changed." + INCOMPLETE
LEFT = " Your memory was left as it is."


@pytest.fixture()
def mem0(monkeypatch):
    for name in ("OPENAI_BASE_URL", "EMBEDDING_BASE_URL", "EMBEDDING_MODEL", "EMBEDDING_API_KEY", "USE_LOCAL_LLM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EMBEDDING_DIMS", "3")
    monkeypatch.setattr(memory_rebuild, "_rebuilds", {})
    monkeypatch.setattr(memory_service, "_people", {})
    yield install(monkeypatch)
    memory_service.reset_clients()


@pytest.fixture()
def diary(tmp_path):
    """The person's entries, written and analysed as the app does it."""
    engine = create_engine(f"sqlite:///{(tmp_path / 'diary.db').as_posix()}")
    models.Base.metadata.create_all(bind=engine)
    new_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with new_session() as db:
        db.add(models.User(id=ME, email="a@x.io", password="x", preferences={}))
        db.commit()

    def analyse(day, text):
        with new_session() as db:
            entry = models.JournalEntry(user_id=ME, entry_day=day, content=f"<p>{text}</p>")
            db.add(entry)
            db.flush()
            db.add(models.FeedbackReport(journal_entry_id=entry.id))
            db.commit()

    yield SimpleNamespace(new_session=new_session, analyse=analyse, rebuild=lambda: memory_rebuild.start_rebuild(ME, new_session, runner=lambda work: work()))
    engine.dispose()


def choose_embedder(diary, model):
    with diary.new_session() as db:
        server_settings.update(db, set_={"embedding_model": model}, unset=[], secrets={}, user_id=ME)
    memory_service.reset_clients()


def once(action, when=lambda text: True):
    """Runs `action` the first time the model is asked something that fits."""
    done = []

    def during(text):
        if not done and when(text):
            done.append(True)
            action()
    return during


def is_probe(text):
    return "JSON object" in text


def test_a_rebuild(mem0, diary):
    diary.analyse("2026-12-02", "second")
    diary.analyse("2026-12-01", "first")
    fill(mem0.store, "diary_memories", 3, ME, "user-2")
    diary.rebuild()
    assert facts(mem0.store) == [("Fact: first", "2026-12-01"), ("Fact: second", "2026-12-02")] and len(facts(mem0.store, "user-2")) == 1
    assert memory_rebuild.status(ME) == {"state": "done", "done": 2, "total": 2, "error": None, "failed_entries": 0}


# ── Something changes before the delete ─────────────────────────────────────

def prefer(diary, **preferences):
    with diary.new_session() as db:
        db.get(models.User, ME).preferences = preferences
        db.commit()


def delete_account(diary):
    with diary.new_session() as db:
        db.delete(db.get(models.User, ME))
        db.commit()


def save(diary, **settings):
    with diary.new_session() as db:
        server_settings.update(db, set_=settings, unset=[], secrets={}, user_id=ME)
    memory_service.reset_clients()


CHANGES = {
    "paused": (lambda diary, env: prefer(diary, pause_ai=True), "AI analysis is paused in your settings."),
    "switched to local": (lambda diary, env: prefer(diary, ai_mode="local"), "the model was changed."),
    "another cloud model": (lambda diary, env: save(diary, cloud_model="other"), "the model was changed."),
    "another embedder": (lambda diary, env: save(diary, embedding_model="nomic"), "the embedding model was changed."),
    "another embedder's address": (lambda diary, env: save(diary, embedding_base_url="http://embed:8081/v1"), "the embedding model was changed."),
    "no key": (lambda diary, env: env.delenv("OPENAI_API_KEY"), "no cloud model is configured on this server."),
    "another key": (lambda diary, env: env.setenv("OPENAI_API_KEY", "sk-other"), "the model was changed."),
    "switched off": (lambda diary, env: env.setenv("QDRANT_HOST", ""), "long-term memory is switched off on this server."),
    "account gone": (lambda diary, env: delete_account(diary), None),
}


# What was chosen between the request and the work is simply what the rebuild tries and uses. The others stop it there too.
STOPS_AT_THE_START = "paused", "no key", "switched off", "account gone"


@pytest.mark.parametrize("change, moment", [
    *((change, moment) for change in CHANGES for moment in ("the probe", "the wait")), *((change, "the start") for change in STOPS_AT_THE_START),
])
def test_a_change_before_the_delete_leaves_the_memory(mem0, diary, monkeypatch, change, moment):
    make, reason = CHANGES[change]
    diary.analyse("2026-12-01", "first")
    fill(mem0.store, "diary_memories", 3, ME, count=4)
    fill(mem0.store, "diary_memories_nomic", 3, ME, count=4)
    lock = memory_service._person(ME).lock

    def while_an_entry_is_stored():
        lock.acquire()
        threading.Timer(0.3, lambda: (make(diary, monkeypatch), lock.release())).start()

    if moment == "the start":
        read = memory_rebuild._entry_ids  # after the request, before the work
        monkeypatch.setattr(memory_rebuild, "_entry_ids", once_after(read, lambda: make(diary, monkeypatch)))
    else:
        mem0.model.during = once(while_an_entry_is_stored if moment == "the wait" else lambda: make(diary, monkeypatch), is_probe)
    diary.rebuild()
    assert len(facts(mem0.store)) == len(facts(mem0.store, ME, "diary_memories_nomic")) == 4
    status = memory_rebuild.status(ME)
    if reason:
        assert status["state"] == "failed" and status["error"] == reason + LEFT and status["done"] == 0
    else:
        assert status["state"] == "idle"


def test_a_choice_made_before_the_work_starts_is_the_one_tried(mem0, diary, monkeypatch):
    diary.analyse("2026-12-01", "first")
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://box:8080/v1")
    asked, problem = [], memory_service.storing_problem
    monkeypatch.setattr(memory_service, "storing_problem", lambda memory, text, preferences: asked.append(preferences) or problem(memory, text, preferences))
    monkeypatch.setattr(memory_rebuild, "_entry_ids", once_after(memory_rebuild._entry_ids, lambda: prefer(diary, ai_mode="local")))
    diary.rebuild()
    assert asked == [{"ai_mode": "local"}] and memory_rebuild.status(ME)["state"] == "done"


def once_after(function, action):
    done = []

    def wrapped(*args):
        answer = function(*args)
        if not done:
            done.append(True)
            action()
        return answer
    return wrapped


def test_a_fallback_switched_meanwhile_does_not_matter(mem0, diary):
    """The memory never uses it."""
    diary.analyse("2026-12-01", "first")
    mem0.model.during = once(lambda: prefer(diary, local_llm_fallback=False, theme="dark"), is_probe)
    diary.rebuild()
    assert facts(mem0.store) == [("Fact: first", "2026-12-01")] and memory_rebuild.status(ME)["state"] == "done"


# ── And after it ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("change", ["paused", "no key", "switched off", "another embedder"])
def test_a_change_after_the_delete_stops_the_rest(mem0, diary, monkeypatch, change):
    make, reason = CHANGES[change]
    diary.analyse("2026-12-01", "first")
    diary.analyse("2026-12-02", "second")
    mem0.model.during = once(lambda: make(diary, monkeypatch), lambda text: not is_probe(text))
    diary.rebuild()
    assert facts(mem0.store) == [("Fact: first", "2026-12-01")]
    assert memory_rebuild.status(ME)["error"] == reason + INCOMPLETE


def test_an_entry_of_the_rebuild_is_read_after_the_wait(mem0, diary):
    """While it waits, the entry is changed and analysed, and the person switches the model. The old text is not stored."""
    diary.analyse("2026-12-01", "first")
    diary.analyse("2026-12-02", "old")
    lock = memory_service._person(ME).lock

    def meanwhile():
        with diary.new_session() as db:
            db.query(models.JournalEntry).filter_by(entry_day="2026-12-02").update({"content": "<p>new</p>"})
            db.commit()
        lock.release()

    read = memory_service.store_entry
    waits = []

    def store_entry(user_id, turn):
        if len(waits) == 1:
            lock.acquire()
            threading.Timer(0.3, meanwhile).start()
        waits.append(True)
        return read(user_id, turn)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(memory_service, "store_entry", store_entry)
        diary.rebuild()
    assert facts(mem0.store) == [("Fact: first", "2026-12-01"), ("Fact: new", "2026-12-02")]


# ── What the person is told ─────────────────────────────────────────────────

def refuse(*args, **options):
    raise ConnectionError("refused, key sk-secret")


def fail_at(call):
    """The database answers until the `call`-th time a session is asked for."""
    calls = []

    def fails(session):
        calls.append(True)
        if len(calls) >= call:
            refuse()
        return session()
    return fails


# Each makes the rebuild stop before the delete, or after it. The changes of settings are in the table above.
BEFORE = {
    "the embedding model did not answer.": lambda mem0, patch: setattr(mem0.embedder, "failing", ("first",)),
    "the model did not answer.": lambda mem0, patch: setattr(mem0.model, "answer", RuntimeError("down")),
    "the memory store cannot be reached.": lambda mem0, patch: patch.setattr(memory_service, "open_memory", lambda preferences: None),
    memory_service.WRONG_SIZE: lambda mem0, patch: setattr(mem0.embedder, "dims", 5),
    "something went wrong. The server's log says more.": lambda mem0, patch: patch.setattr(memory_service, "storing_problem", refuse),
}
AFTER = {
    "none of your entries could be stored.": lambda mem0, patch: patch.setattr(mem0.store, "upsert", refuse),
    "some of your old memories may already be gone.": lambda mem0, patch: patch.setattr(mem0.store, "delete", refuse),
    "something went wrong. The server's log says more.": lambda mem0, patch: patch.setattr(memory_rebuild, "_entry_ids", refuse),
}


@pytest.mark.parametrize("reason", BEFORE)
def test_every_reason_before_the_delete_says_that_the_memory_is_as_it_was(mem0, diary, monkeypatch, capfd, reason):
    diary.analyse("2026-12-01", "first")
    fill(mem0.store, "diary_memories", 3, ME, count=4)
    BEFORE[reason](mem0, monkeypatch)
    diary.rebuild()
    status = memory_rebuild.status(ME)
    assert (status["state"], status["error"]) == ("failed", reason + LEFT) and len(facts(mem0.store)) == 4


@pytest.mark.parametrize("reason", AFTER)
def test_every_reason_after_the_delete_says_that_the_memory_is_incomplete(mem0, diary, monkeypatch, capfd, reason):
    diary.analyse("2026-12-01", "first")
    fill(mem0.store, "diary_memories", 3, ME, count=4)
    mem0.model.during = once(lambda: AFTER[reason](mem0, monkeypatch), is_probe)
    diary.rebuild()
    status = memory_rebuild.status(ME)
    assert (status["state"], status["error"]) == ("failed", reason + INCOMPLETE)
    assert "sk-secret" not in "".join(capfd.readouterr())


@pytest.mark.parametrize("call", range(1, 12))
def test_a_database_that_stops_answering_is_said_rightly_at_every_point(mem0, diary, monkeypatch, capfd, call):
    """Whenever it happens, the sentence agrees with what is left of the memory."""
    for day in ("2026-12-01", "2026-12-02"):
        diary.analyse(day, f"text of {day}")
    fill(mem0.store, "diary_memories", 3, ME, count=4)
    session, fails = diary.new_session, fail_at(call + 1)  # the request itself asks once
    memory_rebuild.start_rebuild(ME, lambda: fails(session), runner=lambda work: work())
    status, left = memory_rebuild.status(ME), facts(mem0.store)
    untouched = left == [("old fact", None)] * 4
    if status["state"] == "done":
        assert not untouched and status["failed_entries"] == 2 - len(left)
    else:
        assert status["state"] == "failed" and status["error"].endswith(LEFT if untouched else INCOMPLETE)


# ── An entry stored after an analysis ───────────────────────────────────────

@pytest.mark.parametrize("change, stored", [("another embedder", True), ("paused", False), ("switched to local", True), ("no key", False), ("account gone", False)])
def test_an_ordinary_entry_that_waited_uses_what_is_chosen_then(mem0, diary, monkeypatch, change, stored):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://box:8080/v1")
    used = []
    opened = memory_service.open_memory
    monkeypatch.setattr(memory_service, "open_memory", lambda preferences=None: used.append(preferences) or opened(preferences))
    lock, answers = memory_service._person(ME).lock, []
    lock.acquire()
    with diary.new_session() as db:
        preferences_now = reader(db, ME, unless_paused=True)
    thread = threading.Thread(target=lambda: answers.append(
        memory_service.ingest_diary_entry(ME, "first", "2026-12-01", {}, preferences_now)))
    thread.start()
    CHANGES[change][0](diary, monkeypatch)
    lock.release()
    thread.join(10)
    assert answers == [stored]
    collection = "diary_memories_nomic" if change == "another embedder" else "diary_memories"
    assert facts(mem0.store, ME, collection) == ([("Fact: first", "2026-12-01")] if stored else [])
    assert used == ([{"ai_mode": "local"}] if change == "switched to local" else [{}] if stored else [])


# ── The embedder changes ────────────────────────────────────────────────────

def test_an_embedder_changed_after_the_delete_gets_none_of_it(mem0, diary):
    diary.analyse("2026-12-01", "first")
    diary.analyse("2026-12-02", "second")
    fill(mem0.store, "diary_memories_nomic", 3, ME)
    mem0.model.during = once(lambda: choose_embedder(diary, "nomic"), lambda text: not is_probe(text))
    diary.rebuild()
    assert facts(mem0.store) == [("Fact: first", "2026-12-01")] and facts(mem0.store, ME, "diary_memories_nomic") == [("old fact", None)]
    assert memory_rebuild.status(ME)["error"] == CHANGED


def test_an_embedder_changed_during_the_last_entry_is_said(mem0, diary):
    diary.analyse("2026-12-01", "first")
    mem0.model.during = once(lambda: choose_embedder(diary, "nomic"), lambda text: not is_probe(text))
    diary.rebuild()
    assert facts(mem0.store) == [("Fact: first", "2026-12-01")] and memory_rebuild.status(ME)["error"] == CHANGED


def test_an_embedder_changed_right_after_the_check_gets_no_entry(mem0, diary, monkeypatch):
    diary.analyse("2026-12-01", "first")
    ingest = memory_service._ingest
    monkeypatch.setattr(memory_service, "_ingest", lambda *args: choose_embedder(diary, "nomic") or ingest(*args))
    diary.rebuild()
    assert facts(mem0.store) == facts(mem0.store, ME, "diary_memories_nomic") == [] and memory_rebuild.status(ME)["error"] == CHANGED


# ── Another entry is stored meanwhile ───────────────────────────────────────

def test_an_entry_analysed_during_the_probe_is_in_the_new_memory(mem0, diary):
    diary.analyse("2026-12-02", "second")

    def another():
        diary.analyse("2026-12-01", "new")
        assert memory_service.ingest_diary_entry(ME, "new", "2026-12-01") is True

    mem0.model.during = once(another, is_probe)
    diary.rebuild()
    assert facts(mem0.store) == [("Fact: new", "2026-12-01"), ("Fact: second", "2026-12-02")]
    assert memory_rebuild.status(ME) == {"state": "done", "done": 2, "total": 2, "error": None, "failed_entries": 0}


def test_an_entry_still_being_stored_at_the_delete_is_there_once(mem0, diary):
    """The delete waits for it, and the rebuild then stores it again."""
    diary.analyse("2026-12-01", "first")
    waiting, go_on = threading.Event(), threading.Event()

    def during(text):
        if "slow" in text.rpartition("## New Messages")[2].partition("##")[0] and not waiting.is_set():
            waiting.set()
            assert go_on.wait(10)

    def another():
        diary.analyse("2026-12-02", "slow")
        threading.Thread(target=memory_service.ingest_diary_entry, args=(ME, "slow", "2026-12-02")).start()
        assert waiting.wait(10)

    def on_probe(text):
        if is_probe(text):
            another()
            threading.Timer(0.3, go_on.set).start()
        else:
            during(text)

    mem0.model.during = on_probe
    diary.rebuild()
    assert facts(mem0.store) == [("Fact: first", "2026-12-01"), ("Fact: slow", "2026-12-02")]
    assert memory_rebuild.status(ME)["total"] == 2


@pytest.mark.parametrize("who_first", ["the analysis", "the rebuild"])
def test_an_entry_analysed_after_the_delete_is_stored_once(mem0, diary, monkeypatch, who_first):
    """Its analysis stores it on a thread of its own, and the rebuild has it in its list too."""
    diary.analyse("2026-12-01", "first")
    diary.analyse("2026-12-02", "second")
    again = lambda: memory_service.ingest_diary_entry(ME, "second ", "2026-12-02")
    store_entry, turns = memory_service.store_entry, []

    def in_order(user_id, turn):
        turns.append(True)
        monkeypatch.setattr(memory_service, "store_entry", store_entry)
        if len(turns) == 2 and who_first == "the analysis":
            assert again() is True
        answer = store_entry(user_id, turn)
        if len(turns) == 2 and who_first == "the rebuild":
            assert again() is True
        monkeypatch.setattr(memory_service, "store_entry", in_order)
        return answer

    mem0.model.answer = None
    monkeypatch.setattr(memory_service, "store_entry", in_order)
    diary.rebuild()
    assert len(facts(mem0.store)) == 2 and mem0.model.asked == 3  # the probe and one for each entry
    assert memory_rebuild.status(ME)["failed_entries"] == 0
    monkeypatch.setattr(memory_service, "store_entry", store_entry)
    assert again() is True and mem0.model.asked == 4  # after the rebuild an entry is stored as always


def test_an_entry_stored_for_another_embedder_meanwhile_is_still_stored_for_this_one(mem0, diary):
    """The owner tries another embedder and goes back, all while the first entry is being stored."""
    diary.analyse("2026-12-01", "first")
    diary.analyse("2026-12-02", "second")
    store_entry = memory_service.store_entry
    turns = []

    def there_and_back(user_id, read):
        turns.append(True)
        if len(turns) == 2:
            save(diary, embedding_model="nomic")
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(memory_service, "store_entry", store_entry)
                assert memory_service.ingest_diary_entry(ME, "second", "2026-12-02") is True
            save(diary, embedding_model="text-embedding-3-small")
        return store_entry(user_id, read)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(memory_service, "store_entry", there_and_back)
        diary.rebuild()
    assert memory_rebuild.status(ME)["state"] == "done"
    assert facts(mem0.store) == [("Fact: first", "2026-12-01"), ("Fact: second", "2026-12-02")]
    assert facts(mem0.store, ME, "diary_memories_nomic") == [("Fact: second", "2026-12-02")]


# ── The store ───────────────────────────────────────────────────────────────

def test_another_model_behind_the_same_address_gets_a_memory_of_its_own(mem0, diary, monkeypatch):
    """Nobody has set the size, and the server was started with another model. A rebuild asks again what it returns."""
    monkeypatch.delenv("EMBEDDING_DIMS")
    save(diary, embedding_model="nomic", embedding_base_url="http://embed:8081/v1")
    diary.analyse("2026-12-01", "first")
    diary.rebuild()
    mem0.embedder.dims = 5
    diary.rebuild()
    assert memory_rebuild.status(ME)["state"] == "done" and memory_service.count_memories(ME) == 1
    assert (size(mem0.store, "diary_memories_nomic"), size(mem0.store, "diary_memories_nomic__5")) == (3, 5)
    assert facts(mem0.store, ME, "diary_memories_nomic") == facts(mem0.store, ME, "diary_memories_nomic__5") == [("Fact: first", "2026-12-01")]


@pytest.mark.parametrize("dims", [None, "1536"])
@pytest.mark.parametrize("before", ["repaired", "guessed"])
def test_a_server_of_ones_own_with_the_usual_models_name(mem0, diary, monkeypatch, before, dims):
    """Only EMBEDDING_BASE_URL was set, so the compose files add OpenAI's model name. The size can also have been set wrongly.
    An earlier version made a collection for 1536 numbers, which an earlier rebuild may have made again in the right size."""
    monkeypatch.setenv("EMBEDDING_DIMS", dims or "")
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://embed:8081/v1")
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-small")
    fill(mem0.store, "diary_memories", 3 if before == "repaired" else 1536, *([ME] if before == "repaired" else []))
    diary.analyse("2026-12-01", "first")

    assert memory_service.ingest_diary_entry(ME, "first", "2026-12-01") is True
    name = "diary_memories" if before == "repaired" else "diary_memories__3"
    assert memory_service.count_memories(ME) == (2 if before == "repaired" else 1) == len(facts(mem0.store, ME, name))
    diary.rebuild()
    assert memory_rebuild.status(ME)["state"] == "done" and facts(mem0.store, ME, name) == [("Fact: first", "2026-12-01")]

    memory_service._sizes.clear()  # a restart
    assert memory_service.count_memories(ME) == 1


def test_a_delete_that_fails_halfway_is_said(mem0, diary, monkeypatch, capfd):
    diary.analyse("2026-12-01", "first")
    fill(mem0.store, "diary_memories", 3, ME)
    fill(mem0.store, "diary_memories_entities", 3, ME)
    delete = mem0.store.delete

    def fails_on_the_second(collection, **options):
        if collection.endswith("_entities"):
            raise ConnectionError("gone")
        return delete(collection, **options)

    monkeypatch.setattr(mem0.store, "delete", fails_on_the_second)
    diary.rebuild()
    assert memory_rebuild.status(ME)["error"] == "some of your old memories may already be gone." + INCOMPLETE


def test_without_entries_and_without_a_store_nothing_is_claimed(mem0, diary, monkeypatch, capfd):
    monkeypatch.setattr(memory_service, "QdrantClient", lambda **options: (_ for _ in ()).throw(ConnectionError("refused")))
    diary.rebuild()
    assert memory_rebuild.status(ME)["state"] == "failed" and memory_rebuild.status(ME)["error"] == "the memory store cannot be reached. Your memory was left as it is."
