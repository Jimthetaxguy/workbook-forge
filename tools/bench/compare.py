"""Compare baseline vs candidate result JSON; flag regressions with MAD noise handling."""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

REGRESSION_THRESHOLD = 0.10
# Require the absolute delta to exceed this many median absolute deviations
# (combined baseline+candidate) before a threshold breach counts as a regression.
MAD_FACTOR = 3.0


def load_results(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _index(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        item["name"]: item
        for item in payload.get("results", [])
        if not item.get("skipped")
    }


def _mad(samples: list[float]) -> float:
    if not samples:
        return 0.0
    med = statistics.median(samples)
    deviations = [abs(value - med) for value in samples]
    return float(statistics.median(deviations))


def _samples(item: dict[str, Any]) -> list[float]:
    raw = item.get("elapsed_ms")
    if isinstance(raw, list) and raw:
        return [float(value) for value in raw]
    return [float(item.get("median_ms") or 0.0)]


def compare(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    threshold: float = REGRESSION_THRESHOLD,
    mad_factor: float = MAD_FACTOR,
) -> dict[str, Any]:
    """Flag regressions when candidate median exceeds baseline by ``threshold``
    and the absolute delta clears ``mad_factor`` combined MADs (noise floor).
    """
    base = _index(baseline)
    cand = _index(candidate)
    rows = []
    regressions = []
    improvements = []
    noisy = []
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
        left_samples = _samples(left)
        right_samples = _samples(right)
        left_mad = _mad(left_samples)
        right_mad = _mad(right_samples)
        combined_mad = left_mad + right_mad
        abs_delta = abs(right_ms - left_ms)
        noise_floor = mad_factor * combined_mad
        above_threshold = delta > threshold
        below_improvement = delta < -threshold
        clears_noise = abs_delta > noise_floor if combined_mad > 0 else True
        row = {
            "name": name,
            "suite": left.get("suite"),
            "baseline_median": left_ms,
            "candidate_median": right_ms,
            "baseline_mad": round(left_mad, 4),
            "candidate_mad": round(right_mad, 4),
            "combined_mad": round(combined_mad, 4),
            "noise_floor": round(noise_floor, 4),
            "abs_delta": round(abs_delta, 4),
            "delta_ratio": round(delta, 4),
            "delta_pct": round(delta * 100.0, 2),
            "clears_noise": clears_noise,
            "unit": left.get("unit", "ms"),
        }
        rows.append(row)
        if above_threshold and clears_noise:
            regressions.append(row)
        elif above_threshold and not clears_noise:
            noisy.append(row)
        elif below_improvement and clears_noise:
            improvements.append(row)
    return {
        "threshold": threshold,
        "mad_factor": mad_factor,
        "regression_count": len(regressions),
        "improvement_count": len(improvements),
        "noisy_count": len(noisy),
        "missing_in_candidate": missing,
        "regressions": regressions,
        "improvements": improvements,
        "noisy": noisy,
        "rows": rows,
        "ok": len(regressions) == 0,
    }


def compare_files(
    baseline_path: Path,
    candidate_path: Path,
    *,
    threshold: float = REGRESSION_THRESHOLD,
    mad_factor: float = MAD_FACTOR,
) -> dict[str, Any]:
    return compare(
        load_results(baseline_path),
        load_results(candidate_path),
        threshold=threshold,
        mad_factor=mad_factor,
    )
