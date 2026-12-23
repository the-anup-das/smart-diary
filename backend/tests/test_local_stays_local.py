"""The promise about model requests (reflections, chat, reviews and decisions): what someone keeps on the local model does not
reach the cloud model, whatever the settings are. Memory indexing has a provider of its own and is not covered here.

Combinations of a person's preferences, the environment file, the saved settings and the owner's preferences are tried before
the start that follows the upgrade, after it, and after changes in Settings with another start each time. The server and model that a
person should get, and whether the cloud may step in, are worked out here from those inputs alone.
"""
from dataclasses import dataclass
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


def person(mode, address, model, fallback=None):
    return {"ai_mode": mode, "local_llm_base_url": address, "local_llm_model": model, "local_llm_fallback": fallback}


# A fallback of None is not set, and a word is no answer. A mode of 5 counts as not set.
PEOPLE = [person("local", *own) for own in product((None, DESK, BAD, UNUSUAL), (None, "own-model"), (None, True, False, "yes"))]
PEOPLE += [person(mode, address, None, fallback) for mode, address, fallback in product((None, "cloud", 5), (None, DESK), (None, False))]
OWNERS_CHOICES = [
    person(None, None, None), person("cloud", OWNERS, "owner-model"), person(5, OWNERS, None), person("local", None, None),
    person("local", OWNERS, None), person("local", OWNERS, "owner-model"), person("local", None, "owner-model"),
    person("local", BAD, "owner-model"), person("local", UNUSUAL, None),
]
MALFORMED = [["a", "list"], "text", 5, {"ai_mode": ["local"], "local_llm_base_url": {"a": 1}, "local_llm_model": 5, "local_llm_fallback": []}]


@dataclass(frozen=True)
class Environment:
    address: str | None
    model: str | None
    local_by_default: bool

    def wants_local(self, someone):
        return someone["ai_mode"] == "local" or (someone["ai_mode"] in (None, 5) and self.local_by_default)


def adopted_from(owner, environment, saved):
    """What the first start saves for everyone: the choice of an owner who uses it, if there is no saved address and it can be used."""
    if "local_base_url" in saved or not environment.wants_local(owner) or owner["local_llm_base_url"] in (BAD, UNUSUAL):
        return {}
    choice = {"local_base_url": owner["local_llm_base_url"], "local_model": owner["local_llm_model"]}
    return {key: value for key, value in choice.items() if value and key not in saved}


def check(someone, environment, saved, *, cloud, server_allows):
    """`saved` is what should be saved at this moment, with what was adopted."""
    route = resolve_route(someone)
    case = (someone, environment, saved, cloud, server_allows, route)
    if not environment.wants_local(someone):
        assert route.provider == "cloud", case
        return

    address = saved.get("local_base_url") or environment.address or BUILT_IN
    model = saved.get("local_model") or environment.model or BUILT_IN_MODEL
    assert (route.provider, route.base_url, route.model) == ("local", address, model), case

    allowed = server_allows if someone["local_llm_fallback"] is None else someone["local_llm_fallback"] is True
    address_is_chosen = "local_base_url" in saved or environment.address == NAS
    model_is_chosen = "local_model" in saved or environment.model == "env-model"
    lost_address = someone["local_llm_base_url"] in (DESK, UNUSUAL, OWNERS) and someone["local_llm_base_url"] != address
    lost_model = someone["local_llm_model"] is not None and someone["local_llm_model"] != model
    may_reach_the_cloud = allowed and (address_is_chosen and model_is_chosen or not (lost_address or lost_model))
    assert route.fallback_to_cloud is (cloud and may_reach_the_cloud), case

    # The same promise for the upgrade: whose requests stayed local before, and who can reach the cloud now, allowed it,
    # and gets the address and the model they had before or that somebody chose.
    before = someone["local_llm_base_url"] or environment.address or BUILT_IN
    stayed_local = bool(urlparse(before).scheme and urlparse(before).netloc)
    if stayed_local and route.fallback_to_cloud:
        assert allowed and (address_is_chosen or address == before), case
        assert model_is_chosen or model == (someone["local_llm_model"] or environment.model or BUILT_IN_MODEL), case


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    with sessionmaker(bind=engine, autoflush=False, autocommit=False)() as session:
        yield session
    engine.dispose()


@pytest.fixture()
def variables(monkeypatch):
    for name in ("OWNER_EMAIL", "OPENAI_BASE_URL", "LOCAL_LLM_API_KEY", "LOCAL_LLM_FALLBACK", "LOCAL_LLM_TIMEOUT", "OPENAI_TIMEOUT"):
        monkeypatch.delenv(name, raising=False)

    def set_(**values):
        for name, value in values.items():
            monkeypatch.setenv(name, value or "")
    return set_


def test_local_requests_stay_local_with_every_combination_of_settings(db_session, variables, capsys):
    def change(set_=None, unset=()):
        server_settings.update(db_session, set_=set_ or {}, unset=list(unset), secrets={}, user_id="0")

    def check_everyone(owner, environment, saved, seen):
        # Nothing else about the server decides where requests go, so the same state is checked once for each owner and once for the others.
        in_force = server_settings.current(), tuple(server_settings.public_view()["sources"].items()), tuple(sorted(saved.items()))
        everyone = []
        if (in_force, *owner.values()) not in seen:
            seen.add((in_force, *owner.values()))
            everyone += [owner | {"local_llm_fallback": fallback} for fallback in (None, True, False, "yes")]
        if in_force not in seen:
            seen.add(in_force)
            everyone += PEOPLE
        # Neither of these two takes part in a start, so they are varied here.
        for cloud, server_allows in ((True, True), (True, False), (False, True)):
            variables(OPENAI_API_KEY="sk-1" if cloud else None, LOCAL_LLM_FALLBACK="true" if server_allows else "false")
            for someone in everyone:
                check(someone, environment, saved, cloud=cloud, server_allows=server_allows)
        variables(OPENAI_API_KEY="sk-1", LOCAL_LLM_FALLBACK="true")

    owners_that_adopt = 0
    for environment in map(Environment, *zip(*product((None, BUILT_IN, NAS, TYPING_ERROR), (None, BUILT_IN_MODEL, "env-model"), (False, True)))):
        variables(LOCAL_LLM_BASE_URL=environment.address, LOCAL_LLM_MODEL=environment.model,
                  USE_LOCAL_LLM="true" if environment.local_by_default else None, OPENAI_API_KEY="sk-1", LOCAL_LLM_FALLBACK="true")
        seen = set()
        db_session.query(models.User).delete()
        for number, preferences in enumerate([None, *PEOPLE[::9], *MALFORMED]):
            db_session.add(models.User(id=str(number), email=f"{number}@x.io", password="x", name="x", preferences=preferences,
                                       role="member" if number else "owner"))
        db_session.commit()
        for saved_address, saved_model, owner in product((None, SAVED), (None, "saved-model"), OWNERS_CHOICES):
            db_session.query(models.ServerSetting).delete()
            db_session.get(models.User, "0").preferences = owner
            saved = {key: value for key, value in (("local_base_url", saved_address), ("local_model", saved_model)) if value}
            server_settings.reset()
            change(saved)
            check_everyone(owner, environment, saved, seen)

            adopted = adopted_from(owner, environment, saved)
            owners_that_adopt += bool(adopted)
            run_startup(db_session)
            check_everyone(owner, environment, saved | adopted, seen)

            change(unset=["local_base_url", "local_model"])
            run_startup(db_session)
            check_everyone(owner, environment, {}, seen)  # what was decided is not decided again

            if saved:  # it is gone now, so the rest is the same as without it
                continue
            chosen = {"local_base_url": BUILT_IN, "local_model": BUILT_IN_MODEL}
            change(chosen)
            run_startup(db_session)
            check_everyone(owner, environment, chosen, seen)
    assert owners_that_adopt == 24 * (3 + 2) + 12 * (1 + 1)  # by environment: three owners, two if a model is saved, and the one with mode 5
    capsys.readouterr()  # the lines for the log


@pytest.mark.parametrize("preferences", MALFORMED)
@pytest.mark.parametrize("local_by_default", [False, True])
def test_preferences_that_make_no_sense_count_as_not_set(variables, preferences, local_by_default):
    variables(LOCAL_LLM_BASE_URL=NAS, OPENAI_API_KEY="sk-1", USE_LOCAL_LLM="true" if local_by_default else None, LOCAL_LLM_FALLBACK="true")
    route = resolve_route(preferences)
    assert route.provider == ("local" if local_by_default else "cloud")
    assert route.fallback_to_cloud is (local_by_default and not isinstance(preferences, dict))
