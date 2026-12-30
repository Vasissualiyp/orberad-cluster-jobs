"""What changed between two views: the job events (pure)."""

from __future__ import annotations

ACTIVE = ("pending", "running", "other")
COUNTED = ("finished", "failed", "vanished")


def diff(prev: dict | None, view: dict) -> list[dict]:
    """Events from `prev` to `view`. None for `prev` is the baseline: nothing. A stale cluster
    gives nothing; one that was stale and is back gives one summary per agent."""
    if prev is None:
        return []
    before = {c["cluster"]: c for c in prev.get("clusters", [])}
    live = {c["cluster"]: c for c in view.get("clusters", []) if not c.get("stale")}
    old_rows = _rows(prev)
    new_rows = _rows(view)
    present = {j["key"] for j in view.get("jobs", [])}
    arrays = {(j["cluster"], j.get("array_parent")) for j in view.get("jobs", [])}
    found: list[tuple[str, dict, dict]] = []  # event, job, job before
    for key, job in new_rows.items():
        old = old_rows.get(key)
        if old and job["cluster"] in live:
            event = _change(old["state_class"], job["state_class"])
            if event:
                found.append((event, job, old))
    for key, old in old_rows.items():
        cluster = live.get(old["cluster"])
        if key in present or cluster is None or old["state_class"] not in ACTIVE:
            continue
        if not cluster.get("history_ok", True) or cluster.get("truncated"):
            continue  # it may have ended well, or only be cut off the list
        if _remainder(old) and (old["cluster"], old.get("array_parent")) in arrays:
            continue  # the pending rest of an array whose tasks are listed now
        found.append(("vanished", old, old))
    events, back = [], {}
    for event, job, old in found:
        row = _transition(event, job, old)
        if before.get(job["cluster"], {}).get("stale"):
            _count(back, row)
        else:
            events.append(row)
    return events + [s for s in back.values() if any(s[k] for k in COUNTED)]


def baseline(prev: dict | None, view: dict) -> dict:
    """What the next view is compared with: `view`, but a cluster that a snapshot file stands in
    for keeps the rows last seen live, so that its comeback can say what ended meanwhile."""
    if prev is None:
        return view
    held = {
        c["cluster"]
        for c in view.get("clusters", [])
        if c.get("stale") and c.get("source") == "snapshot"
    }
    kept = [
        j for j in prev.get("jobs", []) if j["cluster"] in held and j.get("source") != "snapshot"
    ]
    held &= {j["cluster"] for j in kept}
    if not held:
        return view
    jobs = [j for j in view["jobs"] if j["cluster"] not in held]
    return {**view, "jobs": jobs + [j for j in kept if j["cluster"] in held]}


def _rows(view: dict) -> dict[str, dict]:
    """The rows that may take part in events: parsed, live or cached, and verified."""
    return {
        j["key"]: j
        for j in view.get("jobs", [])
        if not j.get("parse_error")
        and j.get("source") != "snapshot"
        and not (j.get("source") == "process" and not j.get("verified"))
    }


def _change(old: str, new: str) -> str | None:
    if old == "pending" and new == "running":
        return "started"
    if old in ACTIVE and new in ("done", "failed"):
        return "finished" if new == "done" else "failed"
    return None


def _remainder(job: dict) -> bool:
    return job["state_class"] == "pending" and str(job.get("array_task") or "").startswith("[")


def _transition(event: str, job: dict, old: dict) -> dict:
    agent = (job.get("agent") or old.get("agent") or {}).get("ref")
    row = {
        "key": job["key"],
        "cluster": job["cluster"],
        "id": job["id"],
        "event": event,
        "state_class": job["state_class"],
        "state": job["state"],
        "agent": agent,
        "tracked_by": job.get("tracked_by") or old.get("tracked_by"),
    }
    if job.get("notify") or old.get("notify"):
        row["notify"] = True  # the registration asked to be told
    return row


def _count(back: dict, row: dict) -> None:
    who = (row["cluster"], row["tracked_by"] or row["agent"])
    total = back.get(who)
    if total is None:
        total = back[who] = {
            **row,
            "key": None,
            "id": None,
            "event": "summary",
            "state_class": None,
            "state": None,
            **{k: 0 for k in COUNTED},
        }
    if row["event"] in COUNTED:
        total[row["event"]] += 1
    if row.get("notify"):
        total["notify"] = True
