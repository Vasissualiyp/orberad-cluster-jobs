from orberad_cluster_jobs import fixture_text, hints, norm, procs, snapshot
from orberad_cluster_jobs.settings import Cluster

NOW = 1_900_000_000.0
CLUSTER = Cluster(name="interactive1", scheduler="processes", nodes=("node01",))
SLURM = Cluster(name="cluster1", scheduler="slurm", ssh="cluster1-login")


def entry(pid, **values):
    return {"host": "node01", "pid": pid, "token": "aj-000001", **values}


def rows(*pids):
    return procs.parse_ps(fixture_text.ps(0, list(pids)))


def match(found, seen, prev=None):
    return procs.match(found, seen, CLUSTER, NOW, prev)


def test_verified_by_start_time_or_command():
    seen = rows(4001, 4002, 4003)
    by_time = match(entry(4001, started=norm.iso(NOW - 3600)), seen)
    assert (by_time["state"], by_time["verified"], by_time["elapsed_s"]) == ("RUNNING", True, 3600)
    by_cmd = match(entry(4001, cmd="python train.py"), seen)
    assert by_cmd["verified"] and by_cmd["id"] == "node01-4001"
    pid_only = match(entry(4002), seen)
    assert pid_only["state_class"] == "running" and not pid_only["verified"]


def test_zombie_vanished_and_reused():
    seen = rows(4001, 4003)
    known = {"started": norm.iso(NOW - 3600), "cmd": "python fit.py"}
    for pid in (4003, 4004):
        job = match(entry(pid, **known), seen)
        assert (job["state"], job["exit"], job["verified"]) == ("COMPLETED", None, True)
    reused = match(entry(4001, started=norm.iso(NOW - 90000), cmd="python other.py"), seen)
    assert reused["state"] == "COMPLETED"
    unsure = match(entry(4004), seen)
    assert unsure["state"] == "COMPLETED" and not unsure["verified"]


def test_an_unreachable_node_finishes_nothing():
    before = match(entry(4001, cmd="python train.py"), rows(4001))
    kept = match(entry(4001), None, before)
    assert (kept["state"], kept["source"]) == ("RUNNING", "cached")
    blank = match(entry(4001), None)
    assert (blank["state"], blank["state_class"], blank["verified"]) == ("UNKNOWN", "other", False)


def test_a_finished_process_stays_finished():
    done = match(entry(4004, cmd="python scan.py"), rows())
    again = match(entry(4004), rows(4001), done)
    assert again["state"] == "COMPLETED" and again["end"] == done["end"]


def test_the_pids_argument():
    assert procs.pids_arg([3, 1, 3]) == "1,3"


def test_both_snapshot_forms():
    text = (
        b"# generated 1899999000\n"
        b"JOBID|NAME|PARTITION|STATE|TIME|START_TIME|NODELIST(REASON)|ACCOUNT\n"
        b"1001|demo|run|part1|RUNNING|1:00:00|2030-03-17T16:46:40|node01|acct-a\n"
        b"1002|demo-train|part1|PENDING|0:00|N/A|(Priority)|acct-a\n"
        b"1003|demo-eval|part1|FAILED|00:10:00|1:0|2030-03-17T16:00:00|acct-a\n"
        b"1001|demo-run|part1|COMPLETED|01:00:00|0:0|2030-03-17T16:00:00|acct-a\n"
        b"1004|short\n"
    )
    parsed = snapshot.parse_snapshot(text, SLURM, NOW)
    jobs = {j["id"]: j for j in parsed.jobs}
    assert snapshot.snapshot_age_s(text, NOW) == 1000
    assert snapshot.snapshot_age_s(b"1001|x", NOW) is None
    run = jobs["1001"]
    assert (run["name"], run["state"], run["nodelist"], run["reason"]) == (
        "demo|run",
        "RUNNING",
        "node01",
        None,
    )
    assert (jobs["1002"]["reason"], jobs["1002"]["eta"]) == ("Priority", None)
    assert (jobs["1003"]["exit"], jobs["1003"]["end"]) == ("1:0", "2030-03-17T16:00:00Z")
    assert len(parsed.jobs) == 4 and parsed.parse_errors == 1
    assert {j["source"] for j in parsed.jobs if not j["parse_error"]} == {"snapshot"}


def test_csv_hints():
    text = b"status,job_id,project,note\nok,1001,demo-project,first try\n,,x,y\n"
    assert hints.parse_csv(text) == {"1001": {"project": "demo-project", "note": "first try"}}
    assert hints.parse_csv(b"a,b\n1,2\n") == {}
