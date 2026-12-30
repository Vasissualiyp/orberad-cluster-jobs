"""The invented answers of the fixture clusters, in the formats of Slurm, PBS and `ps`.

`t` is the number of seconds the fixture clock has moved since `FIXED_START`: job 1001 ends at
600 and job 1004 starts at 300. Every line here is made up.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from .commands import MARK, RC_MARK, USER_MARK

FIXED_START: float = 1_900_000_000.0
ENDS_1001 = 600
STARTS_1004 = 300
LOCAL_ROOT = "/home/alice/src"
REMOTE_ROOT = "/scratch/alice"
FOLDERS = ("demo-project", "docs", "sample-app")
STAMP = "aj-00f1a2"
HOSTILE_NAME = "<img src=x onerror=alert(1)>"
ANSI_NAME = "\x1b[31mdemo-red\x1b[0m"
BIDI_NAME = "demo\u202egnp.exe"
PIPED_NAME = "demo|~|run"
LONG_NAME = "demo-" + "x" * 295
# not UTF-8 once `_BYTE` is put back as one byte
_BYTE = "@BYTE@"
SECRET = "fixture-not-a-secret"  # noqa: S105 - must never reach a view

_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def stamp(offset: float) -> str:
    """A Slurm time, `offset` seconds after the fixture start."""
    return datetime.fromtimestamp(FIXED_START + offset, UTC).strftime("%Y-%m-%dT%H:%M:%S")


def ctime(offset: float) -> str:
    """A PBS time; the names do not follow the locale."""
    d = datetime.fromtimestamp(FIXED_START + offset, UTC)
    return f"{_DAYS[d.weekday()]} {_MONTHS[d.month - 1]} {d.day} {d:%H:%M:%S} {d.year}"


def span(seconds: float) -> str:
    seconds = max(0, int(seconds))
    days, rest = divmod(seconds, 86400)
    text = f"{rest // 3600}:{rest % 3600 // 60:02d}:{rest % 60:02d}"
    return f"{days}-{text}" if days else text


def workdir(folders: list[str], number: int) -> str:
    """The cluster directory that matches the local folder of a fixture agent."""
    return f"{REMOTE_ROOT}/{folders[number % len(folders)]}"


def _poll(sections: list[tuple[list[str], str]]) -> bytes:
    """Sections of (rows, command word): each with its exit code, the marker between them."""
    lines: list[str] = []
    for number, (rows, word) in enumerate(sections):
        if number:
            lines.append(MARK)
        lines += [*rows, f"{RC_MARK} {word} 0"]
    return ("\n".join(lines) + "\n").encode().replace(_BYTE.encode(), b"\xff")


def _queue_row(
    job_id: str,
    state: str,
    name: str,
    folder: str,
    *,
    submit: float = -3000,
    start: float | None = None,
    t: float = 0,
    reason: str = "None",
    dependency: str = "",
    comment: str = "(null)",
) -> str:
    parent, _, task = job_id.partition("_")
    running = start is not None
    fields = [
        job_id,
        parent,
        task or "N/A",
        state,
        reason,
        "part1",
        "acct-a",
        "normal",
        "1",
        "32",
        "gres/gpu:1" if job_id == "1001" else "N/A",
        "64G",
        "1-00:00:00",
        span(86400 - (t - start)) if running else "1-00:00:00",
        span(t - start) if running else "0:00",
        stamp(submit),
        stamp(start) if running else "N/A",
        dependency,
        "node[01-02]" if running else "",
        comment,
        name,
        folder,
    ]
    return "|~|".join(fields)


def _queue(t: float, folders: list[str]) -> list[str]:
    a, b, c = (workdir(folders, n) for n in range(3))
    rows = []
    if t < ENDS_1001:
        rows.append(_queue_row("1001", "RUNNING", "demo-run", a, start=-1800, t=t, comment=STAMP))
    rows.append(_queue_row("1002", "PENDING", "demo-train", a, reason="Priority"))
    rows.append(_queue_row("1003", "PENDING", "demo-sweep", b, submit=-3500, reason="Resources"))
    if t < STARTS_1004:
        rows.append(_queue_row("1004", "PENDING", "demo-plot", a, reason="Priority"))
    else:
        rows.append(_queue_row("1004", "RUNNING", "demo-plot", a, start=STARTS_1004, t=t))
    rows += [
        _queue_row(
            "1005", "PENDING", "demo-merge", a, reason="Dependency", dependency="afterok:1001"
        ),
        _queue_row("1006", "PENDING", "demo-extra", c, reason="QOSMaxJobsPerUserLimit"),
        # one field short: the name is missing
        "|~|".join([*_queue_row("1007", "PENDING", "x", c).split("|~|")[:20], c]),
        _queue_row("1008", "PENDING", PIPED_NAME, c),
        _queue_row("1009", "PENDING", HOSTILE_NAME, c),
        _queue_row("1010", "PENDING", ANSI_NAME, c),
        _queue_row("1011", "PENDING", BIDI_NAME, c),
        _queue_row("1012", "PENDING", LONG_NAME, c),
        _queue_row("1013", "PENDING", "demo-noted", c, comment="note aj-0b1c2d"),
        _queue_row("1014", "PENDING", f"demo-{_BYTE}-run", c),
        _queue_row("1015", "REQUEUE_FED_X", "demo-odd", c),
        _queue_row("2001_[4-20]", "PENDING", "demo-array", b, reason="Priority"),
    ]
    rows += [
        _queue_row(f"2001_{n}", "RUNNING", "demo-array", b, start=-600, t=t) for n in (1, 2, 3)
    ]
    return rows


def _past_row(
    job_id: str, state: str, code: str, name: str, folder: str, end: float, elapsed: int = 3600
) -> str:
    fields = [
        job_id,
        job_id,
        state,
        code,
        "part1",
        "acct-a",
        "normal",
        "1",
        "32",
        "billing=32,cpu=32,mem=64G,node=1",
        "1-00:00:00",
        span(elapsed),
        stamp(end - elapsed - 600),
        stamp(end - elapsed),
        stamp(end),
        name,
        folder,
    ]
    return "|~|".join(fields)


def _past(t: float, folders: list[str]) -> list[str]:
    a, b = workdir(folders, 0), workdir(folders, 1)
    rows = [
        _past_row("1101", "COMPLETED", "0:0", "demo-prep", a, -7200),
        _past_row("1102", "FAILED", "1:0", "demo-eval", a, -5400),
        _past_row("1103", "OUT_OF_MEMORY", "0:9", "demo-big", b, -4000),
        _past_row("1104", "TIMEOUT", "0:0", "demo-slow", b, -3900),
        _past_row("1105", "CANCELLED by 1000", "0:0", "demo-stop", b, -3800),
        # squeue still lists it: not a finished job
        _past_row("1002", "PENDING", "0:0", "demo-train", a, -3000),
    ]
    if t >= ENDS_1001:
        rows.append(
            _past_row("1001", "COMPLETED", "0:0", "demo-run", a, ENDS_1001, ENDS_1001 + 1800)
        )
    return rows


def slurm_poll(t: float, folders: list[str]) -> bytes:
    starts = [f"1002|~|{stamp(900)}|~|node01|~|Priority", "1003|~|N/A|~||~|Resources"]
    return _poll([(_queue(t, folders), "squeue"), (starts, "start"), (_past(t, folders), "sacct")])


def slurm_fill(job_id: str, folders: list[str]) -> bytes:
    folder = workdir(folders, 0)
    scontrol = (
        f"JobId={job_id} JobName=demo-prep TimeLimit=1-00:00:00 "
        f"StdErr={folder}/{job_id}.err StdOut={folder}/{job_id}.out WorkDir={folder}"
    )
    steps = [
        f"{job_id}|~|12:00:00|~|115200|~||~|64G|~|32|~|1:00:00|~|COMPLETED",
        f"{job_id}.batch|~|12:00:00|~|115200|~|2048000K|~||~|32|~|1:00:00|~|COMPLETED",
        f"{job_id}.extern|~|00:00.001|~|115200|~|900K|~||~|32|~|1:00:00|~|COMPLETED",
    ]
    return ("\n".join([scontrol, MARK, *steps]) + "\n").encode()


def _pbs(
    state: str,
    name: str,
    folder: str,
    *,
    queue: str = "batchq",
    owner: str = "alice",
    token: str = "",
    **more: object,
) -> dict:
    variables = {"PBS_O_WORKDIR": folder, "SECRET_TOKEN": SECRET}
    if token:
        variables["ORBERAD_JOB_TOKEN"] = token
    return {
        "Job_Name": name,
        "Job_Owner": f"{owner}@login.example.com",
        "job_state": state,
        "queue": queue,
        "Account_Name": "acct-b",
        "Resource_List": {"select": "1:ncpus=8:ngpus=1", "nodect": 1, "walltime": "24:00:00"},
        "ctime": ctime(-3000),
        "Output_Path": f"login.example.com:{folder}/{name}.out",
        "Error_Path": f"login.example.com:{folder}/{name}.err",
        "Variable_List": variables,
        **more,
    }


def _used(seconds: int) -> dict:
    return {"walltime": span(seconds), "cput": span(seconds * 6), "mem": "4096mb"}


def _live(t: float, folders: list[str]) -> dict:
    a, b = workdir(folders, 0), workdir(folders, 2)
    running = {"stime": ctime(-900), "resources_used": _used(int(t) + 900)}
    jobs = {
        "3101": _pbs(
            "Q",
            "demo-queued",
            a,
            comment="Not running: insufficient resources",
            estimated={"start_time": ctime(1200)},
        ),
        "3102": _pbs("H", "demo-held", a),
        "3103": _pbs(
            "R",
            "demo-pbs-run",
            a,
            token="aj-0c1d2e",  # noqa: S106
            exec_host="node01/0*8",
            **running,
        ),
        "3104": _pbs("E", "demo-leaving", b, **running),
        "3105": _pbs("Z", "demo-unknown", b),
        "3106": _pbs("R", "demo-gpu", b, queue="gpuq", **running),
        "3107": _pbs("R", "not-mine", b, owner="user2", **running),
        "3001[]": _pbs("B", "demo-batch", a, array_indices_submitted="1-4", **running),
        "3001[1]": _pbs("R", "demo-batch", a, **running),
        "3001[2]": _pbs("R", "demo-batch", a, **running),
    }
    return {"Jobs": {f"{key}.pbs1": value for key, value in jobs.items()}}


def _finished(folders: list[str]) -> dict:
    a = workdir(folders, 0)
    jobs = {
        number: _pbs(
            "F",
            name,
            a,
            stime=ctime(-7200),
            obittime=ctime(-3600),
            resources_used=_used(3600),
            Exit_status=status,
        )
        for number, name, status in (("3201", "demo-done", 0), ("3202", "demo-killed", 271))
    }
    return {"Jobs": {f"{key}.pbs1": value for key, value in jobs.items()}}


def pbs_poll(t: float, folders: list[str]) -> bytes:
    lines = [
        f"{USER_MARK} alice",
        f"{RC_MARK} list 0",
        json.dumps(_live(t, folders), indent=1),
        f"{RC_MARK} full 0",
        MARK,
        f"{RC_MARK} hlist 0",
        json.dumps(_finished(folders), indent=1),
        f"{RC_MARK} hfull 0",
    ]
    return ("\n".join(lines) + "\n").encode()


# pid -> (state, command) of what node01 still has; 4004 is gone
_PROCESSES = {
    4001: ("Sl", "python train.py --config demo"),
    4002: ("S", "python serve.py"),
    4003: ("Z", "[python] <defunct>"),
}
PROCESS_STARTED = -3600


def ps(t: float, pids: list[int]) -> bytes:
    rows = [
        f"{pid:>7} {int(t) - PROCESS_STARTED:>7} {state:<4} 98.0 204800 {args}"
        for pid, (state, args) in _PROCESSES.items()
        if pid in pids
    ]
    return "".join(row + "\n" for row in rows).encode()
