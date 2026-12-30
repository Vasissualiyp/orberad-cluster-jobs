"""The plugin only reads: what each remote script runs is a written list."""

import re

import pytest

from orberad_cluster_jobs import commands, reach
from orberad_cluster_jobs.settings import Cluster

PROGRAMS = {
    "slurm_poll": {"squeue", "echo", "sacct", "true"},
    "slurm_fill": {"scontrol", "echo", "sacct"},
    "pbs_poll": {"set", "id", "echo", "qselect", "printf", "grep", "head", "qstat", "tail", "true"},
    "pbs_fill": {"qstat"},
    "ps_pids": {"ps"},
    "read_file": {"tail"},
}
FORBIDDEN = re.compile(
    r"\b(sbatch|scancel|srun|salloc|scontrol +(update|hold|release|requeue)|qsub|qdel|qalter|"
    r"qhold|qrls|kill|rm|mv|tee)\b|>"
)
_KEYWORDS = {"if", "then", "fi", "do", "done", "else"}


def programs(script: str) -> set[str]:
    """The first word of every simple command, also inside `$(...)`."""
    # what a single-quoted word holds is data; a double-quoted one may hold "$(...)"
    bare = re.sub(r"'[^']*'", "Q", script)
    found = set()
    for part in re.split(r";|\||&&|\$\(|\n", re.sub(r'"(?![^"]*\$\()[^"]*"', "Q", bare)):
        words = part.strip(' )"').split()
        while words and (words[0] in _KEYWORDS or re.match(r"[A-Za-z_]+=", words[0])):
            assigned = words.pop(0)
            if "=" in assigned:
                break  # "u=$" left of "$(": the command is in the next part
        if words and words[0] not in {*_KEYWORDS, "["}:  # "[" is a test of the shell
            found.add(words[0])
    return found


def test_every_script_is_listed():
    assert set(commands.SCRIPTS) == set(PROGRAMS)


@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_a_script_runs_only_its_listed_programs(name):
    assert programs(commands.SCRIPTS[name]) == PROGRAMS[name]


@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_no_script_can_write(name):
    assert not FORBIDDEN.search(commands.SCRIPTS[name])


def test_reach_runs_only_the_named_scripts():
    cluster = Cluster(name="cluster1", scheduler="slurm", ssh="cluster1-login")

    def never(*args, **kwargs):
        raise AssertionError("nothing may run")

    with pytest.raises(ValueError):
        reach.SshRunner(run_bounded=never).run(cluster, "sbatch", ("x",), timeout=1)


BAD = ["-x", "1; rm -rf /", "$(id)", "`id`", "1 2", "a|b", "../x", "", "1\n", "1\nid", "1'", '1"']


@pytest.mark.parametrize("bad", BAD)
def test_arguments_with_a_dash_or_shell_characters_are_refused(bad):
    for name in commands.SCRIPTS:
        good = {
            "slurm_poll": commands.slurm_poll_args(1),
            "slurm_fill": ("1", commands.EFF_FIELDS),
            "pbs_poll": ("10",),
            "pbs_fill": ("1",),
            "ps_pids": ("1",),
            "read_file": ("/tmp/x",),
        }[name]
        for number in range(len(good)):
            args = [*good]
            args[number] = bad
            with pytest.raises(ValueError):
                commands.build(name, *args)
