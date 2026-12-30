"""What the routes and the Jobs tile make of the page's requests."""

from types import SimpleNamespace

import pytest

from orberad_cluster_jobs import _panel_state, runtime, state, web


class Request:
    def __init__(self, **args) -> None:
        self.args = args
        self.actor = SimpleNamespace(role="owner")

    def arg(self, name, default=None):
        return self.args.get(name, default)


@pytest.fixture
def served(monkeypatch):
    """The route without a collector; the reads of the page it notes down."""
    read = []
    monkeypatch.setattr(runtime, "mark_page_read", lambda: read.append(True))
    monkeypatch.setattr(web.JOBS, "view", lambda **_: {"rev": "r1", "jobs": []})
    monkeypatch.setattr(state.now, "serving", False)
    return read


def test_only_a_page_that_is_looked_at_counts_as_read(served):
    web.jobs(Request(background="1"))
    assert served == [] and state.now.serving
    web.jobs(Request())
    assert served == [True]


def test_a_tile_keeps_its_filter_and_nothing_else():
    asked = {"state": "pending", "q": "x" * 500, "cluster": "", "agent": 3, "other": "no"}
    assert _panel_state({"filter": asked, "more": 1}) == {
        "filter": {"state": "pending", "q": "x" * 200}
    }
    assert _panel_state({}) == {"filter": {}}
    with pytest.raises(ValueError):
        _panel_state({"filter": "state=pending"})
