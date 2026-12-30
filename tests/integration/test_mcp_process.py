"""A real `actl mcp` process (it loads the node entry only) and the four tools."""

import json
import os
import subprocess
import sys

import pytest
from agentctl_core.agents import records
from agentctl_core.model.types import Agent

from cj_app import home, make_world
from cj_world import queue_row


@pytest.fixture
def world(tmp_path, monkeypatch):
    made = make_world(tmp_path, monkeypatch)
    made.say("squeue", queue_row())
    home()
    context = records.context()  # the caller: an agent this machine has a record of
    context.store.create(Agent(key="claude-a1b2", host=context.host, kind="claude"))
    return made


def talk(calls: list[tuple[str, dict]], agent: str = "claude-a1b2") -> list[dict]:
    """One session: initialize, then each request in turn; their results."""
    requests = [
        ("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {}}),
        *calls,
    ]
    lines = [
        json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params})
        for n, (method, params) in enumerate(requests)
    ]
    done = subprocess.run(
        [sys.executable, "-P", "-m", "agentctl_core", "mcp"],
        input="\n".join(lines) + "\n",
        env={**os.environ, "ACTL_AGENT": agent},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    answers = [json.loads(line) for line in done.stdout.splitlines()]
    found = {a["id"]: a for a in answers if "id" in a}
    assert sorted(found) == list(range(len(requests))), done.stdout + done.stderr
    return [found[n]["result"] for n in range(1, len(requests))]


def call(name: str, arguments: dict) -> tuple[str, dict]:
    return "tools/call", {"name": name, "arguments": arguments}


def body(result: dict) -> dict:
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def test_the_four_tools(world):
    listed, guide, registered, mine, one, bad = talk(
        [
            ("tools/list", {}),
            call("cluster-jobs_guide", {}),
            call("cluster-jobs_register", {"cluster": "cluster1", "id": "1001"}),
            call("cluster-jobs_list", {}),
            call("cluster-jobs_job", {"key": "cluster1/1001"}),
            call("cluster-jobs_register", {"cluster": "cluster1", "agent": "box1/claude-c3d4"}),
        ]
    )
    names = sorted(t["name"] for t in listed["tools"] if t["name"].startswith("cluster-jobs"))
    assert names == [f"cluster-jobs_{n}" for n in ("guide", "job", "list", "register")]
    assert "cluster-jobs_register" in body(guide)["text"]
    assert body(registered)["key"] == "cluster1/1001"
    assert [j["id"] for j in body(mine)["jobs"]] == ["1001"]
    assert body(one)["job"]["agent"]["ref"].endswith("/claude-a1b2")
    assert bad["isError"]  # no argument names an agent
