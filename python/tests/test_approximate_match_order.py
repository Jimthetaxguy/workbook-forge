"""Approximate MATCH/VLOOKUP stop on wrong sort order (Microsoft MATCH page).

``match_type`` -1 requires a descending lookup_array; Microsoft's example
``=MATCH(40,B2:B5,-1)`` on ascending 25/38/40/41 is ``#N/A``. Type 1 /
VLOOKUP TRUE require ascending and must not keep scanning after the first
out-of-order value. Expected positions come from that documentation and
independent order arithmetic, never from either engine.
"""

from workbook_forge import ErrorValue, evaluate


def test_match_type_minus_one_on_ascending_is_na():
    cells = {"B2": 25, "B3": 38, "B4": 40, "B5": 41}
    result = evaluate("=MATCH(40,B2:B5,-1)", cells)
    assert isinstance(result, ErrorValue)
    assert result.code == "#N/A"


def test_match_type_minus_one_on_descending_finds_smallest_ge():
    cells = {"B2": 41, "B3": 40, "B4": 38, "B5": 25}
    assert evaluate("=MATCH(40,B2:B5,-1)", cells) == 2
    assert evaluate("=MATCH(39,B2:B5,-1)", cells) == 2


def test_match_type_one_on_ascending_microsoft_examples():
    cells = {"B2": 25, "B3": 38, "B4": 40, "B5": 41}
    assert evaluate("=MATCH(39,B2:B5,1)", cells) == 2
    assert evaluate("=MATCH(40,B2:B5,1)", cells) == 3
    assert evaluate("=MATCH(41,B2:B5,0)", cells) == 4


def test_match_type_one_stops_at_first_out_of_order():
    cells = {"B2": 25, "B3": 40, "B4": 30, "B5": 20}
    assert evaluate("=MATCH(35,B2:B5,1)", cells) == 1
    assert evaluate("=MATCH(25,B2:B5,1)", cells) == 1


def test_vlookup_approximate_stops_at_first_out_of_order():
    cells = {
        "A1": 25,
        "B1": 1,
        "A2": 40,
        "B2": 2,
        "A3": 30,
        "B3": 3,
        "A4": 20,
        "B4": 4,
    }
    assert evaluate("=VLOOKUP(35,A1:B4,2,TRUE)", cells) == 1
    # Exact hit must keep scanning like MATCH type 1 (largest ≤ lookup): after
    # 40, later values 30 and 20 still qualify until a greater value appears.
    assert evaluate("=VLOOKUP(40,A1:B4,2,TRUE)", cells) == 4
    assert evaluate("=MATCH(40,A1:A4,1)", cells) == 4


def test_vlookup_approximate_duplicates_take_last_le():
    cells = {
        "A1": 10,
        "B1": 1,
        "A2": 20,
        "B2": 2,
        "A3": 20,
        "B3": 3,
        "A4": 30,
        "B4": 4,
    }
    assert evaluate("=VLOOKUP(20,A1:B4,2,TRUE)", cells) == 3
    assert evaluate("=MATCH(20,A1:A4,1)", cells) == 3


def test_approximate_match_skips_bool_among_numbers():
    # Same-type profile: TRUE must not compare as 1 against a numeric lookup.
    cells = {"B2": 10, "B3": True, "B4": 20, "B5": 15}
    assert evaluate("=MATCH(18,B2:B5,1)", cells) == 1
