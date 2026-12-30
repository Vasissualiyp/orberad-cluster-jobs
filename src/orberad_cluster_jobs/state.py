"""What this process knows about itself: the plugin's `Api` and the booted registry.

Standard library only: the node entry imports it, also on machines that run only the node.
"""

from __future__ import annotations

from typing import Any


class State:
    api: Any = None
    booted: Any = None
    fixture: bool = False
    serving: bool = False  # a worker of the web server has run here
    read_at: float | None = None  # monotonic time the page was last read
    backend: Any = None  # built by `runtime.backend`
    config: Any = None  # built by `runtime.config`
    notify: Any = None  # the service `core.notify`, in a web server


now = State()


def attach(api: Any) -> None:
    """A contributor is registering: start over, and remember its `Api`."""
    global now  # noqa: PLW0603 - one per boot
    now = State()
    now.api = api


def bind(booted: Any) -> None:
    """`on_ready`: keep the registry. Nothing is read, written or started here."""
    now.booted = booted
    now.fixture = any(e.owner == "fixture" and e.status == "ok" for e in booted.report)
    now.notify = booted.services.get("core.notify", ">=1,<2")


def current() -> State:
    return now
