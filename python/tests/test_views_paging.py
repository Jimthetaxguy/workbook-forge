"""Bounded agent-facing intake views (paging, insights, diffs, describe)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from workbook_forge.model import Cell, Formula, Provenance, Sheet, Workbook
from workbook_forge.views import (
    DEFAULT_PAGE_LIMIT,
    MAX_NOT_CARRIED_LINES,
    MAX_PAGE_LIMIT,
    cell_map,
    describe_model,
    insights,
    markdown_scan,
    paired_views,
    value_diff,
)

ROOT = Path(__file__).resolve().parents[2]


def _book(n: int = 5) -> Workbook:
    cells = {
        f"A{i}": Cell(
            address=f"A{i}",
            value=float(i),
            data_type="number",
            formula=Formula(expression=f"{i}") if i % 2 == 0 else None,
            provenance=Provenance(origin="authored"),
        )
        for i in range(1, n + 1)
    }
    return Workbook(
        schema_version=1,
        model_version=1,
        metadata={},
        sheets=(Sheet(name="Data", cells=cells),),
    )


def test_full_cell_map_and_markdown_remain_unbounded_by_default():
    book = _book(5)
    mapped = cell_map(book)
    scan = markdown_scan(book)
    assert "paging" not in mapped
    assert all(f"A{i}" in {c["address"] for c in mapped["sheets"][0]["cells"]} for i in range(1, 6))
    assert "paging:" not in scan
    assert "Data!A5" in scan


def test_full_markdown_lists_every_not_carried_entry():
    """Omitting limit keeps the historical full-dump contract for not_carried."""
    entries = [
        {"where": "sheet", "sheet": "Data", "what": f"extra-{i}", "count": 1}
        for i in range(MAX_NOT_CARRIED_LINES + 50)
    ]
    book = Workbook(
        schema_version=1,
        model_version=1,
        metadata={"intake": {"not_carried": entries}},
        sheets=(Sheet(name="Data", cells={"A1": Cell(address="A1", value=1.0, data_type="number")}),),
    )
    full = markdown_scan(book)
    assert "truncated" not in full
    for i in range(MAX_NOT_CARRIED_LINES + 50):
        assert f"extra-{i}" in full
    paged = markdown_scan(book, limit=1)
    assert f"truncated {50} more not_carried entries" in paged
    assert "extra-0" in paged
    assert f"extra-{MAX_NOT_CARRIED_LINES}" not in paged.split("## Coordinates", 1)[0]


def test_cell_map_page_is_bounded_and_continues():
    book = _book(5)
    first = cell_map(book, offset=0, limit=2)
    assert first["paging"] == {
        "offset": 0,
        "limit": 2,
        "total_cells": 5,
        "next_offset": 2,
        "truncated": True,
    }
    assert [c["address"] for c in first["sheets"][0]["cells"]] == ["A1", "A2"]
    second = cell_map(book, offset=2, limit=2)
    assert [c["address"] for c in second["sheets"][0]["cells"]] == ["A3", "A4"]
    last = cell_map(book, offset=4, limit=2)
    assert last["paging"]["truncated"] is False
    assert last["paging"]["next_offset"] is None
    assert [c["address"] for c in last["sheets"][0]["cells"]] == ["A5"]


def test_markdown_scan_page_names_paging_and_coordinates():
    book = _book(5)
    scan = markdown_scan(book, offset=0, limit=2)
    assert "paging: offset=0 limit=2 total_cells=5 next_offset=2 truncated=true" in scan
    assert "Data!A1" in scan and "Data!A2" in scan
    assert "Data!A3" not in scan
    coords = scan.split("## Coordinates", 1)[1]
    assert "Data!A1" in coords and "Data!A5" not in coords


def test_paired_page_cross_checks_only_the_page():
    book = _book(4)
    paired = paired_views(book, offset=0, limit=2)
    assert paired["paging"]["truncated"] is True
    assert paired["checks"]["missing_from_scan"] == []
    assert paired["checks"]["coordinates_not_in_map"] == []


def test_insights_and_describe_stay_compact():
    book = _book(50)
    overview = insights(book, sample_limit=5)
    assert overview["cell_count"] == 50
    assert len(overview["formula_samples"]) == 5
    assert overview["samples_truncated"] is True
    described = describe_model(book)
    assert described["cell_count"] == 50
    assert "sheets" in described and "cells" not in described["sheets"][0]
    full = json.dumps(cell_map(book))
    compact = json.dumps(overview) + json.dumps(described)
    assert len(compact) < len(full) // 5


def test_value_diff_is_paged():
    before = _book(4)
    after = _book(4)
    after_cells = dict(after.sheets[0].cells)
    after_cells["A2"] = Cell(
        address="A2",
        value=99.0,
        data_type="number",
        provenance=Provenance(origin="authored"),
    )
    after_cells["A4"] = Cell(
        address="A4",
        value=4.0,
        data_type="number",
        formula=Formula(expression="4+0"),
        provenance=Provenance(origin="authored"),
    )
    after = Workbook(
        schema_version=1,
        model_version=1,
        metadata={},
        sheets=(Sheet(name="Data", cells=after_cells),),
    )
    page = value_diff(before, after, offset=0, limit=1)
    assert page["total_changes"] == 2
    assert page["truncated"] is True
    assert page["changes"][0]["address"] == "A2"
    rest = value_diff(before, after, offset=1, limit=10)
    assert rest["truncated"] is False
    assert rest["changes"][0]["address"] == "A4"


def test_page_limits_are_enforced():
    book = _book(3)
    with pytest.raises(ValueError, match="offset requires limit"):
        cell_map(book, offset=1)
    with pytest.raises(ValueError, match=f"1 and {MAX_PAGE_LIMIT}"):
        cell_map(book, limit=0)
    with pytest.raises(ValueError, match=f"1 and {MAX_PAGE_LIMIT}"):
        cell_map(book, limit=MAX_PAGE_LIMIT + 1)
    assert DEFAULT_PAGE_LIMIT == 40


def _write_xlsx(path: Path, rows: str) -> Path:
    import zipfile

    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    sheet = (
        f'<?xml version="1.0"?><worksheet xmlns="{main}"><sheetData>{rows}</sheetData></worksheet>'
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        )
        archive.writestr(
            "xl/workbook.xml",
            f'<?xml version="1.0"?><workbook xmlns="{main}" xmlns:r="{rel}">'
            '<sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
    return path


def test_intake_cli_insights_and_limit(tmp_path):
    import os
    import subprocess
    import sys

    rows = "".join(f'<row r="{i}"><c r="A{i}"><v>{i}</v></c></row>' for i in range(1, 7))
    path = _write_xlsx(tmp_path / "paged.xlsx", rows)
    env = {**os.environ, "PYTHONPATH": str(ROOT / "python")}
    insights_run = subprocess.run(
        [sys.executable, "-m", "workbook_forge.cli", "intake", str(path), "--insights", "--sample-limit", "2"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert insights_run.returncode == 0, insights_run.stderr
    payload = json.loads(insights_run.stdout)
    assert payload["cell_count"] == 6
    assert len(payload["value_samples"]) <= 2

    mapped = subprocess.run(
        [sys.executable, "-m", "workbook_forge.cli", "intake", str(path), "--map", "--limit", "2"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert mapped.returncode == 0, mapped.stderr
    page = json.loads(mapped.stdout)
    assert page["paging"]["limit"] == 2
    assert page["paging"]["truncated"] is True
