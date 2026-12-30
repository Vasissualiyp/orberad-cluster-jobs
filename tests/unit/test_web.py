"""The routes on a real `actl web serve`, the stand-ins as its clusters; and on the fixture."""

import json
import os
import pwd
from urllib.parse import quote

import pytest
from agentctl_core.testing import plugins
from agentctl_core.testing.tmux import wait_for
from agentctl_core.testing.web import ServerProcess, pair

from cj_app import TREE, home, make_world
from cj_world import queue_row

API = "/api/x/cluster-jobs"


@pytest.fixture
def server(tmp_path, monkeypatch):
    world = make_world(tmp_path, monkeypatch)
    world.say("squeue", queue_row())
    with ServerProcess(env={"ACTL_HOME": str(home())}) as running:
        running.session = pair(running.url, running.pair_link)
        running.world = world
        yield running


def viewer(server):
    made = server.session.post("/api/pair", {"via": "click", "viewer": True})
    assert made.status == 200, made.body
    return pair(server.url, made.json()["link"])


def jobs(session) -> list[dict]:
    found = session.get(f"{API}/jobs")
    assert found.status == 200, found.body
    return found.json()["jobs"]


def test_the_routes(server):
    owner = server.session
    wait_for(lambda: jobs(owner), timeout=30)
    view = owner.get(f"{API}/jobs").json()
    assert [c["cluster"] for c in view["clusters"]] == ["cluster1", "cluster2"]
    assert view["jobs"][0]["workdir"]
    same = owner.get(f"{API}/jobs?since={view['rev']}").json()
    assert same["unchanged"] is True
    only = owner.get(f"{API}/jobs?clusters=cluster2").json()
    assert only["jobs"] == []
    assert owner.get(f"{API}/jobs/cluster1/1001").json()["state"] == "RUNNING"
    assert owner.get(f"{API}/jobs/cluster1/9999").status == 404
    meta = owner.get(f"{API}/meta").json()
    assert meta["configured"] and [c["name"] for c in meta["clusters"]] == ["cluster1", "cluster2"]
    found = owner.get(f"{API}/agent/box1/claude-a1b2")
    assert found.json() == {"ref": "box1/claude-a1b2", "submitted": [], "tracked": []}
    log = server.stderr
    assert "Traceback" not in log, log


def test_a_viewer_reads_less_and_changes_nothing(server):
    wait_for(lambda: jobs(server.session), timeout=30)
    seen = viewer(server)
    row = jobs(seen)[0]
    assert row["id"] == "1001" and row["workdir"] is None and row["stdout"] is None
    assert seen.get(f"{API}/jobs/cluster1/1001").status == 403
    assert seen.post(f"{API}/refresh", {"clusters": None, "via": "click"}).status == 403
    assert seen.get(f"{API}/meta").status == 200


def test_refresh_is_for_a_person_and_limited(server):
    owner = server.session
    assert owner.post(f"{API}/refresh", {"clusters": None}).status == 403
    for _ in range(6):
        got = owner.post(f"{API}/refresh", {"clusters": ["cluster1"], "via": "click"})
        assert got.status == 200, got.body
        assert set(got.json()) == {"refreshing", "throttled"}
    assert owner.post(f"{API}/refresh", {"clusters": None, "via": "click"}).status == 429


def test_settings_read_from_the_file_only_are_refused(server):
    owner = server.session

    def save(values):
        return owner.post("/api/settings", {"owner": "cluster-jobs", "values": values})

    for name, value in (
        ("collector", "box2"),
        ("paths", [{"cluster": "/scratch/alice", "local": "/srv/alice"}]),
        ("model_fallback", {"enabled": True, "command": ["true"]}),
        ("clusters", [{"name": "cluster1", "scheduler": "slurm", "ssh": "cluster1-login"}]),
    ):
        refused = save({name: value})  # every value fits the schema: only its class refuses it
        assert refused.status == 400, (name, refused.body)
        assert "only be changed in the config file" in str(refused.body), (name, refused.body)
    assert save({"ttl_s": 90}).status == 200


def test_an_array_id_with_brackets_is_found_by_its_encoded_url(tmp_path, monkeypatch):
    world = make_world(tmp_path, monkeypatch)
    array = {
        "Job_Name": "demo-array",
        "Job_Owner": f"{pwd.getpwuid(os.getuid()).pw_name}@cluster2",
        "job_state": "Q",
        "queue": "batchq",
        "array": True,
        "array_indices_submitted": "1-3",
        "array_state_count": "Queued:3 Running:0",
    }
    world.say("qselect", "3200[].pbs1\n")
    world.say("qstat", json.dumps({"Jobs": {"3200[].pbs1": array}}))
    with ServerProcess(env={"ACTL_HOME": str(home())}) as running:
        owner = pair(running.url, running.pair_link)
        (found,) = wait_for(lambda: jobs(owner), timeout=30)
        got = owner.get(f"{API}/jobs/cluster2/{quote(found['id'], safe='')}")
        assert "[" in found["id"] and got.status == 200, got.body


def test_the_fixture_shows_its_jobs(tmp_path):
    with plugins.fixture_server(TREE, home=tmp_path / "home") as running:
        owner = running.session
        attributed = wait_for(lambda: [j for j in jobs(owner) if j.get("agent")], timeout=30)[0]
        ref = attributed["agent"]["ref"]
        mine = owner.get(f"{API}/agent/{ref}").json()
        assert attributed["key"] in [j["key"] for j in mine["submitted"]]
        for row in jobs(viewer(running)):
            assert row["workdir"] is None
            assert not row.get("agent") or row["agent"]["why"] == ""
            assert all(task.get("why", "") == "" for task in row.get("tasks", []))
        assert "Traceback" not in running.stderr, running.stderr
