"""The view (every configured cluster and its jobs) and the figures derived from it."""

from __future__ import annotations

import copy
import hashlib
from collections.abc import Mapping

from . import norm
from .settings import Cluster, Config

ACTIVE = ("running", "pending")
DAY_S = 86400
VIEWER_HIDDEN = (
    "workdir",
    "local_workdir",
    "stdout",
    "stderr",
    "note",
    "comment",
    "dependency",
    "cmd",
    "token",
    "raw",
)
COMPACT_DROPPED = ("raw", "comment", "cmd", "stderr")


def weight(job: Mapping) -> int:
    """How many tasks a row stands for."""
    return job.get("array_n") or 1


def weights(jobs: list[dict]) -> dict[str, int]:
    """key -> tasks a row stands for, each task once: the row of a PBS array stands only for the
    subjobs that have no row of their own."""
    listed: dict[tuple, int] = {}
    for job in jobs:
        parent = job.get("array_parent")
        if parent and job.get("id") != f"{parent}[]":
            listed[job["cluster"], parent] = listed.get((job["cluster"], parent), 0) + weight(job)
    out = {}
    for job in jobs:
        parent = job.get("array_parent")
        whole = parent and job.get("id") == f"{parent}[]"
        covered = listed.get((job["cluster"], parent), 0) if whole else 0
        out[job["key"]] = max(0, weight(job) - covered)
    return out


def _array_listed(job: Mapping, weighed: Mapping[str, int]) -> bool:
    """The row of an array whose subjobs have rows: they use the resources, not it."""
    return weighed[job["key"]] != weight(job)


def _ended_within_day(job: Mapping, now: float) -> bool:
    end = norm.epoch(job.get("end"))
    return end is not None and now - end < DAY_S


def _figures(jobs: list[dict], now: float) -> dict:
    counts = dict.fromkeys(("running", "pending", "failed24", "done24", "cancelled24"), 0)
    used = dict.fromkeys(("cpus", "gpus", "nodes"), 0)
    waits = []
    weighed = weights(jobs)
    for job in jobs:
        cls = job.get("state_class")
        if cls in ACTIVE:
            counts[cls] += weighed[job["key"]]
        elif cls in ("failed", "done", "cancelled") and _ended_within_day(job, now):
            counts[cls + "24"] += weighed[job["key"]]
        if cls == "running" and not _array_listed(job, weighed):
            for key in used:
                used[key] += job.get(key) or 0
        submit = norm.epoch(job.get("submit")) if cls == "pending" else None
        if submit is not None:
            waits.append(max(0, int(now - submit)))
    return {"counts": counts, "used": used, "oldest_wait_s": max(waits, default=None)}


def _cluster_row(cluster: Cluster, result: Mapping | None, jobs: list[dict], now: float) -> dict:
    result = result or {}
    virtual = bool(cluster.parent)
    capacity = {key: cluster.capacity.get(key) for key in ("nodes", "cpus", "gpus")}
    row = {
        "cluster": cluster.name,
        "label": cluster.label or cluster.name,
        "colour": cluster.colour,
        "scheduler": cluster.scheduler,
        "stale": bool(result.get("stale", False)),
        "error": result.get("error"),
        "ok_ts": result.get("ok_ts"),
        "poll_ts": result.get("poll_ts"),
        "source": result.get("source", "never"),
        "truncated": bool(result.get("truncated", False)),
        "parse_errors": 0 if virtual else result.get("parse_errors", 0),
        "history_ok": bool(result.get("history_ok", True)),
        "throttled_until": result.get("throttled_until"),
        "capacity": capacity,
        "attributed": 0,
        **_figures(jobs, now),
    }
    if result.get("snapshot_age_s") is not None:
        row["snapshot_age_s"] = result["snapshot_age_s"]
    return row


def build(cfg: Config, results: Mapping[str, dict], now: float) -> dict:
    """`results` holds one entry per polled cluster; a virtual queue cluster reads its parent's."""
    clusters, jobs = [], []
    for cluster in cfg.clusters:
        result = results.get(cluster.parent or cluster.name)
        own = [
            copy.deepcopy(job)
            for job in (result or {}).get("rows", [])
            if job.get("cluster") == cluster.name
        ]
        jobs.extend(own)
        clusters.append(_cluster_row(cluster, result, own, now))
    view = {
        "v": 1,
        "rev": "",
        "generated": norm.iso(now),
        "configured": bool(cfg.clusters),
        "collector": cfg.collector,
        "errors": list(cfg.errors),
        "clusters": clusters,
        "jobs": jobs,
    }
    view["rev"] = rev(view)
    return view


def apply_attribution(view: dict, attributions: Mapping[str, dict]) -> None:
    """Set who each job belongs to. A `tracked_by` already on a job (claimed tracking) stays."""
    attributed: dict[str, int] = {}
    weighed = weights(view["jobs"])
    for job in view["jobs"]:
        found = attributions.get(job["key"]) or {}
        job.pop("candidates", None)
        if found.get("ref"):
            job["agent"] = {
                "ref": found["ref"],
                "via": found.get("via"),
                "level": found.get("level"),
                "why": (found.get("why") or "")[:200],
            }
            job["tracked_by"] = job.get("tracked_by") or found.get("tracked_by") or found["ref"]
            attributed[job["cluster"]] = attributed.get(job["cluster"], 0) + weighed[job["key"]]
        else:
            job["agent"] = None
            if found.get("candidates"):
                job["candidates"] = list(found["candidates"])[:5]
    for row in view["clusters"]:
        row["attributed"] = attributed.get(row["cluster"], 0)
    view["rev"] = rev(view)


def rev(view: dict) -> str:
    jobs = sorted(
        (
            job["key"],
            job.get("state") or "",
            (job.get("agent") or {}).get("ref") or "",
            job.get("tracked_by") or "",
        )
        for job in view["jobs"]
    )
    clusters = sorted(
        (row["cluster"], bool(row["stale"]), row["ok_ts"] or "") for row in view["clusters"]
    )
    return hashlib.sha1(repr((jobs, clusters)).encode(), usedforsecurity=False).hexdigest()[:8]


def for_viewer(view: dict) -> dict:
    """A copy without paths, free text of the job, tokens and error details."""
    out = copy.deepcopy(view)
    for job in out["jobs"]:
        for row in (job, *job.get("tasks", ())):
            for key in VIEWER_HIDDEN:
                if key in row:
                    row[key] = None
            if row.get("agent"):
                row["agent"]["why"] = ""
            if "why" in row:
                row["why"] = ""
    for row in out["clusters"]:
        if row.get("error") is not None:
            row["error"] = "unreachable"
    out["errors"] = []
    return out


def only(view: dict, clusters: list[str] | None) -> dict:
    """A copy limited to the named clusters (all for None); `rev` stays that of the whole view."""
    out = copy.deepcopy(view)
    if clusters is not None:
        out["clusters"] = [row for row in out["clusters"] if row["cluster"] in clusters]
        out["jobs"] = [job for job in out["jobs"] if job["cluster"] in clusters]
    return out


def unchanged(view: dict, since: str | None) -> dict | None:
    if since and since == view["rev"]:
        return {"v": 1, "rev": view["rev"], "unchanged": True}
    return None


def counts_by_agent(view: dict, now: float) -> dict[str, dict]:
    """Per submitter and tracker; `clusters` are those where it has a running or pending job."""
    out: dict[str, dict] = {}
    weighed = weights(view["jobs"])
    for job in view["jobs"]:
        cls = job.get("state_class")
        if cls in ACTIVE:
            field = cls
        elif cls == "failed" and _ended_within_day(job, now):
            field = "failed24"
        else:
            continue
        for ref in {(job.get("agent") or {}).get("ref"), job.get("tracked_by")} - {None, ""}:
            entry = out.setdefault(ref, {"running": 0, "pending": 0, "failed24": 0, "clusters": []})
            entry[field] += weighed[job["key"]]
            if cls in ACTIVE and job["cluster"] not in entry["clusters"]:
                entry["clusters"].append(job["cluster"])
    return out


def stats(view: dict, now: float) -> dict[str, dict]:
    out = {}
    for row in view["clusters"]:
        figures = _figures([j for j in view["jobs"] if j["cluster"] == row["cluster"]], now)
        counts = figures["counts"]
        out[row["cluster"]] = {
            **{key: counts[key] for key in ("running", "pending", "done24", "failed24")},
            "oldest_wait_s": figures["oldest_wait_s"],
            "attributed": row["attributed"],
        }
    return out


_SHOWN_FIRST = ("running", "pending", "failed", "done", "cancelled", "other")


def folded(jobs: list[dict], key: str) -> dict | None:
    """The array `<cluster>/<parent id>` as one job with its rows under "tasks"; None when no
    row belongs to it. Such a key is what a reference to an array row carries."""
    cluster, _, parent = key.partition("/")
    rows = [j for j in jobs if j["cluster"] == cluster and j.get("array_parent") == parent]
    if not rows:
        return None
    first = min(rows, key=lambda j: _SHOWN_FIRST.index(j.get("state_class") or "other"))
    whole = next((j for j in rows if j["id"] == f"{parent}[]"), None)  # PBS lists the array too
    return {
        **copy.deepcopy(first),
        "key": key,
        "id": parent,
        "array_parent": None,
        "array_task": None,
        "array_n": weight(whole) if whole else sum(weight(j) for j in rows),
        "tasks": [compact(j) for j in rows],
    }


def compact(job: dict) -> dict:
    out = {
        key: value
        for key, value in job.items()
        if key not in COMPACT_DROPPED and not key.startswith("_")
    }
    out["why"] = (job.get("agent") or {}).get("why")
    return out
