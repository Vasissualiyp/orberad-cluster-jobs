"""Browser pages over a real `actl web serve` with this plugin. Every page's console must stay
clean. `CJ_SHOTS=<directory>` keeps the pictures the tests take there."""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

from agentctl_core.testing import browser, plugins
from playwright.sync_api import expect

TREE = Path(__file__).resolve().parents[2]
PAGE = "/app/x/cluster-jobs"


class App:
    def __init__(self, server, tmp: Path) -> None:
        self.server = server
        self.watches = []
        self.shots = Path(os.environ.get("CJ_SHOTS") or tmp / "shots")
        self.shots.mkdir(parents=True, exist_ok=True)

    def link(self, **fields) -> str:
        made = self.server.session.post("/api/pair", {"via": "click", **fields})
        assert made.status == 200, made.body
        return made.json()["link"]

    @contextmanager
    def page(self, size=browser.DESKTOP, theme="light", path=PAGE, link=None, allow=()):
        with browser.browser_page("chromium", size, theme) as page:
            watch = browser.watch_console(page)
            for pattern in allow:
                watch.allow(pattern)
            self.watches.append(watch)
            browser.paired_page(self.server, page, link or self.link())
            page.goto(self.server.url.rstrip("/") + path)
            yield page
            browser.assert_clean(watch)

    def shot(self, page, name: str) -> None:
        shot(page, name, self.shots)


def shot(page, name: str, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    page.evaluate("() => document.fonts.ready")
    page.wait_for_timeout(250)  # a sheet fades in
    page.screenshot(path=folder / f"{name}.png")


@pytest.fixture(scope="module")
def one_browser():
    with browser.shared_browsers():
        yield


@pytest.fixture
def app(tmp_path):
    with plugins.fixture_server(TREE, home=tmp_path / "home") as server:
        yield App(server, tmp_path)
        assert "Traceback" not in server.stderr, server.stderr


def loaded(page) -> None:
    """The page has the jobs of every fixture cluster."""
    expect(page.get_by_test_id("jobs-fresh-cluster1")).to_contain_text(re.compile(r"^live "))
    expect(page.get_by_test_id("jobs-fresh-cluster2")).to_contain_text(re.compile(r"^live "))
    expect(page.get_by_test_id("jobs-fresh-cluster3")).to_contain_text("never reached")


def rows(page, cluster: str):
    return page.get_by_test_id(f"jobs-group-{cluster}").get_by_test_id("jobs-row")


def overflowing(page) -> list[str]:
    """Elements of the page that stick out of the window to the right."""
    return page.evaluate(
        """() => [...document.querySelectorAll('.cj *')]
          .filter((e) => !e.closest('.cj-wrap, .cj-states, .cj-example'))
          .filter((e) => e.getBoundingClientRect().right > innerWidth + 1)
          .map((e) => e.className)"""
    )
