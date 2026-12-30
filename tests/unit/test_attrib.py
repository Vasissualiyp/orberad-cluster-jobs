from types import SimpleNamespace

from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.store import JsonStore

from actl_cluster_jobs import norm
from actl_cluster_jobs.attrib import Context, attribute, rel, tracker
from actl_cluster_jobs.evidence import AgentFacts, History, Mentions
from actl_cluster_jobs.waiting import waiting_on

T = 1_900_000_000.0
MARK = "MARKERWORD"
ONE, TWO = "box1/claude-a1b2", "box1/claude-c3d4"
DIR = "/home/alice/src/demo-project"


def agent(ref, cwd=DIR, **over):
    values = {
        "ref": ref,
        "kind": "claude",
        "state": "working",
        "cwd": cwd,
        "started": T - 3600,
        "dead_at": None,
        "main": True,
        "last_output": "",
        "question": False,
        "handoff_to": (),
        "title": "",
        "task": "",
        "project": "demo-project",
    }
    return AgentFacts(**{**values, **over})


def job(job_id="1001", **over):
    base = norm.blank("cluster1", job_id)
    return {**base, "submit": iso(T), "workdir": DIR, "state_class": "running", **over}


def context(tmp_path, agents, commands=None, entries=()):
    """`commands`: ref -> the one tool call it made at submit time."""

    def transcript(ref):
        text = (commands or {}).get(ref, "$ ls")
        tool = SimpleNamespace(summary=f"{text} # {MARK}", input={})
        return SimpleNamespace(turns=(SimpleNamespace(ts=iso(T), tools=(tool,)),))

    clock = FakeClock(T + 600)
    history = History(JsonStore(tmp_path / "states.json"), clock)
    history.sample([a for a in agents if a.state == "working"], T)
    mentions = Mentions(JsonStore(tmp_path / "mentions.json"), transcript, clock)
    return Context(list(agents), history, mentions, list(entries), T + 600)


def entry(ref, **over):
    return {"token": "aj-0a1b2c", "cluster": "cluster1", "id": None, "agent": ref, **over}


def test_a_registration_and_a_stamp_beat_what_the_directory_suggests(tmp_path):
    ctx = context(tmp_path, [agent(ONE)], entries=[entry(TWO, id="1001")])
    got = attribute([job()], ctx)["cluster1/1001"]
    assert (got["ref"], got["via"], got["level"]) == (TWO, "registered", "certain")
    ctx = context(tmp_path, [agent(ONE)], entries=[entry(TWO)])
    got = attribute([job(token="aj-0a1b2c")], ctx)["cluster1/1001"]
    assert (got["ref"], got["via"]) == (TWO, "stamped")
    # another agent registering the bare id later does not take a stamped job
    other = entry(ONE, token="aj-ffffff", id="1001")
    ctx = context(tmp_path, [], entries=[other, entry(TWO)])
    assert attribute([job(token="aj-0a1b2c")], ctx)["cluster1/1001"]["ref"] == TWO


def test_the_one_working_agent_that_ran_sbatch_is_high(tmp_path):
    ctx = context(tmp_path, [agent(ONE), agent(TWO)], {ONE: "$ sbatch run.sh"})
    got = attribute([job()], ctx)["cluster1/1001"]
    assert (got["ref"], got["level"]) == (ONE, "high")
    assert MARK not in got["why"]
    assert got["tracked_by"] == ONE


def test_the_registry_claim_covers_a_queue_cluster_of_the_same_scheduler(tmp_path):
    mine = entry(TWO, cluster="cluster2", id="1001")
    got = attribute(
        [job(cluster="cluster2-gpu", _entry="aj-0a1b2c")], context(tmp_path, [], entries=[mine])
    )
    (answer,) = got.values()
    assert (answer["ref"], answer["via"]) == (TWO, "registered")


def test_two_equal_agents_are_a_tie_and_a_subagent_never_counts(tmp_path):
    sub = agent("box1/claude-sub-1", main=False)
    got = attribute([job()], context(tmp_path, [agent(ONE), agent(TWO), sub]))["cluster1/1001"]
    assert got["ref"] is None
    assert got["candidates"] == [ONE, TWO]
    assert MARK not in got["why"]


def test_an_agent_elsewhere_that_submitted_into_the_folder_is_medium(tmp_path):
    away = agent(ONE, cwd="/home/alice/notes")
    ctx = context(tmp_path, [away], {ONE: "$ echo demo-project >> scripts.txt"})
    got = attribute([job()], ctx)["cluster1/1001"]
    assert (got["ref"], got["level"]) == (ONE, "medium")


def test_which_directories_are_related():
    assert rel(DIR, DIR) == ("equal", 0)
    assert rel("/home/alice/src", DIR + "/run1") == ("near", 2)
    assert rel("/home/alice", DIR) is None  # an ancestor needs 3 components
    root = "/a/b/c/d/e/f/g"
    assert rel(f"{root}/x/y", f"{root}/p/q/r/s") == ("sibling", 4)
    assert rel(f"{root}/x/y/z", f"{root}/p") is None
    assert rel(f"{root}/x", f"{root}/p/q/r/s/t") is None
    assert rel("/a/b/c/d/e/f/x", "/a/b/c/d/e/f/p") is None  # only 6 shared


def test_the_tracker_is_the_newest_live_successor():
    def chain(*states):
        refs = [f"box1/claude-{n}" for n in range(len(states))]
        return {
            ref: agent(ref, state=state, handoff_to=tuple(refs[i + 1 : i + 2]))
            for i, (ref, state) in enumerate(zip(refs, states, strict=True))
        }

    assert tracker("box1/claude-0", chain("dead", "done", "working")) == "box1/claude-2"
    assert tracker("box1/claude-0", chain("done", "working", "dead")) == "box1/claude-1"
    assert tracker("box1/claude-0", chain("dead", "dead", "working")) == "box1/claude-2"
    assert tracker("box1/claude-0", chain("done")) == "box1/claude-0"


def test_what_counts_as_waiting_for_a_job():
    said = "Waiting for job 1001 to end. Then: squeue -j 2001_3\nrun 4444 was fine"
    assert waiting_on(said) == {"1001", "2001_3"}
