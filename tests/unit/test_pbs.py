import json

from orberad_cluster_jobs import fixture, fixture_text, pbs

CLUSTER = fixture.CONFIG.clusters[1]
NOW = fixture.FIXED_START
FOLDERS = list(fixture_text.FOLDERS)


def parse(out=None, later=0, max_jobs=3000):
    out = out or fixture_text.pbs_poll(0, FOLDERS)
    return pbs.parse_poll(out, CLUSTER, NOW + later, 48, max_jobs)


def by_id(parsed):
    return {job["id"]: job for job in parsed.jobs}


def test_states_queues_and_the_other_owner():
    jobs = by_id(parse())
    assert "3107" not in jobs
    got = {i: (j["state"], j["state_class"]) for i, j in jobs.items()}
    assert got["3101"] == ("QUEUED", "pending")
    assert got["3102"] == ("HELD", "pending")
    assert got["3103"] == ("RUNNING", "running")
    assert got["3104"] == ("EXITING", "running")
    assert got["3105"] == ("Z", "other")
    assert got["3201"] == ("COMPLETED", "done")
    assert got["3202"] == ("FAILED", "failed")
    assert (jobs["3106"]["cluster"], jobs["3103"]["cluster"]) == ("cluster2-gpu", "cluster2")
    assert jobs["3202"]["exit"] == "271:0"


def test_fields():
    jobs = by_id(parse())
    job = jobs["3103"]
    assert (job["cpus"], job["gpus"], job["nodes"], job["account"]) == (8, 1, 1, "acct-b")
    assert (job["elapsed_s"], job["left_s"], job["token"]) == (900, 85500, "aj-0c1d2e")
    assert job["nodelist"] == "node01"
    assert job["stdout"] == "/scratch/alice/demo-project/demo-pbs-run.out"
    queued = jobs["3101"]
    assert queued["eta"] == "2030-03-17T18:06:40Z" and queued["reason"].startswith("Not running")
    assert jobs["3201"]["efficiency"]["cpu_pct"] == 75.0
    assert jobs["3001[]"]["array_n"] == 4 and jobs["3001[1]"]["array_parent"] == "3001"


def test_no_other_variable_leaves_the_parser():
    text = json.dumps(parse().jobs)
    assert "SECRET_TOKEN" not in text and fixture_text.SECRET not in text


def test_old_history_is_dropped():
    jobs = by_id(parse(later=50 * 3600))
    assert "3201" not in jobs and "3101" in jobs


def test_no_jobs_is_not_a_failure():
    out = (
        b"@@ORBERAD-CJ-USER@@ alice\n@@ORBERAD-CJ-RC@@ list 0\n"
        b"@@ORBERAD-CJ@@\n@@ORBERAD-CJ-RC@@ hlist 0\n"
    )
    parsed = parse(out)
    assert (parsed.jobs, parsed.failed, parsed.history_ok) == ([], "", True)


def test_a_failed_list_or_broken_json_fails_the_poll():
    out = fixture_text.pbs_poll(0, FOLDERS)
    assert parse(out.replace(b"list 0", b"list 1")).failed == "qselect failed (exit 1)"
    assert parse(out[:400]).failed
    head = b"@@ORBERAD-CJ-USER@@ alice\n@@ORBERAD-CJ-RC@@ list 0\n"
    tail = b"@@ORBERAD-CJ-RC@@ full 1\n@@ORBERAD-CJ@@\n@@ORBERAD-CJ-RC@@ hlist 0\n"
    assert parse(head + b"{ broken\n" + tail).failed
    assert parse(head + tail).failed
    # a job that ended meanwhile: qstat says so with its exit code and still answers
    assert not parse(out.replace(b"full 0", b"full 153")).failed


def test_a_failed_history_keeps_the_live_rows():
    out = fixture_text.pbs_poll(0, FOLDERS).replace(b"hlist 0", b"hlist 1")
    parsed = parse(out)
    assert not parsed.failed and not parsed.history_ok and "3103" in by_id(parsed)


def test_the_fill():
    text = json.dumps({"Jobs": {"3201.pbs1": fixture_text._finished(FOLDERS)["Jobs"]["3201.pbs1"]}})
    found = pbs.parse_fill(text.encode(), "UTC")
    assert found["stderr"].endswith("/demo-done.err") and found["efficiency"]["elapsed_s"] == 3600
