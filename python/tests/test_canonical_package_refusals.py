"""The canonical lane refuses what the toolkit and Rust refuse at the package boundary.

Microsoft's "Rename a worksheet" article lists what Excel refuses in a name:
blank, more than 31 characters, any of ``/ \\ ? * : [ ]``, or an apostrophe at
the start or end. The toolkit and Rust already refuse such a package as
``invalid_sheet``; the canonical reader accepted it and the canonical writer
wrote it back out. Export also raised a bare ``ValueError`` (no code) when the
model held a value the xlsx writer cannot encode, and a cell whose style index
names no cell format lost its number format without a word where both other
readers refuse the package as ``package_damaged``.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from test_workbook import make_xlsx
from workbook_forge.canonical_xlsx import CanonicalPackageError, export_canonical, import_canonical
from workbook_forge.intake import intake_workbook_model
from workbook_forge.model import hydrate
from workbook_forge.python_engine import ToolkitError
from workbook_forge.workbook import WorkbookError
from workbook_forge.xlsx import import_xlsx

WORKBOOK = (
    '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    '<sheets><sheet name="{name}" sheetId="1" r:id="rId1"/></sheets></workbook>'
)

REFUSED = {
    "bracket": "Bad[1]",
    "colon": "Q1:Q2",
    "asterisk": "All*",
    "question mark": "Why?",
    "slash": "In/Out",
    "backslash": "In\\Out",
    "tab": "Tab&#9;Name",
    "leading apostrophe": "'Edge",
    "trailing apostrophe": "Edge'",
    "32 astral characters": "\U0001d400" * 16,
}

ACCEPTED = ["Q1 Budget", "It's", "\u03a3 Totals", "A" * 31, "\U0001d400" * 15 + "A"]


def package(path, name: str):
    make_xlsx(path, {"xl/workbook.xml": WORKBOOK.format(name=name).encode()})
    return path


def model(name: str, **cell):
    return hydrate(
        json.dumps(
            {
                "schema_version": 1,
                "model_version": 1,
                "metadata": {},
                "sheets": [
                    {
                        "name": name,
                        "cells": {"A1": {"address": "A1", "value": 1, "data_type": "number", **cell}},
                    }
                ],
            }
        ).encode()
    )


@pytest.mark.parametrize("name", REFUSED.values(), ids=REFUSED.keys())
def test_canonical_import_refuses_a_name_excel_does_not_accept(tmp_path, name):
    source = package(tmp_path / "bad.xlsx", name)
    with pytest.raises(CanonicalPackageError) as caught:
        import_canonical(source)
    assert caught.value.code == "invalid_sheet"
    with pytest.raises(CanonicalPackageError) as caught:
        intake_workbook_model(source)
    assert caught.value.code == "invalid_sheet"


@pytest.mark.parametrize("name", REFUSED.values(), ids=REFUSED.keys())
def test_the_toolkit_refuses_the_same_names(tmp_path, name):
    with pytest.raises(ToolkitError) as caught:
        import_xlsx(package(tmp_path / "bad.xlsx", name))
    assert caught.value.code == "invalid_sheet"


@pytest.mark.parametrize("name", ACCEPTED)
def test_names_excel_accepts_round_trip(tmp_path, name):
    imported = import_canonical(package(tmp_path / "ok.xlsx", name))
    assert [sheet.name for sheet in imported.sheets] == [name]
    target = tmp_path / "out.xlsx"
    export_canonical(imported, target)
    assert [sheet.name for sheet in import_canonical(target).sheets] == [name]


@pytest.mark.parametrize("name", ["Bad[1]", "'Edge", "A" * 32, "\U0001d400" * 16, ""])
def test_canonical_export_refuses_a_name_excel_does_not_accept_before_writing(tmp_path, name):
    workbook = model("Data")
    workbook = dataclasses.replace(workbook, sheets=(dataclasses.replace(workbook.sheets[0], name=name),))
    target = tmp_path / "out.xlsx"
    with pytest.raises(CanonicalPackageError) as caught:
        export_canonical(workbook, target)
    assert caught.value.code == "invalid_sheet"
    assert not target.exists()


def test_canonical_export_types_a_value_the_writer_cannot_encode(tmp_path):
    target = tmp_path / "out.xlsx"
    with pytest.raises(CanonicalPackageError) as caught:
        export_canonical(model("Data", number_format="0" * 256), target)
    assert caught.value.code == "invalid_value"
    assert "255" in caught.value.message
    assert not target.exists()


STYLED_SHEET = (
    '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<sheetData><row r="1"><c r="A1" s="{index}"><v>1</v></c></row></sheetData></worksheet>'
)
ONE_FORMAT_STYLES = (
    '<?xml version="1.0"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="1"><font/></fonts><fills count="1"><fill/></fills><borders count="1"><border/></borders>'
    '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellXfs></styleSheet>'
)


@pytest.mark.parametrize("styles", [None, ONE_FORMAT_STYLES], ids=["no styles part", "one cell format"])
@pytest.mark.parametrize("reader", [import_canonical, import_xlsx], ids=["canonical", "toolkit"])
def test_a_style_index_that_names_no_cell_format_is_package_damaged(tmp_path, reader, styles):
    overrides = {"xl/worksheets/sheet1.xml": STYLED_SHEET.format(index=1).encode()}
    if styles is not None:
        overrides["xl/styles.xml"] = styles.encode()
        overrides["xl/_rels/workbook.xml.rels"] = (
            b'<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            b'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            b"</Relationships>"
        )
        types = make_xlsx(tmp_path / "base.xlsx")["[Content_Types].xml"]
        overrides["[Content_Types].xml"] = types.replace(
            b"</Types>",
            b'<Override PartName="/xl/styles.xml" '
            b'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
        )
    source = tmp_path / "styled.xlsx"
    make_xlsx(source, overrides)
    if styles is not None:
        overrides["xl/worksheets/sheet1.xml"] = STYLED_SHEET.format(index=0).encode()
        make_xlsx(tmp_path / "in-range.xlsx", overrides)
        reader(tmp_path / "in-range.xlsx")
    with pytest.raises((CanonicalPackageError, WorkbookError)) as caught:
        reader(source)
    assert caught.value.code == "package_damaged"
    assert "invalid style index" in str(caught.value)
