"""One poll of one cluster: run the commands, parse, keep what was known when it fails.

A result is {"rows", "ok_ts", "poll_ts", "poll_at", "stale", "error", "source", "truncated",
"parse_errors", "history_ok", "snapshot_age_s"}; `collector.py` stores it per polled cluster.
"""

from __future__ import annotations

import copy
import threading
from collections.abc import Mapping
from typing import Any

from . import commands, hints, norm, pbs, procs, reach, slurm, snapshot
from .settings import Cluster, Config, cluster_named, local_path

POLL_S = 30
READ_S = 15
NODE_S = 10
PIDS_ASKED = 100
ERROR_CAP = 160


def result(prev: Mapping | None, now: float, **values: Any) -> dict:
    """A fresh result; `ok_ts` moves only when the poll was good."""
    stale = values.get("stale", False)
    return {
        "rows": [],
        "ok_ts": (prev or {}).get("ok_ts") if stale else norm.iso(now),
        "poll_ts": norm.iso(now),
        "poll_at": now,
        "stale": False,
        "error": None,
        "source": "live",
        "truncated": False,
        "parse_errors": 0,
        "history_ok": True,
        "snapshot_age_s": None,
        **values,
    }


def failed(prev: Mapping | None, now: float, error: str) -> dict:
    """The poll failed: the earlier rows stay, marked as old."""
    rows = copy.deepcopy((prev or {}).get("rows", []))
    for row in rows:
        if row.get("source") == "live":
            row["source"] = "cached"
    return result(
        prev,
        now,
        rows=rows,
        stale=True,
        error=error[:ERROR_CAP],
        source="cached" if (prev or {}).get("ok_ts") else "never",
        truncated=(prev or {}).get("truncated", False),
    )


def poll(
    cfg: Config,
    cluster: Cluster,
    runner: Any,
    prev: Mapping | None,
    now: float,
    entries: list[dict],
) -> dict:
    if cluster.scheduler == "processes":
        return _processes(cfg, cluster, runner, prev, now, entries)
    return _scheduler(cfg, cluster, runner, prev, now)


def _scheduler(
    cfg: Config, cluster: Cluster, runner: Any, prev: Mapping | None, now: float
) -> dict:
    if cluster.scheduler == "slurm":
        parser, program, name = slurm, "squeue", "slurm_poll"
        args = commands.slurm_poll_args(cfg.history_hours)
    else:
        parser, program, name = pbs, "qstat", "pbs_poll"
        args = (str(cfg.max_jobs),)
    answer = runner.run(cluster, name, args, timeout=POLL_S)
    parsed = None
    if answer.rc == 0:
        parsed = parser.parse_poll(answer.out, cluster, now, cfg.history_hours, cfg.max_jobs)
        error = parsed.failed
    else:
        error = reach.short_error(answer, program)
    if error:
        return _snapshot(cfg, cluster, runner, now, failed(prev, now, error))
    rows, cut = shape(cfg, cluster, parsed.jobs)
    _apply_hints(cluster, runner, rows)
    return result(
        prev,
        now,
        rows=rows,
        error="; ".join(parsed.errors)[:ERROR_CAP] or None,
        truncated=parsed.truncated or cut,
        parse_errors=parsed.parse_errors,
        history_ok=parsed.history_ok,
    )


def _snapshot(cfg: Config, cluster: Cluster, runner: Any, now: float, old: dict) -> dict:
    if not cluster.snapshot_file:
        return old
    answer = runner.run(cluster, "read_file", (cluster.snapshot_file,), timeout=READ_S)
    if answer.rc != 0:
        return old
    parsed = snapshot.parse_snapshot(answer.out, cluster, now)
    if not parsed.jobs:
        return old
    rows, cut = shape(cfg, cluster, parsed.jobs)
    return {
        **old,
        "rows": rows,
        "source": "snapshot",
        "truncated": parsed.truncated or cut,
        "parse_errors": parsed.parse_errors,
        "snapshot_age_s": snapshot.snapshot_age_s(answer.out, now),
    }


def shape(cfg: Config, cluster: Cluster, jobs: list[dict]) -> tuple[list[dict], bool]:
    """Account filter, the `max_jobs` cap and the local paths; (rows, was anything cut)."""
    rows = []
    for job in jobs:
        accounts = (cluster_named(cfg, job["cluster"]) or cluster).accounts
        if accounts and job.get("account") and job["account"] not in accounts:
            continue
        job["local_workdir"] = local_path(cfg, job["cluster"], job.get("workdir"))
        rows.append(job)
    if len(rows) <= cfg.max_jobs:
        return rows, False
    # running first, then pending, then the rest with the newest end first
    newest = sorted(rows, key=lambda j: j.get("end") or "", reverse=True)
    rank = {"running": 0, "pending": 1}
    keep = sorted(newest, key=lambda j: rank.get(j.get("state_class"), 2))[: cfg.max_jobs]
    wanted = {id(job) for job in keep}
    return [job for job in rows if id(job) in wanted], True


def _apply_hints(cluster: Cluster, runner: Any, rows: list[dict]) -> None:
    found: dict[str, dict] = {}
    for path in cluster.csv:
        answer = runner.run(cluster, "read_file", (path,), timeout=READ_S)
        if answer.rc == 0:
            found.update(hints.parse_csv(answer.out))
    for row in rows:
        hint = found.get(row.get("id")) or found.get(row.get("array_parent")) or {}
        for key in ("project", "note"):
            row[key] = row.get(key) or hint.get(key) or None


def _processes(
    cfg: Config,
    cluster: Cluster,
    runner: Any,
    prev: Mapping | None,
    now: float,
    entries: list[dict],
) -> dict:
    """Ask each listed node about the processes registered on it."""
    before = {row["id"]: row for row in (prev or {}).get("rows", [])}
    horizon = now - cfg.history_hours * 3600
    rows: list[dict] = []
    asked: dict[str, list[dict]] = {}
    for entry in entries:
        if entry.get("cluster") != cluster.name or entry.get("host") not in cluster.nodes:
            continue
        old = before.get(entry["id"])
        if old and old.get("token") != entry["token"]:
            old = None  # the same pid, registered again
        if old and old.get("state_class") == "done":
            if (norm.epoch(old.get("end")) or now) >= horizon:
                rows.append(copy.deepcopy(old))
        elif not entry.get("ended_at"):
            asked.setdefault(entry["host"], []).append(entry)
    answers = _ask_nodes(cluster, runner, asked)
    down = []
    for node, mine in asked.items():
        seen = answers.get(node)
        if seen is None:
            down.append(node)
        for entry in mine:
            old = before.get(entry["id"])
            job = procs.match(entry, seen, cluster, now, old)
            job.update(id=entry["id"], key=f"{cluster.name}/{entry['id']}", token=entry["token"])
            rows.append(job)
    rows, cut = shape(cfg, cluster, rows)
    all_down = bool(asked) and len(down) == len(asked)
    error = f"unreachable: {', '.join(sorted(down))}"[:ERROR_CAP] if down else None
    return result(
        prev,
        now,
        rows=rows,
        stale=all_down,
        error=error,
        source=("cached" if (prev or {}).get("ok_ts") else "never") if all_down else "live",
        truncated=cut,
    )


def _ask_nodes(cluster: Cluster, runner: Any, asked: Mapping[str, list[dict]]) -> dict:
    """node -> parsed `ps` rows; a node that did not answer is left out. Nodes in parallel."""
    answers: dict[str, dict] = {}

    def ask(node: str, pids: list[int]) -> None:
        rows: dict = {}
        for start in range(0, len(pids), PIDS_ASKED):
            args = (procs.pids_arg(pids[start : start + PIDS_ASKED]),)
            answer = runner.run(cluster, "ps_pids", args, timeout=NODE_S, node=node)
            # 1 with nothing said: none of them is alive. Anything else is a failure.
            none = answer.rc == 1 and not answer.out.strip() and not answer.err.strip()
            if answer.rc != 0 and not none:
                return
            rows.update(procs.parse_ps(answer.out))
        answers[node] = rows

    threads = [
        threading.Thread(target=ask, args=(node, sorted({e["pid"] for e in mine})), daemon=True)
        for node, mine in asked.items()
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(NODE_S + 5)
    return dict(answers)
