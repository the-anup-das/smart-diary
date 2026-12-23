"""Which hosts receive what: the list behind "What leaves your network" in Settings.

People decide from this list what they write. It therefore goes by where a request is sent, not by whether it succeeds,
and asks the code that sends it whether anything is sent at all.
"""
import ipaddress
import os
import re

import langsmith.run_trees
import langsmith.utils

import database
import memory_service  # before mem0: it turns the usage statistics off unless they were chosen
import server_settings
from addresses import UNREADABLE
from llm_router import cloud_route, refusal, resolve_route, shown_host
from mem0.memory import telemetry

_REFLECTION = "Reflections, chat, reviews and decisions"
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


def egress_report(preferences: dict, stt_base_url: str | None) -> dict:
    """Every host that this person's text, voice or account data is sent to, and whether it is on another network."""
    route, cloud = resolve_route(preferences), cloud_route()
    embedder_address, _ = server_settings.current().embedder_endpoint()

    flows = []
    if not refusal(route):
        flows.append(_flow("reflection", _REFLECTION, route.host))
    elif route.provider == "local":  # the page takes a missing line to mean that there is no cloud model
        flows.append({"id": "reflection", "label": _REFLECTION, "host": UNREADABLE, "leaves": False, "note": None})
    if route.fallback_to_cloud and not refusal(cloud):
        flows.append(_flow("fallback", _REFLECTION, cloud.host, "Only when your own model fails."))
    if not memory_service.not_sent(preferences):
        flows.append(_flow("memory_facts", "Building long-term memory", route.host))
    if not memory_service.not_sent(preferences, searching=True):
        flows.append(_flow("memory_embeddings", "Indexing long-term memory", shown_host(embedder_address)))
    if stt_base_url:
        flows.append(_flow("voice", "Voice recordings", shown_host(stt_base_url)))
    flows += _other_flows()
    return {"all_local": not any(flow["leaves"] for flow in flows), "flows": flows}


def _other_flows() -> list[dict]:
    """What only leaves when the environment file says so."""
    flows = []
    if telemetry.MEM0_TELEMETRY and not memory_service.is_off():
        flows.append(_flow("memory_usage_data", "Usage statistics of the memory library (mem0)", shown_host(telemetry.HOST),
                           "Turn it off with MEM0_TELEMETRY=false."))
    if langsmith.utils.tracing_is_enabled():  # LangGraph, which runs the decision analysis, then sends what it was given
        for number, host in enumerate(_trace_hosts(), 1):
            flows.append(_flow("decision_traces" if number == 1 else f"decision_traces_{number}", "Traces of your decisions (LangSmith)", host,
                               "Turn it off with LANGSMITH_TRACING_V2=false."))
    if os.getenv("SMTP_HOST"):
        flows.append(_flow("password_reset_mail", "Password reset emails", os.environ["SMTP_HOST"],
                           "Your email address and a reset link, only when a reset is requested."))
    # The stores normally run beside the app, so they are only worth a line when they do not.
    stores = [_flow("diary_storage", "Storing your diary and account", database.engine.url.host or "localhost")]
    if not memory_service.is_off():
        stores.insert(0, _flow("memory_storage", "Storing long-term memory", os.getenv("QDRANT_HOST", "qdrant").strip()))
    return flows + [flow for flow in stores if flow["leaves"]]


def _trace_hosts() -> list[str]:
    """LANGSMITH_RUNS_ENDPOINTS can name several addresses, which then replace the usual one. With settings that contradict each
    other LangSmith sends nothing; the list may name a host then."""
    try:
        addresses = [replica["api_url"] for replica in langsmith.run_trees._get_write_replicas_from_env()]
    except langsmith.utils.LangSmithUserError:
        addresses = []
    return list(dict.fromkeys(shown_host(address) for address in addresses or [langsmith.utils.get_api_url(None)]))


def _flow(id_: str, label: str, host: str, note: str | None = None) -> dict:
    return {"id": id_, "label": label, "host": host, "leaves": not is_private_host(host), "note": note}
