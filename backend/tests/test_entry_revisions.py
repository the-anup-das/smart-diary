"""Tests for stale saves, earlier versions of an entry, and imports that meet an existing day."""
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models
from database import get_db
from revisions import MAX_REVISIONS, is_blank, snapshot_if_needed
from routers import entries, users
from routers.auth import verify_session

DAY = "2026-12-20"


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    session.add(models.User(id="user-1", email="t@example.com", password="x", name="Test", preferences={}))
    session.add(models.User(id="user-2", email="o@example.com", password="x", name="Other", preferences={}))
    session.commit()
    yield session
    session.close()
    engine.dispose()


def _client(db_session, user_id="user-1"):
    app = FastAPI()
    app.include_router(entries.router)
    app.include_router(users.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[verify_session] = lambda: user_id
    return TestClient(app)


@pytest.fixture()
def client(db_session):
    return _client(db_session)


@pytest.fixture()
def import_client(client):
    """The same writer, with an entry for DAY already written."""
    save(client, "<p>already here</p>")
    return client


def save(client, content, base=None, day=DAY):
    body = {"content": content, "date": day}
    if base is not None:
        body["base_version"] = base
    return client.post("/api/entries", json=body)


def revisions_of(client, entry_id):
    return client.get(f"/api/entries/{entry_id}/revisions").json()["revisions"]


def live_entries(db, user_id="user-1", day=DAY):
    return db.query(models.JournalEntry).filter_by(user_id=user_id, entry_day=day, is_deleted=False).all()


def import_entries(client, *rows):
    r = client.post("/api/users/import", json={"entries": list(rows), "openLoops": []})
    assert r.status_code == 200, r.text
    return r.json()


def row(id, content, **extra):
    return {"id": id, "date": f"{DAY}T12:00:00", "content": content, **extra}


def stored_revisions(db):
    return sorted((r.content, r.reason) for r in db.query(models.EntryRevision))


# ---------------------------------------------------------------- stale saves

def test_matching_base_version_saves(client):
    v1 = save(client, "<p>one</p>", base=0).json()["version"]
    r = save(client, "<p>one two</p>", base=v1)
    assert r.status_code == 200 and r.json()["version"] == v1 + 1


def test_stale_base_version_is_rejected_and_nothing_is_written(client):
    eid = save(client, "<p>laptop, long text</p>", base=0).json()["id"]
    save(client, "<p>laptop, longer text</p>", base=1)           # now version 2
    before = revisions_of(client, eid)
    r = save(client, "<p>phone</p>", base=1)                       # phone is stale
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d == {"code": "stale_entry", "id": eid, "version": 2, "content": "<p>laptop, longer text</p>"}
    now = client.get("/api/entries/by-date", params={"date": DAY}).json()
    assert (now["content"], now["version"]) == ("<p>laptop, longer text</p>", 2)
    assert revisions_of(client, eid) == before


def test_base_zero_conflicts_when_an_entry_already_exists(client):
    save(client, "<p>written elsewhere</p>", base=0)
    assert save(client, "<p>page never loaded it</p>", base=0).status_code == 409


def test_unchanged_content_with_a_matching_base_version_keeps_the_version(client):
    eid = save(client, "<p>same</p>", base=0).json()["id"]
    r = save(client, "<p>same</p>", base=1)
    assert r.status_code == 200 and r.json()["version"] == 1
    assert revisions_of(client, eid) == []


def _change_behind_the_session(db, entry_id, **values):
    """Change the row the way another connection would: the loaded object does not notice."""
    entry = db.get(models.JournalEntry, entry_id)
    before = {k: getattr(entry, k) for k in values}
    db.execute(update(models.JournalEntry).where(models.JournalEntry.id == entry_id).values(**values),
               execution_options={"synchronize_session": False})
    assert {k: getattr(entry, k) for k in values} == before
    return entry


def test_base_version_is_compared_with_the_stored_row_not_a_loaded_copy(client, db_session):
    eid = save(client, "<p>one</p>", base=0).json()["id"]
    entry = _change_behind_the_session(db_session, eid, content="<p>other device</p>", version=2)
    r = save(client, "<p>mine</p>", base=1)
    assert r.status_code == 409 and r.json()["detail"]["content"] == "<p>other device</p>"
    assert entry.version == 2


def test_an_entry_deleted_meanwhile_is_not_written_to(client, db_session):
    eid = save(client, "<p>one</p>", base=0).json()["id"]
    deleted = _change_behind_the_session(db_session, eid, is_deleted=True)
    r = save(client, "<p>still typing</p>", base=1)
    assert r.status_code == 200 and r.json()["id"] != eid and r.json()["version"] == 2
    assert [e.content for e in live_entries(db_session)] == ["<p>still typing</p>"]
    assert deleted.content == "<p>one</p>"


@pytest.fixture()
def write_right_after_commit(tmp_path):
    """A client, and a way to have another connection change the entry the moment the client's save commits."""
    engine = create_engine(f"sqlite:///{(tmp_path / 'diary.db').as_posix()}", connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    session.add(models.User(id="user-1", email="t@example.com", password="x", name="Test", preferences={}))
    session.commit()

    def arm():
        def other_device(_session):
            with Session() as other:
                entry, = live_entries(other)
                entry.content, entry.version = "<p>other device</p>", entry.version + 1
                other.commit()
        event.listen(session, "after_commit", other_device, once=True)

    yield _client(session), arm
    session.close()
    engine.dispose()


def test_a_save_reports_the_version_it_wrote(write_right_after_commit):
    client, arm = write_right_after_commit
    arm()
    first = save(client, "<p>one</p>", base=0).json()                # creates the entry
    assert first["version"] == 1
    assert save(client, "<p>one two</p>", base=first["version"]).status_code == 409
    arm()
    second = save(client, "<p>other device, seen</p>", base=2).json()   # updates it
    assert second["version"] == 3 and second["id"] == first["id"]
    assert save(client, "<p>more</p>", base=second["version"]).status_code == 409


def test_a_restore_reports_the_version_and_text_it_wrote(write_right_after_commit):
    client, arm = write_right_after_commit
    eid = save(client, "<p>the good version of the entry</p>", base=0).json()["id"]
    save(client, "<p>oops</p>", base=1)
    rev, = revisions_of(client, eid)
    arm()
    r = client.post(f"/api/entries/{eid}/revisions/{rev['id']}/restore").json()
    assert (r["version"], r["content"]) == (3, "<p>the good version of the entry</p>")
    assert save(client, "<p>more</p>", base=r["version"]).status_code == 409


# ---------------------------------------------------------------- earlier versions

def test_old_browser_without_base_version_still_saves_and_is_snapshotted(client):
    eid = save(client, "<p>the original long entry text</p>").json()["id"]
    assert save(client, "<p>x</p>").status_code == 200
    revs = revisions_of(client, eid)
    assert revs and revs[0]["preview"].startswith("the original long entry")
    assert revs[0]["words"] == 5 and revs[0]["version"] == 1 and revs[0]["reason"] == "conflict"
    assert datetime.fromisoformat(revs[0]["created_at"])


def test_snapshot_rules(db_session):
    e = models.JournalEntry(user_id="user-1", content="<p>" + "word " * 100 + "</p>", entry_day=DAY)
    db_session.add(e); db_session.commit()
    t0 = datetime(2026, 12, 20, 10, 0)
    assert snapshot_if_needed(db_session, e, e.content, now=t0) is False                      # unchanged
    assert snapshot_if_needed(db_session, e, e.content + "<p>a</p>", now=t0) is True          # first one
    assert snapshot_if_needed(db_session, e, e.content + "<p>b</p>", now=t0 + timedelta(minutes=2)) is False
    assert snapshot_if_needed(db_session, e, "<p>short</p>", now=t0 + timedelta(minutes=3)) is True   # shrink
    assert snapshot_if_needed(db_session, e, e.content + "<p>c</p>", now=t0 + timedelta(minutes=14)) is True
    db_session.commit()
    rows = db_session.query(models.EntryRevision).order_by(models.EntryRevision.created_at).all()
    assert [(r.reason, r.created_at - t0) for r in rows] == [
        ("autosave", timedelta(0)), ("shrink", timedelta(minutes=3)), ("autosave", timedelta(minutes=14))]
    assert {r.content for r in rows} == {e.content}


def test_an_old_browser_cannot_overwrite_another_devices_text_without_a_copy(client, db_session):
    eid = save(client, "<p>start</p>", base=0).json()["id"]
    text_a = "<p>start, then a walk by the river with Maya</p>"
    assert save(client, text_a, base=1).status_code == 200               # keeps "start", which starts the gap
    assert save(client, "<p>start, then lunch and a long call home</p>").status_code == 200
    assert stored_revisions(db_session) == [(text_a, "conflict"), ("<p>start</p>", "autosave")]
    assert (revisions_of(client, eid)[0]["reason"], revisions_of(client, eid)[0]["version"]) == ("conflict", 2)


def test_two_old_browsers_taking_turns_keep_one_copy_of_each_text(client, db_session):
    texts = ["<p>a walk by the river with Maya</p>", "<p>lunch, then one long call home</p>"]
    for turn in range(6):
        assert save(client, texts[turn % 2]).status_code == 200
    assert stored_revisions(db_session) == [(text, "conflict") for text in texts]


def test_ordinary_typing_in_an_old_browser_stores_nothing_extra(client, db_session):
    save(client, "<p>we walked by the river</p>")
    for content in (
        "<p>we walked by the river until dark</p>",               # keeps the first text, which starts the gap
        "<p>we walked by the river until dark, talking</p>",      # added at the end
        "<p>we all walked slowly by the river until dark, talking</p>",   # added in the middle
        "<p>we all walked slowly by the river until dark</p>",    # a few characters deleted
        "<p>we all walked by the river until dark</p>",
        "<p>we all walked by the <strong>river</strong> until dark</p>",
    ):
        assert save(client, content).status_code == 200
    assert stored_revisions(db_session) == [("<p>we walked by the river</p>", "autosave")]


@pytest.mark.parametrize("old, new, versioned, reason", [
    ("a" * 100, "a" * 49, True, "shrink"),
    ("a" * 100, "a" * 50, True, None),                                  # half survives
    ("one short line", "pasted over it with something much longer", True, "shrink"),
    ("a" * 100, "a" * 80, False, "conflict"),
    ("a" * 100, "a" * 81, False, None),
    ("a" * 30, "", False, "conflict"),                                   # both rules
    ("ten chars.", "", False, "shrink"),
    ("abab", "ab", True, None),                                          # start and end are not counted twice
])
def test_what_is_kept_depends_on_how_much_text_would_go(db_session, old, new, versioned, reason):
    e = models.JournalEntry(user_id="user-1", content=f"<p>{old}</p>", entry_day=DAY)
    db_session.add(e); db_session.flush()
    now = datetime(2026, 12, 20, 10, 0)
    db_session.add(models.EntryRevision(entry_id=e.id, content="", version=1, reason="autosave", created_at=now))
    kept = snapshot_if_needed(db_session, e, f"<p>{new}</p>", versioned=versioned, now=now + timedelta(minutes=1))
    db_session.commit()
    assert kept is (reason is not None)
    assert [r.reason for r in db_session.query(models.EntryRevision) if r.content == e.content] == ([reason] if reason else [])


def test_ordinary_revisions_are_capped_and_irreplaceable_ones_are_kept(db_session):
    e = models.JournalEntry(user_id="user-1", content="<p>a</p>", entry_day=DAY)
    db_session.add(e); db_session.commit()
    snapshot_if_needed(db_session, e, "<p>x</p>", force_reason="merge")
    snapshot_if_needed(db_session, e, "<p>y</p>", force_reason="import")
    for i in range(MAX_REVISIONS + 5):
        snapshot_if_needed(db_session, e, f"<p>{i}</p>", force_reason="restore")
    db_session.commit()
    reasons = [r.reason for r in db_session.query(models.EntryRevision).filter_by(entry_id=e.id)]
    assert reasons.count("restore") == MAX_REVISIONS and reasons.count("merge") == 1 and reasons.count("import") == 1


def test_the_oldest_revisions_are_the_ones_dropped(db_session):
    e = models.JournalEntry(user_id="user-1", content="<p>0</p>", entry_day=DAY)
    db_session.add(e); db_session.commit()
    for i in range(1, MAX_REVISIONS + 3):
        snapshot_if_needed(db_session, e, f"<p>{i}</p>", force_reason="restore", now=datetime(2026, 12, 20, 10, i))
        e.content = f"<p>{i}</p>"
    db_session.commit()
    kept = {r.content for r in db_session.query(models.EntryRevision)}
    assert kept == {f"<p>{i}</p>" for i in range(2, MAX_REVISIONS + 2)}


def test_revisions_are_listed_newest_first_with_the_version_breaking_ties(client, db_session):
    eid = save(client, "<p>now</p>").json()["id"]
    at = datetime(2026, 12, 20, 10, 0)
    for content, version, minutes in (("a", 1, 0), ("c", 3, 5), ("b", 2, 5)):
        db_session.add(models.EntryRevision(entry_id=eid, content=content, version=version, reason="autosave",
                                            created_at=at + timedelta(minutes=minutes)))
    db_session.commit()
    assert [r["preview"] for r in revisions_of(client, eid)] == ["c", "b", "a"]


def test_restore_brings_text_back_and_keeps_what_it_replaced(client):
    eid = save(client, "<p>the good version of the entry</p>", base=0).json()["id"]
    save(client, "<p>oops</p>", base=1)
    rev = revisions_of(client, eid)[0]
    r = client.post(f"/api/entries/{eid}/revisions/{rev['id']}/restore").json()
    assert r == {"success": True, "id": eid, "version": 3, "content": "<p>the good version of the entry</p>"}
    assert client.get("/api/entries/by-date", params={"date": DAY}).json()["content"] == r["content"]
    assert ("oops", "restore") in [(x["preview"], x["reason"]) for x in revisions_of(client, eid)]
    assert save(client, "<p>open in another tab</p>", base=2).status_code == 409


def test_restoring_the_oldest_version_at_the_cap_does_not_drop_it(client, db_session):
    eid = save(client, "<p>now</p>").json()["id"]
    for i in range(MAX_REVISIONS):
        db_session.add(models.EntryRevision(entry_id=eid, content=f"<p>{i}</p>", version=i, reason="autosave",
                                            created_at=datetime(2026, 12, 20, 10, i)))
    db_session.commit()
    oldest = revisions_of(client, eid)[-1]
    assert client.post(f"/api/entries/{eid}/revisions/{oldest['id']}/restore").json()["content"] == "<p>0</p>"
    left = revisions_of(client, eid)
    assert left[-1] == oldest and left[0]["preview"] == "now"


def test_revisions_of_another_writers_entry_are_not_found(client, db_session):
    other = models.JournalEntry(user_id="user-2", content="<p>private</p>", entry_day=DAY)
    db_session.add(other); db_session.commit()
    snapshot_if_needed(db_session, other, "<p>next</p>"); db_session.commit()
    theirs = db_session.query(models.EntryRevision).one()
    assert client.get(f"/api/entries/{other.id}/revisions").status_code == 404
    assert client.post(f"/api/entries/{other.id}/revisions/{theirs.id}/restore").status_code == 404
    # Nor can it be reached through an entry the caller does own.
    mine = save(client, "<p>mine</p>").json()["id"]
    assert client.post(f"/api/entries/{mine}/revisions/{theirs.id}/restore").status_code == 404
    assert live_entries(db_session)[0].content == "<p>mine</p>" and other.content == "<p>private</p>"


def test_a_deleted_entry_has_no_revisions_to_restore(client):
    eid = save(client, "<p>the original long entry text</p>").json()["id"]
    save(client, "<p>x</p>")
    rev = revisions_of(client, eid)[0]
    client.delete(f"/api/entries/{eid}")
    assert client.get(f"/api/entries/{eid}/revisions").status_code == 404
    assert client.post(f"/api/entries/{eid}/revisions/{rev['id']}/restore").status_code == 404


# ---------------------------------------------------------------- import

def test_import_onto_an_existing_day_keeps_both_texts(import_client, db_session):
    body = import_entries(import_client, row("old-1", "<p>from the archive</p>"))
    assert (body["entries_imported"], body["earlier_versions_imported"]) == (1, 1)
    assert db_session.query(models.JournalEntry).filter_by(user_id="user-1").count() == 1
    entry, = live_entries(db_session)
    assert (entry.content, entry.version) == ("<p>already here</p>", 1)
    assert stored_revisions(db_session) == [("<p>from the archive</p>", "import")]
    # The imported text can be brought back like any other earlier version.
    rev, = revisions_of(import_client, entry.id)
    restored = import_client.post(f"/api/entries/{entry.id}/revisions/{rev['id']}/restore").json()
    assert restored["content"] == "<p>from the archive</p>"


def test_an_import_does_not_pause_keeping_earlier_versions(import_client, db_session):
    import_entries(import_client, row("old-1", "<p>from the archive</p>"))
    entry, = live_entries(db_session)
    imported_at = db_session.query(models.EntryRevision).one().created_at
    longer = "<p>already here, and a little more</p>"
    assert snapshot_if_needed(db_session, entry, longer, now=imported_at + timedelta(minutes=1)) is True
    db_session.commit()
    assert stored_revisions(db_session) == [("<p>already here</p>", "autosave"), ("<p>from the archive</p>", "import")]
    # The entry's own snapshot does start the gap.
    assert snapshot_if_needed(db_session, entry, longer, now=imported_at + timedelta(minutes=2)) is False


def test_an_imported_day_continues_the_version_count_of_its_deleted_entry(import_client, db_session):
    old = save(import_client, "<p>already here, and more</p>", base=1).json()   # version 2, still open in a page
    import_client.delete(f"/api/entries/{old['id']}")
    import_entries(import_client, row("old-1", "<p>from the archive</p>"))
    entry, = live_entries(db_session)
    assert (entry.content, entry.version) == ("<p>from the archive</p>", 3)
    for version in (1, 2):
        assert save(import_client, "<p>typed into the old page</p>", base=version).status_code == 409
    assert live_entries(db_session)[0].content == "<p>from the archive</p>"


@pytest.mark.parametrize("content, blank", [
    ("", True), ("<p></p>", True), ("<p>&nbsp; <br></p><hr>", True), ("<p>\u200b</p>", True),
    ("<p>a</p>", False), ("<p>चाय</p>", False), ("<p>&lt;</p>", False), ("<p>🙂</p>", False), ('<p></p><IMG src="x">', False),
])
def test_what_counts_as_a_blank_entry(content, blank):
    assert is_blank(content) is blank


def test_imported_text_takes_the_place_of_a_blank_entry(client, db_session):
    blank = save(client, "<p>&nbsp;</p>").json()
    body = import_entries(client, row("a", "<p>from the archive</p>", feedback={"moodScore": 6}))
    assert (body["entries_imported"], body["earlier_versions_imported"]) == (1, 0)
    entry, = live_entries(db_session)
    assert (entry.id, entry.content, entry.version) == (blank["id"], "<p>from the archive</p>", 2)
    assert entry.feedback.mood_score == 6 and stored_revisions(db_session) == []
    assert save(client, "<p>typed on the blank page</p>", base=1).status_code == 409


def test_a_blank_row_never_hides_or_joins_a_text(client, db_session):
    body = import_entries(client, row("a", "<p></p>"), row("b", "<p>words</p>"), row("c", "<p> </p>"))
    assert body["entries_imported"] == 2
    entry, = live_entries(db_session)
    assert (entry.content, entry.version) == ("<p>words</p>", 2) and stored_revisions(db_session) == []


def test_an_entry_that_is_only_an_image_keeps_its_place(client, db_session):
    save(client, '<img src="x">')
    import_entries(client, row("a", "<p>from the archive</p>"))
    assert live_entries(db_session)[0].content == '<img src="x">'
    assert stored_revisions(db_session) == [("<p>from the archive</p>", "import")]


def test_importing_the_same_day_twice_stores_no_duplicate(import_client, db_session):
    archive = [row("old-1", "<p>from the archive</p>"), row("old-2", "<p>already here</p>")]
    assert import_entries(import_client, *archive)["entries_imported"] == 1   # the second is the current text
    assert import_entries(import_client, *archive)["entries_imported"] == 0
    assert [e.content for e in live_entries(db_session)] == ["<p>already here</p>"]
    assert stored_revisions(db_session) == [("<p>from the archive</p>", "import")]


def test_two_imported_rows_for_one_new_day_become_an_entry_and_a_revision(client, db_session):
    body = import_entries(client, row("a", "<p>first</p>", feedback={"moodScore": 6}),
                          row("b", "<p>second</p>", feedback={"moodScore": 3}), row("c", "<p>first</p>"),
                          row("d", "<p>second</p>"))
    assert body["entries_imported"] == 2
    entry, = live_entries(db_session)
    assert entry.content == "<p>first</p>" and entry.date == datetime(2026, 12, 20, 12)
    assert stored_revisions(db_session) == [("<p>second</p>", "import")]
    assert [f.mood_score for f in db_session.query(models.FeedbackReport)] == [6]


def test_imported_feedback_only_fills_a_gap(import_client, db_session):
    import_entries(import_client, row("a", "<p>archive</p>", feedback={"moodScore": 6}))
    import_entries(import_client, row("a", "<p>archive</p>", feedback={"moodScore": 2}))
    report, = db_session.query(models.FeedbackReport).all()
    assert report.mood_score == 6 and report.journal_entry_id == live_entries(db_session)[0].id


def test_text_kept_only_as_an_earlier_version_travels_with_the_archive(client, db_session):
    eid = save(client, "<p>current</p>").json()["id"]
    save(client, "<p>another day</p>", day="2026-12-19")
    for minute, reason in enumerate(("merge", "import", "conflict", "autosave", "shrink", "restore")):
        db_session.add(models.EntryRevision(entry_id=eid, content=f"<p>{reason} text</p>", version=0, reason=reason,
                                            created_at=datetime(2026, 12, 20, 10, minute)))
    db_session.commit()
    archive = client.get("/api/users/export").json()
    exported = {e["content"]: e.get("earlierVersions", "absent") for e in archive["entries"]}
    assert exported == {"<p>another day</p>": "absent", "<p>current</p>": [
        {"content": "<p>conflict text</p>", "reason": "conflict", "created_at": "2026-12-20T10:02:00"},
        {"content": "<p>import text</p>", "reason": "import", "created_at": "2026-12-20T10:01:00"},
        {"content": "<p>merge text</p>", "reason": "merge", "created_at": "2026-12-20T10:00:00"},
    ]}

    other = _client(db_session, "user-2")
    for expected in ((2, 3), (0, 0)):   # the second import finds everything already there
        body = other.post("/api/users/import", json=archive).json()
        assert (body["entries_imported"], body["earlier_versions_imported"]) == expected
        entry, = live_entries(db_session, "user-2")
        assert entry.content == "<p>current</p>"
        kept = db_session.query(models.EntryRevision).filter_by(entry_id=entry.id)
        assert sorted((r.content, r.reason) for r in kept) == [
            ("<p>conflict text</p>", "import"), ("<p>import text</p>", "import"), ("<p>merge text</p>", "import")]

    again = {e["content"]: e.get("earlierVersions") for e in other.get("/api/users/export").json()["entries"]}
    assert [(v["content"], v["created_at"]) for v in again["<p>current</p>"]] == [
        (v["content"], v["created_at"]) for v in exported["<p>current</p>"]]


@pytest.mark.parametrize("value, expected", [
    ("2026-12-20T15:30:00+05:30", datetime(2026, 12, 20, 10, 0)),   # stored in UTC
    ("2026-12-20T10:00:00Z", datetime(2026, 12, 20, 10, 0)),
    ("not a date", None), (1766224800, None), (None, None),          # None: the time of the import
])
def test_the_date_of_an_imported_earlier_version(client, db_session, value, expected):
    before = datetime.utcnow()
    import_entries(client, row("a", "<p>now</p>", earlierVersions=[{"content": "<p>before</p>", "created_at": value}]))
    stored = db_session.query(models.EntryRevision).one().created_at
    assert stored == expected if expected else before <= stored <= datetime.utcnow()


def test_an_archive_without_earlier_versions_still_imports(client, db_session):
    body = import_entries(client, row("a", "<p>old archive</p>"), row("b", "<p>gone</p>", isDeleted=True, earlierVersions=None))
    assert body["entries_imported"] == 2 and stored_revisions(db_session) == []


def test_an_entry_keeps_its_day_through_export_and_import(client, db_session):
    evening = datetime(2026, 12, 21, 1)   # still the 20th for the writer
    db_session.add(models.JournalEntry(user_id="user-1", content="<p>evening</p>", entry_day=DAY, date=evening))
    db_session.add(models.JournalEntry(user_id="user-1", content="<p>undated</p>", entry_day="2026-11-05"))
    db_session.commit()
    db_session.execute(update(models.JournalEntry).where(models.JournalEntry.entry_day == "2026-11-05").values(date=None))
    db_session.commit()
    archive = client.get("/api/users/export").json()
    assert {(e["date"], e["entryDay"]) for e in archive["entries"]} == {(evening.isoformat(), DAY), (None, "2026-11-05")}

    assert _client(db_session, "user-2").post("/api/users/import", json=archive).status_code == 200
    stored = db_session.query(models.JournalEntry).filter_by(user_id="user-2")
    assert {(e.content, e.entry_day, e.date) for e in stored} == {
        ("<p>evening</p>", DAY, evening), ("<p>undated</p>", "2026-11-05", datetime(2026, 11, 5, 12))}


@pytest.mark.parametrize("entry_day", ["2026-13-45", "", 20261221, None])
def test_an_unusable_day_in_an_archive_falls_back_to_the_date(client, db_session, entry_day):
    import_entries(client, row("a", "<p>text</p>", entryDay=entry_day))
    assert [e.content for e in live_entries(db_session)] == ["<p>text</p>"]


def test_deleted_entries_stay_deleted_through_export_and_import(client, db_session):
    gone = save(client, "<p>deleted on purpose</p>").json()["id"]
    client.delete(f"/api/entries/{gone}")
    save(client, "<p>current</p>")
    archive = client.get("/api/users/export").json()
    marks = {e["content"]: e.get("isDeleted", "absent") for e in archive["entries"]}
    assert marks == {"<p>deleted on purpose</p>": True, "<p>current</p>": "absent"}

    archive["entries"].sort(key=lambda e: "isDeleted" not in e)   # the deleted row comes first
    other = _client(db_session, "user-2")
    assert other.post("/api/users/import", json=archive).json()["entries_imported"] == 2
    assert [e.content for e in live_entries(db_session, "user-2")] == ["<p>current</p>"]
    hidden, = db_session.query(models.JournalEntry).filter_by(user_id="user-2", is_deleted=True)
    assert hidden.content == "<p>deleted on purpose</p>" and hidden.entry_day == DAY and hidden.deleted_at is not None
    assert stored_revisions(db_session) == []


def test_a_deleted_row_does_not_join_an_existing_day(import_client, db_session):
    import_entries(import_client, row("old-1", "<p>thrown away</p>", isDeleted=True, feedback={"moodScore": 2}))
    entry, = live_entries(db_session)
    assert entry.content == "<p>already here</p>" and entry.feedback is None
    assert stored_revisions(db_session) == []
