"""INDEX typed-vs-reference second mark (COUNT/AND/OR and selectors).

Expected values follow Microsoft COUNT/AND/SUM coercion pages and INDEX
reference-form wording, or independent equality with the bare typed form —
never either engine.
"""

from workbook_forge import ErrorValue, evaluate


def test_count_index_typed_matches_typed_logical():
    assert evaluate("=COUNT(INDEX(TRUE,1))", {}) == 1
    assert evaluate("=COUNT(TRUE)", {}) == 1


def test_count_index_one_cell_ignores_logical():
    assert evaluate("=COUNT(INDEX(A1,1))", {"A1": True}) == 0
    assert evaluate("=COUNT(A1)", {"A1": True}) == 0


def test_and_index_typed_text_matches_typed_text():
    typed = evaluate('=AND(INDEX("x",1),TRUE)', {})
    bare = evaluate('=AND("x",TRUE)', {})
    assert isinstance(typed, ErrorValue) and typed.code == "#VALUE!"
    assert isinstance(bare, ErrorValue) and bare.code == "#VALUE!"


def test_and_index_one_cell_text_ignored():
    assert evaluate("=AND(INDEX(A1,1),TRUE)", {"A1": "x"}) is True
    assert evaluate("=AND(A1,TRUE)", {"A1": "x"}) is True


def test_sum_if_index_typed_stays_typed():
    assert evaluate("=SUM(IF(TRUE,INDEX(TRUE,1)))", {}) == 1.0


def test_sum_if_index_one_cell_stays_reference():
    assert evaluate("=SUM(IF(TRUE,INDEX(A1,1)),2)", {"A1": "bad"}) == 2.0


def test_count_if_index_typed_stays_typed():
    assert evaluate("=COUNT(IF(TRUE,INDEX(TRUE,1)))", {}) == 1


def test_countif_typed_index_refused_like_typed_literal():
    typed = evaluate("=COUNTIF(INDEX(TRUE,1),1)", {})
    bare = evaluate("=COUNTIF(1,1)", {})
    assert isinstance(typed, ErrorValue) and typed.code == "#VALUE!"
    assert isinstance(bare, ErrorValue) and bare.code == "#VALUE!"


def test_count_index_offset_one_cell_matches_offset():
    """One-cell OFFSET is always-reference; INDEX keeps that provenance."""
    cells = {"A1": True}
    assert evaluate("=COUNT(INDEX(OFFSET(A1,0,0),1))", cells) == 0
    assert evaluate("=COUNT(OFFSET(A1,0,0))", cells) == 0


def test_and_index_offset_one_cell_text_ignored():
    cells = {"A1": "x"}
    assert evaluate("=AND(INDEX(OFFSET(A1,0,0),1),TRUE)", cells) is True
    assert evaluate("=AND(OFFSET(A1,0,0),TRUE)", cells) is True


def test_countif_and_hlookup_index_offset_one_cell():
    cells = {"A1": 1}
    assert evaluate("=COUNTIF(INDEX(OFFSET(A1,0,0),1),1)", cells) == 1
    assert evaluate("=HLOOKUP(1,INDEX(OFFSET(A1,0,0),1),1)", cells) == 1
    assert evaluate("=HLOOKUP(1,A1,1)", cells) == 1


def test_index_omitted_positions_keep_one_cell_reference():
    """INDEX(A1,) returns the area of A1, so it reads like A1 itself."""
    cells = {"A1": True}
    assert evaluate("=COUNT(INDEX(A1,))", cells) == 0
    assert evaluate("=COUNT(A1)", cells) == 0
    assert evaluate("=SUM(INDEX(A1,))", cells) == 0
    assert evaluate("=COUNTIF(INDEX(A1,),TRUE)", cells) == 1
    assert evaluate("=COUNT(INDEX(TRUE,))", {}) == 1
