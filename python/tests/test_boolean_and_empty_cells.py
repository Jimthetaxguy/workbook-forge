"""Boolean cells, empty values and date1904 read the same in Python and Rust.

Rust read ``true``/``false`` in a Boolean cell that Python refuses, refused
an empty ``<v/>`` on shared-string and Boolean cells that Python reads as
blank, and gave an error cell without a value no code. Python read
``date1904="TRUE"`` as the 1904 system; ``xsd:boolean`` is ``true``,
``false``, ``1`` or ``0``, and Rust refuses the other spellings.
The Rust half is in ``rust/tests/boolean_and_empty_cells.rs``.
"""

from __future__ import annotations

import pytest

from test_workbook import make_xlsx
from workbook_forge.workbook import Workbook, WorkbookError

SHEET = (
    '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<sheetData><row r="1">{cell}</row></sheetData></worksheet>'
)
SHARED = (
    b'<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    b"<si><t>a</t></si></sst>"
)
SST_TYPE = b"application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"


def package(path, cell: str, *, workbook_pr: str = ""):
    parts = make_xlsx(path)
    parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(
        b"</Types>", b'<Override PartName="/xl/sharedStrings.xml" ContentType="' + SST_TYPE + b'"/></Types>'
    )
    parts["xl/sharedStrings.xml"] = SHARED
    parts["xl/worksheets/sheet1.xml"] = SHEET.format(cell=cell).encode()
    if workbook_pr:
        parts["xl/workbook.xml"] = parts["xl/workbook.xml"].replace(b"<sheets>", workbook_pr.encode() + b"<sheets>")
    make_xlsx(path, parts)
    return path


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        ('<c r="A1" t="b"><v>1</v></c>', True),
        ('<c r="A1" t="b"><v>0</v></c>', False),
        ('<c r="A1" t="b"><v></v></c>', None),
        ('<c r="A1" t="b"/>', None),
        ('<c r="A1" t="s"><v></v></c>', None),
        ('<c r="A1" t="s"><v>0</v></c>', "a"),
    ],
)
def test_boolean_and_shared_string_cells_read(tmp_path, cell, expected):
    with Workbook.open(package(tmp_path / "cells.xlsx", cell)) as book:
        assert book.get("Sheet1", "A1").value == expected


@pytest.mark.parametrize(
    "cell",
    [
        '<c r="A1" t="b"><v>true</v></c>',
        '<c r="A1" t="b"><v>false</v></c>',
        '<c r="A1" t="b"><v>2</v></c>',
        '<c r="A1" t="e"/>',
        '<c r="A1" t="e"><v></v></c>',
    ],
)
def test_other_boolean_and_error_spellings_are_package_damaged(tmp_path, cell):
    with Workbook.open(package(tmp_path / "cells.xlsx", cell)) as book:
        with pytest.raises(WorkbookError) as caught:
            book.get("Sheet1", "A1")
    assert caught.value.code == "package_damaged"


@pytest.mark.parametrize(("setting", "uses_1904"), [("1", True), ("true", True), ("0", False), ("false", False)])
def test_date1904_reads_the_xsd_boolean_spellings(tmp_path, setting, uses_1904):
    source = package(tmp_path / "dates.xlsx", '<c r="A1"><v>1</v></c>', workbook_pr=f'<workbookPr date1904="{setting}"/>')
    with Workbook.open(source) as book:
        assert book._uses_1904_date_system is uses_1904


@pytest.mark.parametrize("setting", ["TRUE", "True", "FALSE", "yes"])
def test_date1904_other_spellings_are_package_damaged(tmp_path, setting):
    source = package(tmp_path / "dates.xlsx", '<c r="A1"><v>1</v></c>', workbook_pr=f'<workbookPr date1904="{setting}"/>')
    with pytest.raises(WorkbookError) as caught:
        Workbook.open(source)
    assert caught.value.code == "package_damaged"
