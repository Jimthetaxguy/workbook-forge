"""Deterministic seeded fixtures for tools.bench (generated on demand)."""

from __future__ import annotations

import hashlib
import io
import random
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from workbook_forge.toolkit import WorkbookModel
from workbook_forge.workbook import _cell_address
from workbook_forge.xlsx import export_xlsx

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS = {"m": MAIN_NS}

# Smoke sizes stay tiny so pytest stays fast without large files on disk.
SMOKE_CELLS = 64
SMOKE_INPUTS = 16
SMOKE_FORMULAS = 48

DEFAULT_SEED = 20261214


@dataclass(frozen=True)
class FixtureSpec:
    name: str
    kind: str
    cells: int | None = None
    inputs: int | None = None
    formulas: int | None = None
    seed: int = DEFAULT_SEED

    @property
    def label(self) -> str:
        if self.kind == "journey":
            return f"journey-{self.inputs}in-{self.formulas}f"
        if self.kind == "grid":
            return f"grid-{self.cells}"
        return self.name


SUITE_FIXTURES: dict[str, list[str]] = {
    "xml": ["grid-10000", "grid-100000"],
    "xlsx-read": ["grid-10000", "grid-100000"],
    "xlsx-write": ["grid-10000", "grid-100000"],
    "calc": ["journey-2500-7500"],
    "journey": ["journey-2500-7500"],
    "memory": ["grid-100000"],
    "smoke": ["grid-smoke", "journey-smoke"],
}


def fixture_specs(*, smoke: bool = False) -> dict[str, FixtureSpec]:
    if smoke:
        return {
            "grid-smoke": FixtureSpec("grid-smoke", "grid", cells=SMOKE_CELLS),
            "journey-smoke": FixtureSpec(
                "journey-smoke",
                "journey",
                inputs=SMOKE_INPUTS,
                formulas=SMOKE_FORMULAS,
            ),
        }
    return {
        "grid-10000": FixtureSpec("grid-10000", "grid", cells=10_000),
        "grid-100000": FixtureSpec("grid-100000", "grid", cells=100_000),
        "journey-2500-7500": FixtureSpec(
            "journey-2500-7500",
            "journey",
            inputs=2_500,
            formulas=7_500,
        ),
        "grid-smoke": FixtureSpec("grid-smoke", "grid", cells=SMOKE_CELLS),
        "journey-smoke": FixtureSpec(
            "journey-smoke",
            "journey",
            inputs=SMOKE_INPUTS,
            formulas=SMOKE_FORMULAS,
        ),
    }


def default_fixture_root(root: Path | None = None) -> Path:
    base = root or Path(__file__).resolve().parents[2]
    return base / ".verification" / "bench" / "fixtures"


def _rng(seed: int) -> random.Random:
    return random.Random(seed)


def _grid_shape(cells: int) -> tuple[int, int]:
    columns = 10
    rows = (cells + columns - 1) // columns
    return rows, columns


def build_grid_model(cells: int, *, seed: int = DEFAULT_SEED) -> WorkbookModel:
    """Build a dense numeric grid without per-cell session.apply round-trips."""
    rng = _rng(seed)
    rows, columns = _grid_shape(cells)
    cell_map: dict[str, dict[str, int]] = {}
    written = 0
    for row in range(1, rows + 1):
        for column in range(1, columns + 1):
            if written >= cells:
                break
            cell_map[_cell_address(column, row)] = {"value": rng.randint(1, 10_000)}
            written += 1
        if written >= cells:
            break
    return WorkbookModel(
        document={
            "schema_version": 1,
            "sheets": [{"id": "sheet-1", "name": "Data", "cells": cell_map, "column_widths": {}}],
            "inputs": {},
            "outputs": {},
        }
    )


def build_journey_model(
    inputs: int,
    formulas: int,
    *,
    seed: int = DEFAULT_SEED,
) -> WorkbookModel:
    """2,500 inputs + 7,500 dependent formulas by default (or smoke sizes)."""
    rng = _rng(seed)
    input_cells = {f"A{index}": {"value": rng.randint(1, 100)} for index in range(1, inputs + 1)}
    # Dependent formulas: each reads an input; every second formula also reads
    # the previous calc cell so edits propagate without a single 7,500-deep chain.
    calc_cells: dict[str, dict[str, str]] = {}
    for index in range(1, formulas + 1):
        source = ((index - 1) % inputs) + 1
        if index == 1 or index % 2 == 1:
            formula = f"Inputs!A{source}*2"
        else:
            formula = f"Inputs!A{source}+Calc!A{index - 1}"
        calc_cells[f"A{index}"] = {"formula": formula}
    return WorkbookModel(
        document={
            "schema_version": 1,
            "sheets": [
                {"id": "sheet-1", "name": "Inputs", "cells": input_cells, "column_widths": {}},
                {"id": "sheet-2", "name": "Calc", "cells": calc_cells, "column_widths": {}},
            ],
            "inputs": {},
            "outputs": {},
        }
    )


def write_xlsx(model: WorkbookModel, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    return export_xlsx(model, path)


def worksheet_xml_from_xlsx(path: Path, sheet_part: str = "xl/worksheets/sheet1.xml") -> bytes:
    with zipfile.ZipFile(path) as archive:
        return archive.read(sheet_part)


def write_worksheet_xml(xlsx_path: Path, xml_path: Path) -> Path:
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    xml_path.write_bytes(worksheet_xml_from_xlsx(xlsx_path))
    return xml_path


def fixture_fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate_one(spec: FixtureSpec, out_dir: Path) -> dict[str, str]:
    """Generate one fixture set; returns relative paths and fingerprint."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if spec.kind == "grid":
        assert spec.cells is not None
        model = build_grid_model(spec.cells, seed=spec.seed)
        xlsx = out_dir / f"{spec.name}.xlsx"
        write_xlsx(model, xlsx)
        xml = out_dir / f"{spec.name}.sheet1.xml"
        write_worksheet_xml(xlsx, xml)
        return {
            "name": spec.name,
            "kind": spec.kind,
            "xlsx": str(xlsx),
            "xml": str(xml),
            "fingerprint": fixture_fingerprint(xlsx),
            "cells": str(spec.cells),
        }
    if spec.kind == "journey":
        assert spec.inputs is not None and spec.formulas is not None
        model = build_journey_model(spec.inputs, spec.formulas, seed=spec.seed)
        xlsx = out_dir / f"{spec.name}.xlsx"
        write_xlsx(model, xlsx)
        return {
            "name": spec.name,
            "kind": spec.kind,
            "xlsx": str(xlsx),
            "fingerprint": fixture_fingerprint(xlsx),
            "inputs": str(spec.inputs),
            "formulas": str(spec.formulas),
        }
    raise ValueError(f"unknown fixture kind: {spec.kind}")


def generate_suite(suite: str, out_dir: Path, *, smoke: bool = False) -> list[dict[str, str]]:
    specs = fixture_specs(smoke=smoke or suite == "smoke")
    names = SUITE_FIXTURES.get(suite)
    if suite == "all":
        names = sorted({name for group in SUITE_FIXTURES.values() for name in group if not name.endswith("smoke")})
        if smoke:
            names = list(SUITE_FIXTURES["smoke"])
    if names is None:
        raise ValueError(f"unknown suite for generate: {suite}")
    return [generate_one(specs[name], out_dir) for name in names]


def ensure_fixture(name: str, out_dir: Path, *, smoke: bool = False) -> dict[str, str]:
    specs = fixture_specs(smoke=smoke)
    if name not in specs:
        raise KeyError(name)
    path = out_dir / f"{name}.xlsx"
    if path.is_file():
        meta = {
            "name": name,
            "kind": specs[name].kind,
            "xlsx": str(path),
            "fingerprint": fixture_fingerprint(path),
        }
        xml = out_dir / f"{name}.sheet1.xml"
        if xml.is_file():
            meta["xml"] = str(xml)
        return meta
    return generate_one(specs[name], out_dir)


def count_cells_in_sheet_xml(data: bytes) -> int:
    """Count ``<c>`` cells with ElementTree (correctness helper, not a timed API)."""
    root = ET.fromstring(data)
    return sum(1 for _ in root.iter(f"{{{MAIN_NS}}}c"))


def zip_member_bytes(path: Path, member: str) -> bytes:
    with zipfile.ZipFile(path) as archive:
        return archive.read(member)


def make_minimal_sheet_xml(cells: int, *, seed: int = DEFAULT_SEED) -> bytes:
    """Standalone worksheet XML for XML-only benches (no full package)."""
    rng = _rng(seed)
    rows, columns = _grid_shape(cells)
    sheet = ET.Element(f"{{{MAIN_NS}}}worksheet")
    sheet_data = ET.SubElement(sheet, f"{{{MAIN_NS}}}sheetData")
    written = 0
    for row in range(1, rows + 1):
        row_el = ET.SubElement(sheet_data, f"{{{MAIN_NS}}}row", {"r": str(row)})
        for column in range(1, columns + 1):
            if written >= cells:
                break
            address = _cell_address(column, row)
            cell = ET.SubElement(row_el, f"{{{MAIN_NS}}}c", {"r": address, "t": "n"})
            ET.SubElement(cell, f"{{{MAIN_NS}}}v").text = str(rng.randint(1, 10_000))
            written += 1
    return ET.tostring(sheet, encoding="utf-8", xml_declaration=True)


def wrap_xml_in_zip(xml: bytes, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", xml)
    path.write_bytes(buffer.getvalue())
    return path
