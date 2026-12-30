"""The routes. Reading only, but for the refresh button."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.web.http import HttpError, Request

from . import runtime, state, view
from .service import JOBS
from .settings import example_toml


def _viewer(req: Request) -> bool:
    return req.actor.role == "viewer"


def _clusters(text: str | None) -> list[str] | None:
    names = [name for name in (text or "").split(",") if name]
    return names[:64] or None


def _served() -> None:
    """A route is answered by the web server: from here on new views have somebody to tell."""
    state.now.serving = True


def jobs(req: Request) -> dict:
    _served()
    # the badges and chips ask too, with `background`: only a page that is looked at counts
    if not req.arg("background"):
        runtime.mark_page_read()
    found = JOBS.view(clusters=_clusters(req.arg("clusters")), viewer=_viewer(req))
    return view.unchanged(found, req.arg("since")) or found


def job(req: Request) -> dict:
    key = f"{req.params['cluster']}/{req.params['id']}"
    try:
        found = JOBS.job(key, fill=True)
    except Refused as exc:
        if exc.code != "host_down":
            raise
        raise HttpError(502, "collector_unreachable", str(exc)) from exc
    if found is None:
        raise NotFound(f"no job {key}")
    return found


def refresh(req: Request) -> dict:
    body: Any = req.json or {}
    names = body.get("clusters")
    good = names is None or (
        isinstance(names, list) and len(names) <= 64 and all(isinstance(n, str) for n in names)
    )
    if not good:
        raise HttpError(400, "bad_request", "clusters must be a list of names or null")
    _served()
    return JOBS.refresh(names)


def agent(req: Request) -> dict:
    ref = req.params["ref"]
    found = JOBS.view()["jobs"]
    return {
        "ref": ref,
        "submitted": [j for j in found if (j.get("agent") or {}).get("ref") == ref],
        "tracked": [j for j in found if j.get("tracked_by") == ref],
    }


def meta(req: Request) -> dict:
    cfg = runtime.config()
    rows = JOBS.view()["clusters"] if JOBS.configured() else []
    return {
        "v": 1,
        "configured": JOBS.configured(),
        "notify_owner": cfg.notify_owner,
        "collector": cfg.collector,
        "clusters": [
            {"name": r["cluster"], "label": r["label"], "colour": r["colour"]} for r in rows
        ],
        "example": example_toml(),
    }
