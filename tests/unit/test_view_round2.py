"""Folded arrays for a viewer, an array counted once, and the comeback after a snapshot."""

from orberad_cluster_jobs import transitions, view


def row(job_id, cls="running", **more):
    base = {
        "key": f"cluster2/{job_id}",
        "cluster": "cluster2",
        "id": job_id,
        "state_class": cls,
        "state": cls.upper(),
        "source": "live",
        "agent": None,
        "tracked_by": None,
    }
    return {**base, **more}


def test_an_array_and_its_listed_subjobs_count_once():
    jobs = [
        row("2001[]", array_parent="2001", array_n=5, gpus=8),
        row("2001[1]", array_parent="2001", gpus=1),
        row("2001[2]", array_parent="2001", gpus=1),
    ]
    assert view.weights(jobs) == {
        "cluster2/2001[]": 3,
        "cluster2/2001[1]": 1,
        "cluster2/2001[2]": 1,
    }
    counts = view.counts_by_agent({"jobs": [{**j, "agent": {"ref": "a/b"}} for j in jobs]}, 0.0)
    assert counts["a/b"]["running"] == 5


def test_a_viewer_reads_nothing_hidden_in_folded_tasks():
    task = {"id": "2001_1", "workdir": "/home/alice/src", "why": "cwd", "token": "aj-000000"}
    found = {"errors": [], "clusters": [], "jobs": [row("2001", tasks=[task])]}
    (job,) = view.for_viewer(found)["jobs"]
    assert job["tasks"] == [{"id": "2001_1", "workdir": None, "why": "", "token": None}]


def cluster(stale, source):
    return {"cluster": "cluster2", "stale": stale, "source": source}


def test_back_after_a_snapshot_says_what_ended_meanwhile():
    mine = {"ref": "box1/claude-a1b2"}
    before = {"clusters": [cluster(False, "live")], "jobs": [row("1001", agent=mine)]}
    held = {"clusters": [cluster(True, "snapshot")], "jobs": [row("1001", source="snapshot")]}
    assert transitions.diff(before, held) == []
    kept = transitions.baseline(before, held)
    again = {"clusters": [cluster(True, "snapshot")], "jobs": []}
    kept = transitions.baseline(kept, again)
    after = {"clusters": [cluster(False, "live")], "jobs": [row("1001", "done", agent=mine)]}
    (summary,) = transitions.diff(kept, after)
    assert summary["event"] == "summary" and summary["finished"] == 1
