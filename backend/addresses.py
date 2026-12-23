"""What counts as an address that requests can be sent to. Without other imports from the app, because the pipeline's scripts need it too."""
import re
from urllib.parse import SplitResult, urlsplit

import httpx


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
    except httpx.InvalidURL:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.host)
