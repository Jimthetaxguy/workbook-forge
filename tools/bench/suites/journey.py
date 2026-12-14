"""Workbook journey: import, calc, edit+recalc, export, reimport (Python + Rust)."""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from tools.bench.fixtures import (
    JOURNEY_EDIT_A1,
    ensure_fixture,
    fixture_specs,
    journey_authored_formulas,
    journey_expected_caches,
)
from tools.bench.harness import TimedResult, ensure_rust_example, measure, skipped, summarize


def _openpyxl_available() -> bool:
    try:
        import openpyxl  # noqa: F401

        return True
    except ImportError:
        return False


def _verify_with_openpyxl(
    path: Path,
    expected_formulas: dict[str, str],
    expected_values: dict[str, Any],
) -> bool:
    """Check exported formulas and caches against independent expectations."""
    import openpyxl

    workbook = openpyxl.load_workbook(path, data_only=False)
    try:
        calc = workbook["Calc"]
        for address, formula in expected_formulas.items():
            text = calc[address].value
            if not isinstance(text, str):
                return False
            normalized = text if text.startswith("=") else f"={text}"
            if normalized != formula:
                return False
    finally:
        workbook.close()
    workbook = openpyxl.load_workbook(path, data_only=True)
    try:
        calc = workbook["Calc"]
        for address, value in expected_values.items():
            cell_value = calc[address].value
            if cell_value is None:
                return False
            if isinstance(value, (int, float)) and isinstance(cell_value, (int, float)):
                if abs(float(cell_value) - float(value)) > 1e-9:
                    return False
            elif cell_value != value:
                return False
        return True
    finally:
        workbook.close()


def _python_journey_timed(xlsx: Path, directory: Path) -> dict[str, Any]:
    """Timed journey phases only; no verification (kept outside ``measure``)."""
    from workbook_forge.xlsx import export_xlsx, import_xlsx

    timings: dict[str, float] = {}

    start = time.perf_counter()
    model = import_xlsx(xlsx)
    timings["import_ms"] = (time.perf_counter() - start) * 1000

    start = time.perf_counter()
    report = model.calculate()
    timings["initial_calc_ms"] = (time.perf_counter() - start) * 1000

    start = time.perf_counter()
    model.set_value("Inputs", "A1", JOURNEY_EDIT_A1)
    report = model.calculate()
    timings["edit_recalc_ms"] = (time.perf_counter() - start) * 1000

    exported = directory / "journey-python.xlsx"
    if exported.exists():
        exported.unlink()
    start = time.perf_counter()
    export_xlsx(model, exported, report=report)
    timings["export_ms"] = (time.perf_counter() - start) * 1000

    start = time.perf_counter()
    reimported = import_xlsx(exported)
    reimported.calculate()
    timings["reimport_ms"] = (time.perf_counter() - start) * 1000
    timings["total_ms"] = sum(timings.values())

    return {
        "timings": timings,
        "backend": "python",
        "output": str(exported),
        "diagnostics_empty": not report.get("diagnostics"),
    }


def _rust_journey_timed(binary: Path, xlsx: Path, directory: Path) -> dict[str, Any]:
    """Timed Rust journey; verification runs in Python after ``measure`` returns."""
    exported = directory / "journey-rust.xlsx"
    if exported.exists():
        exported.unlink()
    result = subprocess.run(
        [str(binary), "journey", str(xlsx), str(exported)],
        check=True,
        capture_output=True,
        text=True,
        timeout=600,
    )
    payload = json.loads(result.stdout)
    payload["output"] = str(exported)
    payload["backend"] = "rust"
    return payload


def _journey_expectations(spec_name: str, *, smoke: bool) -> tuple[dict[str, str], dict[str, float]]:
    spec = fixture_specs(smoke=smoke)[spec_name]
    assert spec.inputs is not None and spec.formulas is not None
    formulas = journey_authored_formulas(spec.inputs, spec.formulas)
    values = journey_expected_caches(
        spec.inputs,
        spec.formulas,
        seed=spec.seed,
        edited_a1=JOURNEY_EDIT_A1,
    )
    return formulas, values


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
    expected_formulas, expected_values = _journey_expectations(name, smoke=smoke)
    have_openpyxl = _openpyxl_available()

    rust_bin: Path | None = None
    try:
        rust_bin = ensure_rust_example("bench_xlsx")
    except (OSError, subprocess.SubprocessError) as exc:
        results.append(skipped("forge-rust.build", "journey", f"rust example unavailable: {exc}"))

    with tempfile.TemporaryDirectory(prefix="wf-bench-journey-") as tmp:
        directory = Path(tmp)

        def python_run(path=xlsx, folder=directory):
            return _python_journey_timed(path, folder)

        samples, payload = measure(python_run, warmup=warmup, repeats=repeats)
        timings = payload["timings"]
        exported = Path(payload["output"])
        if not have_openpyxl:
            results.append(
                skipped(
                    f"{name}.python.total",
                    "journey",
                    "openpyxl not installed; cannot verify exported caches independently",
                )
            )
        else:
            # Verification is outside measure(); expectations are fixture arithmetic.
            verified = _verify_with_openpyxl(exported, expected_formulas, expected_values)
            results.append(
                summarize(
                    f"{name}.python.total",
                    "journey",
                    samples,
                    ok=verified and bool(payload.get("diagnostics_empty", True)),
                    detail={
                        "phases_ms": timings,
                        "verified_with_openpyxl": verified,
                        "expectation_source": "fixtures.journey_expected_caches",
                        "fingerprint": meta["fingerprint"],
                    },
                )
            )
        for phase in ("import_ms", "initial_calc_ms", "edit_recalc_ms", "export_ms", "reimport_ms"):
            results.append(
                summarize(
                    f"{name}.python.{phase.removesuffix('_ms')}",
                    "journey",
                    [timings[phase]],
                    ok=True,
                    detail={"note": "phase timer inside journey helper; verification is outside measure()"},
                )
            )

        if rust_bin is not None:

            def rust_run(bin_path=rust_bin, path=xlsx, folder=directory):
                return _rust_journey_timed(bin_path, path, folder)

            samples, payload = measure(rust_run, warmup=warmup, repeats=repeats)
            rust_timings = payload.get("timings") or {}
            exported = Path(payload["output"])
            if not have_openpyxl:
                results.append(
                    skipped(
                        f"{name}.rust.total",
                        "journey",
                        "openpyxl not installed; cannot verify exported caches independently",
                    )
                )
            else:
                verified = _verify_with_openpyxl(exported, expected_formulas, expected_values)
                results.append(
                    summarize(
                        f"{name}.rust.total",
                        "journey",
                        samples,
                        ok=verified and bool(payload.get("ok", True)),
                        detail={
                            "phases_ms": rust_timings,
                            "verified_with_openpyxl": verified,
                            "expectation_source": "fixtures.journey_expected_caches",
                            "rust_payload": {
                                k: v
                                for k, v in payload.items()
                                if k not in {"formulas", "values", "timings"}
                            },
                        },
                    )
                )
            for phase, value in rust_timings.items():
                if phase == "total_ms":
                    continue
                label = phase.removesuffix("_ms")
                results.append(
                    summarize(
                        f"{name}.rust.{label}",
                        "journey",
                        [float(value)],
                        ok=True,
                        detail={"note": "phase reported by rust bench_xlsx journey"},
                    )
                )
    return results
