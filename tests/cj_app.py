"""Core booted with this plugin, with the stand-ins as its clusters."""

import io
import json
import os
from pathlib import Path

from agentctl_core.agents import records
from agentctl_core.cli import main
from agentctl_core.hosts import fleet
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import plugins

from actl_cluster_jobs import events, state
from cj_world import World

TREE = Path(__file__).resolve().parents[1]

CONFIG = """
[plugins.cluster-jobs]
timezone = "UTC"
{extra}
[[plugins.cluster-jobs.clusters]]
name = "cluster1"
scheduler = "slurm"
ssh = "cluster1-login"

[[plugins.cluster-jobs.clusters]]
name = "cluster2"
scheduler = "pbs"
ssh = "cluster2-login"
"""


def configure(home: Path, extra: str = "") -> None:
    directory = Paths.from_env({"ACTL_HOME": str(home)}).config_d
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "20-cluster-jobs.toml").write_text(CONFIG.format(extra=extra))


def make_world(tmp_path, monkeypatch) -> World:
    """The stand-ins first on PATH, and records of this test's own home."""
    world = World(tmp_path)
    monkeypatch.setenv("PATH", f"{world.bin}{os.pathsep}{os.environ['PATH']}")
    for name, value in world.env().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(records, "_current", None)
    fleet.forget()
    return world


def boot(extra: str = ""):
    home = Path(os.environ["ACTL_HOME"])
    configure(home, extra)
    booted = plugins.boot_with(TREE, home=home, backend="real")
    assert plugins.report_of(booted, "cluster-jobs").status == "ok"
    return booted


def cli(booted, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    status = main.run(["cluster-jobs", *argv], booted, out, err)
    events.drain()
    return status, out.getvalue(), err.getvalue()


def cli_json(booted, *argv: str):
    status, out, err = cli(booted, *argv, "--json")
    assert status == 0, err
    return json.loads(out)


def runtime_state():
    return state.current()


def home(extra: str = "") -> Path:
    """This test's ACTL_HOME, set up for a process of its own: the plugin and the two clusters."""
    made = plugins.home_with(TREE, Path(os.environ["ACTL_HOME"]))
    configure(made, extra)
    return made
