from types import SimpleNamespace

import pytest
from orberad.hosts.inventory import HostConf

from orberad_cluster_jobs import commands, reach
from orberad_cluster_jobs.settings import Cluster

ONE = Cluster(name="cluster1", scheduler="slurm", ssh="cluster1-login", logins=("cluster1-b",))
ARGS = commands.slurm_poll_args(48)


def test_bad_arguments_are_refused():
    for name, value in (("slurm_fill", "-o"), ("ps_pids", "1,2;rm"), ("read_file", "/a/../b")):
        args = (value, commands.EFF_FIELDS) if name == "slurm_fill" else (value,)
        with pytest.raises(ValueError):
            commands.build(name, *args)


def test_the_remote_words_are_quoted_after_the_end_of_the_options():
    argv = reach.ssh_argv("cluster1-login", commands.build("ps_pids", "1,2"))
    at = argv.index("--")
    assert argv[at + 1] == "cluster1-login" and len(argv) == at + 3
    assert argv[-1].startswith("sh -c '") and """-p "$1\"' orberad-cj 1,2""" in argv[-1]
    assert "BatchMode=yes" in argv


class Bounded:
    def __init__(self, *answers):
        self.answers, self.aliases = list(answers), []

    def __call__(self, argv, *, input, timeout):
        self.aliases.append(argv[argv.index("--") + 1])
        return self.answers.pop(0)


def run(runner, cluster=ONE):
    return runner.run(cluster, "slurm_poll", ARGS, timeout=5)


def test_one_more_login_after_exit_255_only():
    bounded = Bounded((255, b"", b"no route"), (255, b"", b"no route"))
    assert run(reach.SshRunner(run_bounded=bounded)).rc == 255
    assert bounded.aliases == ["cluster1-login", "cluster1-b"]
    bounded = Bounded((1, b"", b"broken"))
    run(reach.SshRunner(run_bounded=bounded))
    assert bounded.aliases == ["cluster1-login"]


def test_output_is_cut_at_a_line_and_stderr_kept_to_one_line():
    out = b"x" * 100 + b"\n" + b"y" * reach.OUT_CAP
    result = run(reach.SshRunner(run_bounded=Bounded((0, out, b"a\nPermission denied\nb"))))
    assert result.out == b"x" * 100 + b"\n" + commands.CUT_MARK.encode() + b"\n"
    assert result.err == b"Permission denied"


def test_a_password_prompt_gives_the_batch_mode_error(tmp_path, monkeypatch):
    script = tmp_path / "ssh"
    script.write_text(
        "#!/bin/sh\necho 'alice@cluster1-login: Permission denied (publickey).' >&2\nexit 255\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("ORBERAD_SSH_BIN", str(script))
    result = run(reach.SshRunner(), Cluster(name="c", scheduler="slurm", ssh="cluster1-login"))
    assert result.rc == 255
    assert reach.short_error(result, "squeue") == "ssh: not reachable without a prompt (BatchMode)"


def test_a_missing_program_on_the_login_node():
    gone = reach.Result(127, b"", b"sh: squeue: not found")
    assert reach.short_error(gone, "squeue") == "squeue not found on the login node"


def test_no_ssh_program(monkeypatch):
    monkeypatch.setenv("ORBERAD_SSH_BIN", "/nonexistent/ssh")
    result = run(reach.SshRunner(), Cluster(name="c", scheduler="slurm", ssh="cluster1-login"))
    assert reach.short_error(result, "squeue") == "ssh is not installed on the collector"


def test_the_gateway_is_found_by_its_id():
    item = SimpleNamespace(id="demo")
    points = SimpleNamespace(items=lambda name: [item] if name == "core.transports" else [])
    assert reach.gateway(points, "demo") is item
    assert reach.gateway(points, "other") is None
    assert reach.gateway(None, "demo") is None
    cluster = Cluster(name="c", scheduler="slurm", ssh="cluster1-login", transport="other")
    result = run(reach.SshRunner(points=points), cluster)
    assert reach.short_error(result, "squeue") == "transport other is not installed"


def test_a_machine_of_the_inventory_goes_through_its_transport(tmp_path, monkeypatch):
    seen = []

    class Transport:
        id = "demo"

        def run(self, host, argv, *, input=None, timeout=20.0):
            seen.append((host.name, argv[:2]))
            return 0, b"ok", b""

    points = SimpleNamespace(items=lambda name: [Transport()])
    hosts = SimpleNamespace(hosts=lambda: (HostConf(name="box2", transport="demo"),))
    runner = reach.SshRunner(points=points, inventory=hosts)
    assert run(runner, Cluster(name="c", scheduler="slurm", host="box2")).out == b"ok"
    assert seen == [("box2", ["sh", "-c"])]
    missing = run(runner, Cluster(name="c", scheduler="slurm", host="box3"))
    assert reach.short_error(missing, "squeue") == "no machine box3 in the inventory"
    monkeypatch.setenv("ORBERAD_SSH_BIN", "/nonexistent/ssh")
    hosts = SimpleNamespace(hosts=lambda: (HostConf(name="box2", ssh="box2"),))
    result = run(
        reach.SshRunner(inventory=hosts), Cluster(name="c", scheduler="slurm", host="box2")
    )
    assert reach.short_error(result, "squeue") == "ssh is not installed on the collector"


def test_only_listed_nodes_are_asked():
    cluster = Cluster(
        name="i", scheduler="processes", nodes=("node01",), node_ssh="alice@{node}.example.com"
    )
    bounded = Bounded((0, b"", b""))
    runner = reach.SshRunner(run_bounded=bounded)
    refused = runner.run(cluster, "ps_pids", ("1",), timeout=5, node="node09")
    assert refused.rc == 127 and bounded.aliases == []
    runner.run(cluster, "ps_pids", ("1",), timeout=5, node="node01")
    assert bounded.aliases == ["alice@node01.example.com"]
