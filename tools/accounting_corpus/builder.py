"""Shared builders: toolkit documents, sidecars, and XLSX export."""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .catalog import assert_supported
from .presets import MAX_POPULATED_CELLS

_ADDR = re.compile(r"^([A-Za-z]+)(\d+)$")


@dataclass
class FixtureBundle:
    """One generated workload: toolkit document plus oracle sidecar fields."""

    scenario: str
    preset: str
    seed: int
    sheet_names: list[str]
    cells: dict[str, dict[str, Any]]  # "Sheet!A1" -> cell dict for assembly
    inputs: dict[str, Any]
    expected: dict[str, float]
    invariants: list[dict[str, Any]]
    edit_effects: list[dict[str, Any]]
    functions_used: list[str]
    notes: list[str] = field(default_factory=list)
    description: str = ""

    def populated_cells(self) -> int:
        return len(self.cells)

    def document(self) -> dict[str, Any]:
        sheets: dict[str, dict[str, Any]] = {}
        for key, cell in self.cells.items():
            sheet, address = key.split("!", 1)
            bucket = sheets.setdefault(sheet, {})
            bucket[address] = dict(cell)
        if self.populated_cells() > MAX_POPULATED_CELLS:
            raise ValueError(
                f"{self.scenario}/{self.preset} has {self.populated_cells()} cells; "
                f"cap is {MAX_POPULATED_CELLS}"
            )
        assert_supported(self.functions_used)
        return {
            "schema_version": 1,
            "sheets": [
                {
                    "id": f"sheet-{index}",
                    "name": name,
                    "cells": sheets.get(name, {}),
                    "column_widths": {},
                }
                for index, name in enumerate(self.sheet_names, 1)
            ],
            "inputs": {},
            "outputs": {},
        }

    def sidecar(self, workbook_name: str) -> dict[str, Any]:
        return {
            "schema": "accounting-corpus-sidecar.v1",
            "scenario": self.scenario,
            "preset": self.preset,
            "seed": self.seed,
            "description": self.description,
            "workbook": workbook_name,
            "cell_count": self.populated_cells(),
            "functions_used": sorted({name.upper() for name in self.functions_used}),
            "inputs": self.inputs,
            "expected": {key: _json_number(value) for key, value in self.expected.items()},
            "invariants": self.invariants,
            "edit_effects": self.edit_effects,
            "notes": self.notes,
            "expected_source": (
                "plain Python arithmetic in tools/accounting_corpus; "
                "never taken from the Python or Rust engines"
            ),
        }


def col_letters(index: int) -> str:
    """1-based column index to Excel letters."""
    if index < 1:
        raise ValueError("column index must be >= 1")
    letters = []
    while index:
        index, rem = divmod(index - 1, 26)
        letters.append(chr(65 + rem))
    return "".join(reversed(letters))


def parse_address(address: str) -> tuple[str, int]:
    match = _ADDR.match(address.replace("$", ""))
    if match is None:
        raise ValueError(f"bad address {address!r}")
    return match.group(1).upper(), int(match.group(2))


def put_value(bundle: FixtureBundle, sheet: str, address: str, value: Any) -> None:
    key = f"{sheet}!{address}"
    bundle.cells[key] = {"value": value}
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        bundle.inputs[key] = _json_number(float(value))
    else:
        bundle.inputs[key] = value


def put_formula(
    bundle: FixtureBundle,
    sheet: str,
    address: str,
    formula: str,
    expected: float,
    *function_names: str,
) -> None:
    if not formula.startswith("="):
        formula = "=" + formula
    key = f"{sheet}!{address}"
    bundle.cells[key] = {"formula": formula}
    bundle.expected[key] = float(expected)
    for name in function_names:
        if name.upper() not in bundle.functions_used:
            bundle.functions_used.append(name.upper())


def nearly_equal(left: float, right: float, *, tol: float = 1e-6) -> bool:
    if math.isnan(left) and math.isnan(right):
        return True
    return abs(left - right) <= tol * max(1.0, abs(left), abs(right))


def _json_number(value: float) -> float | int:
    if isinstance(value, bool):
        return float(value)
    number = float(value)
    if math.isfinite(number) and number.is_integer() and abs(number) < 2**53:
        return int(number)
    return number


def write_fixture(bundle: FixtureBundle, out_dir: Path, *, export_xlsx: bool = True) -> Path:
    """Write ``{scenario}_{preset}.xlsx`` and matching ``.json`` sidecar."""
    from workbook_forge.toolkit import WorkbookModel
    from workbook_forge.xlsx import export_xlsx as forge_export

    out_dir.mkdir(parents=True, exist_ok=True)
    workbook_name = f"{bundle.scenario}_{bundle.preset}.xlsx"
    xlsx_path = out_dir / workbook_name
    sidecar_path = out_dir / f"{bundle.scenario}_{bundle.preset}.json"
    if xlsx_path.exists():
        xlsx_path.unlink()
    document = bundle.document()
    if export_xlsx:
        model = WorkbookModel(document=document)
        # Export requires a clean calculation; failures surface unsupported formulas.
        report = model.calculate()
        if report.get("diagnostics"):
            raise RuntimeError(
                f"export blocked by diagnostics for {bundle.scenario}/{bundle.preset}: "
                + "; ".join(item.get("message", "") for item in report["diagnostics"])
            )
        forge_export(model, xlsx_path)
    sidecar_path.write_text(
        json.dumps(bundle.sidecar(workbook_name), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    # Keep a machine-readable copy of the toolkit document for bench import without XLSX.
    (out_dir / f"{bundle.scenario}_{bundle.preset}.document.json").write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return sidecar_path


def bundle_as_dict(bundle: FixtureBundle) -> dict[str, Any]:
    return asdict(bundle)
