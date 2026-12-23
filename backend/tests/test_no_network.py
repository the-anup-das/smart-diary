"""No test can reach another machine, whichever library it uses. These try addresses that are reserved for documentation."""
import os
import socket
import subprocess
import sys
import threading

import httpx
import pytest
import requests

OUTSIDE = "192.0.2.1"


def test_http_clients_are_refused():
    for send in (httpx.get, requests.get, requests.Session().post):
        with pytest.raises((httpx.ConnectError, requests.ConnectionError), match="no network in tests"):
            send(f"http://{OUTSIDE}/")


@pytest.mark.parametrize("address", [(OUTSIDE, 80), ("example.com", 443), ("2001:db8::1", 80, 0, 0)])
def test_raw_connections_are_refused(address):
    family = socket.AF_INET6 if len(address) == 4 else socket.AF_INET
    for method in ("connect", "connect_ex"):
        with socket.socket(family) as connection, pytest.raises(ConnectionError, match="no network in tests"):
            getattr(connection, method)(address)
    if family == socket.AF_INET and address[0] == OUTSIDE:
        with pytest.raises(ConnectionError, match="no network in tests"):
            socket.create_connection(address, timeout=1)


@pytest.mark.parametrize("name", ["127.0.0.1", "localhost"])
def test_this_machine_can_be_reached(name):
    with socket.create_server(("127.0.0.1", 0)) as server:
        threading.Thread(target=server.accept, daemon=True).start()
        with socket.socket() as connection:
            connection.connect((name, server.getsockname()[1]))


def test_a_subprocess_sends_no_statistics_and_no_traces():
    code = ("import langsmith.utils; from mem0.memory import telemetry; "
            "print(telemetry.MEM0_TELEMETRY, langsmith.utils.tracing_is_enabled())")
    result = subprocess.run([sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True, timeout=120)
    assert result.stdout.strip() == "False False", result.stderr
    assert os.environ["MEM0_TELEMETRY"] == "false"
