"""The collector: cached, locked and throttled polls, and the view built from them."""

from __future__ import annotations

import contextlib
import fcntl
import math
import os
import threading
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

from agentctl_core.kernel.errors import StoreError

from . import collector_poll, commands, norm, slurm, transitions, view
from .registry import Registry
from .settings import Cluster, Config, cluster_named

Attributor = Callable[[list[dict], Config], Mapping[str, dict]]

JOIN_S = collector_poll.POLL_S + 5
FILL_KEPT_S = 7 * 86400
FILL_CAP = 2000
ENTRY_FIELDS = ("note", "project")


class Collector:
    def __init__(
        self,
        cfg: Config,
        runner: Any,
        stores: Callable[[str], Any],
        clock: Any,
        log: Any,
        cache_dir: Path,
        attributor: Attributor | None = None,
        registry: Registry | None = None,
    ) -> None:
        self.cfg, self.registry = cfg, registry
        self.on_view: Callable[[dict | None, dict], None] | None = None
        self._runner, self._clock, self._log = runner, clock, log
        self._cache, self._fills = stores("cache"), stores("fills")
        self._lock_dir = Path(cache_dir) / "plugins" / "cluster-jobs"
        self._attributor = attributor
        self._polled = {c.name: c for c in cfg.clusters if not c.parent}
        self._locks = {name: threading.Lock() for name in self._polled}
        self._publishing = threading.RLock()
        self._memory: dict[str, dict] = {}
        self._attributions: dict = {}
        self._previous: dict | None = None
        self._started = clock.now()

    # -- the view

    def view(
        self,
        clusters: list[str] | None = None,
        *,
        force: bool = False,
        max_age: float | None = None,
    ) -> dict:
        """Poll what is due (all requested with `force`, unless throttled), then build. A result
        is due when older than `max_age`, by default `ttl_s`."""
        results = self._results()
        now = self._clock.now()
        due = [
            cluster
            for name, cluster in self._parents(clusters).items()
            if self._due(cluster, results.get(name), force, now, max_age)
            or self._unasked(cluster, results.get(name))
        ]
        threads = [
            threading.Thread(target=self._refresh_one, args=(c, force, max_age), daemon=True)
            for c in due
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(JOIN_S)
        return view.only(self._publish(polled=bool(due)), clusters)

    def sync(self) -> None:
        """Take up what other processes polled or registered; asks no cluster."""
        if self._previous is not None:
            self._publish(polled=False)

    def last(self) -> dict | None:
        """The last view, without a poll; data from before this start counts as stale."""
        results = self._results()
        if not results:
            return None
        for name, result in results.items():
            if result["poll_at"] < self._started:
                rows = [
                    {**row, "source": "cached"} if row.get("source") == "live" else row
                    for row in result["rows"]
                ]
                results[name] = {**result, "rows": rows, "stale": True}
        built, _ = self._build(results)
        for job in built["jobs"]:
            job.pop("_entry", None)
        view.apply_attribution(built, self._stored_attributions().get("items", {}))
        return built

    def refresh(self, clusters: list[str] | None = None, *, wait: bool = False) -> dict:
        """Start a forced poll, in the background unless `wait`; say which clusters are
        throttled."""
        names = [c.name for c in self.cfg.clusters] if clusters is None else clusters
        results, now = self._results(), self._clock.now()
        refreshing, throttled = [], []
        for name in names:
            found = self._parents([name])
            if not found:
                continue
            parent, cluster = next(iter(found.items()))
            result = results.get(parent)
            held = self._floor(cluster) - (now - result["poll_at"]) if result else 0
            if held > 0:
                throttled.append({"cluster": name, "retry_s": math.ceil(held)})
            else:
                refreshing.append(name)
        if refreshing and wait:
            self._forced(refreshing)
        elif refreshing:
            threading.Thread(target=self._forced, args=(refreshing,), daemon=True).start()
        return {"refreshing": refreshing, "throttled": throttled}

    def _forced(self, names: list[str]) -> None:
        try:
            self.view(names, force=True)
        except Exception:
            self._log.exception("refresh failed")

    # -- polling

    def _parents(self, clusters: list[str] | None) -> dict[str, Cluster]:
        """The clusters to poll for the requested names (a queue cluster: its parent)."""
        if clusters is None:
            return dict(self._polled)
        out = {}
        for name in clusters:
            cluster = cluster_named(self.cfg, name)
            parent = (cluster.parent or cluster.name) if cluster else None
            if parent in self._polled:
                out[parent] = self._polled[parent]
        return out

    def _floor(self, cluster: Cluster) -> int:
        return max(self.cfg.force_min_s, cluster.min_interval_s)

    def _due(
        self,
        cluster: Cluster,
        result: dict | None,
        force: bool,
        now: float,
        max_age: float | None = None,
    ) -> bool:
        if result is None:
            return True
        age = now - result["poll_at"]
        if force and age >= self._floor(cluster):
            return True
        wanted = self.cfg.ttl_s if max_age is None else max_age
        return age >= max(wanted, cluster.min_interval_s)

    def _unasked(self, cluster: Cluster, result: Mapping | None) -> bool:
        """A process registered since the last poll: its node is asked at once."""
        if cluster.scheduler != "processes" or result is None or not self.registry:
            return False
        seen = {(row.get("id"), row.get("token")) for row in result["rows"]}
        return any(
            e["cluster"] == cluster.name
            and e.get("host") in cluster.nodes
            and not e.get("ended_at")
            and (e.get("id"), e["token"]) not in seen
            for e in self.registry.entries()
        )

    def _refresh_one(self, cluster: Cluster, force: bool, max_age: float | None) -> None:
        asked = self._clock.now()
        with self._locks[cluster.name], self._file_lock(cluster.name):
            prev = self._results().get(cluster.name)
            now = self._clock.now()
            due = self._due(cluster, prev, force, now, max_age) or self._unasked(cluster, prev)
            if prev and (prev["poll_at"] > asked or not due):
                return  # somebody else polled while we waited
            entries = self.registry.entries() if self.registry else []
            try:
                new = collector_poll.poll(self.cfg, cluster, self._runner, prev, now, entries)
            except Exception:
                self._log.exception("poll of %s failed", cluster.name)
                new = collector_poll.failed(prev, now, "poll failed (see the log)")
            new["poll_at"] = self._clock.now()
            self._memory[cluster.name] = new
            self._save(
                self._cache,
                lambda data: {
                    **data,
                    "clusters": {**data.get("clusters", {}), cluster.name: new},
                },
            )

    @contextlib.contextmanager
    def _file_lock(self, name: str) -> Iterator[None]:
        """Exclusive across processes."""
        self._lock_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self._lock_dir / f"{name}.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    # -- storage

    def _read(self, store: Any) -> dict:
        try:
            return store.read()
        except StoreError as exc:
            self._log.warning("store not readable: %s", exc)
            return {}

    def _save(self, store: Any, change: Callable[[dict], dict]) -> None:
        try:
            store.update(change)
        except StoreError as exc:
            self._log.warning("store not written: %s", exc)

    def _results(self) -> dict[str, dict]:
        """Stored results of the configured clusters; other processes write them too."""
        merged = dict(self._read(self._cache).get("clusters") or {})
        for name, mine in self._memory.items():  # newer only when the store was not written
            if name not in merged or mine["poll_at"] > merged[name]["poll_at"]:
                merged[name] = mine
        return {name: dict(r) for name, r in merged.items() if name in self._polled}

    def _stored_attributions(self) -> dict:
        return self._read(self._cache).get("attributions") or self._attributions

    # -- building

    def _build(self, results: dict[str, dict]) -> tuple[dict, list[dict]]:
        """The view with the registry applied, and the registry's entries."""
        now = self._clock.now()
        for name, result in results.items():
            until = result["poll_at"] + self._floor(self._polled[name])
            result["throttled_until"] = norm.iso(until) if until > now else None
        built = view.build(self.cfg, results, now)
        if not self.registry:
            return built, []
        self.registry.bind(built["jobs"])
        entries = self.registry.entries()
        by_token = {e["token"]: e for e in entries}
        for job in built["jobs"]:
            entry = by_token.get(job.get("_entry"))
            if not entry:
                continue
            for key in ENTRY_FIELDS:
                job[key] = entry.get(key) or job.get(key)
            job["notify"] = bool(entry.get("notify"))
            job["also"] = list(entry.get("also") or [])
            if entry.get("tracker"):
                job["tracked_by"] = entry["tracker"]
        return built, entries

    def _attribute(self, jobs: list[dict], entries: list[dict], polled: bool) -> dict:
        """Attribution is costly: only after a poll or a change of the registry."""
        stored = self._stored_attributions()
        seen = sorted(
            [e["token"], e["agent"], e["id"] or "", e.get("tracker") or ""] for e in entries
        )
        if not self._attributor or not (polled or stored.get("registry") != seen):
            return stored.get("items", {})
        try:
            items = dict(self._attributor(jobs, self.cfg))
        except Exception:
            self._log.exception("attribution failed")
            return stored.get("items", {})
        self._attributions = {"registry": seen, "items": items}
        self._save(self._cache, lambda data: {**data, "attributions": self._attributions})
        return items

    def _publish(self, *, polled: bool) -> dict:
        with self._publishing:
            built, entries = self._build(self._results())
            attributions = self._attribute(built["jobs"], entries, polled)
            if self.registry and polled:
                self.registry.mark_ended(built["jobs"])
                self.registry.gc()
            for job in built["jobs"]:
                job.pop("_entry", None)
            view.apply_attribution(built, attributions)
            previous = self._previous
            # after a poll also with the same rows: the listener shows when it was
            if polled or previous is None or previous["rev"] != built["rev"]:
                self._previous = transitions.baseline(previous, built)
                self._save(self._cache, lambda data: {**data, "view": built})
                if self.on_view:
                    try:
                        self.on_view(previous, built)
                    except Exception:
                        self._log.exception("view listener failed")
            return built

    # -- one job

    def job(self, key: str, *, fill: bool = True) -> dict | None:
        name = key.split("/", 1)[0]
        found = self.view([name])
        job = next((j for j in found["jobs"] if j["key"] == key), None)
        if job is None:
            return view.folded(found["jobs"], key)
        if not fill:
            return job
        job.setdefault("efficiency", None)
        parents = self._parents([name])
        cluster = next(iter(parents.values()), None)
        if cluster and cluster.scheduler == "slurm":
            stale = any(row["stale"] for row in found["clusters"])
            for field, value in self._fill(cluster, job, stale).items():
                if value is not None:
                    job[field] = value
        return job

    def _fill(self, cluster: Cluster, job: dict, stale: bool) -> dict:
        """`scontrol` and `sacct` for one job, asked once per state and kept a week."""
        now = self._clock.now()
        cached = (self._read(self._fills).get("items") or {}).get(job["key"])
        kept = cached and now - cached["at"] < FILL_KEPT_S
        if kept and (cached["state_class"] == job["state_class"] or stale):
            return cached["data"]
        if stale:
            return {}
        args = (job["id"], commands.EFF_FIELDS)
        try:
            answer = self._runner.run(cluster, "slurm_fill", args, timeout=collector_poll.READ_S)
        except ValueError:  # an id the command does not take, such as a pending array
            return {}
        if answer.rc != 0:
            return {}
        data = slurm.parse_fill(answer.out, cluster.timezone or self.cfg.timezone)
        item = {"at": now, "state_class": job["state_class"], "data": data}

        def add(stored: dict) -> dict:
            items = {**stored.get("items", {}), job["key"]: item}
            kept = sorted(items.items(), key=lambda pair: pair[1]["at"])[-FILL_CAP:]
            return {**stored, "items": dict(kept)}

        self._save(self._fills, add)
        return data
