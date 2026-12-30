"""`actl cluster-jobs ls|show|register|refresh|watch|gc|guide`."""

from __future__ import annotations

import argparse
import sys
from typing import Any, TextIO

from agentctl_core.agents import rails
from agentctl_core.cli.output import emit_json
from agentctl_core.kernel.errors import NotFound, Refused

from . import clitext, runtime, service
from .collector import Collector

STATES = ("active", "pending", "running", "failed", "done", "cancelled", "all")
NOTE_MAX = 1200
WATCH_MIN_S = 30
WATCH_MAX_S = 86400
EXIT_TIMEOUT = 3
ENDED = ("done", "failed", "cancelled")
# argument, help
REGISTER = (
    ("cluster", "the cluster's name"),
    ("id", "the job id; without it give --workdir with --name or --script"),
    ("note", 'a line for the person; "-" reads it from the terminal'),
    ("name", "the job name"),
    ("workdir", "the directory the job is submitted from"),
    ("script", "the job script's file name"),
    ("host", "a process: its interactive node"),
    ("pid", "a process: its process id"),
    ("started", "a process: ps -o lstart= -p PID"),
    ("cmd", "a process: its command line"),
    ("agent", "the submitting agent, host/key (for a person only)"),
)


def _add(sub: Any, name: str, text: str) -> argparse.ArgumentParser:
    return sub.add_parser(name, help=text, description=text)


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="jobs_command", metavar="SUB")
        ls = _add(sub, "ls", "the jobs of every cluster")
        ls.add_argument("--state", choices=STATES, default="active")
        ls.add_argument("--cluster", action="append", default=[], help="repeatable")
        ls.add_argument("--agent", help='host/key, "me" or "none"')
        ls.add_argument("--fresh", action="store_true", help="poll now, unless throttled")
        show = _add(sub, "show", "one job")
        show.add_argument("key", metavar="CLUSTER/ID")
        register = _add(sub, "register", "say that a job is yours; prints its token")
        for name, text in REGISTER:
            register.add_argument(f"--{name}", help=text)
        register.add_argument("--notify", action="store_true", help="tell the agent when it ends")
        register.add_argument("--track", action="store_true", help="take over a predecessor's job")
        refresh = _add(sub, "refresh", "poll now")
        refresh.add_argument("clusters", nargs="*", metavar="CLUSTER")
        watch = _add(sub, "watch", "wait for jobs instead of polling the scheduler yourself")
        watch.add_argument("keys", nargs="+", metavar="CLUSTER/ID")
        watch.add_argument("--until", choices=("done", "start", "change"), default="done")
        watch.add_argument("--timeout", type=int, default=3600, metavar="S")
        watch.add_argument("--every", type=int, default=WATCH_MIN_S, metavar="S")
        _add(sub, "gc", "drop old registrations")
        _add(sub, "guide", "how agents use this")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        command = args.jobs_command or "ls"
        if command == "guide":
            print(service.guide_text(), end="", file=out)
            return 0
        if not runtime.configured():
            return _unconfigured(command, args, out)
        return _COMMANDS[command](args, out)


def _unconfigured(command: str, args: argparse.Namespace, out: TextIO) -> int:
    errors = list(runtime.config().errors)
    if command != "ls":
        raise Refused("bad_request", "; ".join(errors) or "no cluster configured (see `ls`)")
    if args.json:
        emit_json(out, {"v": 1, "configured": False, "errors": errors, "hint": service.hint()})
    else:
        print("\n".join([*(f"config: {e}" for e in errors), service.hint()]), file=out)
    return 0


def _me(name: str) -> str:
    agent = rails.cli_actor().agent
    if agent in (None, "unknown"):
        raise Refused("bad_request", f"{name}: this is not an agent started by actl")
    return agent


def ls(args: argparse.Namespace, out: TextIO) -> int:
    names = getattr(args, "cluster", None) or None
    agent = getattr(args, "agent", None)
    if agent == "me":
        agent = _me("--agent me")
    fresh = getattr(args, "fresh", False)
    found = runtime.backend().view(names, force=fresh)
    state = getattr(args, "state", "active")
    rows = clitext.select(found["jobs"], state, runtime.clock().now(), agent)
    if args.json:
        emit_json(out, {**found, "jobs": rows})
    else:
        print(clitext.text(found, rows, fresh), file=out)
    return 0


def show(args: argparse.Namespace, out: TextIO) -> int:
    job = runtime.backend().job(args.key, fill=True)
    if job is None:
        raise NotFound(f"no such job: {args.key}")
    if args.json:
        emit_json(out, job)
    else:
        print(clitext.detail(job), file=out)
    return 0


def register(args: argparse.Namespace, out: TextIO) -> int:
    actor = rails.cli_actor()
    if actor.agent and args.agent:
        raise Refused("bad_request", "--agent is for a person: an agent registers only for itself")
    note = args.note
    if note == "-":
        if actor.agent or not sys.stdin.isatty():
            raise Refused("bad_request", 'note "-" works only at an interactive command line')
        note = sys.stdin.read(NOTE_MAX)
    req = {name: getattr(args, name) for name, _ in REGISTER}
    req.update(note=note, notify=args.notify, track=args.track)
    got = runtime.register(req, caller_agent=actor.agent, human=actor.human, how="cli")
    if args.json:
        emit_json(out, got)
        return 0
    print(got["token"], file=out)
    print(f"{got['state']}: {got['key'] or 'id not known yet'}", file=out)
    print(got["hint"], file=out)
    if got["also"]:
        print(f"already registered by {got['also']}", file=out)
    if got["state"] == "queued":
        print("(queued: the collector is unreachable; it is sent later)", file=out)
    return 0


def refresh(args: argparse.Namespace, out: TextIO) -> int:
    got = runtime.backend().refresh(args.clusters or None, wait=True)
    if args.json:
        emit_json(out, got)
        return 0
    if got["refreshing"]:
        print(f"refreshed: {', '.join(got['refreshing'])}", file=out)
    for item in got["throttled"]:
        print(f"throttled: {item['cluster']}, again in {item['retry_s']} s", file=out)
    if not got["refreshing"] and not got["throttled"]:
        print("no such cluster", file=out)
    return 0


def _read(keys: list[str]) -> dict[str, dict | None]:
    found = runtime.backend().view()
    return {key: service.find(found, key) for key in keys}


def _expected(key: str) -> bool:
    """Registered but not listed yet: the scheduler's list may be older than the job."""
    backend = runtime.backend()
    if not isinstance(backend, Collector):
        return False
    cluster, _, job_id = key.partition("/")
    return any(
        e["cluster"] == cluster and e["id"] == job_id and not e.get("ended_at")
        for e in backend.registry.entries()
    )


def _holds(until: str, rows: dict, seen: set[str], changed: bool) -> bool:
    if until == "change":
        return changed
    classes = {
        key: (job or {}).get("state_class") if job or key not in seen else "done"
        for key, job in rows.items()
    }
    if until == "start":
        return all(cls == "running" or cls in ENDED for cls in classes.values())
    return all(cls in ENDED for cls in classes.values())


def watch(args: argparse.Namespace, out: TextIO) -> int:
    ticking = runtime.clock()
    every = max(WATCH_MIN_S, args.every)
    deadline = ticking.now() + min(max(args.timeout, 0), WATCH_MAX_S)
    last: dict[str, str | None] | None = None
    seen: set[str] = set()
    while True:
        rows = _read(args.keys)
        unknown = [k for k, job in rows.items() if not job and k not in seen and not _expected(k)]
        if unknown:
            raise NotFound(f"no such job: {', '.join(unknown)}")
        state = {key: job["state"] if job else None for key, job in rows.items()}
        changed = last is not None and state != last
        for key, now in state.items():
            if last is None or last[key] != now:
                before = "-" if last is None else last[key] or "-"
                shown = now or ("gone" if key in seen else "not listed yet")
                _say(args, out, key, before, shown)
        seen |= {key for key, job in rows.items() if job}
        if _holds(args.until, rows, seen, changed):
            return 0
        if ticking.now() + every > deadline:
            if args.json:
                emit_json(out, {"timeout": True, "jobs": state})
            else:
                print("timeout", file=out)
            return EXIT_TIMEOUT
        last = state
        ticking.sleep(every)


def _say(args: argparse.Namespace, out: TextIO, key: str, before: str, now: str) -> None:
    if args.json:
        emit_json(out, {"key": key, "from": before, "to": now})
    else:
        print(f"{key} {clitext.clean(before)} -> {clitext.clean(now)}", file=out)
    out.flush()


def gc(args: argparse.Namespace, out: TextIO) -> int:
    if rails.cli_actor().agent is not None:
        raise Refused("bad_request", "gc is for the owner")
    backend = runtime.backend()
    removed = backend.registry.gc() if isinstance(backend, Collector) else backend.gc()
    print(f"removed {removed}", file=out)
    return 0


_COMMANDS = {
    "ls": ls,
    "show": show,
    "register": register,
    "refresh": refresh,
    "watch": watch,
    "gc": gc,
}
