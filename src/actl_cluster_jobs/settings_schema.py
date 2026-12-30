"""The JSON schema of `[plugins.cluster-jobs]`."""

from __future__ import annotations


def _web(kind: str, default: object, **bounds: int) -> dict:
    """A setting the Settings page may change; it is read when a process starts."""
    return {"type": kind, "default": default, **bounds, "x-restart": True}


SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "collector": {
            "type": "string",
            "default": "",
            "maxLength": 253,
            "x-file-only": True,
            "description": "Inventory name of the machine that polls; empty = this machine",
        },
        "timezone": _web("string", "UTC", maxLength=64),
        "ttl_s": _web("integer", 120, minimum=30, maximum=3600),
        "history_hours": _web("integer", 48, minimum=1, maximum=720),
        "force_min_s": _web("integer", 20, minimum=5, maximum=600),
        "watch_s": _web("integer", 120, minimum=30, maximum=3600),
        "idle_s": _web("integer", 900, minimum=60, maximum=86400),
        "max_jobs": _web("integer", 3000, minimum=10, maximum=20000),
        "notify_agent": _web("boolean", False),
        "notify_owner": _web("boolean", False),
        "paths": {
            "type": "array",
            "default": [],
            "maxItems": 50,
            "x-file-only": True,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["cluster", "local"],
                "properties": {
                    "cluster": {"type": "string", "maxLength": 400},
                    "local": {"type": "string", "maxLength": 400},
                    "only": {"type": "string", "maxLength": 64},
                },
            },
        },
        "model_fallback": {
            "type": "object",
            "additionalProperties": False,
            "x-file-only": True,
            "default": {
                "enabled": False,
                "command": [],
                "per_run": 3,
                "daily_max": 40,
                "timeout_s": 60,
            },
            "properties": {
                "enabled": {"type": "boolean", "default": False},
                "command": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 400},
                    "maxItems": 20,
                    "default": [],
                },
                "per_run": {"type": "integer", "default": 3, "minimum": 1, "maximum": 20},
                "daily_max": {"type": "integer", "default": 40, "minimum": 1, "maximum": 1000},
                "timeout_s": {"type": "integer", "default": 60, "minimum": 5, "maximum": 600},
            },
        },
        "clusters": {
            "type": "array",
            "default": [],
            "maxItems": 32,
            "x-file-only": True,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "scheduler"],
                "properties": {
                    "name": {"type": "string", "minLength": 1, "maxLength": 32},
                    "scheduler": {"type": "string", "enum": ["slurm", "pbs", "processes"]},
                    "host": {"type": "string", "maxLength": 253},
                    "ssh": {"type": "string", "maxLength": 253},
                    "transport": {"type": "string", "maxLength": 64},
                    "logins": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 253},
                        "maxItems": 4,
                        "default": [],
                    },
                    "accounts": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 64},
                        "maxItems": 32,
                        "default": [],
                    },
                    "timezone": {"type": "string", "maxLength": 64},
                    "min_interval_s": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 3600,
                        "default": 0,
                    },
                    "queues": {"type": "object", "default": {}},
                    "label": {"type": "string", "maxLength": 40},
                    "colour": {"type": "string", "maxLength": 7},
                    "capacity": {
                        "type": "object",
                        "additionalProperties": False,
                        "default": {},
                        "properties": {
                            "nodes": {"type": "integer", "minimum": 0},
                            "cpus": {"type": "integer", "minimum": 0},
                            "gpus": {"type": "integer", "minimum": 0},
                        },
                    },
                    "snapshot_file": {"type": "string", "maxLength": 400},
                    "csv": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 400},
                        "maxItems": 8,
                        "default": [],
                    },
                    "nodes": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 64},
                        "maxItems": 64,
                        "default": [],
                    },
                    "node_ssh": {"type": "string", "maxLength": 128, "default": "{node}"},
                },
            },
        },
    },
}
