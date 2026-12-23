"""Tests for the database connection the app is set up with."""
import runpy
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

import models

DATABASE_MODULE = Path(__file__).resolve().parent.parent / "database.py"


def test_a_failed_save_does_not_quote_the_entry(tmp_path, monkeypatch):
    """The error of a failed request is written to the log with its whole text."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'no-tables.db').as_posix()}")
    app = runpy.run_path(str(DATABASE_MODULE))  # a copy of its own, set up for this database
    with app["SessionLocal"]() as db:
        db.add(models.JournalEntry(user_id="user-1", content="nobody else should read this"))
        with pytest.raises(OperationalError) as failure:
            db.commit()
    app["engine"].dispose()
    assert "INSERT INTO journal_entries" in str(failure.value)
    assert "nobody else should read this" not in str(failure.value)
