"""Rank 13 family-dispatch registry completeness and smoke."""

from __future__ import annotations

import math

import pytest

import workbook_forge as wf
from workbook_forge import ErrorValue, evaluate, evaluate_result


def test_family_dispatch_covers_membership_tables() -> None:
    missing = [
        name
        for table in wf._FAMILY_DISPATCH_MEMBERSHIP_TABLES
        for name in table
        if name not in wf._FAMILY_DISPATCH
    ]
    assert missing == [], f"membership names missing from _FAMILY_DISPATCH: {missing}"


def test_family_dispatch_keeps_early_specials_out() -> None:
    early = {
        "NOW",
        "TODAY",
        "SEQUENCE",
        "FILTER",
        "SORT",
        "UNIQUE",
        "TEXTSPLIT",
        "TEXTBEFORE",
        "TEXTAFTER",
        "TRUNC",
        "LET",
        "IF",
        "IFERROR",
        "IFNA",
        "IFS",
        "SWITCH",
        "XLOOKUP",
        "INDEX",
        "MATCH",
        "VLOOKUP",
        *wf._REGEX_FUNCTION_ARITY,
    }
    leaked = sorted(name for name in early if name in wf._FAMILY_DISPATCH)
    assert leaked == [], f"early/lazy specials must not be on the map: {leaked}"


@pytest.mark.parametrize(
    "formula,expected",
    [
        ("=PRODUCT(2,3)", 6),
        ("=STDEV.S(1,2,3)", 1.0),
        ("=LARGE({9,1,5},2)", 5),
        ("=RANK.EQ(2,{1,2,3},1)", 2),
        ("=PERCENTILE.INC({1,2,3,4},0.5)", 2.5),
        ("=AVERAGEA(1,TRUE,\"2\")", 4.0 / 3.0),
        ("=MAXA(1,TRUE)", 1),
        ("=SUMPRODUCT({1,2},{3,4})", 11),
        ("=CONCATENATE(\"a\",\"b\")", "ab"),
        ("=ROWS({1,2,3})", 1),
        ("=COLUMNS({1,2,3})", 3),
        ("=SQRTPI(1)", math.sqrt(math.pi)),
        ("=BIN2DEC(\"10\")", 2),
        ("=IMSUM(\"1+2i\",\"1+2i\")", "2+4i"),
        ("=XOR(TRUE,FALSE)", True),
        ("=IF(TRUE,1,0)", 1),
        ("=LET(x,1,x)", 1),
        ('=REGEXTEST("a","a")', True),
    ],
)
def test_family_dispatch_smoke(formula: str, expected: object) -> None:
    result = evaluate(formula)
    if isinstance(expected, float):
        assert isinstance(result, (int, float))
        assert result == pytest.approx(expected)
    else:
        assert result == expected


def test_family_dispatch_textsplit_and_unknown_still_special() -> None:
    split = evaluate_result('=TEXTSPLIT("a,b",",")')
    assert not isinstance(split, ErrorValue)
    unknown = evaluate("=NO_SUCH_FUNCTION(1)")
    assert isinstance(unknown, ErrorValue)
    assert unknown.code.startswith("#NAME")
