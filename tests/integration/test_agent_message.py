"""Amendment A7: does a line of this plugin reach a running agent? Core's fake agent in a real
tmux server, the stand-ins as the cluster, and the plugin's own way from poll to send."""

import pytest
from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.model.types import Actor, StartSpec
from agentctl_core.testing.agents import wait_state
from agentctl_core.testing.tmux import wait_for

from actl_cluster_jobs import events, runtime
from cj_app import boot, make_world, runtime_state
from cj_world import queue_row

PERSON = Actor("cli", human=True)


@pytest.fixture
def world(tmp_path, monkeypatch, real_tmux_bin):
    made = make_world(tmp_path, monkeypatch)
    yield made
    records.context().tmux().kill_server()


class Published:
    """The server's bus, remembering what the plugin put on it."""

    def __init__(self, monkeypatch, booted) -> None:
        self.events = []
        real = booted.bus.publish

        def publish(event):
            self.events.append(event)
            real(event)

        monkeypatch.setattr(booted.bus, "publish", publish)


class Notes:
    def __init__(self) -> None:
        self.raised = []

    def note(self, kind, title, text="", ref=None, url=None):
        self.raised.append((kind, title, url))


def test_the_end_of_a_job_reaches_its_agent(world, tmp_path, monkeypatch):
    rec = agents.start(StartSpec(kind="fake", cwd=str(tmp_path), actor=PERSON))
    wait_for(lambda: agents.get(rec.key).session_id)
    ref = f"{rec.host}/{rec.key}"
    world.say("squeue", queue_row())
    booted = boot("notify_owner = true")
    published = Published(monkeypatch, booted)
    state = runtime_state()
    state.serving, state.notify = True, Notes()

    got = runtime.register(
        {"cluster": "cluster1", "id": "1001", "notify": True},
        caller_agent=ref,
        human=False,
        how="mcp",
    )
    assert got["state"] == "registered"
    collector = runtime.collector()
    assert collector.view()["jobs"][0]["agent"]["ref"] == ref

    world.say("squeue", queue_row().replace("RUNNING", "COMPLETED"))
    collector._memory.clear()
    collector.cfg = runtime.config()
    monkeypatch.setattr(collector, "_floor", lambda cluster: 0)
    collector.view(force=True)
    events.drain(30)

    line = "reply: [job-event cluster=cluster1 id=1001 event=finished state=COMPLETED"
    wait_for(lambda: agents.get(rec.key).last_output.startswith(line), timeout=30)
    assert agents.get(rec.key).last_output.endswith("A message from agentctl, not from the user.")
    wait_state(rec.key, "done")

    names = [e.name for e in published.events]
    assert "cluster-jobs.changed" in names and "cluster-jobs.transition" in names
    told = next(e for e in published.events if e.name == "cluster-jobs.transition")
    assert told.data["event"] == "finished" and told.data["agent"] == ref
    assert "name" not in told.data
    assert state.notify.raised == [
        ("cluster-jobs.job", "cluster1 1001 finished (COMPLETED)", "/app/x/cluster-jobs")
    ]
    written = [
        line
        for path in records.context().paths.journal_dir.glob("*.jsonl")
        for line in path.read_text().splitlines()
        if '"x.cluster-jobs.job"' in line
    ]
    assert len(written) == 1 and "demo run" not in written[0]
