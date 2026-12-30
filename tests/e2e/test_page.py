"""The Jobs page over the fixture clusters: desktop and phone, light and dark."""

from __future__ import annotations

import re

import pytest
from agentctl_core.testing import browser
from playwright.sync_api import expect

from .conftest import PAGE, loaded, overflowing, rows

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("one_browser")]

HOSTILE = "<img src=x onerror=alert(1)>"


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_every_cluster_with_its_jobs_on_a_wide_screen(app, theme) -> None:
    with app.page(theme=theme) as page:
        loaded(page)
        for name in ("cluster1", "cluster2", "cluster2-gpu", "interactive1", "cluster3"):
            expect(page.get_by_test_id(f"jobs-cluster-{name}")).to_be_visible()
        first = page.get_by_test_id("jobs-cluster-cluster1")
        expect(first.locator(".cj-counts")).to_contain_text("running")
        expect(first.locator(".cj-capacity")).to_contain_text("/2048")
        # text of a job is text
        expect(page.get_by_text(HOSTILE)).to_have_count(1)
        expect(page.locator(".cj img")).to_have_count(0)
        expect(page.get_by_test_id("job-agent").first).to_be_visible()
        assert overflowing(page) == []
        app.shot(page, f"page-desktop-{theme}")
        page.get_by_test_id("jobs-group-cluster1").locator(
            ".cj-row"
        ).first.scroll_into_view_if_needed()
        page.get_by_test_id("jobs-group-interactive1").scroll_into_view_if_needed()
        app.shot(page, f"page-desktop-{theme}-below")


def test_the_url_keeps_the_filter_and_the_box_keeps_the_focus(app) -> None:
    with app.page(path=PAGE + "?state=failed") as page:
        loaded(page)
        states = page.get_by_test_id("jobs-state-failed")
        expect(states).to_have_attribute("aria-pressed", "true")
        words = page.locator(".cj-row .cj-statecell .cj-state")
        expect(words.first).to_be_visible()
        assert {w for w in words.all_inner_texts()} <= {"FAILED", "OUT_OF_MEMORY", "TIMEOUT"}
        page.get_by_test_id("jobs-state-all").click()
        expect(page).to_have_url(re.compile(r"\?state=all$"))
        search = page.get_by_test_id("jobs-search")
        search.press_sequentially("demo-run", delay=90)
        expect(page).to_have_url(re.compile(r"q=demo-run"))
        expect(search).to_be_focused()
        expect(rows(page, "cluster2")).to_have_count(0)
        page.reload()
        expect(page.get_by_test_id("jobs-search")).to_have_value("demo-run")
        expect(rows(page, "cluster1").first).to_contain_text("demo-run")


def test_arrays_fold_columns_sort_and_stay(app) -> None:
    with app.page() as page:
        loaded(page)
        array = rows(page, "cluster1").filter(has_text="demo-array")
        expect(array).to_have_count(1)
        expect(array).to_contain_text("2001_[1-20]")
        expect(array).to_contain_text("20 tasks: 3 running, 17 pending")  # the fixture adds up
        before = rows(page, "cluster1").count()
        array.click()
        expect(rows(page, "cluster1")).to_have_count(before + 4)
        app.shot(page, "array-open-light")

        head = page.get_by_test_id("jobs-group-cluster1").locator("th[data-sort=id]")
        head.get_by_role("button").click()
        expect(head).to_have_attribute("aria-sort", "ascending")
        expect(rows(page, "cluster1").first.locator(".cj-id")).to_have_text("1001")

        page.get_by_test_id("jobs-columns").click()
        page.locator(".sheet[open] label", has_text="QOS").locator("input").check()
        app.shot(page, "columns-light")
        page.locator(".sheet[open] .sheet-close").click()
        expect(page.locator("th[data-sort=qos]").first).to_be_visible()

        page.get_by_test_id("jobs-cluster-cluster1").locator(".cj-toggle").click()
        expect(rows(page, "cluster1")).to_have_count(0)
        page.reload()
        loaded(page)
        expect(page.locator("th[data-sort=qos]").first).to_be_visible()
        expect(rows(page, "cluster1")).to_have_count(0)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_filters_with_counts_and_grouping(app, theme) -> None:
    with app.page(theme=theme) as page:
        loaded(page)
        page.get_by_test_id("jobs-filters").click()
        sheet = page.locator(".sheet[open]")
        queue = sheet.get_by_test_id("jobs-filter-queue")
        expect(queue.locator("option", has_text=re.compile(r"^part1 \(\d+\)$"))).to_have_count(1)
        app.shot(page, f"filters-desktop-{theme}")
        sheet.get_by_test_id("jobs-filter-cluster").select_option("cluster2")
        sheet.get_by_role("button", name="Done").click()
        expect(page).to_have_url(re.compile(r"cluster=cluster2"))
        expect(page.get_by_test_id("jobs-filters")).to_have_text("Filters (1)")
        expect(page.locator(".cj-group")).to_have_count(1)
        page.get_by_test_id("jobs-group").select_option("agent")
        expect(page).to_have_url(re.compile(r"g=agent"))
        expect(page.locator(".cj-ghead.plain b").first).to_have_text("Refactor the error paths")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_detail_of_a_job(app, theme) -> None:
    with app.page(theme=theme) as page:
        loaded(page)
        page.get_by_test_id("jobs-state-all").click()
        rows(page, "cluster1").filter(has_text="demo-prep").locator(".cj-name").click()
        detail = page.get_by_test_id("jobs-detail")
        expect(detail).to_contain_text("Workdir (cluster)")
        expect(detail).to_contain_text("Efficiency")
        expect(detail).to_contain_text("/home/alice/src")
        expect(detail.get_by_test_id("job-why")).not_to_be_empty()
        box = page.locator(".sheet[open]").bounding_box()
        assert box["x"] + box["width"] >= 1279 and box["height"] >= 799
        app.shot(page, f"detail-desktop-{theme}")
        detail.get_by_role("button", name="Jobs of this agent").click()
        expect(page.locator(".sheet[open]")).to_have_count(0)
        expect(page).to_have_url(re.compile(r"agent=box1.*state=all|state=all.*agent=box1|agent="))
        expect(rows(page, "cluster1").first).to_be_visible()


def test_refresh_spins_until_the_cluster_was_polled(app) -> None:
    with app.page() as page:
        loaded(page)
        button = page.get_by_test_id("jobs-refresh-cluster1")
        app.server.session.post("/api/x/fixture/step", {"seconds": 60, "steps": 0})
        expect(button).to_be_enabled(timeout=30000)
        sent = []
        page.on("request", lambda r: sent.append(r) if r.url.endswith("/refresh") else None)
        button.click()
        expect(button).to_be_disabled()
        expect(button).not_to_have_class(re.compile("spin"), timeout=30000)
        assert sent[0].post_data_json == {"clusters": ["cluster1"], "via": "click"}
        assert sent[0].headers["x-actl-via"] == "click"


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_phone_has_cards_and_a_filters_sheet(app, theme) -> None:
    with app.page(size=browser.PHONE, theme=theme) as page:
        loaded(page)
        cards = page.get_by_test_id("jobs-card")
        expect(cards.first).to_be_visible()
        # what the old cards showed: queue, size and account; the cluster is the group's title
        run = cards.filter(has_text="demo-run")
        for word in ("part1", "1n/32c", "acct-a"):
            expect(run).to_contain_text(word)
        expect(run).not_to_contain_text("Cluster 1")
        expect(page.get_by_test_id("jobs-row")).to_have_count(0)
        expect(page.get_by_test_id("jobs-columns")).to_be_hidden()
        expect(page.get_by_test_id("jobs-state-active")).to_be_visible()
        assert overflowing(page) == []
        app.shot(page, f"page-phone-{theme}")
        page.get_by_test_id("jobs-group-cluster3").scroll_into_view_if_needed()
        app.shot(page, f"page-phone-{theme}-below")
        page.get_by_test_id("jobs-filters").tap()
        sheet = page.locator(".sheet[open]")
        expect(sheet.get_by_test_id("jobs-group")).to_be_visible()
        app.shot(page, f"filters-phone-{theme}")
        sheet.get_by_role("button", name="Done").tap()
        page.get_by_test_id("jobs-state-all").tap()
        cards.filter(has_text="demo-prep").first.locator(".cj-l1").tap()
        detail = page.get_by_test_id("jobs-detail")
        expect(detail).to_contain_text("Efficiency")
        box = page.locator(".sheet[open]").bounding_box()
        assert box["width"] >= 389 and box["height"] >= 840
        app.shot(page, f"detail-phone-{theme}")


def test_a_viewer_sees_no_paths_and_no_buttons(app) -> None:
    with app.page(link=app.link(viewer=True)) as page:
        loaded(page)
        expect(page.get_by_test_id("jobs-refresh-cluster1")).to_have_count(0)
        expect(page.get_by_test_id("jobs-refresh-all")).to_have_count(0)
        page.get_by_test_id("jobs-state-all").click()
        rows(page, "cluster1").filter(has_text="demo-prep").locator(".cj-name").click()
        detail = page.get_by_test_id("jobs-detail")
        expect(detail).to_contain_text("Account")
        expect(detail).not_to_contain_text("/scratch/")
        expect(detail).not_to_contain_text("Details unavailable")


def test_the_page_opens_by_its_keys(app) -> None:
    with app.page(path="/app/agents") as page:
        page.locator(".list .card").first.wait_for()
        page.keyboard.press("g")
        page.keyboard.press("j")
        expect(page).to_have_url(re.compile(r"/app/x/cluster-jobs$"))
        loaded(page)


def test_a_window_under_900_px_has_cards(app) -> None:
    for width, cards in ((899, True), (900, False)):
        with app.page(size={"viewport": {"width": width, "height": 800}}) as page:
            loaded(page)
            expect(page.locator(".cj-card").first).to_be_visible(visible=cards)
            expect(page.locator(".cj-tbl").first).to_be_visible(visible=not cards)
            expect(page.get_by_test_id("jobs-columns")).to_be_visible(visible=not cards)
