"""Which agent said which job is its own, and the binding of those words to jobs."""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable, Mapping
from typing import Any

from agentctl_core.agents import rates
from agentctl_core.kernel import log
from agentctl_core.kernel.errors import Refused, StoreError

from . import norm
from .registry_request import TOKEN_RE, pending_matches, process_id, validate
from .settings import Config, cluster_named

__all__ = ["Registry", "family", "hint_for", "process_id", "validate"]

HOUR_S = 3600
DAY_S = 86400
PENDING_BINDS_S = DAY_S
PENDING_KEPT_S = 7 * DAY_S
ENDED_KEPT_S = 30 * DAY_S
CAP = 5000
ALSO_CAP = 10
PER_HOUR = 60
ENDED = ("done", "failed", "cancelled")
REF_RE = re.compile(r"[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}")
UPDATABLE = ("note", "name", "workdir", "script", "started", "cmd", "project")


def family(cfg: Config, name: str) -> str:
    """The polled cluster behind a name: a virtual queue cluster counts as its parent."""
    cluster = cluster_named(cfg, name)
    return (cluster.parent if cluster else "") or name


def hint_for(token: str) -> str:
    # never "ACTL_JOB_TOKEN=<value>": core's redaction blanks that in a fleet tool's answer
    return (
        f"put the token {token} in --comment (Slurm), or pass it with qsub -v as the variable "
        "ACTL_JOB_TOKEN (PBS)"
    )


def identity(
    requested: Any,
    caller_agent: str | None,
    human: bool,
    known_refs: Callable[[str], bool] | None = None,
) -> str:
    """Whose job this is: an agent speaks only for itself, a person names the agent."""
    if caller_agent == "unknown":  # an agent this program did not start
        raise Refused("bad_request", "no agent identity: this agent was not started by actl")
    if caller_agent:
        if requested and requested != caller_agent:
            raise Refused("not_yours", "an agent registers only its own jobs")
        return caller_agent
    if not human or not requested:
        raise Refused("bad_request", "no agent identity: pass --agent")
    if not isinstance(requested, str) or not REF_RE.fullmatch(requested):
        raise Refused("bad_request", "--agent must be host/key")
    if known_refs and not known_refs(requested):
        raise Refused("bad_request", f"no agent {requested}")
    return requested


def count_registration(agent: str) -> None:
    """One more for `agent`, shared by command line, MCP and node calls; RateLimited when full."""
    rates.take_named("cluster-jobs.register", agent, PER_HOUR, HOUR_S)


class Registry:
    def __init__(
        self,
        store: Any,
        cfg: Config,
        clock: Any,
        limit: Callable[[str], None] = count_registration,
    ) -> None:
        self._store, self._cfg, self._clock, self._limit = store, cfg, clock, limit

    def entries(self) -> list[dict]:
        try:
            data = self._store.read()
        except StoreError as exc:
            log.get("cluster-jobs").warning("registry not readable: %s", exc)
            return []
        return _entries(data)

    def _change(self, fn: Callable[[list[dict]], list[dict] | None]) -> None:
        """Run `fn` on the entries under the store's lock; None writes nothing."""

        def apply(data: dict) -> dict | None:
            entries = fn(_entries(data))
            return None if entries is None else {**data, "entries": entries}

        self._store.update(apply)

    def register(
        self,
        req: Mapping[str, Any],
        *,
        caller_agent: str | None,
        human: bool,
        how: str,
        jobs: Mapping[str, dict] | None = None,
        known_refs: Callable[[str], bool] | None = None,
        successor_of: Callable[[str, str], bool] | None = None,
    ) -> dict:
        agent = identity(req.get("agent"), caller_agent, human, known_refs)
        interactive = human and how == "cli" and not caller_agent
        clean = validate(req, self._cfg, interactive=interactive, now=self._clock.now())
        self._limit(agent)
        person = human and not caller_agent

        def may_track(holder: str) -> bool:
            return person or bool(successor_of and successor_of(agent, holder))

        answer: dict = {}

        def apply(entries: list[dict]) -> list[dict]:
            self._refuse_stamped(clean, agent, jobs or {}, entries)
            found = self._existing(clean, agent, entries)
            if found is None and not clean["id"] and _anothers(entries, clean["token"], agent):
                raise Refused("bad_request", f"token {clean['token']} belongs to another agent")
            if found is None:
                found = self._new(clean, agent, how, entries)
                entries = [*self._without_old_process(found, entries), found]
                answer.update(also=None)
            elif found["agent"] == agent:
                _update(found, clean)
                answer.update(also=None)
            else:
                if clean["track"]:
                    if not may_track(found["agent"]):
                        raise Refused(
                            "not_yours",
                            f"only a successor of {found['agent']} may take over tracking",
                        )
                    found["tracker"] = agent
                found["also"] = list(dict.fromkeys([*found["also"], agent]))[:ALSO_CAP]
                answer.update(also=found["agent"])
            answer.update(token=found["token"], id=found["id"], cluster=found["cluster"])
            return entries

        try:
            self._change(apply)
        except StoreError as exc:
            raise Refused("unsupported", f"the registry cannot be written: {exc}") from exc
        job_id = answer["id"]
        return {
            "ok": True,
            "token": answer["token"],
            "key": f"{answer['cluster']}/{job_id}" if job_id else None,
            "state": "registered" if job_id else "pending",
            "also": answer["also"],
            "hint": hint_for(answer["token"]),
        }

    def _refuse_stamped(
        self, clean: dict, agent: str, jobs: Mapping[str, dict], entries: list[dict]
    ) -> None:
        if not clean["id"]:
            return
        wanted = family(self._cfg, clean["cluster"])
        owners = {e["token"]: e["agent"] for e in entries}
        for job in jobs.values():
            if clean["id"] not in (job.get("id"), job.get("array_parent")):
                continue
            owner = owners.get(job.get("token"))
            if family(self._cfg, job["cluster"]) == wanted and owner not in (None, agent):
                raise Refused("bad_request", f"job {clean['id']} is stamped for another agent")

    def _existing(self, clean: dict, agent: str, entries: list[dict]) -> dict | None:
        for entry in entries:
            if entry["token"] == clean["token"] and entry["agent"] == agent:
                return entry
        if not clean["id"]:
            return None
        wanted = family(self._cfg, clean["cluster"])
        for entry in entries:
            if entry["id"] != clean["id"] or family(self._cfg, entry["cluster"]) != wanted:
                continue
            if entry["pid"] is not None and entry["ended_at"]:
                continue  # the pid was used again
            return entry
        return None

    def _new(self, clean: dict, agent: str, how: str, entries: list[dict]) -> dict:
        used = {e["token"] for e in entries}
        token = clean["token"]
        while not token or not TOKEN_RE.fullmatch(token) or token in used:
            token = "aj-" + secrets.token_hex(3)
        keys = ("cluster", "id", "host", "pid", "notify", *UPDATABLE)
        return {
            **{key: clean[key] for key in keys},
            "token": token,
            "agent": agent,
            "how": how,
            "at": norm.iso(clean["at"]),
            "track": clean["track"],
            "tracker": None,
            "also": [],
            "bound_at": None,
            "ended_at": None,
        }

    def _without_old_process(self, new: dict, entries: list[dict]) -> list[dict]:
        if new["pid"] is None:
            return entries
        return [e for e in entries if (e["cluster"], e["id"]) != (new["cluster"], new["id"])]

    def bind(self, jobs: list[dict]) -> None:
        """Set job["_entry"] where an entry claims the job; write ids into pending entries."""
        now = self._clock.now()

        def apply(entries: list[dict]) -> list[dict] | None:
            by_token = {e["token"]: e for e in entries}
            by_id = {(family(self._cfg, e["cluster"]), e["id"]): e for e in entries if e["id"]}
            changed = False
            for job in sorted(jobs, key=lambda j: j.get("submit") or ""):
                group = family(self._cfg, job["cluster"])
                entry = by_token.get(job.get("token"))
                if entry and family(self._cfg, entry["cluster"]) != group:
                    entry = None
                entry = (
                    entry
                    or by_id.get((group, job["id"]))
                    or by_id.get((group, job.get("array_parent")))
                )
                if entry is None:
                    found = [
                        e
                        for e in entries
                        if not e["id"]
                        and family(self._cfg, e["cluster"]) == group
                        and _age(e["at"], now) <= PENDING_BINDS_S
                        and pending_matches(e, job)
                    ]
                    entry = found[0] if len(found) == 1 else None
                if entry is None:
                    continue
                job["_entry"] = entry["token"]
                if not entry["id"]:
                    entry["id"] = job.get("array_parent") or job["id"]
                    entry["cluster"] = job["cluster"]
                    entry["bound_at"] = norm.iso(now)
                    by_id[(group, entry["id"])] = entry
                    changed = True
            return entries if changed else None

        self._safely(apply)

    def mark_ended(self, jobs: list[dict]) -> None:
        """Stamp `ended_at` once every row of an entry has ended."""
        now = self._clock.now()

        def apply(entries: list[dict]) -> list[dict] | None:
            rows: dict[tuple, list[bool]] = {}
            for job in jobs:
                group = family(self._cfg, job["cluster"])
                over = job.get("state_class") in ENDED
                keys = {("t", job.get("_entry")), (group, job["id"])}
                keys.add((group, job.get("array_parent")))
                for key in keys:
                    rows.setdefault(key, []).append(over)
            changed = False
            for entry in entries:
                if not entry["id"]:
                    continue
                group = family(self._cfg, entry["cluster"])
                seen = rows.get((group, entry["id"])) or rows.get(("t", entry["token"]))
                if not seen or all(seen) == bool(entry["ended_at"]):
                    continue
                entry["ended_at"] = norm.iso(now) if all(seen) else None
                changed = True
            return entries if changed else None

        self._safely(apply)

    def gc(self, now: float | None = None) -> int:
        """Drop what is too old; the number of entries removed."""
        now = self._clock.now() if now is None else now
        removed = 0

        def apply(entries: list[dict]) -> list[dict] | None:
            nonlocal removed
            kept = []
            for entry in entries:
                if entry["ended_at"]:
                    old = _age(entry["ended_at"], now) > ENDED_KEPT_S
                else:
                    age = _age(entry["at"], now)
                    old = not entry["id"] and age > PENDING_BINDS_S + PENDING_KEPT_S
                if not old:
                    kept.append(entry)
            if len(kept) > CAP:
                # the first to go: ended ones, longest ended first; then the oldest
                kept.sort(key=lambda e: (e["ended_at"] is None, e["ended_at"] or e["at"]))
                kept = kept[len(kept) - CAP :]
            removed = len(entries) - len(kept)
            return kept if removed else None

        self._safely(apply)
        return removed

    def _safely(self, fn: Callable[[list[dict]], list[dict] | None]) -> None:
        try:
            self._change(fn)
        except StoreError as exc:
            log.get("cluster-jobs").warning("registry not written: %s", exc)


def _anothers(entries: list[dict], token: str | None, agent: str) -> bool:
    return any(e["token"] == token and e["agent"] != agent for e in entries)


def _entries(data: Mapping) -> list[dict]:
    entries = data.get("entries")
    if not isinstance(entries, list):
        return []
    return [e for e in entries if isinstance(e, dict) and e.get("token") and e.get("agent")]


def _age(stamp: str | None, now: float) -> float:
    then = norm.epoch(stamp)
    return 0.0 if then is None else now - then


def _update(entry: dict, clean: dict) -> None:
    for key in UPDATABLE:
        if clean[key] is not None:
            entry[key] = clean[key]
    entry["notify"] = entry["notify"] or clean["notify"]
    if clean["track"]:
        entry["track"], entry["tracker"] = True, entry["agent"]
    if clean["id"] and not entry["id"]:
        entry["id"], entry["cluster"] = clean["id"], clean["cluster"]
