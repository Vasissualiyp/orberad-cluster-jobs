from __future__ import annotations

import dataclasses
import logging
import threading

import pytest
from orberad.kernel.clock import FakeClock
from orberad.kernel.store import JsonStore

from orberad_cluster_jobs.collector import Collector
from orberad_cluster_jobs.reach import Result
from orberad_cluster_jobs.registry import Registry
from orberad_cluster_jobs.settings import Cluster, Config

A = "box1/claude-a1b2"
MARK, RC = "@@ORBERAD-CJ@@", "@@ORBERAD-CJ-RC@@"


def squeue_row(job_id="1001", state="RUNNING"):
    fields = [job_id, job_id, "N/A", state, "None", "part1", "acct-a", "normal", "1", "4"]
    fields += ["N/A", "4G", "1:00:00", "50:00", "10:00", "2030-03-17T17:00:00"]
    fields += ["2030-03-17T17:01:00", "", "node01", "", "demo-run", "/scratch/alice/demo-project"]
    return "|~|".join(fields)


def poll_output(*rows, code=0):
    lines = [*rows, f"{RC} squeue {code}", MARK, f"{RC} start 0", MARK, f"{RC} sacct 0"]
    return ("\n".join(lines) + "\n").encode()


class Runner:
    def __init__(self):
        self.calls, self.down, self.snapshot = [], False, b""
        self.gate = None

    def run(self, cluster, name, args, *, timeout, node=""):
        self.calls.append(name)
        if self.gate:
            self.gate.wait(5)
        if name == "read_file":
            return Result(0, self.snapshot, b"")
        if self.down:
            return Result(255, b"", b"Permission denied (publickey,password).")
        if name == "slurm_fill":
            return Result(0, b"JobId=1001 StdOut=/scratch/alice/out.txt\n" + MARK.encode(), b"")
        return Result(0, poll_output(squeue_row()), b"")


def config(**cluster):
    one = Cluster(name="cluster1", scheduler="slurm", ssh="cluster1-login")
    return Config(
        clusters=(dataclasses.replace(one, **cluster),),
        paths=(("/scratch/alice", "/home/alice/src", ""),),
    )


@pytest.fixture
def make(tmp_path):
    clock, runner = FakeClock(), Runner()

    def stores(name):
        return JsonStore(tmp_path / f"{name}.json")

    def build(cfg=None, **extra):
        cfg = cfg or config()
        log = logging.getLogger("test")
        return Collector(cfg, runner, stores, clock, log, tmp_path / "cache", **extra)

    build.clock, build.runner, build.stores = clock, runner, stores
    return build


def test_cached_until_the_ttl_and_paths_are_local(make):
    collector = make()
    job = collector.view()["jobs"][0]
    assert job["local_workdir"] == "/home/alice/src/demo-project"
    collector.view()
    assert make.runner.calls == ["slurm_poll"]
    make.clock.advance(121)
    collector.view()
    assert make.runner.calls == ["slurm_poll"] * 2


@pytest.mark.parametrize(("min_interval", "retry"), [(0, 15), (100, 95)])
def test_refresh_is_throttled(make, min_interval, retry):
    collector = make(config(min_interval_s=min_interval))
    collector.view()
    make.clock.advance(5)
    answer = collector.refresh()
    assert answer == {"refreshing": [], "throttled": [{"cluster": "cluster1", "retry_s": retry}]}
    collector.view(force=True)
    assert make.runner.calls == ["slurm_poll"]
    make.clock.advance(retry)
    collector.view(force=True)
    assert make.runner.calls == ["slurm_poll"] * 2


def test_a_failed_poll_keeps_the_rows_as_stale(make):
    collector = make()
    good = collector.view()["clusters"][0]
    make.runner.down = True
    make.clock.advance(121)
    bad = collector.view()
    row = bad["clusters"][0]
    assert row["stale"] and row["error"] and row["ok_ts"] == good["ok_ts"]
    assert row["poll_ts"] != good["poll_ts"]
    assert [j["source"] for j in bad["jobs"]] == ["cached"]


def test_the_snapshot_stands_in_for_a_failed_poll(make):
    make.runner.down = True
    make.runner.snapshot = b"1002|demo-run|part1|RUNNING|1:00|2030-03-17T17:00:00|None|acct-a\n"
    found = make(config(snapshot_file="/scratch/alice/queue.txt")).view()
    assert [(j["id"], j["source"]) for j in found["jobs"]] == [("1002", "snapshot")]
    assert found["clusters"][0]["stale"] and found["clusters"][0]["source"] == "snapshot"


def test_two_callers_at_once_poll_once(make):
    make.runner.gate = threading.Event()
    collector = make()
    found = []
    threads = [threading.Thread(target=lambda: found.append(collector.view())) for _ in range(2)]
    for thread in threads:
        thread.start()
    threading.Timer(0.2, make.runner.gate.set).start()
    for thread in threads:
        thread.join(10)
    assert make.runner.calls == ["slurm_poll"]
    assert [len(v["jobs"]) for v in found] == [1, 1]


def test_after_a_restart_the_last_view_is_stale(make):
    make().view()
    make.clock.advance(10)
    last = make().last()
    assert last["clusters"][0]["stale"] and last["jobs"][0]["source"] == "cached"
    assert make.runner.calls == ["slurm_poll"]


def test_registration_attribution_and_listener(make):
    cfg = config()
    registry = Registry(make.stores("registry"), cfg, make.clock)
    seen, asked = [], []

    def attributor(jobs, _cfg):
        asked.append([j.get("_entry") for j in jobs])
        return {j["key"]: {"ref": A, "via": "registered"} for j in jobs if j.get("_entry")}

    collector = make(cfg, registry=registry, attributor=attributor)
    collector.on_view = lambda old, new: seen.append((old, new))
    assert collector.view()["jobs"][0]["agent"] is None
    req = {"cluster": "cluster1", "id": "1001", "note": "baseline", "notify": True}
    token = registry.register(req, caller_agent=A, human=False, how="mcp")["token"]
    job = collector.view()["jobs"][0]  # no new poll, but the registry changed
    assert (job["agent"]["ref"], job["tracked_by"], job["note"]) == (A, A, "baseline")
    assert job["notify"] and "_entry" not in job
    collector.view()
    assert asked == [[None], [token]]
    assert [old is None for old, _ in seen] == [True, False]


def test_job_detail_is_filled_once(make):
    collector = make()
    first = collector.job("cluster1/1001")
    assert collector.job("cluster1/1001")["stdout"] == first["stdout"]
    assert make.runner.calls.count("slurm_fill") == 1
    assert collector.job("cluster1/9999") is None
