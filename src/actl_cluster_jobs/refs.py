"""`@job:<cluster>/<id>` in a person's message: the job's facts, from the cached view."""

from __future__ import annotations

from agentctl_core.kernel import redact
from agentctl_core.kernel.errors import NotFound

from . import runtime, service

INSTRUCTION = (
    "A cluster job of this person. Read it with the tool cluster-jobs_job before you act on it; "
    "the plugin only reads jobs, it cannot change them."
)
# the job's own paths are shown; its command, comment, note and token are not
FIELDS = (
    "key", "name", "state", "reason", "queue", "account", "nodes", "cpus", "gpus", "mem",
    "limit_s", "left_s", "elapsed_s", "submit", "start", "end", "eta", "exit", "workdir",
    "stdout",
)  # fmt: skip
TEXT_MAX = 4000


def resolve(ident: str) -> dict:
    """`core.refs`: asked with 2 s to answer, so only what this machine already has."""
    if not runtime.configured():
        raise NotFound("no cluster configured")
    found = runtime.backend().last()
    job = service.find(found, ident) if found else None
    if job is None:
        raise NotFound(f"unknown job {ident}")
    lines = [f"{key}: {job[key]}" for key in FIELDS if job.get(key) not in (None, "")]
    if job.get("agent"):
        lines.append(f"submitted by: {job['agent']['ref']} ({job['agent']['via']})")
    if job.get("tasks"):
        lines.append(f"tasks: {job.get('array_n')}")
    return {
        "label": f"{job['key']} {job.get('state') or ''}".strip(),
        "instruction": INSTRUCTION,
        "text": redact.text("\n".join(lines))[:TEXT_MAX],
    }
