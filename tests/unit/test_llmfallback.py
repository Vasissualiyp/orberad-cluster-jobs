import json
import logging

from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.store import JsonStore

from actl_cluster_jobs import norm, settings
from actl_cluster_jobs.evidence import AgentFacts
from actl_cluster_jobs.llmfallback import Fallback

REF = "box1/claude-a1b2"
FACTS = [
    AgentFacts(
        ref=REF,
        kind="claude",
        state="done",
        cwd="/home/alice/src/demo-project",
        started=None,
        dead_at=None,
        main=True,
        last_output="",
        question=False,
        handoff_to=(),
        title="",
        task="tune the demo solver",
        project="demo-project",
    )
]


def job(folder="demo-project", job_id="1001"):
    base = norm.blank("cluster1", job_id)
    return {**base, "name": "solver_1", "workdir": f"/scratch/alice/{folder}"}


class Model:
    def __init__(self, agent=REF, confidence=0.9):
        self.reply = {"agent": agent, "confidence": confidence}
        self.calls = 0

    def __call__(self, argv, *, input, timeout):
        self.calls += 1
        return 0, json.dumps(self.reply).encode(), b""


def fallback(tmp_path, model, clock=None, **cfg):
    cfg = {"enabled": True, "command": ("demo-model",), **cfg}
    store = JsonStore(tmp_path / "llm.json")
    log = logging.getLogger("test")
    return Fallback(settings.Fallback(**cfg), store, clock or FakeClock(), model, log)


def test_off_by_default_nothing_is_run(tmp_path):
    model = Model()
    assert fallback(tmp_path, model, enabled=False).pick([job()], FACTS) == {}
    assert model.calls == 0


def test_an_offered_agent_is_taken_once_and_remembered(tmp_path):
    model = Model()
    picker = fallback(tmp_path, model)
    jobs = [job(job_id="1001"), job(job_id="1002")]
    got = picker.pick(jobs, FACTS)
    assert {k: (v["ref"], v["via"]) for k, v in got.items()} == {
        "cluster1/1001": (REF, "inferred-llm"),
        "cluster1/1002": (REF, "inferred-llm"),
    }
    assert picker.pick(jobs, FACTS) == got
    assert model.calls == 1


def test_an_unknown_agent_or_low_confidence_is_ignored(tmp_path):
    assert fallback(tmp_path / "a", Model(agent="box1/claude-zzzz")).pick([job()], FACTS) == {}
    assert fallback(tmp_path / "b", Model(confidence=0.5)).pick([job()], FACTS) == {}


def test_the_daily_limit_stops_the_calls(tmp_path):
    model = Model()
    clock = FakeClock()
    picker = fallback(tmp_path, model, clock, daily_max=1)
    jobs = [job(), job("demo-project/other", "1002")]
    assert list(picker.pick(jobs, FACTS)) == ["cluster1/1001"]
    assert model.calls == 1
    clock.advance(86400)
    assert len(picker.pick(jobs, FACTS)) == 2
