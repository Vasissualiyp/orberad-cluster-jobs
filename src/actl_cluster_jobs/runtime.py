"""The plugin's working parts in one process, built on first use: the settings, the collector (or
the way to the one on another machine), attribution and registration."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator, Mapping
from typing import Any

from agentctl_core.hosts import fleet, inventory, node, route
from agentctl_core.hosts import transport as core_transport
from agentctl_core.kernel.errors import ActlError

from . import attrib, events, evidence, fixture, llmfallback, settings, state
from .collector import Collector
from .reach import SshRunner
from .registry import Registry
from .remote import Remote

READ_PER_MINUTE = 60
RECORDS_AGE_S = 60
TURNS = 40

_build = threading.Lock()
_local = threading.local()


class _FixtureClock:
    """The fixture backend's clock, which tests step."""

    def __init__(self, backend: Any, real: Any) -> None:
        self.now, self.monotonic, self.sleep = backend.now, real.monotonic, real.sleep


def clock() -> Any:
    booted = state.now.booted
    if state.now.fixture:
        return _FixtureClock(booted.services.require("core.backend"), booted.clock)
    return booted.clock


def config() -> settings.Config:
    now = state.now
    if now.config is None:
        now.config = fixture.CONFIG if now.fixture else settings.load(dict(now.api.settings))
    return now.config


def is_remote() -> bool:
    cfg = config()
    return bool(cfg.collector) and not state.now.fixture and cfg.collector != inventory.own()


def configured() -> bool:
    return is_remote() or bool(config().clusters)


def backend() -> Collector | Remote:
    with _build:
        now = state.now
        if now.backend is None:
            now.backend = _remote() if is_remote() else _collector()
        return now.backend


def collector() -> Collector | None:
    """The collector, when this machine is it and has something to collect."""
    if is_remote() or not config().clusters:
        return None
    return backend()


def _remote() -> Remote:
    api = state.now.api
    return Remote(config().collector, node.call, api.store("remote"), clock())


def _collector() -> Collector:
    api, cfg, ticking = state.now.api, config(), clock()
    registry = Registry(api.store("registry"), cfg, ticking)
    if state.now.fixture:
        runner: Any = fixture.FixtureRunner(ticking, _fixture_cwds)
        _seed(api.store("registry"), ticking)
    else:
        runner = SshRunner(points=state.now.booted.points)
    made = Collector(
        cfg,
        runner,
        api.store,
        ticking,
        api.log,
        api.paths.cache_dir,
        attributor=_Attributor(api, cfg, ticking, registry),
        registry=registry,
    )
    made.on_view = events.on_view
    return made


def _fixture_cwds() -> list[str]:
    return [agent.cwd for agent in agents()]


def _seed(store: Any, ticking: Any) -> None:
    from agentctl_core.web.fixture import agent_refs

    if store.read().get("entries"):
        return
    entries = fixture.seed_entries(agent_refs(), _fixture_cwds(), ticking.now())
    store.update(lambda data: {**data, "entries": entries})


# -- the fleet


def agents() -> list[evidence.AgentFacts]:
    """Every agent of the fleet as facts; none when the fleet cannot be read."""
    ticking = clock()
    try:
        if state.now.fixture:
            cards = state.now.booted.services.require("core.backend").fleet(all=True).cards
            return [_card_facts(card) for card in cards]
        return evidence.facts(fleet.records(max_age=RECORDS_AGE_S), ticking.now())
    except (ActlError, OSError) as exc:
        state.now.api.log.warning("the agents cannot be read: %s", exc)
        return []


def _card_facts(card: Any) -> evidence.AgentFacts:
    """A card of the fixture, which has no records."""
    from agentctl_core.kernel.clock import parse

    return evidence.AgentFacts(
        ref=card.ref,
        kind=card.kind,
        state=card.state,
        cwd=card.cwd,
        started=parse(card.started_at) or None,
        dead_at=parse(card.state_since) if card.state == "dead" else None,
        main=card.main and not card.parent,
        last_output="",
        question=card.question is not None,
        handoff_to=tuple(h["ref"] for h in card.handoff_to if h.get("ref")),
        title=card.title,
        task=card.task,
        project=card.place,
        state_since=card.state_since,
    )


def _transcript(ref: str) -> Any:
    if state.now.fixture:
        return state.now.booted.services.require("core.backend").transcript(ref, limit=TURNS)
    return route.transcript(ref, actor=state.now.api.actor, limit=TURNS)


# -- attribution


@contextlib.contextmanager
def in_worker() -> Iterator[None]:
    """Inside a poll worker: the only place the model fallback is asked."""
    _local.worker = True
    try:
        yield
    finally:
        _local.worker = False


class _Attributor:
    def __init__(self, api: Any, cfg: settings.Config, ticking: Any, registry: Registry) -> None:
        self.cfg, self.clock, self.registry = cfg, ticking, registry
        self.history = evidence.History(api.store("states"), ticking)
        self.mentions = evidence.Mentions(api.store("mentions"), _transcript, ticking)
        self.fallback = llmfallback.Fallback(
            cfg.model_fallback,
            api.store("llm"),
            ticking,
            core_transport.run_bounded,
            api.log,
        )

    def __call__(self, jobs: list[dict], cfg: settings.Config) -> Mapping[str, dict]:
        if not jobs:
            return {}
        facts, now = agents(), self.clock.now()
        self.history.sample(facts, now)
        self.mentions.new_poll()
        context = attrib.Context(facts, self.history, self.mentions, self.registry.entries(), now)
        found = attrib.attribute(jobs, context)
        unclaimed = [
            {**job, "agent": None} for job in jobs if not (found.get(job["key"]) or {}).get("ref")
        ]
        ask = getattr(_local, "worker", False)
        found.update(self.fallback.pick(unclaimed, facts, ask=ask))
        return found


# -- events of other contributors


def on_agent_changed(event: Any) -> None:
    """Bus `agent.changed`: the states an agent was in are evidence for attribution."""
    if config().clusters and not is_remote():
        evidence.History(state.now.api.store("states"), clock()).on_event(event)


def mark_page_read() -> None:
    state.now.read_at = clock().monotonic()


def page_read_age_s() -> float | None:
    read = state.now.read_at
    return None if read is None else clock().monotonic() - read


def count_read(ref: str | None) -> None:
    """The reads of one agent through the fleet tools; RateLimited when the minute is full."""
    from agentctl_core.agents import rates

    rates.take_named("cluster-jobs.read", ref or "unknown", READ_PER_MINUTE, 60)


# -- registration


def register(req: Mapping[str, Any], *, caller_agent: str | None, human: bool, how: str) -> dict:
    made = backend()
    if isinstance(made, Remote):
        return made.register(dict(req), caller_agent=caller_agent, human=human, how=how)
    last = made.last() or {"jobs": []}
    return made.registry.register(
        req,
        caller_agent=caller_agent,
        human=human,
        how=how,
        jobs={job["key"]: job for job in last["jobs"]},
        known_refs=_known,
        successor_of=_successor_of,
    )


def _known(ref: str) -> bool:
    return any(agent.ref == ref for agent in agents())


def _successor_of(agent: str, holder: str) -> bool:
    """Whether `agent` comes after `holder` along the handoffs."""
    by_ref = {a.ref: a for a in agents()}
    seen, todo = set(), [holder]
    while todo and len(seen) <= attrib.HOPS_MAX * 4:
        current = by_ref.get(todo.pop())
        for ref in current.handoff_to if current else ():
            if ref == agent:
                return True
            if ref not in seen:
                seen.add(ref)
                todo.append(ref)
    return False
