"""The events of a job come from the web server alone: a command line that sees the same change
says nothing, so nothing is told twice."""

from agentctl_core.agents import records

from actl_cluster_jobs import runtime
from cj_app import boot, cli, make_world, runtime_state
from cj_world import queue_row


def journal_lines() -> list[str]:
    return [
        line
        for path in records.context().paths.journal_dir.glob("*.jsonl")
        for line in path.read_text().splitlines()
        if '"x.cluster-jobs.job"' in line
    ]


def test_only_the_serving_process_publishes(tmp_path, monkeypatch):
    world = make_world(tmp_path, monkeypatch)
    world.say("squeue", queue_row().replace("RUNNING", "PENDING"))
    booted = boot()
    published = []
    monkeypatch.setattr(booted.bus, "publish", published.append)
    assert not runtime_state().serving
    assert cli(booted, "ls")[0] == 0
    monkeypatch.setattr(runtime.collector(), "_floor", lambda cluster: 0)

    world.say("squeue", queue_row())  # it started
    status, out, _ = cli(booted, "ls", "--fresh", "--state", "all")
    assert status == 0 and "RUNNING" in out
    assert published == [] and journal_lines() == []

    # the same change seen by the web server is told, once
    runtime_state().serving = True
    world.say("squeue", queue_row().replace("RUNNING", "COMPLETED"))
    assert cli(booted, "ls", "--fresh")[0] == 0
    names = [event.name for event in published]
    assert "cluster-jobs.changed" in names and "cluster-jobs.transition" in names
    assert len(journal_lines()) == 1
