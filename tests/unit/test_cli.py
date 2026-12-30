"""`actl cluster-jobs` against the stand-ins."""

import pytest
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.testing import plugins

from actl_cluster_jobs import runtime
from cj_app import TREE, boot, cli, cli_json, make_world, runtime_state
from cj_world import queue_row

AGENT = "box1/claude-a1b2"


@pytest.fixture
def world(tmp_path, monkeypatch):
    return make_world(tmp_path, monkeypatch)


@pytest.fixture
def person(monkeypatch):
    """The tests may run inside an agent; these stand in for a person."""
    monkeypatch.delenv("ACTL_AGENT", raising=False)
    monkeypatch.setattr("agentctl_core.agents.rails._under_harness", lambda pid, proc: False)


def test_nothing_configured_says_how_to(person):
    booted = plugins.boot_with(TREE, backend="real")
    status, out, _ = cli(booted, "ls")
    assert status == 0 and "No cluster configured" in out and "[[plugins.cluster-jobs" in out
    assert cli(booted)[:2] == (0, out)
    assert cli(booted, "show", "cluster1/1")[0] == 2
    status, out, _ = cli(booted, "guide")
    assert status == 0 and "cluster-jobs_register" in out


def test_ls_show_and_unknown(world, person):
    world.say("squeue", queue_row())
    booted = boot()
    status, out, err = cli(booted, "ls")
    assert status == 0, err
    assert "cluster1  live" in out and "demo run" in out and "1001" in out
    assert cli_json(booted, "ls", "--state", "pending")["jobs"] == []
    assert cli_json(booted, "show", "cluster1/1001")["state"] == "RUNNING"
    assert cli(booted, "show", "cluster1/9999")[0] == 4


def test_register_as_a_person_and_as_an_agent(world, person, monkeypatch):
    world.say("squeue", queue_row())
    booted = boot()
    args = ("register", "--cluster", "cluster1", "--id", "1001")
    assert cli(booted, *args)[0] == 2  # a person names the agent
    assert cli(booted, *args, "--agent", "box1/claude-none")[0] == 2  # that must exist
    monkeypatch.setenv("ACTL_AGENT", "claude-a1b2")
    assert cli(booted, *args, "--agent", AGENT)[0] == 2  # an agent does not name one
    got = cli_json(booted, *args)
    assert got["key"] == "cluster1/1001" and got["token"].startswith("aj-")
    status, out, _ = cli(booted, "ls", "--agent", "me")
    assert status == 0 and f"{AGENT} ✓" in out
    status, _, err = cli(booted, "gc")
    assert status == 2 and "owner" in err


def test_an_unknown_agent_registers_nothing(world, person, monkeypatch):
    booted = boot()
    monkeypatch.setattr("agentctl_core.agents.rails._under_harness", lambda pid, proc: True)
    status, _, err = cli(booted, "register", "--cluster", "cluster1", "--id", "1001")
    assert status == 2 and "identity" in err


def test_refresh_waits_and_says_what_was_throttled(world, person):
    world.say("squeue", queue_row())
    booted = boot()
    assert cli(booted, "refresh", "cluster1")[1] == "refreshed: cluster1\n"
    assert "throttled: cluster1" in cli(booted, "refresh", "cluster1")[1]
    assert (world.answers / "calls").read_text().count("squeue --me -h") == 1


class Stepped(FakeClock):
    """Time passes in `sleep`, and then something happens."""

    def __init__(self, then) -> None:
        super().__init__(FakeClock().now())
        self.then = then

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)
        self.then()


def watched(world, monkeypatch, then, *argv):
    world.say("squeue", queue_row())
    booted = boot("ttl_s = 30")
    ticking = Stepped(then)
    monkeypatch.setattr(runtime, "clock", lambda: ticking)
    assert runtime_state().backend is None
    return cli(booted, "watch", *argv)


def test_watch_ends_when_the_job_does(world, person, monkeypatch):
    done = queue_row().replace("RUNNING", "COMPLETED")
    status, out, err = watched(
        world, monkeypatch, lambda: world.say("squeue", done), "cluster1/1001"
    )
    assert status == 0, err
    assert out == "cluster1/1001 - -> RUNNING\ncluster1/1001 RUNNING -> COMPLETED\n"


def test_watch_times_out_and_refuses_an_unknown_key(world, person, monkeypatch):
    status, out, _ = watched(world, monkeypatch, lambda: None, "cluster1/1001", "--timeout", "90")
    assert status == 3 and "timeout" in out
    booted = boot()
    assert cli(booted, "watch", "cluster1/9999")[0] == 4
