"""The two poll workers of the web server. Each pass decides for itself whether to ask a cluster."""

from __future__ import annotations

import threading

from . import runtime, state
from .collector import Collector

PAGE_RECENT_S = 300


def watch_pass(stop: threading.Event) -> None:
    """While a browser is connected: every `watch_s` when the page was read lately, else every
    `idle_s`."""
    collector = runtime.collector()
    if collector is None:
        return
    state.now.serving = True
    cfg, age = runtime.config(), runtime.page_read_age_s()
    interval = cfg.watch_s if age is not None and age <= PAGE_RECENT_S else cfg.idle_s
    with runtime.in_worker():
        collector.view(max_age=interval)


def notify_pass(stop: threading.Event) -> None:
    """Also with no browser: every `watch_s` while somebody is to be told and a job may end."""
    collector = runtime.collector()
    if collector is None:
        return
    state.now.serving = True
    with runtime.in_worker():
        if wanted(collector) and active(collector):
            collector.view(max_age=runtime.config().watch_s)
        else:
            collector.sync()


def wanted(collector: Collector) -> bool:
    cfg = runtime.config()
    if cfg.notify_agent or cfg.notify_owner:
        return True
    return any(e.get("notify") and not e.get("ended_at") for e in collector.registry.entries())


def active(collector: Collector) -> bool:
    """A job pending or running, a registration that is not over, or nothing seen yet."""
    found = collector.last()
    if found is None:
        return True
    if any(job["state_class"] in ("pending", "running") for job in found["jobs"]):
        return True
    return any(not e.get("ended_at") for e in collector.registry.entries())
