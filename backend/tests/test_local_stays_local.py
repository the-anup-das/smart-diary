"""The promise about diary text: what someone keeps on their own model does not reach the cloud, whatever the settings are.

Every combination of a person's preferences, the environment file, the saved settings and the owner's preferences is tried,
before and after the start that follows the upgrade. What is expected is worked out here from the inputs alone.
"""
from itertools import product
from urllib.parse import urlparse

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models
import server_settings
from llm_router import resolve_route
from startup import run_startup

BUILT_IN, BUILT_IN_MODEL = "http://llm-server:8080/v1", "smart-diary-slm"
NAS, DESK, OWNERS, SAVED = "http://nas:8080/v1", "http://desk:1234/v1", "http://owner:8080/v1", "http://saved:8080/v1"
BAD = "not a url"
UNUSUAL = "http://büro_pc:8080/v1"  # the version before took it as an address, and the HTTP library refuses it
TYPING_ERROR = "http://box:808O/v1"

MODES = (None, "cloud", "local", 5)
FALLBACKS = (None, True, False, "yes")  # None is not set, and a word is no answer
PEOPLE = [
    {"ai_mode": mode, "local_llm_base_url": address, "local_llm_model": model, "local_llm_fallback": fallback}
    for mode, address, model, fallback in product(MODES, (None, DESK, BAD, UNUSUAL), (None, "own-model"), FALLBACKS)
]
OWNERS_CHOICES = [
    {"ai_mode": mode, "local_llm_base_url": address, "local_llm_model": model}
    for mode, address, model in [
        (None, None, None), ("cloud", OWNERS, "owner-model"), (5, OWNERS, None), ("local", None, None), ("local", OWNERS, None),
        ("local", OWNERS, "owner-model"), ("local", None, "owner-model"), ("local", BAD, "owner-model"), ("local", UNUSUAL, None),
    ]
]
MALFORMED = [["a", "list"], "text", 5, {"ai_mode": ["local"], "local_llm_base_url": {"a": 1}, "local_llm_model": 5, "local_llm_fallback": []}]


def wants_local(person, local_by_default):
    return person["ai_mode"] == "local" or (person["ai_mode"] in (None, 5) and local_by_default)


def stayed_local_before(person, env_address, local_by_default):
    """Whether the version before gave this person's requests a local server. (It failed on a mode that is no text; that counts as not set.)"""
    address = urlparse(person["local_llm_base_url"] or env_address or BUILT_IN)
    return wants_local(person, local_by_default) and bool(address.scheme and address.netloc)


def check(person, *, env_address, env_model, saved_address, saved_model, cloud, local_by_default, owner):
    route = resolve_route(person)
    case = (person, env_address, env_model, saved_address, saved_model, cloud, local_by_default, owner, route)
    reaches_the_cloud = route.provider == "cloud" or route.fallback_to_cloud
    allowed = person["local_llm_fallback"] in (None, True)  # the server's default is to allow it

    if not wants_local(person, local_by_default):
        assert route.provider == "cloud", case
        return
    assert route.provider == "local", case
    if not allowed:
        assert not reaches_the_cloud, case

    address_is_chosen = route.base_url in (saved_address, owner["local_llm_base_url"]) or route.base_url == env_address == NAS
    model_is_chosen = route.model in (saved_model, env_model, owner["local_llm_model"])
    had_own_address = person["local_llm_base_url"] in (DESK, UNUSUAL, OWNERS)
    lost_their_choice = (had_own_address and person["local_llm_base_url"] != route.base_url) or person["local_llm_model"] not in (None, route.model)
    assert route.fallback_to_cloud is (cloud and allowed and (not lost_their_choice or (address_is_chosen and model_is_chosen))), case

    if stayed_local_before(person, env_address, local_by_default) and reaches_the_cloud:
        assert allowed, case
        as_before = (person["local_llm_base_url"] or env_address or BUILT_IN, person["local_llm_model"] or env_model or BUILT_IN_MODEL)
        assert address_is_chosen or route.base_url == as_before[0], case
        assert model_is_chosen or route.model == as_before[1], case


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    with sessionmaker(bind=engine, autoflush=False, autocommit=False)() as session:
        yield session
    engine.dispose()


@pytest.fixture()
def environment(monkeypatch):
    for name in ("OWNER_EMAIL", "OPENAI_BASE_URL", "LOCAL_LLM_API_KEY", "LOCAL_LLM_FALLBACK", "LOCAL_LLM_TIMEOUT", "OPENAI_TIMEOUT"):
        monkeypatch.delenv(name, raising=False)

    def set_(**variables):
        for name, value in variables.items():
            monkeypatch.setenv(name, value or "")
    return set_


def test_local_text_stays_local_with_every_combination_of_settings(db_session, environment):
    starts = 0
    for env_address, env_model, saved_address, saved_model, cloud, local_by_default in product(
        (None, BUILT_IN, NAS, TYPING_ERROR), (None, "env-model"), (None, SAVED), (None, "saved-model"), (True, False), (False, True),
    ):
        environment(LOCAL_LLM_BASE_URL=env_address, LOCAL_LLM_MODEL=env_model, OPENAI_API_KEY="sk-1" if cloud else None,
                    USE_LOCAL_LLM="true" if local_by_default else None)
        saved = {key: value for key, value in (("local_base_url", saved_address), ("local_model", saved_model)) if value}
        seen = set()
        for owner in (None, *OWNERS_CHOICES):
            for table in (models.ServerSetting, models.ServerSecret, models.User):
                db_session.query(table).delete()
            for number, preferences in enumerate([owner, *PEOPLE[::31], *MALFORMED]):
                db_session.add(models.User(id=str(number), email=f"{number}@x.io", password="x", name="x", preferences=preferences,
                                           role="member" if number or owner is None else "owner"))
            server_settings.reset()
            server_settings.update(db_session, set_=saved, unset=[], secrets={}, user_id="0")
            if owner is not None:  # None is the state before the start
                run_startup(db_session)
                starts += 1
            facts = dict(env_address=env_address, env_model=env_model, saved_address=saved_address, saved_model=saved_model,
                         cloud=cloud, local_by_default=local_by_default, owner=owner or OWNERS_CHOICES[0])
            for fallback in FALLBACKS if owner else ():
                check(owner | {"local_llm_fallback": fallback}, **facts)
            in_force = server_settings.current(), *server_settings.public_view()["sources"].values()
            if in_force not in seen:  # nothing else about the server decides where the others' requests go
                seen.add(in_force)
                for person in PEOPLE:
                    check(person, **facts)
    assert starts == 128 * len(OWNERS_CHOICES)


@pytest.mark.parametrize("preferences", MALFORMED)
@pytest.mark.parametrize("local_by_default", [False, True])
def test_preferences_that_make_no_sense_count_as_not_set(environment, preferences, local_by_default):
    environment(LOCAL_LLM_BASE_URL=NAS, OPENAI_API_KEY="sk-1", USE_LOCAL_LLM="true" if local_by_default else None)
    route = resolve_route(preferences)
    assert route.provider == ("local" if local_by_default else "cloud")
    assert route.fallback_to_cloud is (local_by_default and not isinstance(preferences, dict))
