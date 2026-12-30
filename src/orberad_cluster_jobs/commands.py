"""The only programs the plugin runs on another machine: constants with checked arguments.

An argument reaches a script as a positional parameter and is never put into its text. A poll
script reports the exit code of each command, so that a failed list is not read as an empty one.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

MARK: str = "@@ORBERAD-CJ@@"
RC_MARK = "@@ORBERAD-CJ-RC@@"  # "<mark> <word> <exit code>"
USER_MARK = "@@ORBERAD-CJ-USER@@"  # "<mark> <remote user>"
CUT_MARK = "@@ORBERAD-CJ-CUT@@"  # added by `reach` where it cut the output

SQUEUE_FMT: str = (
    "%i|~|%F|~|%K|~|%T|~|%r|~|%P|~|%a|~|%q|~|%D|~|%C|~|%b|~|%m|~|%l|~|%L|~|%M|~|%V|~|%S|~|%E|~|"
    "%N|~|%k|~|%j|~|%Z"
)
START_FMT: str = "%i|~|%S|~|%Y|~|%r"
SACCT_FIELDS: str = (
    "JobID,JobIDRaw,State,ExitCode,Partition,Account,QOS,NNodes,NCPUS,ReqTRES,"
    "Timelimit,Elapsed,Submit,Start,End,JobName,WorkDir"
)
EFF_FIELDS: str = "JobID,TotalCPU,CPUTimeRAW,MaxRSS,ReqMem,AllocCPUS,Elapsed,State"

_SLURM_POLL = (
    'squeue --me -h -o "$1"; echo "@@ORBERAD-CJ-RC@@ squeue $?"; echo @@ORBERAD-CJ@@; '
    'squeue --me --start -h -o "$2"; echo "@@ORBERAD-CJ-RC@@ start $?"; echo @@ORBERAD-CJ@@; '
    'sacct -X -n -P --delimiter=\'|~|\' -S "now-$3hours" -o "$4"; '
    'echo "@@ORBERAD-CJ-RC@@ sacct $?"; true'
)
_SLURM_FILL = (
    'scontrol show job -o "$1"; '
    'echo @@ORBERAD-CJ@@; sacct -n -P --delimiter=\'|~|\' -j "$1" -o "$2"'
)
# The ids of `qselect` that are job ids. "]" stands first in the bracket, as grep needs it.
_PBS_IDS = "grep -E '^[0-9][][0-9A-Za-z._-]*$'"
# `set -f`: an array id such as 3001[] must not be taken for a file pattern.
_PBS_POLL = (
    'set -f; u=$(id -un); echo "@@ORBERAD-CJ-USER@@ $u"; '
    'ids=$(qselect -u "$u"); echo "@@ORBERAD-CJ-RC@@ list $?"; '
    f'ids=$(printf \'%s\\n\' "$ids" | {_PBS_IDS} | head -n "$1"); '
    'if [ -n "$ids" ]; then qstat -f -F json $ids; r=$?; echo; echo "@@ORBERAD-CJ-RC@@ full $r"; '
    "fi; "
    "echo @@ORBERAD-CJ@@; "
    'h=$(qselect -x -s F -u "$u"); echo "@@ORBERAD-CJ-RC@@ hlist $?"; '
    f"h=$(printf '%s\\n' \"$h\" | {_PBS_IDS} | tail -n 200); "
    'if [ -n "$h" ]; then qstat -x -f -F json $h; r=$?; echo; echo "@@ORBERAD-CJ-RC@@ hfull $r"; '
    "fi; "
    "true"
)
_PBS_FILL = 'qstat -x -f -F json "$1"'
# `ps` answers 1 and prints nothing when none of the pids is alive; see `collector_poll`.
_PS_PIDS = 'ps -o pid=,etimes=,stat=,pcpu=,rss=,args= -p "$1"'
_READ_FILE = 'tail -c 1048576 -- "$1"'

SCRIPTS: Mapping[str, str] = {
    "slurm_poll": _SLURM_POLL,
    "slurm_fill": _SLURM_FILL,
    "pbs_poll": _PBS_POLL,
    "pbs_fill": _PBS_FILL,
    "ps_pids": _PS_PIDS,
    "read_file": _READ_FILE,
}

_ALIAS = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,252}")
_PATH = re.compile(r"/[A-Za-z0-9._/+-]{0,399}")
_SLURM_ID = re.compile(r"[0-9]{1,12}(_[0-9]{1,7})?")
_PBS_ID = re.compile(r"[0-9]{1,12}(\[[0-9]{0,7}\])?(\.[A-Za-z0-9.-]{1,64})?")
_PIDS = re.compile(r"[0-9]{1,8}(,[0-9]{1,8}){0,99}")


def valid_alias(text: str) -> bool:
    """An ssh alias: nothing ssh could read as an option or a shell as more than a word."""
    return isinstance(text, str) and _ALIAS.fullmatch(text) is not None


def valid_path(text: str) -> bool:
    return (
        isinstance(text, str) and _PATH.fullmatch(text) is not None and ".." not in text.split("/")
    )


def _sorted_pids(text: str) -> bool:
    if _PIDS.fullmatch(text) is None:
        return False
    numbers = [int(word) for word in text.split(",")]
    return numbers == sorted(set(numbers))


def _is(value: str):
    return value.__eq__


def _matches(pattern: re.Pattern[str]):
    return lambda text: pattern.fullmatch(text) is not None


_CHECKS = {
    "slurm_poll": (
        _is(SQUEUE_FMT),
        _is(START_FMT),
        _matches(re.compile(r"[0-9]{1,3}")),
        _is(SACCT_FIELDS),
    ),
    "slurm_fill": (_matches(_SLURM_ID), _is(EFF_FIELDS)),
    "pbs_poll": (_matches(re.compile(r"[0-9]{1,5}")),),
    "pbs_fill": (_matches(_PBS_ID),),
    "ps_pids": (_sorted_pids,),
    "read_file": (valid_path,),
}


def build(name: str, *args: str) -> list[str]:
    """The words to run for script `name`; ValueError for anything not allowed."""
    checks = _CHECKS.get(name)
    if checks is None or len(args) != len(checks):
        raise ValueError(f"not a command of this plugin: {name} with {len(args)} arguments")
    for number, (check, value) in enumerate(zip(checks, args, strict=True), 1):
        if not isinstance(value, str) or value.startswith("-") or check(value) is not True:
            raise ValueError(f"{name}: argument {number} is not allowed")
    return ["sh", "-c", SCRIPTS[name], "orberad-cj", *args]


def slurm_poll_args(hours: int) -> tuple[str, ...]:
    return (SQUEUE_FMT, START_FMT, str(int(hours)), SACCT_FIELDS)
