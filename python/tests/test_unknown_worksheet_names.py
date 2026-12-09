"""An unknown worksheet name is answered with the worksheets that exist.

Request errors (a binding, an agent read or edit, an extraction filter, the
workbook reader) list the worksheets and the closest one. A canonical formula's
reference to a missing sheet is a per-cell diagnostic, so it carries only the
closest name; the toolkit's is left as it was. Codes and the stdout/stderr split are unchanged. Each expected
suggestion follows from the spelling alone: one letter dropped or the case
changed from a single sheet name.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from workbook_forge.agent import AgentWorkbook
from workbook_forge.extraction import extract_xlsx
from workbook_forge.model import calculate, hydrate
from workbook_forge.python_engine import ToolkitError
from workbook_forge.toolkit import WorkbookModel, operating_scenario
from workbook_forge.workbook import UnsupportedWorkbook, Workbook
from workbook_forge.xlsx import export_xlsx

ROOT = Path(__file__).resolve().parents[2]
SCENARIO_SHEETS = "Assumptions, Forecast"


def _cli(*arguments: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(ROOT / "python"))
    return subprocess.run(
        [sys.executable, "-m", "workbook_forge.cli", *arguments], capture_output=True, env=env, timeout=60,
    )


@pytest.fixture
def scenario_xlsx(tmp_path):
    return export_xlsx(operating_scenario(), tmp_path / "scenario.xlsx")


def test_binding_to_a_missing_sheet_lists_the_worksheets():
    document = operating_scenario().to_dict()
    document["outputs"] = {"p": {"sheet": "Forcast", "address": "B9"}}
    with pytest.raises(ToolkitError) as raised:
        WorkbookModel(document=document)
    assert raised.value.code == "invalid_reference"
    assert raised.value.message == f"unknown worksheet Forcast (did you mean Forecast?); valid worksheets: {SCENARIO_SHEETS}"


def test_an_edit_to_a_missing_sheet_with_nothing_close_lists_only():
    model = WorkbookModel(["Data", "Summary"])
    with pytest.raises(ToolkitError) as raised:
        model.set_value("Q4", "A1", 1)
    assert raised.value.message == "unknown worksheet Q4; valid worksheets: Data, Summary"


def test_a_toolkit_formula_reference_diagnostic_is_unchanged(tmp_path):
    # The export refusal joins these messages and reads its code from the text,
    # so a suggested sheet name could move that code.
    model = WorkbookModel(["Data", "Summary"], outputs={"o": {"sheet": "Data", "address": "A1"}})
    model.set_formula("Data", "A1", "=Dta!B1+1")
    assert model.calculate()["diagnostics"] == [
        {"code": "invalid_reference", "message": "unknown worksheet Dta", "sheet": "Data", "address": "A1"}
    ]
    with pytest.raises(UnsupportedWorkbook) as raised:
        export_xlsx(model, tmp_path / "out.xlsx")
    assert (raised.value.code, str(raised.value)) == (
        "calculation_diagnostics", "cannot export calculation diagnostics: unknown worksheet Dta",
    )


def test_canonical_formula_reference_diagnostic_carries_only_the_suggestion():
    document = json.loads((ROOT / "fixtures/operating-scenario.workbook.json").read_text(encoding="utf-8"))
    sheet = document["sheets"][0]
    sheet["cells"]["Z1"] = {
        "address": "Z1", "value": None, "data_type": "blank",
        "formula": {"expression": "=Forcast!B2+1", "dependencies": [], "result": None},
    }
    diagnostics = [item for item in calculate(hydrate(json.dumps(document))).diagnostics if item.address == "Z1"]
    assert [(item.code, item.message) for item in diagnostics] == [
        ("invalid_reference", "unknown worksheet Forcast (did you mean Forecast?)")
    ]


def test_agent_read_and_edit_list_the_worksheets(tmp_path):
    agent = AgentWorkbook(operating_scenario(), output_dir=tmp_path)
    read = agent.call("read", {"sheet": "Forcast"})
    assert read["error"] == {
        "code": "invalid_reference",
        "message": f"unknown worksheet Forcast (did you mean Forecast?); valid worksheets: {SCENARIO_SHEETS}",
    }
    edit = agent.call("edit", {"edits": [{"sheet": "assumption", "address": "A1", "value": 1}], "expected_revision": 0})
    assert edit["error"] == {
        "code": "invalid_reference",
        "message": f"unknown worksheet assumption (did you mean Assumptions?); valid worksheets: {SCENARIO_SHEETS}",
    }
    assert agent.revision == 0


def test_extraction_sheet_filter_lists_the_worksheets(scenario_xlsx):
    with pytest.raises(ValueError, match=r"^unknown worksheet: Forcast \(did you mean Forecast\?\); valid worksheets: Assumptions, Forecast$"):
        extract_xlsx(scenario_xlsx, sheet="Forcast")


def test_workbook_reader_lists_the_worksheets(scenario_xlsx):
    with Workbook.open(scenario_xlsx) as workbook:
        with pytest.raises(KeyError) as raised:
            workbook.get("Forcast", "A1")
    assert raised.value.args == (f"unknown worksheet: Forcast (did you mean Forecast?); valid worksheets: {SCENARIO_SHEETS}",)


def test_legacy_formula_refusal_keeps_its_code_whatever_the_sheet_names(tmp_path):
    # The suggested name contains "1904", a phrase of date_1904_unsupported.
    model = WorkbookModel(["Reports 1904", "Data"], outputs={"kept": {"sheet": "Data", "address": "B1"}})
    model.set_value("Data", "B1", 1)
    model.set_formula("Data", "A1", "=Report!B1")
    path = export_xlsx(model, tmp_path / "macros.xlsx")
    with Workbook.open(path) as workbook:
        with pytest.raises(UnsupportedWorkbook) as raised:
            workbook.calculate_cells_to(tmp_path / "out.xlsx", ["Data!A1"])
    assert raised.value.code == "formula_unsupported"
    assert str(raised.value) == (
        "formula references unknown worksheet 'Report' at Data!A1 (did you mean Reports 1904?); valid worksheets: Data, Reports 1904"
    )


def test_cli_extract_and_run_report_on_stderr_only(scenario_xlsx, tmp_path):
    extracted = _cli("extract", str(scenario_xlsx), "--sheet", "forecst")
    assert extracted.returncode == 1 and extracted.stdout == b""
    assert json.loads(extracted.stderr) == {
        "error": f"unknown worksheet: forecst (did you mean Forecast?); valid worksheets: {SCENARIO_SHEETS}"
    }
    bindings = tmp_path / "bindings.json"
    bindings.write_text(json.dumps({"outputs": {"p": {"sheet": "Forcast", "address": "B9"}}}), encoding="utf-8")
    run = _cli("run", str(scenario_xlsx), "--bindings", str(bindings))
    assert run.returncode == 1 and run.stdout == b""
    assert json.loads(run.stderr) == {
        "error": f"invalid_reference: unknown worksheet Forcast (did you mean Forecast?); valid worksheets: {SCENARIO_SHEETS}",
        "code": "invalid_reference",
    }
