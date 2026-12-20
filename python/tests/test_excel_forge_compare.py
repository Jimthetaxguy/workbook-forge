"""Contract tests for the Excel-vs-Forge comparison harness.

None of these runs Excel or claims anything about Excel's results; the
observed receipts under receipts/ are the evidence.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("excel_forge_compare", ROOT / "tools" / "excel_forge_compare.py")
compare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compare)
oracle = compare.oracle


def _case(**overrides):
    case = {"id": "case_one", "formula": "=SUM(A1:A2)", "setup_cells": {"A1": 1, "A2": 2}}
    case.update(overrides)
    return case


def test_builtin_cases_validate_and_include_the_index_row_case():
    compare.validate_cases([dict(case) for case in compare.BUILTIN_CASES])
    assert any(case["formula"] == "=INDEX({1,2;3,4},2)" for case in compare.BUILTIN_CASES)


@pytest.mark.parametrize("formula", [
    '=WEBSERVICE("https://example.com")',
    '=CELL("filename")',
    "=INFO(\"directory\")",
    "=[Book1.xlsx]Sheet1!A1",
    "=SUM(A1)\n",
])
def test_cases_that_reach_outside_the_workbook_are_refused(formula):
    with pytest.raises(ValueError):
        compare.validate_cases([_case(formula=formula)])


def test_function_names_inside_strings_do_not_count():
    compare.validate_cases([_case(formula='=LEN("WEBSERVICE(x)")')])


def test_case_validation_refuses_duplicates_collisions_and_the_placeholder():
    with pytest.raises(ValueError, match="duplicate"):
        compare.validate_cases([_case(), _case()])
    with pytest.raises(ValueError, match="collides"):
        compare.validate_cases([_case(setup_cells={"F1": 3})])
    with pytest.raises(ValueError, match="placeholder"):
        compare.validate_cases([_case(setup_cells={"A1": float("0." + compare.PLACEHOLDER)})])


def test_workbook_holds_inputs_only_with_typed_error_constants(tmp_path):
    cases = [_case(setup_cells={"A1": 1, "A2": "#N/A", "A3": "text", "A4": True, "A5": "=A1+1"})]
    path = tmp_path / "cases.xlsx"
    compare.write_case_workbook(path, cases)
    with zipfile.ZipFile(path) as archive:
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        names = archive.namelist()
    cells = {node.get("r"): node for node in sheet.iter(oracle._q("c"))}
    assert sheet.find(f".//{oracle._q('f')}") is None, "formulas are entered by Excel, never written"
    assert cells["A2"].get("t") == "e" and cells["A2"].findtext(oracle._q("v")) == "#N/A"
    assert cells["A3"].get("t") == "inlineStr" and cells["A4"].get("t") == "b"
    assert "A5" not in cells and "F1" not in cells
    assert all("externalLink" not in name and "vba" not in name for name in names)


def test_script_enters_formulas_through_excel_and_stays_in_its_own_workbook():
    cases = [_case(), _case(id="arr", formula="=TRANSPOSE(A1:B1)", check_range="A30:A31", setup_cells={"A1": 1, "B1": None})]
    dynamic = compare.build_compare_applescript(cases, "dynamic")
    legacy = compare.build_compare_applescript(cases, "legacy")
    assert "formula version using formula2" in dynamic
    assert f'"=0.{compare.PLACEHOLDER}"' in dynamic
    assert 'set formula array of range "A30:A31"' in legacy
    assert "formula2" not in legacy
    for script in (dynamic, legacy):
        assert "calculate full" not in script, "a full calculation would touch the user's open workbooks"
        assert "calculate (used range of worksheet" in script
        assert "close targetBook saving no" in script
        assert "(character id 9)" in script, "`tab` inside the Excel tell block is an Excel term"


def _saved_workbook(path: Path, sheet_xml: str) -> None:
    main = oracle.MAIN
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/workbook.xml", f'<workbook xmlns="{main}" xmlns:r="{oracle.REL}"><sheets>'
                         '<sheet name="c001" sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{oracle.PACKAGE_REL}">'
                         '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        archive.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{main}"><sheetData>{sheet_xml}</sheetData></worksheet>')


def test_saved_spill_is_read_as_a_grid_and_compared_by_mode(tmp_path):
    path = tmp_path / "saved.xlsx"
    _saved_workbook(path, '<row r="1"><c r="F1" cm="1"><f t="array" ref="F1:G1">INDEX({1,2;3,4},2)</f><v>3</v></c>'
                          '<c r="G1"><v>4</v></c></row>')
    case = {"id": "INDEX_array_constant_row", "formula": "=INDEX({1,2;3,4},2)", "setup_cells": {}}
    excel = compare.read_saved_results(path, [case], "dynamic")[case["id"]]
    assert excel["dynamic_array"] and excel["array_ref"] == "F1:G1"
    assert compare.describe(excel["cells"]) == "{3,4}"
    forge = {"python": {"status": "value", "cells": [[{"type": "number", "value": 3.0}]]}}
    assert compare.compare_case(case, excel, forge, "dynamic") == {"python": "disagree"}
    legacy = {"cells": [[{"type": "number", "value": 3.0}]]}
    assert compare.compare_case(case, legacy, forge, "legacy") == {"python": "agree"}


def test_changed_inputs_are_detected(tmp_path):
    path = tmp_path / "saved.xlsx"
    # Range.Replace on one cell searches the whole sheet: an input that held
    # the placeholder's digits would come back rewritten.
    _saved_workbook(path, '<row r="1"><c r="F1"><f>A3</f><v>1</v></c></row>'
                          '<row r="3"><c r="A3" t="str"><v>396SUM9</v></c></row>')
    case = {"id": "c", "formula": "=A3", "setup_cells": {"A3": 39679}}
    excel = compare.read_saved_results(path, [case], "dynamic")["c"]
    assert not excel["inputs_unchanged"] and excel["changed_inputs"] == ["A3"]


def test_typed_comparison_rules():
    eq = compare.scalar_equal
    assert eq({"type": "blank"}, {"type": "text", "value": ""})
    assert not eq({"type": "number", "value": 1.0}, {"type": "boolean", "value": True})
    assert eq({"type": "number", "value": 1.0}, {"type": "number", "value": 1.0 + 1e-12})
    assert not eq({"type": "number", "value": 0.692951913}, {"type": "number", "value": 0.692951912})
    assert compare._typed("#N/A") == {"type": "error", "value": "#N/A"}
    one, two = {"type": "number", "value": 1.0}, {"type": "number", "value": 2.0}
    na = {"type": "error", "value": "#N/A"}
    # A single row broadcasts down; past the end of a longer result is #N/A.
    assert compare._fit([[one, two]], 2, 1) == [[one], [one]]
    assert compare._fit([[one], [two]], 3, 1) == [[one], [two], [na]]


def test_prepared_run_sends_no_apple_events_and_compares_forge(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("a prepared run must not start osascript")
    monkeypatch.setattr(compare.subprocess, "run", unexpected)
    monkeypatch.setattr(compare, "forge_provenance", lambda: {"version": None, "commit": None})
    path, receipt = compare.run_compare([_case()], tmp_path, mode="dynamic")
    assert receipt["status"] == "prepared" and "excel" not in receipt
    result = receipt["results"][0]
    assert result["forge"]["python"]["status"] == "value"
    assert compare.describe(result["forge"]["python"]["cells"]) == "3"
    assert result["verdict"]["python"] == "excel_not_observed"
    text = path.read_text(encoding="utf-8")
    assert str(tmp_path) not in text, "receipts carry names, not local paths"


def test_evals_cases_keep_the_web_value_and_scoreboard_status(tmp_path):
    vendor = tmp_path / "vendor/spreadsheet-compat"
    (vendor / "data/tests").mkdir(parents=True)
    (vendor / "results").mkdir()
    (tmp_path / "reports/spreadsheet-compat").mkdir(parents=True)
    (vendor / "data/tests/POWER.json").write_text(json.dumps({"function": "POWER", "cases": [
        {"id": "POWER_zero_to_zero", "formula": "=POWER(0,0)", "expected": "#NUM!"},
        {"id": "POWER_ok", "formula": "=POWER(2,3)", "expected": 8}]}))
    (vendor / "results/excel-web.json").write_text(json.dumps({"function_results": {"POWER": {
        "POWER_zero_to_zero": {"value": None, "error": "#NUM!", "range_values": None}}}}))
    (tmp_path / "reports/spreadsheet-compat/scoreboard.json").write_text(json.dumps({
        "generated_at": "2026-12-18", "mismatches": [
            {"case": "POWER_zero_to_zero", "engine": "python", "status": "mismatch"},
            {"case": "POWER_zero_to_zero", "engine": "rust", "status": "mismatch"}]}))
    cases = compare.cases_from_evals(tmp_path)
    assert [case["id"] for case in cases] == ["POWER_zero_to_zero"]
    assert cases[0]["excel_web"] == [[{"type": "error", "value": "#NUM!"}]]
    assert cases[0]["source"]["scoreboard_status"] == {"python": "mismatch", "rust": "mismatch"}
