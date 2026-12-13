"""Companion UI module manifests (proposed spec 15).

Not the workbook contract: schema_version and model_version are absent and
must stay absent. Expected refusals are schema and correspondence rules, not
engine results.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "schemas" / "ui-module-manifest.v1.schema.json"
FIXTURE_PATH = ROOT / "fixtures" / "ui-modules" / "formula-lab-functions.v1.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
FIXTURE = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)


def _invalid(document: dict, *path: str) -> None:
    broken = copy.deepcopy(document)
    cursor = broken
    for key in path[:-1]:
        cursor = cursor[key]
    if path[-1] in cursor:
        del cursor[path[-1]]
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(broken)


def test_schema_is_draft_2020_12_and_closed():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    assert SCHEMA["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert SCHEMA["additionalProperties"] is False
    assert SCHEMA["properties"]["manifest_version"]["const"] == 1
    assert "schema_version" not in SCHEMA["properties"]
    assert "model_version" not in SCHEMA["properties"]
    assert SCHEMA["properties"]["kind"]["enum"] == ["function-reference"]


def test_functions_panel_manifest_validates():
    VALIDATOR.validate(FIXTURE)
    assert FIXTURE["id"] == "formula-lab-functions"
    assert FIXTURE["kind"] == "function-reference"
    assert FIXTURE["title"] == "Functions"
    assert FIXTURE["slots"]["inputs"]["functions"]["value_type"] == "catalog_functions"
    assert FIXTURE["bindings"]["functions"]["source"]["kind"] == "catalog.functions"
    assert FIXTURE["slots"]["outputs"] == {}


def test_unknown_kind_is_refused():
    document = copy.deepcopy(FIXTURE)
    document["kind"] = "bound-form"
    with pytest.raises(jsonschema.ValidationError) as raised:
        VALIDATOR.validate(document)
    assert "bound-form" in raised.value.message or "kind" in list(raised.value.schema_path)


def test_additional_property_is_refused():
    document = copy.deepcopy(FIXTURE)
    document["engine"] = "python"
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_function_reference_requires_catalog_binding():
    document = copy.deepcopy(FIXTURE)
    document["bindings"]["functions"]["source"] = {
        "kind": "workbook.bindings.input",
        "name": "unit_price",
    }
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_incompatible_source_for_slot_type_is_refused():
    # A catalog_functions slot bound to a session observation is invalid even
    # before kind-specific if/then: the Functions then-branch also refuses it.
    document = copy.deepcopy(FIXTURE)
    document["bindings"]["functions"]["source"] = {"kind": "session.diagnostics"}
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_required_manifest_fields_are_enforced():
    for field in SCHEMA["required"]:
        _invalid(FIXTURE, field)


def test_unknown_slot_on_function_reference_is_refused():
    document = copy.deepcopy(FIXTURE)
    document["slots"]["inputs"]["extra"] = {"value_type": "text"}
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_workbook_versions_must_not_appear():
    for field in ("schema_version", "model_version"):
        document = copy.deepcopy(FIXTURE)
        document[field] = 1
        with pytest.raises(jsonschema.ValidationError):
            VALIDATOR.validate(document)
