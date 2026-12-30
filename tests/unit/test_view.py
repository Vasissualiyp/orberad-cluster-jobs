from __future__ import annotations

from orberad_cluster_jobs import norm, view
from orberad_cluster_jobs.settings import Cluster, Config

NOW = 1_900_000_000.0
CFG = Config(clusters=(Cluster(name="cluster1", scheduler="slurm", ssh="cluster1-login"),))


def job(job_id: str, state: str = "RUNNING", **values) -> dict:
    row = norm.blank("cluster1", job_id)
    row.update(state=state, state_class=norm.state_class(state), **values)
    return row


def built(*jobs: dict) -> dict:
    result = {"rows": list(jobs), "ok_ts": norm.iso(NOW), "stale": False, "error": None}
    return view.build(CFG, {"cluster1": result}, NOW)


def test_rev_ignores_row_order_and_follows_state_and_agent():
    first = built(job("1001"), job("1002"))
    assert built(job("1002"), job("1001"))["rev"] == first["rev"]
    assert built(job("1001"), job("1002", "COMPLETED"))["rev"] != first["rev"]
    before = first["rev"]
    view.apply_attribution(first, {"cluster1/1001": {"ref": "box1/claude-a1b2"}})
    assert first["rev"] != before
    assert view.unchanged(first, first["rev"])["unchanged"]
    assert view.unchanged(first, before) is None


def test_viewer_copy_has_no_paths_texts_or_tokens():
    secret = dict.fromkeys(view.VIEWER_HIDDEN, "/scratch/alice/x")
    full = built(job("1001", name="demo-run", **secret))
    full["clusters"][0]["error"] = "ssh: cluster1-login refused"
    full["errors"] = ["cluster bad: no"]
    view.apply_attribution(full, {"cluster1/1001": {"ref": "box1/claude-a1b2", "why": "cwd"}})
    seen = view.for_viewer(full)
    row = seen["jobs"][0]
    assert not {key for key in view.VIEWER_HIDDEN if row[key] is not None}
    assert row["name"] == "demo-run" and row["agent"]["why"] == ""
    assert seen["clusters"][0]["error"] == "unreachable" and seen["errors"] == []
    assert full["jobs"][0]["workdir"] == "/scratch/alice/x"  # a copy


def test_counts_cover_submitter_and_tracker_and_array_sizes():
    full = built(
        job("2001_[1-20]", "PENDING", array_n=20, submit=norm.iso(NOW - 90)),
        job("1002", "FAILED", end=norm.iso(NOW - 3600)),
        job("1003", "FAILED", end=norm.iso(NOW - 90000)),
    )
    attribution = {"ref": "box1/claude-a1b2", "tracked_by": "box1/claude-c3d4"}
    view.apply_attribution(full, {j["key"]: attribution for j in full["jobs"]})
    counts = view.counts_by_agent(full, NOW)
    expected = {"running": 0, "pending": 20, "failed24": 1, "clusters": ["cluster1"]}
    assert counts == {"box1/claude-a1b2": expected, "box1/claude-c3d4": expected}
    row = full["clusters"][0]
    assert row["counts"]["pending"] == 20 and row["oldest_wait_s"] == 90
    assert view.stats(full, NOW)["cluster1"]["attributed"] == 22
