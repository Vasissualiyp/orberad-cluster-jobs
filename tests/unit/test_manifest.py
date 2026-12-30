import tomllib
from importlib import import_module
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_entry_point_is_the_contributor_of_this_plugin():
    manifest = tomllib.loads((ROOT / "plugin.toml").read_text())
    module, _, attr = manifest["entry"]["python"].partition(":")
    contributor = getattr(import_module(module), attr)
    assert contributor.id == contributor.owner == manifest["id"] == "cluster-jobs"
