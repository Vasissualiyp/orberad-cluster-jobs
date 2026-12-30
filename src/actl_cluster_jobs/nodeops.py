"""The node ops: what another machine of the owner asks the collector (`remote.py` sends them)."""

from __future__ import annotations

from typing import Any

from agentctl_core.hosts import protocol
from agentctl_core.kernel.errors import Refused

from . import runtime
from .collector import Collector


def _collector() -> Collector:
    found = runtime.collector()
    if found is None:
        raise Refused("unsupported", "this machine collects no cluster jobs")
    return found


def _clusters(payload: dict) -> list[str] | None:
    found = payload.get("clusters")
    if found is None:
        return None
    if not isinstance(found, list) or not all(isinstance(name, str) for name in found):
        raise Refused("bad_request", "clusters must be a list of names")
    return found[:64]


def _owner(payload: dict) -> Any:
    actor = protocol.actor_from(payload)
    if actor.role != "owner":
        raise Refused("viewer", "a viewer can only look")
    return actor


def view(payload: dict) -> dict:
    return _collector().view(_clusters(payload), force=bool(payload.get("force")))


def job(payload: dict) -> dict:
    key = payload.get("key")
    if not isinstance(key, str) or len(key) > 200:
        raise Refused("bad_request", "key must be <cluster>/<id>")
    return {"job": _collector().job(key, fill=bool(payload.get("fill", True)))}


def refresh(payload: dict) -> dict:
    # this process ends with the answer, so the poll runs before it
    return _collector().refresh(_clusters(payload), wait=True)


def register(payload: dict) -> dict:
    actor = _owner(payload)
    req = payload.get("req")
    if not isinstance(req, dict):
        raise Refused("bad_request", "req must be a table")
    how = payload.get("how") if payload.get("how") in ("cli", "mcp", "runner") else "cli"
    _collector()
    return runtime.register(req, caller_agent=actor.agent, human=actor.human, how=how)


def gc(payload: dict) -> dict:
    if not _owner(payload).human:
        raise Refused("human_only", "gc is for the owner")
    return {"removed": _collector().registry.gc()}
