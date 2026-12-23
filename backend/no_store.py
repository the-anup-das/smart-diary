"""Keeps the API's answers out of the browser's HTTP cache, where they would outlive the session they were for."""
from starlette.datastructures import MutableHeaders
from starlette.responses import PlainTextResponse


class NoStoreMiddleware:
    """Works on the messages themselves, so a stream is passed on as it comes. Add it last: it is then the outermost."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        started = False

        async def send_no_store(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message.setdefault("headers", [])
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, send_no_store)
        except Exception:
            # Starlette's own answer to an unexpected error is written outside every middleware.
            if not started:
                await PlainTextResponse("Internal Server Error", status_code=500)(scope, receive, send_no_store)
            raise
