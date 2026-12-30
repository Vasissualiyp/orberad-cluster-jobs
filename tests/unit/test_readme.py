"""The settings the README shows are settings the plugin takes, every one of them."""

import re
import tomllib
from pathlib import Path

import pytest

from orberad_cluster_jobs.settings import example_toml, load
from orberad_cluster_jobs.settings_schema import SCHEMA

README = (Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")
BLOCKS = re.findall(r"```toml\n(.*?)```", README, re.S)


def section(text: str) -> dict:
    return tomllib.loads(text)["plugins"]["cluster-jobs"]


def test_the_smallest_example_is_the_one_the_plugin_shows():
    assert BLOCKS[0] == example_toml()


@pytest.mark.parametrize("block", BLOCKS)
def test_an_example_has_no_error(block):
    found = load(section(block))
    assert found.errors == () and found.clusters


def test_the_full_example_names_every_setting():
    assert set(section(BLOCKS[1])) == set(SCHEMA["properties"])


def test_the_table_of_classes_matches_the_schema():
    only = {k for k, v in SCHEMA["properties"].items() if v.get("x-file-only")}
    rows = [line for line in README.splitlines() if line.startswith("| `")]
    named = [set(re.findall(r"`([a-z_]+)`", row.split("|")[1])) for row in rows]
    assert named == [only, set(SCHEMA["properties"]) - only]
