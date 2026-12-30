from __future__ import annotations

import dataclasses

import pytest
from agentctl_core.agents import records
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import RateLimited, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore

from actl_cluster_jobs import norm
from actl_cluster_jobs.registry import Registry
from actl_cluster_jobs.settings import Cluster, Config

A, B = "box1/claude-a1b2", "box1/claude-c3d4"
CFG = Config(clusters=(Cluster(name="cluster1", scheduler="slurm", ssh="cluster1-login"),))
WORKDIR = "/scratch/alice/demo-project"


@pytest.fixture
def clock():
    """Also the clock of core's shared counters, which live in this test's own home."""
    clock = FakeClock()
    paths = Paths.from_env()
    paths.ensure()
    restore = records.use(dataclasses.replace(records.context(), paths=paths, clock=clock))
    yield clock
    restore()


@pytest.fixture
def registry(tmp_path, clock):
    return Registry(JsonStore(tmp_path / "registry.json"), CFG, clock)


def add(registry, caller=A, **req):
    req = {"cluster": "cluster1", **req}
    return registry.register(req, caller_agent=caller, human=False, how="mcp")


def job(job_id, clock, **values):
    row = norm.blank("cluster1", job_id)
    row.update(workdir=WORKDIR, name="demo-run", submit=norm.iso(clock.now() + 60))
    row.update(values)
    return row


def test_who_may_register_for_whom(registry):
    with pytest.raises(Refused, match="only its own"):
        add(registry, id="1001", agent=B)
    with pytest.raises(Refused, match="pass --agent"):
        registry.register(
            {"cluster": "cluster1", "id": "1"}, caller_agent=None, human=True, how="cli"
        )
    req = {"cluster": "cluster1", "id": "1001", "agent": A}
    with pytest.raises(Refused, match="no agent"):
        registry.register(req, caller_agent=None, human=True, how="cli", known_refs=lambda r: False)
    answer = registry.register(req, caller_agent=None, human=True, how="cli")
    assert answer["key"] == "cluster1/1001" and answer["state"] == "registered"
    assert answer["token"] in answer["hint"]
    with pytest.raises(Refused, match="note"):
        add(registry, id="1002", note="-")


def test_second_agent_is_recorded_and_only_a_successor_may_track(registry):
    first = add(registry, id="1001")
    second = add(registry, B, id="1001")
    assert second["also"] == A and second["token"] == first["token"]
    with pytest.raises(Refused, match="successor"):
        add(registry, B, id="1001", track=True)
    registry.register(
        {"cluster": "cluster1", "id": "1001", "track": True},
        caller_agent=B,
        human=False,
        how="mcp",
        successor_of=lambda agent, holder: (agent, holder) == (B, A),
    )
    (entry,) = registry.entries()
    assert (entry["agent"], entry["also"], entry["tracker"]) == (A, [B], B)


def test_a_job_stamped_for_another_agent_is_not_taken(registry, clock):
    token = add(registry, workdir=WORKDIR, script="run.sh")["token"]
    jobs = {"cluster1/1001": job("1001", clock, token=token)}
    with pytest.raises(Refused, match="stamped for another agent"):
        registry.register(
            {"cluster": "cluster1", "id": "1001"},
            caller_agent=B,
            human=False,
            how="mcp",
            jobs=jobs,
        )


def test_pending_binds_one_job_within_half_an_hour(registry, clock):
    token = add(registry, workdir=WORKDIR, name="demo-run")["token"]
    late = job("1000", clock, submit=norm.iso(clock.now() + 1801))
    tasks = [job("2001_1", clock, array_parent="2001"), job("2001_2", clock, array_parent="2001")]
    registry.bind([late, *tasks])
    assert "_entry" not in late and [t["_entry"] for t in tasks] == [token, token]
    (entry,) = registry.entries()
    assert entry["id"] == "2001" and entry["bound_at"]


def test_two_pending_candidates_bind_nothing(registry, clock):
    add(registry, workdir=WORKDIR, name="demo-run")
    add(registry, B, workdir=WORKDIR, script="demo-run")
    row = job("1001", clock)
    registry.bind([row])
    assert "_entry" not in row


def test_sixty_registrations_an_hour(registry, clock):
    for n in range(60):
        add(registry, id=str(1000 + n))
    with pytest.raises(RateLimited):
        add(registry, id="2000")
    add(registry, B, id="2000")
    clock.advance(3600)
    add(registry, id="2001")


def test_gc_timings(registry, clock):
    add(registry, workdir=WORKDIR, name="never-submitted")
    add(registry, id="1001")
    done = job("1001", clock, state_class="done")
    registry.bind([done])
    registry.mark_ended([done])
    clock.advance(8 * 86400 - 10)
    assert registry.gc() == 0
    clock.advance(20)
    assert registry.gc() == 1  # the pending one: a day to bind, a week more
    clock.advance(22 * 86400)
    assert registry.gc() == 1
    assert registry.entries() == []
