"""What `actl cluster-jobs` prints (ported from the old program's job command)."""

from __future__ import annotations

import datetime

from agentctl_core.cli.output import clean, fit, pad

from . import norm, view

ENDED_WINDOW_S = 48 * 3600
MARKS = {"registered": "✓", "stamped": "✓", "inferred-llm": "?"}
COLUMNS = (("CLUSTER", 12), ("ID", 14), ("STATE", 10), ("NAME", 24), ("WHEN", 34), ("AGENT", 0))
SHOWN_APART = ("key", "agent", "candidates", "tasks", "efficiency", "why", "state", "name")


def select(jobs: list[dict], state: str, now: float, agent: str | None = None) -> list[dict]:
    """`active` is pending, running, or failed in the last 48 h. `agent` is a ref (submitter or
    tracker) or "none"."""
    out = []
    for j in jobs:
        cls = j.get("state_class")
        if state == "active":
            end = norm.epoch(j.get("end"))
            recent = cls == "failed" and end is not None and now - end < ENDED_WINDOW_S
            if cls not in view.ACTIVE and not recent:
                continue
        elif state not in ("all", cls):
            continue
        ref = (j.get("agent") or {}).get("ref")
        if agent == "none" and ref:
            continue
        if agent not in (None, "none") and agent not in (ref, j.get("tracked_by")):
            continue
        out.append(j)
    return out


def clock(ts: str | None) -> str:
    """HH:MM here."""
    at = norm.epoch(ts)
    return "?" if at is None else datetime.datetime.fromtimestamp(at).strftime("%H:%M")


def hms(seconds: int | None) -> str:
    if seconds is None:
        return "?"
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def _age(seconds: float) -> str:
    return f"{int(seconds // 3600)}h" if seconds >= 3600 else f"{int(seconds // 60)}m"


def header(c: dict, fresh: bool = False) -> str:
    """One cluster: its freshness and counts."""
    n = c.get("counts") or {}
    parts = [f"{n.get('running', 0)} running", f"{n.get('pending', 0)} pending"]
    if n.get("failed24"):
        parts.append(f"{n['failed24']} failed")
    error = clean(c.get("error") or "")
    if c.get("source") == "snapshot":
        old = c.get("snapshot_age_s")
        state = f"via snapshot, {_age(old)} old" if old is not None else "via snapshot"
    elif c.get("stale") and not c.get("ok_ts"):
        state = f"never reached ({error})"
    elif c.get("stale"):
        state = f"STALE since {clock(c.get('ok_ts'))} ({error})"
    elif not c.get("ok_ts"):
        state = "not collected"
    else:
        state = f"live {clock(c.get('ok_ts'))}" + (f" ({error})" if error else "")
    if fresh and c.get("throttled_until"):
        state += " (refresh throttled)"
    if c.get("truncated"):
        state += " (list cut)"
    capacity = c.get("capacity") or {}
    for key, used in (c.get("used") or {}).items():
        if capacity.get(key):
            parts.append(f"{key} {used}/{capacity[key]}")
    return f"{c['cluster']}  {state} · " + ", ".join(parts)


def _when(j: dict) -> str:
    if j.get("state_class") == "running":
        left = j.get("left_s")
        return f"running {hms(j.get('elapsed_s'))}" + (f" / left {hms(left)}" if left else "")
    reason = f" ({j['reason']})" if j.get("reason") else ""
    if j.get("state_class") == "pending":
        eta = j.get("eta")
        return (f"ETA {clock(eta)}" if eta else "no estimate") + reason
    exit_code = j.get("exit")
    spent = f" {hms(j['elapsed_s'])}" if j.get("elapsed_s") is not None else ""
    return f"{j.get('state')}{spent}" + (f" exit {exit_code}" if exit_code else "")


def agent_cell(j: dict) -> str:
    """The agent with how it was found: ✓ registered or stamped, ≈ inferred, ? a guess."""
    a = j.get("agent")
    if not a:
        return "-"
    mark = MARKS.get(a.get("via"), "?" if a.get("level") == "low" else "≈")
    tracker = j.get("tracked_by")
    tail = f" ⇢ {tracker}" if tracker and tracker != a["ref"] else ""
    unsure = "?" if j.get("verified") is False else ""
    return f"{a['ref']}{tail} {mark}{unsure}"


def _line(cells: list[str]) -> str:
    shown = [
        pad(fit(cell, width), width) if width else cell
        for cell, (_, width) in zip(cells, COLUMNS, strict=True)
    ]
    return " ".join(shown).rstrip()


def row(j: dict) -> str:
    if j.get("parse_error"):
        return _line([j["cluster"], j.get("id") or "?", "unparsed", "", "", "-"])
    cells = [
        j["cluster"],
        j.get("id") or "",
        j.get("state") or "",
        j.get("name") or "",
        _when(j),
        agent_cell(j),
    ]
    return _line([clean(cell) for cell in cells])


def text(found: dict, rows: list[dict], fresh: bool = False) -> str:
    out = [f"config: {clean(error)}" for error in found.get("errors", [])]
    out.append(_line([name for name, _ in COLUMNS]))
    out += [header(c, fresh) for c in found.get("clusters", [])]
    order = [c["cluster"] for c in found.get("clusters", [])]
    rank = {"running": 0, "pending": 1, "failed": 2, "done": 3, "cancelled": 4}
    for j in sorted(
        rows,
        key=lambda j: (
            order.index(j["cluster"]) if j["cluster"] in order else len(order),
            rank.get(j.get("state_class"), 5),
            j.get("id") or "",
        ),
    ):
        out.append(row(j))
    if not rows:
        out.append("no jobs")
    return "\n".join(out)


def detail(j: dict) -> str:
    """One job, every field that is known."""
    lines = [f"{j['key']}  {clean(j.get('state') or '')}  {clean(j.get('name') or '')}"]
    for key, value in j.items():
        if key not in SHOWN_APART and value not in (None, "", 0, [], {}, False):
            lines.append(f"  {key}: {clean(str(value))}")
    for key, value in (j.get("efficiency") or {}).items():
        if value is not None:
            lines.append(f"  efficiency {key}: {clean(str(value))}")
    a = j.get("agent")
    if a:
        lines.append(f"  agent: {agent_cell(j)}  ({a.get('via')}: {clean(a.get('why') or '')})")
    elif j.get("candidates"):
        lines.append(f"  agent: none (candidates: {', '.join(j['candidates'])})")
    else:
        lines.append("  agent: none")
    for task in j.get("tasks", []):
        lines.append(f"  task {task.get('id')}: {clean(task.get('state') or '')} {_when(task)}")
    return "\n".join(lines)
