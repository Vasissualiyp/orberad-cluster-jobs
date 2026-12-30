"""Checking a registration request, and the rule that matches a job to a pending one."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from agentctl_core.kernel.errors import Refused

from . import norm
from .settings import Cluster, Config, cluster_named

TOKEN_RE = re.compile(r"aj-[0-9a-f]{6}")
ID_RE = {
    "slurm": re.compile(r"[0-9]{1,12}(_[0-9]{1,7})?"),
    "pbs": re.compile(r"[0-9]{1,12}(\[[0-9]{0,7}\])?"),
}
SCRIPT_RE = re.compile(r"[A-Za-z0-9._+-]{1,200}")
BIND_WINDOW_S = 30 * 60
REPLAY_S = 7 * 86400
PID_MAX = 99_999_999  # what `commands` lets `ps` be asked about


def process_id(host: str, pid: int) -> str:
    """The job id of a process: a pid alone repeats across nodes."""
    return f"{host}-{pid}"


def _bad(text: str) -> Refused:
    return Refused("bad_request", text)


def _text(req: Mapping, key: str, limit: int) -> str | None:
    value = req.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise _bad(f"{key} must be text")
    if len(value) > limit:
        raise _bad(f"{key} is longer than {limit} characters")
    return value


def _line(req: Mapping, key: str, limit: int) -> str | None:
    return norm.clean(_text(req, key, limit), limit)


def _job_id(req: Mapping, cluster: Cluster) -> str | None:
    text = _text(req, "id", 100)
    if text is None:
        return None
    if cluster.scheduler == "pbs":
        text = text.split(".", 1)[0]  # the server suffix
    if not ID_RE[cluster.scheduler].fullmatch(text):
        raise _bad(f"not a {cluster.scheduler} job id: {text[:40]!r}")
    return text


def _workdir(req: Mapping) -> str | None:
    text = _text(req, "workdir", 400)
    if text is None:
        return None
    if not text.startswith("/") or not text.isprintable():
        raise _bad("workdir must be an absolute path without control characters")
    return text.rstrip("/") or "/"


def _process(req: Mapping, cluster: Cluster, tz: str) -> dict:
    host = _text(req, "host", 64)
    if host not in cluster.nodes:
        raise _bad(f"host must be one of {', '.join(cluster.nodes)}")
    try:
        pid = int(str(req.get("pid")))
    except ValueError:
        pid = 0
    if not 1 <= pid <= PID_MAX:
        raise _bad("pid must be a process id")
    started = req.get("started")
    if started not in (None, ""):
        started = _started(str(started).strip(), tz)
    return {"host": host, "pid": pid, "started": started or None, "id": process_id(host, pid)}


def _started(text: str, tz: str) -> str:
    if re.fullmatch(r"[0-9]{1,11}(\.[0-9]+)?", text):
        stamp = norm.iso(float(text), tz)
    else:
        stamp = norm.iso(" ".join(text.split()), tz)
    if stamp is None:
        raise _bad("started must be ISO 8601, epoch seconds or the output of ps -o lstart=")
    return stamp


def _at(req: Mapping, now: float) -> float:
    """When the request was made: earlier than now only for one that waited in the queue."""
    at = req.get("at")
    if isinstance(at, int | float) and now - REPLAY_S <= at <= now:
        return float(at)
    return now


def validate(
    req: Mapping[str, Any], cfg: Config, *, interactive: bool, now: float | None = None
) -> dict:
    name = _text(req, "cluster", 64)
    cluster = cluster_named(cfg, name) if name else None
    if cluster is None:
        known = ", ".join(c.name for c in cfg.clusters) or "none"
        raise _bad(f"unknown cluster {str(name)[:40]!r} (configured: {known})")
    note = req.get("note")
    if note == "-" and not interactive:
        raise _bad("note '-' (read stdin) works only at an interactive command line")
    script = _text(req, "script", 200)
    if script is not None and not SCRIPT_RE.fullmatch(script):
        raise _bad("script must be a file name without a directory")
    token = req.get("token")
    out = {
        "cluster": cluster.name,
        "id": None,
        "note": _line(req, "note", 300),
        "name": _line(req, "name", 120),
        "workdir": _workdir(req),
        "script": script,
        "host": None,
        "pid": None,
        "started": None,
        "cmd": _line(req, "cmd", 300),
        "notify": bool(req.get("notify")),
        "track": bool(req.get("track")),
        "project": _line(req, "project", 80),
        "token": token if isinstance(token, str) and TOKEN_RE.fullmatch(token) else None,
        "at": _at(req, now) if now is not None else None,
    }
    if cluster.scheduler == "processes":
        out.update(_process(req, cluster, cluster.timezone or cfg.timezone))
        return out
    out["id"] = _job_id(req, cluster)
    if out["id"] is None and not (out["workdir"] and (out["name"] or script)):
        raise _bad("give --id, or --workdir with --name or --script for a job not yet submitted")
    return out


def pending_matches(entry: Mapping, job: Mapping) -> bool:
    """Same directory and name, submitted within half an hour after the registration."""
    workdir = entry.get("workdir")
    dirs = {(job.get(key) or "").rstrip("/") for key in ("workdir", "local_workdir")}
    if not workdir or workdir not in dirs:
        return False
    name = job.get("name")
    if not name or name not in (entry.get("name"), entry.get("script")):
        return False
    submit, at = norm.epoch(job.get("submit")), norm.epoch(entry.get("at"))
    return submit is not None and at is not None and 0 <= submit - at <= BIND_WINDOW_S
