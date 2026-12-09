"""A stored number is read only in the shape OOXML writes one.

``Workbook.get`` used ``float()``, which also reads ``1_000``, digits from
other scripts (``١٢``) and padded text, so the Python toolkit took those cells
as numbers that Rust and the canonical lane refuse. A number outside the
binary64 range (``1e400``) was an untyped refusal in the canonical lane.
"""

from __future__ import annotations

import pytest

from test_workbook import make_xlsx
from workbook_forge.canonical_xlsx import import_canonical
from workbook_forge.workbook import Workbook, WorkbookError
from workbook_forge.xlsx import import_xlsx

SHEET = (
    '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<sheetData><row r="1"><c r="A1"><v>{stored}</v></c></row></sheetData></worksheet>'
)
NOT_NUMBERS = ["1_000", "\u0661\u0662", " 7 ", "7 ", "0x10", "1e400", "-1e400", "INF", "NaN", "infinity"]


def package(path, stored: str):
    make_xlsx(path, {"xl/worksheets/sheet1.xml": SHEET.format(stored=stored).encode()})
    return path


@pytest.mark.parametrize("stored", NOT_NUMBERS)
def test_toolkit_refuses_text_that_is_not_an_ooxml_number(tmp_path, stored):
    with pytest.raises(WorkbookError) as caught:
        import_xlsx(package(tmp_path / "number.xlsx", stored))
    assert caught.value.code == "package_damaged", stored


@pytest.mark.parametrize("stored", NOT_NUMBERS)
def test_workbook_get_refuses_text_that_is_not_an_ooxml_number(tmp_path, stored):
    with Workbook.open(package(tmp_path / "number.xlsx", stored)) as book:
        with pytest.raises(WorkbookError) as caught:
            book.get("Sheet1", "A1")
    assert caught.value.code == "package_damaged", stored


def test_canonical_refuses_an_out_of_range_number_with_a_code(tmp_path):
    with pytest.raises(WorkbookError) as caught:
        import_canonical(package(tmp_path / "number.xlsx", "1e400"))
    assert caught.value.code == "package_damaged"


@pytest.mark.parametrize(
    ("stored", "expected"),
    [("5", 5), ("+5", 5), ("-0.5", -0.5), ("5.", 5), (".5", 0.5), ("1.5E+3", 1500), ("1e-3", 0.001)],
)
def test_ooxml_number_spellings_still_read(tmp_path, stored, expected):
    with Workbook.open(package(tmp_path / "number.xlsx", stored)) as book:
        assert book.get("Sheet1", "A1").value == expected
