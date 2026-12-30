"""The page on a real server: a real tmux with core's fake agent, and the stand-ins as a Slurm
cluster, a PBS cluster and one that does not answer. Nothing is ever contacted."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.auth.pairing import Pairing
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Actor, StartSpec
from agentctl_core.testing import browser, plugins, web
from agentctl_core.testing.agents import wait_state
from agentctl_core.testing.tmux import wait_for
from agentctl_core.web.cmd import new_pairing
from playwright.sync_api import expect

from cj_app import TREE, home, make_world
from cj_world import past_row, queue_row

from .conftest import PAGE, loaded, rows, shot

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("one_browser")]

FLOOR_S = 5  # the least time between two forced polls that the settings allow
THIRD = """
[[plugins.cluster-jobs.clusters]]
name = "cluster3"
scheduler = "slurm"
ssh = "cluster3-login"
"""
PBS_DIR = "/scratch/alice/sample-app"
# pictures of the real server go where the fixture ones go
SHOTS = os.environ.get("CJ_SHOTS")
WIDE = {"viewport": {"width": 1440, "height": 800}}


@pytest.fixture
def pictures(tmp_path: Path) -> Any:
    folder = Path(SHOTS) if SHOTS else tmp_path / "shots"
    return lambda page, name: shot(page, name, folder)


def pbs_time(offset: float) -> str:
    return time.asctime(time.gmtime(time.time() + offset))


def pbs_job(state: str, name: str, **more: Any) -> dict:
    return {
        "Job_Name": name,
        "Job_Owner": "alice@login.example.com",
        "job_state": state,
        "queue": "batchq",
        "Account_Name": "acct-b",
        "Resource_List": {"select": "1:ncpus=8", "nodect": 1, "walltime": "24:00:00"},
        "ctime": pbs_time(-3000),
        "Variable_List": {"PBS_O_WORKDIR": PBS_DIR},
        **more,
    }


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    made = make_world(tmp_path, monkeypatch)
    # who the cluster says we are: not whoever runs the tests
    (made.bin / "id").unlink()
    (made.bin / "id").write_text("#!/bin/sh\necho alice\n")
    (made.bin / "id").chmod(0o755)
    made.say("squeue", queue_row())
    made.say("sacct", past_row())
    live = {"7001.pbs1": pbs_job("R", "demo-pbs-run", stime=pbs_time(-900))}
    made.say("qselect", "7001.pbs1\n")
    made.say("qstat", json.dumps({"Jobs": live}))
    (made.answers / "down").write_text("cluster3-login\n")
    return made


@pytest.fixture
def server(world: Any, tmp_path: Path, real_tmux_bin: str) -> Iterator[web.ServerProcess]:
    (tmp_path / "demo-project").mkdir()
    extra = (
        f"force_min_s = {FLOOR_S}\n"
        "[[plugins.cluster-jobs.paths]]\n"
        'cluster = "/scratch/alice"\n'
        f'local = "{tmp_path}"\n'
    )
    made = home(extra)
    config = Paths.from_env({"ACTL_HOME": str(made)}).config_d / "20-cluster-jobs.toml"
    config.write_text(config.read_text() + THIRD)
    with web.ServerProcess() as running:
        yield running
        assert "Traceback" not in running.stderr, running.stderr


@pytest.fixture
def agent(server: web.ServerProcess, tmp_path: Path) -> Iterator[str]:
    """The reference of a fake agent."""
    spec = StartSpec(
        kind="fake", cwd=str(tmp_path / "demo-project"), actor=Actor("cli", human=True)
    )
    try:
        rec = agents.start(spec)
        wait_for(lambda: agents.get(rec.key).session_id)
        yield f"{rec.host}/{rec.key}"
    finally:
        records.context().tmux().kill_server()


def register(ref: str, cluster: str, job: str) -> None:
    """A person says, on the command line, whose the job is."""
    words = ["cluster-jobs", "register", "--cluster", cluster, "--id", job, "--agent", ref]
    command = [sys.executable, "-P", "-c", web.PERSON, *words]
    done = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr


def link(server: web.ServerProcess, role: str) -> str:
    """A pairing link of its own for every browser: each one works once."""
    paths = Paths.from_env(dict(os.environ))
    return new_pairing(Pairing(paths), server.url.rstrip("/"), name="", role=role)["link"]


def open_jobs(server: web.ServerProcess, page: Any, role: str = "owner", fresh=True) -> Any:
    watch = browser.watch_console(page)
    browser.paired_page(server, page, link(server, role))
    page.goto(server.url.rstrip("/") + PAGE)
    if fresh:
        loaded(page)
    return watch


def block(page: Any, cluster: str) -> Any:
    return page.get_by_test_id(f"jobs-fresh-{cluster}")


def test_two_clusters_a_failing_one_and_a_job_that_ends(server, agent) -> None:
    with browser.browser_page() as page:
        watch = open_jobs(server, page)
        expect(rows(page, "cluster1")).to_contain_text(["demo run"])
        expect(rows(page, "cluster2")).to_contain_text(["demo-pbs-run"])
        expect(block(page, "cluster1")).to_contain_text("live")
        expect(block(page, "cluster3")).to_contain_text("never reached")
        row = rows(page, "cluster1").filter(has_text="demo run")
        expect(row).to_contain_text("RUNNING")
        browser.assert_clean(watch)


def test_refresh_shows_a_job_that_ended_and_a_cluster_that_went_away(
    server, agent, world, pictures
) -> None:
    with browser.browser_page() as page:
        watch = open_jobs(server, page)
        expect(rows(page, "cluster1").filter(has_text="demo run")).to_contain_text("RUNNING")
        ended = queue_row().split("|~|")
        world.say("squeue", "")
        row = past_row().replace("1000|~|1000|~|COMPLETED|~|0:0", "1001|~|1001|~|FAILED|~|1:0")
        world.say("sacct", row.replace("demo-prep", ended[-2]) + past_row())
        (world.answers / "down").write_text("cluster3-login\ncluster2-login\n")
        page.wait_for_timeout((FLOOR_S + 1) * 1000)
        page.get_by_test_id("jobs-refresh-all").click()
        gone = rows(page, "cluster1").filter(has_text="demo run")
        expect(gone).to_contain_text("FAILED", timeout=15_000)
        expect(gone).to_contain_text("exit 1:0")
        stale = block(page, "cluster2")
        expect(stale).to_contain_text("STALE since", timeout=15_000)
        expect(stale).to_contain_text("Connection refused")
        # what was known stays on the page
        expect(rows(page, "cluster2")).to_contain_text(["demo-pbs-run"])
        browser.assert_clean(watch)
        for theme in ("light", "dark"):
            page.emulate_media(color_scheme=theme)
            block(page, "cluster2").evaluate("(e) => e.scrollIntoView({ block: 'center' })")
            pictures(page, f"stale-desktop-{theme}")
    for theme in ("light", "dark"):
        with browser.browser_page("chromium", browser.PHONE, theme) as phone:
            open_jobs(server, phone, fresh=False)
            expect(block(phone, "cluster2")).to_contain_text("STALE since")
            # the page repaints as news come, so it is scrolled from inside, in one step
            block(phone, "cluster2").evaluate("(e) => e.scrollIntoView({ block: 'center' })")
            pictures(phone, f"stale-phone-{theme}")


def test_a_viewer_reads_and_nothing_more(server, agent) -> None:
    with browser.browser_page() as page:
        watch = open_jobs(server, page, "viewer")
        expect(rows(page, "cluster1")).to_contain_text(["demo run"])
        expect(page.get_by_test_id("jobs-refresh-all")).to_be_hidden()
        expect(page.get_by_test_id("jobs-refresh-cluster1")).to_be_hidden()
        rows(page, "cluster1").locator(".cj-name").first.click()
        expect(page.get_by_test_id("jobs-detail")).to_contain_text("demo run")
        browser.assert_clean(watch)


def test_the_web_cannot_say_which_machines_are_asked(server) -> None:
    with browser.browser_page() as page:
        browser.paired_page(server, page)
        watch = browser.watch_console(page)
        page.goto(f"{server.url}app/settings")
        part = page.locator('.setting-part[data-owner="cluster-jobs"]')
        expect(part).to_be_visible()
        # core shows the fields of a file-only object (model_fallback) as if they could be
        # changed; the server refuses them all the same, which is what is asked below
        for name in ("collector", "clusters", "paths"):
            field = part.locator(f'[data-setting="{name}"]')
            expect(field).to_contain_text("Can only be changed in the config file")
            expect(field.locator("input:enabled, textarea:enabled")).to_have_count(0)
        expect(part.get_by_role("spinbutton", name="force_min_s")).to_be_enabled()
        expect(part.get_by_role("textbox", name="collector")).to_be_disabled()
        browser.assert_clean(watch)
        watch.allow("400")  # the refusal below is asked for
        refused = {
            "collector": "box2",
            "clusters": [],
            "paths": [],
            "model_fallback": {"enabled": True, "command": ["true"]},  # valid, only not here
        }
        for name, value in refused.items():
            status = page.evaluate(
                """async (values) => {
                  const { api } = await import('@actl/sdk');
                  try {
                    await api.post('/api/settings', { owner: 'cluster-jobs', values });
                    return 'saved';
                  } catch (error) { return `${error.code}: ${error.message}`; }
                }""",
                {name: value},
            )
            assert status.startswith("bad_request: ") and "config file" in status, (name, status)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_dropped_job_reaches_the_agent_with_its_facts(server, agent, theme, pictures) -> None:
    key = agent.partition("/")[2]
    register(agent, "cluster1", "1001")
    with browser.browser_page("chromium", WIDE, theme) as page:
        watch = open_jobs(server, page)
        jobs = {"type": "panel", "id": "p-jobsjobs", "panel": "cluster-jobs.jobs", "state": {}}
        talk = {"type": "panel", "id": "p-chatchat", "panel": "chat", "state": {"ref": agent}}
        root = {"type": "split", "dir": "h", "ratio": 0.6, "a": jobs, "b": talk}
        page.evaluate(
            """async (body) => {
              const { api } = await import('@actl/sdk');
              await api.post('/api/workspaces/w-jobs', body);
            }""",
            {"name": "Jobs", "root": root, "expect_rev": 0},
        )
        page.goto(f"{server.url}app/workspaces/w-jobs")
        tile = page.get_by_test_id("jobs-page")
        source = tile.locator(".cj-row").filter(has_text="demo run").locator(".cj-name")
        expect(source).to_be_visible()
        # the registered job is this agent's
        expect(page.locator(".wsp").get_by_test_id("jobs-chip")).to_have_text(re.compile(r"1 job"))
        box = page.locator(".wsp [data-composer]")
        start, end = source.bounding_box(), box.bounding_box()
        page.mouse.move(start["x"] + 8, start["y"] + start["height"] / 2)
        page.mouse.down()
        page.mouse.move(end["x"] + end["width"] / 2, end["y"] + end["height"] / 2, steps=12)
        page.mouse.up()
        expect(box).to_have_value("@job:cluster1/1001 ")
        expect(page.locator(".composer .refs-pill")).to_contain_text("demo run")
        pictures(page, f"drop-real-{theme}")
        box.press("End")
        box.type("why is it slow?")
        box.press("Enter")
        turn = page.locator(".wsp .turns")
        for fact in ("cluster1/1001", "demo run", "RUNNING", "/scratch/alice/demo-project"):
            expect(turn).to_contain_text(fact, timeout=20_000)
        wait_state(key, "done")
        heard = agents.get(key).last_output
        assert "why is it slow?" in heard and "demo run" in heard, heard
        pictures(page, f"sent-real-{theme}")
        browser.assert_clean(watch)


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_nothing_configured_says_what_to_write(tmp_path, size, theme, pictures) -> None:
    plugins.home_with(TREE, tmp_path / "actl")
    view = browser.PHONE if size == "phone" else browser.DESKTOP
    with web.ServerProcess() as bare, browser.browser_page("chromium", view, theme) as page:
        watch = browser.watch_console(page)
        browser.paired_page(bare, page)
        page.goto(bare.url.rstrip("/") + PAGE)
        nothing = page.get_by_test_id("jobs-none")
        expect(nothing).to_contain_text("[[plugins.cluster-jobs.clusters]]")
        pictures(page, f"nothing-{size}-{theme}")
        browser.assert_clean(watch)
