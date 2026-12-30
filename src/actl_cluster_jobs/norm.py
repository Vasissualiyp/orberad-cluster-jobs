"""Scheduler words, times, sizes and free text turned into the values of a job."""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from agentctl_core.kernel import redact

CLASSES: tuple[str, ...] = ("pending", "running", "done", "failed", "cancelled", "other")

_STATES = {
    "pending": "PENDING CONFIGURING REQUEUED REQUEUE_HOLD REQUEUE_FED RESV_DEL_HOLD",
    "running": "RUNNING COMPLETING STAGE_OUT SIGNALING RESIZING",
    "done": "COMPLETED",
    "failed": "FAILED TIMEOUT OUT_OF_MEMORY NODE_FAIL BOOT_FAIL DEADLINE PREEMPTED",
    "cancelled": "CANCELLED REVOKED",
}
_CLASS_OF = {word: name for name, words in _STATES.items() for word in words.split()}

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*\x07")
_DROPPED = ("Cc", "Cf", "Cs", "Co")
_SPACES = re.compile(r" {2,}")
_TOKEN = re.compile(r"(?<![A-Za-z0-9])aj-[0-9a-f]{6}(?![0-9A-Za-z])")
_EXIT = re.compile(r"(-?[0-9]+)(?::([0-9]+))?")
_EMPTY_TIMES = ("", "n/a", "unknown", "none", "(null)")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
# "Mon Mar 17 18:46:40 2030", as PBS and `ps -o lstart` write it (never read through the locale)
_CTIME = re.compile(
    r"[A-Za-z]{3} +([A-Za-z]{3}) +([0-9]{1,2}) +([0-9]{2}):([0-9]{2}):([0-9]{2}) +([0-9]{4})"
)
_DURATION = re.compile(r"(?:([0-9]+)-)?([0-9]+)(?::([0-9]+))?(?::([0-9]+))?(?:\.[0-9]*)?")
_GPU = re.compile(
    r"(?:gres[:/])?gpu(?::(?P<type>[A-Za-z][^:=(]*))?(?:[:=](?P<n>[0-9]{1,6}))?(?:\([^)]*\))?"
)
# The longest input looked at: far above every cap, so a hostile field cannot cost much.
_LOOKED_AT = 20_000


def exit_ok(code: str | None) -> bool | None:
    """True for "0" or "0:0", None when there is no readable exit code."""
    found = _EXIT.fullmatch(code.strip()) if code else None
    if found is None:
        return None
    return int(found[1]) == 0 and int(found[2] or 0) == 0


def state_class(word: str | None, exit_code: str | None = None) -> str:
    """The class of a Slurm state word; only the first word counts ("CANCELLED by 1000")."""
    words = (word or "").split()
    found = _CLASS_OF.get(words[0].rstrip("+").upper(), "other") if words else "other"
    if found == "done" and exit_ok(exit_code) is False:
        return "failed"
    return found


def _zone(name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        return None


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso(text: str | int | float | None, tz: str = "UTC") -> str | None:
    """A scheduler time (ISO, ctime text or epoch seconds) as ISO 8601 UTC with Z.

    A time without a zone is read in `tz`."""
    if text is None or isinstance(text, bool):
        return None
    try:
        if isinstance(text, (int, float)):
            return _utc(datetime.fromtimestamp(text, UTC))
        word = str(text).strip()
        if word.lower() in _EMPTY_TIMES:
            return None
        if re.fullmatch(r"[0-9]{9,11}(\.[0-9]+)?", word):
            return _utc(datetime.fromtimestamp(float(word), UTC))
        ctime = _CTIME.fullmatch(word)
        if ctime:
            month, day, hour, minute, second, year = ctime.groups()
            number = _MONTHS.index(month.title()) + 1
            moment = datetime(int(year), number, int(day), int(hour), int(minute), int(second))
        else:
            moment = datetime.fromisoformat(word)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=_zone(tz) or UTC)
        return _utc(moment)
    except (ValueError, OverflowError, OSError):
        return None


def epoch(iso_text: str | None) -> float | None:
    if not iso_text:
        return None
    try:
        moment = datetime.fromisoformat(iso_text)
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp()


def seconds(text: str | None) -> int | None:
    """ "D-HH:MM:SS", "D-HH[:MM]", "HH:MM:SS" or "MM:SS[.mmm]"; None for UNLIMITED and the like."""
    found = _DURATION.fullmatch(text.strip()) if text else None
    if found is None:
        return None
    days, *parts = found.groups()
    numbers = [int(part) for part in parts if part is not None]
    if days is not None:
        hours, minutes, secs = [*numbers, 0, 0][:3]
    elif len(numbers) == 3:
        hours, minutes, secs = numbers
    elif len(numbers) == 2:
        hours, (minutes, secs) = 0, numbers
    else:  # a bare number is minutes, as in a Slurm time limit
        hours, minutes, secs = 0, numbers[0], 0
    return int(days or 0) * 86400 + hours * 3600 + minutes * 60 + secs


def gpus(text: str | None) -> int:
    """GPUs named by a gres or TRES list; an untyped total wins over the typed parts."""
    untyped, typed = [], []
    for item in (text or "").split(","):
        found = _GPU.fullmatch(item.strip())
        if found:
            (typed if found["type"] else untyped).append(int(found["n"] or 1))
    return sum(untyped or typed)


def array_n(spec: str | None) -> int | None:
    """How many tasks "[1-5,7,10-12:2%4]" names; None when it cannot be read."""
    body = (spec or "").strip().strip("[]").split("%")[0]
    total = 0
    for part in body.split(","):
        found = re.fullmatch(r"([0-9]{1,9})(?:-([0-9]{1,9})(?::([0-9]{1,9}))?)?", part)
        if found is None:
            return None
        low, high, step = int(found[1]), int(found[2] or found[1]), int(found[3] or 1)
        if high < low or step < 1:
            return None
        total += (high - low) // step + 1
    return total


def split_id(job_id: str) -> tuple[str | None, str | None]:
    """(array parent, array task) of "2001_3", "2001_[1-20]", "3001[2]" or "3001[]"."""
    found = re.fullmatch(r"([0-9]+)(?:_([0-9]+|\[.*\])|\[([0-9]*)\])", job_id)
    if found is None:
        return None, None
    if found[2] is not None:
        return found[1], found[2]
    return found[1], found[3] or "[]"


def blank(cluster: str, job_id: str) -> dict:
    """A job with every key and nothing known."""
    job: dict = {"key": f"{cluster}/{job_id}", "cluster": cluster, "id": job_id}
    unknown = (
        "array_parent array_task array_n state reason queue account qos nodes cpus gpus mem "
        "limit_s left_s elapsed_s submit start end eta dependency nodelist comment name workdir "
        "local_workdir stdout stderr exit exit_ok token host pid cmd parse_error raw agent "
        "tracked_by note project"
    )
    job.update(dict.fromkeys(unknown.split()))
    job.update(state_class="other", verified=True, source="live", also=[], notify=False)
    return job


def tidy(text: str | bytes | None, cap: int) -> str | None:
    """One line without escapes, control or format characters, at most `cap` characters.

    For paths and words; free text goes through `clean`."""
    return _capped(_plain(text), cap)


def clean(text: str | bytes | None, cap: int) -> str | None:
    """`tidy` plus redaction of what looks like a secret."""
    line = _plain(text)
    return _capped(redact.text(line) if line else line, cap)


def _plain(text: str | bytes | None) -> str:
    if text is None:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    line = _ANSI.sub("", str(text)[:_LOOKED_AT])
    line = "".join(c for c in line if unicodedata.category(c) not in _DROPPED)
    return _SPACES.sub(" ", line).strip()


def _capped(line: str, cap: int) -> str | None:
    if len(line) > cap:
        line = line[: max(0, cap - 1)] + "…"
    return line or None


def find_token(text: str | None) -> str | None:
    found = _TOKEN.search(text or "")
    return found[0] if found else None
