"""Excel's reference operators: a space between references is their
intersection, and a comma inside extra parentheses joins references into a
union (Microsoft, "Calculation operators and precedence in Excel").

Expected values come from Microsoft's AREAS and ERROR.TYPE examples and hand
arithmetic, never from either engine. Rust runs the same cases in
``rust/src/toolkit.rs`` (``reference_union_and_intersection_follow_microsoft_examples``
and the tests beside it).
"""
import importlib
import importlib.util
import json

import pytest

from workbook_forge import ErrorValue, analyze_formula, evaluate
from workbook_forge.expressions import analyze_formula as analyze_expression
from workbook_forge.expressions import copy_formula
from workbook_forge.compositions import formulas_equal_under_n

ENGINE_MODULES = {"python": "workbook_forge.python_engine", "rust": "workbook_forge._native"}


@pytest.fixture(params=["python", "rust"])
def engine(request):
    """Each engine's session module: the Rust one is the native bridge, so
    one test holds both engines to the same values and messages."""
    module_name = ENGINE_MODULES[request.param]
    if request.param == "rust" and importlib.util.find_spec(module_name) is None:
        pytest.skip("optional Rust extension is not installed")
    return importlib.import_module(module_name)

CELLS = {"A1": 1, "A2": 2, "C1": 3, "C2": 4, "B2": 5, "B3": 7}


def model(cells, outputs=None):
    return json.dumps({
        "schema_version": 1,
        "sheets": [{"id": "Data", "name": "Data", "cells": cells}],
        "outputs": {name: {"sheet": "Data", "address": address} for name, address in (outputs or {}).items()},
        "inputs": {},
    })


def workbook():
    cells = {address: {"value": value} for address, value in CELLS.items()}
    cells.update({
        "K1": {"formula": "=AREAS((B2:D4,E5,F6:I9))"},
        "K2": {"formula": "=AREAS(B2:D4 B2)"},
        "K3": {"formula": "=ERROR.TYPE(A1:A2 C1:C2)"},
        "K4": {"formula": "=SUM(A1:C3 B2:B5)"},
        "K5": {"formula": "=A1:A2 C1:C2"},
        "K6": {"formula": "=SUM((A1,C1))"},
        "K7": {"formula": "=-A1:C3 B2%"},
        "K8": {"formula": "=ROW(A1:C3 B2:B5)"},
    })
    return model(cells, {f"k{row}": f"K{row}" for row in range(1, 9)})


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        # Microsoft's AREAS examples.
        ("=AREAS((B2:D4,E5,F6:I9))", 3),
        ("=AREAS(B2:D4 B2)", 1),
        ("=AREAS(B2:D4)", 1),
        # A1:A2 and C1:C2 do not overlap: #NULL!, whose ERROR.TYPE is 1.
        ("=ERROR.TYPE(A1:A2 C1:C2)", 1),
        # The overlap of A1:C3 and B2:B5 is B2:B3: 5 + 7.
        ("=SUM(A1:C3 B2:B5)", 12),
        ("=A1:C3 B2", 5),
        ("=A1:C3 B2:B5 B3", 7),
        # Intersection binds tighter than negation and percent.
        ("=-A1:C3 B2%", -0.05),
        ("=ROW(A1:C3 B2:B5)", 2),
        ("=COLUMN(A1:C3 B2:B5)", 2),
    ],
)
def test_reference_operators_follow_microsoft_examples(formula, expected):
    assert evaluate(formula, CELLS) == pytest.approx(expected)


def test_non_overlapping_intersection_is_null():
    result = evaluate("=A1:A2 C1:C2", CELLS)
    assert isinstance(result, ErrorValue) and result.code == "#NULL!"
    result = evaluate("=AREAS(A1:A2 C1:C2)", CELLS)
    assert isinstance(result, ErrorValue) and result.code == "#NULL!"


def test_union_returns_an_empty_intersection_instead_of_counting_it(engine):
    # A non-overlapping intersection is #NULL! (Microsoft, "Correct a #NULL!
    # error"); a union holding one returns that error rather than an area count.
    cells = {address: {"value": value} for address, value in CELLS.items()}
    cells["K1"] = {"formula": "=AREAS((A1:A2 C1:C2,B1))"}
    result = json.loads(engine.calculate(model(cells, {"out": "K1"})))
    assert result["outputs"]["out"] == {"error": "#NULL!"}


def test_spaces_elsewhere_keep_their_meaning():
    assert evaluate("= 1 + 2", CELLS) == 3
    assert evaluate("=SUM( A1 , A2 )", CELLS) == 3
    assert evaluate("=SUM (A1:A2) * 2", CELLS) == 6
    assert evaluate('=IF( A1 = 1 , "y" , "n" )', CELLS) == "y"


@pytest.mark.parametrize(
    ("formula", "message"),
    [
        ("=SUM((A1,C1))", "reference union (A1,C1) is only calculated by AREAS"),
        ("=AREAS((A1,B1)+1)", "reference union (A1,B1) is only calculated by AREAS"),
        ("=AREAS((A1,B1) C1)", "reference union (A1,B1) is only calculated by AREAS"),
        ("=ISREF((A1,B1))", "reference union (A1,B1) is only calculated by AREAS"),
        (
            "=AREAS(SUM((A1:A2,B1:B2,C1:C2,D1:D2,E1:E2,F1:F2,G1:G2)))",
            # The span is cut at 40 characters.
            "reference union (A1:A2,B1:B2,C1:C2,D1:D2,E1:E2,F1:F2,G1:... "
            "is only calculated by AREAS",
        ),
        ("=A1 Other!A1", "reference intersection across worksheets is not calculated"),
    ],
)
def test_reference_operators_refuse_as_unsupported_formula(engine, formula, message):
    result = json.loads(engine.calculate(model({"A1": {"formula": formula}}, {"out": "A1"})))
    codes = {(item["code"], item["message"]) for item in result["diagnostics"]}
    assert ("unsupported_formula", message) in codes, codes


@pytest.mark.parametrize("formula", ["=1 A1", "=SUM((A1,1))", "=(1,2)"])
def test_reference_operators_over_values_are_parse_errors(engine, formula):
    result = json.loads(engine.calculate(model({"A1": {"formula": formula}}, {"out": "A1"})))
    assert {item["code"] for item in result["diagnostics"]} == {"parse_error"}


def test_workbook_calculates_and_refuses_reference_operators(engine):
    result = json.loads(engine.calculate(workbook()))
    assert result["outputs"] == {
        "k1": 3, "k2": 1, "k3": 1, "k4": 12, "k5": {"error": "#NULL!"}, "k7": -0.05, "k8": 2,
    }
    assert [(item["address"], item["code"], item["message"]) for item in result["diagnostics"]] == [
        ("K6", "unsupported_formula", "reference union (A1,C1) is only calculated by AREAS"),
    ]


def test_intersection_reads_are_dependencies_and_recalculate(engine):
    session = engine.Session(workbook())
    assert json.loads(session.calculate(1))["outputs"]["k4"] == 12
    session.apply(json.dumps([{"sheet": "Data", "address": "B3", "value": 100}]), None)
    updated = json.loads(session.calculate(1))
    assert updated["outputs"]["k4"] == 105
    assert updated["outputs"] == json.loads(engine.calculate(session.snapshot()))["outputs"]
    # An intersection depends on the rectangle it reads, B2:B3, not its operands.
    references = analyze_formula("=SUM(A1:C3 B2:B5)").references
    assert [(item.start, item.end) for item in references] == [("B2", "B3")]
    assert analyze_formula("=SUM(A1:A2 C1:C2)").references == ()


def test_intersection_inside_its_own_operand_is_not_circular(engine):
    # C3 sits inside A1:C3 but the intersection reads only B2:B3 (5 + 7).
    cells = {"B2": {"value": 5}, "B3": {"value": 7}, "C3": {"formula": "=SUM(A1:C3 B2:B3)"}}
    result = json.loads(engine.calculate(model(cells, {"out": "C3"})))
    assert result["outputs"]["out"] == 12
    assert result["diagnostics"] == []
    assert len(analyze_formula("=AREAS((A1,B2:C3))").references) == 2


def test_offset_from_an_intersection_depends_on_the_cell_it_reads(engine):
    # The intersection of A1:C3 and B2 is B2; five rows down is B7.
    source = model({"B7": {"value": 4}, "K1": {"formula": "=OFFSET(A1:C3 B2,5,0)"}}, {"out": "K1"})
    session = engine.Session(source)
    assert json.loads(session.calculate(1))["outputs"]["out"] == 4
    session.apply(json.dumps([{"sheet": "Data", "address": "B7", "value": 9}]), None)
    assert json.loads(session.calculate(1))["outputs"]["out"] == 9


def test_rendering_and_copying_keep_the_operators(engine):
    assert analyze_expression("=AREAS((A1,B2:C3))")["rendered"] == "=AREAS((A1,B2:C3))"
    assert analyze_expression("=SUM(A1:C3 B2:B5)")["rendered"] == "=SUM(A1:C3 B2:B5)"
    analysis = json.loads(engine.analyze_formula("=SUM(A1:C3 B2:B5)"))
    assert analysis["rendered"] == "=SUM(A1:C3 B2:B5)"
    assert len(analysis["references"]) == 1
    # Each operand moves by its own anchors, as Excel copies it.
    assert copy_formula("=SUM($A$1:$C$3 B2:B5)", 3, 0) == "=SUM($A$1:$C$3 B5:B8)"
    assert engine.copy_formula("=SUM($A$1:$C$3 B2:B5)", 3, 0) == "=SUM($A$1:$C$3 B5:B8)"


def test_normalized_equality_compares_reference_operators():
    assert formulas_equal_under_n("=SUM(A1:C3 B2)", "=SUM(A1:C3 B2)")
    assert formulas_equal_under_n("=AREAS((A1,B2))", "=AREAS((A1,B2))")
    assert not formulas_equal_under_n("=SUM(A1:C3 B2)", "=SUM(A1:C3 B3)")
    assert not formulas_equal_under_n("=AREAS((A1,B2))", "=AREAS((A1,B3))")
    assert not formulas_equal_under_n("=AREAS((A1,B2))", "=AREAS((A1,B2,C3))")


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        # Redundant parentheses around an operand keep the intersection:
        # B2:B3 again, 5 + 7.
        ("=SUM((A1:C3) (B2:B3))", 12),
        ("=SUM(A1:C3 (B2:B3))", 12),
        ("=SUM((A1:C3) B2:B3)", 12),
        # The OOXML compatibility prefix names the same AREAS function:
        # Microsoft's three-area union.
        ("=_xlfn.AREAS((B2:D4,E5,F6:I9))", 3),
        ("=AREAS((A1,B2))", 2),
        ("=_xlfn.AREAS((A1,B2))", 2),
        # A listed function name shaped like a cell is still a call.
        ("=LOG10 (100)", 2),
    ],
)
def test_grouped_operands_and_prefixed_areas(engine, formula, expected):
    cells = {address: {"value": value} for address, value in CELLS.items()}
    cells["K1"] = {"formula": formula}
    result = json.loads(engine.calculate(model(cells, {"out": "K1"})))
    assert result["outputs"]["out"] == pytest.approx(expected), result
