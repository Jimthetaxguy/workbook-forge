"""Misspelled request vocabulary is answered with the names that exist.

Agent operations, argument and request properties, extraction pattern IDs and
bindings-file keys name the closest valid name. Codes and the stdout/stderr
split are unchanged. Each expected suggestion
follows from the spelling alone: one letter added, dropped or doubled.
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
from workbook_forge.toolkit import operating_scenario
from workbook_forge.xlsx import export_xlsx

ROOT = Path(__file__).resolve().parents[2]
OPERATIONS = "calculate, describe, discover, edit, explain, export, preview_inputs, read, set_inputs"


def _cli(*arguments: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(ROOT / "python"))
    return subprocess.run(
        [sys.executable, "-m", "workbook_forge.cli", *arguments], capture_output=True, env=env, timeout=60, cwd=cwd,
    )


def _refused(result: subprocess.CompletedProcess) -> dict:
    assert result.returncode == 1 and result.stdout == b""
    return json.loads(result.stderr)


@pytest.fixture
def agent(tmp_path):
    return AgentWorkbook(operating_scenario(), output_dir=tmp_path)


def test_unknown_operation_lists_the_operations_without_repeating_the_name(agent):
    response = agent.call("discoverr")
    assert response["operation"] == "discoverr"
    assert response["error"] == {
        "code": "unknown_operation",
        "message": f"unknown operation (did you mean discover?); valid operations: {OPERATIONS}",
    }
    assert agent.call("run_shell")["error"] == {
        "code": "unknown_operation", "message": f"unknown operation; valid operations: {OPERATIONS}",
    }


def test_unknown_argument_properties_name_the_valid_ones(agent):
    assert agent.call("read", {"sheet": "Forecast", "rang": "A1"})["error"] == {
        "code": "invalid_request",
        "message": "unknown argument properties: rang (did you mean range?); valid properties: expected_revision, limit, offset, output, range, sheet",
    }
    assert agent.call("describe", {"x": 1})["error"] == {
        "code": "invalid_request", "message": "unknown argument properties: x; this operation takes no arguments",
    }
    edit = agent.call("edit", {"edits": [{"sheet": "Forecast", "adress": "A1", "value": 1}], "expected_revision": 0})
    assert edit["error"] == {
        "code": "invalid_request",
        "message": "unknown argument properties: adress (did you mean address?); valid properties: address, formula, sheet, style, value",
    }
    assert agent.revision == 0


def test_unknown_request_properties_name_the_valid_ones(agent):
    response = agent.handle({"operation": "describe", "argument": {}})
    assert response["error"] == {
        "code": "invalid_request", "message": "unknown request properties; valid properties: arguments, id, operation",
    }


def test_unknown_pattern_id_suggests_the_pattern(tmp_path):
    path = export_xlsx(operating_scenario(), tmp_path / "scenario.xlsx")
    known = "cell, formula, defined_name, table, table_column, table_formula, validation, merged_range, shared_string, column"
    with pytest.raises(ValueError) as raised:
        extract_xlsx(path, patterns=["cell", "formulas"])
    assert str(raised.value) == f"unknown pattern ID 'formulas' (did you mean formula?); known IDs: {known}"
    with pytest.raises(ValueError) as raised:
        extract_xlsx(path, patterns=["formulas", "cels"])
    assert str(raised.value) == f"unknown pattern ID 'formulas', 'cels'; known IDs: {known}"


def test_bindings_file_key_suggests_the_valid_key(tmp_path):
    source = tmp_path / "scenario.json"
    source.write_text(json.dumps(operating_scenario().to_dict()), encoding="utf-8")
    bindings = tmp_path / "bindings.json"
    bindings.write_text(json.dumps({"input": {}}), encoding="utf-8")
    expected = {"error": "bindings accept only inputs and outputs; unknown key input (did you mean inputs?)"}
    assert _refused(_cli("run", str(source), "--bindings", str(bindings))) == expected
    canonical = ROOT / "fixtures/operating-scenario.workbook.json"
    assert _refused(_cli("calculate", str(canonical), "--bindings", str(bindings))) == expected
