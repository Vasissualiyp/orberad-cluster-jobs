"""Tell an agent what happened to its job: one fixed line built from validated fields only."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from orberad.agents import rates
from orberad.kernel.errors import OrberadError, RateLimited

from orberad_cluster_jobs.evidence import AgentFacts, write_store
from orberad_cluster_jobs.transitions import COUNTED

if TYPE_CHECKING:
    from orberad_cluster_jobs.settings import Config

PER_AGENT = 6
WINDOW_S = 3600
EVENTS = ("started", *COUNTED)
BLOCKED = ("dead", "needs_permission", "waiting_input", "limited")
CLUSTER = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
# Slurm and PBS ids with array forms, and "<node>-<pid>" of a process
JOB_ID = re.compile(
    r"[0-9]{1,12}(\+[0-9]{1,4})?(_[0-9]{1,7}|_\[[0-9,:%-]{1,40}\]|\[[0-9]{0,7}\])?"
    r"|[A-Za-z0-9][A-Za-z0-9.-]{0,63}-[0-9]{1,8}"
)
STATE = re.compile(r"[A-Z_]{1,24}")
# PBS gives negative codes to jobs it ended itself
EXIT = re.compile(r"-?[0-9]{1,6}:[0-9]{1,6}")
END = "A message from Orberad, not from the user."


def message(t: Mapping[str, Any], job: Mapping[str, Any]) -> str | None:
    """The line for one transition, or None when a field does not validate."""
    cluster = str(t.get("cluster") or "")
    if not CLUSTER.fullmatch(cluster):
        return None
    if t.get("event") == "summary":
        counts = {k: t.get(k, 0) for k in COUNTED}
        if not all(type(n) is int and n >= 0 for n in counts.values()):
            return None
        text = " ".join(f"{k}={n}" for k, n in counts.items() if n or k != "vanished")
        return f"[job-event cluster={cluster} event=summary {text}] {END}"
    job_id = str(t.get("id") or "")
    words = str(t.get("state") or "").split()  # "CANCELLED by 1000" -> CANCELLED
    code = job.get("exit") or "-"
    if (
        t.get("event") not in EVENTS
        or not JOB_ID.fullmatch(job_id)
        or not words
        or not STATE.fullmatch(words[0])
        or not (code == "-" or EXIT.fullmatch(str(code)))
    ):
        return None
    spent = job.get("elapsed_s")
    elapsed = "-"
    if type(spent) is int and spent >= 0:
        elapsed = f"{spent // 3600}:{spent % 3600 // 60:02d}:{spent % 60:02d}"
    return (
        f"[job-event cluster={cluster} id={job_id} event={t['event']} state={words[0]} "
        f"exit={code} elapsed={elapsed}] {END}"
    )


def count_line(ref: str) -> None:
    """One more line for `ref`, shared by every process; RateLimited when the hour is full."""
    rates.take_named("cluster-jobs.notify", ref, PER_AGENT, WINDOW_S)


class Notifier:
    def __init__(
        self,
        cfg: Config,
        store: Any,
        send: Callable[..., Any],
        log: Any,
        limit: Callable[[str], None] = count_line,
    ) -> None:
        """`send(ref, text, expect_since=, enter=, force=)`: `agents.send`, the actor bound."""
        self.cfg, self.store, self.send = cfg, store, send
        self.log, self.limit = log, limit

    def deliver(
        self, transitions: list[dict], view: dict, facts: Mapping[str, AgentFacts]
    ) -> list[dict]:
        """Send what is wanted; returns what was sent or skipped, and why."""
        if not transitions or not self._first_time(view.get("rev")):
            return []
        jobs = {j["key"]: j for j in view.get("jobs", [])}
        out = []
        for t in transitions:
            job = jobs.get(t.get("key"), {})
            if not (self.cfg.notify_agent or t.get("notify") or job.get("notify")):
                continue
            rec = facts.get(t.get("tracked_by") or "") or facts.get(t.get("agent") or "")
            if rec is None:
                continue
            why = self._send(t, job, rec)
            out.append(
                {
                    "ref": rec.ref,
                    "key": t.get("key"),
                    "event": t.get("event"),
                    "sent": why is None,
                    "why": why or "sent",
                }
            )
            if why:
                self.log.info("job event for %s not sent: %s", rec.ref, why)
        return out

    def _first_time(self, rev: str | None) -> bool:
        """False for a view whose events were handled before, also before a restart."""
        if rev is None:
            return True
        first = []

        def change(data: dict) -> dict | None:
            # not "rev": the store keeps its own counter under that name
            if data.get("view_rev") == rev:
                first.append(False)
                return None
            return {**data, "view_rev": rev}

        write_store(self.store, change)
        return not first

    def _send(self, t: Mapping[str, Any], job: Mapping[str, Any], rec: AgentFacts) -> str | None:
        if rec.state in BLOCKED:
            return f"the agent is {rec.state}"
        if rec.question:
            return "the agent has a question open"
        if not rec.main:
            return "a subagent takes no messages"
        text = message(t, job)
        if text is None:
            return "a field of the job did not validate"
        try:
            self.limit(rec.ref)
        except RateLimited:
            return f"already {PER_AGENT} messages in the last hour"
        try:
            self.send(rec.ref, text, expect_since=rec.state_since or None, enter=True, force=False)
        except (OrberadError, OSError) as exc:
            return str(exc)[:160]
        return None
