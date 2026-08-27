"""What must be true of a failed refresh: it says so, and it changes nothing.

These run the real `pipeline/upload.py` against an in-memory API and the real upstream
data file.
"""

import json
from pathlib import Path

import pytest

from pipeline import upload, validate
from tests.fake_api import FakeCatalog

UPSTREAM_ROWS = len(
    json.loads(
        (Path(__file__).resolve().parent.parent / "pipeline" / "data" / "new_guidelines.json").read_text()
    )
)


@pytest.fixture
def catalog(monkeypatch, tmp_path):
    """Point the pipeline at a fake API and a per-test lock file."""

    def install(**kwargs):
        fake = FakeCatalog(**kwargs)
        monkeypatch.setattr(upload, "requests", fake)
        monkeypatch.setattr(validate, "requests", fake)
        monkeypatch.setattr(upload, "LOCK_FILE", str(tmp_path / "refresh.lock"))
        monkeypatch.setattr(upload.time, "sleep", lambda _: None)
        return fake

    return install


def test_successful_refresh_replaces_the_catalog(catalog):
    fake = catalog(existing=5000)

    assert upload.main() == 0

    assert len(fake.rows) == UPSTREAM_ROWS
    assert not (fake.rows & fake.original), "old guidelines should be gone"
    assert fake.deleted_uuids == fake.original


def test_exits_non_zero_when_the_api_rejects_every_upload(catalog):
    """Last night's failure. The old job printed 'failed 5200' and exited 0."""
    catalog(existing=5000, upload_status=422)

    assert upload.main() == 1


def test_rejected_upload_leaves_the_catalog_intact(catalog):
    fake = catalog(existing=5000, upload_status=422)

    upload.main()

    assert fake.rows == fake.original, "the previous catalog must still be serving"
    assert fake.deleted_uuids == set()
    assert len(fake.rows) == 5000


def test_no_delete_is_attempted_before_the_upload_succeeds(catalog):
    """The ordering guarantee: nothing destructive runs until the new data is in."""
    fake = catalog(existing=5000, upload_status=500)

    upload.main()

    assert fake.deleted_uuids == set()


def test_partial_upload_is_rolled_back_and_reported(catalog):
    """A partial success is a failure for a full-replace job."""
    fake = catalog(existing=5000, fail_uploads_after=10)

    assert upload.main() == 1
    assert fake.rows == fake.original
    assert len(fake.rows) == 5000


def test_transient_delete_failures_are_retried(catalog):
    """DELETE is idempotent, so it is safe to retry and the run should still succeed."""
    fake = catalog(existing=5000, delete_fails_first=2)

    assert upload.main() == 0
    assert len(fake.rows) == UPSTREAM_ROWS


def test_upload_is_never_retried(catalog):
    """POST is not idempotent without a stable key: retrying would duplicate rows."""
    fake = catalog(existing=5000, upload_status=422)

    upload.main()

    expected_batches = -(-UPSTREAM_ROWS // upload.UPLOAD_BATCH_SIZE)
    assert fake.upload_batches == expected_batches


def test_a_second_refresh_will_not_start_while_one_is_running(catalog, tmp_path):
    catalog(existing=5000)
    lock = str(tmp_path / "refresh.lock")

    with upload.single_run_lock(lock):
        with pytest.raises(upload.LockHeld):
            with upload.single_run_lock(lock):
                pass


def test_bad_upstream_file_fails_before_any_write(catalog, monkeypatch, tmp_path):
    fake = catalog(existing=5000)

    renamed = [
        {"name": f"g{i}", "procedure_codes": "17028-5225-47", "content": "criteria"}
        for i in range(5200)
    ]
    path = tmp_path / "new_guidelines.json"
    path.write_text(json.dumps(renamed))
    monkeypatch.setattr(upload, "DATA_FILE", str(path))

    assert upload.main() == 1
    assert fake.rows == fake.original
    assert fake.upload_batches == 0
