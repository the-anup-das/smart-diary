"""The per-request LLM router: routes from the server settings, the structured-output ladder, retries, cloud fallback, connection tests."""
import json
import subprocess
import sys
from types import SimpleNamespace

import httpx
import openai
import pytest
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import http_clients
import llm_router as lr
import models
import server_settings

OPENAI = "https://api.openai.com/v1"


class Verdict(BaseModel):
    decision: str
    score: int


def _response(content=None, parsed=None, prompt=10, completion=5, model="served"):
    message = SimpleNamespace(content=content, parsed=parsed, refusal=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion, total_tokens=prompt + completion), model=model)


def _http_error(cls, status, message):
    request = httpx.Request("POST", "http://test.local/v1/chat/completions")
    return cls(message, response=httpx.Response(status, request=request), body=None)


class FakeClient:
    """Serves queued outcomes; records every request."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create, parse=self._parse))
        self.models = SimpleNamespace(list=lambda: SimpleNamespace(data=[SimpleNamespace(id="served")]))

    def _next(self, params):
        self.calls.append(params)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        if callable(outcome):
            return outcome()
        return outcome

    def _create(self, **params):
        return self._next(params)

    def _parse(self, **params):
        return self._next(params)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    lr.reset_caches()
    for var in ("USE_LOCAL_LLM", "LOCAL_LLM_BASE_URL", "LOCAL_LLM_MODEL", "LOCAL_LLM_API_KEY", "LOCAL_LLM_FALLBACK", "LOCAL_LLM_TIMEOUT",
                "OPENAI_BASE_URL", "OPENAI_TIMEOUT", "CHAT_MODEL", "EMBEDDING_BASE_URL", "EMBEDDING_MODEL", "EMBEDDING_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")


@pytest.fixture()
def save():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()

    def _save(set_, secrets=None):
        return server_settings.update(session, set_=set_, unset=[], secrets=secrets or {}, user_id="user-1")

    yield _save
    session.close()
    engine.dispose()


def _install(monkeypatch, by_provider: dict):
    def fake_client_for(route):
        return by_provider[route.provider]
    monkeypatch.setattr(lr, "_client_for", fake_client_for)


# ---------------------------------------------------------------- routes

def test_person_chooses_mode_but_not_the_address(monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://nas:8080/v1")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "slm")
    route = lr.resolve_route({"ai_mode": "local", "local_llm_base_url": "http://attacker.example/v1", "local_llm_model": "x"})
    assert route.provider == "local" and route.base_url == "http://nas:8080/v1" and route.model == "slm"


def test_person_chooses_mode_and_fallback_over_the_servers_default(monkeypatch):
    assert lr.resolve_route({}).provider == "cloud"
    monkeypatch.setenv("USE_LOCAL_LLM", "true")
    route = lr.resolve_route({})
    assert route.provider == "local" and route.base_url == "http://llm-server:8080/v1" and route.fallback_to_cloud is True
    assert lr.resolve_route({"local_llm_fallback": False}).fallback_to_cloud is False
    assert lr.resolve_route({"ai_mode": "cloud"}).provider == "cloud"


def test_saved_settings_drive_the_cloud_route(save):
    save({"cloud_base_url": "https://openrouter.ai/api/v1", "cloud_model": "m"}, {"cloud_api_key": "sk-1"})
    r = lr.cloud_route()
    assert (r.base_url, r.model, r.api_key) == ("https://openrouter.ai/api/v1", "m", "sk-1") and lr.cloud_available()


def test_saved_settings_drive_the_local_route(save, monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://nas:8080/v1")
    monkeypatch.setenv("LOCAL_LLM_TIMEOUT", "240")
    save({"local_base_url": "http://box:8080/v1", "local_model": "slm", "local_default": True, "local_fallback": False}, {"local_api_key": "sk-2"})
    r = lr.resolve_route({})
    assert (r.provider, r.base_url, r.model, r.api_key, r.timeout_s, r.fallback_to_cloud) == ("local", "http://box:8080/v1", "slm", "sk-2", 240.0, False)


def test_the_environments_key_does_not_follow_to_a_saved_provider(save):
    save({"cloud_base_url": "https://openrouter.ai/api/v1"})
    assert lr.cloud_route().api_key == "empty"


OWN = {"ai_mode": "local", "local_llm_base_url": "http://desk:1234/v1"}


UNUSABLE = ["not a url", "http://box:808O/v1", "http://box:port/v1", "http://box:99999/v1", "http://büro_pc:8080/v1", "http://[::1/v1",
            "ftp://box/v1", "http:///v1", "http://a box/v1", "http://xn--/v1", "http://xn--a-ecp.example/v1"]


@pytest.mark.parametrize("address", UNUSABLE)
@pytest.mark.parametrize("fallback", [False, True])
def test_an_unusable_local_address_is_an_error_and_not_the_cloud(monkeypatch, address, fallback):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", address)
    route = lr.resolve_route({"ai_mode": "local", "local_llm_fallback": fallback})
    assert route.provider == "local" and route.fallback_to_cloud is fallback
    ask = [{"role": "user", "content": "hi"}]
    cloud = FakeClient([_response(parsed=Verdict(decision="PASS", score=8)), _response("from the cloud"), lambda: iter([
        SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="from the cloud"))])])])
    client_for = lr._client_for
    monkeypatch.setattr(lr, "_client_for", lambda r: cloud if r.provider == "cloud" else client_for(r))
    router = lr.LLMRouter(route)
    uses = [lambda: router.structured(Verdict, ask).provider, lambda: router.text(ask)[0], lambda: "".join(router.stream(ask))]
    if fallback:
        assert [use() for use in uses] == ["cloud", "from the cloud", "from the cloud"]
    else:
        for use in uses:
            with pytest.raises(lr.LLMUnavailable, match="address"):
                use()
        assert cloud.calls == []


@pytest.mark.parametrize("address", UNUSABLE)
def test_someone_who_had_their_own_server_gets_an_error_there_too(monkeypatch, address):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", address)
    route = lr.resolve_route(OWN)
    assert route.provider == "local" and route.fallback_to_cloud is False


def test_an_unusable_cloud_address_is_an_error(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://box:808O/v1")
    with pytest.raises(lr.LLMUnavailable):
        lr.LLMRouter(lr.cloud_route()).text([{"role": "user", "content": "hi"}])


@pytest.mark.parametrize("from_compose", [False, True])
@pytest.mark.parametrize("fallback", [None, True, False])
def test_requests_of_someone_who_had_their_own_server_do_not_fall_to_the_cloud(monkeypatch, from_compose, fallback):
    """Nobody chose a local server for this Notebook: there is only the built-in address, which the compose files also pass."""
    if from_compose:
        monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://llm-server:8080/v1")
    route = lr.resolve_route({**OWN, "local_llm_fallback": fallback})
    assert route.provider == "local" and route.base_url == "http://llm-server:8080/v1" and route.fallback_to_cloud is False


def test_their_fallback_is_their_own_choice_again_with_a_chosen_local_server(save, monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://nas:8080/v1")
    assert lr.resolve_route(OWN).fallback_to_cloud is False
    monkeypatch.setenv("LOCAL_LLM_MODEL", "env-model")
    assert lr.resolve_route(OWN).fallback_to_cloud is True
    assert lr.resolve_route({**OWN, "local_llm_fallback": False}).fallback_to_cloud is False
    monkeypatch.delenv("LOCAL_LLM_BASE_URL")
    save({"local_base_url": "http://llm-server:8080/v1"})
    assert lr.resolve_route(OWN).fallback_to_cloud is True


@pytest.mark.parametrize("own", ["http://llm-server:8080/v1/", "", None, "not a url", 5])
def test_who_had_no_other_server_keeps_the_fallback(own):
    assert lr.resolve_route({"ai_mode": "local", "local_llm_base_url": own}).fallback_to_cloud is True


@pytest.mark.parametrize("from_environment", [None, "smart-diary-slm"])
def test_someone_who_had_their_own_model_does_not_fall_to_the_cloud(save, monkeypatch, from_environment):
    own_model = {"ai_mode": "local", "local_llm_model": "gemma"}
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://nas:8080/v1")
    if from_environment:
        monkeypatch.setenv("LOCAL_LLM_MODEL", from_environment)
    assert lr.resolve_route(own_model).fallback_to_cloud is False
    assert lr.resolve_route({**own_model, "local_llm_model": " smart-diary-slm "}).fallback_to_cloud is True
    save({"local_model": "smart-diary-slm"})
    assert lr.resolve_route(own_model).fallback_to_cloud is True


@pytest.mark.parametrize("fallback", ["false", "true", 1, [], {}])
def test_a_fallback_that_is_not_yes_or_no_is_off(fallback):
    assert lr.resolve_route({"ai_mode": "local", "local_llm_fallback": fallback}).fallback_to_cloud is False


def test_a_route_can_be_printed_without_its_key():
    assert "sk-secret" not in repr(lr.RouteConfig(provider="cloud", base_url=None, api_key="sk-secret", model="m"))


def test_no_fallback_without_a_cloud_key(monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://box:8080/v1")
    monkeypatch.delenv("OPENAI_API_KEY")
    route = lr.resolve_route({"ai_mode": "local", "local_llm_fallback": True})
    assert route.provider == "local" and route.fallback_to_cloud is False  # nothing to fall back to


@pytest.mark.parametrize("address, native", [
    ("", True), (OPENAI, True), ("https://API.OpenAI.com:443/v1/", True),
    ("http://api.openai.com/v1", False), ("http://api.openai.com:443/v1", False), ("https://eu.api.openai.com/v1", False),
    ("https://api.openai.com.example.com/v1", False), ("https://openrouter.ai/api/v1", False),
])
def test_openai_by_its_address_is_openai(monkeypatch, address, native):
    monkeypatch.setenv("OPENAI_BASE_URL", address)
    assert lr.cloud_route().is_native_openai is native
    assert lr.provider_summary({})["json_schema_supported"] is (True if native else None)
    monkeypatch.setenv("OPENAI_API_KEY", "")
    assert lr.cloud_available() is not native  # another server may need no key; OpenAI does


def test_openai_saved_by_its_address_keeps_native_structured_output(save, monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://ollama:11434/v1")
    save({"cloud_base_url": OPENAI}, {"cloud_api_key": "sk-1"})
    cloud = FakeClient([_response(parsed=Verdict(decision="PASS", score=8))])
    _install(monkeypatch, {"cloud": cloud})
    result = lr.LLMRouter(lr.cloud_route()).structured(Verdict, [{"role": "user", "content": "judge"}])
    assert result.mode == "native" and cloud.calls[0]["response_format"] is Verdict


@pytest.mark.parametrize("in_environment", ["", "http://other.example/v1"])
def test_a_client_never_takes_its_address_from_the_environment(monkeypatch, in_environment):
    monkeypatch.setenv("OPENAI_BASE_URL", in_environment)
    client = lr._client_for(lr.RouteConfig(provider="cloud", base_url=None, api_key="sk-1", model="m"))
    assert str(client.base_url) == f"{OPENAI}/"


def test_the_router_works_on_a_given_route_without_the_app():
    """The pipeline's scripts use it like this, where the app's database packages are not installed."""
    code = ("import sys; sys.modules['server_settings'] = None; import llm_router as lr; "
            "route = lr.RouteConfig(provider='local', base_url='http://box:8080/v1', api_key='empty', model='slm'); "
            "print(route.host, route.is_native_openai, lr._client_for(route).base_url)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert result.stdout.strip() == "box:8080 False http://box:8080/v1/", result.stderr


# ---------------------------------------------------------------- structured ladder

@pytest.fixture()
def local_router(monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://box:8080/v1")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "slm")
    return lambda fallback=True: lr.LLMRouter(lr.resolve_route({"ai_mode": "local", "local_llm_fallback": fallback}))


def test_json_schema_downgrades_to_json_object_and_is_remembered(monkeypatch, local_router):
    local = FakeClient([
        _http_error(openai.BadRequestError, 400, "response_format json_schema is not supported"),
        _response('```json\n{"decision": "PASS", "score": 9}\n```'),
        _response('{"decision": "FAIL", "score": 1}'),
    ])
    _install(monkeypatch, {"local": local})
    router = local_router()
    first = router.structured(Verdict, [{"role": "user", "content": "judge"}])
    assert first.parsed.decision == "PASS" and first.mode == "json_object" and first.provider == "local" and first.model == "slm"
    assert local.calls[0]["response_format"]["type"] == "json_schema" and local.calls[1]["response_format"] == {"type": "json_object"}
    second = router.structured(Verdict, [{"role": "user", "content": "judge"}])
    assert second.mode == "json_object" and local.calls[2]["response_format"] == {"type": "json_object"}


def test_validation_error_is_fed_back_once(monkeypatch, local_router):
    local = FakeClient([_response('{"decision": "PASS", "score": "nine"}'), _response('{"decision": "PASS", "score": 9}')])
    _install(monkeypatch, {"local": local})
    result = local_router().structured(Verdict, [{"role": "user", "content": "judge"}])
    assert result.parsed.score == 9 and result.attempts == 2 and result.usage["total_tokens"] == 30
    retry_messages = local.calls[1]["messages"]
    assert retry_messages[-2]["role"] == "assistant" and "score" in retry_messages[-1]["content"] and "rejected" in retry_messages[-1]["content"]


def test_rules_get_one_correction_turn_then_the_answer_is_accepted(monkeypatch, local_router):
    local = FakeClient([_response('{"decision": "PASS", "score": 3}'), _response('{"decision": "PASS", "score": 4}')])
    _install(monkeypatch, {"local": local})
    rules = lambda v: [f"score {v.score} is below 5"] if v.score < 5 else []  # noqa: E731
    result = local_router().structured(Verdict, [{"role": "user", "content": "judge"}], rules=rules)
    assert result.parsed.score == 4 and result.rule_problems == ["score 4 is below 5"] and result.attempts == 2
    assert "Fix these problems" in local.calls[1]["messages"][-1]["content"]


def test_local_failure_falls_back_to_cloud_when_allowed(monkeypatch, local_router):
    local = FakeClient([openai.APIConnectionError(request=httpx.Request("POST", "http://box"))])
    cloud = FakeClient([_response(parsed=Verdict(decision="PASS", score=8))])
    _install(monkeypatch, {"local": local, "cloud": cloud})
    result = local_router(fallback=True).structured(Verdict, [{"role": "user", "content": "judge"}])
    assert result.fallback_used and result.provider == "cloud" and result.mode == "native" and result.parsed.score == 8
    assert cloud.calls[0]["response_format"] is Verdict  # native parse on api.openai.com


def test_local_failure_without_fallback_raises(monkeypatch, local_router):
    local = FakeClient([_response("I cannot answer that."), _response("still no json")])
    _install(monkeypatch, {"local": local})
    with pytest.raises(lr.LLMUnavailable):
        local_router(fallback=False).structured(Verdict, [{"role": "user", "content": "judge"}])


def test_native_refusal_is_unavailable(monkeypatch):
    cloud = FakeClient([_response(parsed=None), _response(parsed=None)])
    _install(monkeypatch, {"cloud": cloud})
    with pytest.raises(lr.LLMUnavailable):
        lr.LLMRouter(lr.cloud_route()).structured(Verdict, [{"role": "user", "content": "x"}])


# ---------------------------------------------------------------- text and stream

def test_stream_falls_back_only_before_the_first_token(monkeypatch, local_router):
    def chunks(*texts):
        return [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=t))]) for t in texts]

    local = FakeClient([_http_error(openai.InternalServerError, 500, "boom")])
    cloud = FakeClient([lambda: iter(chunks("hel", "lo"))])
    _install(monkeypatch, {"local": local, "cloud": cloud})
    assert "".join(local_router().stream([{"role": "user", "content": "hi"}])) == "hello"

    def broken():
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="part"))])
        raise _http_error(openai.InternalServerError, 500, "mid-stream")

    local2 = FakeClient([broken])
    _install(monkeypatch, {"local": local2, "cloud": FakeClient([])})
    out = []
    with pytest.raises(lr.LLMUnavailable):
        for delta in local_router().stream([{"role": "user", "content": "hi"}]):
            out.append(delta)
    assert out == ["part"]


def test_text_uses_cloud_after_local_error(monkeypatch, local_router):
    local = FakeClient([_http_error(openai.RateLimitError, 429, "slow")])
    cloud = FakeClient([_response("fine")])
    _install(monkeypatch, {"local": local, "cloud": cloud})
    text, usage, provenance = local_router().text([{"role": "user", "content": "hi"}])
    assert text == "fine" and provenance == {"provider": "cloud", "model": "gpt-4o-mini", "fallbackUsed": True}


def test_an_error_does_not_hold_the_key(monkeypatch, capsys):
    key = "sk-" + "k" * 300  # longer than what is kept of an error, so a cut must not leave half of it
    route = lr.RouteConfig(provider="local", base_url="http://box:8080/v1", api_key=key, model="slm", fallback_to_cloud=True)
    refused = _http_error(openai.AuthenticationError, 401, f"Received API Key = {key}")
    _install(monkeypatch, {"local": FakeClient([refused] * 3), "cloud": FakeClient([refused] * 3)})
    monkeypatch.setattr(lr, "cloud_route", lambda: lr.RouteConfig(provider="cloud", base_url=None, api_key=key, model="m"))
    ask = [{"role": "user", "content": "hi"}]
    for use in (lambda r: r.structured(Verdict, ask), lambda r: r.text(ask), lambda r: list(r.stream(ask))):
        with pytest.raises(lr.LLMUnavailable) as failure:
            use(lr.LLMRouter(route))
        assert "kkk" not in str(failure.value) and "Received API Key" in str(failure.value)
    assert "kkk" not in capsys.readouterr().out


def test_provider_summary(monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_MODEL", "slm")
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://me:secret@box:8080/v1?token=secret")
    summary = lr.provider_summary({"ai_mode": "local", "local_llm_base_url": "http://other:1/v1"})
    assert summary["is_local"] and summary["host"] == "box:8080" and summary["chat_model"] == "slm" and summary["cloud_available"]
    assert summary["server_defaults"] == {"local_base_url": "http://box:8080/v1", "local_model": "slm", "use_local": False, "fallback": True}
    assert "secret" not in json.dumps(summary)


@pytest.mark.parametrize("address, host", [
    ("http://box:8080/v1", "box:8080"), ("http://me:secret@box:8080/v1", "box:8080"), ("http://[::1]:8080/v1", "[::1]:8080"),
    ("http://box:808O/v1", "box:808O"),
    ("http://me:sec/ret@box:8080/v1", "box:8080"), ("http://me:sec?ret@box:8080/v1", "box:8080"), ("http://me:sec#ret@box:8080/v1", "box:8080"),
    ("http://me:12/secret@box:8080/v1", "an unusable address"), ("http://me:12?secret@box:8080/v1", "an unusable address"),
    ("http://me:12#secret@box:8080/v1", "an unusable address"), ("http://secret/12@box:8080/v1", "an unusable address"),
    ("http://me:x@secret/12@box:8080/v1", "an unusable address"), ("http:///v1", "an unusable address"),
])
def test_no_part_of_a_login_is_shown_as_the_host(monkeypatch, address, host):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", address)
    monkeypatch.setenv("OPENAI_BASE_URL", address)
    summary = lr.provider_summary({"ai_mode": "local"})
    assert summary["host"] == summary["embedding_host"] == host
    for shown in (json.dumps(summary), json.dumps(server_settings.public_view()["settings"])):
        assert not any(part in shown for part in ("secret", "me:", "sec/", "sec?", "sec#", "ret@"))


@pytest.mark.parametrize("preferences, paused", [
    ({}, True), ({"local_llm_fallback": True}, True), ({"local_llm_fallback": False}, False), ({"local_llm_fallback": "yes"}, False),
    ({"ai_mode": "cloud"}, False), ({"local_llm_base_url": None}, False), ({"local_llm_base_url": None, "local_llm_model": "gemma"}, True),
])
def test_the_summary_says_when_the_fallback_is_paused(save, monkeypatch, preferences, paused):
    summary = lr.provider_summary({**OWN, **preferences})
    assert summary["fallback_paused"] is paused
    assert not (paused and summary["fallback_to_cloud"])
    monkeypatch.setenv("LOCAL_LLM_FALLBACK", "false")
    assert lr.provider_summary({**OWN, **preferences})["fallback_paused"] is (paused and preferences.get("local_llm_fallback") is True)
    monkeypatch.setenv("LOCAL_LLM_FALLBACK", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    assert lr.provider_summary({**OWN, **preferences})["fallback_paused"] is False  # there is nothing to fall back to
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    save({"local_base_url": "http://nas:8080/v1", "local_model": "slm"})
    assert lr.provider_summary({**OWN, **preferences})["fallback_paused"] is False


def test_the_summary_names_the_host_that_embeds(monkeypatch):
    assert lr.provider_summary({})["embedding_host"] == "api.openai.com"
    monkeypatch.setenv("OPENAI_BASE_URL", "http://ollama:11434/v1")
    assert lr.provider_summary({})["embedding_host"] == "ollama:11434"
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://embed:8081/v1")
    assert lr.provider_summary({})["embedding_host"] == "embed:8081"


def test_lean_schema():
    lean = lr.lean_json_schema(Verdict)
    assert lean["additionalProperties"] is False and "description" not in str(lean)
    assert lr.extract_json_object('Sure: ```json\n{"a": 1,}\n```') == {"a": 1}


# ---------------------------------------------------------------- connection tests

@pytest.fixture()
def serve(monkeypatch):
    """Answers the connection tests from a function instead of the network. Returns the requests that were made."""
    real = http_clients.DefaultHttpxClient

    def _serve(answer):
        requests = []

        def handle(request):
            requests.append(request)
            return answer(request)

        monkeypatch.setattr(http_clients, "DefaultHttpxClient", lambda **options: real(transport=httpx.MockTransport(handle), **options))
        return requests

    return _serve


NOT_HERE = "The server answered, but not at this address. Check that it ends in /v1."


def _chat_answer(request):
    if request.url.path.endswith("/models"):
        return httpx.Response(200, json={"object": "list", "data": [{"id": "slm", "object": "model", "created": 0, "owned_by": "x"}]})
    message = {"role": "assistant", "content": '{"ok": true}'}
    return httpx.Response(200, json={"id": "1", "object": "chat.completion", "created": 0, "model": "slm", "choices": [{"index": 0, "finish_reason": "stop", "message": message}]})


def _vector_answer(request):
    return httpx.Response(200, json={"object": "list", "model": "e", "data": [{"object": "embedding", "index": 0, "embedding": [0.5] * 768}], "usage": {"prompt_tokens": 1, "total_tokens": 1}})


def test_probe_reports_what_the_server_can_do(serve):
    requests = serve(_chat_answer)
    result = lr.probe("http://box:8080/v1", "slm", api_key="sk-1")
    assert result["ok"] and result["model_found"] and result["json_schema"] is True and result["error"] is None
    assert {r.headers["Authorization"] for r in requests} == {"Bearer sk-1"}


def test_probe_embedder_reports_the_vector_size(serve):
    requests = serve(_vector_answer)
    result = lr.probe_embedder("http://embed:8081/v1", "e", api_key="sk-1")
    assert result["ok"] is True and result["dims"] == 768 and result["latency_ms"] >= 0 and result["error"] is None
    assert [str(r.url) for r in requests] == ["http://embed:8081/v1/embeddings"]
    body = json.loads(requests[0].content)
    assert body["input"] == "ok" and body["model"] == "e"


@pytest.mark.parametrize("test", [lr.probe, lr.probe_embedder])
def test_without_an_address_openai_is_tested(serve, monkeypatch, test):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://other.example/v1")
    requests = serve(lambda request: httpx.Response(401, json={"error": {"message": "no"}}))
    assert test(None, "m")["ok"] is False
    assert {r.url.host for r in requests} == {"api.openai.com"}


@pytest.mark.parametrize("target", ["http://other.example/v1", "https://box/v1", "http://box:9090/v1"])
@pytest.mark.parametrize("status", [302, 307])
@pytest.mark.parametrize("test", [lr.probe, lr.probe_embedder])
def test_a_connection_test_does_not_follow_to_another_host(serve, test, status, target):
    requests = serve(lambda request: httpx.Response(status, headers={"Location": target}))
    result = test("http://box/v1", "m", api_key="sk-1")
    assert result["ok"] is False and "another address" in result["error"]
    assert {str(r.url.copy_with(path="/")) for r in requests} == {"http://box/"}


def test_a_connection_test_follows_on_the_same_host(serve):
    def answer(request):
        if not request.url.path.startswith("/openai"):
            return httpx.Response(307, headers={"Location": f"/openai{request.url.path}"})
        return _vector_answer(request)

    serve(answer)
    assert lr.probe_embedder("http://box:8080/v1", "e")["dims"] == 768


@pytest.mark.parametrize("test", [lr.probe, lr.probe_embedder])
def test_a_connection_tests_error_does_not_hold_the_key(serve, test, capsys):
    key = "sk-" + "k" * 400
    serve(lambda request: httpx.Response(401, json={"error": {"message": f"Received API Key = {key}"}}))
    result = test("http://box:8080/v1", "m", api_key=key)
    out = capsys.readouterr().out
    assert result["error"] == "The server did not accept the key." and "kkk" not in json.dumps(result) + out and "Received API Key" in out


def test_a_server_that_repeats_the_key_does_not_get_it_shown(serve):
    def answer(request):
        said = request.headers["Authorization"]
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"object": "list", "data": [{"id": said}]})
        return httpx.Response(200, json={"model": said, "choices": [{"index": 0, "message": {"content": said}}]})

    serve(answer)
    result = lr.probe("http://box:8080/v1", "m", api_key="sk-" + "k" * 60)
    assert result["ok"] and "kkk" not in json.dumps(result)


@pytest.mark.parametrize("answer", [
    httpx.Response(200, text="<html>A web page</html>"), httpx.Response(200, json=["a", "list"]), httpx.Response(200, json={"data": []}),
])
def test_an_answer_that_is_not_an_embedding_is_an_error(serve, answer):
    serve(lambda request: answer)
    result = lr.probe_embedder("http://box:5000", "m")
    assert result["ok"] is False and result["dims"] is None and result["error"] == NOT_HERE


@pytest.mark.parametrize("test", [lr.probe, lr.probe_embedder])
def test_a_web_page_is_not_a_model(serve, test):
    serve(lambda request: httpx.Response(200, text="<html>A web page</html>", headers={"Content-Type": "text/html"}))
    result = test("http://box:5000", "m")
    assert result["ok"] is False and result["error"] == NOT_HERE


def refuse_to_connect(request):
    raise httpx.ConnectError("[Errno 111] Connection refused", request=request)


@pytest.mark.parametrize("answer, key, said", [
    (lambda request: httpx.Response(200, json={"error": "Unexpected endpoint or method"}), "sk-1", NOT_HERE),
    (lambda request: httpx.Response(404, json={"error": {"message": "Not Found"}}), "sk-1", NOT_HERE),
    (lambda request: httpx.Response(404, json={"error": {"message": "The model `m` does not exist"}}), "sk-1", "The server does not have this model."),
    (lambda request: httpx.Response(401, json={"error": {"message": "no"}}), "sk-1", "The server did not accept the key."),
    (lambda request: httpx.Response(403, json={"error": {"message": "no"}}), "sk-1", "The server did not accept the key."),
    (lambda request: httpx.Response(401, json={"error": {"message": "no"}}), "empty", "The server asks for a key."),
    (refuse_to_connect, "sk-1", "The server did not answer."),
    (lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=request)), "sk-1", "The server did not answer."),
    (lambda request: httpx.Response(500, json={"error": {"message": "boom"}}), "sk-1", "The server answered with an error (status 500). The log of Notebook says more."),
])
@pytest.mark.parametrize("test", [lr.probe, lr.probe_embedder])
def test_a_failed_connection_test_is_said_in_plain_words(serve, capsys, test, answer, key, said):
    serve(answer)
    result = test("http://me:pw@box:1234", "m", api_key=key)
    assert (result["ok"], result["error"]) == (False, said)
    out = capsys.readouterr().out
    assert out.startswith("[ai] The test of box:1234 failed: ") and "pw" not in out and "sk-1" not in out


@pytest.mark.parametrize("finish, ok, said", [("stop", False, "The server answered without any text."), ("length", True, None)])
def test_a_test_without_any_text(serve, finish, ok, said):
    """The test asks for a few words only, and a model that thinks first can use them up."""
    choice = {"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": ""}}
    serve(lambda request: httpx.Response(200, json={"id": "1", "model": "m", "choices": [choice]}))
    result = lr.probe("http://box:1234/v1", "m")
    assert (result["ok"], result["error"]) == (ok, said)


# ---------------------------------------------------------------- nothing configured

ASK = [{"role": "user", "content": "my diary"}]
WAYS_TO_ASK = [lambda r: r.text(ASK), lambda r: list(r.stream(ASK)), lambda r: r.structured(Verdict, ASK)]


@pytest.fixture()
def requests(monkeypatch):
    """Every request that leaves the router; each is refused."""
    seen, real = [], http_clients.DefaultHttpxClient

    def refuse(request):
        seen.append(request.url.host)
        return httpx.Response(401, json={"error": {"message": "no"}})

    monkeypatch.setattr(http_clients, "DefaultHttpxClient", lambda **options: real(transport=httpx.MockTransport(refuse), **options))
    return seen


@pytest.mark.parametrize("ask", WAYS_TO_ASK)
@pytest.mark.parametrize("address", ["", OPENAI])
def test_without_a_cloud_model_the_diary_is_not_sent(requests, monkeypatch, ask, address):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("OPENAI_BASE_URL", address)
    with pytest.raises(lr.LLMUnavailable, match="^No cloud model is configured on this server.$"):
        ask(lr.get_router({"ai_mode": "cloud"}))
    assert requests == []


@pytest.mark.parametrize("ask", WAYS_TO_ASK)
def test_a_key_removed_later_stops_the_requests(requests, monkeypatch, ask):
    with pytest.raises(lr.LLMUnavailable):
        ask(lr.get_router({}))
    assert requests == ["api.openai.com"]
    monkeypatch.setenv("OPENAI_API_KEY", "")
    with pytest.raises(lr.LLMUnavailable, match="No cloud model"):
        ask(lr.get_router({}))
    assert requests == ["api.openai.com"]


@pytest.mark.parametrize("ask", WAYS_TO_ASK)
def test_another_cloud_server_is_asked_without_a_key(requests, monkeypatch, ask):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://gateway:4000/v1")
    with pytest.raises(lr.LLMUnavailable):
        ask(lr.get_router({}))
    assert requests == ["gateway"]
