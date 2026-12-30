"""`evidence.facts` and the state history on records that core itself wrote."""

import json

import pytest
from agentctl_core.agents import records
from agentctl_core.kernel.journal import Tailer
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import Agent

from actl_cluster_jobs import evidence

NOW = 1_900_000_000.0


@pytest.fixture
def context(monkeypatch):
    monkeypatch.setattr(records, "_current", None)
    return records.context()


class Clock:
    def now(self):
        return NOW


def test_facts_from_core_records(context):
    context.store.create(
        Agent(
            key="claude-a1b2",
            host="box1",
            kind="claude",
            cwd="/home/alice/src/demo-project",
            task="demo task",
            label="demo",
            started_at="2030-03-17T17:00:00Z",
            state_since="2030-03-17T17:00:00Z",
            last_output="waiting for job 1001",
            project="demo-project",
        )
    )
    context.store.set_fields(
        "claude-a1b2", {"handoff_to": ({"ref": "box1/claude-c3d4"},)}, source="cli"
    )
    (facts,) = evidence.facts(context.store.all(), NOW)
    assert facts.ref == "box1/claude-a1b2" and facts.main and facts.dead_at is None
    assert facts.cwd == "/home/alice/src/demo-project" and facts.title == "demo"
    assert facts.started and facts.handoff_to == ("box1/claude-c3d4",)
    assert facts.last_output == "waiting for job 1001" and not facts.question


def test_the_history_reads_the_journal_of_a_record(context, tmp_path):
    context.store.create(Agent(key="claude-a1b2", host="box1", kind="claude"))
    tailer = Tailer(context.paths.journal_dir, start="end")
    tailer.poll()
    context.store.set_state("claude-a1b2", "working", source="hook", event="Stop")
    history = evidence.History(JsonStore(tmp_path / "states.json", v=1), Clock())
    changed = [e for e in tailer.poll() if e.name == "agent.changed"]
    assert changed, json.dumps([e.name for e in changed])
    for event in changed:
        history.on_event(event)
    assert history.was("box1/claude-a1b2", "working", 0, 2e10)
