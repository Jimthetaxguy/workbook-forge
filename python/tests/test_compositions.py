"""Spec 12 composition extract / place — closed nine-function catalog.

Expected values are hand-derived (independent arithmetic). Engines are
checked for agreement with those expecteds, never used as the oracle.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from workbook_forge import compositions as C
from workbook_forge.convert import to_toolkit
from workbook_forge.model import content_fingerprint, hydrate
from workbook_forge.primitives import ErrorValue, Expression
from workbook_forge.python_engine import Session

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures"
CASES = FIXTURES / "composition-cases.jsonl"
OPERATING = FIXTURES / "operating-scenario.workbook.json"
SCHEMA = ROOT / "schemas" / "composition-extraction.v1.schema.json"


def _cases():
    for line in CASES.read_text(encoding="utf-8").splitlines():
        if line.strip():
            yield json.loads(line)


def _document(case: dict) -> tuple[dict, str]:
    if case.get("workbook"):
        raw = (FIXTURES / case["workbook"]).read_bytes()
        workbook = hydrate(raw)
        document, _ = to_toolkit(workbook, input_kinds=case.get("input_kinds") or {})
        return document, content_fingerprint(raw)
    return case["document"], content_fingerprint(
        json.dumps(case["document"], sort_keys=True).encode()
    )


def _blocker_keys(blockers: list[dict]) -> set[tuple]:
    return {(b["code"], b.get("cell"), b.get("detail")) for b in blockers}


@pytest.mark.parametrize("case", list(_cases()), ids=lambda c: c["name"])
def test_composition_fixture_case(case):
    document, fingerprint = _document(case)
    result = C.extract(
        document,
        case["output"],
        case.get("inputs") or {},
        case.get("form", "inline"),
        fingerprint=fingerprint,
    )
    expect = case["expect"]
    if "blockers" in expect:
        assert "blockers" in result, result
        got = _blocker_keys(result["blockers"])
        # parse_error detail text may vary; match on code+cell when detail omitted.
        for item in expect["blockers"]:
            if "detail" not in item:
                assert any(
                    b["code"] == item["code"] and b.get("cell") == item.get("cell")
                    for b in result["blockers"]
                ), result["blockers"]
            else:
                assert (item["code"], item.get("cell"), item.get("detail")) in got
        return

    assert "composition" in result, result
    if case.get("form") == "set":
        assert result["composition"]["form"] == "set"
        if expect.get("round_trip"):
            cells = {
                f"{sheet['name']}!{address}": cell
                for sheet in document["sheets"]
                for address, cell in sheet["cells"].items()
            }
            for name, envelope in result["composition"]["members"].items():
                output_cell = result["extraction"]["output"]["cell"]
                cell = output_cell
                for item in result["extraction"]["intermediates"]:
                    if item.get("name") == name:
                        cell = item["cell"]
                        break
                if name in (
                    result["extraction"]["output"].get("name"),
                    "revenue",
                    "profit",
                ):
                    cell = output_cell
                edits = C.place(envelope, {}, cell, extraction=result["extraction"])
                assert C.formulas_equal_under_n(
                    edits[0]["formula"], cells[cell]["formula"]
                )
        return

    expression = Expression.from_dict(result["composition"])
    if "nodes" in expect:
        assert C._count_nodes(expression._root) == expect["nodes"]
    if "value" in expect:
        assert expression.evaluate(expect["eval"]) == float(expect["value"])
    if "error" in expect:
        value = expression.evaluate(expect.get("eval") or {})
        assert isinstance(value, ErrorValue)
        assert value.code == expect["error"]
    if "place_under_n" in expect:
        edits = C.place(
            result["composition"], {}, case["output"], extraction=result["extraction"]
        )
        assert C.formulas_equal_under_n(edits[0]["formula"], expect["place_under_n"])
    if "place" in expect:
        place = expect["place"]
        edits = C.place(
            result["composition"],
            place["bindings"],
            place["result"],
            extraction=result["extraction"],
        )
        assert len(edits) == len(place["formulas_under_n"])
        for edit, formula in zip(edits, place["formulas_under_n"]):
            assert C.formulas_equal_under_n(edit["formula"], formula)


def test_extract_uses_an_input_bounded_single_output_closure():
    """F4 / J1 / J2 must not appear as blockers when extracting revenue."""
    raw = OPERATING.read_bytes()
    document, _ = to_toolkit(
        hydrate(raw),
        input_kinds={
            "unit_price": "number",
            "unit_cost": "number",
            "fixed_cost": "number",
        },
    )
    result = C.extract(
        document,
        "Forecast!F2",
        {
            "q1": "Forecast!B2",
            "q2": "Forecast!B3",
            "q3": "Forecast!B4",
            "unit_price": "Assumptions!B1",
        },
        "inline",
        fingerprint=content_fingerprint(raw),
    )
    assert "composition" in result
    assert "blockers" not in result


def test_extract_refuses_reference_outside_chosen_inputs_naming_cells():
    raw = OPERATING.read_bytes()
    document, _ = to_toolkit(
        hydrate(raw), input_kinds={"unit_price": "number"}
    )
    # C2 references B2 and Assumptions!$B$1; omit unit_price.
    result = C.extract(
        document,
        "Forecast!C2",
        {"quantity": "Forecast!B2"},
        "inline",
        fingerprint=content_fingerprint(raw),
    )
    assert "blockers" in result
    assert any(
        b.get("cell") == "Assumptions!B1" and b.get("detail") == "unbound_reference"
        for b in result["blockers"]
    )


def test_extract_allows_comparison_on_number_kind_inputs():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 2.0},
                    "B1": {"value": 1.0},
                    "C1": {"value": None, "formula": "=IF(A1>B1,A1-B1,0)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {
            "left": {
                "sheet": "S",
                "address": "A1",
                "kind": "number",
                "required": True,
            },
            "right": {
                "sheet": "S",
                "address": "B1",
                "kind": "number",
                "required": True,
            },
        },
        "outputs": {},
    }
    result = C.extract(
        document,
        "S!C1",
        {"left": "S!A1", "right": "S!B1"},
        "inline",
    )
    assert "composition" in result, result
    expression = Expression.from_dict(result["composition"])
    assert expression.evaluate({"left": 2.0, "right": 1.0}) == 1.0


def test_extract_refuses_comparison_on_non_numeric_operands():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": "x"},
                    "B1": {"value": "y"},
                    "C1": {"value": None, "formula": '=IF(A1>B1,"a","b")'},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(
        document,
        "S!C1",
        {"left": "S!A1", "right": "S!B1"},
        "inline",
    )
    assert "blockers" in result
    assert any(b.get("detail") == "profile_difference" for b in result["blockers"])


def test_place_folds_recorded_unary_rewrite_back():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 3.0},
                    "B1": {"value": None, "formula": "=-A1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {
            "x": {"sheet": "S", "address": "A1", "kind": "number", "required": True}
        },
        "outputs": {},
    }
    result = C.extract(document, "S!B1", {"x": "S!A1"}, "inline")
    assert "composition" in result, result
    assert result["extraction"]["rewrites"]
    edits = C.place(
        result["composition"], {"x": "A1"}, "S!B1", extraction=result["extraction"]
    )
    assert C.formulas_equal_under_n(edits[0]["formula"], "=-A1")


def test_round_trip_into_same_cells_equals_original_under_normalisation():
    raw = OPERATING.read_bytes()
    document, _ = to_toolkit(
        hydrate(raw),
        input_kinds={
            "unit_price": "number",
            "unit_cost": "number",
            "fixed_cost": "number",
        },
    )
    inputs = {
        "q1": "Forecast!B2",
        "q2": "Forecast!B3",
        "q3": "Forecast!B4",
        "unit_price": "Assumptions!B1",
        "unit_cost": "Assumptions!B2",
        "fixed_cost": "Assumptions!B3",
    }
    result = C.extract(
        document,
        "Forecast!F3",
        inputs,
        "set",
        fingerprint=content_fingerprint(raw),
    )
    cells = {
        f"{sheet['name']}!{address}": cell
        for sheet in document["sheets"]
        for address, cell in sheet["cells"].items()
    }
    for name, envelope in result["composition"]["members"].items():
        cell = result["extraction"]["output"]["cell"]
        for item in result["extraction"]["intermediates"]:
            if item.get("name") == name:
                cell = item["cell"]
                break
        if name == "profit":
            cell = result["extraction"]["output"]["cell"]
        edits = C.place(envelope, {}, cell, extraction=result["extraction"])
        assert C.formulas_equal_under_n(edits[0]["formula"], cells[cell]["formula"])


def test_composition_eval_matches_grid_calc_for_revenue():
    """I2: composition with bound values equals grid calculated output."""
    raw = OPERATING.read_bytes()
    document, _ = to_toolkit(
        hydrate(raw),
        input_kinds={
            "unit_price": "number",
            "unit_cost": "number",
            "fixed_cost": "number",
        },
    )
    result = C.extract(
        document,
        "revenue",
        {
            "q1": "Forecast!B2",
            "q2": "Forecast!B3",
            "q3": "Forecast!B4",
            "unit_price": "Assumptions!B1",
        },
        "inline",
        fingerprint=content_fingerprint(raw),
    )
    expression = Expression.from_dict(result["composition"])
    # Hand-derived: 100·20 + 120·20 + 150·20 = 7400
    assert expression.evaluate(
        {"q1": 100.0, "q2": 120.0, "q3": 150.0, "unit_price": 20.0}
    ) == 7400.0
    report = json.loads(Session(json.dumps(document)).calculate())
    assert report["outputs"]["revenue"] == 7400.0


def test_extraction_schema_file_exists_and_mentions_record_fields():
    import jsonschema

    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    assert schema["properties"]["schema_version"]["const"] == 1
    for key in ("source", "output", "inputs", "rewrites", "range_flattened"):
        assert key in schema["properties"]
    occ_props = schema["$defs"]["occurrence"]["properties"]
    assert "start_address" in occ_props and "end_address" in occ_props
    # Matched reversed-range extract must validate against the companion schema.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 2},
                    "A2": {"value": 3},
                    "B1": {"value": None, "formula": "=SUM(A$2:A1)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!B1", {"vals": "S!A1:A2"}, "inline")
    assert "extraction" in result, result
    jsonschema.Draft202012Validator(schema).validate(result["extraction"])


def test_extract_refuses_workbook_input_name_collision():
    from workbook_forge.python_engine import ToolkitError

    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 2.0},
                    "A2": {"value": 3.0},
                    "B1": {"value": None, "formula": "=A1+A2"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {
            "x": {"sheet": "S", "address": "A1", "kind": "number", "required": True}
        },
        "outputs": {},
    }
    with pytest.raises(ToolkitError) as raised:
        C.extract(document, "S!B1", {"a": "S!A1", "x": "S!A2"}, "inline")
    assert raised.value.code == "invalid_input"
    assert "collides" in str(raised.value)


def test_place_set_member_preserves_cross_sheet_intermediate_and_occurrence_anchors():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1.0},
                    "B1": {"value": None, "formula": "=$A$1+1"},
                },
                "column_widths": {},
            },
            {
                "id": "s2",
                "name": "T",
                "cells": {"C1": {"value": None, "formula": "=S!B1+1"}},
                "column_widths": {},
            },
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "T!C1", {"a": "S!A1"}, "set")
    assert "composition" in result, result
    for name, envelope in result["composition"]["members"].items():
        cell = result["extraction"]["output"]["cell"]
        for item in result["extraction"]["intermediates"]:
            if item.get("name") == name:
                cell = item["cell"]
                break
        edits = C.place(envelope, {}, cell, extraction=result["extraction"])
        if cell == "T!C1":
            assert "S" in edits[0]["formula"] and "B1" in edits[0]["formula"]
        if cell == "S!B1":
            assert C.formulas_equal_under_n(edits[0]["formula"], "=$A$1+1")


def test_place_honors_explicit_bindings_before_folding_flattened_ranges():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1.0},
                    "A2": {"value": 2.0},
                    "B1": {"value": None, "formula": "=A1*1"},
                    "B2": {"value": None, "formula": "=A2*1"},
                    "C1": {"value": None, "formula": "=SUM(B1:B2)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(
        document, "S!C1", {"a1": "S!A1", "a2": "S!A2"}, "set"
    )
    assert "composition" in result, result
    inter = {
        item["cell"]: item["name"]
        for item in result["extraction"]["intermediates"]
        if "name" in item
    }
    envelope = result["composition"]["members"]["c1"]
    edits = C.place(
        envelope,
        {inter["S!B1"]: "S!D1", inter["S!B2"]: "S!D2"},
        "S!E1",
        extraction=result["extraction"],
    )
    formula = edits[0]["formula"].upper().replace("$", "")
    assert "D1" in formula and "D2" in formula
    assert "B1:B2" not in formula


def test_place_refuses_unbound_input_shape_mismatch_3d_and_array_literals():
    """Spec D3: illegal bindings are invalid_input before any formula text."""
    from workbook_forge.python_engine import ToolkitError

    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 2.0},
                    "A2": {"value": 3.0},
                    "B1": {"value": None, "formula": "=A1*2"},
                    "C1": {"value": None, "formula": "=SUM(A1:A2)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    scalar = C.extract(document, "S!B1", {"x": "S!A1"}, "inline")
    assert "composition" in scalar, scalar
    ranged = C.extract(document, "S!C1", {"vals": "S!A1:A2"}, "inline")
    assert "composition" in ranged, ranged
    assert "vals" in ranged["extraction"]["inputs"]
    assert "range" in ranged["extraction"]["inputs"]["vals"]

    def refuse(comp, bindings, result="S!Z1", extraction=None):
        with pytest.raises(ToolkitError) as raised:
            C.place(comp, bindings, result, extraction=extraction)
        assert raised.value.code == "invalid_input"
        return str(raised.value)

    # Unbound input (no extraction to auto-fill from the record).
    message = refuse(scalar["composition"], {})
    assert "unbound" in message

    # Whole-column / whole-row: ToolkitError, never bare ValueError.
    for binding in ("A:A", "1:1", "$A:$A", "$1:$1"):
        message = refuse(scalar["composition"], {"x": binding})
        assert "whole-" in message or "not allowed" in message

    # 3D and external — with and without extraction (no silent local coerce).
    for binding in ("S:T!A1", "[Book.xlsx]S!A1"):
        refuse(scalar["composition"], {"x": binding})
        refuse(
            scalar["composition"],
            {"x": binding},
            extraction=scalar["extraction"],
        )

    # Array literal.
    refuse(scalar["composition"], {"x": "{1,2}"})

    # Shape mismatch: scalar↔range (with and without extraction).
    message = refuse(scalar["composition"], {"x": "S!A1:A2"})
    assert "shape mismatch" in message
    message = refuse(
        scalar["composition"],
        {"x": "S!A1:A2"},
        extraction=scalar["extraction"],
    )
    assert "shape mismatch" in message
    message = refuse(
        ranged["composition"],
        {"vals": "S!A1"},
        extraction=ranged["extraction"],
    )
    assert "shape mismatch" in message

    # Legal bindings still place.
    edits = C.place(
        scalar["composition"],
        {"x": "S!A1"},
        "S!Z1",
        extraction=scalar["extraction"],
    )
    assert edits[0]["formula"].startswith("=")
    edits = C.place(
        ranged["composition"],
        {"vals": "S!A1:A2"},
        "S!Z1",
        extraction=ranged["extraction"],
    )
    assert "A1:A2" in edits[0]["formula"].upper().replace("$", "")


def test_place_preserves_explicit_cross_sheet_destination():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1.0},
                    "B1": {"value": None, "formula": "=A1+1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!B1", {"x": "S!A1"}, "inline")
    assert "composition" in result, result
    edits = C.place(
        result["composition"],
        {"x": "T!$C$3"},
        "S!B1",
        extraction=result["extraction"],
    )
    formula = edits[0]["formula"].upper()
    assert "T" in formula and "C3" in formula.replace("$", "")
    assert "$C$3" in formula


def test_extract_refuses_oversized_range_before_materializing_cells():
    from workbook_forge.python_engine import ToolkitError

    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {"A1": {"value": None, "formula": "=SUM(A1:A1)"}},
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    with pytest.raises(ToolkitError) as raised:
        C.extract(document, "S!A1", {"vals": "S!A1:XFD1048576"}, "inline")
    assert raised.value.code == "resource_limit"


def test_extract_refuses_scalar_reference_into_range_shaped_input():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1.0},
                    "A2": {"value": 2.0},
                    "B1": {"value": None, "formula": "=A1+1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!B1", {"vals": "S!A1:A2"}, "inline")
    assert "blockers" in result, result
    assert any(
        b.get("detail") == "scalar_into_range_input" or b.get("code") == "invalid_input"
        for b in result["blockers"]
    )


def test_place_fold_retains_cross_sheet_range_qualification():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1.0},
                    "A2": {"value": 2.0},
                    "B1": {"value": None, "formula": "=A1*1"},
                    "B2": {"value": None, "formula": "=A2*1"},
                },
                "column_widths": {},
            },
            {
                "id": "s2",
                "name": "T",
                "cells": {"C1": {"value": None, "formula": "=SUM(S!$B$1:$B$2)"}},
                "column_widths": {},
            },
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(
        document, "T!C1", {"a1": "S!A1", "a2": "S!A2"}, "set"
    )
    assert "composition" in result, result
    envelope = result["composition"]["members"]["c1"]
    edits = C.place(envelope, {}, "T!C1", extraction=result["extraction"])
    formula = edits[0]["formula"].upper()
    assert "S" in formula and "B1" in formula.replace("$", "") and "B2" in formula.replace("$", "")
    assert "SUM(B1:B2)" not in formula.replace("$", "")


def test_extract_set_reserves_output_name_before_intermediate_names():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1.0},
                    "B1": {"value": None, "formula": "=A1+1"},
                    "C1": {"value": None, "formula": "=B1+1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {"b1": {"sheet": "S", "address": "C1"}},
    }
    result = C.extract(document, "S!C1", {"x": "S!A1"}, "set")
    assert "composition" in result, result
    members = result["composition"]["members"]
    assert "b1" in members
    assert len(members) == 2
    assert any(name != "b1" for name in members)


def test_place_preserves_anchors_for_scalar_inputs_flattened_from_ranges():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1.0},
                    "A2": {"value": 2.0},
                    "B1": {"value": None, "formula": "=SUM($A$1:$A$2)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(
        document, "S!B1", {"x": "S!A1", "y": "S!A2"}, "set"
    )
    assert "composition" in result, result
    envelope = result["composition"]["members"]["b1"]
    edits = C.place(envelope, {}, "S!B1:B2", extraction=result["extraction"])
    first = edits[0]["formula"].upper()
    second = edits[1]["formula"].upper()
    assert "$A$1" in first and "$A$2" in first
    assert "$A$1" in second and "$A$2" in second
    assert "A3" not in second.replace("$", "")


def test_place_inline_keeps_all_occurrence_contexts():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1.0},
                    "B1": {"value": None, "formula": "=$A$1+1"},
                    "C1": {"value": None, "formula": "=B1+A1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!C1", {"a": "S!A1"}, "inline")
    assert "composition" in result, result
    edits = C.place(
        result["composition"], {}, "S!C1", extraction=result["extraction"]
    )
    formula = edits[0]["formula"].upper()
    assert "$A$1" in formula
    edits = C.place(
        result["composition"], {}, "S!C1:C2", extraction=result["extraction"]
    )
    assert "$A$1" in edits[0]["formula"].upper()
    assert "$A$1" in edits[1]["formula"].upper()


def test_extract_refuses_inlined_bool_under_sum_profile_difference():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "B1": {"value": None, "formula": "=TRUE"},
                    "C1": {"value": None, "formula": "=SUM(B1)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!C1", {}, "inline")
    assert "blockers" in result, result
    assert any(
        b.get("detail") == "profile_difference" for b in result["blockers"]
    )
    document2 = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "B1": {"value": None, "formula": "=TRUE"},
                    "B2": {"value": None, "formula": "=TRUE"},
                    "C1": {"value": None, "formula": "=SUM(B1:B2)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    ranged = C.extract(document2, "S!C1", {}, "inline")
    assert "blockers" in ranged, ranged
    assert any(
        b.get("detail") == "profile_difference" for b in ranged["blockers"]
    )


def test_extract_refuses_dependency_cycle_without_stack_overflow():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": None, "formula": "=B1+1"},
                    "B1": {"value": None, "formula": "=A1+1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!A1", {}, "inline")
    assert "blockers" in result, result
    assert any(
        b.get("detail") == "dependency_cycle" for b in result["blockers"]
    ), result["blockers"]


def test_place_replays_occurrence_metadata_on_inlined_tree_reuse():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "B1": {"value": None, "formula": "=$A$1+A1"},
                    "C1": {"value": None, "formula": "=B1+B1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(
        document, "S!C1", {"x": "S!A1"}, "inline"
    )
    assert "composition" in result, result
    edits = C.place(
        result["composition"], {}, "S!C1", extraction=result["extraction"]
    )
    formula = edits[0]["formula"]
    # Second B1 expansion must keep $A$1, not degrade to A1+A1.
    assert formula.count("$A$1") == 2, formula


def test_place_replays_flattened_range_on_inlined_tree_reuse():
    # Independent: A1=1, A2=3 → each SUM(A2:A$2)=3; C2 = 3+3 = 6.
    # Without flatten replay the second SUM stays loose cells → 3+3+3 = 9.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 3},
                    "B1": {"value": None, "formula": "=SUM(A1:A$2)"},
                    "C1": {"value": None, "formula": "=B1+B1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(
        document, "S!C1", {"x": "S!A1", "y": "S!A2"}, "inline"
    )
    assert "composition" in result, result
    assert len(result["extraction"]["range_flattened"]) == 2, result["extraction"]
    edits = C.place(
        result["composition"],
        {},
        "S!C1:C2",
        extraction=result["extraction"],
    )
    assert len(edits) == 2, edits
    second = edits[1]["formula"].upper().replace(" ", "")
    assert second.count("A2:A$2") == 2, second
    assert second.count(",") == 0, second


def test_place_prefers_caller_anchors_on_same_orient_range_input():
    # Same-orient: caller binding $ must survive (not stripped by orientation).
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 2},
                    "B1": {"value": None, "formula": "=SUM(A1:A2)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!B1", {"vals": "S!A1:A2"}, "inline")
    assert "composition" in result, result
    edits = C.place(
        result["composition"],
        {"vals": "S!A$1:A$2"},
        "S!B1",
        extraction=result["extraction"],
    )
    formula = edits[0]["formula"].upper().replace(" ", "")
    assert "A$1:A$2" in formula, formula


def test_place_preserves_set_form_intermediate_occurrence_anchors():
    # Set-form member refs another formula cell: $B$1 vs B1 must survive place.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "B1": {"value": None, "formula": "=A1+1"},
                    "C1": {"value": None, "formula": "=$B$1+B1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!C1", {"a": "S!A1"}, "set")
    assert "composition" in result, result
    ext = result["extraction"]
    b1 = next(i for i in ext["intermediates"] if i["cell"] == "S!B1")
    assert len(b1.get("occurrences") or []) == 2, b1
    envelope = None
    for name, member in result["composition"]["members"].items():
        cell = ext["output"]["cell"]
        for item in ext["intermediates"]:
            if item.get("name") == name:
                cell = item["cell"]
                break
        if cell == "S!C1":
            envelope = member
            break
    assert envelope is not None
    edits = C.place(envelope, {}, "S!C1:C2", extraction=ext)
    assert len(edits) == 2, edits
    first = edits[0]["formula"].upper().replace(" ", "")
    second = edits[1]["formula"].upper().replace(" ", "")
    assert first == "=($B$1+B1)", first
    assert second == "=($B$1+B2)", second


def test_place_records_flattened_set_form_intermediate_occurrences():
    # Flattened SUM(B1:B2) must record intermediate occs so fold_consume does
    # not steal anchors from later explicit $B$1+B1 refs.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 2},
                    "B1": {"value": None, "formula": "=A1+1"},
                    "B2": {"value": None, "formula": "=A2+1"},
                    "D1": {"value": None, "formula": "=SUM(B1:B2)+$B$1+B1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!D1", {"a1": "S!A1", "a2": "S!A2"}, "set")
    assert "composition" in result, result
    ext = result["extraction"]
    b1 = next(i for i in ext["intermediates"] if i["cell"] == "S!B1")
    assert len(b1.get("occurrences") or []) == 3, b1
    envelope = None
    for name, member in result["composition"]["members"].items():
        cell = ext["output"]["cell"]
        for item in ext["intermediates"]:
            if item.get("name") == name:
                cell = item["cell"]
                break
        if cell == "S!D1":
            envelope = member
            break
    assert envelope is not None
    edits = C.place(envelope, {}, "S!D1:D2", extraction=ext)
    assert len(edits) == 2, edits
    first = edits[0]["formula"].upper().replace(" ", "")
    second = edits[1]["formula"].upper().replace(" ", "")
    assert "$B$1" in first and first.endswith("+B1)"), first
    assert "$B$1" in second and second.endswith("+B2)"), second


def test_place_scopes_set_form_occurrences_to_source_member_on_relocate():
    # Relocating member b1 must keep $A$1; must not borrow C1's relative A1 occ.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "B1": {"value": None, "formula": "=$A$1+1"},
                    "C1": {"value": None, "formula": "=A1+B1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!C1", {"a": "S!A1"}, "set")
    assert "composition" in result, result
    ext = result["extraction"]
    envelope = None
    for name, member in result["composition"]["members"].items():
        cell = ext["output"]["cell"]
        for item in ext["intermediates"]:
            if item.get("name") == name:
                cell = item["cell"]
                break
        if cell == "S!B1":
            envelope = member
            break
    assert envelope is not None
    assert envelope.get("source_cell") == "S!B1", envelope
    edits = C.place(envelope, {}, "S!D1:D2", extraction=ext)
    assert len(edits) == 2, edits
    first = edits[0]["formula"].upper().replace(" ", "")
    second = edits[1]["formula"].upper().replace(" ", "")
    assert first == "=($A$1+1.0)", first
    assert second == "=($A$1+1.0)", second
    for item in ext["intermediates"]:
        item.pop("member_expression")
    assert C.place(envelope, {}, "S!D1:D2", extraction=ext) == edits


def test_place_preflight_deep_source_cell_without_envelope_rebuild():
    # Codex P2: _composition_root must not rebuild before Expression.from_dict.
    node: dict = {"kind": "literal", "value": -1}
    for _ in range(64):
        node = {"kind": "call", "function": "ABS", "arguments": [node]}
    composition = {
        "schema_version": 1,
        "expression": node,
        "source_cell": "S!B1",
    }
    with pytest.raises(Exception) as raised:
        C.place(composition, {}, "S!D1")
    assert getattr(raised.value, "code", None) == "resource_limit"


def test_set_member_with_source_cell_loads_as_expression():
    # Codex P2: source_cell must not break Expression.from_dict on set members.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "B1": {"value": None, "formula": "=A1+1"},
                    "C1": {"value": None, "formula": "=B1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!C1", {"a": "S!A1"}, "set")
    assert "composition" in result, result
    member = result["composition"]["members"]["b1"]
    assert member.get("source_cell") == "S!B1", member
    expression = Expression.from_dict(member)
    assert expression.evaluate({"a": 1}) == 2.0
    # Unknown extras still refuse.
    with pytest.raises(Exception):
        Expression.from_dict({**member, "extra": True})


def test_place_disambiguates_same_shape_set_members_by_source_cell():
    # B1=$A$1+1 and B2=A1+2 share input-ref counts; place b2 must keep relative A1.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "B1": {"value": None, "formula": "=$A$1+1"},
                    "B2": {"value": None, "formula": "=A1+2"},
                    "C1": {"value": None, "formula": "=B1+B2"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!C1", {"a": "S!A1"}, "set")
    assert "composition" in result, result
    ext = result["extraction"]
    envelope = result["composition"]["members"]["b2"]
    assert envelope.get("source_cell") == "S!B2", envelope
    edits = C.place(envelope, {}, "S!D1:D2", extraction=ext)
    assert len(edits) == 2, edits
    first = edits[0]["formula"].upper().replace(" ", "")
    second = edits[1]["formula"].upper().replace(" ", "")
    assert first == "=(A1+2.0)", first
    assert second == "=(A2+2.0)", second
    # Identical lowered trees ($A$1+1 vs A1+1) still resolve via source_cell.
    same = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "B1": {"value": None, "formula": "=$A$1+1"},
                    "B2": {"value": None, "formula": "=A1+1"},
                    "C1": {"value": None, "formula": "=B1+B2"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result2 = C.extract(same, "S!C1", {"a": "S!A1"}, "set")
    assert "composition" in result2, result2
    ext2 = result2["extraction"]
    b2 = result2["composition"]["members"]["b2"]
    edits2 = C.place(b2, {}, "S!D1:D2", extraction=ext2)
    assert edits2[0]["formula"].upper().replace(" ", "") == "=(A1+1.0)"
    assert edits2[1]["formula"].upper().replace(" ", "") == "=(A2+1.0)"


def test_place_scopes_flattened_range_restore_to_source_set_member():
    # Placing b2 must restore B2's relative SUM, not B1's absolute $A$1:$A$2.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 2},
                    "B1": {"value": None, "formula": "=SUM($A$1:$A$2)"},
                    "B2": {"value": None, "formula": "=SUM(A1:A2)+A1"},
                    "C1": {"value": None, "formula": "=B1+B2"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!C1", {"a1": "S!A1", "a2": "S!A2"}, "set")
    assert "composition" in result, result
    ext = result["extraction"]
    envelope = result["composition"]["members"]["b2"]
    assert envelope.get("source_cell") == "S!B2", envelope
    edits = C.place(envelope, {}, "S!D1:D2", extraction=ext)
    assert len(edits) == 2, edits
    first = edits[0]["formula"].upper().replace(" ", "")
    second = edits[1]["formula"].upper().replace(" ", "")
    assert "SUM(A1:A2)" in first and "+A1" in first, first
    assert "$A$1:$A$2" not in first and "$A$1:$A$2" not in second, (first, second)
    assert "SUM(A2:A3)" in second and second.endswith("+A2)"), second


def test_place_preserves_reversed_range_input_endpoints():
    # Independent: A1=2, A2=3, A3=7. B1=SUM(A$2:A1)=5; copy to B2 →
    # SUM(A$2:A2)=3. Wrong orientation SUM(A$1:A3)=12.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 2},
                    "A2": {"value": 3},
                    "A3": {"value": 7},
                    "B1": {"value": None, "formula": "=SUM(A$2:A1)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!B1", {"vals": "S!A1:A2"}, "inline")
    assert "composition" in result, result
    edits = C.place(
        result["composition"],
        {},
        "S!B1:B2",
        extraction=result["extraction"],
    )
    assert len(edits) == 2, edits
    first = edits[0]["formula"].upper().replace(" ", "")
    second = edits[1]["formula"].upper().replace(" ", "")
    assert "A$2:A1" in first, first
    assert "A$2:A2" in second, second


def test_place_matches_flattened_ranges_by_occurrence():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 2},
                    "B1": {
                        "value": None,
                        "formula": "=SUM($A$1:$A$2)+SUM(A1:A2)",
                    },
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(
        document,
        "S!B1",
        {"x": "S!A1", "y": "S!A2"},
        "inline",
    )
    assert "composition" in result, result
    edits = C.place(
        result["composition"], {}, "S!B1", extraction=result["extraction"]
    )
    formula = edits[0]["formula"].upper()
    assert "SUM($A$1:$A$2)" in formula, formula
    assert "SUM(A1:A2)" in formula, formula
    assert formula.count("SUM($A$1:$A$2)") == 1, formula


def test_place_fold_advances_occurrence_cursors_for_trailing_ref():
    # Folding SUM($A$1:$A$2) must consume those occurrence anchors so a later
    # +A1 stays relative, not inheriting $A$1 from the flattened range.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 2},
                    "B1": {
                        "value": None,
                        "formula": "=SUM($A$1:$A$2)+A1",
                    },
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(
        document, "S!B1", {"x": "S!A1", "y": "S!A2"}, "set"
    )
    assert "composition" in result, result
    envelope = result["composition"]["members"]["b1"]
    edits = C.place(envelope, {}, "S!B1", extraction=result["extraction"])
    formula = edits[0]["formula"].upper()
    # Parentheses around the binary are a render detail; the bug was emitting
    # +$A$1 after fold instead of the relative trailing +A1.
    assert "SUM($A$1:$A$2)" in formula, formula
    assert formula.endswith("+A1)"), formula
    assert formula.count("$A$1") == 1, formula


def test_place_fold_consumes_occurrences_in_substitution_order():
    # A leading A1 before a folded SUM must keep its relative occurrence; the
    # fold must not advance cursors until substitution reaches the fold site.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 2},
                    "B1": {
                        "value": None,
                        "formula": "=A1+SUM($A$1:$A$2)",
                    },
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(
        document, "S!B1", {"x": "S!A1", "y": "S!A2"}, "set"
    )
    assert "composition" in result, result
    envelope = result["composition"]["members"]["b1"]
    edits = C.place(envelope, {}, "S!B1", extraction=result["extraction"])
    formula = edits[0]["formula"].upper()
    assert "SUM($A$1:$A$2)" in formula, formula
    assert formula.startswith("=(A1+") or formula.startswith("=A1+"), formula
    assert not formula.startswith("=($A$1+") and not formula.startswith("=$A$1+"), formula
    assert formula.count("$A$1") == 1, formula


def test_extract_preserves_range_input_when_workbook_names_overlap_cells():
    # Workbook inputs bound to A1 and A2 must not rename cells out of a chosen
    # multi-cell range parameter (KeyError on the second cell).
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 2},
                    "B1": {"value": None, "formula": "=SUM(A1:A2)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {
            "one": {"sheet": "S", "address": "A1", "kind": "number"},
            "two": {"sheet": "S", "address": "A2", "kind": "number"},
        },
        "outputs": {},
    }
    result = C.extract(document, "S!B1", {"values": "S!A1:A2"}, "inline")
    assert "composition" in result, result
    assert "blockers" not in result, result
    assert "values" in result["extraction"]["inputs"], result
    assert result["composition"]["expression"]["arguments"][0]["name"] == "values"


def test_extract_matches_range_input_with_case_insensitive_sheet():
    # Sheet name casing in a rectangular input must not miss the range key
    # (caller "s!A1:A2" vs workbook sheet "S").
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 2},
                    "B1": {"value": None, "formula": "=SUM(A1:A2)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    mismatched = C.extract(document, "S!B1", {"vals": "s!A1:A2"}, "inline")
    assert "composition" in mismatched, mismatched
    assert "blockers" not in mismatched, mismatched
    assert mismatched["composition"]["expression"]["arguments"][0]["name"] == "vals"
    assert mismatched["extraction"]["inputs"]["vals"]["range"] == "S!A1:A2"
    matched = C.extract(document, "S!B1", {"vals": "S!A1:A2"}, "inline")
    assert "composition" in matched, matched
    assert matched["extraction"]["inputs"]["vals"]["range"] == "S!A1:A2"


def test_extract_refuses_boolean_comparison_in_direct_sum_arg():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": None, "formula": "=SUM(1>0)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!A1", {}, "inline")
    assert "blockers" in result, result
    assert any(
        b.get("detail") == "profile_difference" for b in result["blockers"]
    ), result["blockers"]


def test_place_refuses_authored_profile_difference():
    from workbook_forge.primitives import Expression
    from workbook_forge.python_engine import ToolkitError

    # Text vs number comparison: composition #VALUE!, worksheet FALSE.
    comp = Expression.binary(
        "<", Expression.literal("2"), Expression.literal(3)
    ).to_dict()
    with pytest.raises(ToolkitError) as raised:
        C.place(comp, {}, "S!Z1")
    assert raised.value.code == "unsupported_operation"
    assert "profile_difference" in str(raised.value)

    # SUM(TRUE): composition 0, worksheet 1.
    sum_true = Expression.call("SUM", Expression.literal(True)).to_dict()
    with pytest.raises(ToolkitError) as raised:
        C.place(sum_true, {}, "S!Z1")
    assert "profile_difference" in str(raised.value)


def test_place_refuses_blank_literal():
    """Blank evaluates as Blank; worksheet `=\"\"` is empty text — refuse."""
    from workbook_forge.python_engine import ToolkitError

    # Independent: Excel empty cell is blank; formula ="" is text "".
    blank = Expression.literal(None).to_dict()
    assert Expression.from_dict(blank).evaluate({}) is None
    with pytest.raises(ToolkitError) as raised:
        C.place(blank, {}, "S!Z1")
    assert raised.value.code == "unsupported_operation"
    assert "blank_literal" in str(raised.value)
    # Nested blank under a call is the same refuse.
    nested = Expression.call("IF", Expression.literal(1), Expression.literal(None), Expression.literal(0)).to_dict()
    with pytest.raises(ToolkitError) as raised:
        C.place(nested, {}, "S!Z1")
    assert "blank_literal" in str(raised.value)


def test_extract_accepts_quoted_worksheet_output():
    """Quoted sheet names and sheets containing '!' must resolve for extract."""
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "Sales Data",
                "cells": {
                    "A1": {"value": 2},
                    "B1": {"value": None, "formula": "=A1*3"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    # Independent arithmetic: 2*3 = 6.
    result = C.extract(
        document, "'Sales Data'!B1", {"x": "'Sales Data'!A1"}, "inline"
    )
    assert "composition" in result, result
    assert Expression.from_dict(result["composition"]).evaluate({"x": 2}) == 6.0

    bang = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "Odd!Name",
                "cells": {
                    "A1": {"value": 4},
                    "B1": {"value": None, "formula": "=A1+1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    # Independent arithmetic: 4+1 = 5; sheet name contains '!'.
    bang_result = C.extract(
        bang, "'Odd!Name'!B1", {"x": "'Odd!Name'!A1"}, "inline"
    )
    assert "composition" in bang_result, bang_result
    assert Expression.from_dict(bang_result["composition"]).evaluate({"x": 4}) == 5.0


def test_extract_refuses_array_producing_intermediate_on_scalar_inline():
    """Scalar SUM(B1) must not inline B1=A1:A2*2 into SUM(range*2).

    Independent: worksheet calculation refuses C1 with unsupported_array_reference
    (spill projection unsupported). Composition must not silently succeed.
    """
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 2},
                    "B1": {"value": None, "formula": "=A1:A2*2"},
                    "C1": {"value": None, "formula": "=SUM(B1)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!C1", {"vals": "S!A1:A2"}, "inline")
    assert "blockers" in result, result
    assert any(
        b.get("detail") == "array_producing_intermediate" for b in result["blockers"]
    ), result["blockers"]


def test_extract_allows_scalar_sum_of_range_then_arithmetic():
    """SUM(range) is scalar; inlining B1=SUM(A1:A2) into B1+1 must succeed.

    Independent arithmetic: SUM(1,2)+1 = 4.
    """
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 2},
                    "B1": {"value": None, "formula": "=SUM(A1:A2)"},
                    "C1": {"value": None, "formula": "=B1+1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    from workbook_forge.primitives import range_values

    result = C.extract(document, "S!C1", {"vals": "S!A1:A2"}, "inline")
    assert "composition" in result, result
    # Independent arithmetic: SUM(1,2)+1 = 4.
    assert (
        Expression.from_dict(result["composition"]).evaluate(
            {"vals": range_values(((1.0,), (2.0,)))}
        )
        == 4.0
    )


def test_place_restores_flattened_range_inside_multi_arg_sum():
    """SUM(range, literal) must restore the range window, not leave loose cells.

    Independent: A1=1, A2=3 → B1=SUM(A1:A$2,1)=5; copy to B2 → SUM(A2:A$2,1)=4.
    Loose cells SUM(A2,A$2,1) would wrongly yield 7.
    """
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 3},
                    "B1": {"value": None, "formula": "=SUM(A1:A$2,1)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(
        document, "S!B1", {"x": "S!A1", "y": "S!A2"}, "set"
    )
    assert "composition" in result, result
    member = result["composition"]["members"]["b1"]
    edits = C.place(member, {}, "S!B1:B2", extraction=result["extraction"])
    assert len(edits) == 2
    first = edits[0]["formula"].upper().replace(" ", "")
    second = edits[1]["formula"].upper().replace(" ", "")
    assert "A1:A$2" in first, first
    # Anchors: start relative, end row absolute — B2 keeps A$2 end.
    assert "A2:A$2" in second, second
    assert second.count(",") == 1, second  # one range arg + literal, not two cells


def test_extract_flattens_range_on_sheet_name_containing_bang():
    """Flattened cell keys must split on the last `!` (sheet may contain `!`).

    Independent arithmetic: SUM(3,4)=7.
    """
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "A!B",
                "cells": {
                    "A1": {"value": 3},
                    "A2": {"value": 4},
                    "B1": {"value": None, "formula": "=SUM(A1:A2)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(
        document,
        "'A!B'!B1",
        {"x": "'A!B'!A1", "y": "'A!B'!A2"},
        "inline",
    )
    assert "composition" in result, result
    assert Expression.from_dict(result["composition"]).evaluate(
        {"x": 3, "y": 4}
    ) == 7.0


def test_extract_refuses_blank_input_passthrough_profile_difference():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": None},
                    "B1": {"value": None, "formula": "=A1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!B1", {"x": "S!A1"}, "inline")
    assert "blockers" in result, result
    assert any(
        b.get("detail") == "profile_difference" for b in result["blockers"]
    ), result["blockers"]
    document2 = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": None},
                    "B1": {"value": None, "formula": "=IF(1,A1,0)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    if_result = C.extract(document2, "S!B1", {"x": "S!A1"}, "inline")
    assert "blockers" in if_result, if_result
    assert any(
        b.get("detail") == "profile_difference" for b in if_result["blockers"]
    ), if_result["blockers"]


def test_extract_refuses_doubling_chain_before_occurrence_explosion():
    cells = {"A1": {"value": 1}}
    # A2=A1+A1, A3=A2+A2, … through A14 — would expand past 1024 without
    # an early occurrence/node budget during cache replay.
    for i in range(2, 15):
        prev = f"A{i - 1}"
        cells[f"A{i}"] = {"value": None, "formula": f"={prev}+{prev}"}
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": cells,
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!A14", {"x": "S!A1"}, "inline")
    assert "blockers" in result, result
    assert any(
        b.get("code") == "resource_limit" for b in result["blockers"]
    ), result["blockers"]


def test_extract_allows_linear_chain_within_node_budget():
    # A1 input through A33=A32+1 is ~65 nodes. First-lower must not
    # re-charge already-budgeted descendants (false nodes=1088).
    cells = {"A1": {"value": 1}}
    for i in range(2, 34):
        prev = f"A{i - 1}"
        cells[f"A{i}"] = {"value": None, "formula": f"={prev}+1"}
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": cells,
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!A33", {"x": "S!A1"}, "inline")
    assert "composition" in result, result
    assert "blockers" not in result, result


def test_extract_refuses_computed_bool_under_count_and_average():
    for formula in ("=COUNT(1=1,3)", "=AVERAGE(1=1,3)"):
        document = {
            "schema_version": 1,
            "sheets": [
                {
                    "id": "s1",
                    "name": "S",
                    "cells": {"A1": {"value": None, "formula": formula}},
                    "column_widths": {},
                }
            ],
            "inputs": {},
            "outputs": {},
        }
        result = C.extract(document, "S!A1", {}, "inline")
        assert "blockers" in result, (formula, result)
        assert any(
            b.get("detail") == "profile_difference" for b in result["blockers"]
        ), (formula, result["blockers"])


def test_extract_set_iferror_resolves_numeric_intermediate():
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": None, "formula": "=1+2"},
                    "B1": {"value": None, "formula": "=IFERROR(A1,42)"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!B1", {}, "set")
    assert "composition" in result, result
    assert result["composition"]["form"] == "set"


def test_place_restores_flattened_range_only_for_recording_aggregate():
    # Independent: COUNT(A1,A2) stays scalar args; AVERAGE($A$1:$A$2) restores
    # the absolute range. Crossing the AVERAGE flatten onto COUNT would emit
    # COUNT($A$1:$A$2)+AVERAGE($A$1,$A$2) and change copy results.
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1},
                    "A2": {"value": 2},
                    "B1": {
                        "value": None,
                        "formula": "=COUNT(A1,A2)+AVERAGE($A$1:$A$2)",
                    },
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!B1", {"x": "S!A1", "y": "S!A2"}, "inline")
    assert "composition" in result, result
    edits = C.place(
        result["composition"], {}, "S!B1", extraction=result["extraction"]
    )
    formula = edits[0]["formula"].upper().replace(" ", "")
    assert "COUNT(A1,A2)" in formula, formula
    assert "AVERAGE($A$1:$A$2)" in formula, formula
    assert "COUNT($A$1:$A$2)" not in formula, formula
    assert "AVERAGE($A$1,$A$2)" not in formula, formula


def test_extract_set_form_long_chain_does_not_blow_warm_stack():
    # A1=A2+1 … A199=A200+1 with A200 chosen: each formula is shallow; recursive
    # set-form cache warm must not hit the Python nesting limit mid-chain.
    cells = {
        f"A{i}": {"value": None, "formula": f"=A{i + 1}+1"} for i in range(1, 200)
    }
    cells["A200"] = {"value": 1}
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": cells,
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!A1", {"x": "S!A200"}, "set")
    assert "composition" in result, result
    assert "blockers" not in result, result
    assert len(result["composition"]["members"]) == 199, len(
        result["composition"]["members"]
    )


def test_place_preserves_anchors_after_nested_set_form_cache_warm():
    # Nested set-form cache warm must not leak partial occurrences: with
    # A1=B1+1, B1=$D$1+C1+D1, C1=D1*2, E1=A1 and D1 chosen, placing member
    # B1 must keep $D$1 before the relative D1 (not D1…$D$1).
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": None, "formula": "=B1+1"},
                    "B1": {"value": None, "formula": "=$D$1+C1+D1"},
                    "C1": {"value": None, "formula": "=D1*2"},
                    "D1": {"value": 5},
                    "E1": {"value": None, "formula": "=A1"},
                },
                "column_widths": {},
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    result = C.extract(document, "S!E1", {"d": "S!D1"}, "set")
    assert "composition" in result, result
    ext = result["extraction"]
    b1_d = [
        o
        for o in ext["inputs"]["d"]["occurrences"]
        if o.get("at") == "S!B1"
    ]
    assert len(b1_d) == 2, b1_d
    assert b1_d[0]["anchors"] == {
        "row_absolute": True,
        "column_absolute": True,
    }, b1_d
    assert b1_d[1]["anchors"] == {
        "row_absolute": False,
        "column_absolute": False,
    }, b1_d
    envelope = result["composition"]["members"]["b1"]
    edits = C.place(envelope, {}, "S!B1", extraction=ext)
    formula = edits[0]["formula"].upper().replace(" ", "")
    assert formula.index("$D$1") < formula.rindex("D1"), formula
    assert formula.count("$D$1") == 1, formula


def test_set_member_relocation_keeps_source_anchors_and_consumes_folded_cells():
    import jsonschema

    document = {
        "schema_version": 1,
        "sheets": [{
            "id": "s", "name": "S", "column_widths": {},
            "cells": {
                "A1": {"value": 2},
                "A2": {"value": 3},
                "B1": {"value": None, "formula": "=$A$1+1"},
                "B2": {"value": None, "formula": "=A2+1"},
                "C1": {"value": None, "formula": "=A1+SUM(B1:B2)+$B$1+B1"},
            },
        }],
        "inputs": {}, "outputs": {},
    }
    result = C.extract(document, "S!C1", {"a": "S!A1", "b": "S!A2"}, "set")
    ext = result["extraction"]
    jsonschema.validate(ext, json.loads(SCHEMA.read_text(encoding="utf-8")))
    members = result["composition"]["members"]
    # A1 belongs to both members. Only B1's occurrence is absolute.
    edits = C.place(members["b1"], {}, "S!D1:D2", extraction=ext)
    assert all("$A$1" in edit["formula"] for edit in edits)
    edits = C.place(members["c1"], {}, "S!D1:D2", extraction=ext)
    assert [edit["formula"] for edit in edits] == [
        "=(((A1+SUM(B1:B2))+$B$1)+B1)",
        "=(((A2+SUM(B2:B3))+$B$1)+B2)",
    ]


def test_numeric_sheet_collision_and_duplicate_cells_before_flattened_range():
    document = {
        "schema_version": 1, "inputs": {}, "outputs": {},
        "sheets": [{"id": "s", "name": "2025", "column_widths": {}, "cells": {
            "A1": {"value": 1}, "A2": {"value": 2},
            "B1": {"value": None, "formula": "=SUM(A1,A2,$A$1:$A$2)"},
        }}],
    }
    result = C.extract(document, "'2025'!B1", {"b1": "'2025'!A1", "a2": "'2025'!A2"}, "set")
    member = result["composition"]["members"]["_2025_b1"]
    edits = C.place(member, {}, "'2025'!B1:B2", extraction=result["extraction"])
    assert edits[1]["formula"] == "=SUM(A2,A3,$A$1:$A$2)"


def test_set_refuses_cycle_before_iferror_blank_check():
    document = {
        "schema_version": 1, "inputs": {}, "outputs": {},
        "sheets": [{"id": "s", "name": "S", "column_widths": {}, "cells": {
            "A1": {"value": None, "formula": "=B1"},
            "B1": {"value": None, "formula": "=A1"},
            "C1": {"value": None, "formula": "=IFERROR(B1,0)"},
        }}],
    }
    result = C.extract(document, "S!C1", {}, "set")
    assert result["blockers"][0]["detail"] == "dependency_cycle"


@pytest.mark.parametrize("aggregate", ["COUNT", "AVERAGE"])
@pytest.mark.parametrize("argument", ["B1", "B1:B2"])
def test_inline_refuses_to_lose_formula_blank_to_zero(aggregate, argument):
    # B1 stores a numeric zero. A bare blank parameter would instead be ignored.
    document = {
        "schema_version": 1, "inputs": {}, "outputs": {},
        "sheets": [{"id": "s", "name": "S", "column_widths": {}, "cells": {
            "A1": {"value": None},
            "B1": {"value": None, "formula": "=A1"},
            "B2": {"value": None, "formula": "=1+2"},
            "C1": {"value": None, "formula": f"={aggregate}({argument},3)"},
        }}],
    }
    result = C.extract(document, "S!C1", {"a": "S!A1"}, "inline")
    assert result["blockers"][0]["detail"] == "profile_difference"


def test_inline_allows_blank_under_sum_and_direct_count():
    # Independent/Excel: A1 blank, B1=A1 stores 0 on the grid; COUNT(B1,3)=2 and
    # AVERAGE(B1,3)=1.5. Inlining to COUNT(x,3)/AVERAGE(x,3) with x=None yields
    # 1 and 3 — refused above. Direct COUNT(A1,3) and SUM(B1,3) still extract:
    # SUM(None)=0 matches sheet formula blank→0 under SUM.
    direct = {
        "schema_version": 1, "inputs": {}, "outputs": {},
        "sheets": [{"id": "s", "name": "S", "column_widths": {}, "cells": {
            "A1": {"value": None},
            "C1": {"value": None, "formula": "=COUNT(A1,3)"},
        }}],
    }
    assert "composition" in C.extract(direct, "S!C1", {"x": "S!A1"}, "inline")
    sum_ok = {
        "schema_version": 1, "inputs": {}, "outputs": {},
        "sheets": [{"id": "s", "name": "S", "column_widths": {}, "cells": {
            "A1": {"value": None},
            "B1": {"value": None, "formula": "=A1"},
            "C1": {"value": None, "formula": "=SUM(B1,3)"},
        }}],
    }
    assert "composition" in C.extract(sum_ok, "S!C1", {"x": "S!A1"}, "inline")
