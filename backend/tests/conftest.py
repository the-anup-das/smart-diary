import os
import socket
import sys
import tempfile

# Make `import models`, `import database` and `from routers import calm` resolve exactly as they do
# when the app runs with the backend folder as the working directory.
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)
os.chdir(BACKEND_DIR)  # database.py loads ../.env relative to the working directory
for switch in ("MEM0_TELEMETRY", "LANGSMITH_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
    os.environ[switch] = "false"  # usage statistics and traces, also in the processes that tests start
_mem0_dir = tempfile.TemporaryDirectory(prefix="mem0-tests-", ignore_cleanup_errors=True)
os.environ["MEM0_DIR"] = _mem0_dir.name  # mem0's own files, which are otherwise in the home folder of whoever runs the tests

import httpx  # noqa: E402
import pytest  # noqa: E402
import requests  # noqa: E402

import memory_service  # noqa: E402
import server_settings  # noqa: E402


@pytest.fixture(autouse=True)
def nothing_saved_in_server_settings():
    """The settings snapshot lives as long as the process, so every test starts from the environment only."""
    server_settings.reset()
    memory_service._sizes.clear()
    memory_service.reset_clients()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """A client that a test forgot to replace must not send anything, not even a made-up key to a real provider."""
    def refuse(transport, request):
        raise httpx.ConnectError("no network in tests", request=request)

    async def refuse_async(transport, request):
        refuse(transport, request)

    def refuse_requests(adapter, request, **options):
        raise requests.ConnectionError("no network in tests", request=request)

    def only_here(connect):
        def checked(connection, address):
            if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
                raise ConnectionError("no network in tests")
            return connect(connection, address)
        return checked

    for method in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, method, only_here(getattr(socket.socket, method)))
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", refuse_requests)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse_async)


@pytest.fixture(autouse=True)
def no_memory_store(monkeypatch):
    """Deleting an account goes straight to Qdrant. A test that needs a store brings its own."""
    class NoStore(memory_service.QdrantClient):
        def __init__(self, **options):
            pass

        def __getattribute__(self, name):
            raise ConnectionError("no store in tests")

    monkeypatch.setattr(memory_service, "QdrantClient", NoStore)
