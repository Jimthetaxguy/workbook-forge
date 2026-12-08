"""Malformed style and column metadata is a typed refusal, not a crash.

Before this, a ``numFmt`` without ``numFmtId``, a non-integer style index
attribute or a non-numeric column width raised ``KeyError`` or ``ValueError``
from both Python lanes. Rust already refuses these as ``package_damaged``.
"""

from __future__ import annotations

import pytest

from test_workbook import make_xlsx
from workbook_forge.canonical_xlsx import import_canonical
from workbook_forge.workbook import WorkbookError
from workbook_forge.xlsx import import_xlsx

STYLES_TYPE = b"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"
STYLES_REL = b"http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"
SHEET = (
    b'<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    b"%s<sheetData><row r=\"1\"><c r=\"A1\" s=\"0\"><v>1</v></c></row></sheetData></worksheet>"
)


def styles(number_formats: bytes = b"", xf: bytes = b'numFmtId="0" fontId="0" fillId="0"') -> bytes:
    return (
        b'<?xml version="1.0"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        + number_formats
        + b'<fonts count="1"><font/></fonts>'
        b'<fills count="2"><fill><patternFill patternType="none"/></fill>'
        b'<fill><patternFill patternType="gray125"/></fill></fills>'
        b'<cellXfs count="1"><xf ' + xf + b"/></cellXfs></styleSheet>"
    )


def package(path, style_part: bytes, columns: bytes = b""):
    parts = make_xlsx(path)
    parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(
        b"</Types>",
        b'<Override PartName="/xl/styles.xml" ContentType="' + STYLES_TYPE + b'"/></Types>',
    )
    parts["xl/_rels/workbook.xml.rels"] = parts["xl/_rels/workbook.xml.rels"].replace(
        b"</Relationships>",
        b'<Relationship Id="rId9" Type="' + STYLES_REL + b'" Target="styles.xml"/></Relationships>',
    )
    parts["xl/styles.xml"] = style_part
    parts["xl/worksheets/sheet1.xml"] = SHEET % columns
    make_xlsx(path, parts)
    return path


MALFORMED_STYLES = {
    "numFmt without numFmtId": styles(b'<numFmts count="1"><numFmt formatCode="0.0"/></numFmts>'),
    "non-integer numFmtId": styles(b'<numFmts count="1"><numFmt numFmtId="x" formatCode="0.0"/></numFmts>'),
    "non-integer xf numFmtId": styles(xf=b'numFmtId="abc" fontId="0" fillId="0"'),
    "non-integer xf fontId": styles(xf=b'numFmtId="0" fontId="z" fillId="0"'),
    "negative xf fillId": styles(xf=b'numFmtId="0" fontId="0" fillId="-1"'),
    "xf fontId past the font list": styles(xf=b'numFmtId="0" fontId="9" fillId="0"'),
}


@pytest.mark.parametrize("reader", [import_xlsx, import_canonical], ids=["toolkit", "canonical"])
@pytest.mark.parametrize("case", sorted(MALFORMED_STYLES))
def test_malformed_style_table_is_package_damaged(tmp_path, reader, case):
    source = package(tmp_path / "styles.xlsx", MALFORMED_STYLES[case])
    with pytest.raises(WorkbookError) as caught:
        reader(source)
    assert caught.value.code == "package_damaged", case


def test_non_numeric_column_width_is_package_damaged(tmp_path):
    source = package(
        tmp_path / "width.xlsx",
        styles(),
        b'<cols><col min="1" max="1" width="wide" customWidth="1"/></cols>',
    )
    with pytest.raises(WorkbookError) as caught:
        import_xlsx(source)
    assert caught.value.code == "package_damaged"


def test_well_formed_style_table_still_reads(tmp_path):
    source = package(
        tmp_path / "ok.xlsx",
        styles(
            b'<numFmts count="1"><numFmt numFmtId="164" formatCode="0.0"/></numFmts>',
            b'numFmtId="164" fontId="0" fillId="0"',
        ),
    )
    cell = import_xlsx(source).to_dict()["sheets"][0]["cells"]["A1"]
    assert cell["style"]["number_format"] == "0.0"
    assert import_canonical(source).sheets[0].cells["A1"].number_format == "0.0"
