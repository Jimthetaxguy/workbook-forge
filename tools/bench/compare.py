"""Compare baseline vs candidate result JSON; flag >10% regressions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REGRESSION_THRESHOLD = 0.10


def load_results(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _index(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        item["name"]: item
        for item in payload.get("results", [])
        if not item.get("skipped")
    }


def compare(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    threshold: float = REGRESSION_THRESHOLD,
) -> dict[str, Any]:
    base = _index(baseline)
    cand = _index(candidate)
    rows = []
    regressions = []
    improvements = []
    missing = []
    for name, left in sorted(base.items()):
        right = cand.get(name)
        if right is None:
            missing.append(name)
            continue
        left_ms = float(left["median_ms"])
        right_ms = float(right["median_ms"])
        if left_ms <= 0:
            delta = 0.0 if right_ms <= 0 else 1.0
        else:
            delta = (right_ms - left_ms) / left_ms
        row = {
            "name": name,
            "suite": left.get("suite"),
            "baseline_median": left_ms,
            "candidate_median": right_ms,
            "delta_ratio": round(delta, 4),
            "delta_pct": round(delta * 100.0, 2),
            "unit": left.get("unit", "ms"),
        }
        rows.append(row)
        if delta > threshold:
            regressions.append(row)
        elif delta < -threshold:
            improvements.append(row)
    return {
        "threshold": threshold,
        "regression_count": len(regressions),
        "improvement_count": len(improvements),
        "missing_in_candidate": missing,
        "regressions": regressions,
        "improvements": improvements,
        "rows": rows,
        "ok": len(regressions) == 0,
    }


def compare_files(baseline_path: Path, candidate_path: Path, *, threshold: float = REGRESSION_THRESHOLD) -> dict[str, Any]:
    return compare(load_results(baseline_path), load_results(candidate_path), threshold=threshold)
