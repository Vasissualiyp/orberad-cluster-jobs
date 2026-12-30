"""Who submitted each job and how sure that is. A registration or a stamp is certain; otherwise the
agent is inferred from directories, times and tool calls. A tie is no answer."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agentctl_core.kernel.clock import parse

from actl_cluster_jobs.evidence import AgentFacts, History, Mentions
from actl_cluster_jobs.waiting import waiting_on

SLACK_S = 120
MENTION_BEFORE_S = 30 * 60
KINDS = ("claude", "opencode", "codex")
NEAR_LEVELS = 2
NEAR_ROOT = 3  # components an ancestor needs, so that a home directory owns nothing
SIBLING_ROOT = 7
SIBLING_JOB_LEVELS = 4
SIBLING_AGENT_LEVELS = 2
WORD_MIN = 4
CANDIDATES_MAX = 5
HOPS_MAX = 6
_RANK = {"equal": 0, "near": 1, "sibling": 2}


@dataclass
class Context:
    facts: list[AgentFacts]
    history: History
    mentions: Mentions
    entries: list[dict]
    now: float


def attribute(jobs: list[dict], ctx: Context) -> dict[str, dict]:
    """key -> {"ref", "via", "level", "why", "candidates"}, with "tracked_by" when there is a ref;
    `ref` is None on a tie. Jobs nothing is known about have no key."""
    by_token = {e["token"]: e for e in ctx.entries if e.get("token")}
    by_id = {(e["cluster"], str(e["id"])): e for e in ctx.entries if e.get("id")}
    agents = [f for f in ctx.facts if f.main and f.cwd and f.kind in KINDS]
    waits = {f.ref: waiting_on(f.last_output) for f in agents}
    by_ref = {f.ref: f for f in ctx.facts}
    out = {}
    for job in jobs:
        if job.get("parse_error"):
            continue
        hit = _registry(job, by_id, by_token)
        if hit is None and job.get("source") != "process":
            hit = _Inference(job, agents, waits, ctx).run()
        if hit is not None:
            if hit["ref"]:
                hit["tracked_by"] = tracker(hit["ref"], by_ref)
            out[job["key"]] = hit
    return out


def _answer(ref: str | None, via: str, level: str, why: str, candidates: list[str] | None = None):
    return {
        "ref": ref,
        "via": via,
        "level": level,
        "why": why[:200],
        "candidates": candidates or [],
    }


def _registry(job: dict, by_id: dict, by_token: dict) -> dict | None:
    cluster, token = job["cluster"], job.get("token")
    # the registry's own claim (`job["_entry"]`) also knows the queue clusters of one scheduler
    claimed = by_token.get(job.get("_entry"))
    stamp = by_token.get(token) if token else None
    if stamp and stamp is not claimed and stamp["cluster"] != cluster:
        stamp = None
    entry = claimed or by_id.get((cluster, job["id"]))
    entry = entry or by_id.get((cluster, job.get("array_parent")))
    # a submitter's own stamp outranks a bare id that another agent registered
    if entry and not (stamp and stamp["agent"] != entry["agent"]):
        if entry.get("id") and not entry.get("bound_at"):
            return _answer(entry["agent"], "registered", "certain", "registered by the agent")
        if not token or entry.get("token") != token:
            return _bound(entry)
        stamp = entry
    if stamp:
        why = "the job carries the token the agent registered"
        return _answer(stamp["agent"], "stamped", "certain", why)
    return None


def _bound(entry: Mapping[str, Any]) -> dict:
    why = "submitted shortly after the agent registered this directory and name"
    return _answer(entry["agent"], "bound", "high", why)


def _parts(path: str) -> list[str]:
    return [p for p in path.split("/") if p]


def rel(agent_cwd: str, job_dir: str) -> tuple[str, int] | None:
    """("equal", 0), ("near", levels apart), ("sibling", levels the job is below the shared root)
    or None."""
    a, b = _parts(agent_cwd), _parts(job_dir)
    if not a or not b:
        return None
    shared = 0
    while shared < min(len(a), len(b)) and a[shared] == b[shared]:
        shared += 1
    up, down = len(a) - shared, len(b) - shared
    if up == 0 and down == 0:
        return ("equal", 0)
    if up == 0 or down == 0:
        near = up + down <= NEAR_LEVELS and shared >= NEAR_ROOT
        return ("near", up + down) if near else None
    if shared >= SIBLING_ROOT and down <= SIBLING_JOB_LEVELS and up <= SIBLING_AGENT_LEVELS:
        return ("sibling", down)
    return None


def tracker(ref: str, facts_by_ref: Mapping[str, AgentFacts]) -> str:
    """The newest live successor along the handoff chain of `ref`, else `ref`. A closed link in
    the middle of a chain is passed over."""
    found, seen = ref, {ref}
    current = facts_by_ref.get(ref)
    for _ in range(HOPS_MAX):
        if current is None or not current.handoff_to:
            break
        nxt = current.handoff_to[-1]
        current = facts_by_ref.get(nxt)
        if current is None or nxt in seen:
            break
        seen.add(nxt)
        if current.state != "dead":
            found = nxt
    return found


class _Inference:
    """The inference for one job."""

    def __init__(self, job: dict, agents: list[AgentFacts], waits: dict, ctx: Context) -> None:
        self.job, self.agents, self.ctx = job, agents, ctx
        self.submit = _epoch(job.get("submit"))
        self.folder = job.get("local_workdir") or job.get("workdir") or ""
        ids = {job["id"], job.get("array_parent")}
        self.waiting = [f for f in agents if waits[f.ref] & ids]

    def run(self) -> dict | None:
        related = {}
        for f in self.agents:
            relation = rel(f.cwd, self.folder)
            if relation:
                related[f.ref] = (_RANK[relation[0]], relation[1])
        if not related:
            return self._elsewhere()
        if min(rank for rank, _ in related.values()) < _RANK["sibling"]:
            related = {r: c for r, c in related.items() if c[0] < _RANK["sibling"]}
        else:  # the nearest shared root wins
            nearest = min(related.values())
            related = {r: c for r, c in related.items() if c == nearest}
        return self._related([f for f in self.agents if f.ref in related], related)

    def _alive(self, f: AgentFacts) -> bool:
        if self.submit is None:
            return False
        born = f.started is None or f.started <= self.submit + SLACK_S
        return born and (f.dead_at is None or f.dead_at >= self.submit - SLACK_S)

    def _working(self, f: AgentFacts) -> bool:
        if not self._alive(f):
            return False
        span = (self.submit - SLACK_S, self.submit + SLACK_S)
        return self.ctx.history.was(f.ref, "working", *span)

    def _mentions(self, f: AgentFacts, word: str | None = None) -> bool | None:
        span = (self.submit - MENTION_BEFORE_S, self.submit + SLACK_S)
        return self.ctx.mentions.mentions(f.ref, self.job["key"], *span, word=word)

    def _related(self, related: list[AgentFacts], closeness: dict) -> dict:
        alive = [f for f in related if self._alive(f)]
        working = [f for f in alive if self._working(f)]
        read = {f.ref: self._mentions(f) for f in working}
        high = {}
        ran = [ref for ref, found in read.items() if found]
        if len(ran) == 1 and None not in read.values():  # an unread one might have run it too
            high[ran[0]] = "working in the job's directory at submit and ran sbatch or qsub"
        for group, what in ((working, "working at submit"), (alive, "alive at submit")):
            waiting = [f for f in group if f in self.waiting]
            if len(waiting) == 1:
                high.setdefault(waiting[0].ref, f"{what} near the job and waiting for it")
        if len(high) == 1:
            ((ref, why),) = high.items()
            return _answer(ref, "inferred", "high", why)
        if high:
            return self._tie(sorted(high), "the evidence points to each")
        if len(working) == 1:
            why = "the one agent working in or near the job's directory at submit"
            return _answer(working[0].ref, "inferred", "medium", why)
        if working:
            return self._tie([f.ref for f in working], "close directories, all working")
        if len(alive) == 1:
            why = "the one agent alive in or near the job's directory at submit"
            return _answer(alive[0].ref, "inferred", "medium", why)
        pool = alive or related
        best = min(closeness[f.ref] for f in pool)
        top = [f.ref for f in pool if closeness[f.ref] == best]
        if len(top) > 1:
            return self._tie(top, "equally close directories")
        if alive:
            why = f"the closest directory among {len(alive)} agents alive at submit"
        else:
            why = "directory match only; the agent was not seen alive at submit"
        return _answer(top[0], "inferred", "low", why)

    def _elsewhere(self) -> dict | None:
        """No agent works near the job: one may still have submitted into it from elsewhere."""
        parts = _parts(self.folder)
        word = parts[-1] if parts and len(parts[-1]) >= WORD_MIN else None
        if word and self.submit is not None:
            live = [f for f in self.agents if f.state != "dead" and self._alive(f)]
            read = {f.ref: self._mentions(f, word) for f in live}
            ran = [ref for ref, found in read.items() if found]
            if len(ran) > 1:
                return self._tie(ran, "each submitted naming the job's directory")
            if None in read.values():
                return None  # not all read yet: a later poll decides
            if ran:
                why = "the one live agent whose tool calls submitted into the job's directory"
                return _answer(ran[0], "inferred", "medium", why)
        if len(self.waiting) == 1:
            why = "the one agent waiting for this job; its directory is elsewhere"
            return _answer(self.waiting[0].ref, "inferred", "low", why)
        if self.waiting:
            return self._tie([f.ref for f in self.waiting], "each is waiting for it")
        return None

    def _tie(self, refs: list[str], what: str) -> dict:
        refs = refs[:CANDIDATES_MAX]
        return _answer(None, "inferred", "low", f"tie: {', '.join(refs)} ({what})", refs)


def _epoch(text: str | None) -> float | None:
    return parse(text) or None
