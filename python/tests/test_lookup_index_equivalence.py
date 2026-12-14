"""Exact-match index results match the unindexed path (independent arithmetic)."""

from __future__ import annotations

from workbook_forge import ErrorValue, evaluate, evaluate_result
from workbook_forge.lookup_index import LookupCaches
from workbook_forge.toolkit import WorkbookModel


def _table(rows: int) -> dict[str, object]:
    cells: dict[str, object] = {}
    for index in range(1, rows + 1):
        cells[f"A{index}"] = f"K-{index}"
        cells[f"B{index}"] = float(index * 3)
        cells[f"C{index}"] = f"GL-{(index - 1) % 8 + 1}"
        cells[f"D{index}"] = float((index % 11) + 1)
    return cells


def test_indexed_and_unindexed_lookups_agree_on_hits_misses_and_errors():
    rows = 128
    cells = _table(rows)
    cells["A64"] = ErrorValue("#DIV/0!", "planted")
    formulas = [
        '=VLOOKUP("K-10",A1:B128,2,FALSE)',
        '=VLOOKUP("missing",A1:B128,2,FALSE)',
        '=VLOOKUP("K-90",A1:B128,2,FALSE)',  # after the planted error
        '=MATCH("K-10",A1:A128,0)',
        '=XLOOKUP("K-10",A1:A128,B1:B128)',
        # Reverse search hits the planted error at A64 before K-10.
        '=XLOOKUP("K-10",A1:A128,B1:B128,,,-1)',
        '=SUMIF(C1:C128,"GL-3",D1:D128)',
        '=COUNTIF(C1:C128,"GL-3")',
        '=SUMIFS(D1:D128,C1:C128,"GL-3")',
        '=COUNTIFS(C1:C128,"GL-3")',
        '=INDEX(B1:B128,MATCH("K-10",A1:A128,0))',
        # Clean reverse search on a prefix before the planted error.
        '=XLOOKUP("K-10",A1:A50,B1:B50,,,-1)',
    ]
    expected = {
        formulas[0]: 30.0,
        # Missing key still walks past the planted error cell at A64.
        formulas[1]: ErrorValue("#DIV/0!", "planted"),
        # Forward exact VLOOKUP returns the planted error before K-90.
        formulas[2]: ErrorValue("#DIV/0!", "planted"),
        formulas[3]: 10,
        formulas[4]: 30.0,
        formulas[5]: ErrorValue("#DIV/0!", "planted"),
        formulas[6]: sum(
            float((i % 11) + 1) for i in range(1, rows + 1) if (i - 1) % 8 + 1 == 3
        ),
        formulas[7]: sum(1 for i in range(1, rows + 1) if (i - 1) % 8 + 1 == 3),
        formulas[8]: sum(
            float((i % 11) + 1) for i in range(1, rows + 1) if (i - 1) % 8 + 1 == 3
        ),
        formulas[9]: sum(1 for i in range(1, rows + 1) if (i - 1) % 8 + 1 == 3),
        formulas[10]: 30.0,
        formulas[11]: 30.0,
    }
    on = LookupCaches(enabled=True)
    off = LookupCaches(enabled=False)
    for formula, want in expected.items():
        got_on = evaluate_result(formula, cells, lookup_caches=on)
        got_off = evaluate_result(formula, cells, lookup_caches=off)
        assert got_on == got_off, formula
        if isinstance(want, ErrorValue):
            assert isinstance(got_on, ErrorValue) and got_on.code == want.code, formula
        else:
            assert got_on == want, formula


def test_workbook_edit_invalidates_indexed_range_results():
    rows = 200
    accounts = {i: f"GL-{(i - 1) % 5 + 1}" for i in range(1, rows + 1)}
    accounts[1] = "K"
    amounts = {i: float(i) for i in range(1, rows + 1)}
    data = {f"A{i}": {"value": accounts[i]} for i in range(1, rows + 1)}
    data.update({f"B{i}": {"value": amounts[i]} for i in range(1, rows + 1)})
    summary = {
        "A1": {"value": "GL-1"},
        "B1": {"formula": f"=SUMIF(Data!A$1:A${rows},A1,Data!B$1:B${rows})"},
        "C1": {"formula": f'=VLOOKUP("K",Data!A$1:B${rows},2,FALSE)'},
    }

    def sum_gl1() -> float:
        return sum(amounts[i] for i in range(1, rows + 1) if accounts[i] == "GL-1")

    model = WorkbookModel(
        document={
            "schema_version": 1,
            "sheets": [
                {"id": "s1", "name": "Data", "cells": data, "column_widths": {}},
                {"id": "s2", "name": "Summary", "cells": summary, "column_widths": {}},
            ],
            "inputs": {},
            "outputs": {},
        }
    )
    first = model.calculate()
    assert first.get("diagnostics") in (None, [])
    assert first["values"]["Summary!B1"] == sum_gl1()
    assert first["values"]["Summary!C1"] == 1.0

    amounts[1] = 1000.0
    model.set_value("Data", "B1", 1000.0)
    second = model.calculate()
    assert second.get("diagnostics") in (None, [])
    assert second["values"]["Summary!C1"] == 1000.0
    assert second["values"]["Summary!B1"] == sum_gl1()

    accounts[2] = "GL-1"
    model.set_value("Data", "A2", "GL-1")
    third = model.calculate()
    assert third["values"]["Summary!B1"] == sum_gl1()


def test_wildcard_exact_match_still_scans():
    cells = {f"A{i}": f"alpha{i}" for i in range(1, 80)}
    cells.update({f"B{i}": float(i) for i in range(1, 80)})
    on = LookupCaches(enabled=True)
    off = LookupCaches(enabled=False)
    formula = '=VLOOKUP("alpha?0",A1:B79,2,FALSE)'
    assert evaluate_result(formula, cells, lookup_caches=on) == evaluate_result(
        formula, cells, lookup_caches=off
    )
    assert evaluate(formula, cells, lookup_caches=on) == 10.0


def test_blank_and_empty_string_stay_distinct_indexed_and_linear():
    """Blank (None) and \"\" must not share an index key (linear keeps them apart)."""
    cells: dict[str, object] = {}
    for index in range(1, 81):
        cells[f"A{index}"] = f"K-{index}"
        cells[f"B{index}"] = float(index) + 0.5
    cells["A12"] = None
    cells["A13"] = ""
    cells["Z1"] = None  # blank lookup value
    on = LookupCaches(enabled=True)
    off = LookupCaches(enabled=False)
    cases = [
        ('=VLOOKUP("",A1:B80,2,FALSE)', 13.5),
        ("=VLOOKUP(Z1,A1:B80,2,FALSE)", 12.5),
        ('=MATCH("",A1:A80,0)', 13),
        ("=MATCH(Z1,A1:A80,0)", 12),
        ('=XLOOKUP("",A1:A80,B1:B80)', 13.5),
        ("=XLOOKUP(Z1,A1:A80,B1:B80)", 12.5),
    ]
    for formula, want in cases:
        got_on = evaluate_result(formula, cells, lookup_caches=on)
        got_off = evaluate_result(formula, cells, lookup_caches=off)
        assert got_on == got_off == want, formula


def test_signed_zero_and_non_ascii_casefold_indexed_and_linear():
    """-0.0 equals 0.0; Unicode case fold matches linear exact text compare."""
    cells: dict[str, object] = {}
    for index in range(1, 81):
        cells[f"A{index}"] = f"K-{index}"
        cells[f"B{index}"] = float(index) + 0.5
    cells["A25"] = "CAFÉ"
    cells["A40"] = -0.0
    on = LookupCaches(enabled=True)
    off = LookupCaches(enabled=False)
    cases = [
        ('=VLOOKUP("café",A1:B80,2,FALSE)', 25.5),
        ('=MATCH("café",A1:A80,0)', 25),
        ("=VLOOKUP(0,A1:B80,2,FALSE)", 40.5),
        ("=MATCH(0,A1:A80,0)", 40),
        ("=XLOOKUP(0,A1:A80,B1:B80)", 40.5),
        ('=XLOOKUP("café",A1:A80,B1:B80)', 25.5),
    ]
    for formula, want in cases:
        got_on = evaluate_result(formula, cells, lookup_caches=on)
        got_off = evaluate_result(formula, cells, lookup_caches=off)
        assert got_on == got_off == want, formula
