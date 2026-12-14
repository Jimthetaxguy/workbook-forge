"""XLSX write suite plus single-cell patch export with cProfile digest counts."""

from __future__ import annotations

import cProfile
import io
import json
import os
import pstats
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from tools.bench.fixtures import build_grid_model, ensure_fixture, fixture_specs
from tools.bench.harness import TimedResult, ensure_rust_example, measure, skipped, summarize


def _write_forge_python(cells: int, directory: Path) -> Path:
    from workbook_forge.xlsx import export_xlsx

    model = build_grid_model(cells)
    target = directory / "forge-python.xlsx"
    if target.exists():
        target.unlink()
    return export_xlsx(model, target)


def _write_openpyxl_write_only(cells: int, directory: Path) -> Path:
    from openpyxl import Workbook

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Data")
    # write_only workbooks start empty; drop the default if present.
    if workbook.worksheets and workbook.worksheets[0].title != "Data":
        workbook.remove(workbook.worksheets[0])
    columns = 10
    rows = (cells + columns - 1) // columns
    written = 0
    for row in range(1, rows + 1):
        values = []
        for column in range(1, columns + 1):
            if written >= cells:
                values.append(None)
            else:
                values.append(written + 1)
                written += 1
        sheet.append(values)
    target = directory / "openpyxl-write-only.xlsx"
    workbook.save(target)
    return target


def _write_xlsxwriter(cells: int, directory: Path) -> Path:
    import xlsxwriter

    target = directory / "xlsxwriter.xlsx"
    workbook = xlsxwriter.Workbook(str(target), {"constant_memory": True})
    sheet = workbook.add_worksheet("Data")
    columns = 10
    rows = (cells + columns - 1) // columns
    written = 0
    for row in range(rows):
        for column in range(columns):
            if written >= cells:
                break
            sheet.write(row, column, written + 1)
            written += 1
    workbook.close()
    return target


def _write_forge_rust(binary: Path, cells: int, directory: Path) -> dict[str, Any]:
    target = directory / "forge-rust.xlsx"
    if target.exists():
        target.unlink()
    result = subprocess.run(
        [str(binary), "export-grid", str(cells), str(target)],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return json.loads(result.stdout)


def _write_rust_xlsxwriter(binary: Path, cells: int, directory: Path) -> dict[str, Any]:
    target = directory / "rust-xlsxwriter.xlsx"
    if target.exists():
        target.unlink()
    result = subprocess.run(
        [str(binary), str(cells), str(target)],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return json.loads(result.stdout)


def _digest_call_count(profile: cProfile.Profile) -> int:
    stream = io.StringIO()
    stats = pstats.Stats(profile, stream=stream)
    total = 0
    for (filename, _line, func), (_cc, nc, _tt, _ct, _callers) in stats.stats.items():
        if func == "_digest" and filename.replace("\\", "/").endswith("workbook_forge/toolkit.py"):
            total += nc
    return total


def _patch_export_profiled(xlsx: Path, directory: Path) -> dict[str, Any]:
    """Single-cell edit + patch export; count ``_digest`` calls via cProfile."""
    from workbook_forge.xlsx import export_xlsx, import_xlsx

    model = import_xlsx(xlsx)
    model.set_value("Data", "A1", 42)
    target = directory / "patched.xlsx"
    if target.exists():
        target.unlink()
    profiler = cProfile.Profile()
    profiler.enable()
    export_xlsx(model, target)
    profiler.disable()
    return {
        "digest_calls": _digest_call_count(profiler),
        "output": str(target),
    }


def _optional_rust_xlsxwriter_bin() -> Path | None:
    root = Path(__file__).resolve().parents[3]
    candidates = [
        root / "tools" / "bench" / "rust_writer" / "target" / "release" / "rust_writer",
        root / "rust" / "target" / "release" / "rust_writer",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    cargo = root / "tools" / "bench" / "rust_writer" / "Cargo.toml"
    if not cargo.is_file():
        return None
    try:
        # Keep this helper's artifacts under its own tree even if CARGO_TARGET_DIR
        # is set for the main crate.
        env = {
            **os.environ,
            "CARGO_TARGET_DIR": str(root / "tools" / "bench" / "rust_writer" / "target"),
        }
        subprocess.run(
            ["cargo", "build", "--release", "--manifest-path", str(cargo)],
            check=True,
            capture_output=True,
            text=True,
            timeout=600,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def run(
    *,
    fixture_dir: Path,
    warmup: int,
    repeats: int,
    smoke: bool = False,
) -> list[TimedResult]:
    results: list[TimedResult] = []
    names = ["grid-smoke"] if smoke else ["grid-10000", "grid-100000"]
    rust_bin: Path | None = None
    try:
        rust_bin = ensure_rust_example("bench_xlsx")
    except (OSError, subprocess.SubprocessError) as exc:
        results.append(skipped("forge-rust.build", "xlsx-write", f"rust example unavailable: {exc}"))

    have_openpyxl = True
    have_xlsxwriter = True
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        have_openpyxl = False
    try:
        import xlsxwriter  # noqa: F401
    except ImportError:
        have_xlsxwriter = False

    rust_writer = _optional_rust_xlsxwriter_bin()

    for name in names:
        spec = fixture_specs(smoke=smoke)[name]
        cells = spec.cells
        assert cells is not None
        meta = ensure_fixture(name, fixture_dir, smoke=smoke)

        with tempfile.TemporaryDirectory(prefix="wf-bench-write-") as tmp:
            directory = Path(tmp)

            def forge_py(count=cells, folder=directory):
                return _write_forge_python(count, folder)

            samples, path = measure(forge_py, warmup=warmup, repeats=repeats)
            results.append(
                summarize(
                    f"{name}.forge-python",
                    "xlsx-write",
                    samples,
                    ok=path.is_file(),
                    detail={"cells": cells, "fingerprint_source": meta["fingerprint"]},
                )
            )

            if have_xlsxwriter:

                def xw(count=cells, folder=directory):
                    return _write_xlsxwriter(count, folder)

                samples, path = measure(xw, warmup=warmup, repeats=repeats)
                results.append(
                    summarize(
                        f"{name}.xlsxwriter",
                        "xlsx-write",
                        samples,
                        ok=path.is_file(),
                        detail={"cells": cells},
                    )
                )
            else:
                results.append(skipped(f"{name}.xlsxwriter", "xlsx-write", "XlsxWriter not installed"))

            if have_openpyxl:

                def op_write(count=cells, folder=directory):
                    return _write_openpyxl_write_only(count, folder)

                samples, path = measure(op_write, warmup=warmup, repeats=repeats)
                results.append(
                    summarize(
                        f"{name}.openpyxl-write-only",
                        "xlsx-write",
                        samples,
                        ok=path.is_file(),
                        detail={"cells": cells},
                    )
                )
            else:
                results.append(
                    skipped(f"{name}.openpyxl-write-only", "xlsx-write", "openpyxl not installed")
                )

            if rust_bin is not None:

                def forge_rust(bin_path=rust_bin, count=cells, folder=directory):
                    return _write_forge_rust(bin_path, count, folder)

                samples, payload = measure(forge_rust, warmup=warmup, repeats=repeats)
                results.append(
                    summarize(
                        f"{name}.forge-rust",
                        "xlsx-write",
                        samples,
                        ok=bool(payload.get("ok")),
                        detail={"cells": cells, "rust_payload": payload},
                    )
                )

            if rust_writer is not None:

                def rxw(bin_path=rust_writer, count=cells, folder=directory):
                    return _write_rust_xlsxwriter(bin_path, count, folder)

                samples, payload = measure(rxw, warmup=max(0, warmup), repeats=max(1, repeats))
                results.append(
                    summarize(
                        f"{name}.rust-xlsxwriter",
                        "xlsx-write",
                        samples,
                        ok=bool(payload.get("ok")),
                        detail={"cells": cells, "rust_payload": payload},
                    )
                )
            else:
                results.append(
                    skipped(
                        f"{name}.rust-xlsxwriter",
                        "xlsx-write",
                        "tools/bench/rust_writer binary not built",
                    )
                )

        # Single-cell patch export + digest call counts (100K in full runs).
        if name in {"grid-100000", "grid-smoke"}:
            with tempfile.TemporaryDirectory(prefix="wf-bench-patch-") as tmp:
                directory = Path(tmp)
                xlsx = Path(meta["xlsx"])

                def patch(path=xlsx, folder=directory):
                    return _patch_export_profiled(path, folder)

                samples, payload = measure(patch, warmup=0, repeats=1 if smoke else max(1, min(repeats, 3)))
                results.append(
                    summarize(
                        f"{name}.patch-export",
                        "xlsx-write",
                        samples,
                        ok=payload.get("digest_calls", 0) > 0,
                        detail={
                            "digest_calls": payload.get("digest_calls"),
                            "note": "cProfile call counts for toolkit._digest during patch export",
                        },
                    )
                )
    return results
