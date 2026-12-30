"""Long plain processes on interactive nodes: the rows of `ps` against the registered pids."""

from __future__ import annotations

import posixpath
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from . import norm
from .settings import Cluster

START_SLACK_S = 5
_CMD_COMPARED = 60
_PIDS_MAX = 100


@dataclass(frozen=True)
class PsRow:
    pid: int
    etimes: int
    stat: str
    pcpu: float
    rss_kb: int
    args: str


def parse_ps(out: bytes) -> dict[int, PsRow]:
    """pid -> row of `ps -o pid=,etimes=,stat=,pcpu=,rss=,args=`; other lines are passed over."""
    rows: dict[int, PsRow] = {}
    for line in out.decode("utf-8", errors="replace").split("\n"):
        words = line.split(None, 5)
        if len(words) < 5:
            continue
        try:
            row = PsRow(
                int(words[0]),
                int(words[1]),
                words[2],
                float(words[3]),
                int(words[4]),
                words[5] if len(words) > 5 else "",
            )
        except ValueError:
            continue
        rows[row.pid] = row
    return rows


def pids_arg(pids: Iterable[int]) -> str:
    """The argument of `ps_pids`: sorted, unique, at most 100 (ask in parts for more)."""
    found = sorted(set(pids))
    if not 0 < len(found) <= _PIDS_MAX or found[0] < 1 or found[-1] > 99_999_999:
        raise ValueError(f"need 1 to {_PIDS_MAX} process ids")
    return ",".join(str(int(pid)) for pid in found)


def job_id(entry: Mapping[str, Any]) -> str:
    """The id of a registered process: its own, else "<node>-<pid>"."""
    return str(entry.get("id") or f"{entry['host']}-{int(entry['pid'])}")


def _started(entry: Mapping[str, Any], cluster: Cluster) -> float | None:
    return norm.epoch(norm.iso(entry.get("started"), cluster.timezone))


def _command(text: str) -> str:
    return (norm.clean(text, 300) or "").removesuffix("…")[:_CMD_COMPARED]


def _is_it(entry: Mapping[str, Any], row: PsRow, cluster: Cluster, now: float) -> bool | None:
    """True: the registered process; False: the pid was reused; None: nothing to tell by."""
    started = _started(entry, cluster)
    cmd = _command(entry.get("cmd") or "")
    if started is None and not cmd:
        return None
    if started is not None and abs(now - row.etimes - started) <= START_SLACK_S:
        return True
    return bool(cmd) and _command(row.args).startswith(cmd)


def _base(entry: Mapping[str, Any], cluster: Cluster, row: PsRow | None) -> dict:
    job = norm.blank(cluster.name, job_id(entry))
    cmd = norm.clean(entry.get("cmd") or (row.args if row else None), 300)
    program = posixpath.basename(cmd.split()[0]) if cmd else None
    started = norm.iso(entry.get("started"), cluster.timezone)
    job.update(
        source="process",
        host=entry.get("host"),
        pid=int(entry["pid"]),
        cmd=cmd,
        name=norm.clean(entry.get("name") or program, 200),
        workdir=norm.tidy(entry.get("workdir"), 400),
        token=entry.get("token"),
        note=norm.clean(entry.get("note"), 300),
        project=entry.get("project"),
        nodelist=entry.get("host"),
        submit=started,
        start=started,
    )
    return job


def match(
    entry: Mapping[str, Any],
    rows: Mapping[int, PsRow] | None,
    cluster: Cluster,
    now: float,
    prev: dict | None,
) -> dict:
    """The job of a registered process. `rows` None: the node did not answer."""
    ended = prev is not None and prev["state_class"] == "done"
    if rows is None:
        if prev is not None:
            return {**prev, "source": "process" if ended else "cached"}
        job = _base(entry, cluster, None)
        job.update(state="UNKNOWN", source="cached", verified=False)
        return job
    if ended:  # a finished process stays finished, whoever has its pid now
        return {**prev, "source": "process"}
    row = rows.get(int(entry["pid"]))
    alive = row is not None and not row.stat.startswith("Z")
    same = _is_it(entry, row, cluster, now) if alive else False
    job = _base(entry, cluster, row if alive and same is not False else None)
    if same is not False:
        job.update(
            state="RUNNING",
            state_class="running",
            verified=same is True,
            elapsed_s=row.etimes,
            start=norm.iso(now - row.etimes),
            submit=job["submit"] or norm.iso(now - row.etimes),
        )
        return job
    # gone: how it ended is not known
    before = prev or {}
    job.update(
        state="COMPLETED",
        state_class="done",
        end=norm.iso(now),
        start=before.get("start") or job["start"],
        submit=job["submit"] or before.get("submit"),
        elapsed_s=before.get("elapsed_s"),
        cmd=job["cmd"] or before.get("cmd"),
        name=job["name"] or before.get("name"),
        # without a start time or a command, a missing pid proves little
        verified=bool(before.get("verified") or entry.get("started") or entry.get("cmd")),
    )
    return job
