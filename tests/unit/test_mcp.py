"""The four fleet tools."""

import pytest
from agentctl_core.kernel import redact
from agentctl_core.kernel.errors import RateLimited, Refused
from agentctl_core.mcp import results
from agentctl_core.mcp.identity import Caller
from agentctl_core.model.types import Actor
from agentctl_core.testing import plugins

from actl_cluster_jobs import mcp, registry, service
from cj_app import TREE, boot, make_world
from cj_world import queue_row

AGENT = "box1/claude-a1b2"


def caller(ref=AGENT):
    return Caller(Actor("mcp", human=False, agent=ref or "unknown"), ref, None)


@pytest.fixture
def world(tmp_path, monkeypatch):
    made = make_world(tmp_path, monkeypatch)
    made.say("squeue", queue_row())
    return made


def test_mine_is_the_callers_own(world):
    boot()
    assert mcp.list_jobs({}, caller())["jobs"] == []
    got = mcp.register({"cluster": "cluster1", "id": "1001"}, caller())
    assert got["state"] == "registered"
    assert [j["id"] for j in mcp.list_jobs({}, caller())["jobs"]] == ["1001"]
    assert mcp.list_jobs({}, caller("box1/claude-c3d4"))["jobs"] == []
    assert len(mcp.list_jobs({"mine": False}, caller("box1/claude-c3d4"))["jobs"]) == 1
    nobody = mcp.list_jobs({}, caller(None))
    assert nobody["jobs"] == [] and "mine=false" in nobody["hint"]
    assert mcp.job({"key": "cluster1/1001"}, caller())["job"]["agent"]["ref"] == AGENT
    assert mcp.job({"key": "cluster1/9999"}, caller()) == {"error": "unknown job"}


def test_an_unknown_caller_registers_nothing(world):
    boot()
    with pytest.raises(Refused):
        mcp.register({"cluster": "cluster1", "id": "1001"}, caller(None))


def test_the_61st_read_in_a_minute_is_refused(world):
    boot()
    for _ in range(60):
        mcp.job({"key": "cluster1/1001"}, caller())
    with pytest.raises(RateLimited):
        mcp.list_jobs({}, caller())


def test_nothing_configured():
    plugins.boot_with(TREE, backend="real")
    got = mcp.list_jobs({}, caller())
    assert got["configured"] is False and "[plugins.cluster-jobs]" in got["hint"]
    assert mcp.job({"key": "cluster1/1"}, caller()) == {"error": "unknown job"}


def test_the_guide_reaches_the_agent_whole():
    assert len(service.guide_text()) <= results.FIELD_MAX
    assert redact.text(service.guide_text()) == service.guide_text()
    hint = registry.hint_for("aj-00f1a2")
    assert redact.text(hint) == hint and "aj-00f1a2" in hint
