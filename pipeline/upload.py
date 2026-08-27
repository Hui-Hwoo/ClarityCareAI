"""Nightly guideline refresh.

1. Validate the whole upstream file
2. Upload the new guidelines and verify they all landed
3. Only then delete the old ones

The order is the point. The previous version deleted first, so the run that failed to
upload anything left an empty catalog, and an empty catalog sends every prior
authorization request to manual review. Nothing destructive happens here until the
replacement data is in the database and counted.

This is fail-closed but not yet atomic: there is a window where old and new rows are
both live. Closing that window needs the transactional swap endpoint described in
PREVENTION.md section 4.
"""

import fcntl
import logging
import os
import signal
import sys
import time
import uuid as uuidlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import requests

from pipeline import logsetup
from pipeline import validate as preflight

API_BASE = os.environ.get("API_BASE", "http://localhost:8000")

# Overridable so a candidate file can be rehearsed against a real stack without
# touching the upstream drop, which is read-only.
DATA_FILE = os.environ.get("DATA_FILE", preflight.DATA_FILE)

DELETE_BATCH_SIZE = 50
UPLOAD_BATCH_SIZE = 100
WORKERS = 10
TIMEOUT = 30

MAX_ATTEMPTS = 4
BACKOFF_BASE = 2

# A refresh that is still running when the next one is due is a failure, not a slow
# success. Kill it rather than letting it run into business hours.
MAX_RUNTIME = int(os.environ.get("MAX_RUNTIME", 3600))
LOCK_FILE = os.environ.get("LOCK_FILE", "/tmp/guidelines-refresh.lock")


class RefreshError(Exception):
    """The refresh could not be completed."""


class LockHeld(RefreshError):
    """Another refresh is already running."""


class DeadlineExceeded(RefreshError):
    """The refresh ran past its wall-clock budget."""


def chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i : i + size]


@contextmanager
def single_run_lock(path: str = LOCK_FILE):
    """Refuse to start if a previous run is still holding the lock."""
    handle = open(path, "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise LockHeld(f"another refresh is holding {path}")
    try:
        yield
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


@contextmanager
def deadline(seconds: int, log: logging.Logger):
    def fire(signum, frame):
        raise DeadlineExceeded(f"refresh exceeded its {seconds}s budget")

    previous = signal.signal(signal.SIGALRM, fire)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def request_with_retries(method: str, url: str, log: logging.Logger, **kwargs):
    """Retry with backoff. Only for idempotent calls: GET and DELETE.

    Uploads are deliberately excluded. Without a stable key from upstream a retried POST
    whose response was lost would duplicate rows, so an upload failure aborts the run
    instead.
    """
    kwargs.setdefault("timeout", TIMEOUT)
    last_exc = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return requests.request(method, url, **kwargs)
        except requests.RequestException as exc:
            last_exc = exc
            if attempt == MAX_ATTEMPTS:
                break
            pause = BACKOFF_BASE ** (attempt - 1)
            log.warning(
                "request_retrying",
                extra={
                    "method": method,
                    "attempt": attempt,
                    "of": MAX_ATTEMPTS,
                    "sleep_s": pause,
                    "error": f"{type(exc).__name__}: {exc}",
                },
            )
            time.sleep(pause)
    raise RefreshError(
        f"{method} {url} failed after {MAX_ATTEMPTS} attempts: "
        f"{type(last_exc).__name__}: {last_exc}"
    )


def fetch_existing(log: logging.Logger) -> tuple[list[str], int]:
    resp = request_with_retries("GET", f"{API_BASE}/guidelines/uuids", log, timeout=120)
    resp.raise_for_status()
    body = resp.json()
    return body["uuids"], body["archived"]


def fetch_count(log: logging.Logger) -> int:
    resp = request_with_retries("GET", f"{API_BASE}/guidelines/count", log)
    resp.raise_for_status()
    return resp.json()["count"]


def upload_batch(batch: list[dict]) -> tuple[list[str], str | None]:
    try:
        resp = requests.post(f"{API_BASE}/guidelines/batch", json=batch, timeout=TIMEOUT)
    except requests.RequestException as exc:
        return [], f"{type(exc).__name__}: {exc}"
    if resp.status_code != 201:
        return [], f"HTTP {resp.status_code}: {resp.text[:200]}"
    return resp.json()["uuids"], None


def upload_all(payloads: list[dict], log: logging.Logger) -> list[str]:
    """Upload everything, or roll back what landed and raise.

    A partial upload is a failure for a full-replace job, so there is no success path
    that leaves the catalog short.
    """
    created: list[str] = []
    problems: Counter[str] = Counter()

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for uuids, problem in pool.map(
            upload_batch, chunks(payloads, UPLOAD_BATCH_SIZE)
        ):
            created.extend(uuids)
            if problem:
                problems[problem] += 1

    if problems or len(created) != len(payloads):
        for problem, batches in problems.most_common(preflight.MAX_REPORTED):
            log.error(
                "upload_batch_failed",
                extra={"problem": problem, "batches_affected": batches},
            )
        rollback(created, log)
        raise RefreshError(
            f"uploaded {len(created)} of {len(payloads)} guidelines; "
            "previous catalog left in place"
        )

    return created


def delete_uuids(uuids: list[str], log: logging.Logger) -> int:
    if not uuids:
        return 0

    def delete_batch(batch):
        resp = request_with_retries(
            "DELETE", f"{API_BASE}/guidelines/batch", log, json={"uuids": batch}
        )
        if resp.status_code != 200:
            raise RefreshError(
                f"delete failed: HTTP {resp.status_code} {resp.text[:200]}"
            )
        return resp.json()["deleted"]

    deleted = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for n in pool.map(delete_batch, chunks(uuids, DELETE_BATCH_SIZE)):
            deleted += n
    return deleted


def rollback(created: list[str], log: logging.Logger) -> None:
    if not created:
        return
    log.warning("rolling_back_partial_upload", extra={"rows": len(created)})
    try:
        removed = delete_uuids(created, log)
    except RefreshError as exc:
        log.error(
            "rollback_incomplete",
            extra={"rows": len(created), "reason": str(exc)},
        )
        return
    log.info("rollback_complete", extra={"removed": removed})


def refresh(log: logging.Logger) -> dict:
    old_uuids, archived = fetch_existing(log)
    log.info(
        "existing_catalog",
        extra={"guidelines": len(old_uuids), "archived": archived},
    )

    # Before anything is mutated. A bad file ends the run here, catalog untouched.
    payloads = preflight.validate(DATA_FILE, live_count=len(old_uuids), log=log)

    created = upload_all(payloads, log)
    log.info(
        "upload_complete",
        extra={"attempted": len(payloads), "succeeded": len(created)},
    )

    deleted = delete_uuids(old_uuids, log)
    log.info(
        "old_catalog_removed",
        extra={"attempted": len(old_uuids), "deleted": deleted},
    )

    live = fetch_count(log)
    if live != len(created):
        raise RefreshError(
            f"catalog holds {live} guidelines after the refresh, expected {len(created)}"
        )

    return {"uploaded": len(created), "deleted": deleted, "live": live}


def main() -> int:
    run_id = uuidlib.uuid4().hex[:12]
    log = logsetup.configure(run_id, "pipeline.upload")
    started = time.time()

    def elapsed():
        return round(time.time() - started, 1)

    try:
        with single_run_lock(LOCK_FILE), deadline(MAX_RUNTIME, log):
            result = refresh(log)
    except (
        preflight.ValidationFailed,
        RefreshError,
        requests.RequestException,
        OSError,
    ) as exc:
        log.error(
            "refresh_failed",
            extra={
                "reason": str(exc),
                "error_type": type(exc).__name__,
                "duration_s": elapsed(),
            },
        )
        return 1
    except Exception as exc:
        log.exception(
            "refresh_failed_unexpectedly",
            extra={"error_type": type(exc).__name__, "duration_s": elapsed()},
        )
        return 1

    log.info("refresh_complete", extra={**result, "duration_s": elapsed()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
