"""Fail when README/CONTEXT status-table counts drift from catalog and fixtures."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")
CONTEXT = (ROOT / "CONTEXT.md").read_text(encoding="utf-8")
CATALOG = json.loads((ROOT / "catalog" / "formulas.json").read_text(encoding="utf-8"))
INVENTORY = json.loads((ROOT / "catalog" / "function_inventory.json").read_text(encoding="utf-8"))
FIXTURE_LINES = sum(
    1 for line in (ROOT / "fixtures" / "formula-cases.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()
)


def _actual() -> dict[str, int]:
    implemented = len(CATALOG["functions"])
    inventory = int(INVENTORY["function_count"])
    return {
        "implemented": implemented,
        "catalog_only": inventory - implemented,
        "inventory": inventory,
        "fixtures": FIXTURE_LINES,
        "semantic_specs": len(CATALOG["semantic_specs"]),
        "sources": len(CATALOG["sources"]),
    }


def _readme_status_counts() -> dict[str, int]:
    section = README.split("## Status", 1)[1].split("## ", 1)[0]
    rows = dict(re.findall(r"\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|", section))

    def cell(label: str) -> str:
        for key, value in rows.items():
            if key.strip() == label:
                return value.strip()
        raise AssertionError(f"README Status table missing row {label!r}")

    catalog_only = cell("Inventory functions that are still catalog-only")
    match = re.fullmatch(r"(\d+)\s+of\s+(\d+)", catalog_only.replace(",", ""))
    assert match, f"unexpected catalog-only cell: {catalog_only!r}"
    return {
        "implemented": int(cell("Functions implemented and conformance-tested in both engines").replace(",", "")),
        "catalog_only": int(match.group(1)),
        "inventory": int(match.group(2)),
        "fixtures": int(cell("Shared fixture cases").replace(",", "")),
        "semantic_specs": int(cell("Detailed semantic specs").replace(",", "")),
        "sources": int(cell("Formula and compatibility source records").replace(",", "")),
    }


def _context_catalog_counts() -> dict[str, int]:
    match = re.search(
        r"`catalog/formulas\.json`:\s*"
        r"(\d+)\s+implemented functions of the\s+(\d+)-entry inventory\s*"
        r"\((\d+)\s+catalog-only\),\s*"
        r"(\d+)\s+detailed semantic specs,\s*"
        r"(\d+)\s+source records",
        CONTEXT,
    )
    assert match, "CONTEXT.md missing current catalog/formulas.json count sentence"
    fixtures = re.search(
        r"`fixtures/formula-cases\.jsonl`:\s*([\d,]+)\s+cases",
        CONTEXT,
    )
    assert fixtures, "CONTEXT.md missing fixtures/formula-cases.jsonl count sentence"
    return {
        "implemented": int(match.group(1)),
        "inventory": int(match.group(2)),
        "catalog_only": int(match.group(3)),
        "semantic_specs": int(match.group(4)),
        "sources": int(match.group(5)),
        "fixtures": int(fixtures.group(1).replace(",", "")),
    }


def test_readme_status_table_matches_catalog_and_fixtures():
    assert _readme_status_counts() == _actual()


def test_context_catalog_sentence_matches_catalog_and_fixtures():
    assert _context_catalog_counts() == _actual()
