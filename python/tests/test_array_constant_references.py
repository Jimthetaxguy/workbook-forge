"""A reference written after an array constant keeps its column.

The formula renderer reused the name of its column copy offset for the width
of an array constant, so every reference rendered after ``{1,2}`` moved two
columns to the right. The session engine evaluates the rendered formula:
``=SUM({1,2})+A1`` read ``C1``.
"""

from __future__ import annotations

import importlib
import importlib.util
import json

import pytest

from workbook_forge.expressions import analyze_formula

ENGINE_MODULES = {"python": "workbook_forge.python_engine", "rust": "workbook_forge._native"}


@pytest.fixture(params=["python", "rust"])
def engine(request):
    module_name = ENGINE_MODULES[request.param]
    if request.param == "rust" and importlib.util.find_spec(module_name) is None:
        pytest.skip("optional Rust extension is not installed")
    return importlib.import_module(module_name)


@pytest.mark.parametrize(
    "formula",
    ["=SUM({1,2})+A1", "=SUM({1,2;3,4},A1:B2)", '=SUM({"a,b",2},Data!$A$1)', "=A1+SUM({1,2,3})+B2"],
)
def test_rendering_keeps_references_after_an_array_constant(formula):
    rendered = analyze_formula(formula)["rendered"]
    assert analyze_formula(rendered)["references"] == analyze_formula(formula)["references"]
    assert analyze_formula(rendered)["rendered"] == rendered


# Expected values are independent arithmetic over A1=3, B1=10, A2=100, C1=1000.
@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("=SUM({1,2})+A1", 6),
        ("=SUM({1,2,3},A1)", 9),
        ("=SUM({1,2;3,4})+A1+B1", 23),
        ("=A1+SUM({1,2})", 6),
        ("=SUM({1;2})+A2", 103),
    ],
)
def test_a_session_reads_the_cell_the_formula_names(engine, formula, expected):
    cells = {
        "A1": {"value": 3},
        "B1": {"value": 10},
        "A2": {"value": 100},
        "C1": {"value": 1000},
        "Z9": {"formula": formula},
    }
    model = {
        "schema_version": 1,
        "sheets": [{"id": "data", "name": "Data", "cells": cells}],
        "inputs": {},
        "outputs": {"result": {"sheet": "Data", "address": "Z9"}},
    }
    result = json.loads(engine.Session(json.dumps(model)).calculate(1))
    assert result["diagnostics"] == []
    assert result["outputs"]["result"] == expected
