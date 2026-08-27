"""Pre-flight validation of the upstream guidelines file.

Read-only: this never mutates the catalog. It runs twice — as its own cron entry ahead
of the refresh, so a bad file pages someone while the catalog is still intact, and again
inside the refresh before anything is written.

Per-row validation alone is not enough, because a file can parse cleanly and still be
wrong. The whole-file checks below are what stop a plausible-looking file from replacing
a good catalog with a bad one.
"""

import argparse
import json
import logging
import os
import sys
import uuid as uuidlib
from collections import Counter

import requests
from pydantic import ValidationError

from pipeline import logsetup
from pipeline.schema import UpstreamGuideline

API_BASE = os.environ.get("API_BASE", "http://localhost:8000")
DATA_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "new_guidelines.json"
)

MIN_ROWS = int(os.environ.get("MIN_ROWS", 4_000))
MAX_DRIFT = float(os.environ.get("MAX_DRIFT", 0.20))
TIMEOUT = 30

# Enough to see the shape of a systemic problem without writing 5,200 lines.
MAX_REPORTED = 20


class ValidationFailed(Exception):
    """The upstream file is not safe to load."""


def read_rows(path: str = DATA_FILE) -> list:
    with open(path) as f:
        rows = json.load(f)
    if not isinstance(rows, list):
        raise ValidationFailed(f"expected a JSON array, got {type(rows).__name__}")
    return rows


def parse_rows(rows: list, log: logging.Logger) -> list[dict]:
    """Validate every row against the upstream contract and map it to our API's shape.

    Every row is checked before raising, and each distinct problem is logged once with a
    count. Reporting only the first few errors is how the `procedure_codes` rename
    scrolled past unnoticed.
    """
    payloads: list[dict] = []
    problems: Counter[str] = Counter()

    for row in rows:
        try:
            payloads.append(UpstreamGuideline.model_validate(row).to_api_payload())
        except ValidationError as exc:
            for err in exc.errors():
                field = ".".join(str(p) for p in err["loc"]) or "<row>"
                problems[f"{field}: {err['msg']}"] += 1

    if problems:
        for problem, affected in problems.most_common(MAX_REPORTED):
            log.error(
                "upstream_row_invalid",
                extra={"problem": problem, "rows_affected": affected},
            )
        raise ValidationFailed(
            f"{sum(problems.values())} row errors across "
            f"{len(problems)} distinct problems in {len(rows)} rows"
        )

    return payloads


def check_duplicate_names(payloads: list[dict], log: logging.Logger) -> None:
    counts = Counter(p["name"] for p in payloads)
    dupes = {name: n for name, n in counts.items() if n > 1}
    if not dupes:
        return
    for name, n in list(dupes.items())[:MAX_REPORTED]:
        # Not `name`: LogRecord already owns that attribute and rejects the override.
        log.error("duplicate_guideline_name", extra={"guideline_name": name, "count": n})
    raise ValidationFailed(f"{len(dupes)} duplicate guideline names")


def check_volume(incoming: int, live_count: int, log: logging.Logger) -> None:
    if incoming < MIN_ROWS:
        raise ValidationFailed(
            f"upstream sent {incoming} rows, below the floor of {MIN_ROWS}"
        )

    if live_count == 0:
        # Nothing to protect, and refusing here would block the run that refills it.
        log.warning("live_catalog_empty_skipping_drift_check", extra={"incoming": incoming})
        return

    drift = (incoming - live_count) / live_count
    if abs(drift) > MAX_DRIFT:
        raise ValidationFailed(
            f"upstream sent {incoming} rows, {drift:+.1%} against the live "
            f"{live_count}, outside the +/-{MAX_DRIFT:.0%} limit"
        )


def fetch_live_count() -> int:
    resp = requests.get(f"{API_BASE}/guidelines/count", timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.json()["count"]


def validate(
    path: str = DATA_FILE,
    live_count: int | None = None,
    log: logging.Logger | None = None,
) -> list[dict]:
    """Return API-shaped payloads, or raise ValidationFailed without touching anything."""
    log = log or logging.getLogger("pipeline.validate")

    rows = read_rows(path)
    payloads = parse_rows(rows, log)
    check_duplicate_names(payloads, log)

    if live_count is None:
        live_count = fetch_live_count()
    check_volume(len(payloads), live_count, log)

    log.info(
        "upstream_file_validated",
        extra={"rows": len(payloads), "live_count": live_count},
    )
    return payloads


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", default=DATA_FILE)
    args = parser.parse_args()

    run_id = uuidlib.uuid4().hex[:12]
    log = logsetup.configure(run_id, "pipeline.validate")

    try:
        validate(args.file, log=log)
    except (ValidationFailed, OSError, ValueError, requests.RequestException) as exc:
        log.error(
            "preflight_failed",
            extra={"reason": str(exc), "error_type": type(exc).__name__},
        )
        return 1

    log.info("preflight_passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
