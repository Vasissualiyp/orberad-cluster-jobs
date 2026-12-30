"""The real script constants, run by a local shell through the stand-in ssh. The stand-ins are
the only "clusters" anybody contacts."""

import json
import os
import pwd
import time

import pytest

from cj_world import World, past_row, queue_row
from orberad_cluster_jobs import commands, pbs, procs, reach, slurm
from orberad_cluster_jobs.settings import Cluster

SLURM = Cluster(name="cluster1", scheduler="slurm", ssh="cluster1-login")
PBS = Cluster(name="cluster2", scheduler="pbs", ssh="cluster2-login")
NODES = Cluster(name="interactive1", scheduler="processes", nodes=("node01",))
NOW = time.time()


@pytest.fixture
def world(tmp_path, monkeypatch):
    made = World(tmp_path)
    monkeypatch.setenv("PATH", str(made.bin))
    for name, value in made.env().items():
        monkeypatch.setenv(name, value)
    return made


def slurm_poll(world):
    result = world.run(SLURM, "slurm_poll", commands.slurm_poll_args(48))
    assert result.rc == 0, result.err
    return slurm.parse_poll(result.out, SLURM, NOW, 48, 100)


def test_a_slurm_poll(world):
    world.say("squeue", queue_row())
    world.say("sacct", past_row())
    parsed = slurm_poll(world)
    assert [(j["id"], j["state_class"]) for j in parsed.jobs] == [
        ("1001", "running"),
        ("1000", "done"),
    ]
    assert parsed.jobs[0]["name"] == "demo run" and parsed.history_ok
    calls = (world.answers / "calls").read_text()
    assert "squeue --me -h -o %i|~|" in calls and "sacct -X -n -P" in calls


def test_a_failing_squeue_is_not_an_empty_list(world):
    world.say("squeue", rc=1, err="slurm_load_jobs error\n")
    parsed = slurm_poll(world)
    assert parsed.failed == "squeue failed (exit 1)" and not parsed.history_ok
    world.say("squeue")
    parsed = slurm_poll(world)
    assert (parsed.failed, parsed.jobs, parsed.history_ok) == ("", [], True)


def test_a_missing_sacct_keeps_the_live_rows(world):
    world.say("squeue", queue_row())
    (world.bin / "sacct").unlink()
    parsed = slurm_poll(world)
    assert [j["id"] for j in parsed.jobs] == ["1001"]
    assert parsed.errors == ["sacct not found on the login node"] and not parsed.history_ok


def test_a_slurm_fill(world):
    world.say("scontrol", "JobId=1000 TimeLimit=01:00:00 StdOut=/scratch/alice/a.out\n")
    world.say("sacct_job", "1000|~|00:20:00|~|2400|~||~|4G|~|4|~|00:10:00|~|COMPLETED\n")
    result = world.run(SLURM, "slurm_fill", ("1000", commands.EFF_FIELDS))
    found = slurm.parse_fill(result.out, "UTC")
    assert found["stdout"] == "/scratch/alice/a.out" and found["efficiency"]["cpu_pct"] == 50.0
    assert "scontrol show job -o 1000" in (world.answers / "calls").read_text()


def pbs_poll(world):
    result = world.run(PBS, "pbs_poll", ("100",))
    assert result.rc == 0, result.err
    return pbs.parse_poll(result.out, PBS, NOW, 48, 100)


def document(job_id, state, owner, **more):
    row = {"Job_Name": "demo-pbs", "Job_Owner": f"{owner}@login.example.com", "job_state": state}
    return json.dumps({"Jobs": {job_id: {**row, **more}}})


def user():
    return pwd.getpwuid(os.getuid()).pw_name


def test_pbs_with_jobs(world):
    world.say("qselect", "3101.pbs1\n3001[].pbs1\nnot-an-id\n")
    world.say("qstat", document("3101.pbs1", "R", user()))
    world.say("qselect_history", "3100.pbs1\n")
    ended = document("3100.pbs1", "F", user(), Exit_status=0)
    world.say("qstat_history", ended)
    parsed = pbs_poll(world)
    assert (parsed.failed, parsed.errors) == ("", [])
    assert [(j["id"], j["state"]) for j in parsed.jobs] == [
        ("3101", "RUNNING"),
        ("3100", "COMPLETED"),
    ]
    calls = (world.answers / "calls").read_text()
    assert "qstat -f -F json 3101.pbs1 3001[].pbs1\n" in calls
    assert f"qselect_history -x -s F -u {user()}\n" in calls  # the stand-in names the mode


def test_pbs_without_jobs_runs_no_qstat(world):
    parsed = pbs_poll(world)
    assert (parsed.failed, parsed.jobs, parsed.history_ok) == ("", [], True)
    assert "qstat" not in (world.answers / "calls").read_text()


def test_a_failing_qselect_is_not_an_empty_list(world):
    world.say("qselect", rc=1)
    assert pbs_poll(world).failed == "qselect failed (exit 1)"


def test_ps(world):
    world.say("ps", "  4001   600 S    1.5 2048 python train.py\n")
    result = world.run(NODES, "ps_pids", ("4001,4002",), node="node01")
    assert result.rc == 0 and list(procs.parse_ps(result.out)) == [4001]
    world.say("ps", rc=1)
    result = world.run(NODES, "ps_pids", ("4001",), node="node01")
    assert (result.rc, result.out, result.err) == (1, b"", b"")


def test_reading_a_file_and_a_machine_that_is_down(world, tmp_path):
    hint = tmp_path / "jobs.csv"
    hint.write_text("job_id,project\n1001,demo-project\n")
    result = world.run(SLURM, "read_file", (str(hint),))
    assert result.out == hint.read_bytes()
    (world.answers / "down").write_text("cluster1-login\n")
    result = world.run(SLURM, "read_file", (str(hint),))
    assert result.rc == 255
    assert reach.short_error(result, "squeue").startswith("ssh: connect to host")
