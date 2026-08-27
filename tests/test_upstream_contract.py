"""The contract that broke: upstream's field names must map onto the API's."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from api.main import GuidelineIn
from pipeline.schema import UpstreamGuideline

DATA_FILE = Path(__file__).resolve().parent.parent / "pipeline" / "data" / "new_guidelines.json"


def test_upstream_file_satisfies_the_api_contract():
    rows = json.loads(DATA_FILE.read_text())
    assert rows, "upstream file is empty"
    for row in rows:
        GuidelineIn(**UpstreamGuideline.model_validate(row).to_api_payload())


def test_mapping_renames_codes_to_procedure_codes():
    upstream = UpstreamGuideline(
        name="Ticagrelor quantity limit review (self-administered)",
        codes="17028-5225-47,61825-9447-87",
        content="Documentation is checked for legibility.",
    )
    assert upstream.to_api_payload() == {
        "name": "Ticagrelor quantity limit review (self-administered)",
        "procedure_codes": "17028-5225-47,61825-9447-87",
        "content": "Documentation is checked for legibility.",
    }


def test_upstream_rename_is_rejected_not_dropped():
    """The incident in one test: a renamed field must fail, not become an empty column."""
    with pytest.raises(ValidationError):
        UpstreamGuideline.model_validate(
            {"name": "n", "procedure_codes": "17028-5225-47", "content": "c"}
        )


def test_unknown_upstream_field_is_rejected():
    with pytest.raises(ValidationError):
        UpstreamGuideline.model_validate(
            {"name": "n", "codes": "17028-5225-47", "content": "c", "surprise": 1}
        )


@pytest.mark.parametrize(
    "codes",
    ["", "not-a-code", "1702-5225-47", "17028-5225-47,bogus", "17028522547"],
)
def test_malformed_codes_are_rejected(codes):
    with pytest.raises(ValidationError):
        UpstreamGuideline.model_validate({"name": "n", "codes": codes, "content": "c"})


def test_whitespace_around_codes_is_tolerated():
    assert UpstreamGuideline.model_validate(
        {"name": "n", "codes": "17028-5225-47, 61825-9447-87", "content": "c"}
    )


@pytest.mark.parametrize("field", ["name", "codes", "content"])
def test_empty_required_fields_are_rejected(field):
    row = {"name": "n", "codes": "17028-5225-47", "content": "c"} | {field: ""}
    with pytest.raises(ValidationError):
        UpstreamGuideline.model_validate(row)


def test_api_rejects_guideline_with_no_criteria():
    """`content` used to default to "", so the API happily stored empty guidelines."""
    with pytest.raises(ValidationError):
        GuidelineIn(name="n", procedure_codes="17028-5225-47")


def test_api_rejects_upstream_shape_directly():
    with pytest.raises(ValidationError):
        GuidelineIn(name="n", codes="17028-5225-47", content="c")
