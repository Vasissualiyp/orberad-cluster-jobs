import dataclasses
import tomllib

from orberad_cluster_jobs import settings

ONE = {"name": "cluster1", "scheduler": "slurm", "ssh": "cluster1-login"}


def load(*clusters, **top):
    return settings.load({"clusters": list(clusters), **top})


def names(cfg):
    return [c.name for c in cfg.clusters]


def test_empty_settings_are_no_clusters_and_no_errors():
    for raw in (None, {}):
        cfg = settings.load(raw)
        assert (cfg.clusters, cfg.errors) == ((), ())


def test_a_bad_cluster_is_left_out_with_its_reason_and_the_others_stay():
    bad = [
        {**ONE, "name": "Bad Name"},
        {**ONE, "name": "both", "host": "box2"},
        {"name": "nodeless", "scheduler": "processes"},
        {**ONE, "name": "zone", "timezone": "Nowhere/Nothing"},
        {**ONE, "name": "paint", "colour": "red"},
        {**ONE, "name": "optional", "ssh": "-oProxyCommand=x"},
    ]
    cfg = load(ONE, *bad)
    assert names(cfg) == ["cluster1"]
    assert len(cfg.errors) == len(bad)
    for said, word in zip(
        cfg.errors, ["name", "exactly one", "nodes", "timezone", "colour", "ssh"], strict=True
    ):
        assert word in said


def test_a_bad_top_value_falls_back_with_a_message():
    cfg = settings.load({"ttl_s": 1, "nonsense": True})
    assert cfg.ttl_s == 120
    assert any("ttl_s" in e for e in cfg.errors) and any("nonsense" in e for e in cfg.errors)


def test_pbs_queues_make_a_virtual_cluster():
    pbs = {"name": "cluster2", "scheduler": "pbs", "ssh": "cluster2-login", "label": "Two"}
    cfg = load({**pbs, "queues": {"batchq": "cluster2", "gpuq": "cluster2-gpu"}})
    assert names(cfg) == ["cluster2", "cluster2-gpu"]
    virtual = cfg.clusters[1]
    assert (virtual.parent, virtual.ssh, virtual.label) == (
        "cluster2",
        "cluster2-login",
        "Two gpuq",
    )


def test_a_queue_may_not_point_at_another_configured_cluster():
    pbs = {"name": "cluster2", "scheduler": "pbs", "ssh": "cluster2-login"}
    cfg = load(ONE, {**pbs, "queues": {"gpuq": "cluster1"}})
    assert names(cfg) == ["cluster1", "cluster2"]
    assert not cfg.clusters[1].queues and "gpuq" in cfg.errors[0]


def test_local_path_takes_the_longest_prefix_and_respects_only():
    paths = [
        {"cluster": "/scratch/alice", "local": "/home/alice/src"},
        {"cluster": "/scratch/alice/big", "local": "/home/alice/big", "only": "cluster1"},
    ]
    cfg = load(ONE, {**ONE, "name": "cluster2"}, paths=paths)
    assert settings.local_path(cfg, "cluster1", "/scratch/alice/big/x") == "/home/alice/big/x"
    assert settings.local_path(cfg, "cluster2", "/scratch/alice/big/x") == "/home/alice/src/big/x"
    assert settings.local_path(cfg, "cluster1", "/scratch/alicex") is None


def test_the_example_is_a_working_configuration():
    raw = tomllib.loads(settings.example_toml())["plugins"]["cluster-jobs"]
    cfg = settings.load(raw)
    assert names(cfg) == ["cluster1"] and not cfg.errors


def test_which_settings_the_web_may_change():
    """What names a machine, a path or a program is read from config.toml only."""
    rules = settings.SCHEMA["properties"]
    file_only = {name for name, rule in rules.items() if rule.get("x-file-only")}
    assert file_only == {"collector", "clusters", "paths", "model_fallback"}
    assert all(rules[name].get("x-restart") for name in set(rules) - file_only)
    assert {f.name for f in dataclasses.fields(settings.Config)} - {"errors"} == set(rules)
