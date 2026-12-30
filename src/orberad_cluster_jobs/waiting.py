"""Which job ids an agent's last words say it is waiting on."""

from __future__ import annotations

import re

_ID = re.compile(r"\b\d{1,12}(?:_\d{1,7}(?!\w)|\[\d{0,7}\])?(?![\w])")
# what has to stand on the same line in front of the id
_BEFORE = (
    re.compile(r"\bwaiting\b[^\n]{0,40}\bjobs?\b[^\n]{0,20}\Z", re.IGNORECASE),
    re.compile(r"\b(?:squeue|qstat)\b[^\n]{0,40}\Z"),
)
_REACH = 90  # more than the longest of the two phrases


def waiting_on(text: str | None) -> set[str]:
    """Every job id `text` waits for ("waiting for job 1001", "squeue -j 1001")."""
    if not text:
        return set()
    found = set()
    for match in _ID.finditer(text):
        before = text[max(0, match.start() - _REACH) : match.start()]
        if any(phrase.search(before) for phrase in _BEFORE):
            found.add(match.group())
    return found
