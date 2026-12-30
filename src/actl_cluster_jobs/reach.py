"""Run one of the plugin's commands on a cluster: over ssh, a gateway transport or here."""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from agentctl_core.hosts import inventory as core_inventory
from agentctl_core.hosts import transport as core_transport
from agentctl_core.kernel.errors import Refused

from .commands import CUT_MARK, build
from .norm import tidy
from .settings import Cluster

OUT_CAP: int = 4 * 1024 * 1024
# What `err` starts with when the plugin itself could not run anything.
_OURS = "actl: "
_PROMPT = re.compile(
    rb"permission denied|host key verification failed|remote host identification has changed|"
    rb"passphrase|password|batch ?mode|keyboard-interactive",
    re.I,
)


@dataclass(frozen=True)
class Result:
    rc: int
    out: bytes
    err: bytes
    login: str = ""


class Runner(Protocol):
    def run(
        self,
        cluster: Cluster,
        name: str,
        args: tuple[str, ...],
        *,
        timeout: float,
        node: str = "",
    ) -> Result: ...


def ssh_argv(alias: str, words: list[str]) -> list[str]:
    """The remote command is one string with every word quoted; `--` ends the ssh options."""
    options = [
        "BatchMode=yes",
        "ConnectTimeout=5",
        "ServerAliveInterval=5",
        "ServerAliveCountMax=2",
        "LogLevel=ERROR",
    ]
    return [
        os.environ.get("ACTL_SSH_BIN") or "ssh",
        "-T",
        "-x",
        "-a",
        *(word for option in options for word in ("-o", option)),
        "--",
        alias,
        " ".join(shlex.quote(word) for word in words),
    ]


def gateway(points: Any, transport_id: str) -> Any | None:
    """The `core.transports` item with this id: the one place that knows about ssh-gateways."""
    if points is None:
        return None
    try:
        items = points.items("core.transports")
    except Exception:  # the point is not defined in this process
        return None
    return next((item for item in items if getattr(item, "id", None) == transport_id), None)


def _refused(text: str, login: str = "") -> Result:
    return Result(127, b"", (_OURS + text).encode(), login)


def _bounded(rc: int, out: bytes, err: bytes, login: str) -> Result:
    """Cut the output at a line end and keep one line of stderr: the one that says why."""
    if len(out) > OUT_CAP:
        end = out.rfind(b"\n", 0, OUT_CAP)
        out = out[: end + 1] + CUT_MARK.encode() + b"\n"
    lines = [line for line in err.split(b"\n") if line.strip()]
    said = next((line for line in lines if _PROMPT.search(line)), lines[0] if lines else b"")
    return Result(rc, out, said[:500], login)


class SshRunner:
    """Reach a cluster as section "host or ssh" of the settings says; one more login on 255."""

    def __init__(
        self,
        points: Any | None = None,
        inventory: Any | None = None,
        run_bounded: Callable | None = None,
    ) -> None:
        self.points = points
        self.inventory = inventory or core_inventory
        self.run_bounded = run_bounded or core_transport.run_bounded

    def run(
        self,
        cluster: Cluster,
        name: str,
        args: tuple[str, ...],
        *,
        timeout: float,
        node: str = "",
    ) -> Result:
        words = build(name, *args)
        if cluster.scheduler == "processes":
            if node not in cluster.nodes:
                return _refused("not a node of this cluster")
            return self._plain(cluster.node_ssh.format(node=node), words, timeout)
        if cluster.host:
            first = self._host(cluster.host, words, timeout)
        else:
            first = self._alias(cluster, cluster.ssh, words, timeout)
        if first.rc != 255 or not cluster.logins:
            return first
        return self._alias(cluster, cluster.logins[0], words, timeout)

    def _host(self, host: str, words: list[str], timeout: float) -> Result:
        conf = next((c for c in self.inventory.hosts() if c.name == host), None)
        if conf is None:
            return _refused(f"no machine {host} in the inventory")
        if conf.local:
            return _bounded(*self.run_bounded(words, input=b"", timeout=timeout), host)
        if conf.error or conf.mode == "off":
            return _refused(f"machine {host} cannot be used: {conf.error or 'it is off'}")
        item = gateway(self.points, conf.transport)
        if item is None:
            try:
                item = core_transport.get(conf)  # "ssh" is built in
            except Refused:
                return _refused(f"transport {conf.transport} is not installed")
        return self._through(item, conf, words, timeout, host)

    def _alias(self, cluster: Cluster, alias: str, words: list[str], timeout: float) -> Result:
        if not cluster.transport:
            return self._plain(alias, words, timeout)
        item = gateway(self.points, cluster.transport)
        if item is None:
            return _refused(f"transport {cluster.transport} is not installed", alias)
        conf = core_inventory.HostConf(name=cluster.name, ssh=alias, transport=cluster.transport)
        return self._through(item, conf, words, timeout, alias)

    def _through(
        self, item: Any, conf: Any, words: list[str], timeout: float, login: str
    ) -> Result:
        try:
            rc, out, err = item.run(conf, words, input=b"", timeout=timeout)
        except Exception as error:  # another plugin's code: a failure is one stale cluster
            return Result(255, b"", (tidy(str(error), 300) or "transport failed").encode(), login)
        if rc == 127 and err.endswith(b"ssh: not found"):
            return _refused("ssh is not installed on the collector", login)
        return _bounded(rc, out, err, login)

    def _plain(self, alias: str, words: list[str], timeout: float) -> Result:
        argv = ssh_argv(alias, words)
        rc, out, err = self.run_bounded(argv, input=b"", timeout=timeout)
        if rc == 127 and err == f"{argv[0]}: not found".encode():
            return _refused("ssh is not installed on the collector", alias)
        return _bounded(rc, out, err, alias)


def short_error(result: Result, program: str) -> str:
    """One short line for a person: why `program` gave nothing. Empty for exit code 0."""
    if result.rc == 0:
        return ""
    said = tidy(result.err.split(b"\n")[0], 120) or ""
    if said.startswith(_OURS):
        return said.removeprefix(_OURS)
    if result.rc == 255:
        if _PROMPT.search(result.err):
            return "ssh: not reachable without a prompt (BatchMode)"
        return f"ssh: {said.removeprefix('ssh: ') or 'connection failed'}"
    if result.rc == 127:
        return f"{program} not found on the login node"
    return f"{program} failed (exit {result.rc})" + (f": {said}" if said else "")
