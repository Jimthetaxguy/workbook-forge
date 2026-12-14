"""Row-count helpers for size presets."""

from __future__ import annotations


def detail_rows(target_cells: int, cells_per_row: int, *, overhead: int = 20) -> int:
    """How many detail rows fit under a populated-cell budget."""
    usable = max(0, target_cells - overhead)
    rows = max(1, usable // max(1, cells_per_row))
    while overhead + rows * cells_per_row > target_cells and rows > 1:
        rows -= 1
    return rows
