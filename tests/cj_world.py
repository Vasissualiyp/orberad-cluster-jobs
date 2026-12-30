"""The stand-in scheduler programs on a PATH of their own, and invented rows for them."""

import shutil
import time
from pathlib import Path

from orberad_cluster_jobs import reach

STANDINS = Path(__file__).resolve().parent / "standins"
TOOLS = ("sh", "cat", "grep", "head", "tail", "id")
NOW = time.time()


class World:
    def __init__(self, root: Path) -> None:
        self.answers = root / "answers"
        self.bin = root / "bin"
        self.answers.mkdir()
        self.bin.mkdir()
        # a PATH of links only: no scheduler this machine may have can be reached
        for name in TOOLS:
            (self.bin / name).symlink_to(shutil.which(name))
        for found in STANDINS.iterdir():
            (self.bin / found.name).symlink_to(found)

    def say(self, name: str, out: str = "", rc: int = 0, err: str = "") -> None:
        (self.answers / f"{name}.out").write_text(out)
        (self.answers / f"{name}.rc").write_text(str(rc))
        (self.answers / f"{name}.err").write_text(err)

    def run(self, cluster, name, args, node=""):
        return reach.SshRunner().run(cluster, name, args, timeout=20, node=node)

    def env(self) -> dict[str, str]:
        return {
            "CJ_STANDIN": str(self.answers),
            "ORBERAD_SSH_BIN": str(self.bin / "ssh"),
        }


def stamp(offset):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(NOW + offset))


def queue_row():
    fields = ["1001", "1001", "N/A", "RUNNING", "None", "part1", "acct-a", "normal", "1", "4"]
    fields += ["N/A", "4G", "1:00:00", "50:00", "10:00", stamp(-700), stamp(-600), ""]
    fields += ["node01", "", "demo run", "/scratch/alice/demo-project"]
    return "|~|".join(fields) + "\n"


def past_row():
    fields = ["1000", "1000", "COMPLETED", "0:0", "part1", "acct-a", "normal", "1", "4"]
    fields += ["cpu=4,mem=4G", "1:00:00", "0:10:00", stamp(-3000), stamp(-2900), stamp(-2300)]
    fields += ["demo-prep", "/scratch/alice/demo-project"]
    return "|~|".join(fields) + "\n"
