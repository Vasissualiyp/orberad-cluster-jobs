import pytest

from orberad_cluster_jobs import norm


@pytest.mark.parametrize(
    ("word", "code", "expected"),
    [
        ("PENDING", None, "pending"),
        ("COMPLETING", None, "running"),
        ("COMPLETED", "0:0", "done"),
        ("COMPLETED", "2:0", "failed"),
        ("OUT_OF_MEMORY", None, "failed"),
        ("CANCELLED by 1000", None, "cancelled"),
        ("SUSPENDED", None, "other"),
        ("REQUEUE_FED_X", None, "other"),
        (None, None, "other"),
    ],
)
def test_state_classes(word, code, expected):
    assert norm.state_class(word, code) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1-00:00:00", 86400),
        ("1-12", 129600),
        ("3:12:40", 11560),
        ("20:00", 1200),
        ("00:01.500", 1),
        ("UNLIMITED", None),
        ("NOT_SET", None),
        ("", None),
    ],
)
def test_durations(text, expected):
    assert norm.seconds(text) == expected


def test_arrays_gpus_and_times():
    assert norm.array_n("[1-5,7,10-12:2]") == 8
    assert norm.array_n("[1-20%4]") == 20
    assert norm.split_id("2001_[1-20]") == ("2001", "[1-20]")
    assert norm.split_id("3001[2]") == ("3001", "2")
    assert [norm.gpus(t) for t in ("gres/gpu:4", "gpu:a100:2", "gres/gpu=4", "N/A")] == [4, 2, 4, 0]
    assert norm.iso("2030-03-17T12:00:00", "Etc/GMT+5") == "2030-03-17T17:00:00Z"
    assert norm.iso("Sun Mar 17 17:46:40 2030") == "2030-03-17T17:46:40Z"
    assert norm.iso(1_900_000_000) == "2030-03-17T17:46:40Z"
    assert norm.iso("Unknown") is None and norm.iso("soon") is None


def test_cleaning():
    assert norm.clean("\x1b[31mred\x1b[0m \u202ex\ny", 50) == "red xy"
    assert norm.clean("abcdef", 4) == "abc…"
    assert norm.clean(b"a\xffb", 10) == "a\ufffdb"
    assert norm.clean(" \t ", 10) is None
    assert norm.find_token("note aj-0b1c2d.") == "aj-0b1c2d"
    assert norm.find_token("maj-0b1c2d aj-0b1c2dff") is None
