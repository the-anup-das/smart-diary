import os
import sys
import tempfile

# Make `import models`, `import database` and `from routers import calm` resolve exactly as they do
# when the app runs with the backend folder as the working directory.
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)
os.chdir(BACKEND_DIR)  # database.py loads ../.env relative to the working directory
os.environ.setdefault("MEM0_TELEMETRY", "false")  # a test may import mem0 before memory_service, which turns this off
_mem0_dir = tempfile.TemporaryDirectory(prefix="mem0-tests-", ignore_cleanup_errors=True)
os.environ["MEM0_DIR"] = _mem0_dir.name  # mem0's own files, which are otherwise in the home folder of whoever runs the tests

import httpx  # noqa: E402
import pytest  # noqa: E402

import memory_service  # noqa: E402
import server_settings  # noqa: E402


@pytest.fixture(autouse=True)
def nothing_saved_in_server_settings():
    """The settings snapshot lives as long as the process, so every test starts from the environment only."""
    server_settings.reset()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """A client that a test forgot to replace must not send anything, not even a made-up key to a real provider."""
    def refuse(transport, request):
        raise httpx.ConnectError("no network in tests", request=request)

    async def refuse_async(transport, request):
        refuse(transport, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse_async)


@pytest.fixture(autouse=True)
def no_memory_store(monkeypatch):
    """Deleting an account goes straight to Qdrant. A test that needs a store brings its own."""
    def refuse(**options):
        raise ConnectionError("no store in tests")

    monkeypatch.setattr(memory_service, "QdrantClient", refuse)
