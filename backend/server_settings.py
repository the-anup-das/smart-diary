"""Settings that hold for the whole server: AI providers, their keys, prices and sign-up.

Each value comes from the environment file unless the owner saved another one in Settings. Saved values are
kept in memory and read again after every change, so this works for one backend process. Keys are stored
encrypted with JWT_SECRET, and a key is used only for the host it was entered for, whether it was saved or
stands in the environment file: choosing another provider must not send it the old provider's key.
"""
import base64
import hashlib
import math
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import Session

import models
from addresses import plain_address, split_address, usable_address

PUBLIC_KEYS = ("cloud_base_url", "cloud_model", "local_base_url", "local_model", "local_default",
               "local_fallback", "embedding_base_url", "embedding_model", "embedding_dims",
               "allow_registration", "price_in_per_m", "price_out_per_m")
SECRET_NAMES = ("cloud_api_key", "local_api_key", "embedding_api_key")

_ADDRESSES = ("cloud_base_url", "local_base_url", "embedding_base_url")
_ADDRESS_OF = dict(zip(SECRET_NAMES, _ADDRESSES))
_MODELS = ("cloud_model", "local_model", "embedding_model")
_SWITCHES = ("local_default", "local_fallback", "allow_registration")
_PRICES = ("price_in_per_m", "price_out_per_m")

BUILT_IN_LOCAL_ADDRESS = "http://llm-server:8080/v1"
BUILT_IN_LOCAL_MODEL = "smart-diary-slm"
# As the page under Settings, Server names them, for messages.
_LABELS = dict.fromkeys(_ADDRESSES, "Address") | dict.fromkeys(_MODELS, "Model name") | dict.fromkeys(SECRET_NAMES, "API key") | {
    "embedding_dims": "Vector size",
    "price_in_per_m": "Input price per million tokens",
    "price_out_per_m": "Output price per million tokens",
    "local_default": "Use the local model by default",
    "local_fallback": "Fall back to the cloud model when the local one fails",
    "allow_registration": "Allow new people to sign up",
}
_DEFAULTS = {
    "cloud_base_url": None,  # OpenAI
    "cloud_model": "gpt-4o-mini",
    "local_base_url": BUILT_IN_LOCAL_ADDRESS,
    "local_model": BUILT_IN_LOCAL_MODEL,
    "local_default": False,
    "local_fallback": True,
    "embedding_base_url": None,  # the cloud provider
    "embedding_model": "text-embedding-3-small",
    "embedding_dims": None,
    "allow_registration": True,
    "price_in_per_m": None,
    "price_out_per_m": None,
}
_VARIABLES = {
    "cloud_base_url": "OPENAI_BASE_URL",
    "cloud_model": "CHAT_MODEL",
    "local_base_url": "LOCAL_LLM_BASE_URL",
    "local_model": "LOCAL_LLM_MODEL",
    "local_default": "USE_LOCAL_LLM",
    "local_fallback": "LOCAL_LLM_FALLBACK",
    "embedding_base_url": "EMBEDDING_BASE_URL",
    "embedding_model": "EMBEDDING_MODEL",
    "embedding_dims": "EMBEDDING_DIMS",
    "allow_registration": "ALLOW_REGISTRATION",
    "price_in_per_m": "CLOUD_PRICE_IN_PER_M",
    "price_out_per_m": "CLOUD_PRICE_OUT_PER_M",
}
_SECRET_VARIABLES = {
    "cloud_api_key": "OPENAI_API_KEY",
    "local_api_key": "LOCAL_LLM_API_KEY",
    "embedding_api_key": "EMBEDDING_API_KEY",
}
_EXAMPLE_KEYS = ("sk-proj-...", "sk-proj-your-key-here")  # from .env.example and deployment/omv/notebook.env.example


@dataclass(frozen=True)
class ServerSettings:
    """The values in force. The keys are left out of its repr, so that it can be printed."""
    cloud_base_url: str | None
    cloud_model: str
    cloud_api_key: str | None = field(repr=False)
    cloud_timeout_s: float
    local_base_url: str
    local_model: str
    local_api_key: str | None = field(repr=False)
    local_default: bool
    local_fallback: bool
    local_timeout_s: float
    embedding_base_url: str | None
    embedding_model: str
    embedding_dims: int | None
    embedding_api_key: str | None = field(repr=False)
    allow_registration: bool
    price_in_per_m: float | None
    price_out_per_m: float | None

    def embedder_endpoint(self) -> tuple[str | None, str | None]:
        """The embedder's address (None is OpenAI) and key. Without an address of its own it is the cloud provider."""
        return self.embedding_base_url or self.cloud_base_url, self.embedding_api_key


@dataclass(frozen=True)
class _SavedSecret:
    host: str
    value: str | None = field(repr=False)  # None when it cannot be decrypted


@dataclass(frozen=True)
class _Saved:
    settings: dict
    secrets: dict[str, _SavedSecret]


_saved = _Saved({}, {})
_reported: set[str] = set()  # the environment variables whose value was said to be unusable
_changing = threading.RLock()  # a slow reload must not put back what a later change replaced


def jwt_secret() -> str:
    return os.getenv("JWT_SECRET", "super-secret-diary-key-you-should-change")


# ── Reading ─────────────────────────────────────────────────────────────────

def current() -> ServerSettings:
    """The environment, read now, overlaid by what is saved."""
    environment, saved = _environment(), _saved
    in_force = _DEFAULTS | environment | saved.settings
    keys = _keys_in_use(in_force, environment, saved)
    return ServerSettings(
        **in_force, **{name: value for name, (value, _) in keys.items()},
        cloud_timeout_s=_number("OPENAI_TIMEOUT", float, _is_timeout) or 90.0,
        local_timeout_s=_number("LOCAL_LLM_TIMEOUT", float, _is_timeout) or 180.0,
    )


def key_for(name: str, address: str | None) -> str | None:
    """The key that would be used if this were the address it is for: one that was entered for this host, or None.

    An address of None is the default one, as in the settings.
    """
    environment, saved = _environment(), _saved
    in_force = _DEFAULTS | environment | saved.settings | {_ADDRESS_OF[name]: address}
    return _keys_in_use(in_force, environment, saved)[name][0]


def has_chosen_local_address() -> bool:
    """Whether someone chose the local address. The built-in one is no choice unless it is saved: the compose files pass it too."""
    address = _environment().get("local_base_url", BUILT_IN_LOCAL_ADDRESS)
    return "local_base_url" in _saved.settings or (usable_address(address) and address != BUILT_IN_LOCAL_ADDRESS)


def has_chosen_local_model() -> bool:
    """The same for the local model."""
    return "local_model" in _saved.settings or _environment().get("local_model", BUILT_IN_LOCAL_MODEL) != BUILT_IN_LOCAL_MODEL


def public_view() -> dict:
    """What an endpoint may return: no keys, only whether there is one for the address in force and where it comes from.

    The source of the embedder's key is "cloud" when its own address is sent the cloud provider's key. When the cloud
    provider does the embedding, only a key of the embedder's own is reported.
    """
    environment, saved = _environment(), _saved
    in_force = _DEFAULTS | environment | saved.settings
    key_sources = {name: source for name, (_, source) in _keys_in_use(in_force, environment, saved).items()}
    if key_sources["embedding_api_key"] == "cloud" and not in_force["embedding_base_url"]:
        key_sources["embedding_api_key"] = "none"
    readable = {name: secret for name, secret in saved.secrets.items() if secret.value is not None}
    return {
        "settings": {key: plain_address(in_force[key]) if key in _ADDRESSES else in_force[key] for key in PUBLIC_KEYS},
        "secrets": {name: source != "none" for name, source in key_sources.items()},
        "unreadable": [name for name in SECRET_NAMES if name in saved.secrets and name not in readable],
        "other_host": [name for name in SECRET_NAMES if name in readable and readable[name].host != _host_for(name, in_force)],
        "sources": {
            key: "saved" if key in saved.settings else "environment" if key in environment else "default"
            for key in PUBLIC_KEYS
        } | key_sources,
        # What removing a saved value goes back to, also while that value covers it.
        "environment": [key for key in PUBLIC_KEYS if key in environment]
                       + [name for name in SECRET_NAMES if environment_key(name)],
    }


def load(db: Session) -> ServerSettings:
    """Read what is saved into memory."""
    global _saved
    with _changing:
        _saved = _read(db)
        return current()


def reset() -> None:
    """Forget what was loaded, for tests: back to the environment only."""
    global _saved
    _saved = _Saved({}, {})
    _reported.clear()


def _read(db: Session) -> _Saved:
    return _Saved(_read_settings(db), {
        name: _SavedSecret(host, _decrypt(ciphertext))
        for name, ciphertext, host in db.query(models.ServerSecret.name, models.ServerSecret.ciphertext, models.ServerSecret.host)
        if name in SECRET_NAMES
    })


def _read_settings(db: Session) -> dict:
    return {key: value for key, value in db.query(models.ServerSetting.key, models.ServerSetting.value) if key in PUBLIC_KEYS}


# ── The environment file ────────────────────────────────────────────────────

def _variable(name: str) -> str:
    return (os.getenv(name) or "").strip()


def environment_key(name: str) -> str:
    """The environment file's key, or an empty text. A key left as it is in the example files is none, which is said once."""
    variable = _SECRET_VARIABLES[name]
    key = _variable(variable)
    if key not in _EXAMPLE_KEYS:
        return key
    if variable not in _reported:
        _reported.add(variable)
        print(f"[settings] {variable} in the environment file is still the example, so it counts as not set.")
    return ""


def _number(name: str, kind: type, is_usable):
    """The variable as a number, or None if it is not set or cannot be used, which is said once."""
    value = _variable(name)
    if not value:
        return None
    try:
        number = kind(value)
        if is_usable(number):
            return number
    except ValueError:
        pass
    if name not in _reported:
        _reported.add(name)
        print(f"[settings] {name} in the environment file is not a usable number, so it counts as not set.")
    return None


def _is_timeout(value: float) -> bool:
    return 0 < value < math.inf


def _is_price(value: float) -> bool:
    return 0 <= value <= 10000


def _environment() -> dict:
    """The settings that the environment file gives a value. A blank variable gives none."""
    found = {}
    for key, name in _VARIABLES.items():
        value = _variable(name)
        if not value:
            continue
        if key in _ADDRESSES:
            found[key] = value.rstrip("/")
        elif key in _SWITCHES:
            found[key] = value.lower() in ("1", "true", "yes", "on")
        elif key == "embedding_dims":
            found[key] = _number(name, int, lambda dims: dims > 0)
        elif key in _PRICES:
            found[key] = _number(name, float, _is_price)
        else:
            found[key] = value
    if os.getenv("LOCAL_LLM_FALLBACK") is not None:
        found.setdefault("local_fallback", False)  # left blank, it has always kept text off the cloud
    return {key: value for key, value in found.items() if value is not None}


# ── Which host a key belongs to ─────────────────────────────────────────────

def address_host(address: str | None) -> str:
    """The host an address reaches, in lower case and always with its scheme and port. No address is OpenAI."""
    parts = split_address(address or "https://api.openai.com/v1")
    if parts is None:
        return address.lower()  # an unusable address from the environment file is at least the same as itself
    return f"{parts.scheme}://{parts.hostname}:{parts.port or (443 if parts.scheme == 'https' else 80)}"


def _host_for(name: str, settings: dict) -> str:
    """The host this key is sent to with these settings."""
    if name == "local_api_key":
        return address_host(settings["local_base_url"])
    if name == "embedding_api_key" and settings["embedding_base_url"]:
        return address_host(settings["embedding_base_url"])
    return address_host(settings["cloud_base_url"])


def _own_key(name: str, in_force: dict, environment: dict, saved: _Saved) -> tuple[str | None, str]:
    """The saved key or else the environment's, each only if the host in force is the one it was entered for.
    With it, where it comes from: "saved", "environment" or "none"."""
    host = _host_for(name, in_force)
    secret = saved.secrets.get(name)
    if secret and secret.value and secret.host == host:
        return secret.value, "saved"
    variable = environment_key(name)
    if variable and _host_for(name, _DEFAULTS | environment) == host:
        return variable, "environment"
    return None, "none"


def _keys_in_use(in_force: dict, environment: dict, saved: _Saved) -> dict[str, tuple[str | None, str]]:
    """Every key as it is sent, with its source. The embedder without a key of its own can be sent the cloud's ("cloud")."""
    keys = {name: _own_key(name, in_force, environment, saved) for name in SECRET_NAMES}
    if keys["embedding_api_key"][1] == "none":
        host = _host_for("embedding_api_key", in_force)
        cloud_key = None
        if host == _host_for("cloud_api_key", in_force):
            cloud_key = keys["cloud_api_key"][0]
        if not cloud_key and environment.get("embedding_base_url") and host == address_host(environment["embedding_base_url"]):
            cloud_key = environment_key("cloud_api_key")  # the environment file pairs its embedder with its cloud key
        if cloud_key:
            keys["embedding_api_key"] = cloud_key, "cloud"
    return keys


# ── Changing ────────────────────────────────────────────────────────────────

class AddressChanged(Exception):
    """A key was typed for another address than the one it would now be sent to."""

    def __init__(self):
        super().__init__("The address was changed somewhere else. Load the page again and enter the key again.")


def update(db: Session, *, set_: dict, unset: list[str], secrets: dict[str, str | None], user_id: str,
           secret_addresses: dict[str, str | None] | None = None) -> ServerSettings:
    """Save, remove and commit, then use the result. Raises ValueError, with nothing changed, if any value cannot be used.

    `secret_addresses` holds the address each new key was typed for, None for the default one. Raises AddressChanged,
    with nothing changed, if a key would now belong to another host.
    """
    global _saved
    seen = secret_addresses or {}
    for key in [*set_, *unset]:
        if key not in PUBLIC_KEYS:
            raise ValueError(f"Unknown setting: {key}")
    for name in [*secrets, *seen]:
        if name not in SECRET_NAMES:
            raise ValueError(f"Unknown secret: {name}")
    set_ = {key: _checked(key, value) for key, value in set_.items()}
    secrets = {name: None if value is None else _checked_secret(name, value) for name, value in secrets.items()}

    now = datetime.utcnow()
    with _changing:
        to_save = {key: value for key, value in (_read_settings(db) | set_).items() if key not in unset}
        typed_for = {name: seen[name] for name in seen if secrets.get(name) is not None}
        _check_typed_for(typed_for, _DEFAULTS | _environment() | to_save)

        for key, value in set_.items():
            db.merge(models.ServerSetting(key=key, value=value, updated_at=now, updated_by=user_id))
        db.flush()
        db.query(models.ServerSetting).filter(models.ServerSetting.key.in_(unset)).delete()

        in_force = _DEFAULTS | _environment() | _read_settings(db)
        removed = [name for name, value in secrets.items() if value is None]
        db.query(models.ServerSecret).filter(models.ServerSecret.name.in_(removed)).delete()
        for name, value in secrets.items():
            if value is not None:
                db.merge(models.ServerSecret(name=name, ciphertext=_encrypt(value), host=_host_for(name, in_force), updated_at=now))
        db.flush()
        saved = _read(db)  # before the commit, so that nothing can fail between it and the use of the result
        db.commit()
        _saved = saved
        return current()


def forget_keys(db: Session) -> None:
    """Remove every saved key and commit, with whatever else the caller has changed. For when nobody is left who may use them."""
    global _saved
    with _changing:
        db.query(models.ServerSecret).delete()
        db.flush()
        saved = _read(db)
        db.commit()
        _saved = saved


def _check_typed_for(addresses: dict[str, str | None], in_force: dict) -> None:
    for name, address in addresses.items():
        setting = _ADDRESS_OF[name]
        if _host_for(name, in_force | {setting: address or _DEFAULTS[setting]}) != _host_for(name, in_force):
            raise AddressChanged


def _checked(key: str, value):
    if key in _ADDRESSES:
        return _checked_address(key, value)
    if key in _MODELS:
        name = value.strip() if isinstance(value, str) else ""
        if not 1 <= len(name) <= 200:
            raise ValueError(f"{_LABELS[key]} must have 1 to 200 characters.")
        return name
    if key in _SWITCHES:
        if not isinstance(value, bool):
            raise ValueError(f"{_LABELS[key]} must be on or off.")
        return value
    if key in _PRICES:
        if type(value) not in (int, float) or not _is_price(value):
            raise ValueError(f"{_LABELS[key]} must be a number from 0 to 10000.")
        return value
    if type(value) is not int or not 1 <= value <= 8192:  # embedding_dims
        raise ValueError(f"{_LABELS[key]} must be a whole number from 1 to 8192.")
    return value


def _checked_address(key: str, value) -> str:
    address = value.strip().rstrip("/") if isinstance(value, str) else ""
    if not usable_address(address):
        raise ValueError(f"{_LABELS[key]} must start with http:// or https:// and name a server.")
    if "@" in address or "?" in address or "#" in address:  # everyone who is signed in can see an address
        raise ValueError(f"{_LABELS[key]} must not contain a password or a key. Enter the key in its own field.")
    return address


def _checked_secret(name: str, value) -> str:
    secret = value.strip() if isinstance(value, str) else ""
    # A line break inside a key would make the HTTP library quote the key in its error.
    if not 1 <= len(secret) <= 500 or not secret.isascii() or not secret.isprintable():
        raise ValueError(f"{_LABELS[name]} must be 1 to 500 characters on one line.")
    return secret


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(jwt_secret().encode()).digest()))


def _encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def _decrypt(ciphertext: str) -> str | None:
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken:  # JWT_SECRET has changed since
        return None
