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

These tests take no expected value from either engine (AGENTS.md). At
overflow magnitudes they check two properties only: Python no longer leaks
``OverflowError`` as ``#VALUE!``, and, when the optional Rust extension is
installed, both engines agree on the same input. The ordinary-magnitude
expectations come from independent arithmetic, worked out in the comments.
"""
from __future__ import annotations

import importlib.util
import json
import math

import pytest

from workbook_forge import ErrorValue, evaluate_result


ALT = {"A1": 1e308, "A2": -1e308, "A3": 1e308, "B1": 1e308, "B2": -1e308, "B3": 0.0}
ALT2 = {"A1": 1e308, "A2": -1e308, "A3": 5e307, "B1": 1.0, "B2": 2.0, "B3": 3.0}
XONLY = {"A1": 1.0, "A2": 2.0, "A3": 3.0, "B1": 1e308, "B2": -1e308, "B3": 5e307}
POS = {"A1": 1e308, "A2": 9e307, "A3": 8e307, "B1": 1e308, "B2": 5e307, "B3": 1e307}
MID = {"A1": 1e200, "A2": -1e200, "A3": 1e200, "B1": 1e200, "B2": -1e200, "B3": 0.0}
NORMAL = {"A1": 2.0, "A2": 4.0, "A3": 5.0, "B1": 1.0, "B2": 2.0, "B3": 3.0}

# Independent arithmetic for NORMAL, with x = B1:B3 = 1, 2, 3 and
# y = A1:A3 = 2, 4, 5:
#   mean_x = 2, mean_y = 11/3; Sxx = 2, Syy = 42/9 = 14/3, Sxy = 3.
#   slope = Sxy/Sxx = 3/2; intercept = 11/3 - 3/2 * 2 = 2/3.
#   r = Sxy/sqrt(Sxx*Syy) = 3/sqrt(28/3); R^2 = 9/(28/3) = 27/28.
#   SSresid = Syy - Sxy^2/Sxx = 14/3 - 9/2 = 1/6; STEYX = sqrt(SSresid/(n-2)).
#   COVARIANCE.S = Sxy/(n-1) = 3/2; FORECAST(4) = 3/2*4 + 2/3 = 20/3.
#   TREND at x=1: 3/2 + 2/3 = 13/6.
#   F.TEST: var_y = 7/3, var_x = 1, F = 7/3 with (2, 2) degrees of freedom,
#     whose CDF is F/(1+F) = 0.7, so the two-tailed result is 2*(1-0.7) = 0.6.
#   T.TEST type 1 (paired): differences 1, 2, 2 have mean 5/3 and variance
#     1/3, so t = (5/3)/sqrt(1/9) = 5 with 2 degrees of freedom; the two-tailed
#     Student t tail for 2 degrees of freedom is 1 - t/sqrt(2 + t^2).
#   T.TEST type 2: pooled variance 5/3, t = (5/3)/sqrt(10/9) with 4 degrees of
#     freedom; the two-tailed tail for 4 is 1 - t(t^2+6)/(t^2+4)^(3/2).
_T2 = (5 / 3) / math.sqrt(10 / 9)
ORDINARY_CASES = [
    ("=SLOPE(A1:A3,B1:B3)", 3 / 2),
    ("=INTERCEPT(A1:A3,B1:B3)", 2 / 3),
    ("=CORREL(A1:A3,B1:B3)", 3 / math.sqrt(28 / 3)),
    ("=STEYX(A1:A3,B1:B3)", math.sqrt(1 / 6)),
    ("=FORECAST(4,A1:A3,B1:B3)", 20 / 3),
    ("=COVARIANCE.S(A1:A3,B1:B3)", 3 / 2),
    ("=INDEX(LINEST(A1:A3,B1:B3),1,1)", 3 / 2),
    ("=INDEX(LINEST(A1:A3,B1:B3,TRUE,TRUE),3,1)", 27 / 28),
    ("=INDEX(LINEST(A1:A3,B1:B3,TRUE,TRUE),5,2)", 1 / 6),
    ("=INDEX(TREND(A1:A3,B1:B3),1,1)", 13 / 6),
    ("=F.TEST(A1:A3,B1:B3)", 0.6),
    ("=T.TEST(A1:A3,B1:B3,2,1)", 1 - 5 / math.sqrt(27)),
    ("=T.TEST(A1:A3,B1:B3,2,2)", 1 - _T2 * (_T2 * _T2 + 6) / (_T2 * _T2 + 4) ** 1.5),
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
        return actual == expected or math.isclose(actual, expected, rel_tol=1e-9)
    return actual == expected


def _ids(cases):
    return [f"{formula}|{index}" for index, (formula, *_) in enumerate(cases)]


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
