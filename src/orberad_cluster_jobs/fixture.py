"""The fixture clusters: invented settings, a runner that answers from `fixture_text`, and the
registrations that show every way a job is given to an agent."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from . import commands, norm, settings
from . import fixture_text as text
from .fixture_text import FIXED_START
from .reach import Result
from .registry_request import process_id
from .settings import Cluster

__all__ = ["CONFIG", "FIXED_START", "FixtureRunner", "seed_entries"]

CONFIG = settings.load(
    {
        "paths": [{"cluster": text.REMOTE_ROOT, "local": text.LOCAL_ROOT}],
        "clusters": [
            {
                "name": "cluster1",
                "scheduler": "slurm",
                "ssh": "cluster1-login",
                "label": "Cluster 1",
                "capacity": {"cpus": 2048},
            },
            {
                "name": "cluster2",
                "scheduler": "pbs",
                "ssh": "cluster2-login",
                "queues": {"batchq": "cluster2", "gpuq": "cluster2-gpu"},
            },
            {"name": "interactive1", "scheduler": "processes", "nodes": ["node01", "node02"]},
            {"name": "cluster3", "scheduler": "slurm", "ssh": "cluster3-login"},
        ],
    }
)
_DOWN_CLUSTER = "cluster3"
_DOWN_NODE = "node02"


class FixtureRunner:
    """A `reach.Runner` that never leaves this process."""

    def __init__(self, clock: Any, cwds: Callable[[], list[str]] | None = None) -> None:
        self._clock, self._cwds = clock, cwds
        self._folders: list[str] | None = None

    def folders(self) -> list[str]:
        """Folder names of the fixture agents' directories, read once."""
        if self._folders is None:
            found = [
                cwd[len(text.LOCAL_ROOT) + 1 :]
                for cwd in (self._cwds() if self._cwds else [])
                if cwd.startswith(text.LOCAL_ROOT + "/")
            ]
            self._folders = list(dict.fromkeys(found)) or list(text.FOLDERS)
        return self._folders

    def run(
        self,
        cluster: Cluster,
        name: str,
        args: tuple[str, ...],
        *,
        timeout: float,
        node: str = "",
    ) -> Result:
        commands.build(name, *args)  # as strict as the real one
        if cluster.name == _DOWN_CLUSTER or node == _DOWN_NODE:
            return Result(255, b"", b"ssh: connect to host port 22: Connection timed out")
        t = self._clock.now() - FIXED_START
        if name == "slurm_poll":
            return Result(0, text.slurm_poll(t, self.folders()), b"")
        if name == "slurm_fill":
            return Result(0, text.slurm_fill(args[0], self.folders()), b"")
        if name == "pbs_poll":
            return Result(0, text.pbs_poll(t, self.folders()), b"")
        if name == "ps_pids":
            out = text.ps(t, [int(pid) for pid in args[0].split(",")])
            return Result(0 if out else 1, out, b"")
        return Result(1, b"", b"not in the fixture")


def _entry(number: int, agent: str, cluster: str, at: float, **values: Any) -> dict:
    """A registry entry as `registry` writes it."""
    unknown = "id host pid note name workdir script started cmd project tracker bound_at ended_at"
    entry = dict.fromkeys(unknown.split())
    entry.update(
        token=f"aj-f1{number:04x}",
        agent=agent,
        cluster=cluster,
        how="mcp",
        at=norm.iso(at),
        notify=False,
        track=False,
        also=[],
    )
    entry.update(values)
    return entry


def seed_entries(refs: Mapping[str, str], cwds: list[str], now: float) -> list[dict]:
    """One registered job, one stamped, one pending that binds, one of an agent that handed off,
    and four processes on node01 and one on node02. Purposes missing from `refs` are left out."""
    folders = FixtureRunner(None, lambda: cwds).folders()
    at = min(now, FIXED_START) - 3600
    made = []

    def add(purpose: str, cluster: str, **values: Any) -> None:
        if purpose in refs:
            made.append(_entry(len(made) + 1, refs[purpose], cluster, at, **values))

    add("stream", "cluster1", id="1002", note="baseline run")
    add("parent", "cluster1", token=text.STAMP, workdir=text.workdir(folders, 0), name="demo-run")
    add("background", "cluster1", workdir=text.workdir(folders, 1), name="demo-sweep")
    add("handoff", "cluster1", id="1101")
    started = norm.iso(FIXED_START + text.PROCESS_STARTED)
    for purpose, node, pid, values in (
        ("stream", "node01", 4001, {"started": started, "cmd": "python train.py"}),
        ("stream", "node01", 4002, {}),
        ("parent", "node01", 4003, {"started": started, "cmd": "python fit.py"}),
        ("parent", "node01", 4004, {"started": started, "cmd": "python scan.py"}),
        ("background", "node02", 4005, {"started": started, "cmd": "python watch.py"}),
    ):
        add(purpose, "interactive1", id=process_id(node, pid), host=node, pid=pid, **values)
    return made
