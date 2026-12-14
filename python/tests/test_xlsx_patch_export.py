"""Regression and adversarial coverage for preservation-aware patch export."""

from __future__ import annotations

import json
import math
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from workbook_forge.toolkit import WorkbookModel, _digest
from workbook_forge.xlsx import (
    _cell_records_equal,
    _collect_import_changes,
    _typed_equal,
    export_xlsx,
    import_xlsx,
)

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _document_with_cells(cells: dict) -> dict:
    return {
        "schema_version": 1,
        "sheets": [{"id": "s1", "name": "Sheet1", "cells": cells, "column_widths": {}}],
        "inputs": {},
        "outputs": {},
    }


def _round_trip_edit(tmp_path: Path, cells: dict, edits: dict) -> dict:
    source = tmp_path / "source.xlsx"
    export_xlsx(WorkbookModel(document=_document_with_cells(cells)), source)
    model = import_xlsx(source)
    for address, value in edits.items():
        model.set_value("Sheet1", address, value)
    destination = tmp_path / "edited.xlsx"
    export_xlsx(model, destination)
    return import_xlsx(destination).to_dict()["sheets"][0]["cells"]


def test_typed_equal_keeps_signed_zero_and_bool_distinct():
    assert _typed_equal(-0.0, 0.0) is False
    assert _typed_equal(0.0, 0.0) is True
    assert _typed_equal(False, 0) is False
    assert _typed_equal(True, 1) is False
    assert _typed_equal(None, None) is True
    assert _cell_records_equal({"value": -0.0}, {"value": 0.0}) is False
    assert _cell_records_equal({"value": False}, {"value": 0}) is False


def test_patch_export_preserves_signed_zero(tmp_path):
    cells = {"A1": {"value": 0.0}, "B1": {"value": 1.0}}
    source = tmp_path / "signed.xlsx"
    export_xlsx(WorkbookModel(document=_document_with_cells(cells)), source)
    model = import_xlsx(source)
    model.set_value("Sheet1", "A1", -0.0)
    export_xlsx(model, tmp_path / "out.xlsx")
    with zipfile.ZipFile(tmp_path / "out.xlsx") as archive:
        root = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    values = {
        node.attrib["r"]: (node.find(f"{{{MAIN}}}v").text if node.find(f"{{{MAIN}}}v") is not None else None)
        for row in root.findall(f"{{{MAIN}}}sheetData/{{{MAIN}}}row")
        for node in row.findall(f"{{{MAIN}}}c")
    }
    assert values["A1"] in {"-0.0", "-0"}
    assert math.copysign(1.0, float(values["A1"])) == -1.0


def test_patch_export_distinguishes_blank_from_missing(tmp_path):
    cells = {"A1": {"value": 1.0}, "B1": {"value": None}}
    source = tmp_path / "blank.xlsx"
    export_xlsx(WorkbookModel(document=_document_with_cells(cells)), source)
    imported = import_xlsx(source).to_dict()["sheets"][0]["cells"]
    assert "A1" in imported and "B1" in imported
    assert imported["B1"]["value"] is None
    assert "C1" not in imported

    model = import_xlsx(source)
    model.set_value("Sheet1", "B1", None)
    export_xlsx(model, tmp_path / "blank-out.xlsx")
    again = import_xlsx(tmp_path / "blank-out.xlsx").to_dict()["sheets"][0]["cells"]
    assert again["B1"]["value"] is None
    assert "C1" not in again


def test_patch_export_distinguishes_boolean_from_one(tmp_path):
    cells = {"A1": {"value": True}, "B1": {"value": 1}}
    out_cells = _round_trip_edit(tmp_path, cells, {"A1": False, "B1": 0})
    assert out_cells["A1"]["value"] is False
    assert out_cells["B1"]["value"] == 0
    assert type(out_cells["A1"]["value"]) is bool
    assert type(out_cells["B1"]["value"]) is int or type(out_cells["B1"]["value"]) is float


def test_patch_export_batch_multi_cell(tmp_path):
    cells = {f"A{row}": {"value": float(row)} for row in range(1, 21)}
    source = tmp_path / "batch.xlsx"
    export_xlsx(WorkbookModel(document=_document_with_cells(cells)), source)
    model = import_xlsx(source)
    model.apply(
        [
            {"sheet": "Sheet1", "address": "A1", "value": 100.0},
            {"sheet": "Sheet1", "address": "A10", "value": 200.0},
            {"sheet": "Sheet1", "address": "A20", "value": 300.0},
        ]
    )
    export_xlsx(model, tmp_path / "batch-out.xlsx")
    result = import_xlsx(tmp_path / "batch-out.xlsx").to_dict()["sheets"][0]["cells"]
    assert result["A1"]["value"] == 100.0
    assert result["A10"]["value"] == 200.0
    assert result["A20"]["value"] == 300.0
    assert result["A2"]["value"] == 2.0


def test_digest_calls_bounded_for_single_edit(tmp_path, monkeypatch):
    cells = {
        f"{chr(ord('A') + (index % 26))}{(index // 26) + 1}": {"value": float(index % 50)}
        for index in range(5_000)
    }
    source = tmp_path / "digest-base.xlsx"
    export_xlsx(WorkbookModel(document=_document_with_cells(cells)), source)
    model = import_xlsx(source)
    model.set_value("Sheet1", "A1", 123.0)

    calls = {"n": 0}
    real = _digest

    def counted(value):
        calls["n"] += 1
        return real(value)

    monkeypatch.setattr("workbook_forge.xlsx._digest", counted)
    monkeypatch.setattr("workbook_forge.toolkit._digest", counted)
    export_xlsx(model, tmp_path / "digest-out.xlsx")
    # Full-document digests from calculate/report checks only — never O(cells).
    assert calls["n"] < 20


def test_collect_import_changes_is_single_pass_and_typed():
    original = _document_with_cells(
        {"A1": {"value": 0.0}, "B1": {"value": False}, "C1": {"value": 1}}
    )
    current = json.loads(json.dumps(original))
    current["sheets"][0]["cells"]["A1"] = {"value": -0.0}
    current["sheets"][0]["cells"]["B1"] = {"value": 0}
    current["sheets"][0]["cells"]["D1"] = {"value": 9}
    feature, content = _collect_import_changes(original, current)
    addresses = {address for _sheet, address, _cell in feature}
    assert addresses == {"A1", "B1", "D1"}
    assert {change.address for change in content} == {"A1", "B1", "D1"}
    assert next(change for change in content if change.address == "D1").inserted is True


def test_untouched_parts_byte_identical_after_single_edit(tmp_path):
    cells = {f"A{row}": {"value": float(row)} for row in range(1, 50)}
    source = tmp_path / "parts.xlsx"
    export_xlsx(WorkbookModel(document=_document_with_cells(cells)), source)
    model = import_xlsx(source)
    model.set_value("Sheet1", "A1", 99.0)
    destination = tmp_path / "parts-out.xlsx"
    export_xlsx(model, destination)
    with zipfile.ZipFile(source) as before, zipfile.ZipFile(destination) as after:
        assert before.namelist() == after.namelist()
        for name in before.namelist():
            if name == "xl/worksheets/sheet1.xml":
                continue
            assert before.read(name) == after.read(name)


def test_patch_equivalence_on_operating_scenario_fixture(tmp_path):
    from workbook_forge.toolkit import operating_scenario

    model = operating_scenario()
    base = tmp_path / "scenario.xlsx"
    export_xlsx(model, base)
    imported = import_xlsx(
        base, inputs=model.to_dict()["inputs"], outputs=model.to_dict()["outputs"]
    )
    imported.set_inputs({"unit_price": 25})
    edited = tmp_path / "scenario-edited.xlsx"
    export_xlsx(imported, edited)
    round_trip = import_xlsx(
        edited, inputs=model.to_dict()["inputs"], outputs=model.to_dict()["outputs"]
    )
    assert round_trip.calculate()["outputs"]["revenue"] == 9250


def test_insertion_fallback_still_exports_absent_cell(tmp_path):
    cells = {"A1": {"value": 1.0}}
    source = tmp_path / "insert-base.xlsx"
    export_xlsx(WorkbookModel(document=_document_with_cells(cells)), source)
    model = import_xlsx(source)
    model.set_value("Sheet1", "B2", 7.0)
    export_xlsx(model, tmp_path / "insert-out.xlsx")
    result = import_xlsx(tmp_path / "insert-out.xlsx").to_dict()["sheets"][0]["cells"]
    assert result["A1"]["value"] == 1.0
    assert result["B2"]["value"] == 7.0
