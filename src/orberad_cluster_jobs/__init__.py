"""Cluster jobs: your batch jobs on all clusters, with the agent that submitted each."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from orberad.kernel.contrib import (
    AssetBundle,
    CliCommand,
    NotifyKind,
    PanelType,
    Policy,
    RateCategory,
    RefResolver,
    Route,
    SettingsSchema,
    SseEvent,
    TimelineKind,
    Worker,
)
from orberad.kernel.lazy import lazy

from . import state
from .settings_schema import SCHEMA

_API = "/api/x/cluster-jobs"
_VIEWER = Policy(role="viewer")
_OWNER = Policy(role="owner")
_REFRESH = Policy(
    role="owner",
    human=True,
    rate="cluster-jobs-refresh",
    own_rate=True,
    audit="cluster-jobs.refresh",
)
_ROUTES = (
    ("GET", "/jobs", "jobs", _VIEWER),
    ("GET", "/jobs/{cluster}/{id}", "job", _OWNER),
    ("POST", "/refresh", "refresh", _REFRESH),
    ("GET", "/agent/{ref}", "agent", _OWNER),
    ("GET", "/meta", "meta", _VIEWER),
)
_TEXT = {"type": "string"}
_TIMELINE_FIELDS = {
    "type": "object",
    "properties": {"key": _TEXT, "event": _TEXT, "state": _TEXT, "agent": _TEXT},
}


def _on_agent_changed(event: Any) -> None:
    from . import runtime

    runtime.on_agent_changed(event)


_FILTER_KEYS = ("cluster", "account", "queue", "agent", "project", "q", "id", "state", "g")


def _panel_state(found: dict) -> dict:
    """What a Jobs tile of a workspace keeps: its filter."""
    asked = found.get("filter") or {}
    if not isinstance(asked, dict):
        raise ValueError("filter must be a table")
    return {
        "filter": {
            key: asked[key][:200]
            for key in _FILTER_KEYS
            if isinstance(asked.get(key), str) and asked[key]
        }
    }


class ClusterJobs:
    id = "cluster-jobs"
    owner = "cluster-jobs"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ("ssh-gateways",)

    def register(self, api: Any) -> None:
        """Declarations only: also every command and the trial boot of an install run this."""
        state.attach(api)
        add = api.points.contribute
        add("core.settings", SettingsSchema(self.id, "server", SCHEMA))
        for method, path, name, policy in _ROUTES:
            handler = lazy(f"orberad_cluster_jobs.web:{name}")
            add("core.routes", Route(method, _API + path, handler, policy))
        add("core.rate_limits", RateCategory("cluster-jobs-refresh", 6))
        add(
            "core.cli",
            CliCommand(
                self.id,
                "cluster jobs: list, show, register, wait",
                "orberad_cluster_jobs.cli:Command",
            ),
        )
        for name, when, every in (("watch", "watched", 30), ("notify", "always", 60)):
            run = lazy(f"orberad_cluster_jobs.workers:{name}_pass")
            add("core.workers", Worker(f"cluster-jobs.{name}", run, every=every, when=when))
        add("core.sse_events", SseEvent("cluster-jobs.changed", role="viewer"))
        add("core.sse_events", SseEvent("cluster-jobs.transition", role="viewer"))
        static = str(Path(__file__).parent / "static")
        add(
            "core.assets",
            AssetBundle(
                self.id, static, entries=("register.js",), css=("jobs.css", "jobscards.css")
            ),
        )
        add("core.panel_types", PanelType("cluster-jobs.jobs", _panel_state))
        add("core.refs", RefResolver("job", lazy("orberad_cluster_jobs.refs:resolve")))
        add("core.notify_kinds", NotifyKind("cluster-jobs.job", "Cluster job ended", default=False))
        add("core.timeline_kinds", TimelineKind("x.cluster-jobs.job", _TIMELINE_FIELDS, glyph="J"))
        api.services.provide("cluster-jobs.jobs", _Lazy(), version="1.0")
        api.bus.subscribe("agent.changed", _on_agent_changed, name="cluster-jobs.states")
        api.on_ready(state.bind)


class _Lazy:
    """The service object: the real one is imported at the first call."""

    version = "1.0"

    def __getattr__(self, name: str) -> Any:
        from .service import JOBS

        return getattr(JOBS, name)


contributor = ClusterJobs()
