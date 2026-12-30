"""What a new view sets going in the web server: the browser events, the timeline, and the word to
the agent and to the owner when a job ends."""

from __future__ import annotations

import threading

from agentctl_core.agents import rates
from agentctl_core.hosts import route
from agentctl_core.kernel.errors import ActlError, RateLimited
from agentctl_core.kernel.types import Event

from . import state, transitions
from .notify import Notifier

CHANGED = "cluster-jobs.changed"
TRANSITION = "cluster-jobs.transition"
JOURNAL = "x.cluster-jobs.job"
OWNER_KIND = "cluster-jobs.job"
OWNER_PER_HOUR = 30
ENDED = ("finished", "failed", "vanished", "summary")
PUBLIC = ("key", "cluster", "id", "event", "state_class", "state", "agent", "tracked_by")

_delivering = threading.Lock()
_threads: list[threading.Thread] = []


def on_view(previous: dict | None, view: dict) -> None:
    """`Collector.on_view`. Only the web server acts: elsewhere the events would be lost."""
    if not state.now.serving:
        return
    api, bus = state.now.api, state.now.booted.bus
    bus.publish(Event(CHANGED, changed(view), origin=f"plugin:{api.owner}"))
    found = transitions.diff(previous, view)
    for row in found:
        public = {"v": 1, **{key: row.get(key) for key in PUBLIC}}
        bus.publish(Event(TRANSITION, public, origin=f"plugin:{api.owner}"))
        _journal(row)
    if found:
        # not here: a slow channel or agent must not hold up the collector
        thread = threading.Thread(target=_tell, args=(found, view), daemon=True)
        _threads[:] = [t for t in _threads if t.is_alive()] + [thread]
        thread.start()


def changed(view: dict) -> dict:
    keys = ("cluster", "stale", "ok_ts", "poll_ts")
    clusters = [{key: row[key] for key in keys} for row in view["clusters"]]
    return {"v": 1, "rev": view["rev"], "clusters": clusters}


def drain(timeout: float = 10.0) -> None:
    """Wait for the messages on their way (tests)."""
    for thread in list(_threads):
        thread.join(timeout)


def _journal(row: dict) -> None:
    """One line for the timeline, on the lane of the agent concerned."""
    ref = row.get("tracked_by") or row.get("agent")
    data = {
        "key": row.get("key") or row["cluster"],
        "event": row["event"],
        "state": row.get("state") or "",
        "agent": ref or "",
    }
    try:
        state.now.api.journal().append(
            Event(JOURNAL, data, scope=ref, origin=f"plugin:{state.now.api.owner}")
        )
    except (ActlError, OSError, ValueError) as exc:
        state.now.api.log.warning("journal not written: %s", exc)


def owner_text(row: dict) -> str:
    """Cluster, id and state only: a job's name never leaves in a notification."""
    if row["event"] == "summary":
        counts = ", ".join(f"{row[k]} {k}" for k in transitions.COUNTED if row.get(k))
        return f"{row['cluster']}: {counts}"
    return f"{row['cluster']} {row['id']} {row['event']} ({row['state']})"


def _tell_owner(row: dict) -> None:
    from . import runtime

    service = state.now.notify
    if not service or not runtime.config().notify_owner or row["event"] not in ENDED:
        return
    try:
        rates.take_named("cluster-jobs.owner", "owner", OWNER_PER_HOUR, 3600)
        url = "/app/x/cluster-jobs"
        service.note(OWNER_KIND, owner_text(row), url=url)
    except RateLimited:
        state.now.api.log.info("too many job notifications; one is dropped")
    except (ActlError, OSError, ValueError) as exc:
        state.now.api.log.warning("notification not raised: %s", exc)


def _send(ref: str, text: str, **how: object) -> None:
    route.send(ref, text, actor=state.now.api.actor, **how)


def _tell(found: list[dict], view: dict) -> None:
    for row in found:
        _tell_owner(row)
    _tell_agents(found, view)


def _tell_agents(found: list[dict], view: dict) -> None:
    from . import runtime

    api = state.now.api
    with _delivering:
        try:
            notifier = Notifier(runtime.config(), api.store("notify"), _send, api.log)
            facts = {agent.ref: agent for agent in runtime.agents()}
            notifier.deliver(found, view, facts)
        except Exception:
            api.log.exception("job events were not sent")
