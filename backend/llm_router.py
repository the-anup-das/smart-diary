"""
Per-request routing between the configured cloud model and a local OpenAI-compatible server.

Addresses, models and keys come from the server settings (server_settings.py), which only the owner
changes. A person's preferences choose between the two providers and allow the fallback: ai_mode
("cloud" | "local") and local_llm_fallback. Older pages also save local_llm_base_url and
local_llm_model there; those are ignored, except that someone who had chosen a server or model of their
own is not moved to the cloud by losing it (resolve_route). Local mode reaches the cloud through the
fallback only: a local address that cannot be used is an error like a server that does not answer.

Nothing is resolved at import time. Structured output uses a ladder: OpenAI's native parse for
api.openai.com, otherwise a `json_schema` response format, downgraded to `json_object` and then
plain text when a server rejects it (remembered per host), followed by strict parsing, repair,
Pydantic validation, one retry with the validation errors fed back, and optional business rules
that get one correction turn before the answer is accepted anyway. When the local model fails
and the person allowed it, the same request is repeated on the cloud model.

A choice counts from the moment it is made. The person's preferences and the settings are therefore read again before every
request that is sent: the first one, a retry, a correction and the fallback, and for each call of a decision.
"""
from __future__ import annotations

import json
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Callable, Iterator, Optional, TypeVar
from urllib.parse import urlparse

import httpx
import openai
from openai import OpenAI
from pydantic import BaseModel, ValidationError

from addresses import UNREADABLE, plain_address, usable_address
from http_clients import LeftTheHost, client_staying_at

try:  # optional: mends trailing commas and truncated objects from small models
    import json_repair
except ImportError:  # pragma: no cover
    json_repair = None

OPENAI_BASE_URL = "https://api.openai.com/v1"
NO_MODEL = "No AI model is set up on this server. The owner can choose one under Settings, Server."
NO_CLOUD_MODEL = "No cloud model is configured on this server."
NO_KEY = "empty"  # the SDK refuses to start without a key, and most local servers accept any
_RESPONSE_FORMAT_HINTS = ("response_format", "json_schema", "json_object", "structured", "not supported", "unsupported", "invalid")
_clients: dict[tuple, OpenAI] = {}
_json_schema_support: dict[str, bool] = {}
_check: ContextVar[Callable[[], None] | None] = ContextVar("check", default=None)  # of the request that this thread is about to send
_Answer = TypeVar("_Answer")


class LLMUnavailable(Exception):
    """The configured model could not produce a usable answer."""


class NoModel(LLMUnavailable):
    """There is no model to ask. Trying again does not help, the owner has to set one up."""


def told(error: LLMUnavailable, otherwise: str) -> str:
    """What a person reads when a request failed. The error itself is for the log."""
    return NO_MODEL if isinstance(error, NoModel) else otherwise


class ChoiceChanged(LLMUnavailable, openai.OpenAIError):
    """Nothing more is sent, because of what was chosen since. As an OpenAIError it passes through that library, which does not try again."""


def _server():
    """The server settings. Imported on use: data_pipeline runs the router on its own route, without the app's database packages."""
    import server_settings
    return server_settings


def shown_host(address: str | None) -> str:
    """The host as everyone may see it: an address from the environment file can hold a login."""
    plain = plain_address(address or OPENAI_BASE_URL)
    return re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", plain).split("/")[0] or UNREADABLE


def without_keys(text: str, *keys: str | None) -> str:
    """Some servers repeat the key they were sent, and errors are logged and shown."""
    for key in keys:
        if key and key != NO_KEY:
            text = text.replace(key, "***")
    return text


def _describe(error: Exception, api_key: str, limit: int = 240) -> str:
    if isinstance(error, LLMUnavailable):
        return str(error)
    return f"{type(error).__name__}: {without_keys(str(error), api_key)[:limit]}"


def is_openai(address: str | None) -> bool:
    """OpenAI itself, whether it is meant by no address or named by its own."""
    return _server().address_host(address) == "https://api.openai.com:443"


@dataclass(frozen=True)
class RouteConfig:
    provider: str                     # "cloud" | "local"
    base_url: Optional[str]
    api_key: str = field(repr=False)
    model: str
    timeout_s: float = 90.0
    fallback_to_cloud: bool = False

    @property
    def host(self) -> str:
        return shown_host(self.base_url)

    @property
    def is_native_openai(self) -> bool:
        return self.provider == "cloud" and is_openai(self.base_url)


def cloud_route() -> RouteConfig:
    settings = _server().current()
    return RouteConfig(
        provider="cloud",
        base_url=settings.cloud_base_url,
        api_key=settings.cloud_api_key or NO_KEY,
        model=settings.cloud_model,
        timeout_s=settings.cloud_timeout_s,
    )


def cloud_available() -> bool:
    """Whether anything would be sent to the cloud. The list of hosts in Settings goes by the same."""
    return refusal(cloud_route()) is None


def _has_what_it_needs(route: RouteConfig) -> bool:
    """OpenAI needs a key. Another server may work without one."""
    return route.api_key != NO_KEY or not route.is_native_openai


def valid_http_url(url: str) -> bool:
    return usable_address(url)


def _preference(preferences, key: str, kind: type):
    """One preference, or None if it is not set. The browser writes them, so the value can be anything; another type is not set."""
    value = preferences.get(key) if isinstance(preferences, dict) else None
    return value if isinstance(value, kind) else None


def own_local_address(preferences) -> str:
    """The local server this person chose for themselves on an older page, as it was typed, or an empty text."""
    return (_preference(preferences, "local_llm_base_url", str) or "").strip().rstrip("/")


def own_local_model(preferences) -> str:
    return (_preference(preferences, "local_llm_model", str) or "").strip()


def wants_local(preferences) -> bool:
    """Whether this person uses the local model: their own choice, or else the server's default."""
    mode = (_preference(preferences, "ai_mode", str) or "").strip().lower()
    return mode == "local" if mode else _server().current().local_default


def _was_an_address(own: str) -> bool:
    """Whether the version before used it as one. It accepted more than can be reached, and sent the rest to the cloud."""
    try:
        parts = urlparse(own)
    except ValueError:
        return True  # it failed on this
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def own_address_replaced(preferences) -> bool:
    """Whether this person had chosen a local server of their own, before there was one for everyone, and it is another one."""
    own = own_local_address(preferences)
    return _was_an_address(own) and own != _server().current().local_base_url


def own_choice_replaced(preferences) -> bool:
    """The same for the server or the model."""
    own_model = own_local_model(preferences)
    return own_address_replaced(preferences) or bool(own_model) and own_model != _server().current().local_model


def _allows_fallback(preferences) -> bool:
    """The person's own choice, or else the server's default. Anything but a clear yes is a no."""
    choice = preferences.get("local_llm_fallback") if isinstance(preferences, dict) else None
    return _server().current().local_fallback if choice is None else choice is True


def fallback_paused(preferences) -> bool:
    """Whether the cloud fallback is allowed but off, because this person's own local server or model was replaced and
    nobody has chosen both for this server."""
    server = _server()
    return (wants_local(preferences) and _allows_fallback(preferences) and cloud_available() and own_choice_replaced(preferences)
            and not (server.has_chosen_local_address() and server.has_chosen_local_model()))


def resolve_route(preferences: dict | None = None) -> RouteConfig:
    """The route for one request. Local mode always gives the local route, also when its address cannot be used.

    Someone who had chosen a local server or model of their own is moved to this server's. Unless somebody chose both
    here, there may be nothing at the built-in address, or not that model. They get an error then: the cloud must not
    take over their diary unnoticed.
    """
    if not wants_local(preferences):
        return cloud_route()
    settings = _server().current()
    return RouteConfig(
        provider="local",
        base_url=settings.local_base_url,
        api_key=settings.local_api_key or NO_KEY,
        model=settings.local_model,
        timeout_s=settings.local_timeout_s,
        fallback_to_cloud=_allows_fallback(preferences) and cloud_available() and not fallback_paused(preferences),
    )


def refusal(route: RouteConfig) -> str | None:
    """Why nothing is sent on this route, or None. The list of hosts in Settings goes by this too."""
    if route.base_url and not valid_http_url(route.base_url):
        return f"The {route.provider} address is not a valid http(s) URL. It can be corrected under Settings, Server."
    if not _has_what_it_needs(route):  # OpenAI would refuse the request, but it would have the text
        return NO_CLOUD_MODEL
    return None


def _check_first() -> None:
    check = _check.get()
    if check:
        check()


def _client_for(route: RouteConfig) -> OpenAI:
    refused = refusal(route)
    if refused:
        raise NoModel(refused)
    key = (route.base_url, route.api_key, route.timeout_s)
    client = _clients.get(key)
    if client is None:
        # Without an address the SDK would take the one in the environment, which may not be the one in force.
        address = route.base_url or OPENAI_BASE_URL
        client = OpenAI(api_key=route.api_key, base_url=address, timeout=route.timeout_s, max_retries=1,
                        http_client=client_staying_at(address, before_each=_check_first, timeout=route.timeout_s))
        _clients[key] = client
    return client


def usage_dict(response) -> dict:
    usage = getattr(response, "usage", None)
    prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion = int(getattr(usage, "completion_tokens", 0) or 0)
    total = int(getattr(usage, "total_tokens", 0) or 0) or prompt + completion
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}


def _add_usage(a: dict, b: dict) -> dict:
    return {k: a.get(k, 0) + b.get(k, 0) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}


def _strip_schema(schema: dict) -> None:
    """Goes from one schema to those inside it, and not through their names: a field can be called `description` itself."""
    for key in ("description", "title", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "examples"):
        schema.pop(key, None)
    if schema.get("type") == "object" and "properties" in schema:
        schema.setdefault("additionalProperties", False)
    inside = [part for key in ("properties", "$defs") for part in schema.get(key, {}).values()]
    inside += [part for key in ("anyOf", "oneOf", "allOf", "prefixItems") for part in schema.get(key, [])]
    inside += [schema[key] for key in ("items", "additionalProperties") if isinstance(schema.get(key), dict)]
    for part in inside:
        _strip_schema(part)


def lean_json_schema(schema: type[BaseModel]) -> dict:
    """The schema without descriptions and numeric bounds: a smaller grammar, and Pydantic checks the bounds after."""
    body = schema.model_json_schema()
    _strip_schema(body)
    return body


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.MULTILINE)


def extract_json_object(text: str) -> dict | None:
    if not text:
        return None
    candidate = _FENCE.sub("", text.strip()).strip()
    start, end = candidate.find("{"), candidate.rfind("}")
    if start != -1 and end > start:
        candidate = candidate[start:end + 1]
    loaders = [json.loads] + ([json_repair.loads] if json_repair else [])
    for loader in loaders:
        try:
            data = loader(candidate)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(data, dict) and data:
            return data
    return None


def _format_validation_error(ve: ValidationError) -> str:
    return "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in ve.errors()[:5])


def _mentions_response_format(err: Exception) -> bool:
    text = str(err).lower()
    return any(hint in text for hint in _RESPONSE_FORMAT_HINTS)


@contextmanager
def _reading_an_answer():
    """For sending a request and reading what comes back. A server can answer with status 200 and a web page, or with an error in
    JSON, and the OpenAI library passes that on or fails on it in many ways."""
    try:
        yield
    except (AttributeError, TypeError, LookupError, ValueError) as e:
        raise LLMUnavailable(f"the answer is not one of a chat model ({type(e).__name__})") from e


def _text_of(response) -> str:
    return response.choices[0].message.content or ""


@dataclass
class StructuredResult:
    parsed: BaseModel
    usage: dict
    provider: str
    model: str
    fallback_used: bool = False
    mode: str = "native"
    attempts: int = 1
    rule_problems: list[str] = field(default_factory=list)

    @property
    def provenance(self) -> dict:
        return {"provider": self.provider, "model": self.model, "fallbackUsed": self.fallback_used, "mode": self.mode}


def _same_server(one: RouteConfig, other: RouteConfig) -> bool:
    return (one.provider, one.base_url) == (other.provider, other.base_url)


class LLMRouter:
    """Sends one person's requests. `preferences_now` reads their preferences again, or returns None when nothing may be sent for
    them any more. Without it `route` is used as it is, for scripts that have no person."""

    def __init__(self, route: RouteConfig, preferences_now: Callable[[], dict | None] | None = None):
        self.route = route
        self._preferences_now = preferences_now

    # ------------------------------------------------------------------ where a request may go
    def _route_now(self) -> RouteConfig:
        if self._preferences_now is None:
            return self.route
        try:
            preferences = self._preferences_now()
        except Exception as e:  # noqa: BLE001 - whatever the reason, it is not known what is allowed
            raise ChoiceChanged(f"the choice of model could not be read ({type(e).__name__})") from e
        if preferences is None:
            raise ChoiceChanged("the AI was paused or the account was deleted meanwhile")
        return resolve_route(preferences)

    def _check_still_allowed(self, route: RouteConfig) -> None:
        """Raises ChoiceChanged unless a request on this route may be sent now."""
        now = self._route_now()
        allowed = [now, cloud_route()] if now.fallback_to_cloud else [now]
        if not any(_same_server(route, other) and not refusal(other) for other in allowed):
            raise ChoiceChanged(f"{route.host} is no longer the choice for this request")

    @contextmanager
    def _checking(self, route: RouteConfig):
        token = _check.set(lambda: self._check_still_allowed(route))
        try:
            yield
        finally:
            _check.reset(token)

    def _fallback_from(self, route: RouteConfig, error: Exception) -> RouteConfig:
        """The cloud route, if the fallback was allowed when the request began and still is. Otherwise raises LLMUnavailable."""
        failure = error
        if not isinstance(error, LLMUnavailable):
            failure = LLMUnavailable(_describe(error, route.api_key))
            failure.__cause__ = error
        if not route.fallback_to_cloud:
            raise failure
        cloud = cloud_route()
        try:
            self._check_still_allowed(cloud)
        except ChoiceChanged as reason:
            print(f"[llm] {route.model} on {route.host} failed ({failure}), and the cloud model is not used: {reason}", flush=True)
            raise failure
        print(f"[llm] {route.model} on {route.host} failed ({failure}); using the cloud model for this request", flush=True)
        return cloud

    def _answer(self, ask: Callable[[RouteConfig], _Answer]) -> tuple[_Answer, RouteConfig, bool]:
        """What `ask` returns for the route in force now or, when that fails and it is allowed, for the cloud. With it, the
        route that answered and whether it was the fallback."""
        route, fell_back = self._route_now(), False
        while True:
            try:
                with self._checking(route):
                    return ask(route), route, fell_back
            except (openai.OpenAIError, LLMUnavailable, httpx.HTTPError) as e:  # the last one while a stream is read
                route, fell_back = self._fallback_from(route, e), True

    # ------------------------------------------------------------------ one structured answer
    @staticmethod
    def _complete(client: OpenAI, route: RouteConfig, messages: list[dict], schema: type[BaseModel], temperature: float, max_tokens: int | None):
        """One structured request. Returns (mode, payload, usage); payload is a parsed model for 'native', else text."""
        extra = {"max_tokens": max_tokens} if max_tokens else {}
        try:
            if route.is_native_openai:
                parse = getattr(client.chat.completions, "parse", None) or client.beta.chat.completions.parse
                with _reading_an_answer():
                    response = parse(model=route.model, messages=messages, response_format=schema, temperature=temperature, **extra)
                    choice = response.choices[0]
                parsed = getattr(getattr(choice, "message", None), "parsed", None)
                if parsed is None:
                    detail = getattr(getattr(choice, "message", None), "refusal", None) or getattr(choice, "finish_reason", "unknown")
                    raise LLMUnavailable(f"no structured answer ({detail})")
                return "native", parsed, usage_dict(response)
            mode = "json_schema" if _json_schema_support.get(route.base_url or "", True) else "json_object"
            for _ in range(3):
                if mode == "json_schema":
                    response_format = {"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": lean_json_schema(schema)}}
                elif mode == "json_object":
                    response_format = {"type": "json_object"}
                else:
                    response_format = None
                try:
                    with _reading_an_answer():
                        response = client.chat.completions.create(
                            model=route.model, messages=messages, temperature=temperature,
                            **({"response_format": response_format} if response_format else {}), **extra,
                        )
                        return mode, _text_of(response), usage_dict(response)
                except openai.BadRequestError as e:
                    if mode != "text" and _mentions_response_format(e):
                        if mode == "json_schema":
                            _json_schema_support[route.base_url or ""] = False
                            mode = "json_object"
                        else:
                            mode = "text"
                        continue
                    raise
            raise LLMUnavailable("could not agree a response format with the server")
        except LLMUnavailable:
            raise
        except openai.OpenAIError as e:
            raise LLMUnavailable(_describe(e, route.api_key)) from e

    def _structured_on(self, route: RouteConfig, schema, messages, temperature, max_tokens, rules) -> StructuredResult:
        client = _client_for(route)
        msgs = list(messages)
        total_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        soft_result: StructuredResult | None = None
        last_error = "no answer"
        for attempt in (1, 2):
            mode, payload, usage = self._complete(client, route, msgs, schema, temperature, max_tokens)
            total_usage = _add_usage(total_usage, usage)
            if mode == "native":
                parsed, error, raw = payload, None, payload.model_dump_json()
            else:
                raw = payload
                data = extract_json_object(payload)
                if data is None:
                    parsed, error = None, "the reply contained no JSON object"
                else:
                    try:
                        parsed, error = schema.model_validate(data), None
                    except ValidationError as ve:
                        parsed, error = None, _format_validation_error(ve)
            if parsed is None:
                last_error = error or "unusable reply"
                msgs = msgs + [
                    {"role": "assistant", "content": raw[:6000] if isinstance(raw, str) else ""},
                    {"role": "user", "content": f"That reply was rejected: {last_error}\nReturn only the corrected JSON object."},
                ]
                continue
            problems = list(rules(parsed)) if rules else []
            result = StructuredResult(parsed, total_usage, route.provider, route.model, False, mode, attempt, problems)
            if problems and attempt == 1:
                soft_result = result
                msgs = msgs + [
                    {"role": "assistant", "content": parsed.model_dump_json()},
                    {"role": "user", "content": "Fix these problems and return only the corrected JSON object:\n- " + "\n- ".join(problems)},
                ]
                continue
            return result
        if soft_result is not None:
            soft_result.usage = total_usage
            soft_result.attempts = 2
            return soft_result
        raise LLMUnavailable(f"{route.model} on {route.host}: {last_error}")

    # ------------------------------------------------------------------ public API
    def structured(self, schema: type[BaseModel], messages: list[dict], *, temperature: float = 0.2, max_tokens: int | None = 2048,
                   rules: Callable[[BaseModel], list[str]] | None = None) -> StructuredResult:
        """A validated `schema` instance, from the configured model or, when allowed, the cloud fallback."""
        result, _, result.fallback_used = self._answer(
            lambda route: self._structured_on(route, schema, messages, temperature, max_tokens, rules))
        return result

    def text(self, messages: list[dict], *, temperature: float = 0.7, max_tokens: int | None = None) -> tuple[str, dict, dict]:
        """Plain completion. Returns (text, usage, provenance)."""
        def ask(route: RouteConfig):
            with _reading_an_answer():
                response = _client_for(route).chat.completions.create(
                    model=route.model, messages=messages, temperature=temperature, **({"max_tokens": max_tokens} if max_tokens else {}),
                )
                content = _text_of(response).strip()
            if not content:
                raise LLMUnavailable("the answer has no text")
            return content, response

        (content, response), route, fell_back = self._answer(ask)
        return content, usage_dict(response), {"provider": route.provider, "model": route.model, "fallbackUsed": fell_back}

    def stream(self, messages: list[dict], *, temperature: float = 0.7, max_tokens: int | None = None) -> Iterator[str]:
        """Token deltas. Falls back to the cloud model only when the local one fails before its first token. After that token
        nothing more is sent, so an answer that has begun is finished whatever is chosen meanwhile."""
        def begin(route: RouteConfig) -> tuple[str, Iterator[str]]:
            with _reading_an_answer():
                chunks = _client_for(route).chat.completions.create(
                    model=route.model, messages=messages, temperature=temperature, stream=True,
                    **({"max_tokens": max_tokens} if max_tokens else {}),
                )
                deltas = filter(None, (chunk.choices[0].delta.content if chunk.choices else None for chunk in chunks))
                first = next(deltas, None)
            if first is None:
                raise LLMUnavailable("the answer has no text")
            return first, deltas

        (first, others), route, _ = self._answer(begin)
        yield first
        try:
            yield from others
        except (openai.OpenAIError, httpx.HTTPError) as e:
            raise LLMUnavailable(_describe(e, route.api_key)) from e


def get_router(preferences: dict | None = None, preferences_now: Callable[[], dict | None] | None = None) -> LLMRouter:
    """The router for one person. Whoever answers a request passes `preferences_now` (preferences_store.reader), so that a
    choice made while a model works is kept. Without it only the server's settings are read again."""
    return LLMRouter(resolve_route(preferences), preferences_now or (lambda: preferences or {}))


class _Probe(BaseModel):
    ok: bool


def _probe_client(base_url: str | None, api_key: str, timeout: float) -> OpenAI:
    """A client for one connection test. The scheme and the port must stay the same too, because a key belongs to all three."""
    address = base_url or OPENAI_BASE_URL

    def same_host(start: httpx.URL, target: httpx.URL) -> bool:
        return _server().address_host(str(target)) == _server().address_host(str(start))

    http_client = client_staying_at(address, same_host, timeout=timeout)
    return OpenAI(api_key=api_key, base_url=address, timeout=timeout, max_retries=0, http_client=http_client)


def _probe_error(error: Exception, address: str | None, api_key: str) -> str:
    """What went wrong in a connection test, for the person who reads it. The technical text goes to the log."""
    print(f"[ai] The test of {shown_host(address)} failed: {_describe(error, api_key, 300)}", flush=True)
    if isinstance(error.__cause__, LeftTheHost):
        return "This server sends requests on to another address, so the test stopped. Enter that address instead."
    if isinstance(error, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return "The server did not accept the key." if api_key != NO_KEY else "The server asks for a key."
    if isinstance(error, openai.NotFoundError) and "model" in str(error).lower():
        return "The server does not have this model."
    if isinstance(error, openai.APIConnectionError):
        return "The server did not answer."
    if isinstance(error, openai.APIStatusError) and not isinstance(error, openai.NotFoundError):
        return f"The server answered with an error (status {error.status_code}). The log of Notebook says more."
    return "The server answered, but not at this address. Check that it ends in /v1."


def probe(base_url: str | None, model: str, api_key: str = NO_KEY, timeout: float = 15.0) -> dict:
    """Check a server: list models, one tiny completion, and whether it honours a JSON-schema response format."""
    result: dict = {"ok": False, "base_url": plain_address(base_url), "model": model, "models_listed": [], "model_found": None, "json_schema": None, "latency_ms": None, "error": None}
    try:
        with _probe_client(base_url, api_key, timeout) as client:
            try:
                listed = [m.id for m in client.models.list().data][:40]
                result["models_listed"] = [without_keys(name, api_key) for name in listed]
                result["model_found"] = model in listed if listed else None
            except Exception:  # noqa: BLE001 - not every server has a list
                pass
            started = time.monotonic()
            with _reading_an_answer():
                response = client.chat.completions.create(model=model, messages=[{"role": "user", "content": "Reply with the single word: ok"}], max_tokens=5)
                reply, cut_off = _text_of(response), response.choices[0].finish_reason == "length"
            if not reply.strip() and not cut_off:  # a model that thinks first can need more than these few tokens
                result["error"] = "The server answered without any text."
                return result
            result["latency_ms"] = int((time.monotonic() - started) * 1000)
            result["reply"] = without_keys(reply, api_key).strip()[:40]
            result["served_model"] = without_keys(getattr(response, "model", None) or "", api_key) or None
            result["ok"] = True
            try:
                schema_response = client.chat.completions.create(
                    model=model, messages=[{"role": "user", "content": "Return a JSON object with ok set to true."}], max_tokens=40,
                    response_format={"type": "json_schema", "json_schema": {"name": "Probe", "schema": lean_json_schema(_Probe)}},
                )
                content = (schema_response.choices[0].message.content or "") if schema_response.choices else ""
                data = extract_json_object(content)
                result["json_schema"] = bool(data and data.get("ok") is True)
            except openai.BadRequestError:
                result["json_schema"] = False
            except (openai.OpenAIError, AttributeError, TypeError, LookupError):
                result["json_schema"] = None
    except Exception as e:  # noqa: BLE001 - an address can lead to anything, a web page for example
        result["error"] = _probe_error(e, base_url, api_key)
    return result


def probe_embedder(base_url: str | None, model: str, api_key: str = NO_KEY, timeout: float = 15.0) -> dict:
    """Check an embedding server with one short text, and report the size of its vectors."""
    result: dict = {"ok": False, "dims": None, "latency_ms": None, "error": None}
    try:
        with _probe_client(base_url, api_key, timeout) as client:
            started = time.monotonic()
            response = client.embeddings.create(model=model, input="ok", encoding_format="float")  # the format mem0 asks for
            latency_ms = int((time.monotonic() - started) * 1000)
            result.update(ok=True, dims=len(response.data[0].embedding), latency_ms=latency_ms)
    except Exception as e:  # noqa: BLE001 - as in probe()
        result["error"] = _probe_error(e, base_url, api_key)
    return result


def provider_summary(preferences: dict | None = None) -> dict:
    """What the settings page shows."""
    route, cloud = resolve_route(preferences), cloud_route()
    settings = _server().current()
    return {
        "mode": route.provider,
        "host": route.host,
        "chat_model": route.model,
        "is_local": route.provider == "local",
        "fallback_to_cloud": route.fallback_to_cloud,
        "fallback_paused": fallback_paused(preferences),
        "cloud_available": cloud_available(),
        "cloud_model": cloud.model,
        "json_schema_supported": True if route.is_native_openai else _json_schema_support.get(route.base_url),
        "embedding_model": settings.embedding_model,
        "embedding_host": shown_host(settings.embedder_endpoint()[0]),
        "server_defaults": {
            "local_base_url": plain_address(settings.local_base_url), "local_model": settings.local_model,
            "use_local": settings.local_default, "fallback": settings.local_fallback,
        },
    }


def reset_caches() -> None:
    """Forget the clients and what each server supports, after a settings change and in tests."""
    _clients.clear()
    _json_schema_support.clear()
