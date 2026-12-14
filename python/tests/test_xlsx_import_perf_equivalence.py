"""Import equivalence for read-path optimizations (fixture arithmetic, not engines)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.accounting_corpus import generate_fixture  # noqa: E402
from tools.bench.fixtures import (  # noqa: E402
    DEFAULT_SEED,
    build_grid_model,
    ensure_fixture,
    fixture_specs,
)
from workbook_forge.xlsx import import_xlsx  # noqa: E402


def _values_by_sheet(document: dict) -> dict[str, dict[str, object]]:
    return {
        sheet["name"]: {address: cell.get("value") for address, cell in sheet["cells"].items()}
        for sheet in document["sheets"]
    }


def test_grid_100000_import_matches_fixture_arithmetic(tmp_path: Path):
    meta = ensure_fixture("grid-100000", tmp_path / "fixtures")
    expected_cells = fixture_specs()["grid-100000"].cells
    authored = build_grid_model(expected_cells, seed=DEFAULT_SEED).to_dict()["sheets"][0]["cells"]
    imported = import_xlsx(meta["xlsx"]).to_dict()["sheets"][0]["cells"]
    assert len(imported) == expected_cells
    for address, cell in authored.items():
        assert imported[address]["value"] == cell["value"]
        assert "formula" not in imported[address] or imported[address].get("formula") is None


def test_python_import_is_deterministic(tmp_path: Path):
    meta = ensure_fixture("grid-10000", tmp_path / "fixtures")
    first = import_xlsx(meta["xlsx"]).to_dict()
    second = import_xlsx(meta["xlsx"]).to_dict()
    assert _values_by_sheet(first) == _values_by_sheet(second)
    assert first["schema_version"] == 1
    assert second["schema_version"] == 1


def test_accounting_corpus_import_matches_sidecar_inputs(tmp_path: Path):
    """Imported authored cells match corpus sidecar inputs (plain arithmetic)."""
    sidecar = generate_fixture("trial_balance", "1k", tmp_path, seed=42, export_xlsx=True)
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    xlsx_path = sidecar.with_name(payload["workbook"])
    document_path = sidecar.with_name(sidecar.name.replace(".json", ".document.json"))
    authored = json.loads(document_path.read_text(encoding="utf-8"))
    imported = import_xlsx(xlsx_path).to_dict()
    imported_values = _values_by_sheet(imported)
    authored_sheets = {sheet["name"]: sheet["cells"] for sheet in authored["sheets"]}
    for sheet_name, cells in authored_sheets.items():
        for address, cell in cells.items():
            if cell.get("formula") is not None:
                continue
            assert imported_values[sheet_name][address] == cell.get("value")
    # Sidecar inputs are the independent ground truth for seeded authored values.
    for key, expected in payload["inputs"].items():
        sheet_name, address = key.split("!", 1)
        assert imported_values[sheet_name][address] == expected


def test_worksheet_root_is_reused_on_import(tmp_path: Path):
    meta = ensure_fixture("grid-smoke", tmp_path / "fixtures")
    from workbook_forge.workbook import Workbook

    with Workbook.open(meta["xlsx"]) as workbook:
        first = workbook.worksheet_root(workbook.sheet_names[0])
        second = workbook.worksheet_root(workbook.sheet_names[0])
        assert first is second
