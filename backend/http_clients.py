"""The HTTP client for everything that sends diary text or a recording.

Settings names the host that was set. A server can answer with the address of another one, and the OpenAI library then
sends the same text there. With this client that is an error, like a server that cannot be reached.
"""
from typing import Callable

import httpx
from openai import DefaultHttpxClient


class LeftTheHost(Exception):
    """A server sent a request on to another host. It is raised before anything goes there."""


def same_name(start: httpx.URL, target: httpx.URL) -> bool:
    """On the same name a server may move to https or another port, but not from https to http."""
    return target.host == start.host and (target.scheme == "https" or start.scheme != "https")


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

    return DefaultHttpxClient(event_hooks={"request": [stay]}, **options)


def _origin(url: httpx.URL) -> str:
    return f"{url.scheme}://{url.netloc.decode()}"  # without a login, path or query
