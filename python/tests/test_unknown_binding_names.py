"""An unknown input or output name is answered with the names that exist.

The error code and the stderr/stdout split stay as they were; only the message
grows. Each expected suggestion follows from the spelling alone: a name that
differs only in letter case, or by one or two letters from a single declared
name, and nothing for a name that shares no letters with any declared name.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from workbook_forge.agent import AgentWorkbook
from workbook_forge.model import ModelError, hydrate, with_input
from workbook_forge.python_engine import ToolkitError
from workbook_forge.suggest import MAX_LISTED_NAMES, closest_name, unknown_name_hint
from workbook_forge.toolkit import WorkbookModel, operating_scenario

ROOT = Path(__file__).resolve().parents[2]
SCENARIO_INPUTS = "fixed_cost, unit_cost, unit_price"
SCENARIO_OUTPUTS = "break_even_units, profit, revenue"


def _cli(*arguments: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(ROOT / "python"))
    return subprocess.run(
        [sys.executable, "-m", "workbook_forge.cli", *arguments],
        input=stdin, capture_output=True, env=env, timeout=60,
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("unit_prise", "unit_price"),
        ("UNIT_PRICE", "unit_price"),
        ("unitprice", "unit_price"),
        ("fixed_cots", "fixed_cost"),
        ("xyz", None),
    ],
)
def test_closest_name_follows_the_spelling(name, expected):
    assert closest_name(name, ["fixed_cost", "unit_cost", "unit_price"]) == expected


def test_a_case_only_difference_wins_over_a_nearer_spelling():
    assert closest_name("Total", ["total", "Totals"]) == "total"


def test_names_too_long_to_compare_are_still_listed():
    long_name = "x" * 300
    assert closest_name("x" * 10, [long_name]) is None
    assert unknown_name_hint("y", [long_name], "outputs") == f"; valid outputs: {long_name}"


def test_the_listing_is_bounded_by_count_and_length():
    names = [f"name_{index:02}" for index in range(25)]
    hint = unknown_name_hint("zzz", names, "inputs")
    assert hint == "; valid inputs (first 20 of 25): " + ", ".join(names[:MAX_LISTED_NAMES])

    wide = [letter * 400 for letter in "abc"]
    assert unknown_name_hint("q", wide, "inputs") == f"; valid inputs (first 2 of 3): {wide[0]}, {wide[1]}"
    assert unknown_name_hint("q", ["a" * 1001], "inputs") == "; valid inputs are too long to list (1 declared)"


def test_no_declared_names_is_said_plainly():
    assert unknown_name_hint("rate", [], "inputs") == "; no inputs are declared"


def test_python_engine_set_inputs_names_the_valid_inputs():
    model = operating_scenario()
    with pytest.raises(ToolkitError) as raised:
        model.set_inputs({"unit_prise": 3})
    assert raised.value.code == "unknown_input"
    assert raised.value.message == (
        f"unknown input unit_prise (did you mean unit_price?); valid inputs: {SCENARIO_INPUTS}"
    )
    assert model.revision == 0


def test_a_model_without_inputs_says_so():
    with pytest.raises(ToolkitError) as raised:
        WorkbookModel(["Sheet1"]).set_inputs({"rate": 1})
    assert raised.value.message == "unknown input rate; no inputs are declared"


def test_canonical_with_input_names_the_valid_inputs():
    workbook = hydrate((ROOT / "fixtures/operating-scenario.workbook.json").read_text(encoding="utf-8"))
    with pytest.raises(ModelError) as raised:
        with_input(workbook, "Unit_Price", 1)
    assert raised.value.code == "invalid_model"
    assert raised.value.message == (
        f"input binding 'Unit_Price' does not exist (did you mean unit_price?); valid inputs: {SCENARIO_INPUTS}"
    )


def test_agent_unknown_output_and_input_keep_their_code(tmp_path):
    agent = AgentWorkbook(operating_scenario(), output_dir=tmp_path)
    explained = agent.call("explain", {"output": "proft"})
    assert explained["error"] == {
        "code": "invalid_input",
        "message": f"unknown output proft (did you mean profit?); valid outputs: {SCENARIO_OUTPUTS}",
    }
    selected = agent.call("calculate", {"outputs": ["revenue", "xyz"]})
    assert selected["error"] == {"code": "invalid_input", "message": f"unknown output xyz; valid outputs: {SCENARIO_OUTPUTS}"}
    for operation in ("preview_inputs", "set_inputs"):
        response = agent.call(operation, {"values": {"unit_cots": 1}, "expected_revision": 0})
        assert response["error"] == {
            "code": "invalid_input",
            "message": f"unknown input unit_cots (did you mean unit_cost?); valid inputs: {SCENARIO_INPUTS}",
        }
    assert agent.revision == 0


def test_agent_hint_stays_inside_the_response_budget(tmp_path):
    outputs = {f"{index:03}" + "o" * 2000: {"sheet": "S", "address": "A1"} for index in range(120)}
    model = WorkbookModel(document={"schema_version": 1, "sheets": [{"id": "s", "name": "S", "cells": {}}], "outputs": outputs})
    response = AgentWorkbook(model, output_dir=tmp_path).call("explain", {"output": "missing"})
    assert response["error"]["code"] == "invalid_input"
    assert response["error"]["message"] == "unknown output missing; valid outputs are too long to list (120 declared)"


def test_cli_run_reports_the_hint_on_stderr_only():
    result = _cli("scenario", "--inputs", '{"unit_prise": 3}')
    assert result.returncode == 1
    assert result.stdout == b""
    assert json.loads(result.stderr) == {
        "error": f"unknown_input: unknown input unit_prise (did you mean unit_price?); valid inputs: {SCENARIO_INPUTS}",
        "code": "unknown_input",
    }


def test_cli_agent_reports_the_hint_in_the_response_line(tmp_path):
    request = json.dumps({"id": "1", "operation": "explain", "arguments": {"output": "Revenue"}}).encode() + b"\n"
    result = _cli("agent", "--scenario", "--output-dir", str(tmp_path), stdin=request)
    assert result.returncode == 0 and result.stderr == b""
    response = json.loads(result.stdout)
    assert response["ok"] is False
    assert response["error"] == {
        "code": "invalid_input",
        "message": f"unknown output Revenue (did you mean revenue?); valid outputs: {SCENARIO_OUTPUTS}",
    }
