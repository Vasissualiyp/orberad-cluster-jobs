"""What attribution may know about agents: their records as plain facts, the states they were in,
and whether their recent tool calls submitted a job."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.errors import ActlError

STATES_KEPT = 200
STATES_S = 48 * 3600
SAMPLE_HOLD_S = 900  # a state only seen by sampling is believed this long after the last sample
MENTION_HIT_S = STATES_S  # a command once seen stays seen: the transcript moves on
MENTION_MISS_S = 6 * 3600
MENTION_ERROR_S = 900
MENTIONS_KEPT = 4000
TRANSCRIPT_LIMIT = 40
SUBMIT = re.compile(r"\b(?:sbatch|qsub)\b|scripts[^ ]*\.txt")


@dataclass(frozen=True)
class AgentFacts:
    ref: str
    kind: str
    state: str
    cwd: str
    started: float | None
    dead_at: float | None
    main: bool
    last_output: str
    question: bool
    handoff_to: tuple[str, ...]
    title: str
    task: str
    project: str
    state_since: str = ""  # echoed to `send`, so a line never lands in a newer state


def facts(records: Iterable[Any], now: float) -> list[AgentFacts]:
    """The core `Agent` records as the facts attribution and notification read."""
    out = []
    for rec in records:
        dead_at = None
        if rec.state == "dead":
            dead_at = parse(rec.state_since) or parse(rec.last_event_at) or now
        out.append(
            AgentFacts(
                ref=f"{rec.host}/{rec.key}",
                kind=rec.kind,
                state=rec.state,
                cwd=rec.cwd or "",
                started=parse(rec.started_at) or None,
                dead_at=dead_at,
                main=not rec.parent,
                last_output=rec.last_output or "",
                question=rec.question is not None,
                handoff_to=tuple(h["ref"] for h in rec.handoff_to if h.get("ref")),
                title=rec.label or rec.summary or rec.task or "",
                task=rec.task or "",
                project=rec.project or "",
                state_since=rec.state_since or "",
            )
        )
    return out


def read_store(store: Any) -> dict:
    """A store a newer version wrote, or a broken one, is ignored rather than crashed on."""
    try:
        return store.read()
    except (ActlError, OSError):
        return {}


def write_store(store: Any, change: Callable[[dict], dict | None]) -> None:
    try:
        store.update(change)
    except (ActlError, OSError):
        return  # evidence is a cache: without it attribution only knows less


class History:
    """Per agent, the states it was in: `[since, state, seen_until]`. A state reported by an event
    lasts until the next one (`seen_until` null); a sampled one only a while."""

    def __init__(self, store: Any, clock: Any) -> None:
        self.store, self.clock = store, clock

    def on_event(self, event: Any) -> None:
        """Bus `agent.changed`; the ref is the event's scope ("host/key")."""
        ref, state = event.scope or "", event.data.get("to")
        if "/" not in ref or not isinstance(state, str):
            return
        ts = parse(event.ts) or self.clock.now()
        self._add([(ref, ts, state, None)])

    def sample(self, facts: Iterable[AgentFacts], now: float) -> None:
        self._add([(f.ref, now, f.state, now + SAMPLE_HOLD_S) for f in facts])

    def _add(self, seen: list[tuple[str, float, str, float | None]]) -> None:
        def change(data: dict) -> dict:
            refs = data.setdefault("refs", {})
            for ref, ts, state, until in seen:
                rows = refs.setdefault(ref, [])
                at = len(rows)
                while at and rows[at - 1][0] > ts:
                    at -= 1
                prev = rows[at - 1] if at else None
                open_ended = prev is not None and prev[2] is None
                if prev and prev[1] == state and (open_ended or ts <= prev[2]):
                    if not open_ended:
                        prev[2] = until
                else:
                    rows.insert(at, [ts, state, until])
            self._prune(refs)
            return data

        write_store(self.store, change)

    def _prune(self, refs: dict[str, list]) -> None:
        cutoff = self.clock.now() - STATES_S
        for ref in list(refs):
            rows = refs[ref]
            while len(rows) > 1 and rows[1][0] <= cutoff:  # keep the one still in force
                rows.pop(0)
            del rows[:-STATES_KEPT]
            if rows and rows[-1][2] is not None and rows[-1][2] < cutoff:
                del refs[ref]

    def was(self, ref: str, state: str, start: float, end: float) -> bool:
        """Whether the agent was in `state` at any moment of [start, end]."""
        rows = read_store(self.store).get("refs", {}).get(ref, [])
        for i, (since, seen, until) in enumerate(rows):
            last = float("inf") if until is None else until
            if i + 1 < len(rows):
                last = min(last, rows[i + 1][0])
            if seen == state and since <= end and last >= start:
                return True
        return False


class Mentions:
    """Did a tool call of an agent submit a job? Transcripts are costly (they may be on another
    machine), so at most `per_poll` are read between two `new_poll` calls; answers are stored."""

    def __init__(
        self,
        store: Any,
        transcript: Callable[[str], Any],
        clock: Any,
        per_poll: int = 3,
    ) -> None:
        self.store, self.transcript, self.clock = store, transcript, clock
        self.per_poll = per_poll
        self._calls: dict[str, list[tuple[float, str]] | None] = {}

    def new_poll(self) -> None:
        self._calls = {}

    def mentions(
        self, ref: str, key: str, start: float, end: float, word: str | None = None
    ) -> bool | None:
        """True or False, or None when the budget of this poll did not allow reading."""
        slot = f"{ref}|{key}|{word or ''}"
        hit = read_store(self.store).get("found", {}).get(slot)
        if hit and self.clock.now() < hit["until"]:
            return hit["found"]
        if ref not in self._calls:
            if len(self._calls) >= self.per_poll:
                return None
            self._calls[ref] = self._read(ref)
        calls = self._calls[ref]
        if calls is None:
            self._remember(slot, False, MENTION_ERROR_S)
            return False
        found = any(
            start <= ts <= end and SUBMIT.search(text) and (not word or word in text)
            for ts, text in calls
        )
        if found:
            self._remember(slot, True, MENTION_HIT_S)
        elif self.clock.now() > end:  # before that the command may still come
            self._remember(slot, False, MENTION_MISS_S)
        return found

    def _read(self, ref: str) -> list[tuple[float, str]] | None:
        try:
            page = self.transcript(ref)
        except (ActlError, OSError):
            return None
        return [
            (parse(turn.ts), f"{tool.summary}\n{json.dumps(tool.input, ensure_ascii=False)}")
            for turn in page.turns[-TRANSCRIPT_LIMIT:]
            for tool in turn.tools
        ]

    def _remember(self, slot: str, found: bool, keep_s: float) -> None:
        now = self.clock.now()

        def change(data: dict) -> dict:
            rows = {k: v for k, v in data.get("found", {}).items() if v["until"] > now}
            rows[slot] = {"found": found, "until": now + keep_s}
            data["found"] = dict(list(rows.items())[-MENTIONS_KEPT:])
            return data

        write_store(self.store, change)
