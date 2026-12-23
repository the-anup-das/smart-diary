"""mem0 keeps the last entries and every fact as text in a file of its own. It gets none now, and an old one is emptied."""
import sqlite3

import pytest
from mem0.memory.storage import SQLiteManager

import memory_service

SECRET = "my secret diary text"


@pytest.fixture()
def old_file(tmp_path, monkeypatch):
    """A file as the installed mem0 writes it, in a folder of the test's own."""
    path = tmp_path / "history.db"
    history = SQLiteManager(str(path))
    history.save_messages([{"role": "user", "content": f"{SECRET} {number} " + "x" * 3000} for number in range(12)], "user_id=user-1")
    history.add_history("m1", None, f"a fact from {SECRET}", "ADD")
    history.close()
    monkeypatch.setattr(memory_service, "mem0_dir", str(tmp_path))
    assert SECRET.encode() in path.read_bytes()
    return path


@pytest.fixture()
def in_container(monkeypatch):
    monkeypatch.setattr(memory_service, "_in_container", lambda: True)


def test_an_old_file_in_the_container_is_emptied(old_file, in_container, capsys):
    memory_service.empty_old_history()
    assert SECRET.encode() not in old_file.read_bytes()
    with sqlite3.connect(old_file) as db:
        assert [db.execute(f"select count(*) from {table}").fetchone()[0] for table in ("messages", "history")] == [0, 0]
    db.close()
    assert str(old_file) in capsys.readouterr().out
    memory_service.empty_old_history()  # the next start has nothing to do
    assert capsys.readouterr().out == ""


def test_without_an_old_file_none_is_made(tmp_path, in_container, monkeypatch, capsys):
    monkeypatch.setattr(memory_service, "mem0_dir", str(tmp_path))
    memory_service.empty_old_history()
    assert list(tmp_path.iterdir()) == [] and capsys.readouterr().out == ""


def test_outside_a_container_the_file_may_be_another_programs(old_file, monkeypatch, capsys):
    monkeypatch.setattr(memory_service, "_in_container", lambda: False)
    before = old_file.read_bytes()
    memory_service.empty_old_history()
    out = capsys.readouterr().out
    assert old_file.read_bytes() == before and str(old_file) in out and "Delete it" in out and SECRET not in out


@pytest.mark.parametrize("damage", ["no database", "in use"])
def test_a_file_that_cannot_be_emptied_does_not_stop_the_start(old_file, in_container, monkeypatch, capsys, damage):
    if damage == "no database":
        old_file.write_bytes(b"not a database, but long enough to be looked at" * 100)
        memory_service.empty_old_history()
    else:
        monkeypatch.setattr(memory_service, "_HISTORY_WAIT_S", 0.1)
        other = sqlite3.connect(old_file)
        other.execute("begin exclusive")
        memory_service.empty_old_history()
        other.close()
    out = capsys.readouterr().out
    assert str(old_file) in out and "Delete it" in out
