"""Whole-file checks: a file that parses cleanly can still be wrong."""

import json
import logging

import pytest

from pipeline import validate as v

log = logging.getLogger("test")


def row(name="Some guideline", codes="17028-5225-47", content="criteria"):
    return {"name": name, "codes": codes, "content": content}


def write(tmp_path, rows):
    path = tmp_path / "new_guidelines.json"
    path.write_text(json.dumps(rows))
    return str(path)


def test_valid_file_maps_to_api_payloads(tmp_path):
    path = write(tmp_path, [row(name=f"g{i}") for i in range(v.MIN_ROWS)])
    payloads = v.validate(path, live_count=v.MIN_ROWS, log=log)
    assert len(payloads) == v.MIN_ROWS
    assert set(payloads[0]) == {"name", "procedure_codes", "content"}


def test_renamed_field_fails_before_anything_is_written(tmp_path):
    rows = [row(name=f"g{i}") for i in range(v.MIN_ROWS)]
    for r in rows:
        r["procedure_codes"] = r.pop("codes")
    path = write(tmp_path, rows)
    with pytest.raises(v.ValidationFailed, match="row errors"):
        v.validate(path, live_count=v.MIN_ROWS, log=log)


def test_row_count_below_floor_is_rejected(tmp_path):
    path = write(tmp_path, [row(name=f"g{i}") for i in range(v.MIN_ROWS - 1)])
    with pytest.raises(v.ValidationFailed, match="below the floor"):
        v.validate(path, live_count=v.MIN_ROWS, log=log)


def test_empty_file_is_rejected(tmp_path):
    path = write(tmp_path, [])
    with pytest.raises(v.ValidationFailed):
        v.validate(path, live_count=5000, log=log)


def test_shrinking_too_far_against_live_is_rejected(tmp_path):
    """A file that is plausible on its own but implausible against what is live."""
    path = write(tmp_path, [row(name=f"g{i}") for i in range(v.MIN_ROWS)])
    with pytest.raises(v.ValidationFailed, match="outside"):
        v.validate(path, live_count=10_000, log=log)


def test_growing_too_far_against_live_is_rejected(tmp_path):
    path = write(tmp_path, [row(name=f"g{i}") for i in range(20_000)])
    with pytest.raises(v.ValidationFailed, match="outside"):
        v.validate(path, live_count=5000, log=log)


def test_drift_check_skipped_when_catalog_is_already_empty(tmp_path):
    """The refresh that refills an empty catalog must not be blocked by drift."""
    path = write(tmp_path, [row(name=f"g{i}") for i in range(v.MIN_ROWS)])
    assert len(v.validate(path, live_count=0, log=log)) == v.MIN_ROWS


def test_duplicate_names_are_rejected(tmp_path):
    rows = [row(name=f"g{i}") for i in range(v.MIN_ROWS)]
    rows[5]["name"] = rows[0]["name"]
    path = write(tmp_path, rows)
    with pytest.raises(v.ValidationFailed, match="duplicate"):
        v.validate(path, live_count=v.MIN_ROWS, log=log)


def test_non_list_payload_is_rejected(tmp_path):
    path = tmp_path / "new_guidelines.json"
    path.write_text(json.dumps({"guidelines": []}))
    with pytest.raises(v.ValidationFailed, match="JSON array"):
        v.validate(str(path), live_count=5000, log=log)


def test_every_distinct_problem_is_logged_once(tmp_path, caplog):
    """The old code printed the first three of 5,200 errors, so the cause scrolled away."""
    rows = [row(name=f"g{i}") for i in range(v.MIN_ROWS)]
    for r in rows:
        r["procedure_codes"] = r.pop("codes")
    rows[0]["content"] = ""
    path = write(tmp_path, rows)

    with caplog.at_level(logging.ERROR):
        with pytest.raises(v.ValidationFailed):
            v.validate(path, live_count=v.MIN_ROWS, log=logging.getLogger("pipeline.validate"))

    problems = {r.problem for r in caplog.records if hasattr(r, "problem")}
    assert any("codes" in p for p in problems)
    assert any("content" in p for p in problems)
