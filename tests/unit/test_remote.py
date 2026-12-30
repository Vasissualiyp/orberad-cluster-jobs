from __future__ import annotations

import pytest
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.store import JsonStore

from actl_cluster_jobs.remote import Remote

A = "box1/claude-a1b2"
VIEW = {
    "v": 1,
    "rev": "00000001",
    "generated": "2030-03-17T17:46:40Z",
    "configured": True,
    "collector": "box2",
    "errors": [],
    "clusters": [{"cluster": "cluster1", "stale": False, "error": None, "ok_ts": None}],
    "jobs": [{"key": "cluster1/1001", "cluster": "cluster1", "state": "RUNNING", "source": "live"}],
}


class Node:
    """Stands for `hosts.node.call`."""

    def __init__(self):
        self.up, self.calls = True, []

    def __call__(self, host, op, payload, timeout):
        if not self.up:
            raise Refused("host_down", "box2 does not answer")
        self.calls.append((op, payload))
        return VIEW if op == "cluster-jobs.view" else {"ok": True, "state": "registered"}

    def registered(self):
        return [p["req"] for op, p in self.calls if op == "cluster-jobs.register"]


@pytest.fixture
def world(tmp_path):
    node, clock = Node(), FakeClock()
    return node, clock, Remote("box2", node, JsonStore(tmp_path / "remote.json"), clock)


def add(remote, job_id):
    req = {"cluster": "cluster1", "id": job_id}
    return remote.register(req, caller_agent=A, human=False, how="mcp")


def test_stored_view_is_stale_while_the_collector_is_away(world):
    node, clock, remote = world
    assert remote.view()["jobs"][0]["source"] == "live"
    node.up = False
    assert remote.view()["clusters"][0]["stale"] is False  # still the 30 s cache
    clock.advance(31)
    old = remote.view()
    row = old["clusters"][0]
    assert row["stale"] and row["error"] == "collector box2 unreachable"
    assert old["jobs"][0]["source"] == "cached"
    with pytest.raises(Refused, match="unreachable"):
        remote.job("cluster1/1001")


def test_queued_registrations_are_replayed_oldest_first(world):
    node, clock, remote = world
    node.up = False
    first = add(remote, "1001")
    assert first["state"] == "queued" and first["key"] == "cluster1/1001"
    made = clock.now()
    clock.advance(100)
    add(remote, "1002")
    node.up = True
    add(remote, "1003")
    sent = node.registered()
    assert [r["id"] for r in sent] == ["1001", "1002", "1003"]
    assert sent[0]["at"] == made and sent[0]["token"] == first["token"]
    assert node.calls[0][1]["actor"]["agent"] == A
    remote.view()
    assert len(node.registered()) == 3  # sent once


def test_a_queued_registration_is_dropped_after_a_week(world):
    node, clock, remote = world
    node.up = False
    add(remote, "1001")
    clock.advance(7 * 86400 + 1)
    node.up = True
    remote.view()
    assert node.registered() == []
