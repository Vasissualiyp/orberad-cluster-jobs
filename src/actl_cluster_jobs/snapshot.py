"""A snapshot file of a Slurm queue, read when the live poll fails.

One job a line, 8 fields: `id|name|partition|state|elapsed|start|reason|account` (the queue) or
`id|name|partition|state|elapsed|exit|end|account` (the accounting). The first line may be
`# generated <epoch>`.
"""

from __future__ import annotations

import re

from . import norm
from .settings import Cluster
from .slurm import Parsed, bad_row

_HEAD = re.compile(r"# generated ([0-9]{1,11})(?:\.[0-9]*)?\s*")
_ID = re.compile(r"[0-9]{1,12}(_([0-9]{1,7}|\[[0-9,:%.-]{1,200}\]))?")


def _row(line: str, cluster: Cluster) -> dict | None:
    job_id, _, rest = line.partition("|")
    parts = rest.rsplit("|", 6)  # a name may hold "|"
    if len(parts) != 7 or not _ID.fullmatch(job_id.strip()):
        return None
    name, partition, state, elapsed, sixth, seventh, account = parts
    words = state.split()
    past = re.fullmatch(r"[0-9]+:[0-9]+", sixth.strip())
    code = past[0] if past else None
    word = norm.tidy(words[0].rstrip("+"), 40) if words else None
    job = norm.blank(cluster.name, job_id.strip())
    parent, task = norm.split_id(job["id"])
    job.update(
        source="snapshot",
        array_parent=parent,
        array_task=task,
        array_n=norm.array_n(task) if task and task.startswith("[") else None,
        state=word or "UNKNOWN",
        state_class=norm.state_class(word, code),
        queue=norm.tidy(partition, 120),
        account=norm.tidy(account, 120),
        name=norm.clean(name, 200),
        elapsed_s=norm.seconds(elapsed),
    )
    if past:
        job.update(exit=code, exit_ok=norm.exit_ok(code), end=norm.iso(seventh, cluster.timezone))
        return job
    # the seventh field is squeue's "%R": the nodes of a running job, else why it waits
    said = "" if seventh.strip() in ("", "None") else seventh.strip()
    if job["state_class"] == "running":
        job.update(nodelist=norm.tidy(said, 300), start=norm.iso(sixth, cluster.timezone))
    else:
        when = "eta" if job["state_class"] == "pending" else "start"
        job["reason"] = norm.clean(said.removeprefix("(").removesuffix(")"), 120)
        job[when] = norm.iso(sixth, cluster.timezone)
    return job


def parse_snapshot(text: bytes, cluster: Cluster, now: float) -> Parsed:
    """The jobs of the file. A line that does not start with a job id is passed over; a job the
    queue lists is not taken again from the accounting."""
    jobs, bad = [], 0
    for number, line in enumerate(text.decode("utf-8", errors="replace").split("\n"), 1):
        if not _ID.fullmatch(line.partition("|")[0].strip()):
            continue
        job = _row(line, cluster)
        if job is None:
            job = bad_row(cluster.name, f"line{number}", line, "not a line of a snapshot")
            bad += 1
        jobs.append(job)
    found: dict[str, dict] = {}
    for job in sorted(jobs, key=lambda j: j["exit"] is not None):
        found.setdefault(job["id"], job)
    return Parsed(list(found.values()), [], bad, history_ok=False)


def snapshot_age_s(text: bytes, now: float) -> int | None:
    found = _HEAD.fullmatch(text.split(b"\n", 1)[0].decode("ascii", errors="replace"))
    return max(0, int(now - int(found[1]))) if found else None
