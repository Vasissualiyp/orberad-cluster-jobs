"""`[plugins.cluster-jobs]`: the schema, and the checked configuration made from it."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any
from zoneinfo import ZoneInfo

from .commands import valid_alias, valid_path
from .norm import tidy
from .settings_schema import SCHEMA

__all__ = [
    "SCHEMA",
    "Cluster",
    "Config",
    "ConfigError",
    "Fallback",
    "cluster_named",
    "example_toml",
    "load",
    "local_path",
]

PALETTE = (
    "#4e79a7",
    "#f28e2b",
    "#e15759",
    "#76b7b2",
    "#59a14f",
    "#edc948",
    "#b07aa1",
    "#9c755f",
)
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
NODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,63}")
_ACCOUNT = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_PROGRAM = re.compile(r"[A-Za-z0-9._+-]{1,64}")
_NODE_SSH = re.compile(r"[A-Za-z0-9_.@{}-]{1,128}")
_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")


class ConfigError(ValueError):
    """One part of the settings cannot be used; the text says which and why."""


@dataclass(frozen=True)
class Cluster:
    name: str
    scheduler: str
    host: str = ""
    ssh: str = ""
    transport: str = ""
    logins: tuple[str, ...] = ()
    accounts: tuple[str, ...] = ()
    timezone: str = "UTC"
    min_interval_s: int = 0
    queues: Mapping[str, str] = field(default_factory=dict)
    label: str = ""
    colour: str = ""
    capacity: Mapping[str, int | None] = field(default_factory=dict)
    snapshot_file: str = ""
    csv: tuple[str, ...] = ()
    nodes: tuple[str, ...] = ()
    node_ssh: str = "{node}"
    parent: str = ""  # set for virtual PBS queue clusters


@dataclass(frozen=True)
class Fallback:
    enabled: bool = False
    command: tuple[str, ...] = ()
    per_run: int = 3
    daily_max: int = 40
    timeout_s: int = 60


@dataclass(frozen=True)
class Config:
    collector: str = ""
    timezone: str = "UTC"
    ttl_s: int = 120
    history_hours: int = 48
    force_min_s: int = 20
    watch_s: int = 120
    idle_s: int = 900
    max_jobs: int = 3000
    notify_agent: bool = False
    notify_owner: bool = False
    paths: tuple[tuple[str, str, str], ...] = ()  # (cluster_prefix, local_prefix, only)
    model_fallback: Fallback = Fallback()
    clusters: tuple[Cluster, ...] = ()
    errors: tuple[str, ...] = ()


def _need(good: Any, text: str) -> None:
    if not good:
        raise ConfigError(text)


def _text(value: Any, limit: int, what: str) -> str:
    _need(isinstance(value, str) and len(value) <= limit, f"{what} must be a text of <= {limit}")
    _need(value == "" or tidy(value, limit) == value, f"{what} has characters that are not allowed")
    return value


def _int(value: Any, low: int, high: int, what: str) -> int:
    good = isinstance(value, int) and not isinstance(value, bool) and low <= value <= high
    _need(good, f"{what} must be a whole number from {low} to {high}")
    return value


def _bool(value: Any, what: str) -> bool:
    _need(isinstance(value, bool), f"{what} must be true or false")
    return value


def _list(value: Any, most: int, good: Callable[[str], Any], what: str) -> tuple[str, ...]:
    _need(isinstance(value, (list, tuple)) and len(value) <= most, f"{what}: at most {most} texts")
    for item in value:
        _need(isinstance(item, str) and good(item), f"{what}: {tidy(str(item), 60)!r} is not valid")
    return tuple(value)


def _table(value: Any, known: Mapping[str, Any] | tuple[str, ...], what: str) -> Mapping[str, Any]:
    _need(isinstance(value, Mapping), f"{what} must be a table")
    unknown = sorted(str(key) for key in value if key not in known)
    _need(not unknown, f"{what}: unknown key {tidy(', '.join(unknown), 80)}")
    return value


def _zone(value: Any) -> str:
    name = _text(value, 64, "timezone")
    try:
        ZoneInfo(name)
    except (KeyError, ValueError, OSError) as error:
        raise ConfigError(f"timezone {name!r} is not known") from error
    return name


def _reach(raw: Mapping[str, Any], scheduler: str) -> dict[str, Any]:
    """How the cluster is reached: host or ssh alias, or a list of nodes."""
    transport = _text(raw.get("transport", ""), 64, "transport")
    logins = _list(raw.get("logins", []), 4, valid_alias, "logins")
    if scheduler == "processes":
        _need(
            not (raw.get("host") or raw.get("ssh") or transport or logins),
            "a processes cluster is reached with nodes and node_ssh only",
        )
        nodes = _list(raw.get("nodes", []), 64, NODE.fullmatch, "nodes")
        _need(nodes, "a processes cluster needs nodes")
        pattern = _text(raw.get("node_ssh", "{node}"), 128, "node_ssh")
        _need(
            _NODE_SSH.fullmatch(pattern)
            and pattern.count("{node}") == 1
            and not set("{}") & set(pattern.replace("{node}", "")),
            "node_ssh must contain {node} once and only letters, digits and _.@-",
        )
        for node in nodes:
            _need(valid_alias(pattern.format(node=node)), f"node_ssh gives a bad alias for {node}")
        return {"nodes": nodes, "node_ssh": pattern}
    host = _text(raw.get("host", ""), 253, "host")
    ssh = _text(raw.get("ssh", ""), 253, "ssh")
    _need(bool(host) != bool(ssh), "give exactly one of host or ssh")
    _need(not ssh or valid_alias(ssh), "ssh must be an alias without spaces or a leading -")
    _need(not transport or ssh, "transport is only used with ssh")
    return {"host": host, "ssh": ssh, "transport": transport, "logins": logins}


def _shown(raw: Mapping[str, Any], name: str, index: int) -> dict[str, Any]:
    """Label, colour and capacity: what the page shows of a cluster."""
    colour = _text(raw.get("colour", ""), 7, "colour")
    _need(not colour or _COLOUR.fullmatch(colour), "colour must look like #4e79a7")
    capacity = _table(raw.get("capacity", {}), ("nodes", "cpus", "gpus"), "capacity")
    for key, value in capacity.items():
        _int(value, 0, 10**9, f"capacity.{key}")
    return {
        "label": _text(raw.get("label", ""), 40, "label") or name,
        "colour": colour or PALETTE[index % len(PALETTE)],
        "capacity": {key: capacity.get(key) for key in ("nodes", "cpus", "gpus")},
    }


def _cluster(raw: Any, index: int, zone: str) -> Cluster:
    known = SCHEMA["properties"]["clusters"]["items"]["properties"]
    raw = _table(raw, known, "a cluster")
    name = raw.get("name")
    _need(isinstance(name, str) and NAME.fullmatch(name), f"name must match ^{NAME.pattern}$")
    scheduler = raw.get("scheduler")
    _need(scheduler in ("slurm", "pbs", "processes"), "scheduler must be slurm, pbs or processes")
    queues = raw.get("queues", {})
    _need(isinstance(queues, Mapping), "queues must be a table")
    _need(not queues or scheduler == "pbs", "queues are only for pbs")
    for queue, target in queues.items():
        _text(queue, 64, "queue name")
        _need(isinstance(target, str) and NAME.fullmatch(target), "queues: a value is not a name")
    snapshot = _text(raw.get("snapshot_file", ""), 400, "snapshot_file")
    _need(not snapshot or valid_path(snapshot), "snapshot_file must be a plain absolute path")
    return Cluster(
        name=name,
        scheduler=scheduler,
        accounts=_list(raw.get("accounts", []), 32, _ACCOUNT.fullmatch, "accounts"),
        timezone=_zone(raw.get("timezone") or zone),
        min_interval_s=_int(raw.get("min_interval_s", 0), 0, 3600, "min_interval_s"),
        queues=dict(queues),
        snapshot_file=snapshot,
        csv=_list(raw.get("csv", []), 8, valid_path, "csv"),
        **_reach(raw, scheduler),
        **_shown(raw, name, index),
    )


def _clusters(raw: Any, zone: str, errors: list[str]) -> tuple[Cluster, ...]:
    if not isinstance(raw, list) or len(raw) > 32:
        errors.append("clusters must be a list of at most 32 tables")
        return ()
    found: dict[str, Cluster] = {}
    for index, item in enumerate(raw):
        name = item.get("name") if isinstance(item, Mapping) else None
        said = tidy(str(name), 40) if name else f"number {index + 1}"
        try:
            cluster = _cluster(item, index, zone)
            _need(cluster.name not in found, "the name is used twice")
            found[cluster.name] = cluster
        except ConfigError as error:
            errors.append(f"cluster {said}: {error}")
    _queue_targets(found, errors)
    return (*found.values(), *_virtual(found, errors))


def _queue_targets(found: dict[str, Cluster], errors: list[str]) -> None:
    """A queue may not be shown under another configured cluster: its jobs would be lost."""
    for name, cluster in found.items():
        bad = [q for q, target in cluster.queues.items() if target != name and target in found]
        for queue in bad:
            said = tidy(queue, 64)
            errors.append(f"cluster {name}: queue {said} names another cluster; it stays here")
        if bad:
            kept = {q: t for q, t in cluster.queues.items() if q not in bad}
            found[name] = replace(cluster, queues=kept)


def _virtual(found: Mapping[str, Cluster], errors: list[str]) -> list[Cluster]:
    """A cluster for each PBS queue that is shown apart, reached as its parent is."""
    made: dict[str, Cluster] = {}
    for parent in found.values():
        for queue, name in parent.queues.items():
            if name == parent.name:
                continue
            if name in made:
                if made[name].parent != parent.name:
                    errors.append(f"cluster {parent.name}: queue name {name} is already used")
                continue
            made[name] = replace(
                parent,
                name=name,
                parent=parent.name,
                queues={},
                label=tidy(f"{parent.label} {queue}", 80) or name,
                colour=PALETTE[(len(found) + len(made)) % len(PALETTE)],
                capacity={"nodes": None, "cpus": None, "gpus": None},
                snapshot_file="",
                csv=(),
            )
    return list(made.values())


def _paths(raw: Any) -> tuple[tuple[str, str, str], ...]:
    _need(isinstance(raw, list) and len(raw) <= 50, "paths must be a list of at most 50 tables")
    found = []
    for entry in raw:
        item = _table(entry, ("cluster", "local", "only"), "paths")
        pair = [item.get("cluster"), item.get("local")]
        _need(all(valid_path(p) for p in pair), "paths need plain absolute cluster and local")
        found.append((pair[0], pair[1], _text(item.get("only", ""), 64, "paths.only")))
    return tuple(found)


def _fallback(raw: Any) -> Fallback:
    known = SCHEMA["properties"]["model_fallback"]["properties"]
    raw = _table(raw, known, "model_fallback")
    command = _list(raw.get("command", []), 20, lambda w: len(w) <= 400, "model_fallback.command")
    if command:
        first = command[0]
        _need(
            first.startswith("/") or _PROGRAM.fullmatch(first),
            "model_fallback.command must start with a program name or an absolute path",
        )
    numbers = {
        key: _int(
            raw.get(key, known[key]["default"]),
            known[key]["minimum"],
            known[key]["maximum"],
            f"model_fallback.{key}",
        )
        for key in ("per_run", "daily_max", "timeout_s")
    }
    enabled = _bool(raw.get("enabled", False), "model_fallback.enabled")
    return Fallback(enabled=enabled, command=command, **numbers)


def _top(key: str, value: Any) -> Any:
    spec = SCHEMA["properties"][key]
    if key == "paths":
        return _paths(value)
    if key == "model_fallback":
        return _fallback(value)
    if key == "timezone":
        return _zone(value)
    if spec["type"] == "boolean":
        return _bool(value, key)
    if spec["type"] == "integer":
        return _int(value, spec["minimum"], spec["maximum"], key)
    return _text(value, spec["maxLength"], key)


def load(raw: Mapping[str, Any] | None) -> Config:
    """The configuration; never raises. What cannot be used is left out and named in `errors`."""
    errors: list[str] = []
    values: dict[str, Any] = {}
    if raw is not None and not isinstance(raw, Mapping):
        return Config(errors=("the settings must be a table",))
    raw = raw or {}
    for key, value in raw.items():
        if key not in SCHEMA["properties"]:
            errors.append(f"unknown setting {tidy(str(key), 60)}")
        elif key != "clusters":
            try:
                values[key] = _top(key, value)
            except ConfigError as error:
                errors.append(f"{error}; the default is used")
    clusters = _clusters(raw.get("clusters", []), values.get("timezone", "UTC"), errors)
    return Config(**values, clusters=clusters, errors=tuple(errors))


def cluster_named(cfg: Config, name: str) -> Cluster | None:
    return next((c for c in cfg.clusters if c.name == name), None)


def local_path(cfg: Config, cluster: str, path: str | None) -> str | None:
    """The path on this machine of a path on the cluster; None when no alias covers it."""
    if not path:
        return None
    found = cluster_named(cfg, cluster)
    names = {cluster, found.parent if found else ""} - {""}
    best: tuple[str, str] | None = None
    for prefix, local, only in cfg.paths:
        base = prefix.rstrip("/")
        covers = path == base or path.startswith(base + "/")
        if covers and (not only or only in names) and (best is None or len(base) > len(best[0])):
            best = (base, local)
    if best is None:
        return None
    return (best[1].rstrip("/") + path[len(best[0]) :]) or "/"


def example_toml() -> str:
    """The smallest working settings, shown while no cluster is configured."""
    return (
        "[plugins.cluster-jobs]\n"
        'timezone = "UTC"\n'
        "\n"
        "[[plugins.cluster-jobs.clusters]]\n"
        'name = "cluster1"\n'
        'scheduler = "slurm"\n'
        'ssh = "cluster1-login"      # an alias of your ~/.ssh/config that works with BatchMode\n'
    )
