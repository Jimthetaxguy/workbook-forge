"""One behavioral contract for independent Python and Rust workbook engines.

These checks supplement the shared formula corpus. Native tests may be skipped
in a pure-Python installation; Python behavior and the no-native subprocess
proof are always required. Differential agreement is not an Excel oracle.
"""
from __future__ import annotations

import copy
import importlib
import importlib.util
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import textwrap
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENGINE_MODULES = {
    "python": "workbook_forge.python_engine",
    "rust": "workbook_forge._native",
}


def _engine(name):
    module_name = ENGINE_MODULES[name]
    if name == "rust" and importlib.util.find_spec(module_name) is None:
        pytest.skip("optional Rust extension is not installed")
    return importlib.import_module(module_name)


@pytest.fixture(params=["python", "rust"])
def engine(request):
    return _engine(request.param)


def _model(cells, outputs=None, *, inputs=None, sheets=None):
    return {
        "schema_version": 1,
        "sheets": sheets or [{"id": "data", "name": "Data", "cells": cells}],
        "inputs": inputs or {},
        "outputs": {
            name: {"sheet": "Data", "address": address}
            for name, address in (outputs or {}).items()
        },
    }


def _session(engine, document):
    return engine.Session(json.dumps(document, allow_nan=False))


def _calculate(session, workers=1):
    return json.loads(session.calculate(workers))


def _apply(session, edits, expected=None):
    return session.apply(json.dumps(edits, allow_nan=False), expected)


def _diagnostics(report):
    # Wording is not part of the cross-language behavior contract.
    return sorted((item["code"], item.get("sheet"), item.get("address")) for item in report["diagnostics"])


def _semantic(report):
    return {
        "revision": report["revision"],
        "outputs": report["outputs"],
        "values": report["values"],
        "diagnostics": _diagnostics(report),
        "stale": report["stale"],
    }


def test_linest_rescales_the_response_and_predictors_together(engine):
    # Each observation satisfies y = h*x1 + 2**-52*x2 exactly in binary64.
    h, scale, delta = 3 * 2.0**1022, 2.0**1023, 2.0**971
    rows = [(h, 1, 0), (-h, -1, 0), (-h + delta, -1, scale), (-h - delta, -1, -scale)]
    cells = {
        f"{column}{i}": {"value": value}
        for i, row in enumerate(rows, 1)
        for column, value in zip("ABC", row, strict=True)
    }
    cells["D1"] = {"formula": "=INDEX(LINEST(A1:A4,B1:C4),1,1)*2^52"}
    result = _calculate(_session(engine, _model(cells, {"scaled": "D1"})))
    assert result["outputs"]["scaled"] == pytest.approx(1.0, rel=1e-12)


def test_regex_escaped_unicode_literals_and_ascii_shorthands(engine):
    cells = {"A1": {"formula": r'=REGEXTEST("é😃A","\é[\😃]\w")'}}
    result = _calculate(_session(engine, _model(cells, {"match": "A1"})))
    assert result["outputs"]["match"] is True


def test_typed_blank_error_date_and_array_results(engine):
    formulas = {
        "B1": "=A1", "C1": '=IF(TRUE,"",1)', "D1": "=ISBLANK(A1)",
        "E1": "=ISBLANK(C1)", "F1": "=1/0", "G1": "=IF(FALSE,1/0,42)",
        "H1": "=DATE(1900,3,1)", "I1": "=SEQUENCE(2,2,1,1)",
    }
    cells = {"A1": {"value": None}, **{address: {"formula": formula} for address, formula in formulas.items()}}
    outputs = {address: address for address in cells}
    report = _calculate(_session(engine, _model(cells, outputs)), workers=4)
    assert report["diagnostics"] == []
    values = report["outputs"]
    assert values["A1"] is None
    # Formula references to blank cells project to zero; the authored blank stays distinct.
    assert values["B1"] == 0
    assert values["C1"] == ""
    assert values["D1"] is True and values["E1"] is False
    assert values["F1"] == {"error": "#DIV/0!"}
    assert values["G1"] == 42
    assert values["H1"] == 61
    assert values["I1"] == {"rows": [[1, 2], [3, 4]]}
    assert report["stale"] is False


def test_authored_errors_propagate_as_values_not_engine_diagnostics(engine):
    model = _model({"A1": {"value": {"error": "#N/A"}}, "B1": {"formula": "=A1+1"}, "C1": {"formula": "=IFERROR(B1,7)"}}, {"error": "B1", "handled": "C1"})
    report = _calculate(_session(engine, model))
    assert not report["diagnostics"]
    assert report["outputs"] == {"error": {"error": "#N/A"}, "handled": 7}


def test_index_one_cell_is_accepted_as_criteria_range(engine):
    """INDEX reference form is a one-cell criteria range in both engines.

    Expected values are independent arithmetic on the named cells (A1=1 matches
    criterion 1 → count 1; B1=10 → sum 10), not copied from either engine.
    Microsoft's INDEX page describes the reference form as returning the
    selected cell's reference.
    """
    cells = {
        "A1": {"value": 1},
        "A2": {"value": 2},
        "B1": {"value": 10},
        "C1": {"value": {"error": "#N/A"}},
        "D1": {"formula": "=COUNTIF(INDEX(A1:A2,1),1)"},
        "E1": {"formula": "=SUMIF(INDEX(A1:A2,1),1,B1)"},
        "F1": {"formula": "=COUNTIF(INDEX(C1,1),NA())"},
        "G1": {"formula": "=HLOOKUP(1,INDEX(A1:A2,1),1)"},
        "H1": {"formula": "=COUNTIF(C1,NA())"},
    }
    outputs = {
        "count": "D1",
        "sum": "E1",
        "index_error": "F1",
        "hlookup": "G1",
        "direct_error": "H1",
    }
    report = _calculate(_session(engine, _model(cells, outputs)))
    assert report["diagnostics"] == []
    assert report["outputs"]["count"] == 1
    assert report["outputs"]["sum"] == 10
    assert report["outputs"]["index_error"] == {"error": "#N/A"}
    assert report["outputs"]["direct_error"] == 1
    # INDEX second mark: one-cell INDEX is a reference table like A1.
    assert report["outputs"]["hlookup"] == 1


def test_typed_scalar_lookup_arrays_are_one_element_vectors(engine):
    """MATCH/XMATCH/VLOOKUP/XLOOKUP accept a typed scalar as a one-cell array.

    Microsoft's pages call the search argument an array or range; one typed
    value is a one-element array. Expected results are identity on that
    element (match at position 1, VLOOKUP/XLOOKUP return the same scalar),
    not copied from either engine. HLOOKUP still refuses a typed scalar table.
    """
    cells = {
        "A1": {"formula": "=MATCH(1,1,0)"},
        "B1": {"formula": "=XMATCH(1,1)"},
        "C1": {"formula": "=VLOOKUP(1,1,1,FALSE)"},
        "D1": {"formula": "=XLOOKUP(1,1,10)"},
        "E1": {"formula": '=MATCH("a","a",0)'},
        "F1": {"formula": "=MATCH(1,TRUE,0)"},
        "G1": {"formula": "=VLOOKUP(1,1,2,FALSE)"},
        "H1": {"formula": "=HLOOKUP(1,1,1)"},
    }
    outputs = {
        "match": "A1",
        "xmatch": "B1",
        "vlookup": "C1",
        "xlookup": "D1",
        "match_text": "E1",
        "match_miss": "F1",
        "vlookup_col": "G1",
        "hlookup": "H1",
    }
    report = _calculate(_session(engine, _model(cells, outputs)))
    assert report["diagnostics"] == []
    assert report["outputs"]["match"] == 1
    assert report["outputs"]["xmatch"] == 1
    assert report["outputs"]["vlookup"] == 1
    assert report["outputs"]["xlookup"] == 10
    assert report["outputs"]["match_text"] == 1
    assert report["outputs"]["match_miss"] == {"error": "#N/A"}
    assert report["outputs"]["vlookup_col"] == {"error": "#REF!"}
    assert report["outputs"]["hlookup"] == {"error": "#VALUE!"}


def test_approximate_match_order_agrees_with_microsoft_examples(engine):
    """MATCH type ±1 / VLOOKUP TRUE stop at the first out-of-order value.

    Microsoft's MATCH page: type -1 needs descending order, and
    ``=MATCH(40,B2:B5,-1)`` on ascending 25/38/40/41 is ``#N/A``. Type 1 and
    VLOOKUP TRUE need ascending; an unsorted later cell must not replace an
    earlier qualifying position. Expected values are from that page and
    independent order arithmetic, not either engine.
    """
    cells = {
        "B2": {"value": 25},
        "B3": {"value": 38},
        "B4": {"value": 40},
        "B5": {"value": 41},
        "C2": {"value": 41},
        "C3": {"value": 40},
        "C4": {"value": 38},
        "C5": {"value": 25},
        "D2": {"value": 25},
        "D3": {"value": 40},
        "D4": {"value": 30},
        "D5": {"value": 20},
        "E2": {"value": 1},
        "E3": {"value": 2},
        "E4": {"value": 3},
        "E5": {"value": 4},
        "F1": {"formula": "=MATCH(40,B2:B5,-1)"},
        "F2": {"formula": "=MATCH(40,C2:C5,-1)"},
        "F3": {"formula": "=MATCH(39,B2:B5,1)"},
        "F4": {"formula": "=MATCH(35,D2:D5,1)"},
        "F5": {"formula": "=VLOOKUP(35,D2:E5,2,TRUE)"},
        "F6": {"formula": "=VLOOKUP(40,D2:E5,2,TRUE)"},
        "F7": {"formula": "=MATCH(40,D2:D5,1)"},
        "G2": {"value": 10},
        "G3": {"value": 20},
        "G4": {"value": 20},
        "G5": {"value": 30},
        "H2": {"value": 1},
        "H3": {"value": 2},
        "H4": {"value": 3},
        "H5": {"value": 4},
        "F8": {"formula": "=VLOOKUP(20,G2:H5,2,TRUE)"},
        "I2": {"value": 10},
        "I3": {"value": True},
        "I4": {"value": 20},
        "I5": {"value": 15},
        "F10": {"formula": "=MATCH(18,I2:I5,1)"},
    }
    outputs = {
        "asc_minus": "F1",
        "desc_minus": "F2",
        "asc_type1": "F3",
        "unsorted_type1": "F4",
        "unsorted_vlookup": "F5",
        "unsorted_vlookup_exact": "F6",
        "unsorted_match_exact": "F7",
        "dup_vlookup": "F8",
        "mixed_bool_match": "F10",
    }
    report = _calculate(_session(engine, _model(cells, outputs)))
    assert report["diagnostics"] == []
    assert report["outputs"]["asc_minus"] == {"error": "#N/A"}
    assert report["outputs"]["desc_minus"] == 2
    assert report["outputs"]["asc_type1"] == 2
    assert report["outputs"]["unsorted_type1"] == 1
    assert report["outputs"]["unsorted_vlookup"] == 1
    assert report["outputs"]["unsorted_vlookup_exact"] == 4
    assert report["outputs"]["unsorted_match_exact"] == 4
    assert report["outputs"]["dup_vlookup"] == 3
    assert report["outputs"]["mixed_bool_match"] == 1


def test_typed_literal_criteria_ranges_are_value_error(engine):
    """COUNTIF/SUMIF criteria (and sum) arguments require a cell range.

    Microsoft's COUNTIF and SUMIF pages ask for a range of cells. A typed
    scalar is not a range, so both engines return ``#VALUE!``. One-cell
    references and IF-selected references still match. Expected values follow
    that wording and independent arithmetic on A1/B1, not either engine.
    """
    cells = {
        "A1": {"value": 1},
        "B1": {"value": 10},
        "C1": {"formula": "=COUNTIF(1,1)"},
        "D1": {"formula": "=SUMIF(1,1)"},
        "E1": {"formula": "=SUMIF(A1,1,2)"},
        "F1": {"formula": "=COUNTIFS(1,1)"},
        "G1": {"formula": "=SUMIFS(2,1,1)"},
        "H1": {"formula": "=AVERAGEIF(1,1)"},
        "I1": {"formula": "=COUNTIF(A1,1)"},
        "J1": {"formula": "=SUMIF(A1,1,B1)"},
        "K1": {"formula": "=COUNTIF(IF(TRUE,A1),1)"},
        "L1": {"formula": "=COUNTIF(IF(TRUE,1),1)"},
    }
    outputs = {
        "countif_lit": "C1",
        "sumif_lit": "D1",
        "sumif_sum_lit": "E1",
        "countifs_lit": "F1",
        "sumifs_lit": "G1",
        "averageif_lit": "H1",
        "countif_cell": "I1",
        "sumif_cell": "J1",
        "countif_if_ref": "K1",
        "countif_if_lit": "L1",
    }
    report = _calculate(_session(engine, _model(cells, outputs)))
    assert report["diagnostics"] == []
    for key in (
        "countif_lit",
        "sumif_lit",
        "sumif_sum_lit",
        "countifs_lit",
        "sumifs_lit",
        "averageif_lit",
        "countif_if_lit",
    ):
        assert report["outputs"][key] == {"error": "#VALUE!"}, key
    assert report["outputs"]["countif_cell"] == 1
    assert report["outputs"]["sumif_cell"] == 10
    assert report["outputs"]["countif_if_ref"] == 1


@pytest.mark.parametrize("sheet_name", ["Q1", "A1", "XFD1048576"])
def test_cell_shaped_sheet_names_resolve_and_invalidate(engine, sheet_name):
    source = f"={sheet_name}!A1+1"
    document = _model({}, sheets=[
        {"id": "source", "name": sheet_name, "cells": {"A1": {"value": 7}}},
        {"id": "summary", "name": "Summary", "cells": {"B1": {"formula": source}}},
    ])
    document["outputs"] = {"result": {"sheet": "Summary", "address": "B1"}}
    session = _session(engine, document)
    first = _calculate(session)
    assert first["outputs"] == {"result": 8}
    assert first["diagnostics"] == []
    assert json.loads(session.snapshot())["sheets"][1]["cells"]["B1"]["formula"] == source
    _apply(session, [{"sheet": sheet_name, "address": "A1", "value": 10}], 0)
    changed = _calculate(session)
    assert changed["outputs"] == {"result": 11}
    assert changed["evaluated_cells"] == ["Summary!B1"]


def test_atomic_edits_expected_revision_and_detached_snapshots(engine):
    session = _session(engine, _model({"A1": {"value": 2}, "B1": {"formula": "=A1+1"}}, {"result": "B1"}))
    initial = json.loads(session.snapshot())
    detached = json.loads(session.snapshot())
    detached["sheets"][0]["cells"]["A1"]["value"] = 99
    assert _calculate(session)["outputs"]["result"] == 3
    assert _apply(session, [], expected=0) == 0
    for invalid in (
        [{"sheet": "Data", "address": "A1", "value": 5}, {"sheet": "Missing", "address": "B1", "value": 1}],
        [{"sheet": "Data", "address": "A1", "value": 5}, {"sheet": "data", "address": "$A$1", "value": 6}],
        [{"sheet": "Data", "address": "A1", "value": 5, "formula": "=1"}],
    ):
        with pytest.raises(ValueError):
            _apply(session, invalid, expected=0)
        assert json.loads(session.snapshot()) == initial
    assert _apply(session, [{"sheet": "Data", "address": "A1", "value": 5}], expected=0) == 1
    committed = json.loads(session.snapshot())
    with pytest.raises(ValueError):
        _apply(session, [{"sheet": "Data", "address": "A1", "value": 9}], expected=0)
    assert json.loads(session.snapshot()) == committed
    assert _calculate(session)["outputs"]["result"] == 6


def _constrained_model():
    return _model(
        {"A1": {"value": 4}, "B1": {"value": "Base"}, "C1": {"value": True}},
        {"result": "A1"},
        inputs={
            "quantity": {"sheet": "Data", "address": "A1", "kind": "number", "min": 1, "max": 10},
            "mode": {"sheet": "Data", "address": "B1", "kind": "text", "choices": ["Base", "Upside"]},
            "enabled": {"sheet": "Data", "address": "C1", "kind": "boolean", "required": False},
        },
    )


@pytest.mark.parametrize("invalid", [
    {"quantity": True}, {"quantity": "4"}, {"quantity": 0}, {"quantity": 11},
    {"quantity": None}, {"mode": "base"}, {"enabled": 1}, {"unknown": 1},
    {"quantity": 7, "mode": "unavailable"},
])
def test_input_constraints_are_typed_and_atomic(engine, invalid):
    session = _session(engine, _constrained_model())
    before = session.snapshot()
    with pytest.raises(ValueError):
        session.set_inputs(json.dumps(invalid), 0)
    assert session.snapshot() == before
    assert _calculate(session)["outputs"]["result"] == 4


def test_optional_blank_and_authored_defaults(engine):
    session = _session(engine, _constrained_model())
    assert session.set_inputs(json.dumps({"enabled": None, "quantity": 10}), 0) == 1
    state = json.loads(session.snapshot())
    assert state["sheets"][0]["cells"]["C1"]["value"] is None
    assert state["sheets"][0]["cells"]["B1"]["value"] == "Base"
    assert _calculate(session)["outputs"]["result"] == 10
    missing = _constrained_model()
    missing["sheets"][0]["cells"]["A1"]["value"] = None
    report = _calculate(_session(engine, missing))
    assert "invalid_input" in {item["code"] for item in report["diagnostics"]}
    assert report["outputs"] == {}


def test_incremental_invalidation_rebuilds_changed_dependency_edges(engine):
    session = _session(engine, _model({
        "A1": {"value": 2}, "B1": {"formula": "=A1+1"}, "C1": {"formula": "=B1*2"},
        "D1": {"value": 100}, "E1": {"formula": "=D1+1"},
    }, {"left": "C1", "right": "E1"}))
    first = _calculate(session, 4)
    assert first["outputs"] == {"left": 6, "right": 101}
    assert set(first["evaluated_cells"]) == {"Data!B1", "Data!C1", "Data!E1"}
    _apply(session, [{"sheet": "Data", "address": "A1", "value": 3}])
    changed = _calculate(session, 4)
    assert changed["outputs"] == {"left": 8, "right": 101}
    assert set(changed["evaluated_cells"]) == {"Data!B1", "Data!C1"}
    _apply(session, [{"sheet": "Data", "address": "B1", "formula": "=D1+5"}])
    assert _calculate(session)["outputs"] == {"left": 210, "right": 101}
    _apply(session, [{"sheet": "Data", "address": "A1", "value": 999}])
    obsolete = _calculate(session)
    assert obsolete["evaluated_cells"] == []
    assert obsolete["outputs"] == {"left": 210, "right": 101}
    _apply(session, [{"sheet": "Data", "address": "D1", "value": 5}])
    changed = _calculate(session, 8)
    assert changed["outputs"] == {"left": 20, "right": 6}
    # A snapshot carries no revision, so a stateless pass over it reports 0;
    # everything else must match the session's incremental result.
    fresh = json.loads(engine.calculate(session.snapshot(), 1))
    assert fresh["revision"] == 0
    assert {**_semantic(changed), "revision": 0} == _semantic(fresh)


def test_incremental_compact_range_sum_waits_on_dirty_literal_precedents(engine):
    """Compact-range SUM must not reuse a stale literal also published for another formula.

    Independent arithmetic: A1+A2+A3 with A2 edited 2→5 is 1+5+3 = 9; A2*10 = 50.
    Unbound sessions (no named outputs) exercise the scalar-patch fast path.
    """
    session = _session(
        engine,
        _model({
            "A1": {"value": 1},
            "A2": {"value": 2},
            "A3": {"value": 3},
            "B1": {"formula": "=SUM(A1:A3)"},
            "C1": {"formula": "=A2*10"},
        }),
    )
    first = _calculate(session)
    assert first["diagnostics"] == []
    # 1+2+3 = 6; 2*10 = 20
    assert first["values"]["Data!B1"] == 6
    assert first["values"]["Data!C1"] == 20
    _apply(session, [{"sheet": "Data", "address": "A2", "value": 5}])
    changed = _calculate(session)
    assert changed["diagnostics"] == []
    assert changed["values"]["Data!B1"] == 9
    assert changed["values"]["Data!C1"] == 50
    fresh = json.loads(engine.calculate(session.snapshot(), 1))
    assert fresh["revision"] == 0
    assert {**_semantic(changed), "revision": 0} == _semantic(fresh)


def test_legacy_document_revision_seeds_the_session_and_is_never_written(engine):
    # A v1 document may still carry `revision`. It seeds the session counter,
    # so a caller that held that revision keeps working, and no snapshot
    # writes it back (spec 09 step 1).
    document = {**_model({"A1": {"value": 1}}), "revision": 7}
    session = _session(engine, document)
    assert session.revision == 7
    assert "revision" not in json.loads(session.snapshot())
    edit = [{"sheet": "Data", "address": "A1", "value": 2}]
    with pytest.raises(ValueError, match="revision_conflict"):
        _apply(session, edit, 0)
    assert _apply(session, edit, 7) == 8
    assert session.revision == 8
    assert "revision" not in json.loads(session.snapshot())


def test_explicit_revision_seed_wins_over_a_legacy_document_revision(engine):
    document = json.dumps({**_model({"A1": {"value": 1}}), "revision": 7})
    session = engine.Session(document, revision=0)
    assert session.revision == 0
    assert _apply(session, [{"sheet": "Data", "address": "A1", "value": 2}], 0) == 1
    assert engine.Session(document, revision=5).revision == 5


def test_stateless_reports_echo_a_legacy_document_revision(engine):
    plain = json.dumps(_model({"A1": {"value": 1}}))
    legacy = json.dumps({**_model({"A1": {"value": 1}}), "revision": 3})
    assert json.loads(engine.calculate(plain, 1))["revision"] == 0
    assert json.loads(engine.inspect(plain))["revision"] == 0
    assert json.loads(engine.calculate(legacy, 1))["revision"] == 3
    assert json.loads(engine.inspect(legacy))["revision"] == 3


def test_cycles_and_unsupported_formulas_only_block_selected_closures(engine):
    document = _model({
        "A1": {"value": 4}, "B1": {"formula": "=A1+1"},
        "C1": {"formula": "=D1+1"}, "D1": {"formula": "=C1+1"},
        "E1": {"formula": "=UNSUPPORTED_FUNCTION(1)"},
    }, {"result": "B1"})
    report = _calculate(_session(engine, document))
    assert report["outputs"] == {"result": 5} and not report["diagnostics"]
    cyclic = copy.deepcopy(document)
    cyclic["outputs"]["result"]["address"] = "C1"
    report = _calculate(_session(engine, cyclic))
    assert report["outputs"] == {}
    assert {item["code"] for item in report["diagnostics"]} == {"dependency_cycle"}
    unsupported = copy.deepcopy(document)
    unsupported["outputs"]["result"]["address"] = "E1"
    report = _calculate(_session(engine, unsupported))
    assert report["outputs"] == {}
    assert "unsupported_formula" in {item["code"] for item in report["diagnostics"]}


def test_blocked_imported_content_never_uses_a_stored_cache_as_input(engine):
    document = _model({"A1": {"value": None, "cached_value": 100, "blocked_reason": "unsupported imported formula region"}, "B1": {"formula": "=A1+1"}}, {"result": "B1"})
    session = _session(engine, document)
    report = _calculate(session)
    assert report["outputs"] == {}
    assert report["diagnostics"]
    before = session.snapshot()
    with pytest.raises(ValueError):
        _apply(session, [{"sheet": "Data", "address": "A1", "value": 1}])
    assert session.snapshot() == before


def test_mixed_reference_copy_retains_axis_anchors(engine):
    formula = "=$A1+B$2+'Rates Sheet'!$C$3"
    copied = engine.copy_formula(formula, 1, 1)
    analysis = json.loads(engine.analyze_formula(copied))
    starts = [reference["start"] for reference in analysis["references"]]
    assert {(ref["row"], ref["column"], ref["absolute_row"], ref["absolute_column"]) for ref in starts} == {
        (2, 1, False, True), (2, 3, True, False), (3, 3, True, True),
    }
    assert any(ref.get("sheet") == "Rates Sheet" for ref in starts)
    for formula, rows, columns in (("=A1", -1, 0), ("=A1", 0, -1), ("=XFD1048576", 1, 0), ("=XFD1048576", 0, 1)):
        with pytest.raises(ValueError):
            engine.copy_formula(formula, rows, columns)
    anchored = engine.copy_formula("=$A$1", -100, -100)
    assert "$A$1" in anchored


def test_array_constant_copy_keeps_the_constant(engine):
    copied = engine.copy_formula('=SUM(A1*{1,-2.5;"a""b",#N/A})', 1, 0)
    assert copied == '=SUM((A2*{1,-2.5;"a""b",#N/A}))'


def test_array_constant_copy_shifts_only_a_following_reference(engine):
    # The case above puts the reference left of the constant. One to the right
    # takes the caller's column delta, not the array's width.
    assert engine.copy_formula("={1,2}+A1", 0, 1) == "=({1,2}+B1)"


@pytest.mark.parametrize("change", [
    lambda d: d.pop("schema_version"),
    lambda d: d.update(schema_version=0),
    lambda d: d.update(schema_version=2),
    lambda d: d.update(unknown_field=True),
    lambda d: d.update(revision=-1),
    lambda d: d.update(revision=True),
    lambda d: d.update(schema_version=True),
    lambda d: d["sheets"][0].update(name="invalid/name"),
    lambda d: d["sheets"][0]["cells"].update({"A0": {"value": 1}}),
    lambda d: d["sheets"][0]["cells"].update({"XFE1": {"value": 1}}),
    lambda d: d["sheets"][0]["cells"].update({"A1048577": {"value": 1}}),
    lambda d: d["sheets"][0]["cells"].update({"B1": {"value": {"error": "#NOT-EXCEL!"}}}),
    lambda d: d["sheets"][0]["cells"].update({"B1": {"value": "x" * 32768}}),
])
def test_document_schema_and_resource_boundaries(engine, change):
    document = _model({"A1": {"value": 1}})
    change(document)
    with pytest.raises(ValueError):
        _session(engine, document)


def test_a_missing_version_is_the_schema_version_diagnostic_in_both_engines(engine):
    document = _model({"A1": {"value": 1}})
    del document["schema_version"]
    with pytest.raises(ValueError, match="schema_version: schema_version is required"):
        _session(engine, document)
    with pytest.raises(ValueError, match="schema_version: schema_version is required"):
        engine.calculate(json.dumps(document))


def test_oversized_edit_batch_is_atomic(engine):
    session = _session(engine, _model({"A1": {"value": 1}}))
    before = session.snapshot()
    with pytest.raises(ValueError):
        _apply(session, [{"sheet": "Data", "address": f"A{row}", "value": row} for row in range(1, 10002)])
    assert session.snapshot() == before



def test_parallel_reads_observe_atomic_edit_batches(engine):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    cells = {"A1": {"value": 0}, "A2": {"value": 0}}
    cells.update({f"B{row}": {"formula": "=A1-A2"} for row in range(1, 17)})
    session = _session(engine, _model(cells))
    start = Barrier(2)

    def edit():
        start.wait(timeout=10)
        for value in range(1, 25):
            _apply(session, [{"sheet": "Data", "address": "A1", "value": value},
                             {"sheet": "Data", "address": "A2", "value": value}])

    def read():
        start.wait(timeout=10)
        reports = []
        for _ in range(24):
            report = _calculate(session, workers=4)
            assert not report["diagnostics"]
            assert all(report["values"][f"Data!B{row}"] == 0 for row in range(1, 17))
            reports.append(report)
        return reports

    with ThreadPoolExecutor(max_workers=2) as pool:
        writer, reader = pool.submit(edit), pool.submit(read)
        writer.result(timeout=30)
        reports = reader.result(timeout=30)
    assert all(0 <= report["revision"] <= 24 for report in reports)
    final = _calculate(session)
    assert final["revision"] == 24 and final["stale"] is False
    assert final["values"]["Data!A1"] == final["values"]["Data!A2"] == 24
    assert final["values"]["Data!B1"] == 0


@pytest.mark.parametrize("nonfinite", ["NaN", "Infinity", "1e999"])
def test_nonfinite_json_input_cannot_enter_a_session(engine, nonfinite):
    source = '{"schema_version":1,"sheets":[{"id":"d","name":"Data","cells":{"A1":{"value":' + nonfinite + '}}}]}'
    with pytest.raises(ValueError):
        engine.Session(source)


_CALC_ENV = (
    "FORGE_CALC_NOW",
    "FORGE_CALC_SEED",
    "FORGE_CALC_UTC_OFFSET_MINUTES",
)


def _pin_case_context(context):
    """Point both engines at one fixture context, and return the previous values."""
    previous = {name: os.environ.get(name) for name in _CALC_ENV}
    os.environ["FORGE_CALC_NOW"] = str(context["now_ms"])
    os.environ["FORGE_CALC_SEED"] = str(context["seed"])
    os.environ["FORGE_CALC_UTC_OFFSET_MINUTES"] = str(context["utc_offset_minutes"])
    return previous


def _restore_calc_env(previous):
    for name, value in previous.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def _assert_fixture_value(actual, expected):
    if type(expected) in (int, float):
        assert type(actual) in (int, float)
        assert actual == pytest.approx(expected, rel=1e-12, abs=1e-12)
    elif isinstance(expected, list):
        assert isinstance(actual, list) and len(actual) == len(expected)
        for actual_item, expected_item in zip(actual, expected, strict=True):
            _assert_fixture_value(actual_item, expected_item)
    elif isinstance(expected, dict):
        assert isinstance(actual, dict) and actual.keys() == expected.keys()
        for key in expected:
            _assert_fixture_value(actual[key], expected[key])
    else:
        assert type(actual) is type(expected) and actual == expected


def _assert_workbook_formula_result(case, report):
    assert report["diagnostics"] == [], case["id"]
    expected = case["expected"]
    kind, target = next(iter(expected.items()))
    if kind == "array":
        target = {"rows": target}
    elif kind == "error":
        target = {"error": target}
    elif kind == "blank":
        # A scalar blank formula result is stored as zero in a worksheet.
        target = 0
    elif kind == "exact_number":
        actual = report["outputs"]["result"]
        assert type(actual) in (int, float) and actual == int(target), case["id"]
        return
    else:
        assert kind in {"number", "text", "bool"}, case["id"]
    try:
        _assert_fixture_value(report["outputs"]["result"], target)
    except AssertionError as error:
        raise AssertionError(f"workbook corpus case {case['id']}: {error}") from error


def test_formula_corpus_survives_workbook_model_boundaries(engine):
    # The source corpus remains authoritative. Only these four resource cases
    # use a different boundary: workbook model/graph validation refuses them
    # before the standalone evaluator can return an ordinary Excel error value.
    # The 97-term chain is refused by the toolkit expression tree limit, which
    # both engines count from the root as level 1, while the evaluator's own
    # limit is parenthesis nesting and evaluates the chain.
    model_refusals = {"text-literal-supplementary-utf16-limit"}
    graph_refusals = {
        "sort-range-over-1000000-cell-profile",
        "unique-range-over-1000000-cell-profile",
        "depth-flat-97-term-chain-evaluates",
    }
    # Spec 03 array_value_elements: oversize array constructors refuse with
    # resource_limit on the workbook calculate path (diagnostic), while
    # standalone evaluate_result returns ErrorValue(code="resource_limit").
    array_element_refusals = {
        "sequence-over-100000-cell-limit-profile",
        "randarray-over-cell-cap-is-num",
    }
    # Out-of-grid A1 tokens (past XFD) are refused when a workbook graph is
    # built, before ISREF can return FALSE. Standalone evaluate still covers
    # Microsoft's ISREF(XYZ1)=FALSE example.
    analysis_refusals = {"isref-microsoft-xyz1-out-of-grid"}
    seen_refusals = set()
    cases = [json.loads(line) for line in (ROOT / "fixtures/formula-cases.jsonl").read_text().splitlines()]
    context_ids = [case["id"] for case in cases if "context" in case]
    assert len(context_ids) == 46
    suite_pin = {name: os.environ.get(name) for name in _CALC_ENV}
    ran_context = []
    for case in cases:
        if "context" in case:
            # Workbook calculate() takes no context argument. The pass reads
            # FORGE_CALC_NOW, FORGE_CALC_SEED and FORGE_CALC_UTC_OFFSET_MINUTES.
            # The formula sits on context.cell because random streams are keyed
            # by that address. The three variables are restored after the case.
            pinned = case["context"]
            sheet, address = pinned["cell"].rsplit("!", 1)
            previous = _pin_case_context(pinned)
            try:
                sheets = {}
                for reference, value in case["cells"].items():
                    cell_sheet, cell_address = (
                        reference.rsplit("!", 1) if "!" in reference else ("Data", reference)
                    )
                    sheets.setdefault(cell_sheet, {})[cell_address] = {"value": value}
                formula_cells = sheets.setdefault(sheet, {})
                assert address not in formula_cells, case["id"]
                formula_cells[address] = {"formula": case["formula"]}
                document = {
                    "schema_version": 1,
                    "sheets": [
                        {"id": str(index), "name": name, "cells": cells}
                        for index, (name, cells) in enumerate(sheets.items())
                    ],
                    "outputs": {"result": {"sheet": sheet, "address": address}},
                }
                report = json.loads(engine.calculate(json.dumps(document)))
                if case["id"] in array_element_refusals:
                    assert {item["code"] for item in report["diagnostics"]} == {
                        "resource_limit"
                    }, case["id"]
                    assert report["outputs"] == {}, case["id"]
                    seen_refusals.add(case["id"])
                else:
                    _assert_workbook_formula_result(case, report)
            finally:
                _restore_calc_env(previous)
            ran_context.append(case["id"])
            continue
        formula_sheet = case.get("sheet_name", "Data")
        ordered_names = case.get("sheet_names")
        sheets = {name: {} for name in ordered_names} if ordered_names else {"Data": {}}
        for reference, value in case["cells"].items():
            sheet, address = (
                reference.rsplit("!", 1) if "!" in reference else (formula_sheet, reference)
            )
            sheets.setdefault(sheet, {})[address] = {"value": value}
        for reference, text in case.get("formulas", {}).items():
            sheet, address = (
                reference.rsplit("!", 1) if "!" in reference else (formula_sheet, reference)
            )
            sheets.setdefault(sheet, {})[address] = {"formula": text}
        sheets.setdefault(formula_sheet, {})
        # Keep unqualified references on the formula sheet and avoid the fixture inputs.
        assert "XFD1048576" not in sheets[formula_sheet], case["id"]
        sheets[formula_sheet]["XFD1048576"] = {"formula": case["formula"]}
        sheet_rows = (
            [{"id": str(index), "name": name, "cells": sheets[name]} for index, name in enumerate(ordered_names)]
            if ordered_names
            else [{"id": str(index), "name": name, "cells": cells} for index, (name, cells) in enumerate(sheets.items())]
        )
        document = {
            "schema_version": 1,
            "sheets": sheet_rows,
            "outputs": {"result": {"sheet": formula_sheet, "address": "XFD1048576"}},
        }
        if case["id"] in model_refusals:
            with pytest.raises(ValueError, match="resource_limit"):
                engine.calculate(json.dumps(document))
            seen_refusals.add(case["id"])
            continue
        report = json.loads(engine.calculate(json.dumps(document)))
        if case["id"] in graph_refusals or case["id"] in array_element_refusals:
            assert {item["code"] for item in report["diagnostics"]} == {"resource_limit"}, case["id"]
            assert report["outputs"] == {}, case["id"]
            seen_refusals.add(case["id"])
            continue
        if case["id"] in analysis_refusals:
            assert {item["code"] for item in report["diagnostics"]} == {"invalid_reference"}, case["id"]
            assert report["outputs"] == {}, case["id"]
            seen_refusals.add(case["id"])
            continue
        _assert_workbook_formula_result(case, report)
    assert ran_context == context_ids
    assert {name: os.environ.get(name) for name in _CALC_ENV} == suite_pin
    assert (
        seen_refusals
        == model_refusals | graph_refusals | analysis_refusals | array_element_refusals
    )


def test_independent_engines_agree_after_seeded_mixed_edits():
    engines = [_engine(name) for name in ("python", "rust")]
    document = _model({
        "A1": {"value": 2}, "A2": {"value": 3}, "A3": {"value": 5},
        "B1": {"formula": "=SUM(A1:A3)"}, "B2": {"formula": "=B1*2"},
        "C1": {"formula": '=IF(B2>0,"positive","nonpositive")'},
    }, {"sum": "B1", "double": "B2", "label": "C1"})
    sessions = [_session(engine, document) for engine in engines]
    rng = random.Random(731)
    for index in range(16):
        edits = [{"sheet": "Data", "address": f"A{rng.randint(1,3)}", "value": rng.randint(-20,20)}]
        if index in {5, 11}:
            edits.append({"sheet": "Data", "address": "B2", "formula": "=B1*3" if index == 5 else "=B1-A1"})
        reports = []
        for engine, session in zip(engines, sessions):
            _apply(session, edits, expected=index)
            report = _calculate(session, workers=1 if index % 2 else 4)
            assert not report["diagnostics"]
            fresh = json.loads(engine.calculate(session.snapshot(), 1))
            assert fresh["revision"] == 0
            assert {**_semantic(report), "revision": 0} == _semantic(fresh)
            reports.append(report)
        assert _semantic(reports[0]) == _semantic(reports[1])
        assert reports[0]["evaluated_cells"] == reports[1]["evaluated_cells"]


@pytest.mark.parametrize("backend", ["python", "rust"])
def test_public_backend_scenario_and_xlsx_roundtrip(backend, tmp_path):
    _engine(backend)
    from workbook_forge.toolkit import operating_scenario
    from workbook_forge.xlsx import export_xlsx, import_xlsx

    model = operating_scenario(backend=backend)
    model.set_inputs({"unit_price": 25})
    report = model.calculate(workers=2)
    assert report["outputs"] == pytest.approx({"revenue": 9250, "profit": 3290, "break_even_units": 1000 / 17})
    document = model.to_dict()
    path = export_xlsx(model, tmp_path / f"{backend}.xlsx")
    reopened = import_xlsx(path, inputs=document["inputs"], outputs=document["outputs"], backend=backend)
    assert reopened.calculate()["outputs"] == report["outputs"]
    model.set_inputs({"unit_price": 8})
    assert model.calculate()["outputs"]["break_even_units"] == {"error": "#N/A"}


@pytest.mark.parametrize("backend", ["python", "rust"])
def test_imported_absent_cell_insertion_round_trips_like_the_rust_importer(backend, tmp_path):
    """Parity with rust/tests/absent_cells.rs on the shared spike fixture.

    fixtures/univer-spike-chain.xlsx holds only row 1 (A1 = 10, B1..F1
    formulas). Independent arithmetic: H1 = SUM(A1:A3) is 10 over the
    blanks; inserting A2 = 5 makes it 15.
    """
    _engine(backend)
    from workbook_forge.xlsx import export_xlsx, import_xlsx

    model = import_xlsx(ROOT / "fixtures/univer-spike-chain.xlsx", backend=backend)
    model.set_formula("Sheet1", "H1", "=SUM(A1:A3)")
    assert model.calculate()["values"]["Sheet1!H1"] == 10
    model.set_value("Sheet1", "A2", 5)
    assert model.calculate()["values"]["Sheet1!H1"] == 15
    output = export_xlsx(model, tmp_path / f"absent-{backend}.xlsx")
    with zipfile.ZipFile(output) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    # H1 is appended after F1 in row 1; row 2 is created after row 1.
    assert sheet.index('r="F1"') < sheet.index('r="H1"') < sheet.index('<row r="2"') < sheet.index('r="A2"')
    reopened = import_xlsx(output, backend=backend)
    cells = reopened.to_dict()["sheets"][0]["cells"]
    assert cells["A2"]["value"] == 5
    assert cells["H1"]["formula"].removeprefix("=") == "SUM(A1:A3)"
    assert reopened.calculate()["values"]["Sheet1!H1"] == 15


@pytest.mark.parametrize("backend", ["python", "rust"])
def test_imported_1904_preservation_boundary_is_backend_independent(backend, tmp_path):
    _engine(backend)
    from test_workbook import make_xlsx, write_parts
    from workbook_forge.workbook import UnsupportedWorkbook, Workbook
    from workbook_forge.xlsx import export_xlsx, import_xlsx

    source = tmp_path / "date1904.xlsx"
    parts = make_xlsx(source)
    parts["xl/workbook.xml"] = parts["xl/workbook.xml"].replace(b"<sheets>", b'<workbookPr date1904="1"/><sheets>')
    write_parts(source, parts)
    model = import_xlsx(source, outputs={"literal": {"sheet": "Sheet1", "address": "A1"}}, backend=backend)
    before = model.to_dict()
    with pytest.raises(UnsupportedWorkbook, match="1904"):
        model.set_formula("Sheet1", "C1", "=DATE(2024,1,1)")
    assert model.to_dict() == before
    assert model.calculate()["outputs"] == {"literal": "hello"}
    output = export_xlsx(model, tmp_path / "preserved.xlsx")
    with zipfile.ZipFile(output) as archive:
        assert archive.read("xl/worksheets/sheet1.xml") == parts["xl/worksheets/sheet1.xml"]
    with Workbook.open(output) as workbook:
        assert workbook._uses_1904_date_system
    selected = import_xlsx(source, outputs={"formula": {"sheet": "Sheet1", "address": "B1"}}, backend=backend)
    assert selected.calculate()["diagnostics"]


def test_python_workflow_never_imports_native_in_a_fresh_process(tmp_path):
    program = textwrap.dedent('''
        import importlib.abc
        import json
        from pathlib import Path
        import sys

        class RejectNative(importlib.abc.MetaPathFinder):
            attempts = []
            def find_spec(self, fullname, path=None, target=None):
                if fullname == "workbook_forge._native":
                    self.attempts.append(fullname)
                    raise ImportError("native deliberately unavailable in independence test")
                return None

        blocker = RejectNative()
        sys.meta_path.insert(0, blocker)
        from workbook_forge.toolkit import WorkbookModel, operating_scenario
        from workbook_forge.expressions import CellReference, Expression
        from workbook_forge.xlsx import export_xlsx, import_xlsx

        model = WorkbookModel(["Data"])
        model.apply([{"sheet":"Data", "address":"A1", "value":2},
                     {"sheet":"Data", "address":"A2", "value":7},
                     {"sheet":"Data", "address":"B1", "formula":"=A1+$A$1"}])
        model.copy_formula("Data", "B1", "B2")
        assert model.calculate()["values"]["Data!B2"] == 9
        expression = Expression.reference(CellReference(1,1,column_absolute=True)) + Expression.literal(3)
        assert "$A2" in expression.copy(rows=1).formula
        scenario = operating_scenario()
        scenario.set_inputs({"unit_price":25})
        report = scenario.calculate(workers=2)
        assert report["outputs"]["profit"] == 3290
        document = scenario.to_dict()
        path = export_xlsx(scenario, Path(sys.argv[1]) / "pure-python.xlsx")
        extracted = import_xlsx(path, inputs=document["inputs"], outputs=document["outputs"])
        assert extracted.calculate()["outputs"] == report["outputs"]
        assert blocker.attempts == [], blocker.attempts
        assert "workbook_forge._native" not in sys.modules
        print(json.dumps({"profit":report["outputs"]["profit"],"native_import_attempts":blocker.attempts}))
    ''')
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "python")
    result = subprocess.run([sys.executable, "-c", program, str(tmp_path)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"profit": 3290, "native_import_attempts": []}


@pytest.mark.parametrize(("formula", "expected"), [
    (r'=REGEXTEST("K","\w",1)', False),
    (r'=REGEXTEST("É","\é",1)', False),
    (r'=REGEXTEST("aK","[A-Z]k",1)', True),
    (r'=REGEXTEST("K","[^a-z]",1)', True),
    (r'=REGEXTEST("x","(?",0)', {"error": "#VALUE!"}),
    (r'=REGEXTEST("ab","((a+))+")', {"error": "#VALUE!"}),
    (r'=REGEXEXTRACT("a","a*?",1)', {"error": "#VALUE!"}),
    (r'=REGEXREPLACE("a","a{1,2}?","x")', {"error": "#VALUE!"}),
])
def test_regex_ascii_case_and_repetition_profile(engine, formula, expected):
    document = _model({"A1": {"formula": formula}}, {"result": "A1"})
    assert _calculate(_session(engine, document))["outputs"]["result"] == expected


def test_text_scientific_large_exponent_midpoints(engine):
    cells = {
        "A1": {"formula": '=TEXT(1.675E57,"0.00E+00")'},
        "A2": {"formula": '=TEXT(1.715E57,"0.00E+00")'},
    }
    report = _calculate(_session(engine, _model(cells, {"a": "A1", "b": "A2"})))
    assert report["outputs"] == {"a": "1.68E+57", "b": "1.72E+57"}
