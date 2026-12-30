"""The service `cluster-jobs.jobs` 1.0, for other plugins and for this plugin's routes."""

from __future__ import annotations

import threading
from typing import Any

from . import events, runtime, state, view
from .collector import Collector
from .settings import example_toml

VERSION = "1.0"


def hint() -> str:
    """What is shown while no cluster is configured."""
    return (
        "No cluster configured. Add one to config.toml:\n\n"
        f"{example_toml()}\n"
        "`ssh` names an alias of your ~/.ssh/config; `host` names a machine of your orberad "
        "inventory "
        "instead. These settings are read from config.toml only; restart the web server after a "
        "change."
    )


def guide_text() -> str:
    from pathlib import Path

    return (Path(__file__).parent / "guide.txt").read_text(encoding="utf-8")


def find(found: dict, key: str) -> dict | None:
    """The job `key` of a view; for the id of an array, its rows folded."""
    job = next((j for j in found["jobs"] if j["key"] == key), None)
    return job or view.folded(found["jobs"], key)


def empty() -> dict:
    return view.build(runtime.config(), {}, runtime.clock().now())


class JobsService:
    """Answers from the cache and polls in the background; only `view(fresh=True)`, `job` with
    `fill` and a machine that has no view yet make the caller wait."""

    version = VERSION

    def __init__(self) -> None:
        self._polling = threading.Lock()
        self.thread: threading.Thread | None = None

    def configured(self) -> bool:
        return runtime.configured()

    def view(
        self, *, clusters: list[str] | None = None, fresh: bool = False, viewer: bool = False
    ) -> dict:
        found = self._view(clusters, fresh)
        return view.for_viewer(found) if viewer else found

    def _view(self, clusters: list[str] | None, fresh: bool) -> dict:
        if not runtime.configured():
            return empty()
        backend = runtime.backend()
        if fresh:
            return backend.view(clusters, force=True)
        last = backend.last()
        if last is None and not isinstance(backend, Collector):
            return backend.view(clusters)
        self._poll_soon(backend)
        return view.only(last or empty(), clusters)

    def _poll_soon(self, backend: Any) -> None:
        """Ask for what is due, in the background, one poll at a time."""
        if not self._polling.acquire(blocking=False):
            return

        def poll() -> None:
            try:
                backend.view()
            except Exception:
                state.now.api.log.exception("poll failed")
            finally:
                self._polling.release()

        self.thread = threading.Thread(target=poll, daemon=True)
        self.thread.start()

    def job(self, key: str, *, fill: bool = False) -> dict | None:
        if not runtime.configured():
            return None
        if fill:
            return runtime.backend().job(key, fill=True)
        return find(self.view(), key)

    def refresh(self, clusters: list[str] | None = None) -> dict:
        if not runtime.configured():
            return {"refreshing": [], "throttled": []}
        backend = runtime.backend()
        if isinstance(backend, Collector):
            return backend.refresh(clusters)
        # the collector is elsewhere and answers when its poll is over
        names = clusters or [c["cluster"] for c in (backend.last() or empty())["clusters"]]
        threading.Thread(target=self._remote_refresh, args=(backend, clusters), daemon=True).start()
        return {"refreshing": names, "throttled": []}

    def _remote_refresh(self, backend: Any, clusters: list[str] | None) -> None:
        try:
            backend.refresh(clusters)
            found = backend.view(force=True)
            bus = state.now.booted.bus
            bus.publish(events.Event(events.CHANGED, events.changed(found)))
        except Exception:
            state.now.api.log.exception("refresh failed")

    def counts(self) -> dict[str, dict]:
        return view.counts_by_agent(self.view(), runtime.clock().now())

    def clusters(self) -> list[dict]:
        keys = ("label", "colour", "scheduler", "capacity", "stale", "ok_ts")
        return [
            {"name": row["cluster"], **{key: row[key] for key in keys}}
            for row in self.view()["clusters"]
        ]

    def stats(self) -> dict[str, dict]:
        return view.stats(self.view(), runtime.clock().now())

    def guide(self) -> str:
        return guide_text()


JOBS = JobsService()
