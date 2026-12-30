"""Jobs beside the agents: the chip in a chat, the badge on a card, the filter `cluster:`, and a
job dragged onto a message box."""

from __future__ import annotations

import re

import pytest
from agentctl_core.testing import browser
from agentctl_core.web.fixture import agent_refs
from playwright.sync_api import expect

from .conftest import PAGE

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("one_browser")]

STREAM = agent_refs()["stream"]


def chat(ref: str) -> str:
    return "/app/agents/" + ref


def card(page, ref: str):
    return page.locator(f'.card[data-ref="{ref}"]')


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_the_chip_of_a_chat_leads_to_the_agents_jobs(app, size, theme) -> None:
    view = browser.PHONE if size == "phone" else browser.DESKTOP
    with app.page(size=view, theme=theme, path=chat(STREAM)) as page:
        chip = page.get_by_test_id("jobs-chip")
        expect(chip).to_have_text(re.compile(r"^⏳ \d+ jobs$"))
        app.shot(page, f"chip-{size}-{theme}")
        chip.click()
        expect(page).to_have_url(
            re.compile(r"/app/x/cluster-jobs\?agent=box1%2F.*state=all&g=none")
        )
        items = page.locator(".cj-row, .cj-card")
        expect(items.first).to_be_visible()
        who = items.get_by_test_id("job-agent").first
        expect(who).to_be_visible()
        assert page.get_by_text("demo-merge").count() == 0  # another agent's job


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_card_has_a_badge_and_the_filter_finds_by_cluster(app, theme) -> None:
    with app.page(theme=theme, path="/app/agents") as page:
        badge = card(page, STREAM).locator(".badge", has_text="⏳")
        expect(badge).to_have_text(re.compile(r"⏳\d+"))
        # an agent with jobs that run and one that failed shows both counts, as the old page did
        both = page.locator(".list .card .badge", has_text="✗")
        expect(both.first).to_have_text(re.compile(r"^⏳\d+ ✗\d+$"))
        app.shot(page, f"badges-desktop-{theme}")
        box = page.locator(".filter input").first
        cards = page.locator(".list .card")
        every = cards.count()
        box.fill("cluster:cluster1")
        expect(cards).not_to_have_count(every)
        expect(card(page, STREAM)).to_be_visible()
        kept = cards.count()
        box.fill("cluster:cluster3")  # nobody has a job on a cluster that was never reached
        expect(cards).to_have_count(0)
        box.fill("cluster:any")
        expect(card(page, STREAM)).to_be_visible()
        assert kept <= cards.count() < every
        box.fill("")
        expect(cards).to_have_count(every)


def workspace(app) -> None:
    jobs = {"type": "panel", "id": "p-jobsjobs", "panel": "cluster-jobs.jobs", "state": {}}
    talk = {"type": "panel", "id": "p-chatchat", "panel": "chat", "state": {"ref": STREAM}}
    root = {"type": "split", "dir": "h", "ratio": 0.62, "a": jobs, "b": talk}
    made = app.server.session.post(
        "/api/workspaces/w-jobs", {"name": "Jobs", "root": root, "expect_rev": 0}
    )
    assert made.status == 200, made.body


def drag(page, source, target) -> None:
    start, end = source.bounding_box(), target.bounding_box()
    page.mouse.move(start["x"] + 8, start["y"] + start["height"] / 2)
    page.mouse.down()
    page.mouse.move(end["x"] + end["width"] / 2, end["y"] + end["height"] / 2, steps=12)
    page.mouse.up()


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_job_dragged_onto_a_message_box_is_a_reference(app, theme) -> None:
    workspace(app)
    wide = {"viewport": {"width": 1440, "height": 800}}
    with app.page(size=wide, theme=theme, path="/app/workspaces/w-jobs") as page:
        tile = page.get_by_test_id("jobs-page")
        rows = tile.locator(".cj-row")
        expect(rows.first).to_be_visible()
        box = page.locator(".wsp [data-composer]")
        drag(page, rows.filter(has_text="demo-train").locator(".cj-name"), box)
        expect(box).to_have_value("@job:cluster1/1002 ")
        pill = page.locator(".composer .refs-pill")
        expect(pill).to_contain_text("demo-train")
        expect(page.get_by_test_id("jobs-detail")).to_have_count(0)  # a drag is not a click
        # an array row carries brackets, which a reference cannot: the array's own id goes
        box.fill("")
        drag(page, rows.filter(has_text="demo-array").locator(".cj-name"), box)
        expect(box).to_have_value("@job:cluster1/2001 ")
        app.shot(page, f"drag-workspace-{theme}")
        # the tile keeps its filter in the workspace
        tile.get_by_test_id("jobs-state-pending").click()
        expect(tile.get_by_test_id("jobs-state-pending")).to_have_attribute("aria-pressed", "true")
        page.wait_for_timeout(1500)  # a workspace is saved a moment after a change
        page.reload()
        expect(page.get_by_test_id("jobs-state-pending")).to_have_attribute("aria-pressed", "true")


def test_a_finger_held_on_a_card_opens_its_detail(app) -> None:
    with app.page(size=browser.PHONE, path=PAGE) as page:
        target = page.get_by_test_id("jobs-card").filter(has_text="demo-train")
        expect(target).to_be_visible()
        place = target.locator(".cj-l1").bounding_box()
        point = {"x": place["x"] + 60, "y": place["y"] + place["height"] / 2}
        session = page.context.new_cdp_session(page)
        session.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
        page.wait_for_timeout(800)
        session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        session.detach()
        expect(page.get_by_test_id("jobs-detail")).to_contain_text("demo-train")
