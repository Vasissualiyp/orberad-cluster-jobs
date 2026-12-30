"""The node entry: the node ops and the fleet tools (`orberad mcp` and `orberad node call` load
nothing else). Standard library and the core kernel only; handlers import the rest when first
called."""

from __future__ import annotations

from typing import Any

from orberad.kernel.contrib import McpTool, NodeOp
from orberad.kernel.lazy import lazy

from . import state

ONCE = " Call cluster-jobs_guide once before your first use."
_STRING = {"type": "string", "maxLength": 400}
STATES = ["active", "pending", "running", "done", "failed", "cancelled", "all"]


def _object(properties: dict, required: tuple[str, ...] = ()) -> dict:
    out = {"type": "object", "properties": properties, "additionalProperties": False}
    return {**out, "required": list(required)} if required else out


LIST = _object(
    {
        "mine": {"type": "boolean", "default": True},
        "state": {"type": "string", "enum": STATES, "default": "active"},
        "cluster": {"type": "string", "maxLength": 32},
        "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
    }
)
JOB = _object({"key": {"type": "string", "maxLength": 80}}, ("key",))
REGISTER = _object(
    {
        "cluster": {"type": "string", "maxLength": 32},
        "id": {"type": "string", "maxLength": 100},
        **{key: _STRING for key in ("note", "name", "workdir", "script", "cmd")},
        "host": {"type": "string", "maxLength": 64},
        "pid": {"type": "integer", "minimum": 1},
        "started": {"type": "string", "maxLength": 100},
        "notify": {"type": "boolean"},
        "track": {"type": "boolean"},
    },
    ("cluster",),
)

# name, handler in mcp.py, schema, what it does
TOOLS = (
    ("cluster-jobs_list", "list_jobs", LIST, "Cluster jobs (yours unless mine=false)."),
    ("cluster-jobs_job", "job", JOB, "One cluster job by its key <cluster>/<id>."),
    (
        "cluster-jobs_register",
        "register",
        REGISTER,
        "Say that a cluster job or a process on an interactive node is yours.",
    ),
    ("cluster-jobs_guide", "guide", _object({}), "How to use the cluster job tools."),
)
OPS = ("view", "job", "refresh", "register", "gc")


class ClusterJobsNode:
    id = owner = "cluster-jobs"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ("ssh-gateways",)

    def register(self, api: Any) -> None:
        state.attach(api)
        for name, handler, schema, text in TOOLS:
            suffix = "" if name.endswith("_guide") else ONCE
            tool = McpTool(
                name,
                schema,
                lazy(f"orberad_cluster_jobs.mcp:{handler}"),
                rails="read",
                description=text + suffix,
            )
            api.points.contribute("core.mcp_tools", tool)
        for op in OPS:
            handler = lazy(f"orberad_cluster_jobs.nodeops:{op}")
            api.points.contribute("core.node_ops", NodeOp(f"cluster-jobs.{op}", handler))
        api.on_ready(state.bind)


contributor = ClusterJobsNode()
