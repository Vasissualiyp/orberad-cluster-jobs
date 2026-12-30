"""A machine that is not the collector asks it through the node ops; `@job:` references."""

import pytest
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.testing import plugins

from actl_cluster_jobs import nodeops, refs, runtime, workers
from actl_cluster_jobs.remote import Remote
from cj_app import TREE, boot, cli, make_world
from cj_world import queue_row

AGENT = {"surface": "mcp", "human": False, "agent": "box1/claude-a1b2", "role": "owner"}
PERSON = {"surface": "cli", "human": True, "agent": None, "role": "owner"}
VIEWER = {"surface": "web", "human": True, "agent": None, "role": "viewer"}


@pytest.fixture
def world(tmp_path, monkeypatch):
    made = make_world(tmp_path, monkeypatch)
    made.say("squeue", queue_row())
    return made


def across(host, op, payload, timeout):
    """The collector's side of `hosts.node.call`."""
    return getattr(nodeops, op.removeprefix("cluster-jobs."))({**payload, "from": "box2"})


def test_the_ops_answer_another_machine(world, tmp_path):
    boot()
    remote = Remote("box1", across, JsonStore(tmp_path / "remote.json", v=1), runtime.clock())
    assert [j["id"] for j in remote.view()["jobs"]] == ["1001"]
    assert remote.job("cluster1/1001")["state"] == "RUNNING"
    got = remote.register(
        {"cluster": "cluster1", "id": "1001"},
        caller_agent=AGENT["agent"],
        human=False,
        how="mcp",
    )
    assert got["state"] == "registered"
    assert remote.refresh(["cluster1"])["throttled"]
    assert remote.gc() == 0


def test_who_may_change_something(world):
    boot()
    req = {"cluster": "cluster1", "id": "1001"}
    with pytest.raises(Refused):
        nodeops.register({"req": req, "actor": VIEWER})
    with pytest.raises(Refused):
        nodeops.register({"req": req, "actor": {"surface": "cli"}})
    with pytest.raises(Refused):
        nodeops.gc({"actor": AGENT})
    assert nodeops.gc({"actor": PERSON}) == {"removed": 0}
    with pytest.raises(Refused):
        nodeops.view({"clusters": "cluster1"})


def test_a_machine_without_clusters_answers_no_op():
    plugins.boot_with(TREE, backend="real")
    with pytest.raises(Refused):
        nodeops.view({})


def test_a_job_reference(world):
    boot()
    with pytest.raises(NotFound):
        refs.resolve("cluster1/1001")  # nothing is polled within the 2 s of a reference
    runtime.collector().view()
    got = refs.resolve("cluster1/1001")
    assert got["label"] == "cluster1/1001 RUNNING" and len(got["instruction"]) <= 300
    assert "workdir: " in got["text"] and len(got["text"]) <= 4000
    with pytest.raises(NotFound):
        refs.resolve("cluster1/9999")


def test_the_notify_worker_asks_only_while_somebody_waits(world):
    boot()
    calls = world.answers / "calls"
    workers.notify_pass(None)
    assert not calls.exists()  # nobody is to be told
    boot("notify_agent = true")
    workers.notify_pass(None)
    assert calls.exists()


def test_a_machine_that_is_not_the_collector_says_when_it_cannot_ask(world):
    booted = boot('collector = "box2"')  # a machine this inventory does not know
    assert runtime.is_remote() and runtime.configured() and runtime.collector() is None
    status, out, err = cli(booted, "ls")
    assert status == 0, err
    assert "collector box2" in out and "no jobs" in out
    assert not (world.answers / "calls").exists()  # its own clusters are not asked
