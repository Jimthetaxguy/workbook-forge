"""Worksheet cell coordinates are checked when a package is opened.

A cell reference outside Excel's grid raised ``ValueError`` from both Python
lanes, and Python read a cell whose ``r`` was lower case, carried ``$`` or
named a different row from its ``<row r>``. Rust refuses each: an
out-of-grid reference as ``invalid_reference``, the others as
``package_damaged``.
"""

from __future__ import annotations

import pytest

from test_workbook import make_xlsx
from workbook_forge.canonical_xlsx import import_canonical
from workbook_forge.workbook import Workbook, WorkbookError
from workbook_forge.xlsx import import_xlsx

SHEET = (
    '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<sheetData>{rows}<row r="2"><c r="A2"><v>5</v></c></row></sheetData></worksheet>'
)

CASES = {
    "column past XFD": ('<row r="1"><c r="XFE1"><v>1</v></c></row>', "invalid_reference"),
    "row past 1048576": ('<row r="1048577"><c r="A1048577"><v>1</v></c></row>', "invalid_reference"),
    "row zero": ('<row r="0"><c r="A0"><v>1</v></c></row>', "invalid_reference"),
    "lower-case column": ('<row r="1"><c r="a1"><v>1</v></c></row>', "package_damaged"),
    "absolute marker": ('<row r="1"><c r="$A$1"><v>1</v></c></row>', "package_damaged"),
    "cell outside its row": ('<row r="1"><c r="A3"><v>1</v></c></row>', "package_damaged"),
    "non-numeric row": ('<row r="one"><c r="A1"><v>1</v></c></row>', "package_damaged"),
}


def package(path, rows: str):
    make_xlsx(path, {"xl/worksheets/sheet1.xml": SHEET.format(rows=rows).encode()})
    return path


@pytest.mark.parametrize("reader", [import_xlsx, import_canonical, Workbook.open], ids=["toolkit", "canonical", "workbook"])
@pytest.mark.parametrize("case", sorted(CASES))
def test_bad_cell_coordinates_are_typed_refusals(tmp_path, reader, case):
    rows, code = CASES[case]
    with pytest.raises(WorkbookError) as caught:
        reader(package(tmp_path / "coordinates.xlsx", rows))
    assert caught.value.code == code, case


def test_cells_out_of_column_order_still_read(tmp_path):
    source = package(tmp_path / "order.xlsx", '<row r="1"><c r="C1"><v>3</v></c><c r="A1"><v>1</v></c></row>')
    with Workbook.open(source) as book:
        assert book.get("Sheet1", "A1").value == 1
        assert book.get("Sheet1", "C1").value == 3
