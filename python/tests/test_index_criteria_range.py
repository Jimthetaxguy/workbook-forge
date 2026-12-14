"""INDEX one-cell results as criteria ranges (parity with Rust criteria_grid).

Expected counts and sums come from Microsoft INDEX reference-form wording and
independent arithmetic on the named cells, never from either engine.
"""

from workbook_forge import ErrorValue, evaluate


def test_countif_index_one_cell_matches_cell_value():
    cells = {"A1": 1, "A2": 2}
    assert evaluate("=COUNTIF(INDEX(A1:A2,1),1)", cells) == 1
    assert evaluate("=COUNTIF(INDEX(A1:A2,2),2)", cells) == 1
    assert evaluate("=COUNTIF(INDEX(A1:A2,1),2)", cells) == 0


def test_sumif_index_one_cell_uses_matching_sum_range():
    cells = {"A1": 1, "A2": 2, "B1": 10}
    assert evaluate("=SUMIF(INDEX(A1:A2,1),1,B1)", cells) == 10


def test_countif_index_error_cell_propagates_like_computed_error():
    """INDEX of an error cell is an error value before criteria wrapping."""
    cells = {"C1": ErrorValue("#N/A")}
    result = evaluate("=COUNTIF(INDEX(C1,1),NA())", cells)
    assert isinstance(result, ErrorValue)
    assert result.code == "#N/A"
    # A direct error cell remains a one-cell criteria range (existing profile).
    assert evaluate("=COUNTIF(C1,NA())", cells) == 1


def test_hlookup_still_refuses_one_cell_index_table():
    cells = {"A1": 1, "A2": 2}
    result = evaluate("=HLOOKUP(1,INDEX(A1:A2,1),1)", cells)
    assert isinstance(result, ErrorValue)
    assert result.code == "#VALUE!"
