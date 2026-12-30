"""The fixture as the collector sees it: parsed, attributed and stepped through time."""

import logging

import pytest
from orberad.kernel.clock import FakeClock
from orberad.kernel.store import JsonStore

from orberad_cluster_jobs import fixture, fixture_text, view
from orberad_cluster_jobs.attrib import Context, attribute
from orberad_cluster_jobs.collector import Collector
from orberad_cluster_jobs.evidence import AgentFacts, History, Mentions
from orberad_cluster_jobs.registry import Registry
from orberad_cluster_jobs.transitions import diff

PURPOSES = ("stream", "parent", "background", "handoff", "unseen")
REFS = {purpose: f"box1/claude-{purpose}" for purpose in PURPOSES}


def agent(purpose, handoff_to=()):
    return AgentFacts(
        REFS[purpose], "claude", "idle", "", None, None, True, "", False, handoff_to, "", "", ""
    )


@pytest.fixture
def world(tmp_path):
    clock = FakeClock(fixture.FIXED_START)

    def stores(name):
        return JsonStore(tmp_path / f"{name}.json", clock=clock)

    registry = Registry(stores("registry"), fixture.CONFIG, clock)
    entries = fixture.seed_entries(REFS, [], clock.now())
    stores("registry").update(lambda data: {**data, "entries": entries})
    facts = [agent(p) for p in ("stream", "parent", "background", "unseen")]
    facts.append(agent("handoff", (REFS["unseen"],)))

    def attributor(jobs, _cfg):
        history = History(stores("states"), clock)
        mentions = Mentions(stores("mentions"), lambda ref: None, clock)
        return attribute(jobs, Context(facts, history, mentions, registry.entries(), clock.now()))

    collector = Collector(
        fixture.CONFIG,
        fixture.FixtureRunner(clock),
        stores,
        clock,
        logging.getLogger("test"),
        tmp_path / "cache",
        attributor,
        registry,
    )
    return clock, collector


def by_key(found):
    return {job["key"]: job for job in found["jobs"]}


def test_every_cluster_shows_its_state(world):
    _, collector = world
    found = collector.view()
    rows = {row["cluster"]: row for row in found["clusters"]}
    assert list(rows) == ["cluster1", "cluster2", "interactive1", "cluster3", "cluster2-gpu"]
    assert not rows["cluster1"]["stale"] and rows["cluster1"]["capacity"]["cpus"] == 2048
    assert (rows["cluster3"]["stale"], rows["cluster3"]["source"]) == (True, "never")
    assert rows["cluster3"]["error"].startswith("ssh: ")
    assert rows["interactive1"]["error"] == "unreachable: node02"
    assert fixture_text.SECRET not in str(found)
    assert by_key(found)["cluster1/1001"]["local_workdir"] == "/home/alice/src/demo-project"


def test_every_way_of_attribution(world):
    _, collector = world
    jobs = by_key(collector.view())
    expected = {
        "cluster1/1002": ("stream", "registered"),
        "cluster1/1001": ("parent", "stamped"),
        "cluster1/1003": ("background", "bound"),
        "cluster1/1101": ("handoff", "registered"),
    }
    for key, (purpose, via) in expected.items():
        assert (jobs[key]["agent"]["ref"], jobs[key]["agent"]["via"]) == (REFS[purpose], via), key
    assert jobs["cluster1/1101"]["tracked_by"] == REFS["unseen"]


def test_the_processes(world):
    _, collector = world
    jobs = by_key(collector.view())
    got = {
        key.split("/")[1]: (job["state"], job["verified"])
        for key, job in jobs.items()
        if job["cluster"] == "interactive1"
    }
    assert got == {
        "node01-4001": ("RUNNING", True),
        "node01-4002": ("RUNNING", False),
        "node01-4003": ("COMPLETED", True),
        "node01-4004": ("COMPLETED", True),
        "node02-4005": ("UNKNOWN", False),
    }


def test_stepping_the_clock_moves_the_jobs(world):
    clock, collector = world
    first = collector.view()
    clock.advance(300)
    second = collector.view()
    assert by_key(second)["cluster1/1004"]["state"] == "RUNNING"
    assert ("cluster1/1004", "started") in {(t["key"], t["event"]) for t in diff(first, second)}
    clock.advance(300)
    third = collector.view()
    assert by_key(third)["cluster1/1001"]["state"] == "COMPLETED"
    assert ("cluster1/1001", "finished") in {(t["key"], t["event"]) for t in diff(second, third)}


def test_an_array_key_answers_with_its_tasks(world):
    _, collector = world
    job = collector.job("cluster1/2001")
    assert (job["id"], job["state_class"], job["array_n"]) == ("2001", "running", 20)
    assert len(job["tasks"]) == 4
    batch = collector.job("cluster2/3001")
    assert batch["array_n"] == 4 and len(batch["tasks"]) == 3
    assert view.folded([], "cluster1/2001") is None


def test_a_new_process_registration_is_asked_at_once(world):
    _, collector = world
    before = len([j for j in collector.view()["jobs"] if j["cluster"] == "interactive1"])
    collector.registry.register(
        {"cluster": "interactive1", "host": "node01", "pid": 4999},
        caller_agent=REFS["stream"],
        human=False,
        how="mcp",
    )
    after = [j for j in collector.view()["jobs"] if j["cluster"] == "interactive1"]
    assert len(after) == before + 1
