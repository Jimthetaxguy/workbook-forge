"""Calculation-focused suite (journey workbook initial + edit recalc)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tools.bench.fixtures import ensure_fixture
from tools.bench.harness import TimedResult, ensure_rust_example, skipped, summarize


def _python_calc(xlsx: Path) -> dict[str, float | bool]:
    import time

    from workbook_forge.xlsx import import_xlsx

    model = import_xlsx(xlsx)
    start = time.perf_counter()
    first = model.calculate()
    initial = (time.perf_counter() - start) * 1000
    from tools.bench.fixtures import JOURNEY_EDIT_A1

    model.set_value("Inputs", "A1", JOURNEY_EDIT_A1)
    start = time.perf_counter()
    second = model.calculate()
    edited = (time.perf_counter() - start) * 1000
    ok = not first.get("diagnostics") and not second.get("diagnostics")
    return {"initial_calc_ms": initial, "edit_recalc_ms": edited, "ok": ok}


def _rust_calc(binary: Path, xlsx: Path) -> dict:
    result = subprocess.run(
        [str(binary), "calc", str(xlsx)],
        check=True,
        capture_output=True,
        text=True,
        timeout=600,
    )
    return json.loads(result.stdout)


def run(
    *,
    fixture_dir: Path,
    warmup: int,
    repeats: int,
    smoke: bool = False,
) -> list[TimedResult]:
    results: list[TimedResult] = []
    name = "journey-smoke" if smoke else "journey-2500-7500"
    meta = ensure_fixture(name, fixture_dir, smoke=smoke)
    xlsx = Path(meta["xlsx"])

    rust_bin: Path | None = None
    try:
        rust_bin = ensure_rust_example("bench_xlsx")
    except (OSError, subprocess.SubprocessError) as exc:
        results.append(skipped("forge-rust.build", "calc", f"rust example unavailable: {exc}"))

    for _ in range(max(0, warmup)):
        _python_calc(xlsx)
    phase_initial: list[float] = []
    phase_edit: list[float] = []
    ok = True
    for _ in range(max(1, repeats)):
        payload = _python_calc(xlsx)
        phase_initial.append(float(payload["initial_calc_ms"]))
        phase_edit.append(float(payload["edit_recalc_ms"]))
        ok = ok and bool(payload.get("ok"))
    results.append(
        summarize(
            f"{name}.python.initial_calc",
            "calc",
            phase_initial,
            ok=ok,
            detail={"fingerprint": meta["fingerprint"]},
        )
    )
    results.append(summarize(f"{name}.python.edit_recalc", "calc", phase_edit, ok=ok))

    if rust_bin is not None:
        for _ in range(max(0, warmup)):
            _rust_calc(rust_bin, xlsx)
        rust_initial: list[float] = []
        rust_edit: list[float] = []
        rust_ok = True
        for _ in range(max(1, repeats)):
            payload = _rust_calc(rust_bin, xlsx)
            timings = payload.get("timings") or payload
            rust_initial.append(float(timings["initial_calc_ms"]))
            rust_edit.append(float(timings["edit_recalc_ms"]))
            rust_ok = rust_ok and bool(payload.get("ok", True))
        results.append(summarize(f"{name}.rust.initial_calc", "calc", rust_initial, ok=rust_ok))
        results.append(summarize(f"{name}.rust.edit_recalc", "calc", rust_edit, ok=rust_ok))
    return results
