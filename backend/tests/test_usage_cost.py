"""The cost estimate uses the prices in force, and is left out when there are none."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import models
import server_settings
from database import get_db
from routers import analyze
from routers.auth import verify_session
from tests.test_analyze_routing import TEST_USER, db_session  # noqa: F401  (fixture)

NOT_KNOWN = "No prices are saved for this model, so no estimate is shown."
FROM_ENVIRONMENT = "Estimated from the prices in the environment file, for cloud tokens only."
FROM_PRICES = "Estimated from the prices saved in Server settings, for cloud tokens only."


@pytest.fixture(autouse=True)
def no_prices_in_environment(monkeypatch):
    for name in ("CLOUD_PRICE_IN_PER_M", "CLOUD_PRICE_OUT_PER_M"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def client(db_session):
    app = FastAPI()
    app.include_router(analyze.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[verify_session] = lambda: TEST_USER
    return TestClient(app)


def add_report(db, day, provider, prompt=1_000_000, completion=500_000):
    entry = models.JournalEntry(user_id=TEST_USER, content="<p>words</p>", entry_day=day)
    db.add(entry)
    db.flush()
    db.add(models.FeedbackReport(
        journal_entry_id=entry.id, model_provider=provider,
        prompt_tokens=prompt, completion_tokens=completion, total_tokens=prompt + completion,
    ))
    db.commit()


@pytest.fixture()
def cloud_rows(db_session):
    add_report(db_session, "2026-12-20", "openai")


@pytest.fixture()
def local_rows(db_session):
    add_report(db_session, "2026-12-21", "local")


def save_prices(db, **prices):
    server_settings.update(db, set_=prices, unset=[], secrets={}, user_id=TEST_USER)


def usage(client):
    answer = client.get("/api/user/usage")
    assert answer.status_code == 200
    return answer.json()["usage"]


def cost(client):
    stats = usage(client)
    return stats["cost_known"], stats["estimated_cost_usd"], stats["cost_note"]


def test_no_prices_means_no_estimate(client, cloud_rows):
    """The amount is a number all the same: pages from before `cost_known` was there format it, and stop working on null."""
    assert cost(client) == (False, 0.0, NOT_KNOWN)
    assert usage(client)["cloud_tokens"] == 1_500_000


def test_saved_prices_are_used(client, cloud_rows, db_session):
    save_prices(db_session, price_in_per_m=2.0, price_out_per_m=8.0)
    assert cost(client) == (True, 6.0, FROM_PRICES)


def test_prices_in_the_environment_file_are_used(client, cloud_rows, monkeypatch):
    monkeypatch.setenv("CLOUD_PRICE_IN_PER_M", "1")
    monkeypatch.setenv("CLOUD_PRICE_OUT_PER_M", "2")
    assert cost(client) == (True, 2.0, FROM_ENVIRONMENT)


def test_blank_prices_as_the_compose_files_pass_them_are_no_prices(client, cloud_rows, db_session, monkeypatch):
    monkeypatch.setenv("CLOUD_PRICE_IN_PER_M", "")
    monkeypatch.setenv("CLOUD_PRICE_OUT_PER_M", "")
    assert cost(client) == (False, 0.0, NOT_KNOWN)
    save_prices(db_session, price_in_per_m=2.0, price_out_per_m=8.0)
    assert cost(client) == (True, 6.0, FROM_PRICES)


def test_the_note_names_settings_once_a_price_is_saved_there(client, cloud_rows, db_session, monkeypatch):
    monkeypatch.setenv("CLOUD_PRICE_IN_PER_M", "1")
    monkeypatch.setenv("CLOUD_PRICE_OUT_PER_M", "2")
    save_prices(db_session, price_out_per_m=8.0)
    assert cost(client) == (True, 5.0, FROM_PRICES)


@pytest.mark.parametrize("price", ["price_in_per_m", "price_out_per_m"])
def test_one_price_alone_is_not_enough(client, cloud_rows, db_session, price):
    save_prices(db_session, **{price: 2.0})
    assert cost(client) == (False, 0.0, NOT_KNOWN)


def test_a_price_of_zero_is_a_price(client, cloud_rows, db_session):
    save_prices(db_session, price_in_per_m=0, price_out_per_m=0)
    assert cost(client) == (True, 0.0, FROM_PRICES)


def test_local_tokens_cost_nothing(client, local_rows, db_session):
    save_prices(db_session, price_in_per_m=2.0, price_out_per_m=8.0)
    assert cost(client) == (True, 0.0, FROM_PRICES)
    add_report(db_session, "2026-12-20", "openai")
    assert cost(client) == (True, 6.0, FROM_PRICES)
    assert usage(client)["local_tokens"] == 1_500_000


def add_reset(db, plan):
    db.add(models.CalmSession(user_id=TEST_USER, plan=plan, prompt_tokens=1_000_000, completion_tokens=500_000, total_tokens=1_500_000))
    db.commit()


@pytest.mark.parametrize("plan, price", [
    ({"model": {"provider": "local", "model": "slm"}}, 0.0), ({"model": {"provider": "cloud", "model": "gpt", "fallbackUsed": True}}, 6.0),
    ({"loopThought": "from before the model was noted"}, 6.0), (None, 6.0),
])
def test_a_reset_counts_for_the_model_that_wrote_it(client, db_session, plan, price):
    save_prices(db_session, price_in_per_m=2.0, price_out_per_m=8.0)
    add_reset(db_session, plan)
    stats = usage(client)
    assert stats["estimated_cost_usd"] == price and stats["total_tokens"] == 1_500_000
    assert (stats["cloud_tokens"], stats["local_tokens"]) == ((1_500_000, 0) if price else (0, 1_500_000))
