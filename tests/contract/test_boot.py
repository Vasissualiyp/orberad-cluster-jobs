"""Core boots with the plugin, and registering has no lasting effect."""

import os
import threading
import tomllib
from pathlib import Path

from agentctl_core import builtin
from agentctl_core.kernel import config
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import plugins

TREE = Path(__file__).resolve().parents[2]
TOOLS = [f"cluster-jobs_{n}" for n in ("guide", "job", "list", "register")]
OPS = [f"cluster-jobs.{n}" for n in ("gc", "job", "refresh", "register", "view")]


def mine(booted, point, key):
    return sorted(
        str(getattr(item, key))
        for item in booted.points.items(point)
        if "cluster-jobs" in str(getattr(item, key))
    )


def test_the_contract():
    assert plugins.contract(TREE) == []


def test_what_it_contributes():
    booted = plugins.boot_with(TREE, backend="real")
    assert plugins.report_of(booted, "cluster-jobs").status == "ok"
    routes = [r for r in booted.points.items("core.routes") if "/x/cluster-jobs/" in r.path]
    assert sorted(f"{r.method} {r.path.removeprefix('/api/x/cluster-jobs')}" for r in routes) == [
        "GET /agent/{ref}",
        "GET /jobs",
        "GET /jobs/{cluster}/{id}",
        "GET /meta",
        "POST /refresh",
    ]
    assert mine(booted, "core.cli", "name") == ["cluster-jobs"]
    assert mine(booted, "core.workers", "id") == ["cluster-jobs.notify", "cluster-jobs.watch"]
    assert mine(booted, "core.sse_events", "name") == [
        "cluster-jobs.changed",
        "cluster-jobs.transition",
    ]
    assert mine(booted, "core.notify_kinds", "id") == ["cluster-jobs.job"]
    assert mine(booted, "core.timeline_kinds", "type") == ["x.cluster-jobs.job"]
    assert [r.prefix for r in booted.points.items("core.refs")] == ["job"]
    assert booted.services.require("cluster-jobs.jobs", ">=1,<2").configured() is False


def test_the_node_entry_has_the_tools_and_the_ops():
    home = plugins.home_with(TREE, Path(os.environ["ACTL_HOME"]))
    paths = Paths.from_env({"ACTL_HOME": str(home)})
    settings = config.load(paths)
    found = builtin.light_contributors(config=settings, env=dict(os.environ))
    booted = boot(found, paths=paths, config=settings, surface="cli")
    assert plugins.report_of(booted, "cluster-jobs").status == "ok"
    assert mine(booted, "core.mcp_tools", "name") == TOOLS
    assert mine(booted, "core.node_ops", "op") == OPS
    tools = [t for t in booted.points.items("core.mcp_tools") if t.name.startswith("cluster-jobs")]
    for tool in tools:
        assert tool.name.endswith("_guide") or tool.description.endswith("first use.")


def test_register_writes_nothing_and_starts_nothing():
    plugins.boot_with(TREE, backend="real")  # the imports
    home = Path(os.environ["ACTL_HOME"])
    before = set(threading.enumerate())
    plugins.boot_with(TREE, home=home, backend="real")
    # core's own: the loader's watchdog, and a thread for the declared subscription
    started = [
        t.name
        for t in threading.enumerate()
        if t not in before and not isinstance(t, threading.Timer) and not t.name.startswith("bus:")
    ]
    assert started == []
    assert not (home / "state" / "plugins" / "cluster-jobs").exists()
    assert not (home / "cache" / "plugins" / "cluster-jobs").exists()
    assert not list(home.glob("state/journal/*.jsonl"))


def test_the_versions_agree():
    manifest = tomllib.loads((TREE / "plugin.toml").read_text())
    project = tomllib.loads((TREE / "pyproject.toml").read_text())["project"]
    assert manifest["version"] == project["version"]
