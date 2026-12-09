"""A rejected cell address says what is wrong with it.

The grid limits are Excel's published worksheet size: 16,384 columns (A to
XFD) and 1,048,576 rows. Codes and the stdout/stderr split are unchanged, and
because some of these messages are wrapped into workbook refusals whose code
is read from the text, the added words must not move that code.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from workbook_forge.agent import AgentWorkbook
from workbook_forge.expressions import a1_hint
from workbook_forge.python_engine import ToolkitError
from workbook_forge.toolkit import WorkbookModel, operating_scenario
from workbook_forge.workbook import UnsupportedWorkbook, _normal_address

ROOT = Path(__file__).resolve().parents[2]

CASES = [
    ("B0", " (rows start at 1)"),
    ("$B$0", " (rows start at 1)"),
    ("B", " (a cell needs a row number after its column, as in B1)"),
    ("9", " (a cell needs column letters before its row, as in A9)"),
    ("A1:B2", " (expected one cell such as B9, not a range)"),
    ("Data!A1", " (expected one cell such as B9; give the sheet name separately)"),
    (" B9", " (remove the spaces around the address)"),
    ("XFE1", " (the last column is XFD)"),
    ("ABCD1", " (the last column is XFD)"),
    ("B1048577", " (the last row is 1048576)"),
    ("B" + "9" * 5000, " (the last row is 1048576)"),
    ("B01", " (write the row without leading zeros, as in B1)"),
    ("R1C1", " (expected column letters then a row number, as in B9)"),
    ("", " (expected column letters then a row number, as in B9)"),
    (None, " (expected text such as B9)"),
]


@pytest.mark.parametrize(("address", "hint"), CASES)
def test_the_hint_names_the_mistake(address, hint):
    assert a1_hint(address) == hint


@pytest.mark.parametrize(("address", "hint"), CASES)
@pytest.mark.parametrize("prefix", ["invalid A1 cell reference: ", "cell reference is outside Excel worksheet bounds: "])
def test_the_hint_never_moves_a_phrase_table_code(prefix, address, hint):
    assert UnsupportedWorkbook(f"{prefix}{address}{hint}").code == UnsupportedWorkbook(f"{prefix}{address}").code


@pytest.mark.parametrize(
    ("address", "message"),
    [
        ("B0", "invalid A1 reference: B0 (rows start at 1)"),
        ("XFE1", "reference outside Excel grid: XFE1 (the last column is XFD)"),
        ("A1048577", "reference outside Excel grid: A1048577 (the last row is 1048576)"),
    ],
)
def test_toolkit_edits_explain_the_address(address, message):
    model = WorkbookModel(["Data"])
    with pytest.raises(ToolkitError) as raised:
        model.set_value("Data", address, 1)
    assert (raised.value.code, raised.value.message) == ("invalid_reference", message)
    assert model.revision == 0


def test_workbook_address_parser_explains_the_address():
    with pytest.raises(ValueError, match=r"^invalid A1 cell reference: B \(a cell needs a row number after its column, as in B1\)$"):
        _normal_address("B")
    with pytest.raises(ValueError, match=r"^cell reference is outside Excel worksheet bounds: XFE1 \(the last column is XFD\)$"):
        _normal_address("XFE1")


def test_agent_read_explains_a_bad_range(tmp_path):
    agent = AgentWorkbook(operating_scenario(), output_dir=tmp_path)
    assert agent.call("read", {"sheet": "Forecast", "range": "A1:B"})["error"] == {
        "code": "invalid_reference",
        "message": "invalid A1 cell reference: B (a cell needs a row number after its column, as in B1)",
    }
    assert agent.call("read", {"sheet": "Forecast", "range": "A1:B2:C3"})["error"] == {
        "code": "invalid_reference",
        "message": "range must be an A1 cell or rectangle, as in B9 or A1:C10",
    }


def test_cli_run_reports_a_bad_binding_address_on_stderr_only(tmp_path):
    source = tmp_path / "scenario.json"
    source.write_text(json.dumps(operating_scenario().to_dict()), encoding="utf-8")
    bindings = tmp_path / "bindings.json"
    bindings.write_text(json.dumps({"outputs": {"p": {"sheet": "Forecast", "address": "B0"}}}), encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(ROOT / "python"))
    result = subprocess.run(
        [sys.executable, "-m", "workbook_forge.cli", "run", str(source), "--bindings", str(bindings)],
        capture_output=True, env=env, timeout=60,
    )
    assert result.returncode == 1 and result.stdout == b""
    assert json.loads(result.stderr) == {
        "error": "invalid_reference: invalid A1 reference: B0 (rows start at 1)",
        "code": "invalid_reference",
    }
