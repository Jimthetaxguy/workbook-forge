"""Typed-literal criteria ranges refuse; reference forms still match.

Microsoft's COUNTIF / SUMIF / AVERAGEIF pages require a range of cells for
criteria (and sum) arguments. A typed scalar is not a range, so both engines
return ``#VALUE!``. One-cell worksheet references, INDEX/OFFSET, and IF-family
selected references remain one-cell criteria ranges. Expected counts and sums
come from that Microsoft range wording and independent arithmetic on the named
cells, never from either engine.
"""

from workbook_forge import ErrorValue, evaluate


def _value_error(formula: str, cells=None):
    result = evaluate(formula, cells or {})
    assert isinstance(result, ErrorValue), formula
    assert result.code == "#VALUE!", formula
    return result


def test_countif_typed_literal_criteria_range_is_value_error():
    _value_error("=COUNTIF(1,1)")
    _value_error('=COUNTIF("a","a")')
    _value_error("=COUNTIF(TRUE,TRUE)")


def test_sumif_averageif_typed_literal_ranges_are_value_error():
    _value_error("=SUMIF(1,1)")
    _value_error("=SUMIF(1,1,2)")
    _value_error("=AVERAGEIF(1,1)")
    _value_error('=AVERAGEIF(1,">0")')


def test_countifs_sumifs_typed_literal_ranges_are_value_error():
    _value_error("=COUNTIFS(1,1)")
    _value_error("=SUMIFS(2,1,1)")


def test_one_cell_reference_criteria_still_matches():
    cells = {"A1": 1, "B1": 10}
    assert evaluate("=COUNTIF(A1,1)", cells) == 1
    assert evaluate("=SUMIF(A1,1,B1)", cells) == 10
    assert evaluate("=AVERAGEIF(A1,1)", cells) == 1.0
    assert evaluate("=COUNTIFS(A1,1)", cells) == 1
    assert evaluate("=SUMIFS(B1,A1,1)", cells) == 10


def test_index_offset_criteria_still_match():
    cells = {"A1": 1, "A2": 2, "B1": 10}
    assert evaluate("=COUNTIF(INDEX(A1:A2,1),1)", cells) == 1
    assert evaluate("=SUMIF(INDEX(A1:A2,1),1,B1)", cells) == 10
    assert evaluate("=COUNTIF(OFFSET(A1,0,0),1)", cells) == 1


def test_if_family_selected_reference_criteria_still_match():
    cells = {"A1": 1, "B1": 7}
    assert evaluate("=COUNTIF(IF(TRUE,A1),1)", cells) == 1
    assert evaluate("=SUMIF(IF(TRUE,A1),1,B1)", cells) == 7
    assert evaluate("=COUNTIF(IFERROR(A1,0),1)", cells) == 1


def test_if_selected_typed_literal_criteria_is_value_error():
    """A selected typed value is not a range (same refuse as COUNTIF(1,1))."""
    _value_error("=COUNTIF(IF(TRUE,1),1)")
