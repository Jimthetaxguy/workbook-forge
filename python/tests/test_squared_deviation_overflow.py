"""Squared deviations use ``delta * delta`` so binary64 overflow follows Rust.

Python's ``x ** 2`` raises ``OverflowError`` for a finite float whose square
exceeds the binary64 range, and ``evaluate_result`` reports that as
``#VALUE!``. Rust multiplies (``d * d``), which overflows to infinity and
then follows each function's own finite checks. After #436 aligned Z.TEST,
these shared sums still used ``** 2`` in Python: the SLOPE-family sums
(SLOPE, INTERCEPT, CORREL, PEARSON, RSQ, STEYX, FORECAST, FORECAST.LINEAR,
COVARIANCE.P, COVARIANCE.S, COVAR, and the single-variable LINEST, TREND,
LOGEST and GROWTH fits), the F.TEST / T.TEST sample variances and the Welch
degrees of freedom, and the LINEST-family residual and total sums of squares.

The expectations below are the Rust engine's results for the same inputs,
recorded with ``canonical_calc`` at dd9b8495. They state Python/Rust parity
and binary64 overflow handling only.
"""
from __future__ import annotations

import importlib.util
import json
import math

import pytest

from workbook_forge import ErrorValue, evaluate_result

NUM = {"error": "#NUM!"}

ALT = {"A1": 1e308, "A2": -1e308, "A3": 1e308, "B1": 1e308, "B2": -1e308, "B3": 0.0}
ALT2 = {"A1": 1e308, "A2": -1e308, "A3": 5e307, "B1": 1.0, "B2": 2.0, "B3": 3.0}
XONLY = {"A1": 1.0, "A2": 2.0, "A3": 3.0, "B1": 1e308, "B2": -1e308, "B3": 5e307}
POS = {"A1": 1e308, "A2": 9e307, "A3": 8e307, "B1": 1e308, "B2": 5e307, "B3": 1e307}
MID = {"A1": 1e200, "A2": -1e200, "A3": 1e200, "B1": 1e200, "B2": -1e200, "B3": 0.0}
NORMAL = {"A1": 2.0, "A2": 4.0, "A3": 5.0, "B1": 1.0, "B2": 2.0, "B3": 3.0}

# (formula, cells, Rust result)
RUST_PARITY_CASES = [
    # Both inputs overflow the squared deviations: #NUM!.
    ("=SLOPE(A1:A3,B1:B3)", ALT, NUM),
    ("=INTERCEPT(A1:A3,B1:B3)", ALT, NUM),
    ("=CORREL(A1:A3,B1:B3)", ALT, NUM),
    ("=PEARSON(A1:A3,B1:B3)", ALT, NUM),
    ("=RSQ(A1:A3,B1:B3)", ALT, NUM),
    ("=STEYX(A1:A3,B1:B3)", ALT, NUM),
    ("=FORECAST(1,A1:A3,B1:B3)", ALT, NUM),
    ("=FORECAST.LINEAR(1,A1:A3,B1:B3)", ALT, NUM),
    ("=COVARIANCE.P(A1:A3,B1:B3)", ALT, NUM),
    ("=COVARIANCE.S(A1:A3,B1:B3)", ALT, NUM),
    ("=COVAR(A1:A3,B1:B3)", ALT, NUM),
    ("=INDEX(LINEST(A1:A3,B1:B3),1,1)", ALT, NUM),
    ("=INDEX(LINEST(A1:A3,B1:B3,TRUE,TRUE),3,1)", ALT, NUM),
    ("=INDEX(TREND(A1:A3,B1:B3),1,1)", ALT, NUM),
    ("=SLOPE(A1:A3,B1:B3)", MID, NUM),
    ("=CORREL(A1:A3,B1:B3)", MID, NUM),
    ("=COVARIANCE.S(A1:A3,B1:B3)", MID, NUM),
    ("=INDEX(TREND(A1:A3,B1:B3),1,1)", MID, NUM),
    # y overflows, x is small: the slope, intercept and covariance stay finite.
    ("=SLOPE(A1:A3,B1:B3)", ALT2, -2.5e307),
    ("=INTERCEPT(A1:A3,B1:B3)", ALT2, 6.666666666666666e307),
    ("=CORREL(A1:A3,B1:B3)", ALT2, 0.0),
    ("=PEARSON(A1:A3,B1:B3)", ALT2, 0.0),
    ("=RSQ(A1:A3,B1:B3)", ALT2, 0.0),
    ("=STEYX(A1:A3,B1:B3)", ALT2, NUM),
    ("=FORECAST(1,A1:A3,B1:B3)", ALT2, 4.1666666666666664e307),
    ("=FORECAST.LINEAR(1,A1:A3,B1:B3)", ALT2, 4.1666666666666664e307),
    ("=COVARIANCE.P(A1:A3,B1:B3)", ALT2, -1.6666666666666666e307),
    ("=COVARIANCE.S(A1:A3,B1:B3)", ALT2, -2.5e307),
    ("=COVAR(A1:A3,B1:B3)", ALT2, -1.6666666666666666e307),
    ("=INDEX(LINEST(A1:A3,B1:B3),1,1)", ALT2, -2.5e307),
    ("=INDEX(TREND(A1:A3,B1:B3),1,1)", ALT2, 4.1666666666666664e307),
    # x overflows, y is small.
    ("=SLOPE(A1:A3,B1:B3)", XONLY, 0.0),
    ("=INTERCEPT(A1:A3,B1:B3)", XONLY, 2.0),
    ("=CORREL(A1:A3,B1:B3)", XONLY, 0.0),
    ("=STEYX(A1:A3,B1:B3)", XONLY, 1.4142135623730951),
    ("=FORECAST(1,A1:A3,B1:B3)", XONLY, 2.0),
    ("=COVARIANCE.P(A1:A3,B1:B3)", XONLY, -1.6666666666666666e307),
    ("=COVARIANCE.S(A1:A3,B1:B3)", XONLY, -2.5e307),
    ("=INDEX(LINEST(A1:A3,B1:B3),1,1)", XONLY, 0.0),
    ("=INDEX(TREND(A1:A3,B1:B3),1,1)", XONLY, 2.0),
    ("=INDEX(GROWTH(A1:A3,B1:B3),1,1)", XONLY, 1.8171205928321397),
    # Large positive inputs.
    ("=SLOPE(A1:A3,B1:B3)", POS, NUM),
    ("=CORREL(A1:A3,B1:B3)", POS, NUM),
    ("=INDEX(GROWTH(A1:A3,B1:B3),1,1)", POS, 8.96280949311536e307),
    # F.TEST and T.TEST: sample variances overflow to infinity.
    ("=F.TEST(A1:A3,B1:B3)", ALT, 1.0),
    ("=FTEST(A1:A3,B1:B3)", ALT, 1.0),
    ("=T.TEST(A1:A3,B1:B3,2,1)", ALT, 1.0),
    ("=T.TEST(A1:A3,B1:B3,2,2)", ALT, 1.0),
    ("=T.TEST(A1:A3,B1:B3,2,3)", ALT, NUM),
    ("=TTEST(A1:A3,B1:B3,2,3)", ALT, NUM),
    ("=F.TEST(A1:A3,B1:B3)", XONLY, 0.0),
    ("=FTEST(A1:A3,B1:B3)", XONLY, 0.0),
    ("=T.TEST(A1:A3,B1:B3,2,1)", XONLY, 1.0),
    ("=T.TEST(A1:A3,B1:B3,2,2)", XONLY, 1.0),
    ("=T.TEST(A1:A3,B1:B3,2,3)", XONLY, NUM),
    ("=T.TEST(A1:A3,B1:B3,2,2)", POS, NUM),
    ("=F.TEST(A1:A3,B1:B3)", MID, 1.0),
    ("=T.TEST(A1:A3,B1:B3,2,1)", MID, 1.0),
]

ORDINARY_CASES = [
    ("=SLOPE(A1:A3,B1:B3)", 1.5),
    ("=INTERCEPT(A1:A3,B1:B3)", 0.666666666666667),
    ("=CORREL(A1:A3,B1:B3)", 0.9819805060619656),
    ("=STEYX(A1:A3,B1:B3)", 0.4082482904638634),
    ("=FORECAST(4,A1:A3,B1:B3)", 6.666666666666668),
    ("=COVARIANCE.S(A1:A3,B1:B3)", 1.5),
    ("=INDEX(LINEST(A1:A3,B1:B3),1,1)", 1.5),
    ("=INDEX(LINEST(A1:A3,B1:B3,TRUE,TRUE),3,1)", 0.9642857142857143),
    ("=INDEX(LINEST(A1:A3,B1:B3,TRUE,TRUE),5,2)", 0.16666666666666696),
    ("=INDEX(TREND(A1:A3,B1:B3),1,1)", 2.166666666666667),
    ("=F.TEST(A1:A3,B1:B3)", 0.5999999999999999),
    ("=T.TEST(A1:A3,B1:B3,2,1)", 0.03774955135062369),
    ("=T.TEST(A1:A3,B1:B3,2,2)", 0.18900365845517542),
    ("=T.TEST(A1:A3,B1:B3,2,3)", 0.2001730395205099),
]

# Every overflow probe: Python must not leak OverflowError as #VALUE!.
NO_VALUE_LEAK_FORMULAS = [
    "=SLOPE(A1:A3,B1:B3)", "=INTERCEPT(A1:A3,B1:B3)", "=CORREL(A1:A3,B1:B3)",
    "=PEARSON(A1:A3,B1:B3)", "=RSQ(A1:A3,B1:B3)", "=STEYX(A1:A3,B1:B3)",
    "=FORECAST(1,A1:A3,B1:B3)", "=FORECAST.LINEAR(1,A1:A3,B1:B3)",
    "=COVARIANCE.P(A1:A3,B1:B3)", "=COVARIANCE.S(A1:A3,B1:B3)", "=COVAR(A1:A3,B1:B3)",
    "=LINEST(A1:A3,B1:B3)", "=LINEST(A1:A3,B1:B3,TRUE,TRUE)", "=LINEST(A1:A3,B1:B3,FALSE,TRUE)",
    "=TREND(A1:A3,B1:B3)", "=TREND(A1:A3,B1:B3,,FALSE)", "=LOGEST(A1:A3,B1:B3,TRUE,TRUE)",
    "=GROWTH(A1:A3,B1:B3)", "=F.TEST(A1:A3,B1:B3)", "=FTEST(A1:A3,B1:B3)",
    "=T.TEST(A1:A3,B1:B3,2,1)", "=T.TEST(A1:A3,B1:B3,2,2)", "=T.TEST(A1:A3,B1:B3,2,3)",
    "=TTEST(A1:A3,B1:B3,1,1)",
]


def _plain(value: object) -> object:
    if isinstance(value, ErrorValue):
        return {"error": value.code}
    if type(value).__name__ == "ArrayValue":
        return [[_plain(item) for item in row] for row in value.rows]
    return value


def _same(actual: object, expected: object) -> bool:
    if isinstance(expected, float) and isinstance(actual, float):
        return actual == expected or math.isclose(actual, expected, rel_tol=1e-12)
    return actual == expected


def _ids(cases):
    return [f"{formula}|{index}" for index, (formula, *_) in enumerate(cases)]


@pytest.mark.parametrize("formula,cells,expected", RUST_PARITY_CASES, ids=_ids(RUST_PARITY_CASES))
def test_overflowing_squared_deviations_match_rust(formula, cells, expected):
    actual = _plain(evaluate_result(formula, dict(cells)))
    assert actual != {"error": "#VALUE!"}, "OverflowError leaked as #VALUE!"
    assert _same(actual, expected), (formula, cells, actual, expected)


@pytest.mark.parametrize("formula,expected", ORDINARY_CASES, ids=[f for f, _ in ORDINARY_CASES])
def test_ordinary_magnitudes_are_unchanged(formula, expected):
    actual = _plain(evaluate_result(formula, dict(NORMAL)))
    assert _same(actual, expected), (formula, actual, expected)


@pytest.mark.parametrize("sample", [ALT, ALT2, XONLY, POS, MID], ids=["alt", "alt2", "xonly", "pos", "mid"])
@pytest.mark.parametrize("formula", NO_VALUE_LEAK_FORMULAS)
def test_no_overflow_error_leaks_as_value(formula, sample):
    result = _plain(evaluate_result(formula, dict(sample)))
    cells = result if isinstance(result, list) else [[result]]
    for row in cells:
        for item in row:
            assert item != {"error": "#VALUE!"}, (formula, sample, result)


def _rust_engine():
    if importlib.util.find_spec("workbook_forge._native") is None:
        pytest.skip("optional Rust extension is not installed")
    return importlib.import_module("workbook_forge._native")


def _engine_values(module, formula: str, cells: dict[str, float]) -> object:
    document = {
        "schema_version": 1,
        "sheets": [{
            "id": "0",
            "name": "Data",
            "cells": {**{a: {"value": v} for a, v in cells.items()}, "D1": {"formula": formula}},
        }],
        "outputs": {},
    }
    return json.loads(module.calculate(json.dumps(document)))["values"].get("Data!D1")


SCALAR_FORMULAS = [f for f in NO_VALUE_LEAK_FORMULAS if not any(
    f.startswith("=" + name) for name in ("LINEST", "TREND", "LOGEST", "GROWTH")
)]


@pytest.mark.parametrize("sample", [ALT, ALT2, XONLY, POS, MID], ids=["alt", "alt2", "xonly", "pos", "mid"])
@pytest.mark.parametrize("formula", SCALAR_FORMULAS)
def test_python_engine_matches_rust_engine_on_overflow(formula, sample):
    rust = _rust_engine()
    import workbook_forge.python_engine as python

    rust_value = _engine_values(rust, formula, sample)
    python_value = _engine_values(python, formula, sample)
    if isinstance(rust_value, float) and isinstance(python_value, float):
        assert math.isclose(python_value, rust_value, rel_tol=1e-12), (formula, sample)
    else:
        assert python_value == rust_value, (formula, sample, python_value, rust_value)
