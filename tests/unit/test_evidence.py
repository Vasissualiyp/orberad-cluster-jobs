from types import SimpleNamespace

from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.store import JsonStore
from agentctl_core.kernel.types import Event

from actl_cluster_jobs.evidence import History, Mentions

T = 1_900_000_000.0
REF = "box1/claude-a1b2"


def changed(at, to):
    return Event("agent.changed", {"key": "claude-a1b2", "to": to}, scope=REF, ts=iso(at))


def test_a_state_reported_by_the_bus_holds_until_the_next_one(tmp_path):
    history = History(JsonStore(tmp_path / "states.json"), FakeClock(T + 1000))
    history.on_event(changed(T, "working"))
    history.on_event(changed(T + 500, "done"))
    assert history.was(REF, "working", T + 100, T + 200)
    assert history.was(REF, "working", T + 400, T + 600)
    assert not history.was(REF, "working", T + 600, T + 700)
    assert not history.was(REF, "working", T - 200, T - 100)


def test_a_sampled_state_is_not_believed_for_ever(tmp_path):
    history = History(JsonStore(tmp_path / "states.json"), FakeClock(T + 8000))
    history.sample([SimpleNamespace(ref=REF, state="working")], T)
    assert history.was(REF, "working", T + 60, T + 120)
    assert not history.was(REF, "working", T + 7000, T + 7100)


def test_three_transcripts_are_read_per_poll_then_the_answer_is_unknown(tmp_path):
    read = []
    tool = SimpleNamespace(summary="$ sbatch run.sh", input={})
    turn = SimpleNamespace(ts=iso(T), tools=(tool,))

    def transcript(ref):
        read.append(ref)
        return SimpleNamespace(turns=(turn,))

    mentions = Mentions(JsonStore(tmp_path / "m.json"), transcript, FakeClock(T + 600))
    refs = [f"box1/claude-{n}" for n in range(4)]
    got = [mentions.mentions(r, "cluster1/1001", T - 60, T + 60) for r in refs]
    assert got == [True, True, True, None]
    assert read == refs[:3]
    mentions.new_poll()
    assert mentions.mentions(refs[3], "cluster1/1001", T - 60, T + 60) is True
    assert mentions.mentions(refs[0], "cluster1/1001", T - 60, T + 60) is True
    assert read == refs  # the first answer came from the store
