"""Row-count helpers for size presets."""

from __future__ import annotations

# Periods that use POWER / NPV stay in a float64-safe band for growth ≤ ~12%
# and discount rates ≥ ~5%. Larger presets add parallel streams instead of
# lengthening a single exponential series.
MAX_SAFE_PERIODS = 600


def detail_rows(target_cells: int, cells_per_row: int, *, overhead: int = 20) -> int:
    """How many detail rows fit under a populated-cell budget."""
    usable = max(0, target_cells - overhead)
    rows = max(1, usable // max(1, cells_per_row))
    while overhead + rows * cells_per_row > target_cells and rows > 1:
        rows -= 1
    return rows


def period_streams(
    target_cells: int,
    cells_per_period: int,
    *,
    overhead_per_stream: int,
    max_periods: int = MAX_SAFE_PERIODS,
) -> list[int]:
    """Split a cell budget into one or more period streams (each ≤ max_periods).

    Returns a list of period counts, one per stream. The product of streams and
    per-period cells stays within ``target_cells`` (with stream overhead).
    """
    if cells_per_period < 1 or max_periods < 1:
        raise ValueError("cells_per_period and max_periods must be >= 1")
    per_full = overhead_per_stream + max_periods * cells_per_period
    if per_full > target_cells:
        periods = detail_rows(target_cells, cells_per_period, overhead=overhead_per_stream)
        return [max(1, min(periods, max_periods))]
    streams = max(1, target_cells // per_full)
    # Prefer full-length streams; spend leftover budget on one shorter stream.
    used = streams * per_full
    leftover = target_cells - used
    lengths = [max_periods] * streams
    extra = detail_rows(leftover, cells_per_period, overhead=overhead_per_stream)
    if extra >= 1 and leftover >= overhead_per_stream + cells_per_period:
        lengths.append(min(extra, max_periods))
    # If rounding left us short of the target, try one more period on the last stream.
    def cell_count(parts: list[int]) -> int:
        return sum(overhead_per_stream + p * cells_per_period for p in parts)

    while lengths and cell_count(lengths) > target_cells:
        if lengths[-1] > 1:
            lengths[-1] -= 1
        else:
            lengths.pop()
    if not lengths:
        return [1]
    return lengths
