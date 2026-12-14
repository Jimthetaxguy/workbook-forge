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
        "name": "TEXT",
        "want": "Format currency/date labels in reports",
        "workaround": "Store display labels as authored text; keep numbers numeric",
    },
    {
        "name": "INDIRECT",
        "want": "Dynamic sheet/range references in consolidations",
        "workaround": "Use fixed sheet-qualified ranges per entity",
    },
    {
        "name": "TRANSPOSE",
        "want": "Flip allocation matrices",
        "workaround": "Author the transposed layout explicitly",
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
        "name": "FORECAST",
        "want": "Statistical forecast of revenue",
        "workaround": "Explicit growth: prior*(1+rate) chains with POWER",
    },
    {
        "name": "TREND",
        "want": "Linear trend projections",
        "workaround": "Authored slope/intercept inputs and arithmetic",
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
    {
        "name": "PERCENTILE",
        "want": "Sensitivity percentile bands",
        "workaround": "Precomputed percentile inputs or SMALL/LARGE",
    },
    {
        "name": "QUARTILE",
        "want": "Quartile stress cases",
        "workaround": "Authored quartile cutoffs as inputs",
    },
    {
        "name": "STDEV",
        "want": "Compatibility alias for sample stdev",
        "workaround": "STDEV.S / STDEV.P (both supported)",
    },
    {
        "name": "VAR",
        "want": "Compatibility alias for variance",
        "workaround": "VAR.S / VAR.P (both supported)",
    },
    {
        "name": "CORREL",
        "want": "Correlation of drivers in forecast sensitivity",
        "workaround": "Omit cross-driver correlation; vary one driver at a time",
    },
    {
        "name": "COVAR",
        "want": "Covariance of drivers",
        "workaround": "Same as CORREL — independent sensitivity cases",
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
