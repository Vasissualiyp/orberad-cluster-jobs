"""The plugin on a machine that is not the collector: every question goes over `node.call`.

The node ops and their payloads, which `node.py` answers:
  view {clusters, force} -> the view            job {key, fill} -> {"job": job | None}
  refresh {clusters} -> {refreshing, throttled} register {req, how} -> the answer (actor beside it)
  gc {} -> {"removed": n}
"""

from __future__ import annotations

import copy
import secrets
from collections.abc import Callable
from typing import Any

from orberad.kernel import log
from orberad.kernel.errors import OrberadError, RateLimited, Refused, StoreError

from . import norm, view
from .registry import hint_for, identity, process_id
from .registry_request import TOKEN_RE

PREFIX = "cluster-jobs."
TIMEOUT_S = 20.0
POLLING_S = 50.0  # a refresh answers after its poll
CACHE_S = 30
QUEUE_CAP = 500
QUEUE_KEPT_S = 7 * 86400


class Remote:
    def __init__(self, collector: str, call: Callable[..., dict], store: Any, clock: Any) -> None:
        self._collector, self._call, self._store, self._clock = collector, call, store, clock
        self._cached: tuple[float, dict] | None = None

    def view(self, clusters: list[str] | None = None, *, force: bool = False) -> dict:
        self._replay()
        if not force and self._cached and self._clock.now() - self._cached[0] < CACHE_S:
            return view.only(self._cached[1], clusters)
        try:
            payload = {"clusters": clusters if force else None, "force": force}
            answer = self._ask("view", payload)
        except (OrberadError, TimeoutError) as exc:
            return view.only(self._stale(exc), clusters)
        if not (force and clusters):  # a forced answer for some clusters is not the whole view
            self._cached = (self._clock.now(), answer)
            self._keep("last", answer)
        return view.only(answer, clusters)

    def last(self) -> dict | None:
        """The view this machine already has; asks nobody."""
        if self._cached:
            return copy.deepcopy(self._cached[1])
        return self._read().get("last")

    def job(self, key: str, *, fill: bool = True) -> dict | None:
        self._replay()
        return self._ask_or_refuse("job", {"key": key, "fill": fill}).get("job")

    def refresh(self, clusters: list[str] | None = None, *, wait: bool = True) -> dict:
        """The collector answers once its poll is over: it cannot be left running there."""
        self._replay()
        answer = self._ask_or_refuse("refresh", {"clusters": clusters}, timeout=POLLING_S)
        self._cached = None
        return answer

    def gc(self) -> int:
        self._replay()
        actor = {"surface": "cli", "human": True, "agent": None, "role": "owner"}
        return int(self._ask_or_refuse("gc", {"actor": actor}).get("removed", 0))

    def register(self, req: dict, *, caller_agent: str | None, human: bool, how: str) -> dict:
        agent = identity(req.get("agent"), caller_agent, human)
        self._replay()
        # the token is made here: a queued job can be stamped with it, and a replay after a
        # time-out updates the entry instead of adding one
        token = req.get("token")
        if not (isinstance(token, str) and TOKEN_RE.fullmatch(token)):
            token = "aj-" + secrets.token_hex(3)
        item = {
            "req": {**req, "agent": agent, "token": token},
            "how": how,
            "actor": {
                "surface": "mcp" if how == "mcp" else "cli",
                "human": human and not caller_agent,
                "agent": caller_agent,
                "role": "owner",
            },
        }
        try:
            answer = self._send(item)
        except (OrberadError, TimeoutError) as exc:
            if not _unreachable(exc):
                raise
            return self._queue(item, token)
        self._cached = None
        return answer

    def _ask(self, op: str, payload: dict, timeout: float = TIMEOUT_S) -> dict:
        return self._call(self._collector, PREFIX + op, payload, timeout=timeout)

    def _ask_or_refuse(self, op: str, payload: dict, timeout: float = TIMEOUT_S) -> dict:
        try:
            return self._ask(op, payload, timeout)
        except (OrberadError, TimeoutError) as exc:
            if not _unreachable(exc):
                raise
            raise Refused("host_down", f"collector {self._collector} unreachable") from exc

    def _send(self, item: dict) -> dict:
        req = item["req"]
        if "at" in item:
            req = {**req, "at": item["at"]}
        payload = {"req": req, "how": item["how"], "actor": item["actor"]}
        return self._ask("register", payload)

    def _read(self) -> dict:
        try:
            return self._store.read()
        except StoreError as exc:
            log.get("cluster-jobs").warning("remote store not readable: %s", exc)
            return {}

    def _keep(self, key: str, value: Any) -> None:
        try:
            self._store.update(lambda data: {**data, key: value})
        except StoreError as exc:
            log.get("cluster-jobs").warning("remote store not written: %s", exc)

    def _stale(self, exc: Exception) -> dict:
        """The stored view, every cluster stale; only the errors when there is none."""
        error = f"collector {self._collector} unreachable"
        if not _unreachable(exc):
            error = norm.clean(f"collector {self._collector}: {exc}", 160) or error
        old = copy.deepcopy(self._read().get("last")) or {
            "v": 1,
            "generated": norm.iso(self._clock.now()),
            "configured": True,
            "collector": self._collector,
            "errors": [],
            "clusters": [],
            "jobs": [],
        }
        for row in old["clusters"]:
            row.update(stale=True, error=error)
        for job in old["jobs"]:
            if job.get("source") == "live":
                job["source"] = "cached"
        if not old["clusters"]:
            old["errors"] = [*old["errors"], error]
        old["rev"] = view.rev(old)
        return old

    def _queue(self, item: dict, token: str) -> dict:
        now = self._clock.now()
        req = item["req"]

        def add(data: dict) -> dict:
            items = data.get("items") or []
            if len(items) >= QUEUE_CAP:
                raise Refused("busy", "the registration queue is full")
            return {**data, "items": [*items, {**item, "at": now}]}

        self._store.update(add)
        job_id = req.get("id")
        if not job_id and req.get("host") and req.get("pid"):
            job_id = process_id(req["host"], req["pid"])
        return {
            "ok": True,
            "token": token,
            "key": f"{req.get('cluster')}/{job_id}" if job_id else None,
            "state": "queued",
            "also": None,
            "hint": hint_for(token),
        }

    def _replay(self) -> None:
        """Send the queued registrations, oldest first, until one cannot be delivered."""
        if not self._read().get("items"):
            return
        with self._store.lock():  # so two processes do not send the same item
            items = self._read().get("items") or []
            left = sorted(items, key=lambda i: i["at"])
            while left:
                if self._clock.now() - left[0]["at"] <= QUEUE_KEPT_S:
                    try:
                        self._send(left[0])
                    except (OrberadError, TimeoutError) as exc:
                        if _unreachable(exc) or isinstance(exc, RateLimited):
                            break
                        log.get("cluster-jobs").warning("queued registration refused: %s", exc)
                    self._cached = None
                left = left[1:]
                self._keep("items", left)


def _unreachable(exc: Exception) -> bool:
    return isinstance(exc, TimeoutError) or getattr(exc, "code", "") == "host_down"
