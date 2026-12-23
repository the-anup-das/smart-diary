"""The HTTP client for everything that sends diary text or a recording to a model.

Settings names the host that was set. A server can answer with the address of another one, and the OpenAI library then
sends the same text there. With this client that is an error, like a server that cannot be reached.
"""
from typing import Callable

import httpx
from openai import DefaultHttpxClient

from addresses import is_private_host


class LeftTheHost(Exception):
    """A server sent a request on to another host. It is raised before anything goes there."""


def same_name(start: httpx.URL, target: httpx.URL) -> bool:
    """On the same name a server may move to https or another port, but not from https to http."""
    return target.host == start.host and (target.scheme == "https" or start.scheme != "https")


def directly_at_home(host: str) -> dict:
    """Options for an httpx client that sends to this host. On the own network it goes there directly, whatever proxy the environment
    names: that would see the text, and the list in Settings says that it stays at home. Other hosts keep the proxy."""
    return {"mounts": dict.fromkeys(("http://", "https://", "all://"))} if is_private_host(host) else {}


def client_staying_at(address: str, may_follow: Callable[[httpx.URL, httpx.URL], bool] = same_name,
                      before_each: Callable[[], None] | None = None, **options) -> httpx.Client:
    """A client as the OpenAI library makes it, for requests to one address. `may_follow` decides about every redirect.

    `before_each` is called before anything is sent, also when the OpenAI library tries again by itself. It raises to stop that;
    an OpenAIError is not tried again.
    """
    start, reported = httpx.URL(address), set()

    def stay(request: httpx.Request) -> None:  # runs before each request, also before one that follows a redirect
        if may_follow(start, request.url):
            if before_each:
                before_each()
            return
        target = _origin(request.url)
        if target not in reported:
            reported.add(target)
            print(f"[ai] {_origin(start)} sent a request on to {target}. That is not followed. If the other address is right, set it instead.", flush=True)
        raise LeftTheHost

    return DefaultHttpxClient(event_hooks={"request": [stay]}, **directly_at_home(start.host), **options)


def _origin(url: httpx.URL) -> str:
    return f"{url.scheme}://{url.netloc.decode()}"  # without a login, path or query
