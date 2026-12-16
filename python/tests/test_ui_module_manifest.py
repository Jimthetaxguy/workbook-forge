"""Companion UI module manifests (proposed spec 15).

Not the workbook contract: schema_version and model_version are absent and
must stay absent. Expected refusals are schema and correspondence rules, not
engine results. A generated bound-form names only declared v1 bindings.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest

from workbook_forge.model import hydrate
from workbook_forge.ui_modules import (
    ViewModuleError,
    check_array_preview,
    check_bound_form,
    check_formula_issues,
    check_function_reference,
    check_manifest_bindings_declared,
    check_view_composition,
    declared_binding_names,
    generate_bound_form,
    validate_ui_module_manifest,
    view_module_error_text,
)

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "schemas" / "ui-module-manifest.v1.schema.json"
FUNCTIONS_PATH = ROOT / "fixtures" / "ui-modules" / "formula-lab-functions.v1.json"
ISSUES_PATH = ROOT / "fixtures" / "ui-modules" / "formula-lab-issues.v1.json"
ARRAY_PREVIEW_PATH = ROOT / "fixtures" / "ui-modules" / "formula-lab-array-preview.v1.json"
CHROME_PATH = ROOT / "fixtures" / "ui-modules" / "formula-lab-chrome.v1.json"
BOUND_FORM_PATH = ROOT / "fixtures" / "ui-modules" / "operating-scenario-bound-form.v1.json"
REFUSALS_PATH = ROOT / "fixtures" / "ui-modules" / "manifest-refusals.v1.json"
WORKBOOK_PATH = ROOT / "fixtures" / "operating-scenario.workbook.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
FUNCTIONS = json.loads(FUNCTIONS_PATH.read_text(encoding="utf-8"))
ISSUES = json.loads(ISSUES_PATH.read_text(encoding="utf-8"))
ARRAY_PREVIEW = json.loads(ARRAY_PREVIEW_PATH.read_text(encoding="utf-8"))
CHROME = json.loads(CHROME_PATH.read_text(encoding="utf-8"))
BOUND_FORM = json.loads(BOUND_FORM_PATH.read_text(encoding="utf-8"))
REFUSALS = json.loads(REFUSALS_PATH.read_text(encoding="utf-8"))
WORKBOOK = json.loads(WORKBOOK_PATH.read_text(encoding="utf-8"))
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
    assert SCHEMA["properties"]["kind"]["enum"] == [
        "function-reference",
        "bound-form",
        "formula-issues",
        "array-preview",
        "view-composition",
    ]


def test_functions_panel_manifest_validates():
    VALIDATOR.validate(FUNCTIONS)
    assert FUNCTIONS["id"] == "formula-lab-functions"
    assert FUNCTIONS["kind"] == "function-reference"
    assert FUNCTIONS["title"] == "Functions"
    assert FUNCTIONS["slots"]["inputs"]["functions"]["value_type"] == "catalog_functions"
    assert FUNCTIONS["bindings"]["functions"]["source"]["kind"] == "catalog.functions"
    assert FUNCTIONS["slots"]["outputs"] == {}


def test_issues_panel_manifest_validates():
    VALIDATOR.validate(ISSUES)
    assert ISSUES["id"] == "formula-lab-issues"
    assert ISSUES["kind"] == "formula-issues"
    assert ISSUES["title"] == "Formula issues"
    assert ISSUES["slots"]["inputs"]["diagnostics"]["value_type"] == "diagnostics"
    assert ISSUES["bindings"]["diagnostics"]["source"]["kind"] == "session.diagnostics"
    assert ISSUES["slots"]["outputs"] == {}
    check_formula_issues(ISSUES)


def test_array_preview_manifest_validates():
    VALIDATOR.validate(ARRAY_PREVIEW)
    assert ARRAY_PREVIEW["id"] == "formula-lab-array-preview"
    assert ARRAY_PREVIEW["kind"] == "array-preview"
    assert ARRAY_PREVIEW["title"] == "Array result"
    assert ARRAY_PREVIEW["slots"]["inputs"]["preview"]["value_type"] == "array_preview"
    assert ARRAY_PREVIEW["bindings"]["preview"]["source"]["kind"] == "session.array_result"
    assert ARRAY_PREVIEW["slots"]["outputs"] == {}
    check_array_preview(ARRAY_PREVIEW)


def test_unknown_kind_is_refused():
    document = copy.deepcopy(FUNCTIONS)
    document["kind"] = "provenance-panel"
    with pytest.raises(jsonschema.ValidationError) as raised:
        VALIDATOR.validate(document)
    assert "provenance-panel" in raised.value.message or "kind" in list(raised.value.schema_path)


def test_additional_property_is_refused():
    document = copy.deepcopy(FUNCTIONS)
    document["engine"] = "python"
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_function_reference_requires_catalog_binding():
    document = copy.deepcopy(FUNCTIONS)
    document["bindings"]["functions"]["source"] = {
        "kind": "workbook.bindings.input",
        "name": "unit_price",
    }
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_incompatible_source_for_slot_type_is_refused():
    # A catalog_functions slot bound to a session observation is invalid even
    # before kind-specific if/then: the Functions then-branch also refuses it.
    document = copy.deepcopy(FUNCTIONS)
    document["bindings"]["functions"]["source"] = {"kind": "session.diagnostics"}
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_required_manifest_fields_are_enforced():
    for field in SCHEMA["required"]:
        _invalid(FUNCTIONS, field)


def test_unknown_slot_on_function_reference_is_refused():
    document = copy.deepcopy(FUNCTIONS)
    document["slots"]["inputs"]["extra"] = {"value_type": "text"}
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_workbook_versions_must_not_appear():
    for field in ("schema_version", "model_version"):
        for fixture in (FUNCTIONS, BOUND_FORM, ISSUES, ARRAY_PREVIEW, CHROME):
            document = copy.deepcopy(fixture)
            document[field] = 1
            with pytest.raises(jsonschema.ValidationError):
                VALIDATOR.validate(document)


def test_view_composition_manifest_validates():
    VALIDATOR.validate(CHROME)
    assert CHROME["id"] == "formula-lab-chrome"
    assert CHROME["kind"] == "view-composition"
    assert CHROME["title"] == "Formula Lab panels"
    assert CHROME["slots"] == {"inputs": {}, "outputs": {}}
    assert CHROME["bindings"] == {}
    assert [entry["panel"] for entry in CHROME["layout"]] == [
        "functions",
        "bindings",
        "issues",
        "array",
    ]
    check_view_composition(CHROME)


def test_view_composition_refuses_duplicate_panel():
    document = copy.deepcopy(CHROME)
    document["layout"].append({"module_id": "extra-functions", "panel": "functions"})
    VALIDATOR.validate(document)
    with pytest.raises(ViewModuleError) as raised:
        check_view_composition(document)
    assert raised.value.code == "duplicate_panel"


def test_non_composition_manifest_cannot_carry_layout():
    document = copy.deepcopy(FUNCTIONS)
    document["layout"] = [{"module_id": "formula-lab-functions", "panel": "functions"}]
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_array_preview_requires_session_array_binding():
    document = copy.deepcopy(ARRAY_PREVIEW)
    document["bindings"]["preview"]["source"] = {"kind": "catalog.functions"}
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_array_preview_cannot_add_extra_slots():
    document = copy.deepcopy(ARRAY_PREVIEW)
    document["slots"]["inputs"]["extra"] = {"value_type": "text"}
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_array_preview_kind_correspondence_refuses_optional_preview():
    document = copy.deepcopy(ARRAY_PREVIEW)
    document["slots"]["inputs"]["preview"]["required"] = False
    VALIDATOR.validate(document)
    with pytest.raises(ViewModuleError) as raised:
        check_array_preview(document)
    assert raised.value.code == "invalid_manifest"


def test_formula_issues_requires_diagnostics_binding():
    document = copy.deepcopy(ISSUES)
    document["bindings"]["diagnostics"]["source"] = {"kind": "catalog.functions"}
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_formula_issues_cannot_add_extra_slots():
    document = copy.deepcopy(ISSUES)
    document["slots"]["inputs"]["extra"] = {"value_type": "text"}
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)


def test_formula_issues_kind_correspondence_refuses_wrong_source():
    document = copy.deepcopy(ISSUES)
    # Schema if/then already pins session.diagnostics; correspondence repeats it.
    document["bindings"]["diagnostics"]["source"] = {"kind": "session.array_result"}
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)
    document = copy.deepcopy(ISSUES)
    document["slots"]["inputs"]["diagnostics"]["required"] = False
    VALIDATOR.validate(document)
    with pytest.raises(ViewModuleError) as raised:
        check_formula_issues(document)
    assert raised.value.code == "invalid_manifest"


def test_bound_form_fixture_validates():
    VALIDATOR.validate(BOUND_FORM)
    assert BOUND_FORM["kind"] == "bound-form"
    assert BOUND_FORM["id"] == "operating-scenario-bound-form"
    assert "schema_version" not in BOUND_FORM
    assert "model_version" not in BOUND_FORM
    assert BOUND_FORM["slots"]["inputs"]["unit_price"]["value_type"] == "workbook_binding"
    assert BOUND_FORM["bindings"]["unit_price"]["source"] == {
        "kind": "workbook.bindings.input",
        "name": "unit_price",
    }
    assert BOUND_FORM["bindings"]["revenue"]["source"] == {
        "kind": "workbook.bindings.output",
        "name": "revenue",
    }


def test_generator_matches_operating_scenario_fixture():
    generated = generate_bound_form(hydrate(WORKBOOK_PATH.read_bytes()))
    assert generated == BOUND_FORM
    VALIDATOR.validate(generated)


def test_generator_from_workbook_dict_matches_hydrated():
    assert generate_bound_form(WORKBOOK) == generate_bound_form(hydrate(WORKBOOK_PATH.read_bytes()))


def test_generator_names_only_declared_bindings():
    generated = generate_bound_form(WORKBOOK)
    declared_inputs, declared_outputs = declared_binding_names(WORKBOOK)
    assert set(generated["slots"]["inputs"]) == set(declared_inputs)
    assert set(generated["slots"]["outputs"]) == set(declared_outputs)
    assert set(generated["slots"]["inputs"]) | set(generated["slots"]["outputs"]) == set(
        generated["bindings"]
    )
    labels = {
        cell["value"]
        for sheet in WORKBOOK["sheets"]
        for cell in sheet["cells"].values()
        if cell.get("data_type") == "text"
    }
    assert "Unit price" in labels
    assert "Unit price" not in generated["slots"]["inputs"]
    assert "Unit price" not in generated["bindings"]
    check_manifest_bindings_declared(generated, WORKBOOK)
    check_manifest_bindings_declared(generated, hydrate(WORKBOOK_PATH.read_bytes()))


def test_undeclared_binding_name_is_refused():
    document = copy.deepcopy(BOUND_FORM)
    document["slots"]["inputs"]["ghost"] = {"value_type": "workbook_binding"}
    document["bindings"]["ghost"] = {
        "source": {"kind": "workbook.bindings.input", "name": "ghost"}
    }
    VALIDATOR.validate(document)
    with pytest.raises(ViewModuleError) as raised:
        check_manifest_bindings_declared(document, WORKBOOK)
    assert raised.value.code == "unknown_binding"
    assert raised.value.path == "bindings.ghost"


def test_generator_refuses_duplicate_input_and_output_name():
    document = {
        "bindings": {
            "inputs": {"shared": {"sheet": "S", "address": "A1"}},
            "outputs": {"shared": {"sheet": "S", "address": "B1"}},
        }
    }
    with pytest.raises(ViewModuleError) as raised:
        generate_bound_form(document)
    assert raised.value.code == "duplicate_slot"


@pytest.mark.parametrize("bad", [None, [], 1])
@pytest.mark.parametrize("side", ["inputs", "outputs"])
def test_generator_refuses_non_object_binding_maps(bad, side):
    document = {"bindings": {"inputs": {}, "outputs": {}}}
    document["bindings"][side] = bad
    with pytest.raises(ViewModuleError) as raised:
        generate_bound_form(document)
    assert raised.value.code == "invalid_manifest"
    assert raised.value.path == "bindings"
    assert raised.value.message == "inputs and outputs must be objects"


def test_generator_refuses_non_identifier_binding_name():
    document = {
        "bindings": {
            "inputs": {"unit-price": {"sheet": "S", "address": "A1"}},
            "outputs": {},
        }
    }
    with pytest.raises(ViewModuleError) as raised:
        generate_bound_form(document)
    assert raised.value.code == "invalid_manifest"


def test_empty_bindings_generate_an_empty_bound_form():
    generated = generate_bound_form({"metadata": {"name": "blank"}, "bindings": {"inputs": {}, "outputs": {}}})
    VALIDATOR.validate(generated)
    assert generated["id"] == "blank-bound-form"
    assert generated["slots"]["inputs"] == {}
    assert generated["slots"]["outputs"] == {}
    assert generated["bindings"] == {}


def test_bound_form_slot_must_be_workbook_binding():
    document = copy.deepcopy(BOUND_FORM)
    document["slots"]["inputs"]["functions"] = {"value_type": "catalog_functions"}
    with pytest.raises(jsonschema.ValidationError):
        VALIDATOR.validate(document)
    # Spec D3.6 / TS twin: refuse value_type before source correspondence.
    document = {
        "manifest_version": 1,
        "id": "bound-form-wrong-slot-type",
        "kind": "bound-form",
        "title": "Wrong slot type",
        "slots": {
            "inputs": {"functions": {"value_type": "catalog_functions"}},
            "outputs": {},
        },
        "bindings": {"functions": {"source": {"kind": "catalog.functions"}}},
    }
    with pytest.raises(ViewModuleError) as raised:
        check_bound_form(document)
    assert raised.value.code == "invalid_manifest"
    assert raised.value.path == "slots.inputs.functions"
    with pytest.raises(ViewModuleError) as raised:
        validate_ui_module_manifest(document)
    assert raised.value.code == "invalid_manifest"
    assert raised.value.path == "slots.inputs.functions"


def test_bound_form_cannot_bind_a_slot_to_the_catalog():
    document = copy.deepcopy(BOUND_FORM)
    document["bindings"]["unit_price"]["source"] = {"kind": "catalog.functions"}
    VALIDATOR.validate(document)
    with pytest.raises(ViewModuleError) as raised:
        check_bound_form(document)
    assert raised.value.code == "incompatible_binding"


def test_generated_bound_form_passes_kind_correspondence():
    generated = generate_bound_form(WORKBOOK)
    check_bound_form(generated)


def test_view_module_error_text_matches_notice_wording():
    error = ViewModuleError(
        "missing_context",
        "bindings",
        "bound-form needs context.workbook.bindings",
    )
    assert view_module_error_text(error) == (
        "missing_context: bound-form needs context.workbook.bindings"
    )
    assert not view_module_error_text(error).startswith("Error:")


def test_authoring_contract_doc_exists():
    path = ROOT / "web" / "univer-spike" / "VIEW_MODULES.md"
    text = path.read_text(encoding="utf-8")
    assert "Authoring checklist" in text
    assert "vm-group" in text
    assert "schema_version" in text
    assert "validate_ui_module_manifest" in text


def test_committed_fixtures_pass_shared_validator():
    for fixture in (FUNCTIONS, ISSUES, ARRAY_PREVIEW, CHROME, BOUND_FORM):
        validated = validate_ui_module_manifest(fixture)
        assert validated["id"] == fixture["id"]
        assert validated["kind"] == fixture["kind"]
    validate_ui_module_manifest(BOUND_FORM, workbook=WORKBOOK)
    validate_ui_module_manifest(
        CHROME,
        modules={
            "formula-lab-functions": FUNCTIONS,
            "bound-form": BOUND_FORM,
            "formula-lab-issues": ISSUES,
            "formula-lab-array-preview": ARRAY_PREVIEW,
        },
    )


@pytest.mark.parametrize(
    "case",
    REFUSALS["cases"],
    ids=[case["name"] for case in REFUSALS["cases"]],
)
def test_shared_manifest_refusals(case: dict):
    with pytest.raises(ViewModuleError) as raised:
        validate_ui_module_manifest(case["document"])
    assert raised.value.code == case["code"]
    if "path" in case:
        assert raised.value.path == case["path"]


def test_shared_validator_refuses_undeclared_binding_with_workbook():
    document = copy.deepcopy(BOUND_FORM)
    document["slots"]["inputs"]["ghost"] = {"value_type": "workbook_binding"}
    document["bindings"]["ghost"] = {
        "source": {"kind": "workbook.bindings.input", "name": "ghost"}
    }
    with pytest.raises(ViewModuleError) as raised:
        validate_ui_module_manifest(document, workbook=WORKBOOK)
    assert raised.value.code == "unknown_binding"
    assert raised.value.path == "bindings.ghost"


def test_shared_validator_refuses_unknown_composition_module():
    with pytest.raises(ViewModuleError) as raised:
        validate_ui_module_manifest(
            CHROME,
            modules={"formula-lab-functions": FUNCTIONS},
        )
    assert raised.value.code == "unknown_module"


def test_function_reference_kind_correspondence_refuses_optional_functions():
    document = copy.deepcopy(FUNCTIONS)
    document["slots"]["inputs"]["functions"]["required"] = False
    VALIDATOR.validate(document)
    with pytest.raises(ViewModuleError) as raised:
        check_function_reference(document)
    assert raised.value.code == "invalid_manifest"
    with pytest.raises(ViewModuleError):
        validate_ui_module_manifest(document)
