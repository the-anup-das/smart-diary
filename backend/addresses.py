"""What counts as an address that requests can be sent to, and what of it may be shown. Without other imports from the app, because the pipeline's scripts need it too."""
import ipaddress
import re
from urllib.parse import SplitResult, urlsplit, urlunsplit

import httpx

UNREADABLE = "an unusable address"
_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")  # many people reach their own machines through it
_PRIVATE_NAME = re.compile(
    r"(?!0x|\d+$)[\w-]+"  # one label, such as a container's name; a number would be an IP address in another spelling
    r"|.+\.(local|lan|internal|home\.arpa)")


def is_private_host(host: str) -> bool:
    """Whether a host, with or without a port, is this machine or on its own network."""
    host = host.lower()
    bracketed = re.fullmatch(r"\[(.+)\](:\d+)?", host)
    if bracketed:
        host = bracketed[1]
    elif host.count(":") == 1:
        host = host.partition(":")[0]
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return bool(_PRIVATE_NAME.fullmatch(host.rstrip(".")))
    return address.is_loopback or address.is_private or address.is_link_local or address in _TAILSCALE


def split_address(address: str) -> SplitResult | None:
    """The parts of an address, or None if it names no host or has a port that is not a number."""
    try:
        parts = urlsplit(address)
        parts.port  # raises ValueError if it cannot be used
    except ValueError:
        return None
    return parts if parts.hostname else None


def usable_address(address) -> bool:
    """The one answer to whether an address can be used, for saving one, for choosing a route and for sending to it."""
    if not isinstance(address, str) or not address.isprintable() or re.search(r"[\s\\]", address) or split_address(address) is None:
        return False
    try:
        parsed = httpx.URL(address)  # stricter than split_address(), for example about a host name with both ü and _
        return parsed.scheme in ("http", "https") and bool(parsed.host)
    except (httpx.InvalidURL, ValueError):  # ValueError: a host that starts with xn-- and stands for no name
        return False


def plain_address(address: str | None) -> str | None:
    """An address as everyone may see it: without a login, query or fragment, which can hold a password or a key.

    A / ? or # in the password that is not escaped cuts the address off inside the login. Then nothing of it is shown.
    """
    if not address:
        return address
    parts = split_address(address)
    if parts is None:
        return re.split(r"[?#]", address.rpartition("@")[2])[0]
    if "@" in parts.path or ("@" in parts.query + parts.fragment and "@" not in parts.netloc):
        return UNREADABLE
    return urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))
