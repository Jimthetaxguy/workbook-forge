#!/usr/bin/env python3
"""Measure Python XLSX patch-export cost for a seeded 100k-cell workbook.

Builds a one-sheet workbook of 100,000 numeric cells, imports it, edits one
cell, then times ``export_xlsx`` under cProfile. Prints wall time, ``_digest``
call counts, ``Workbook.open`` counts, and peak RSS.

Run from the repository root with ``PYTHONPATH=python``:

    python tools/xlsx_patch_profile.py
    python tools/xlsx_patch_profile.py --cells 10000
"""

from __future__ import annotations

import argparse
import cProfile
import pstats
import resource
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

from workbook_forge.toolkit import WorkbookModel  # noqa: E402
from workbook_forge.xlsx import export_xlsx, import_xlsx  # noqa: E402


def _rss_mib() -> float:
    # Linux ru_maxrss is KiB; macOS is bytes.
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return usage / (1024 * 1024)
    return usage / 1024


def _seeded_document(cell_count: int) -> dict:
    cells: dict[str, dict] = {}
    for index in range(cell_count):
        row = (index // 26) + 1
        column = index % 26
        address = f"{chr(ord('A') + column)}{row}"
        cells[address] = {"value": float(index % 1000)}
    return {
        "schema_version": 1,
        "sheets": [{"id": "s1", "name": "Data", "cells": cells, "column_widths": {}}],
        "inputs": {},
        "outputs": {},
    }


def _count_profile(stats: pstats.Stats) -> tuple[int, int]:
    digest_calls = 0
    open_calls = 0
    for func, (_cc, nc, _tt, _ct, _callers) in stats.stats.items():
        path, _line, name = func
        if name == "_digest":
            digest_calls += nc
        if name == "open" and path.endswith("workbook.py"):
            open_calls += nc
    return digest_calls, open_calls


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cells", type=int, default=100_000)
    parser.add_argument("--keep", type=Path, default=None, help="directory for base/edited xlsx")
    args = parser.parse_args()
    folder = Path(tempfile.mkdtemp(prefix="xlsx-patch-profile-")) if args.keep is None else args.keep
    folder.mkdir(parents=True, exist_ok=True)
    base = folder / "base.xlsx"
    edited = folder / "edited.xlsx"
    if edited.exists():
        edited.unlink()

    print(f"cells={args.cells} dir={folder}")
    print(f"rss_start_mib={_rss_mib():.1f}")
    if base.exists():
        print("fresh_generate_ms=skipped (reusing base.xlsx)")
    else:
        model = WorkbookModel(document=_seeded_document(args.cells))
        started = time.perf_counter()
        export_xlsx(model, base)
        print(f"fresh_generate_ms={(time.perf_counter() - started) * 1000:.1f}")
        del model

    imported = import_xlsx(base)
    imported.set_value("Data", "A1", 9999.0)

    # Time a plain export first (cProfile/tracemalloc both distort wall time on
    # large cell maps). Then re-run under cProfile only for call counts.
    rss_before = _rss_mib()
    started = time.perf_counter()
    export_xlsx(imported, edited)
    wall_ms = (time.perf_counter() - started) * 1000
    rss_after = _rss_mib()
    print(f"patch_export_ms={wall_ms:.1f}")
    print(f"rss_before_mib={rss_before:.1f}")
    print(f"rss_after_mib={rss_after:.1f}")

    recount = folder / "edited-profile.xlsx"
    if recount.exists():
        recount.unlink()
    imported.set_value("Data", "A1", 9998.0)
    profiler = cProfile.Profile()
    profiler.enable()
    export_xlsx(imported, recount)
    profiler.disable()
    digest_calls, open_calls = _count_profile(pstats.Stats(profiler))
    print(f"digest_calls={digest_calls}")
    print(f"workbook_open_calls={open_calls}")
    print(f"edited={edited}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
