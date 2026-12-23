"""What counts as an address that requests can be sent to, and what of it may be shown. Without other imports from the app, because the pipeline's scripts need it too."""
import re
from urllib.parse import SplitResult, urlsplit, urlunsplit

import httpx

UNREADABLE = "an unusable address"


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
