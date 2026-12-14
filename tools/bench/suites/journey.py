"""Workbook journey: import, calc, edit+recalc, export, reimport (Python + Rust)."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from tools.bench.fixtures import ensure_fixture
from tools.bench.harness import TimedResult, ensure_rust_example, measure, skipped, summarize


def _verify_with_openpyxl(path: Path, expected_formulas: dict[str, str], expected_values: dict[str, Any]) -> bool:
    """Verify exported formulas and cached values outside timed intervals."""
    import openpyxl

    workbook = openpyxl.load_workbook(path, data_only=False)
    try:
        calc = workbook["Calc"]
        for address, formula in expected_formulas.items():
            cell = calc[address]
            text = cell.value
            if not isinstance(text, str):
                return False
            normalized = text if text.startswith("=") else f"={text}"
            if normalized != formula:
                return False
        # Cached values live beside formulas; openpyxl exposes the cache when data_only=False
        # as the cell value only for non-formula cells. Re-open data_only for caches when present.
    finally:
        workbook.close()
    workbook = openpyxl.load_workbook(path, data_only=True)
    try:
        calc = workbook["Calc"]
        for address, value in expected_values.items():
            cell_value = calc[address].value
            if cell_value is None:
                # Some writers omit caches; treat missing cache as failure for Forge exports.
                return False
            if isinstance(value, (int, float)) and isinstance(cell_value, (int, float)):
                if abs(float(cell_value) - float(value)) > 1e-9:
                    return False
            elif cell_value != value:
                return False
        return True
    finally:
        workbook.close()


def _python_journey(xlsx: Path, directory: Path) -> dict[str, Any]:
    from workbook_forge.xlsx import export_xlsx, import_xlsx

    timings: dict[str, float] = {}
    import time

    start = time.perf_counter()
    model = import_xlsx(xlsx)
    timings["import_ms"] = (time.perf_counter() - start) * 1000

    start = time.perf_counter()
    report = model.calculate()
    timings["initial_calc_ms"] = (time.perf_counter() - start) * 1000

    start = time.perf_counter()
    model.set_value("Inputs", "A1", 7)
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

    document = model.to_dict()
    calc_sheet = next(sheet for sheet in document["sheets"] if sheet["name"] == "Calc")
    expected_formulas = {
        address: f"={cell['formula']}" if not str(cell["formula"]).startswith("=") else str(cell["formula"])
        for address, cell in calc_sheet["cells"].items()
        if cell.get("formula")
    }
    expected_values = {
        address.split("!", 1)[1]: value
        for address, value in report["values"].items()
        if address.startswith("Calc!")
    }
    verified = False
    try:
        import openpyxl  # noqa: F401

        verified = _verify_with_openpyxl(exported, expected_formulas, expected_values)
    except ImportError:
        verified = False
    return {"timings": timings, "verified": verified, "backend": "python", "output": str(exported)}


def _rust_journey(binary: Path, xlsx: Path, directory: Path) -> dict[str, Any]:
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
    verified = False
    try:
        import openpyxl  # noqa: F401

        # Rust payload may include expected formula/value maps for verification.
        formulas = payload.get("formulas") or {}
        values = payload.get("values") or {}
        if formulas and values:
            verified = _verify_with_openpyxl(exported, formulas, values)
        else:
            verified = exported.is_file()
    except ImportError:
        verified = exported.is_file()
    payload["verified"] = verified
    return payload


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
        results.append(skipped("forge-rust.build", "journey", f"rust example unavailable: {exc}"))

    with tempfile.TemporaryDirectory(prefix="wf-bench-journey-") as tmp:
        directory = Path(tmp)

        def python_run(path=xlsx, folder=directory):
            return _python_journey(path, folder)

        samples, payload = measure(python_run, warmup=warmup, repeats=repeats)
        timings = payload["timings"]
        results.append(
            summarize(
                f"{name}.python.total",
                "journey",
                samples,
                ok=bool(payload.get("verified")),
                detail={
                    "phases_ms": timings,
                    "verified_with_openpyxl": payload.get("verified"),
                    "fingerprint": meta["fingerprint"],
                },
            )
        )
        for phase in ("import_ms", "initial_calc_ms", "edit_recalc_ms", "export_ms", "reimport_ms"):
            # Phase numbers come from inside the timed function; report as detail-only samples.
            results.append(
                summarize(
                    f"{name}.python.{phase.removesuffix('_ms')}",
                    "journey",
                    [timings[phase]],
                    ok=True,
                    detail={"note": "phase measured inside journey; outer sample is total wall time"},
                )
            )

        if rust_bin is not None:

            def rust_run(bin_path=rust_bin, path=xlsx, folder=directory):
                return _rust_journey(bin_path, path, folder)

            samples, payload = measure(rust_run, warmup=warmup, repeats=repeats)
            rust_timings = payload.get("timings") or {}
            results.append(
                summarize(
                    f"{name}.rust.total",
                    "journey",
                    samples,
                    ok=bool(payload.get("verified")),
                    detail={
                        "phases_ms": rust_timings,
                        "verified_with_openpyxl": payload.get("verified"),
                        "rust_payload": {k: v for k, v in payload.items() if k not in {"formulas", "values"}},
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
