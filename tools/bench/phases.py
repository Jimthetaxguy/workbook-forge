"""Aggregate opt-in phase snapshots into stable bench result rows."""

from __future__ import annotations

import statistics
from typing import Any

from tools.bench.harness import TimedResult, summarize


def merge_phase_snapshots(snapshots: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Merge per-run phase lists into median/spread rows with memory peaks."""
    by_name: dict[str, list[dict[str, Any]]] = {}
    for snapshot in snapshots:
        for row in snapshot:
            by_name.setdefault(str(row["name"]), []).append(row)
    merged: list[dict[str, Any]] = []
    for name, rows in by_name.items():
        samples = [float(item["elapsed_ms"]) for item in rows]
        median = statistics.median(samples)
        spread = statistics.pstdev(samples) if len(samples) >= 2 else 0.0
        out: dict[str, Any] = {
            "name": name,
            "elapsed_ms": [round(s, 4) for s in samples],
            "median_ms": round(median, 4),
            "spread_ms": round(spread, 4),
        }
        if any("peak_rss_bytes" in item for item in rows):
            out["peak_rss_bytes"] = max(int(item.get("peak_rss_bytes") or 0) for item in rows)
        if any("tracemalloc_peak_bytes" in item for item in rows):
            out["tracemalloc_peak_bytes"] = max(
                int(item.get("tracemalloc_peak_bytes") or 0) for item in rows
            )
        merged.append(out)
    return merged


def phase_results(
    prefix: str,
    suite: str,
    snapshots: list[list[dict[str, Any]]],
    *,
    ok: bool = True,
    detail: dict[str, Any] | None = None,
) -> list[TimedResult]:
    """Emit one TimedResult per phase name under ``prefix``."""
    results: list[TimedResult] = []
    base_detail = detail or {}
    for row in merge_phase_snapshots(snapshots):
        phase_detail = {
            **base_detail,
            "phase": row["name"],
            "phase_samples_ms": row["elapsed_ms"],
        }
        if "peak_rss_bytes" in row:
            phase_detail["peak_rss_bytes"] = row["peak_rss_bytes"]
        if "tracemalloc_peak_bytes" in row:
            phase_detail["tracemalloc_peak_bytes"] = row["tracemalloc_peak_bytes"]
        results.append(
            summarize(
                f"{prefix}.{row['name']}",
                suite,
                list(row["elapsed_ms"]),
                ok=ok,
                detail=phase_detail,
            )
        )
    return results
