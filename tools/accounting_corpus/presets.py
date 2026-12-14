"""Size presets for accounting corpus workbooks.

Cell counts are approximate targets for populated cells (values + formulas).
``1m`` matches the engines' ``MAX_WORKBOOK_CELLS`` production cap (1,000,000).
"""

from __future__ import annotations

PRESETS: dict[str, int] = {
    "1k": 1_000,
    "10k": 10_000,
    "50k": 50_000,
    "100k": 100_000,
    "250k": 250_000,
    "500k": 500_000,
    "1m": 1_000_000,
}

# Hard ceiling: never ask either engine to hold more than the production cap.
MAX_POPULATED_CELLS = 1_000_000


def preset_target_cells(preset: str) -> int:
    key = preset.casefold()
    if key not in PRESETS:
        raise ValueError(f"unknown preset {preset!r}; choose from {sorted(PRESETS)}")
    return min(PRESETS[key], MAX_POPULATED_CELLS)
