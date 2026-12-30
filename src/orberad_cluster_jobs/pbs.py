"""PBS: the JSON of `qstat -f -F json`, of the waiting and running jobs and of the finished ones."""

from __future__ import annotations

import json
import re
from typing import Any

from . import norm
from .settings import Cluster
from .slurm import Output, Parsed, bad_row, cap_jobs, command_failed, ended_before, split_output

__all__ = ["Parsed", "parse_fill", "parse_poll"]

# letter -> (the word shown, state class); "F" and "X" go by the exit status
_STATES = {
    "Q": ("QUEUED", "pending"),
    "H": ("HELD", "pending"),
    "W": ("WAITING", "pending"),
    "T": ("TRANSIT", "pending"),
    "R": ("RUNNING", "running"),
    "E": ("EXITING", "running"),
    "B": ("ARRAY_RUNNING", "running"),
    "M": ("MOVED", "other"),
    "S": ("SUSPENDED", "other"),
    "U": ("USER_SUSPENDED", "other"),
}
_ID = re.compile(r"([0-9]{1,12}(?:\[[0-9]{0,7}\])?)(?:\.[A-Za-z0-9.-]{1,64})?")
_PATH_CAP = 1000


def _table(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _whole(value: Any) -> int | None:
    try:
        number = int(str(value).strip())
    except ValueError:
        return None
    return number if -(10**9) < number < 10**9 else None


def _word(value: Any, cap: int = 120) -> str | None:
    return None if value is None else norm.tidy(str(value), cap)


def _file(value: Any) -> str | None:
    """`host:/path` -> `/path`."""
    path = _word(value, _PATH_CAP)
    return re.sub(r"^[^/:]*:(?=/)", "", path) if path else None


def _variable(listed: Any, name: str) -> str | None:
    """One variable of `Variable_List`; the others are never looked at."""
    if isinstance(listed, dict):
        value = listed.get(name)
        return value if isinstance(value, str) else None
    found = re.search(rf"(?:^|,){name}=((?:\\.|[^,\\])*)", str(listed or ""))
    return re.sub(r"\\(.)", r"\1", found[1]) if found else None


def _nodes(value: Any) -> str | None:
    """ "node01/0*8+node02/0*8" -> "node01,node02"."""
    hosts = [part.split("/")[0] for part in (_word(value, 2000) or "").split("+")]
    return norm.tidy(",".join(dict.fromkeys(h for h in hosts if h)), 300)


def _resources(row: dict) -> dict:
    """cpus, gpus and nodes from `Resource_List`, mostly of its `select` chunks."""
    asked = _table(row.get("Resource_List"))
    cpus = gpus = chunks = 0
    for part in str(asked.get("select") or "").split("+"):
        words = part.split(":")
        count = _whole(words[0]) if words[0].isdigit() else 1
        values = dict(w.split("=", 1) for w in words if "=" in w)
        if part:
            chunks += count or 0
            cpus += (count or 0) * (_whole(values.get("ncpus")) or 0)
            gpus += (count or 0) * (_whole(values.get("ngpus")) or 0)
    return {
        "cpus": cpus or _whole(asked.get("ncpus")),
        "gpus": gpus or _whole(asked.get("ngpus")) or 0,
        "nodes": _whole(asked.get("nodect")) or chunks or None,
        "mem": _word(asked.get("mem"), 20),
        "limit_s": norm.seconds(_word(asked.get("walltime"))),
    }


def _efficiency(row: dict) -> dict | None:
    used = _table(row.get("resources_used"))
    if not used:
        return None
    asked = _resources(row)
    wall = norm.seconds(_word(used.get("walltime")))
    cput = norm.seconds(_word(used.get("cput")))
    spent = (wall or 0) * (asked["cpus"] or 0)
    return {
        "cpu_pct": round(100 * cput / spent, 1) if cput is not None and spent else None,
        "mem_peak": _word(used.get("mem"), 20),
        "mem_req": asked["mem"],
        "elapsed_s": wall,
        "limit_s": asked["limit_s"],
    }


def _state(row: dict) -> tuple[str, str]:
    letter = _word(row.get("job_state"), 2) or "?"
    status = _whole(row.get("Exit_status"))
    if letter in ("F", "X"):
        if status is None:  # ended without ever running: deleted while waiting
            return ("CANCELLED", "cancelled") if letter == "F" else ("COMPLETED", "done")
        return ("COMPLETED", "done") if status == 0 else ("FAILED", "failed")
    return _STATES.get(letter, (letter, "other"))


def _array(job: dict, row: dict) -> None:
    parent, task = norm.split_id(job["id"])
    job.update(array_parent=parent, array_task=task)
    spec = _word(row.get("array_indices_submitted"), 200)
    if task == "[]" and spec:
        job.update(array_task=f"[{spec}]", array_n=norm.array_n(spec))


def _times(job: dict, row: dict, tz: str) -> None:
    def when(*keys: str) -> str | None:
        return next((t for t in (norm.iso(row.get(k), tz) for k in keys) if t), None)

    used = _table(row.get("resources_used"))
    job["submit"] = when("ctime", "qtime")
    job["elapsed_s"] = norm.seconds(_word(used.get("walltime")))
    if job["state_class"] == "pending":
        estimated = _table(row.get("estimated")).get("start_time")
        job["eta"] = norm.iso(estimated or row.get("estimated.start_time"), tz)
        return
    job["start"] = when("stime")
    if job["state_class"] == "running":
        if job["limit_s"] is not None and job["elapsed_s"] is not None:
            job["left_s"] = max(0, job["limit_s"] - job["elapsed_s"])
    else:
        job["end"] = when("obittime", "mtime")


def _job(job_id: str, row: dict, cluster: Cluster) -> dict:
    queue = _word(row.get("queue"))
    job = norm.blank(cluster.queues.get(queue or "", cluster.name), job_id)
    state, state_class = _state(row)
    comment = row.get("comment")
    listed = row.get("Variable_List")
    status = _whole(row.get("Exit_status"))
    code = None if status is None or state_class in ("pending", "running") else f"{status}:0"
    job.update(
        state=state,
        state_class=state_class,
        queue=queue,
        account=_word(row.get("Account_Name")),
        name=norm.clean(str(row.get("Job_Name") or ""), 200),
        workdir=_word(_variable(listed, "PBS_O_WORKDIR"), _PATH_CAP),
        token=norm.find_token(_variable(listed, "ORBERAD_JOB_TOKEN")),
        stdout=_file(row.get("Output_Path")),
        stderr=_file(row.get("Error_Path")),
        dependency=norm.clean(str(row.get("depend") or ""), 300),
        nodelist=_nodes(row.get("exec_host")),
        exit=code,
        exit_ok=norm.exit_ok(code),
        **_resources(row),
    )
    if state_class == "pending" and comment:
        job["reason"] = norm.clean(str(comment), 120)
    _times(job, row, cluster.timezone)
    _array(job, row)
    if state_class in ("done", "failed"):
        job["efficiency"] = _efficiency(row)
    return job


def _document(lines: list[str]) -> dict | None:
    """The `Jobs` of a JSON answer; {} for no output, None for output that is not such JSON."""
    text = "\n".join(lines).strip()
    if not text:
        return {}
    start = text.find("{")  # a login banner may stand before it
    try:
        # strict=False: qstat writes control characters of variables as they are
        jobs = json.loads(text[max(start, 0) :], strict=False).get("Jobs", {})
    except (ValueError, AttributeError, RecursionError):
        return None
    return jobs if isinstance(jobs, dict) else None


def _jobs(rows: dict, user: str, cluster: Cluster) -> tuple[list[dict], int]:
    jobs, bad = [], 0
    for number, (full_id, row) in enumerate(rows.items(), 1):
        found = _ID.fullmatch(str(full_id))
        job_id = found[1] if found else f"row{number}"
        row_user = str(_table(row).get("Job_Owner") or "").split("@")[0]
        if isinstance(row, dict) and row_user != user:
            continue
        try:
            if not found or not isinstance(row, dict):
                raise ValueError
            jobs.append(_job(job_id, row, cluster))
        except (ValueError, TypeError, OverflowError):
            jobs.append(bad_row(cluster.name, job_id, repr(row)[:2000], "not a job of qstat"))
            bad += 1
    return jobs, bad


def _live_failed(found: Output) -> tuple[dict, str]:
    """The waiting and running jobs, or why they cannot be known."""
    failed = command_failed(found.codes, "list", "qselect")
    if failed:
        return {}, failed
    if not found.user or len(found.sections) < 2:
        return {}, "qstat gave no complete answer"
    rows = _document(found.section(0))
    if "full" not in found.codes:  # no ids were listed
        return (rows or {}), ""
    if not rows:  # None or nothing, although there are jobs
        return {}, command_failed(found.codes, "full", "qstat") or "qstat gave no usable JSON"
    return rows, ""


def parse_poll(
    out: bytes, cluster: Cluster, now: float, history_hours: int, max_jobs: int
) -> Parsed:
    found = split_output(out)
    rows, failed = _live_failed(found)
    if failed:
        return Parsed([], [], truncated=found.cut, failed=failed, history_ok=False)
    jobs, bad = _jobs(rows, found.user, cluster)
    parsed = Parsed(jobs, [], bad, found.cut)
    _history(found, cluster, parsed, now, history_hours)
    parsed.jobs, capped = cap_jobs(parsed.jobs, max_jobs)
    parsed.truncated = parsed.truncated or capped
    return parsed


def _history(found: Output, cluster: Cluster, parsed: Parsed, now: float, hours: int) -> None:
    said = command_failed(found.codes, "hlist", "qselect -x")
    if not said and found.codes.get("hfull", 0) != 0:
        said = command_failed(found.codes, "hfull", "qstat -x")
    rows = _document(found.section(1))
    if rows is None:
        said = said or "qstat -x gave no usable JSON"
        text = "\n".join(found.section(1))
        parsed.jobs.append(bad_row(cluster.name, "history", text, said))
        parsed.parse_errors += 1
    if said:
        parsed.errors.append(said)
        parsed.history_ok = False
    jobs, bad = _jobs(rows or {}, found.user, cluster)
    listed = {job["id"] for job in parsed.jobs}
    parsed.jobs += [
        job for job in jobs if job["id"] not in listed and not ended_before(job, now, hours)
    ]
    parsed.parse_errors += bad


def parse_fill(out: bytes, tz: str) -> dict:
    """{"stdout", "stderr", "efficiency"} of the one job in the output of `qstat -x -f -F json`."""
    rows = _document(out.decode("utf-8", errors="replace").split("\n")) or {}
    row = _table(next(iter(rows.values()), None))
    return {
        "stdout": _file(row.get("Output_Path")),
        "stderr": _file(row.get("Error_Path")),
        "efficiency": _efficiency(row),
    }
