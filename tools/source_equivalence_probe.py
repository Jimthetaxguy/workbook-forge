"""Engine versus generated-runtime equivalence matrix for source profile 27.

Nobody had measured whether the generated profile runtimes agree with the
engines. This module holds the case table, runs every case through each
implementation and classifies the outcome. It decides nothing.

One row per case; the formula under test is always in ``Calc!D1`` and every
other cell is an authored value. The columns:

- ``python_engine``: ``workbook_forge.evaluate_result``, the formula API.
- ``python_session``: the same Python engine behind a toolkit session
  (``WorkbookModel(backend="python").calculate()``), the cell layer.
- ``rust_engine``: the Rust engine through the native bridge
  (``WorkbookModel(backend="rust").calculate()``).
- ``generated_python`` and ``generated_rust``: the current-profile program that
  the source compiler generates from the exported toolkit workbook
  (``source_graph.compile_workbook``), run through
  ``source_process.run_validated_source`` by ``source_graph.execute``.

Two documented rules separate the formula API from the cell layer, so a case
may name a different formula-API expectation. A blank formula result is
cached as numeric zero at a cell (docs/behavior-profiles.md, "Calculation and
edits"). An engine refusal, which the formula API can only report as a
``#VALUE!`` error value carrying the refusal message, becomes an
``unsupported_formula`` diagnostic in a session. A workbook carrying such a
diagnostic cannot be exported, so refused modes are generated through the
compiler's Program API instead of ``compile_workbook``; ``generated_route``
records which path a row took.

Expected values are hand-derived and each case names its basis: independent
arithmetic, a Microsoft example or statement, or a Workbook Forge profile
named in the docs. None comes from either engine or from a generated runtime.

Each row answers two questions separately. ``agreement``: do the
implementations agree with each other (under the two layer rules)?
``matches_expectation``: do they all give the hand-derived value? The
``classification`` follows: ``agreement`` or ``refusal by design`` when both
hold; ``semantic difference`` or ``test error`` when the implementations
disagree; ``shared deviation`` when they agree with each other but not with
the expectation. A disagreement is never hidden by loosening a comparison.
It is pinned in ``DIVERGENCES`` with the observed values and one
classification, and an unpinned or changed one is reported ``unclassified``.

Usage::

    python tools/source_equivalence_probe.py --output results.json
    python tools/source_equivalence_probe.py --output out.json --function SUM --no-generated-rust
"""
import argparse
from collections import Counter
from dataclasses import dataclass
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile

from workbook_forge import ErrorValue, evaluate_result
from workbook_forge import source_graph as g
from workbook_forge.source_contract import SourceDiagnostic
from workbook_forge.toolkit import WorkbookModel
from workbook_forge.workbook import UnsupportedWorkbook
from workbook_forge.xlsx import export_xlsx

SHEET = "Calc"
TARGET = "D1"
SOURCE_PROFILE = 27
UNAVAILABLE = "unavailable"
CELL_COLUMNS = ("python_session", "rust_engine", "generated_python", "generated_rust")
COLUMNS = ("python_engine", *CELL_COLUMNS)
CLASSIFICATIONS = (
    "agreement", "refusal by design", "semantic difference", "test error", "shared deviation"
)
# How the formula API renders a cell-layer value: a blank before the cell
# caches it as zero, and a refusal before the session types it.
FORMULA_API_FORMS = {"0.0": "blank", "refused:unsupported_formula": "#VALUE!"}


@dataclass(frozen=True)
class Refused:
    """An implementation declined the formula with a typed code instead of a value."""

    code: str


class _Same:
    """The formula API is expected to agree with the cell layer."""

    def __repr__(self):
        return "SAME"


SAME = _Same()
REFUSED = Refused("unsupported_formula")


@dataclass(frozen=True, eq=False)
class Case:
    function: str
    mode: str
    formula: str
    cells: dict
    expected: object
    basis: str
    formula_api: object = SAME

    @property
    def expected_formula_api(self):
        return self.expected if self.formula_api is SAME else self.formula_api


@dataclass(frozen=True)
class Divergence:
    """A pinned disagreement: the observed rendering per column and why it stands."""

    classification: str
    observed: dict
    note: str


def error(code):
    return {"error": code}


# Fruit lookup vectors from fixtures/xlookup-source-cases.v1.json, shared with
# python/tests/test_source_graph_v6.py so the XLOOKUP rows read against the same data.
FRUIT = {
    "A1": "Pear", "A2": "pear", "A3": None, "A4": "Apple", "B1": 10, "B2": 20, "B3": 30, "B4": 40
}
MIXED = {"A1": 1, "A2": "7", "A3": None, "A4": True, "A5": 2.5}
ZERO = {"A1": 0}
SUM_REMARK = (
    "Microsoft WorksheetFunction.Sum remarks: numbers, logical values and numeric text typed "
    "directly are counted; in an array or reference only numbers count and empty cells, "
    "logical values and text are ignored; text that cannot be read as a number is an error"
)
AVERAGE_RANGE = (
    "Microsoft AVERAGE remarks: in a range or reference, text, logical values and empty cells "
    "are ignored and cells holding zero are included"
)
AVERAGE_DIRECT = (
    "Microsoft's two references disagree on direct arguments: WorksheetFunction.Average says "
    "logical values and numeric text typed directly are counted, the Excel AVERAGE page says "
    "they are not; the expectation follows the counted rule, which the compiler manifest "
    "marks provisional, and an Excel observation would settle it"
)
AVERAGE_TEXT_ERROR = (
    "Microsoft AVERAGE remarks: text that cannot be translated into a number causes an error"
)
# Unary plus is the only row that still cites this phrase. The engines do not
# match that report, so the row is a shared deviation. A row the engines match
# names a Workbook Forge profile instead and keeps the unverified note.
REPORTED = "reported Excel behavior, not stated on the Microsoft page; unverified here"
WOULD_SETTLE = "an Excel observation would settle the expectation"
IF_OMITTED_FALSE = (
    "Workbook Forge IF omitted-argument profile (catalog/formulas.json, IF semantics "
    "default): an omitted value_if_false returns FALSE; Microsoft's IF page only marks "
    "the argument optional; " + WOULD_SETTLE
)
IF_TEXT_NOT_LOGICAL = (
    "Workbook Forge logical-test profile: nonempty text is not a logical value, so "
    "logical_test is #VALUE!; " + WOULD_SETTLE
)
XLOOKUP_TEXT_MATCH = (
    "Workbook Forge XLOOKUP exact-match profile (docs/source-graph-v6.md): lookup text "
    "compares without regard to case; that page records these expected values as a local "
    "implementation profile, not an Excel observation; " + WOULD_SETTLE
)
SORT_ORDER = (
    "Excel default sort order places numbers before text before logical values, so the "
    "comparison operators rank them in that order and never coerce across types"
)
XLOOKUP_MODES = (
    "Microsoft documents match_mode -1, 0, 1, 2 and search_mode 1, -1, 2, -2; a value outside "
    "those lists is an invalid argument, and the exact Excel error code is unverified"
)
PROFILE_COMPARISON = (
    "Workbook Forge binary comparison profile (CONTEXT.md), not an Excel observation"
)
SIGNED_ZERO = (
    "Microsoft says IEEE has a concept of -0 and Excel does not "
    "(https://learn.microsoft.com/en-us/office/troubleshoot/excel/floating-point-arithmetic-inaccurate-result)"
)

CASES = [
    # SUM
    Case("SUM", "range_skips_text_logical_blank", "=SUM(A1:A5)", MIXED, 3.5,
         "1 + 2.5 = 3.5; " + SUM_REMARK),
    Case("SUM", "direct_numeric_text_and_logical", '=SUM(A1,"7",TRUE)', MIXED, 9.0,
         "1 + 7 + 1 = 9; " + SUM_REMARK),
    Case("SUM", "cell_reference_text_is_skipped", "=SUM(A2)", MIXED, 0.0,
         "a referenced cell holding the text 7 is ignored; " + SUM_REMARK),
    Case("SUM", "direct_non_numeric_text", '=SUM("abc",1)', MIXED, error("#VALUE!"),
         SUM_REMARK),
    Case("SUM", "error_in_range_propagates", "=SUM(A1:A3)", {"A1": 1, "A2": error("#N/A"), "A3": 2},
         error("#N/A"), "Microsoft general rule: an error value in an argument is the result"),
    Case("SUM", "blank_only_range", "=SUM(A3:A4)", {"A3": None, "A4": None}, 0.0,
         "nothing to add is 0"),
    # IF
    Case("IF", "lazy_untaken_error_branch", "=IF(A1>0,A1*2,1/0)", {"A1": 3}, 6.0,
         "3 > 0 so 3 * 2 = 6; the untaken 1/0 is never evaluated"),
    Case("IF", "taken_error_branch", "=IF(A1>0,1/0,5)", {"A1": 3}, error("#DIV/0!"),
         "the taken branch divides by zero"),
    Case("IF", "two_arguments_false_default", "=IF(A1>5,1)", {"A1": 3}, False,
         "with value_if_false omitted a false test returns FALSE (" + IF_OMITTED_FALSE + ")"),
    Case("IF", "blank_condition_is_false", "=IF(A3,1,2)", {"A3": None}, 2.0,
         "a blank test is FALSE, so the third argument is returned"),
    Case("IF", "numeric_condition_nonzero_is_true", "=IF(A1,1,2)", {"A1": 3}, 1.0,
         "a nonzero number is TRUE"),
    Case("IF", "text_condition_is_value_error", '=IF("abc",1,2)', {}, error("#VALUE!"),
         "text has no truth value, so logical_test is #VALUE! (" + IF_TEXT_NOT_LOGICAL + ")"),
    Case("IF", "numeric_text_cell_condition_is_value_error", "=IF(A2,1,2)", MIXED,
         error("#VALUE!"), "a cell holding the text 7 is text, not a logical value ("
         + IF_TEXT_NOT_LOGICAL + ")"),
    Case("IF", "error_condition_propagates", "=IF(1/0,1,2)", {}, error("#DIV/0!"),
         "an error in logical_test is the result"),
    Case("IF", "blank_cell_branch_result", "=IF(A1>0,A3,1)", {"A1": 3, "A3": None}, 0.0,
         "the taken branch is a blank cell; a cell caches a blank formula result as 0 "
         "(docs/behavior-profiles.md) while the formula API reports the blank",
         formula_api=None),
    # IFERROR
    Case("IFERROR", "div0_takes_fallback", '=IFERROR(A1/A2,"fallback")', {"A1": 6, "A2": 0},
         "fallback", "6/0 is #DIV/0!, so the fallback text is returned"),
    Case("IFERROR", "clean_value_keeps_value", '=IFERROR(A1/A5,"fallback")', {"A1": 6, "A5": 3},
         2.0, "6 / 3 = 2 is not an error"),
    Case("IFERROR", "fallback_not_evaluated_on_clean", "=IFERROR(A1/A5,1/0)", {"A1": 6, "A5": 3},
         2.0, "6 / 3 = 2; the fallback 1/0 is never evaluated"),
    Case("IFERROR", "fallback_error_propagates", "=IFERROR(1/0,1/0)", {}, error("#DIV/0!"),
         "the fallback itself divides by zero"),
    Case("IFERROR", "blank_value_is_empty_text", "=IFERROR(A3,9)", {"A3": None}, "",
         'Microsoft IFERROR: an empty cell in value is treated as the empty string ""'),
    Case("IFERROR", "blank_fallback_is_empty_text", "=IFERROR(1/0,A3)", {"A3": None}, "",
         'Microsoft IFERROR: an empty cell in value_if_error is treated as the empty string ""'),
    Case("IFERROR", "error_cell_takes_fallback", "=IFERROR(A2,A1)", {"A1": 6, "A2": error("#N/A")},
         6.0, "the value cell holds #N/A, so the fallback cell 6 is returned"),
    # AVERAGE
    Case("AVERAGE", "range_skips_text_logical_blank_keeps_zero", "=AVERAGE(A1:A5)",
         {"A1": 4, "A2": 0, "A3": "8", "A4": True, "A5": None}, 2.0,
         "(4 + 0) / 2 = 2; " + AVERAGE_RANGE),
    Case("AVERAGE", "microsoft_example_range_plus_direct", "=AVERAGE(A2:A6,5)",
         {"A2": 10, "A3": 7, "A4": 9, "A5": 27, "A6": 2}, 10.0,
         "Microsoft AVERAGE example: (10 + 7 + 9 + 27 + 2 + 5) / 6 = 10"),
    Case("AVERAGE", "direct_numeric_text_counted", '=AVERAGE("8",4)', {}, 6.0,
         "(8 + 4) / 2 = 6 under the counted rule; " + AVERAGE_DIRECT),
    Case("AVERAGE", "direct_logical_counted", "=AVERAGE(TRUE,3)", {}, 2.0,
         "(1 + 3) / 2 = 2 under the counted rule; " + AVERAGE_DIRECT),
    Case("AVERAGE", "direct_non_numeric_text", '=AVERAGE("abc",3)', {}, error("#VALUE!"),
         AVERAGE_TEXT_ERROR),
    Case("AVERAGE", "direct_logical_text_is_not_numeric", '=AVERAGE("TRUE",3)', {},
         error("#VALUE!"), "the text TRUE is not a text representation of a number; "
         + AVERAGE_TEXT_ERROR),
    Case("AVERAGE", "cell_reference_text_skipped", "=AVERAGE(A3,4)", {"A3": "8"}, 4.0,
         "the referenced text 8 is ignored, so 4 / 1 = 4; " + AVERAGE_RANGE),
    Case("AVERAGE", "blank_only_is_div0", "=AVERAGE(A3:A4)", {"A3": None, "A4": None},
         error("#DIV/0!"), "no numeric value to average divides by a zero count"),
    Case("AVERAGE", "error_in_range_propagates", "=AVERAGE(A1:A3)",
         {"A1": 1, "A2": error("#NUM!"), "A3": 2}, error("#NUM!"),
         "Microsoft general rule: an error value in an argument is the result"),
    # XLOOKUP
    Case("XLOOKUP", "exact_forward", '=XLOOKUP("PEAR",A1:A4,B1:B4)', FRUIT, 10.0,
         "the first match of PEAR without regard to case is row 1 (" + XLOOKUP_TEXT_MATCH + ")"),
    Case("XLOOKUP", "exact_reverse", '=XLOOKUP("pear",A1:A4,B1:B4,,,-1)', FRUIT, 20.0,
         "search_mode -1 searches from the last item, so the row 2 duplicate wins"),
    Case("XLOOKUP", "if_not_found_taken", '=XLOOKUP("missing",A1:A4,B1:B4,"not found")', FRUIT,
         "not found", "no match, so if_not_found is returned"),
    Case("XLOOKUP", "if_not_found_not_taken_lazy", '=XLOOKUP("Pear",A1:A4,B1:B4,1/0)', FRUIT,
         10.0, "row 1 matches, so the 1/0 fallback is never evaluated"),
    Case("XLOOKUP", "if_not_found_blank_cell", '=XLOOKUP("missing",A1:A4,B1:B4,A3)', FRUIT,
         0.0, "no match, so the blank fallback cell is the result; a cell caches a blank "
         "formula result as 0 (docs/behavior-profiles.md) while the formula API reports the blank",
         formula_api=None),
    Case("XLOOKUP", "not_found_default_na", '=XLOOKUP("missing",A1:A4,B1:B4)', FRUIT,
         error("#N/A"), "Microsoft: with if_not_found omitted a miss returns #N/A"),
    Case("XLOOKUP", "blank_lookup_matches_blank_cell", "=XLOOKUP(,A1:A4,B1:B4)", FRUIT, 30.0,
         "Microsoft: an omitted lookup_value finds the blank cells in lookup_array; row 3"),
    Case("XLOOKUP", "numeric_lookup_returns_text", "=XLOOKUP(20,B1:B4,A1:A4)", FRUIT, "pear",
         "20 is row 2 of B1:B4, whose A cell holds pear"),
    Case("XLOOKUP", "numeric_text_does_not_match_number", '=XLOOKUP("10",B1:B4,A1:A4)', FRUIT,
         error("#N/A"), "the text 10 is not the number 10; " + SORT_ORDER),
    Case("XLOOKUP", "logical_lookup_matches_logical", "=XLOOKUP(TRUE,A1:A4,B1:B4)",
         {**FRUIT, "A4": True}, 40.0, "TRUE in row 4 matches the logical lookup value"),
    Case("XLOOKUP", "number_does_not_match_logical", "=XLOOKUP(1,A1:A4,B1:B4)",
         {**FRUIT, "A4": True}, error("#N/A"), "the number 1 is not the logical TRUE; "
         + SORT_ORDER),
    Case("XLOOKUP", "row_vectors", '=XLOOKUP("b",A1:C1,A2:C2)',
         {"A1": "a", "B1": "b", "C1": "c", "A2": 1, "B2": 2, "C2": 3}, 2.0,
         "b is column 2 of the row vector A1:C1, whose A2:C2 cell holds 2"),
    Case("XLOOKUP", "single_cell_arrays", '=XLOOKUP("Pear",A1,B1)', FRUIT, 10.0,
         "a single cell is a one-by-one array; Pear matches A1, so B1 holds the result 10"),
    Case("XLOOKUP", "match_mode_numeric_text_zero", '=XLOOKUP("Pear",A1:A4,B1:B4,,"0")', FRUIT,
         10.0, "the text 0 reads as the number 0, the exact match mode; row 1 holds 10"),
    Case("XLOOKUP", "error_in_scanned_lookup_array", '=XLOOKUP("Apple",C1:C3,B1:B3)',
         {**FRUIT, "C1": "Kiwi", "C2": error("#REF!"), "C3": "Apple"}, error("#REF!"),
         "Microsoft general rule: an error value in an argument is the result; the error "
         "precedes the match in search order"),
    Case("XLOOKUP", "error_after_match_not_reached", '=XLOOKUP("Pear",C1:C3,B1:B3)',
         {**FRUIT, "C1": "Pear", "C2": error("#REF!"), "C3": "x"}, 10.0,
         "Pear matches row 1 before the forward search reaches the error in row 2"),
    Case("XLOOKUP", "approximate_next_smaller", "=XLOOKUP(25,A1:A3,B1:B3,,-1)",
         {"A1": 10, "A2": 20, "A3": 30, "B1": 100, "B2": 200, "B3": 300},
         200.0, "Microsoft XLOOKUP: match_mode -1 is exact or next smaller; among 10,20,30 the "
         "next smaller than 25 is 20, returning 200"),
    Case("XLOOKUP", "approximate_next_larger", "=XLOOKUP(25,A1:A3,B1:B3,,1)",
         {"A1": 10, "A2": 20, "A3": 30, "B1": 100, "B2": 200, "B3": 300},
         300.0, "Microsoft XLOOKUP: match_mode 1 is exact or next larger; among 10,20,30 the "
         "next larger than 25 is 30, returning 300"),
    Case("XLOOKUP", "wildcard", '=XLOOKUP("ap*",A1:A3,B1:B3,,2)',
         {"A1": "apple", "A2": "apricot", "A3": "banana", "B1": 1, "B2": 2, "B3": 3},
         1.0, "Microsoft XLOOKUP: match_mode 2 is wildcard; ap* matches apple first under "
         "forward search, returning 1"),
    Case("XLOOKUP", "binary_ascending_exact", "=XLOOKUP(20,{10,20,30},{100,200,300},,0,2)", {},
         200.0, "Microsoft XLOOKUP: search_mode 2 binary on ascending {10,20,30}; exact hit "
         "at position 2 returns 200"),
    Case("XLOOKUP", "binary_descending_exact", "=XLOOKUP(20,{30,20,10},{300,200,100},,0,-2)", {},
         200.0, "Microsoft XLOOKUP: search_mode -2 binary on descending {30,20,10}; exact hit "
         "at position 2 returns 200"),
    Case("XLOOKUP", "binary_approx_refused", "=XLOOKUP(25,{10,20,30},{100,200,300},,1,2)", {},
         REFUSED, "Microsoft documents approximate match_mode with binary search_mode; "
         "Workbook Forge refuses the combination",
         formula_api=error("#VALUE!")),
    Case("XLOOKUP", "match_mode_fractional_is_invalid", '=XLOOKUP("Pear",A1:A4,B1:B4,,0.5)',
         FRUIT, error("#VALUE!"), XLOOKUP_MODES),
    Case("XLOOKUP", "search_mode_fractional_is_invalid", '=XLOOKUP("Pear",A1:A4,B1:B4,,0,1.5)',
         FRUIT, error("#VALUE!"), XLOOKUP_MODES),
    Case("XLOOKUP", "search_mode_zero_is_invalid", '=XLOOKUP("Pear",A1:A4,B1:B4,,0,0)', FRUIT,
         error("#VALUE!"), XLOOKUP_MODES),
    # ABS (profile 7)
    Case("ABS", "microsoft_negative_literal", "=ABS(-2)", {}, 2.0,
         "Microsoft ABS example: ABS(-2)=2"),
    Case("ABS", "microsoft_positive_literal", "=ABS(2)", {}, 2.0,
         "Microsoft ABS example: ABS(2)=2"),
    Case("ABS", "microsoft_cell_reference", "=ABS(A1)", {"A1": -4}, 4.0,
         "Microsoft ABS example: ABS(A2)=4 when A2 holds -4"),
    Case("ABS", "blank_coerces_to_zero", "=ABS(A3)", MIXED, 0.0,
         "shared Forge scalar numeric coercer: blank becomes 0; abs(0)=0"),
    Case("ABS", "logical_true_is_one", "=ABS(TRUE)", {}, 1.0,
         "shared Forge scalar numeric coercer: TRUE becomes 1"),
    Case("ABS", "numeric_text_coerces", '=ABS("-7")', {}, 7.0,
         "shared Forge scalar numeric coercer: ASCII numeric text becomes a number"),
    Case("ABS", "non_numeric_text_is_value_error", '=ABS("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text is #VALUE!"),
    Case("ABS", "error_propagates", "=ABS(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "Microsoft general rule: an error value in an argument is the result"),
    Case("ABS", "signed_zero_result_is_positive", "=ABS(-0)", {}, 0.0,
         "Workbook Forge clears the sign of a calculated zero; " + SIGNED_ZERO),
    # SIGN (profile 8)
    Case("SIGN", "microsoft_positive_literal", "=SIGN(10)", {}, 1.0,
         "Microsoft SIGN example: SIGN(10)=1"),
    Case("SIGN", "microsoft_zero_expression", "=SIGN(4-4)", {}, 0.0,
         "Microsoft SIGN example: SIGN(4-4)=0"),
    Case("SIGN", "microsoft_negative_literal", "=SIGN(-0.00001)", {}, -1.0,
         "Microsoft SIGN example: SIGN(-0.00001)=-1"),
    Case("SIGN", "microsoft_cell_reference", "=SIGN(A1)", {"A1": -4}, -1.0,
         "independent arithmetic: cell holds -4 so SIGN(A1)=-1"),
    Case("SIGN", "blank_coerces_to_zero", "=SIGN(A3)", MIXED, 0.0,
         "shared Forge scalar numeric coercer: blank becomes 0; SIGN(0)=0"),
    Case("SIGN", "logical_true_is_one", "=SIGN(TRUE)", {}, 1.0,
         "shared Forge scalar numeric coercer: TRUE becomes 1; SIGN(1)=1"),
    Case("SIGN", "numeric_text_coerces", '=SIGN("-7")', {}, -1.0,
         "shared Forge scalar numeric coercer: ASCII numeric text becomes a number"),
    Case("SIGN", "non_numeric_text_is_value_error", '=SIGN("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text is #VALUE!"),
    Case("SIGN", "error_propagates", "=SIGN(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "Microsoft general rule: an error value in an argument is the result"),
    Case("SIGN", "signed_zero_result_is_unsigned", "=SIGN(-0)", {}, 0.0,
         "Workbook Forge clears the sign of a calculated zero; " + SIGNED_ZERO),
    # SQRT (profile 9)
    Case("SQRT", "microsoft_positive_literal", "=SQRT(16)", {}, 4.0,
         "Microsoft SQRT example: SQRT(16)=4"),
    Case("SQRT", "microsoft_negative_is_num_error", "=SQRT(-16)", {}, error("#NUM!"),
         "Microsoft SQRT domain: SQRT(-16)=#NUM!"),
    Case("SQRT", "microsoft_nested_abs", "=SQRT(ABS(-16))", {}, 4.0,
         "Microsoft SQRT example: SQRT(ABS(-16))=4"),
    Case("SQRT", "cell_reference_perfect_square", "=SQRT(A1)", {"A1": 9}, 3.0,
         "independent arithmetic: √9 = 3"),
    Case("SQRT", "blank_coerces_to_zero", "=SQRT(A3)", MIXED, 0.0,
         "shared Forge scalar numeric coercer: blank becomes 0; √0 = 0"),
    Case("SQRT", "logical_true_is_one", "=SQRT(TRUE)", {}, 1.0,
         "shared Forge scalar numeric coercer: TRUE becomes 1; √1 = 1"),
    Case("SQRT", "numeric_text_coerces", '=SQRT("25")', {}, 5.0,
         "shared Forge scalar numeric coercer: ASCII numeric text; √25 = 5"),
    Case("SQRT", "non_numeric_text_is_value_error", '=SQRT("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text returns #VALUE!"),
    Case("SQRT", "error_propagates", "=SQRT(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "typed formula errors propagate through SQRT"),
    Case("SQRT", "zero_result_is_unsigned", "=SQRT(0)", {}, 0.0,
         "independent arithmetic: √0 = 0; " + SIGNED_ZERO),
    # LOG10 (profile 10)
    Case("LOG10", "microsoft_ten", "=LOG10(10)", {}, 1.0,
         "Microsoft LOG10 example: LOG10(10)=1"),
    Case("LOG10", "microsoft_hundred_thousand", "=LOG10(100000)", {}, 5.0,
         "Microsoft LOG10 example: LOG10(100000)=5 (covers printed LOG10(10^5)=5)"),
    Case("LOG10", "independent_hundred", "=LOG10(100)", {}, 2.0,
         "independent arithmetic: log₁₀(100) = 2"),
    Case("LOG10", "zero_is_num_error", "=LOG10(0)", {}, error("#NUM!"),
         "catalog domain_profile: LOG10 of zero is #NUM!"),
    Case("LOG10", "negative_is_num_error", "=LOG10(-10)", {}, error("#NUM!"),
         "catalog domain_profile: LOG10 of a negative is #NUM!"),
    Case("LOG10", "cell_reference_thousand", "=LOG10(A1)", {"A1": 1000}, 3.0,
         "independent arithmetic: log₁₀(1000) = 3"),
    Case("LOG10", "blank_coerces_to_zero_then_num", "=LOG10(A3)", MIXED, error("#NUM!"),
         "shared Forge scalar numeric coercer: blank becomes 0; LOG10(0)=#NUM!"),
    Case("LOG10", "logical_true_is_one", "=LOG10(TRUE)", {}, 0.0,
         "shared Forge scalar numeric coercer: TRUE becomes 1; log₁₀(1) = 0"),
    Case("LOG10", "numeric_text_coerces", '=LOG10("100")', {}, 2.0,
         "shared Forge scalar numeric coercer: ASCII numeric text; log₁₀(100) = 2"),
    Case("LOG10", "non_numeric_text_is_value_error", '=LOG10("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text returns #VALUE!"),
    Case("LOG10", "error_propagates", "=LOG10(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "typed formula errors propagate through LOG10"),
    Case("LOG10", "zero_result_is_unsigned", "=LOG10(1)", {}, 0.0,
         "independent arithmetic: log₁₀(1) = 0; " + SIGNED_ZERO),
    # INT (profile 11)
    Case("INT", "microsoft_positive_fraction", "=INT(8.9)", {}, 8.0,
         "Microsoft INT example: INT(8.9)=8"),
    Case("INT", "microsoft_negative_fraction", "=INT(-8.9)", {}, -9.0,
         "Microsoft INT example: INT(-8.9)=-9 (floor toward −∞)"),
    Case("INT", "independent_positive_integer", "=INT(8)", {}, 8.0,
         "independent arithmetic: already-integer passthrough; INT(8)=8"),
    Case("INT", "independent_negative_integer", "=INT(-8)", {}, -8.0,
         "independent arithmetic: already-integer passthrough; INT(-8)=-8"),
    Case("INT", "independent_half", "=INT(0.5)", {}, 0.0,
         "independent arithmetic: floor(0.5)=0; " + SIGNED_ZERO),
    Case("INT", "independent_negative_half", "=INT(-0.5)", {}, -1.0,
         "independent arithmetic: floor(−0.5)=-1"),
    Case("INT", "cell_reference", "=INT(A1)", {"A1": 2.7}, 2.0,
         "independent arithmetic: floor(2.7)=2"),
    Case("INT", "blank_coerces_to_zero", "=INT(A3)", MIXED, 0.0,
         "shared Forge scalar numeric coercer: blank becomes 0; floor(0)=0; " + SIGNED_ZERO),
    Case("INT", "logical_true_is_one", "=INT(TRUE)", {}, 1.0,
         "shared Forge scalar numeric coercer: TRUE becomes 1; floor(1)=1"),
    Case("INT", "numeric_text_coerces", '=INT("8.9")', {}, 8.0,
         "shared Forge scalar numeric coercer: ASCII numeric text; floor(8.9)=8"),
    Case("INT", "non_numeric_text_is_value_error", '=INT("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text returns #VALUE!"),
    Case("INT", "error_propagates", "=INT(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "typed formula errors propagate through INT"),
    # LN (profile 12)
    Case("LN", "microsoft_one", "=LN(1)", {}, 0.0,
         "Microsoft / independent arithmetic: LN(1)=0"),
    Case("LN", "zero_is_num_error", "=LN(0)", {}, error("#NUM!"),
         "catalog domain_profile: LN of zero is #NUM!"),
    Case("LN", "negative_is_num_error", "=LN(-1)", {}, error("#NUM!"),
         "catalog domain_profile: LN of a negative is #NUM!"),
    Case("LN", "cell_reference_one", "=LN(A1)", {"A1": 1}, 0.0,
         "independent arithmetic: ln(1)=0"),
    Case("LN", "blank_coerces_to_zero_then_num", "=LN(A3)", MIXED, error("#NUM!"),
         "shared Forge scalar numeric coercer: blank becomes 0; LN(0)=#NUM!"),
    Case("LN", "logical_true_is_one", "=LN(TRUE)", {}, 0.0,
         "shared Forge scalar numeric coercer: TRUE becomes 1; ln(1)=0; " + SIGNED_ZERO),
    Case("LN", "numeric_text_coerces", '=LN("1")', {}, 0.0,
         "shared Forge scalar numeric coercer: ASCII numeric text; ln(1)=0; " + SIGNED_ZERO),
    Case("LN", "non_numeric_text_is_value_error", '=LN("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text returns #VALUE!"),
    Case("LN", "error_propagates", "=LN(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "typed formula errors propagate through LN"),
    # EXP (profile 13)
    Case("EXP", "microsoft_zero", "=EXP(0)", {}, 1.0,
         "Microsoft / independent arithmetic: EXP(0)=1"),
    Case("EXP", "overflow_is_num_error", "=EXP(1000)", {}, error("#NUM!"),
         "independent: platform exp(1000) is non-finite / overflows → profile #NUM!"),
    Case("EXP", "cell_reference_zero", "=EXP(A1)", {"A1": 0}, 1.0,
         "independent arithmetic: e^0=1"),
    Case("EXP", "blank_coerces_to_zero", "=EXP(A3)", MIXED, 1.0,
         "shared Forge scalar numeric coercer: blank becomes 0; EXP(0)=1"),
    Case("EXP", "logical_false_is_zero", "=EXP(FALSE)", {}, 1.0,
         "shared Forge scalar numeric coercer: FALSE becomes 0; EXP(0)=1"),
    Case("EXP", "numeric_text_coerces", '=EXP("0")', {}, 1.0,
         "shared Forge scalar numeric coercer: ASCII numeric text; EXP(0)=1"),
    Case("EXP", "non_numeric_text_is_value_error", '=EXP("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text returns #VALUE!"),
    Case("EXP", "error_propagates", "=EXP(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "typed formula errors propagate through EXP"),
    # DEGREES (profile 14)
    Case("DEGREES", "microsoft_zero", "=DEGREES(0)", {}, 0.0,
         "independent arithmetic: 0 × (180/π) = 0; " + SIGNED_ZERO),
    Case("DEGREES", "microsoft_pi_surface", "=DEGREES(A1)", {"A1": 3.141592653589793}, 180.0,
         "Microsoft surface DEGREES(PI())=180 via independently authored binary64 π "
         "(3.141592653589793); factor 180/π formed before multiply"),
    Case("DEGREES", "cell_reference_zero", "=DEGREES(A1)", {"A1": 0}, 0.0,
         "independent arithmetic: 0 × (180/π) = 0; " + SIGNED_ZERO),
    Case("DEGREES", "blank_coerces_to_zero", "=DEGREES(A3)", MIXED, 0.0,
         "shared Forge scalar numeric coercer: blank becomes 0; DEGREES(0)=0; " + SIGNED_ZERO),
    Case("DEGREES", "logical_false_is_zero", "=DEGREES(FALSE)", {}, 0.0,
         "shared Forge scalar numeric coercer: FALSE becomes 0; DEGREES(0)=0; " + SIGNED_ZERO),
    Case("DEGREES", "numeric_text_coerces", '=DEGREES("0")', {}, 0.0,
         "shared Forge scalar numeric coercer: ASCII numeric text; DEGREES(0)=0; " + SIGNED_ZERO),
    Case("DEGREES", "non_numeric_text_is_value_error", '=DEGREES("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text returns #VALUE!"),
    Case("DEGREES", "error_propagates", "=DEGREES(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "typed formula errors propagate through DEGREES"),
    # RADIANS (profile 15)
    Case("RADIANS", "microsoft_zero", "=RADIANS(0)", {}, 0.0,
         "independent arithmetic: 0 × (π/180) = 0; " + SIGNED_ZERO),
    Case("RADIANS", "microsoft_180_surface", "=RADIANS(A1)", {"A1": 180}, 3.141592653589793,
         "Microsoft surface radians(180°)=π via independent factor π/180 formed before "
         "multiply; authored expectation is binary64 π (3.141592653589793), not engine-derived"),
    Case("RADIANS", "cell_reference_zero", "=RADIANS(A1)", {"A1": 0}, 0.0,
         "independent arithmetic: 0 × (π/180) = 0; " + SIGNED_ZERO),
    Case("RADIANS", "blank_coerces_to_zero", "=RADIANS(A3)", MIXED, 0.0,
         "shared Forge scalar numeric coercer: blank becomes 0; RADIANS(0)=0; " + SIGNED_ZERO),
    Case("RADIANS", "logical_false_is_zero", "=RADIANS(FALSE)", {}, 0.0,
         "shared Forge scalar numeric coercer: FALSE becomes 0; RADIANS(0)=0; " + SIGNED_ZERO),
    Case("RADIANS", "numeric_text_coerces", '=RADIANS("0")', {}, 0.0,
         "shared Forge scalar numeric coercer: ASCII numeric text; RADIANS(0)=0; " + SIGNED_ZERO),
    Case("RADIANS", "non_numeric_text_is_value_error", '=RADIANS("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text returns #VALUE!"),
    Case("RADIANS", "error_propagates", "=RADIANS(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "typed formula errors propagate through RADIANS"),
    # TRUNC (profile 16)
    Case("TRUNC", "microsoft_positive", "=TRUNC(8.9)", {}, 8.0,
         "Microsoft TRUNC(8.9)=8; toward-zero truncation; independent arithmetic"),
    Case("TRUNC", "microsoft_negative", "=TRUNC(-8.9)", {}, -8.0,
         "Microsoft TRUNC(-8.9)=-8; toward zero, not floor; independent arithmetic"),
    Case("TRUNC", "arity2_digits_zero", "=TRUNC(8.9,0)", {}, 8.0,
         "independent arithmetic: TRUNC(8.9,0) with explicit num_digits 0 equals 8"),
    Case("TRUNC", "boundary_precision_two", "=TRUNC(19.99,2)", {}, 19.99,
         "Forge boundary rule / written decimal: TRUNC(19.99,2)=19.99, not scale-then-trunc 19.98"),
    Case("TRUNC", "boundary_precision_two_fraction", "=TRUNC(0.29,2)", {}, 0.29,
         "Forge boundary rule / written decimal: TRUNC(0.29,2)=0.29, not scale-then-trunc 0.28"),
    Case("TRUNC", "scale_overflow_preserves_finite", "=TRUNC(10,308)", {}, 10.0,
         "independent: nothing stored below place 10^-308, so finite 10 is preserved"),
    Case("TRUNC", "cell_reference", "=TRUNC(A1)", {"A1": 2.9}, 2.0,
         "independent arithmetic: toward-zero truncate of 2.9 is 2"),
    Case("TRUNC", "blank_coerces_to_zero", "=TRUNC(A3)", MIXED, 0.0,
         "shared Forge scalar numeric coercer: blank becomes 0; TRUNC(0)=0; " + SIGNED_ZERO),
    Case("TRUNC", "logical_true_is_one", "=TRUNC(TRUE)", {}, 1.0,
         "shared Forge scalar numeric coercer: TRUE becomes 1; TRUNC(1)=1"),
    Case("TRUNC", "numeric_text_coerces", '=TRUNC("8.9")', {}, 8.0,
         "shared Forge scalar numeric coercer: ASCII numeric text; TRUNC(8.9)=8"),
    Case("TRUNC", "non_numeric_text_is_value_error", '=TRUNC("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text returns #VALUE!"),
    Case("TRUNC", "error_propagates", "=TRUNC(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "typed formula errors propagate through TRUNC"),
    # PI (profile 17)
    Case("PI", "platform_binary64_pi", "=PI()", {}, 3.141592653589793,
         "catalog / independent platform binary64 π (3.141592653589793); "
         "Microsoft documents 15-digit surface 3.14159265358979 — never engine-derived"),
    Case("PI", "degrees_pi_nest_180", "=DEGREES(PI())", {}, 180.0,
         "Microsoft DEGREES(PI())=180 once both functions are on the source dialect; "
         "factor-first multiply already pinned in DEGREES"),
    # COS (profile 18)
    Case("COS", "zero_is_one", "=COS(0)", {}, 1.0,
         "independent: cos(0)=1; Microsoft COS(0) surface"),
    Case("COS", "radians_60_platform_half", "=COS(RADIANS(60))", {}, 0.5000000000000001,
         "Microsoft prints COS(RADIANS(60))=0.5; independent platform binary64 cosine "
         "of RADIANS(60) is 0.5000000000000001 (formula-cases use ROUND(...,1) for the "
         "printed surface) — never engine-derived"),
    Case("COS", "sixty_pi_over_180_platform_half", "=COS(60*PI()/180)", {}, 0.5000000000000001,
         "Microsoft prints COS(60*PI()/180)=0.5; same independent platform binary64 "
         "surface as COS(RADIANS(60))"),
    Case("COS", "blank_is_one", "=COS(A3)", MIXED, 1.0,
         "shared Forge scalar numeric coercer: blank becomes 0; cos(0)=1"),
    Case("COS", "logical_false_is_one", "=COS(FALSE)", {}, 1.0,
         "shared Forge scalar numeric coercer: FALSE becomes 0; cos(0)=1"),
    Case("COS", "numeric_text_zero_is_one", '=COS("0")', {}, 1.0,
         "shared Forge scalar numeric coercer: ASCII numeric text; cos(0)=1"),
    Case("COS", "non_numeric_text_is_value_error", '=COS("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text returns #VALUE!"),
    Case("COS", "error_propagates", "=COS(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "typed formula errors propagate through COS"),
    # SIN (profile 19)
    Case("SIN", "zero_is_zero", "=SIN(0)", {}, 0.0,
         "independent: sin(0)=0; Microsoft SIN(0) surface; unsigned zero"),
    Case("SIN", "radians_30_platform_half", "=SIN(RADIANS(30))", {}, 0.49999999999999994,
         "Microsoft prints SIN(RADIANS(30))=0.5; independent platform binary64 sine "
         "of RADIANS(30) is 0.49999999999999994 (formula-cases use ROUND(...,1) for the "
         "printed surface) — never engine-derived"),
    Case("SIN", "thirty_pi_over_180_platform_half", "=SIN(30*PI()/180)", {}, 0.49999999999999994,
         "Microsoft prints SIN(30*PI()/180)=0.5; same independent platform binary64 "
         "surface as SIN(RADIANS(30))"),
    Case("SIN", "blank_is_zero", "=SIN(A3)", MIXED, 0.0,
         "shared Forge scalar numeric coercer: blank becomes 0; sin(0)=0"),
    Case("SIN", "logical_false_is_zero", "=SIN(FALSE)", {}, 0.0,
         "shared Forge scalar numeric coercer: FALSE becomes 0; sin(0)=0"),
    Case("SIN", "numeric_text_zero_is_zero", '=SIN("0")', {}, 0.0,
         "shared Forge scalar numeric coercer: ASCII numeric text; sin(0)=0"),
    Case("SIN", "non_numeric_text_is_value_error", '=SIN("abc")', {}, error("#VALUE!"),
         "shared Forge scalar numeric coercer: nonnumeric text returns #VALUE!"),
    Case("SIN", "error_propagates", "=SIN(A7)", {"A7": error("#N/A")}, error("#N/A"),
         "typed formula errors propagate through SIN"),
    # ISNUMBER (profile 20) — type-test; errors return FALSE (do not propagate)
    Case("ISNUMBER", "number_literal_true", "=ISNUMBER(4)", {}, True,
         "Microsoft IS functions: ISNUMBER is TRUE when value is a number"),
    Case("ISNUMBER", "zero_is_number", "=ISNUMBER(0)", {}, True,
         "independent: numeric zero is a number"),
    Case("ISNUMBER", "date_serial_literal_true", "=ISNUMBER(44927)", {}, True,
         "catalog type_profile: date/time serials count as numeric"),
    Case("ISNUMBER", "numeric_text_false", '=ISNUMBER("2")', {}, False,
         "catalog type_profile / shared fixture isnumber-text: numeric text is not a number"),
    Case("ISNUMBER", "logical_true_false", "=ISNUMBER(TRUE)", {}, False,
         "catalog type_profile: logicals return FALSE"),
    Case("ISNUMBER", "logical_false_false", "=ISNUMBER(FALSE)", {}, False,
         "catalog type_profile: logicals return FALSE"),
    Case("ISNUMBER", "blank_is_false", "=ISNUMBER(A3)", MIXED, False,
         "catalog type_profile: blanks return FALSE"),
    Case("ISNUMBER", "error_is_false", "=ISNUMBER(A7)", {"A7": error("#N/A")}, False,
         "catalog type_profile: errors return FALSE rather than propagating"),
    # ISTEXT (profile 21) — type-test; errors return FALSE (do not propagate)
    Case("ISTEXT", "text_literal_true", '=ISTEXT("abc")', {}, True,
         "Microsoft IS functions: ISTEXT is TRUE when value is text"),
    Case("ISTEXT", "empty_text_true", '=ISTEXT("")', {}, True,
         "catalog type_profile: empty text is text"),
    Case("ISTEXT", "numeric_text_true", '=ISTEXT("2")', {}, True,
         "catalog type_profile / independent: numeric text is still text (no coerce)"),
    Case("ISTEXT", "number_literal_false", "=ISTEXT(4)", {}, False,
         "catalog type_profile: numbers return FALSE"),
    Case("ISTEXT", "zero_is_false", "=ISTEXT(0)", {}, False,
         "catalog type_profile: numbers return FALSE"),
    Case("ISTEXT", "logical_true_false", "=ISTEXT(TRUE)", {}, False,
         "catalog type_profile: logicals return FALSE"),
    Case("ISTEXT", "logical_false_false", "=ISTEXT(FALSE)", {}, False,
         "catalog type_profile: logicals return FALSE"),
    Case("ISTEXT", "blank_is_false", "=ISTEXT(A3)", MIXED, False,
         "catalog type_profile: blanks return FALSE (distinct from empty text)"),
    Case("ISTEXT", "error_is_false", "=ISTEXT(A7)", {"A7": error("#N/A")}, False,
         "catalog type_profile: errors return FALSE rather than propagating"),
    # ISBLANK (profile 22) — blank-test; errors return FALSE (do not propagate)
    Case("ISBLANK", "blank_ref_true", "=ISBLANK(A3)", MIXED, True,
         "Microsoft IS functions / catalog blank_profile: empty cell is blank"),
    Case("ISBLANK", "empty_text_false", '=ISBLANK("")', {}, False,
         "catalog blank_profile: empty text is not blank"),
    Case("ISBLANK", "stored_empty_text_false", "=ISBLANK(A2)", {"A2": ""}, False,
         "catalog blank_profile: stored empty text is not blank"),
    Case("ISBLANK", "number_literal_false", "=ISBLANK(4)", {}, False,
         "independent / MS: numbers are not empty cells"),
    Case("ISBLANK", "zero_is_false", "=ISBLANK(0)", {}, False,
         "independent / MS: numbers are not empty cells"),
    Case("ISBLANK", "logical_true_false", "=ISBLANK(TRUE)", {}, False,
         "independent / MS: logicals are not empty cells"),
    Case("ISBLANK", "logical_false_false", "=ISBLANK(FALSE)", {}, False,
         "independent / MS: logicals are not empty cells"),
    Case("ISBLANK", "text_literal_false", '=ISBLANK("abc")', {}, False,
         "independent / MS: text is not blank"),
    Case("ISBLANK", "error_is_false", "=ISBLANK(A7)", {"A7": error("#N/A")}, False,
         "IS-family pattern: errors return FALSE rather than propagating"),
    # ISLOGICAL (profile 23) — Boolean type-test; errors return FALSE (do not propagate)
    Case("ISLOGICAL", "logical_true", "=ISLOGICAL(TRUE)", {}, True,
         "Microsoft IS functions / catalog type_profile: TRUE is a logical"),
    Case("ISLOGICAL", "logical_false", "=ISLOGICAL(FALSE)", {}, True,
         "independent / MS: FALSE is a logical"),
    Case("ISLOGICAL", "text_true_false", '=ISLOGICAL("TRUE")', {}, False,
         "MS IS functions Example 1: text TRUE is not a logical"),
    Case("ISLOGICAL", "text_false_false", '=ISLOGICAL("FALSE")', {}, False,
         "independent / MS: text FALSE is not a logical (no coerce)"),
    Case("ISLOGICAL", "number_literal_false", "=ISLOGICAL(4)", {}, False,
         "catalog type_profile: numbers return FALSE"),
    Case("ISLOGICAL", "zero_is_false", "=ISLOGICAL(0)", {}, False,
         "catalog type_profile: 0 is not Boolean FALSE"),
    Case("ISLOGICAL", "text_literal_false", '=ISLOGICAL("abc")', {}, False,
         "independent / MS: text is not a logical"),
    Case("ISLOGICAL", "empty_text_false", '=ISLOGICAL("")', {}, False,
         "independent / catalog: empty text is text, not Boolean"),
    Case("ISLOGICAL", "blank_is_false", "=ISLOGICAL(A3)", MIXED, False,
         "catalog type_profile: blanks return FALSE"),
    Case("ISLOGICAL", "error_is_false", "=ISLOGICAL(A7)", {"A7": error("#N/A")}, False,
         "catalog type_profile: errors return FALSE rather than propagating"),
    # ISNA (profile 25) — #N/A only; other errors/values return FALSE (do not propagate)
    Case("ISNA", "ms_na_cell_true", "=ISNA(A6)", {"A4": error("#REF!"), "A6": error("#N/A")}, True,
         "Microsoft IS functions Example 2: ISNA on #N/A is TRUE"),
    Case("ISNA", "ms_ref_false", "=ISNA(A4)", {"A4": error("#REF!"), "A6": error("#N/A")}, False,
         "Microsoft IS functions Example 2: ISNA on #REF! is FALSE"),
    Case("ISNA", "error_literal_na", "=ISNA(#N/A)", {}, True,
         "Microsoft / catalog: ISNA on #N/A literal is TRUE"),
    Case("ISNA", "value_error_false", "=ISNA(#VALUE!)", {}, False,
         "Microsoft IS taxonomy: ISNA is TRUE only for #N/A"),
    Case("ISNA", "number_false", "=ISNA(42)", {}, False,
         "Microsoft IS functions: non-error values return FALSE"),
    Case("ISNA", "logical_false", "=ISNA(TRUE)", {}, False,
         "independent / IS-family: logicals are not #N/A"),
    Case("ISNA", "blank_false", "=ISNA(A1)", {"A1": None}, False,
         "independent / IS-family: blanks are not #N/A"),
    # ISERR (profile 26) — any supported error except #N/A; other values return FALSE
    Case("ISERR", "ms_ref_true", "=ISERR(A4)", {"A4": error("#REF!"), "A6": error("#N/A")}, True,
         "Microsoft IS taxonomy: ISERR is TRUE for any supported error except #N/A; #REF! qualifies"),
    Case("ISERR", "ms_na_cell_false", "=ISERR(A6)", {"A4": error("#REF!"), "A6": error("#N/A")}, False,
         "Microsoft IS functions Example 2: ISERR on #N/A is FALSE"),
    Case("ISERR", "value_error_true", "=ISERR(#VALUE!)", {}, True,
         "Microsoft IS taxonomy / catalog: ISERR matches #VALUE!"),
    Case("ISERR", "error_literal_na", "=ISERR(#N/A)", {}, False,
         "Microsoft / catalog: ISERR excludes #N/A"),
    Case("ISERR", "number_false", "=ISERR(42)", {}, False,
         "Microsoft IS functions: non-error values return FALSE"),
    Case("ISERR", "logical_false", "=ISERR(TRUE)", {}, False,
         "independent / IS-family: logicals are not errors"),
    Case("ISERR", "blank_false", "=ISERR(A1)", {"A1": None}, False,
         "independent / IS-family: blanks are not errors"),
    Case("ISERR", "name_error_true", "=ISERR(#NAME?)", {}, True,
         "Microsoft IS taxonomy / catalog: ISERR matches #NAME?"),
    # ISERROR (profile 27) — any supported error including #N/A; other values return FALSE
    Case("ISERROR", "ms_ref_true", "=ISERROR(A4)", {"A4": error("#REF!"), "A6": error("#N/A")}, True,
         "Microsoft IS functions Example 2: ISERROR on #REF! is TRUE"),
    Case("ISERROR", "ms_na_cell_true", "=ISERROR(A6)", {"A4": error("#REF!"), "A6": error("#N/A")}, True,
         "Microsoft IS taxonomy: ISERROR matches #N/A; Example 2 does not print this cell"),
    Case("ISERROR", "value_error_true", "=ISERROR(#VALUE!)", {}, True,
         "Microsoft IS taxonomy / catalog: ISERROR matches #VALUE!"),
    Case("ISERROR", "error_literal_na", "=ISERROR(#N/A)", {}, True,
         "Microsoft / catalog: ISERROR matches #N/A"),
    Case("ISERROR", "null_error_true", "=ISERROR(#NULL!)", {}, True,
         "Microsoft IS taxonomy / catalog: ISERROR matches #NULL!"),
    Case("ISERROR", "div0_calculation_true", "=ISERROR(1/0)", {}, True,
         "independent: division by zero yields #DIV/0!, which ISERROR matches"),
    Case("ISERROR", "number_false", "=ISERROR(42)", {}, False,
         "Microsoft IS functions: non-error values return FALSE"),
    Case("ISERROR", "logical_false", "=ISERROR(TRUE)", {}, False,
         "independent / IS-family: logicals are not errors"),
    Case("ISERROR", "blank_false", "=ISERROR(A1)", {"A1": None}, False,
         "independent / IS-family: blanks are not errors"),
    Case("ISERROR", "name_error_true", "=ISERROR(#NAME?)", {}, True,
         "Microsoft IS taxonomy / catalog: ISERROR matches #NAME?"),
    # Operators of the profile dialect: + - * / unary signs and the six comparisons
    Case("OPERATORS", "arithmetic_precedence", "=1+2*3-8/4", {}, 5.0,
         "1 + 6 - 2 = 5"),
    Case("OPERATORS", "numeric_text_coerces", "=A2+1", MIXED, 8.0,
         "the text 7 reads as 7 in arithmetic; 7 + 1 = 8"),
    Case("OPERATORS", "logical_coerces_in_arithmetic", "=TRUE+1", {}, 2.0,
         "TRUE is 1 in arithmetic; 1 + 1 = 2"),
    Case("OPERATORS", "blank_is_zero_in_arithmetic", "=A3*3", MIXED, 0.0,
         "a blank is 0 in arithmetic; 0 * 3 = 0"),
    Case("OPERATORS", "non_numeric_text_arithmetic", '="abc"+1', {}, error("#VALUE!"),
         "Microsoft: text that cannot be converted to a number in arithmetic is #VALUE!"),
    Case("OPERATORS", "division_by_zero", "=A1/A3", MIXED, error("#DIV/0!"),
         "Microsoft: dividing by a zero or blank cell is #DIV/0!"),
    Case("OPERATORS", "unary_minus_on_numeric_text", "=-A2", MIXED, -7.0,
         "the text 7 reads as 7; its negation is -7"),
    Case("OPERATORS", "unary_minus_on_blank_is_zero", "=-A3", MIXED, 0.0,
         "a blank is 0, and -(+0) is 0 because " + SIGNED_ZERO),
    Case("OPERATORS", "zero_times_negative_is_zero", "=A1*-1", ZERO, 0.0,
         "0 * -1 is 0 because " + SIGNED_ZERO),
    Case("OPERATORS", "unary_plus_leaves_text", "=+A2", MIXED, "7",
         "unary plus is the identity and does not coerce its operand, so the text 7 stays text "
         "(" + REPORTED + ")"),
    Case("OPERATORS", "overflow_is_num_error", "=1E308*10", {}, error("#NUM!"),
         "Microsoft documents 9.99999999999999E+307 as the largest number; the #NUM! code is "
         "a Workbook Forge profile (docs/behavior-profiles.md, General)"),
    Case("OPERATORS", "text_equality_ascii_case_insensitive", '="Pear"="PEAR"', {}, True,
         "the = operator compares ASCII text without regard to case (" + PROFILE_COMPARISON
         + "; Microsoft's EXACT page offers EXACT as the case-sensitive comparison; "
         + WOULD_SETTLE + ")"),
    Case("OPERATORS", "text_relational_order", '="apple"<"Banana"', {}, True,
         "case-insensitive text order: a precedes b"),
    Case("OPERATORS", "number_text_equality_is_false", '=1="1"', {}, False, SORT_ORDER),
    Case("OPERATORS", "number_text_inequality_is_true", '=1<>"1"', {}, True, SORT_ORDER),
    Case("OPERATORS", "number_ranks_below_text", '=1<"a"', {}, True, SORT_ORDER),
    Case("OPERATORS", "logical_ranks_above_number", "=TRUE>1", {}, True, SORT_ORDER),
    Case("OPERATORS", "logical_number_equality_is_false", "=TRUE=1", {}, False, SORT_ORDER),
    Case("OPERATORS", "blank_equals_zero", "=A3=0", MIXED, True,
         "a blank compared with a number is 0"),
    Case("OPERATORS", "blank_equals_empty_text", '=A3=""', MIXED, True,
         "a blank compared with text is the empty string"),
    Case("OPERATORS", "blank_equals_false", "=A3=FALSE", MIXED, True,
         "a blank compared with a logical value is FALSE"),
    Case("OPERATORS", "error_operands_left_first", '=(1/0)<("abc"+1)', {}, error("#DIV/0!"),
         "both operands are errors; the left one is reported (" + PROFILE_COMPARISON + ")"),
    Case("OPERATORS", "non_ascii_text_compares_exactly", '="é"="É"', {}, False,
         "non-ASCII text compares exactly, so the accented pair differs (" + PROFILE_COMPARISON
         + "; Excel's collation is unverified)"),
    Case("OPERATORS", "ascii_text_ranks_below_non_ascii", '="A"<"é"', {}, True,
         "with a non-ASCII operand the UTF-8 bytes compare, and A (0x41) precedes é (0xC3 0xA9) "
         "(" + PROFILE_COMPARISON + ")"),
]

# Pinned disagreements. Key: (function, mode). Every other row must agree with
# itself and its expectation; a new disagreement is reported as unclassified
# until it is examined and added here with the observed renderings and one
# classification. Columns absent from an installation are not compared.
DIVERGENCES = {
    ("XLOOKUP", "binary_ascending_exact"): Divergence(
        "semantic difference",
        {"python_engine": "200.0", "python_session": "200.0", "rust_engine": "200.0",
         "generated_python": "refused:unsupported_formula",
         "generated_rust": "refused:unsupported_formula"},
        "Both engines implement exact match_mode 0 with ascending binary search_mode 2 on "
        "sorted inputs. Source profile 24 still compiles only linear search_mode 1/-1, so "
        "the generated runtimes refuse the cell.",
    ),
    ("XLOOKUP", "binary_descending_exact"): Divergence(
        "semantic difference",
        {"python_engine": "200.0", "python_session": "200.0", "rust_engine": "200.0",
         "generated_python": "refused:unsupported_formula",
         "generated_rust": "refused:unsupported_formula"},
        "Both engines implement exact match_mode 0 with descending binary search_mode -2 on "
        "sorted inputs. Source profile 24 still compiles only linear search_mode 1/-1, so "
        "the generated runtimes refuse the cell.",
    ),
    ("OPERATORS", "unary_plus_leaves_text"): Divergence(
        "shared deviation",
        {"python_engine": "7.0", "python_session": "7.0", "rust_engine": "7.0",
         "generated_python": "7.0", "generated_rust": "7.0"},
        "Every implementation coerces the operand of unary plus to a number, so the text 7 "
        "becomes 7.0; Excel is reported to return the operand unchanged. An Excel observation "
        "would settle the expectation.",
    ),
}


def case_id(case):
    return f"{case.function}-{case.mode}"


def render(value):
    """One comparable, JSON-friendly spelling per value kind; -0.0 keeps its sign."""
    if isinstance(value, Refused):
        return f"refused:{value.code}"
    if isinstance(value, ErrorValue):
        return value.code
    if isinstance(value, dict):
        return value["error"]
    if value is None:
        return "blank"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(float(value))
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    raise TypeError(f"unrenderable result {value!r}")


def rust_engine_available():
    return importlib.util.find_spec("workbook_forge._native") is not None


def rustc_available():
    return shutil.which("rustc") is not None


def python_engine(case):
    cells = {
        address: ErrorValue(value["error"]) if isinstance(value, dict) else value
        for address, value in case.cells.items()
    }
    return evaluate_result(case.formula, cells, SHEET)


def _model(case, backend):
    model = WorkbookModel(sheets=[SHEET], backend=backend)
    for address, value in case.cells.items():
        model.set_value(SHEET, address, value)
    model.set_formula(SHEET, TARGET, case.formula)
    return model


def session(case, backend):
    report = _model(case, backend).calculate()
    for item in report["diagnostics"]:
        if item.get("sheet") == SHEET and item.get("address") == TARGET:
            return Refused(item["code"])
    if report["diagnostics"]:
        raise AssertionError(f"diagnostic outside {TARGET}: {report['diagnostics']}")
    return report["values"][f"{SHEET}!{TARGET}"]


def generated_programs(case, directory, languages):
    """Generate, run and read back Calc!D1 for each language; also the route taken."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "source.xlsx"
    try:
        export_xlsx(_model(case, "python"), source)
        route = "compile_workbook"
    except UnsupportedWorkbook:
        # The engine refused the formula, so the toolkit will not export the
        # workbook; build the same program through the compiler's Program API.
        route = "program_api"
    prefix = g.sheet_prefix(SHEET)
    results = {}
    for language in languages:
        try:
            if route == "compile_workbook":
                code, _ = g.compile_workbook(source, language, version=SOURCE_PROFILE)
            else:
                node = g.from_excel(g.parse_expression(case.formula), SHEET, version=SOURCE_PROFILE)
                defaults = {
                    prefix + address: g.scalar(value) for address, value in case.cells.items()
                }
                program = g.Program(
                    SHEET, defaults, {prefix + TARGET: node}, (SHEET,), SOURCE_PROFILE
                )
                code = g.generate(program, language)
            path = directory / ("program.py" if language == "python" else "program.rs")
            path.write_text(code, encoding="utf-8")
            values = g.execute(path, language, {}, directory / f"binary-{language}")
        except SourceDiagnostic as diagnostic:
            results[language] = Refused(diagnostic.code)
        else:
            results[language] = values[prefix + TARGET]
    return results, route


def implementations_agree(row):
    """Cell-layer columns agree, the formula API shows that value or its layer form, and
    the generated programs came from the route the session's verdict calls for."""
    if row["generated_route"] != row["expected_route"]:
        return False
    values = {row[column] for column in CELL_COLUMNS if row[column] != UNAVAILABLE}
    if len(values) != 1:
        return False
    value = values.pop()
    return row["python_engine"] in {value, FORMULA_API_FORMS.get(value)}


def matches_expectation(row):
    wanted = {"python_engine": row["expected_formula_api"]}
    wanted.update({column: row["expected"] for column in CELL_COLUMNS})
    return all(row[column] in {UNAVAILABLE, want} for column, want in wanted.items())


def classify(row, case):
    agree = implementations_agree(row)
    matched = matches_expectation(row)
    row["agreement"] = agree
    row["matches_expectation"] = matched
    if agree and matched:
        refused = isinstance(case.expected, Refused)
        row["classification"] = "refusal by design" if refused else "agreement"
        row["note"] = ""
        return row
    allowed = {"shared deviation"} if agree else {"semantic difference", "test error"}
    divergence = DIVERGENCES.get((case.function, case.mode))
    pinned = (
        divergence is not None
        and divergence.classification in allowed
        and all(row[column] in {UNAVAILABLE, observed}
                for column, observed in divergence.observed.items())
    )
    if pinned:
        row["classification"] = divergence.classification
        row["note"] = divergence.note
    else:
        observed = {column: row[column] for column in COLUMNS}
        observed["generated_route"] = row["generated_route"]
        row["classification"] = "unclassified"
        row["note"] = "not pinned in DIVERGENCES: " + json.dumps(observed, ensure_ascii=False)
    return row


def run_case(case, directory, *, rust_engine=True, generated_rust=True):
    python_session = session(case, "python")
    row = {
        "function": case.function,
        "mode": case.mode,
        "formula": case.formula,
        "expected": render(case.expected),
        "expected_formula_api": render(case.expected_formula_api),
        "basis": case.basis,
        "python_engine": render(python_engine(case)),
        "python_session": render(python_session),
        "rust_engine": render(session(case, "rust")) if rust_engine else UNAVAILABLE,
    }
    languages = ("python", "rust") if generated_rust else ("python",)
    programs, route = generated_programs(case, directory, languages)
    row["generated_python"] = render(programs["python"])
    row["generated_rust"] = render(programs["rust"]) if generated_rust else UNAVAILABLE
    # Export refuses a workbook whose Python session reported a diagnostic, and
    # only then; any other route switch is a change in export that must show.
    row["expected_route"] = (
        "program_api" if isinstance(python_session, Refused) else "compile_workbook"
    )
    row["generated_route"] = route
    return classify(row, case)


def build_matrix(cases, *, rust_engine, generated_rust):
    with tempfile.TemporaryDirectory(prefix="forge-equivalence-") as directory:
        rows = [
            run_case(case, Path(directory) / str(index), rust_engine=rust_engine,
                     generated_rust=generated_rust)
            for index, case in enumerate(cases)
        ]
    summary = Counter(row["classification"] for row in rows)
    return {
        "record": "engine versus generated-runtime equivalence matrix",
        "source_profile": SOURCE_PROFILE,
        "functions": sorted({case.function for case in cases}),
        "columns": {
            "python_engine": "workbook_forge.evaluate_result (formula API)",
            "python_session": "Python engine through WorkbookModel(backend='python').calculate()",
            "rust_engine": "Rust engine through the native bridge, WorkbookModel(backend='rust')",
            "generated_python": "generated profile-6 Python program via run_validated_source",
            "generated_rust": "generated profile-6 Rust program compiled by rustc",
        },
        "rust_engine": "compared" if rust_engine else UNAVAILABLE,
        "generated_rust": "compared" if generated_rust else UNAVAILABLE,
        "cases": len(rows),
        "summary": {name: summary.get(name, 0) for name in (*CLASSIFICATIONS, "unclassified")},
        "divergences": [
            {"function": function, "mode": mode, "classification": item.classification,
             "observed": item.observed, "note": item.note}
            for (function, mode), item in DIVERGENCES.items()
        ],
        "rows": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output", type=Path, required=True, help="where to write the JSON matrix")
    parser.add_argument("--function", action="append",
                        help="limit the matrix to one function (repeatable)")
    parser.add_argument("--no-rust-engine", action="store_true",
                        help="skip the Rust engine column even when the native bridge is present")
    parser.add_argument("--no-generated-rust", action="store_true",
                        help="skip the generated Rust column even when rustc is on PATH")
    args = parser.parse_args(argv)
    cases = [case for case in CASES if not args.function or case.function in args.function]
    if not cases:
        parser.error("no case matches --function " + ", ".join(args.function))
    matrix = build_matrix(
        cases,
        rust_engine=rust_engine_available() and not args.no_rust_engine,
        generated_rust=rustc_available() and not args.no_generated_rust,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(matrix, indent=2, ensure_ascii=False) + "\n"
    args.output.write_text(encoded, encoding="utf-8")
    print(json.dumps({"cases": matrix["cases"], **matrix["summary"],
                      "rust_engine": matrix["rust_engine"],
                      "generated_rust": matrix["generated_rust"]}))
    return 1 if matrix["summary"]["unclassified"] else 0


if __name__ == "__main__":
    sys.exit(main())
