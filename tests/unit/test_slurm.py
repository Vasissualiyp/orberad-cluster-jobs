from collections import Counter

from orberad_cluster_jobs import fixture, fixture_text, slurm

CLUSTER = fixture.CONFIG.clusters[0]
NOW = fixture.FIXED_START
FOLDERS = list(fixture_text.FOLDERS)


def parse(t=0, max_jobs=3000, out=None):
    out = out or fixture_text.slurm_poll(t, FOLDERS)
    return slurm.parse_poll(out, CLUSTER, NOW + t, 48, max_jobs)


def by_id(parsed):
    return {job["id"]: job for job in parsed.jobs}


def test_the_classes_of_the_fixture():
    parsed = parse()
    counts = Counter(j["state_class"] for j in parsed.jobs if not j["parse_error"])
    assert counts == {
        "running": 4,
        "pending": 13,
        "done": 1,
        "failed": 3,
        "cancelled": 1,
        "other": 1,
    }
    assert (parsed.parse_errors, parsed.failed, parsed.history_ok) == (1, "", True)


def test_fields_of_a_running_and_a_pending_job():
    jobs = by_id(parse())
    job = jobs["1001"]
    assert (job["queue"], job["account"], job["cpus"], job["gpus"]) == ("part1", "acct-a", 32, 1)
    assert (job["elapsed_s"], job["left_s"], job["limit_s"]) == (1800, 84600, 86400)
    assert job["token"] == fixture_text.STAMP
    assert job["stdout"] == "/scratch/alice/demo-project/slurm-1001.out"
    assert jobs["1002"]["eta"] == "2030-03-17T18:01:40Z" and jobs["1002"]["reason"] == "Priority"
    assert jobs["1005"]["dependency"] == "afterok:1001"
    assert jobs["1105"]["state"] == "CANCELLED" and jobs["1103"]["exit"] == "0:9"


def test_arrays():
    jobs = by_id(parse())
    rest = jobs["2001_[4-20]"]
    assert (rest["array_parent"], rest["array_task"], rest["array_n"]) == ("2001", "[4-20]", 17)
    assert (jobs["2001_3"]["array_parent"], jobs["2001_3"]["array_task"]) == ("2001", "3")


def test_hostile_and_broken_rows():
    jobs = by_id(parse())
    piped = jobs["1008"]
    assert piped["name"] == fixture_text.PIPED_NAME and piped["workdir"].endswith("/sample-app")
    broken = jobs["1007"]
    assert broken["parse_error"] and 0 < len(broken["raw"]) <= 500
    assert jobs["1009"]["name"] == fixture_text.HOSTILE_NAME
    assert jobs["1010"]["name"] == "demo-red" and jobs["1011"]["name"] == "demognp.exe"
    assert len(jobs["1012"]["name"]) == 200
    assert jobs["1013"]["token"] == "aj-0b1c2d"
    assert jobs["1014"]["name"] == "demo-�-run"
    assert len([j for j in parse().jobs if j["id"] == "1002"]) == 1


def test_a_name_with_a_line_break_stays_one_row():
    row = fixture_text.slurm_poll(0, FOLDERS).decode(errors="replace")
    parsed = parse(out=row.replace("demo-train", "demo\ntrain", 1).encode())
    assert by_id(parsed)["1002"]["name"] == "demo train"
    assert parsed.parse_errors == 1


def test_the_cap_keeps_running_first():
    parsed = parse(max_jobs=6)
    assert parsed.truncated and len(parsed.jobs) == 6
    assert Counter(j["state_class"] for j in parsed.jobs)["running"] == 4


def test_a_failed_list_is_not_an_empty_one():
    out = fixture_text.slurm_poll(0, FOLDERS)
    for broken in (out.replace(b"squeue 0", b"squeue 1"), out[:200]):
        parsed = parse(out=broken)
        assert parsed.failed and parsed.jobs == []
    assert "not found" in parse(out=out.replace(b"squeue 0", b"squeue 127")).failed


def test_a_failed_accounting_keeps_the_live_rows():
    out = fixture_text.slurm_poll(0, FOLDERS).replace(b"sacct 0", b"sacct 1")
    parsed = parse(out=out)
    assert not parsed.failed and not parsed.history_ok
    assert parsed.errors == ["sacct failed (exit 1)"]
    assert "1001" in by_id(parsed) and "1101" not in by_id(parsed)


def test_old_history_is_left_out():
    parsed = slurm.parse_poll(
        fixture_text.slurm_poll(0, FOLDERS), CLUSTER, NOW + 50 * 3600, 48, 100
    )
    assert "1101" not in by_id(parsed)


def test_the_fill():
    found = slurm.parse_fill(fixture_text.slurm_fill("1101", FOLDERS), "UTC")
    assert found["stdout"].endswith("/1101.out") and found["stderr"].endswith("/1101.err")
    assert found["efficiency"] == {
        "cpu_pct": 37.5,
        "mem_peak": "2048000K",
        "mem_req": "64G",
        "elapsed_s": 3600,
        "limit_s": 86400,
    }
