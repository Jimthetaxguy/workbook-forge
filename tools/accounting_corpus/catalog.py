"""Function-catalog helpers for the accounting corpus.

Only formulas that Workbook Forge already marks as implemented in both engines
may appear in generated workbooks. Wanted-but-unsupported names are recorded as
findings, not implemented here.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_CATALOG = _ROOT / "catalog" / "formulas.json"

# Accounting-oriented names that would help some fixtures but are absent or not
# dual-implemented in catalog/formulas.json. Prefer documented alternatives.
UNSUPPORTED_WANTED: tuple[dict[str, str], ...] = (
    {
        "name": "INDIRECT",
        "want": "Dynamic sheet/range references in consolidations",
        "workaround": "Use fixed sheet-qualified ranges per entity",
    },
    {
        "name": "MMULT",
        "want": "Matrix multiply for multi-factor apportionment",
        "workaround": "SUMPRODUCT over explicit factor columns",
    },
    {
        "name": "MINVERSE",
        "want": "Solve linear allocation systems",
        "workaround": "Closed-form percentage allocations with SUM checks",
    },
    {
        "name": "LOOKUP",
        "want": "Approximate legacy lookups",
        "workaround": "VLOOKUP / XLOOKUP / INDEX+MATCH (all supported)",
    },
    {
        "name": "TREND",
        "want": "Linear trend projections",
        "workaround": "FORECAST.LINEAR / SLOPE / INTERCEPT, or authored arithmetic",
    },
    {
        "name": "GROWTH",
        "want": "Exponential growth projections",
        "workaround": "POWER / successive growth factors",
    },
    {
        "name": "LINEST",
        "want": "Regression coefficients for sensitivity",
        "workaround": "Supply coefficients as inputs; STDEV.P/S for dispersion",
    },
)


@lru_cache(maxsize=1)
def _implemented() -> frozenset[str]:
    data = json.loads(_CATALOG.read_text(encoding="utf-8"))
    names: set[str] = set()
    for entry in data["functions"]:
        status = entry.get("status") or {}
        py = status.get("python")
        rs = status.get("rust")
        ok = {"conformance-tested", "evaluated", "parsed"}
        if py in ok and rs in ok:
            names.add(str(entry["name"]).upper())
    return frozenset(names)


SUPPORTED_FUNCTIONS: frozenset[str] = _implemented()


def assert_supported(names: list[str] | tuple[str, ...] | set[str]) -> None:
    """Raise if any formula name is missing from the dual-engine catalog."""
    missing = sorted({name.upper() for name in names} - SUPPORTED_FUNCTIONS)
    if missing:
        raise ValueError(
            "accounting corpus uses only catalogued dual-engine functions; "
            f"unsupported: {', '.join(missing)}"
        )
