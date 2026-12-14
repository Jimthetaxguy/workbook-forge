"""Deepen sparse type/info surface coverage without catalog fixture churn.

Shared ``fixtures/formula-cases.jsonl`` still mentions several ``IS*`` helpers
only once or twice. These cases follow Microsoft's type/info pages
(ISBLANK/ISNUMBER/ISTEXT/ISLOGICAL/ISERR/ISERROR/ISNA and TYPE/N/T codes), not
either engine. They keep dual-engine agreement out of the coupon/catalog
workstream's fixture file.
"""

from workbook_forge import ErrorValue, evaluate


def test_isblank_isnumber_istext_islogical_microsoft_shapes():
    # Absent cell is blank; a stored empty string is text (existing profile).
    assert evaluate("=ISBLANK(A1)", {}) is True
    assert evaluate("=ISBLANK(A1)", {"A1": ""}) is False
    assert evaluate("=ISBLANK(A1)", {"A1": 0}) is False
    assert evaluate("=ISNUMBER(1)") is True
    assert evaluate("=ISNUMBER(TRUE)") is False
    assert evaluate('=ISNUMBER("1")') is False
    assert evaluate('=ISTEXT("a")') is True
    assert evaluate("=ISTEXT(1)") is False
    assert evaluate("=ISLOGICAL(TRUE)") is True
    assert evaluate("=ISLOGICAL(1)") is False


def test_iserr_iserror_isna_error_classes():
    assert evaluate("=ISERR(1/0)") is True
    assert evaluate("=ISERR(NA())") is False
    assert evaluate("=ISERROR(1/0)") is True
    assert evaluate("=ISERROR(NA())") is True
    assert evaluate("=ISNA(NA())") is True
    assert evaluate("=ISNA(1/0)") is False


def test_type_n_t_microsoft_codes():
    # TYPE: 1 number, 2 text, 4 logical, 16 error (Microsoft TYPE page).
    assert evaluate("=TYPE(1)") == 1
    assert evaluate('=TYPE("a")') == 2
    assert evaluate("=TYPE(TRUE)") == 4
    assert evaluate("=TYPE(NA())") == 16
    # N: numbers unchanged; TRUE→1; FALSE/blank→0; text→0; errors propagate.
    assert evaluate("=N(7)") == 7
    assert evaluate("=N(TRUE)") == 1
    assert evaluate("=N(FALSE)") == 0
    assert evaluate('=N("x")') == 0
    na = evaluate("=N(NA())")
    assert isinstance(na, ErrorValue) and na.code == "#N/A"
    # T: text unchanged; non-text → empty text.
    assert evaluate('=T("hi")') == "hi"
    assert evaluate("=T(1)") == ""
    assert evaluate("=T(TRUE)") == ""
