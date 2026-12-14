"""Typed scalars as one-element lookup/table arrays (P0-7 remainder).

Microsoft's MATCH, XMATCH, VLOOKUP and XLOOKUP pages describe the search
argument as an array or range. One typed value is a one-element array — the
same profile XLOOKUP already used in Python and that Rust already applied to
MATCH/XMATCH/VLOOKUP. Expected positions and returned values come from that
one-element identity (lookup finds itself at position 1), never from either
engine.
"""

from workbook_forge import ErrorValue, evaluate


def test_match_typed_scalar_lookup_array_is_position_one():
    assert evaluate("=MATCH(1,1,0)") == 1
    assert evaluate('=MATCH("a","a",0)') == 1
    assert evaluate("=MATCH(TRUE,TRUE,0)") == 1


def test_match_typed_scalar_miss_is_na():
    result = evaluate("=MATCH(1,TRUE,0)")
    assert isinstance(result, ErrorValue)
    assert result.code == "#N/A"


def test_xmatch_typed_scalar_lookup_array_is_position_one():
    assert evaluate("=XMATCH(1,1)") == 1
    assert evaluate('=XMATCH("a","a")') == 1


def test_vlookup_typed_scalar_table_exact():
    assert evaluate("=VLOOKUP(1,1,1,FALSE)") == 1
    result = evaluate("=VLOOKUP(1,1,2,FALSE)")
    assert isinstance(result, ErrorValue)
    assert result.code == "#REF!"


def test_xlookup_typed_scalar_still_works():
    assert evaluate("=XLOOKUP(1,1,10)") == 10
    assert evaluate("=XLOOKUP(1,1,TRUE)") is True


def test_hlookup_still_refuses_typed_scalar_table():
    result = evaluate("=HLOOKUP(1,1,1)")
    assert isinstance(result, ErrorValue)
    assert result.code == "#VALUE!"


def test_countif_typed_literal_criteria_range_refused():
    """Criteria ranges require a reference; typed literals are ``#VALUE!``."""
    result = evaluate("=COUNTIF(1,1)")
    assert isinstance(result, ErrorValue)
    assert result.code == "#VALUE!"
