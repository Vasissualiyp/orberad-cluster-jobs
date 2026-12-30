"""Slurm: the rows of `squeue`, `squeue --start` and `sacct`, and one job's `scontrol` fill.

Also what the other parsers share: `Parsed`, the sections of a poll output and the row cap.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from . import norm
from .commands import CUT_MARK, MARK, RC_MARK, USER_MARK
from .settings import Cluster

SEP = "|~|"
SQUEUE_FIELDS = 22
SACCT_COUNT = 17
_ROW_START = re.compile(r"[0-9]+[0-9_+\[\],:%-]*\|~\|")
_ID = re.compile(r"[0-9]{1,12}(\+[0-9]{1,4})?(_([0-9]{1,7}|\[[0-9,:%.-]{1,200}\]))?")
_PATH_CAP = 1000


@dataclass
class Parsed:
    jobs: list[dict]
    errors: list[str]
    parse_errors: int = 0
    truncated: bool = False
    failed: str = ""  # why the live list is not to be believed; the poll then counts as failed
    history_ok: bool = True  # False: a job that is missing need not have vanished


@dataclass
class Output:
    """A poll output taken apart at the marker lines."""

    sections: list[list[str]] = field(default_factory=lambda: [[]])
    codes: dict[str, int] = field(default_factory=dict)
    user: str = ""
    cut: bool = False

    def section(self, number: int) -> list[str]:
        return self.sections[number] if number < len(self.sections) else []


def split_output(out: bytes) -> Output:
    found = Output()
    # only "\n" ends a line: a job name may hold other line breaks of Unicode
    for line in out.decode("utf-8", errors="replace").split("\n"):
        if line == MARK:
            found.sections.append([])
        elif line.startswith(RC_MARK + " "):
            words = line.split()
            if len(words) == 3 and words[2].isdigit():
                found.codes[words[1]] = int(words[2])
        elif line.startswith(USER_MARK + " "):
            found.user = line[len(USER_MARK) + 1 :].strip()
        elif line == CUT_MARK:
            found.cut = True
        else:
            found.sections[-1].append(line)
    return found


def command_failed(codes: Mapping[str, int], word: str, program: str) -> str:
    """Empty when the command ended well; else why its output cannot be used."""
    code = codes.get(word)
    if code == 0:
        return ""
    if code is None:
        return f"{program} gave no complete answer"
    if code == 127:
        return f"{program} not found on the login node"
    return f"{program} failed (exit {code})"


def bad_row(cluster: str, job_id: str, raw: str, why: str) -> dict:
    job = norm.blank(cluster, job_id)
    job.update(parse_error=why, raw=norm.clean(raw, 500))
    return job


def ended_before(job: Mapping, now: float, history_hours: int) -> bool:
    end = norm.epoch(job.get("end"))
    return end is not None and end < now - history_hours * 3600


def cap_jobs(jobs: list[dict], max_jobs: int) -> tuple[list[dict], bool]:
    """At most `max_jobs`: running first, then pending, then the newest ended; order kept."""
    if len(jobs) <= max_jobs:
        return jobs, False

    def rank(number: int) -> tuple[int, float]:
        job = jobs[number]
        first = {"running": 0, "pending": 1, "other": 2}.get(job["state_class"], 3)
        return first, -(norm.epoch(job["end"]) or 0.0)

    kept = sorted(sorted(range(len(jobs)), key=rank)[:max_jobs])
    return [jobs[number] for number in kept], True


def _word(text: str, cap: int = 120) -> str | None:
    found = norm.tidy(text, cap)
    return None if found in (None, "N/A", "(null)", "None") else found


def _free(text: str, cap: int) -> str | None:
    return None if _word(text) is None else norm.clean(text, cap)


def _number(text: str) -> int | None:
    text = text.strip()
    return int(text) if re.fullmatch(r"[0-9]{1,9}", text) else None


def _split_row(line: str, count: int) -> list[str] | None:
    """`count` fields; the two last are a name, which may hold the separator, and a path."""
    parts = line.split(SEP, count - 2)
    if len(parts) != count - 1 or SEP not in parts[-1]:
        return None
    return parts[:-1] + parts[-1].rsplit(SEP, 1)


def _rows(lines: list[str]) -> list[str]:
    """The rows of squeue; a line break inside a name or comment is joined back."""
    rows: list[str] = []
    for line in lines:
        if not line.strip():
            continue
        unfinished = bool(rows) and rows[-1].count(SEP) < SQUEUE_FIELDS - 1
        if unfinished and not _ROW_START.match(line):
            rows[-1] += " " + line
        else:
            rows.append(line)
    return rows


def _array(job: dict) -> None:
    parent, task = norm.split_id(job["id"])
    job.update(array_parent=parent, array_task=task)
    if task and task.startswith("["):
        job["array_n"] = norm.array_n(task)


def _stdout(job: dict) -> None:
    if job["workdir"] and "[" not in job["id"]:
        job["stdout"] = f"{job['workdir']}/slurm-{job['id']}.out"


def _queue_row(parts: list[str], cluster: Cluster) -> dict:
    (job_id, _, _, state, reason, partition, account, qos, nodes, cpus, gres, mem) = parts[:12]
    (limit, left, used, submit, start, dependency, nodelist, comment, name, workdir) = parts[12:]
    job = norm.blank(cluster.name, job_id.strip())
    state = norm.tidy(state, 40) or "UNKNOWN"
    job.update(
        state=state,
        state_class=norm.state_class(state),
        reason=_free(reason, 120),
        queue=_word(partition),
        account=_word(account),
        qos=_word(qos),
        nodes=_number(nodes),
        cpus=_number(cpus),
        # squeue names the GPUs of one node
        gpus=norm.gpus(gres) * max(_number(nodes) or 1, 1),
        mem=_word(mem, 20),
        limit_s=norm.seconds(limit),
        submit=norm.iso(submit, cluster.timezone),
        dependency=_free(dependency, 300),
        nodelist=_word(nodelist, 300),
        comment=_free(comment, 300),
        token=norm.find_token(comment),
        name=norm.clean(name, 200),
        workdir=_word(workdir, _PATH_CAP),
    )
    if job["state_class"] == "pending":
        job["eta"] = norm.iso(start, cluster.timezone)
    else:
        job.update(
            start=norm.iso(start, cluster.timezone),
            elapsed_s=norm.seconds(used),
            left_s=norm.seconds(left),
        )
    _array(job)
    _stdout(job)
    return job


def _queue(lines: list[str], cluster: Cluster) -> tuple[list[dict], int]:
    jobs, bad = [], 0
    for number, line in enumerate(_rows(lines), 1):
        parts = _split_row(line, SQUEUE_FIELDS)
        first = line.split(SEP, 1)[0].strip()
        if parts is not None and _ID.fullmatch(first):
            jobs.append(_queue_row(parts, cluster))
        else:
            job_id = first if _ID.fullmatch(first) else f"row{number}"
            jobs.append(bad_row(cluster.name, job_id, line, "not a row of squeue"))
            bad += 1
    return jobs, bad


def _estimates(lines: list[str], jobs: list[dict], tz: str) -> None:
    pending = {job["id"]: job for job in jobs if job["state_class"] == "pending"}
    for line in lines:
        parts = line.split(SEP, 3)
        job = pending.get(parts[0].strip())
        if job is None or len(parts) != 4:
            continue
        job["eta"] = norm.iso(parts[1], tz) or job["eta"]
        job["reason"] = job["reason"] or _free(parts[3], 120)


def _past_row(parts: list[str], cluster: Cluster) -> dict:
    (job_id, _, state, code, partition, account, qos, nodes, cpus, tres) = parts[:10]
    (limit, elapsed, submit, start, end, name, workdir) = parts[10:]
    job = norm.blank(cluster.name, job_id.strip())
    words = (norm.tidy(state, 60) or "UNKNOWN").split()
    state = words[0].rstrip("+")
    code = _word(code, 20)
    mem = re.search(r"(?:^|,)mem=([^,]+)", tres)
    job.update(
        state=state,
        state_class=norm.state_class(state, code),
        queue=_word(partition),
        account=_word(account),
        qos=_word(qos),
        nodes=_number(nodes),
        cpus=_number(cpus),
        gpus=norm.gpus(tres),
        mem=_word(mem[1], 20) if mem else None,
        limit_s=norm.seconds(limit),
        elapsed_s=norm.seconds(elapsed),
        submit=norm.iso(submit, cluster.timezone),
        start=norm.iso(start, cluster.timezone),
        end=norm.iso(end, cluster.timezone),
        exit=code,
        exit_ok=norm.exit_ok(code),
        name=norm.clean(name, 200),
        workdir=_word(workdir, _PATH_CAP),
    )
    _array(job)
    _stdout(job)
    return job


def _history(
    lines: list[str], cluster: Cluster, listed: set[str], now: float, hours: int
) -> tuple[list[dict], int]:
    """Jobs of sacct that ended lately and that squeue no longer shows."""
    jobs, bad = [], 0
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        first = line.split(SEP, 1)[0].strip()
        if "." in first or first in listed:  # a step, or still in the queue
            continue
        parts = _split_row(line, SACCT_COUNT)
        if parts is None or not _ID.fullmatch(first):
            job_id = first if _ID.fullmatch(first) else f"past{number}"
            jobs.append(bad_row(cluster.name, job_id, line, "not a row of sacct"))
            bad += 1
            continue
        job = _past_row(parts, cluster)
        ended = job["state_class"] not in ("pending", "running")
        if ended and not ended_before(job, now, hours):
            jobs.append(job)
    return jobs, bad


def parse_poll(
    out: bytes, cluster: Cluster, now: float, history_hours: int, max_jobs: int
) -> Parsed:
    found = split_output(out)
    failed = command_failed(found.codes, "squeue", "squeue")
    if failed:
        return Parsed([], [], truncated=found.cut, failed=failed, history_ok=False)
    jobs, bad = _queue(found.section(0), cluster)
    parsed = Parsed(jobs, [], bad, found.cut)
    for word, program in (("start", "squeue --start"), ("sacct", "sacct")):
        said = command_failed(found.codes, word, program)
        if said:
            parsed.errors.append(said)
            parsed.history_ok = False
    if found.codes.get("start") == 0:
        _estimates(found.section(1), jobs, cluster.timezone)
    if found.codes.get("sacct") == 0:
        listed = {job["id"] for job in jobs}
        past, bad = _history(found.section(2), cluster, listed, now, history_hours)
        jobs += past
        parsed.parse_errors += bad
    parsed.jobs, capped = cap_jobs(jobs, max_jobs)
    parsed.truncated = parsed.truncated or capped
    return parsed


def _value(line: str, key: str) -> str | None:
    """The last `key=` of a `scontrol -o` line: a job name before it could imitate one."""
    found = re.findall(rf"(?:^| ){key}=(.*?)(?= [A-Za-z][A-Za-z0-9_:/]*=|$)", line)
    return found[-1] if found else None


def _file(line: str, key: str) -> str | None:
    path = norm.tidy(_value(line, key), _PATH_CAP)
    return path if path and path.startswith("/") else None


def _efficiency(lines: list[str], limit: str | None) -> dict | None:
    rows = [line.split(SEP) for line in lines if line.count(SEP) == 7]
    main = next((r for r in rows if "." not in r[0]), None)
    batch = next((r for r in rows if r[0].endswith(".batch")), None)
    whole = main or batch
    if whole is None:
        return None
    used = norm.seconds(whole[1])
    had = _number(whole[2])
    peaks = [(_bytes(r[3]), r[3].strip()) for r in rows if _bytes(r[3]) is not None]
    return {
        "cpu_pct": round(100 * used / had, 1) if used is not None and had else None,
        "mem_peak": max(peaks)[1] if peaks else None,
        "mem_req": _word(whole[4], 20),
        "elapsed_s": norm.seconds(whole[6]),
        "limit_s": norm.seconds(limit),
    }


def _bytes(text: str) -> float | None:
    found = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([KMGT]?)", text.strip())
    if found is None:
        return None
    return float(found[1]) * 1024 ** "_KMGT".index(found[2] or "_")


def parse_fill(out: bytes, tz: str) -> dict:
    """{"stdout", "stderr", "efficiency"}; None for what is not there."""
    found = split_output(out)
    line = next((x for x in found.section(0) if x.startswith("JobId=")), "")
    return {
        "stdout": _file(line, "StdOut"),
        "stderr": _file(line, "StdErr"),
        "efficiency": _efficiency(found.section(1), _value(line, "TimeLimit")),
    }
