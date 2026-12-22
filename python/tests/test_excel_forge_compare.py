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
    # Excel's parser accepts the storage spelling of a function name.
    '=_xlfn.WEBSERVICE("https://example.com")',
    "=_xlfn._xlws.FILTERXML(1,2)",
    # LAMBDA helpers take a function as a value, with no parenthesis after its name.
    '=MAP({"https://example.com"},WEBSERVICE)',
    '=LET(w,WEBSERVICE,w("https://example.com"))',
    # A workbook link written without brackets, and a reference built from text at run time.
    "=Budget.xlsx!Total",
    "='Budget.xlsm'!Total",
    '=INDIRECT(CHAR(91)&"Budget.xlsx"&CHAR(93)&"Sheet1!A1")',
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


def test_empty_filter_is_read_as_calc_and_agrees_with_forge(tmp_path):
    path = tmp_path / "saved.xlsx"
    formula = "FILTER(A1:A3,A1:A3&gt;5)"
    _saved_workbook(path, f'<row r="1"><c r="F1" t="e" cm="1" vm="1"><f t="array" ref="F1">{formula}</f><v>#VALUE!</v></c></row>')
    rich = 'xmlns="http://schemas.microsoft.com/office/spreadsheetml/2017/richdata"'
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("xl/metadata.xml", f'<metadata xmlns="{oracle.MAIN}"><metadataTypes><metadataType name="XLRICHVALUE"/></metadataTypes>'
                         f'<futureMetadata name="XLRICHVALUE"><bk><extLst><ext><rvb {rich} i="0"/></ext></extLst></bk></futureMetadata>'
                         '<valueMetadata><bk><rc t="1" v="0"/></bk></valueMetadata></metadata>')
        archive.writestr("xl/richData/rdrichvalue.xml", f'<rvData {rich}><rv s="0"><v>13</v><v>3</v></rv></rvData>')
        archive.writestr("xl/richData/rdrichvaluestructure.xml",
                         f'<rvStructures {rich}><s t="_error"><k n="errorType" t="i"/><k n="subType" t="i"/></s></rvStructures>')
    case = {"id": "filter", "formula": "=FILTER(A1:A3,A1:A3>5)"}
    excel = compare.read_saved_results(path, [case], "dynamic")["filter"]
    assert excel["cells"] == [[{"type": "error", "value": "#CALC!"}]]
    forge = {"python": compare.forge_result(compare.forge_engines()["python"], {**case, "setup_cells": {"A1": 1, "A2": 2, "A3": 3}})}
    assert compare.compare_case(case, excel, forge, "dynamic") == {"python": "agree"}
    # The web results were read from cell values alone, so they are compared in that form.
    assert compare._as_saved(excel["cells"]) == [[{"type": "error", "value": "#VALUE!"}]]
    plain = [[{"type": "error", "value": "#N/A"}, {"type": "number", "value": 1.0}]]
    assert compare._as_saved(plain) == plain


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
    # Forge marks errors; a plain "#N/A" string is the text ="#N/A" returns.
    assert compare._typed({"error": "#N/A"}) == {"type": "error", "value": "#N/A"}
    assert compare._typed("#N/A") == {"type": "text", "value": "#N/A"}
    # Case files and the Excel web results write an error as its bare name.
    assert compare._authored("#N/A") == {"type": "error", "value": "#N/A"}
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


def _fake_excel(monkeypatch, entered, saved):
    """Stand in for osascript and the saved workbook, so the observed path runs without Excel."""
    class Done:
        returncode = 0
        stderr = ""
        stdout = ("excel_version=16.0\ncalculation_version=1\ndate_1904=false\n"
                  "precision_as_displayed=false\nowned_workbook_closed=true\nENTERED\n"
                  + "".join(f"{sheet}\t{formula}\n" for sheet, formula in entered.items()))
    # run_compare only drives Excel on macOS; stand in for that too, so the
    # observed path also runs on Linux.
    monkeypatch.setattr(compare.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(compare.subprocess, "run", lambda *a, **k: Done())
    monkeypatch.setattr(compare, "read_saved_results", lambda path, cases, mode: {
        case["id"]: dict(saved[case["id"]]) for case in cases})
    monkeypatch.setattr(compare, "_bundle_version", lambda: "16.0 (test)")
    monkeypatch.setattr(compare, "forge_provenance", lambda: {"version": None, "commit": "abc"})


def _saved(value, unchanged=True):
    return {"inputs_unchanged": unchanged, "saved_formula": None, "array_ref": None,
            "dynamic_array": False, "cells": [[value]]}


def test_observed_run_judges_acceptance_by_the_placeholder_not_the_text(tmp_path, monkeypatch):
    cases = [_case(id="normalized", formula="=SUM(A1:A2)+.5"),
             _case(id="refused", formula="=SUM(A1:A2"),
             _case(id="moved", formula="=A1")]
    three_and_half = {"type": "number", "value": 3.5}
    _fake_excel(monkeypatch,
                {"c001": "=SUM(A1:A2)+0.5", "c002": "=0." + compare.PLACEHOLDER, "c003": "=A1"},
                {"normalized": _saved(three_and_half), "refused": _saved({"type": "number", "value": 0.9}),
                 "moved": _saved({"type": "number", "value": 1.0}, unchanged=False)})
    _, receipt = compare.run_compare(cases, tmp_path, mode="dynamic", run_excel=True)
    by_id = {item["id"]: item for item in receipt["results"]}
    # Excel rewrote .5 as 0.5: still accepted, and Forge's 3.5 agrees.
    assert by_id["normalized"]["excel"]["formula_accepted"]
    assert not by_id["normalized"]["excel"]["formula_text_matches"]
    assert set(by_id["normalized"]["verdict"].values()) == {"agree"}
    assert set(by_id["refused"]["verdict"].values()) <= {"both_reject", "excel_rejected_formula"}
    assert set(by_id["moved"]["verdict"].values()) == {"excel_inputs_changed"}
    assert receipt["status"] == "failed" and receipt["cases_with_changed_inputs"] == ["moved"]
    assert receipt["safety"]["global_settings_written"] is True


def test_metadata_without_a_close_confirmation_is_refused():
    with pytest.raises(ValueError, match="owned_workbook_closed"):
        compare.parse_script_output("excel_version=1\ncalculation_version=1\ndate_1904=false\n"
                                    "precision_as_displayed=false\nENTERED\n")


def _receipt(mode, verdicts, excel_value, forge_value=3.0):
    cells = [[{"type": "number", "value": excel_value}]] if excel_value is not None else None
    return {
        "mode": mode, "recorded_at_utc": "2026-12-20T00:00:00+00:00",
        "os": {"macos_version": "27.2"}, "forge": {"commit": "abc"},
        "excel": {"app_bundle_version": "16.0 (test)", "calculation_version": "1"},
        "results": [{
            "id": case_id, "formula": "=X()", "setup_cells": {}, "source": {"kind": "builtin"},
            "excel": {"cells": cells, "saved_formula": None, "dynamic_array": False},
            "forge": {"python": {"status": "value", "cells": [[{"type": "number", "value": forge_value}]]}},
            "verdict": {"python": verdict},
        } for case_id, verdict in verdicts.items()],
    }


def test_fixture_merge_keeps_other_keys_and_labels_only_real_agreement(tmp_path):
    fixture = tmp_path / "cases.json"
    fixture.write_text(json.dumps({"schema_version": 1, "cases": [{"id": "kept"}]}))
    compare.update_fixture(fixture, [
        _receipt("dynamic", {"a": "disagree", "b": "disagree"}, 4.0),
        _receipt("legacy", {"a": "agree", "b": "excel_rejected_formula"}, 3.0),
    ], tmp_path / "outside")
    data = json.loads(fixture.read_text())
    assert data["cases"] == [{"id": "kept"}]
    entries = {entry["id"]: entry for entry in data["excel_forge_conflicts"]["cases"]}
    assert entries["a"]["excel"] == {"dynamic": "4", "legacy": "3 (agrees)"}
    assert entries["b"]["excel"]["legacy"] == "3 (excel_rejected_formula)"
    assert entries["a"]["conflict_in"] == ["dynamic"]
    # A folder outside the checkout is not written into a committed file.
    assert "receipts" not in data["excel_forge_conflicts"]["observed_with"]


def test_fixture_merge_keeps_conflicts_a_later_run_did_not_observe(tmp_path):
    fixture = tmp_path / "cases.json"
    fixture.write_text("{}")
    compare.update_fixture(fixture, [_receipt("dynamic", {"a": "disagree", "b": "disagree"}, 4.0),
                                     _receipt("legacy", {"a": "disagree"}, 4.0)], None)
    first = fixture.read_text()
    # A later legacy-only run that sees "a" agree drops legacy from it but keeps both dynamic conflicts.
    compare.update_fixture(fixture, [_receipt("legacy", {"a": "agree"}, 3.0)], None)
    entries = {entry["id"]: entry for entry in json.loads(fixture.read_text())["excel_forge_conflicts"]["cases"]}
    assert set(entries) == {"a", "b"}
    assert entries["a"]["conflict_in"] == ["dynamic"] and entries["a"]["excel"]["legacy"] == "3 (agrees)"
    # Resolving the last conflicting mode removes the case.
    compare.update_fixture(fixture, [_receipt("dynamic", {"a": "agree"}, 3.0)], None)
    entries = {entry["id"] for entry in json.loads(fixture.read_text())["excel_forge_conflicts"]["cases"]}
    assert entries == {"b"}
    # The same receipts twice give the same file.
    fixture.write_text("{}")
    for _ in range(2):
        compare.update_fixture(fixture, [_receipt("dynamic", {"a": "disagree", "b": "disagree"}, 4.0),
                                         _receipt("legacy", {"a": "disagree"}, 4.0)], None)
    assert fixture.read_text() == first
