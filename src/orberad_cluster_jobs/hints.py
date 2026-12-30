"""`jobs.csv` files on a login node: the project and a note a person wrote for some jobs."""

from __future__ import annotations

import csv
import io

from . import norm

_ROWS_MAX = 5000


def parse_csv(text: bytes) -> dict[str, dict]:
    """job_id -> {"project", "note"}. A header row with `job_id` is required."""
    found: dict[str, dict] = {}
    reader = csv.DictReader(io.StringIO(text.decode("utf-8-sig", errors="replace")))
    try:
        if "job_id" not in [(name or "").strip() for name in reader.fieldnames or []]:
            return {}
        for number, row in enumerate(reader):
            if number >= _ROWS_MAX:
                break
            values = {(k or "").strip(): v for k, v in row.items() if isinstance(v, str)}
            job_id = norm.tidy(values.get("job_id"), 40)
            if job_id:
                found[job_id] = {
                    "project": norm.clean(values.get("project"), 100),
                    "note": norm.clean(values.get("note"), 300),
                }
    except csv.Error:
        pass  # what was read before the bad line still counts
    return found
