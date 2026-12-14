"""XLSX read suite: calamine, openpyxl, Workbook Forge Python/Rust."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from tools.bench.fixtures import ensure_fixture, fixture_specs
from tools.bench.harness import TimedResult, ensure_rust_example, measure, skipped, summarize


def _read_forge_python(path: Path) -> int:
    from workbook_forge.xlsx import import_xlsx

    model = import_xlsx(path)
    document = model.to_dict()
    return sum(len(sheet["cells"]) for sheet in document["sheets"])


def _read_openpyxl(path: Path, *, read_only: bool) -> int:
    import openpyxl

    workbook = openpyxl.load_workbook(path, read_only=read_only, data_only=False)
    try:
        count = 0
        for sheet in workbook.worksheets:
            if read_only:
                for row in sheet.iter_rows():
                    for cell in row:
                        if cell.value is not None:
                            count += 1
            else:
                for row in sheet.iter_rows():
                    for cell in row:
                        if cell.value is not None:
                            count += 1
        return count
    finally:
        workbook.close()


def _read_calamine(path: Path) -> int:
    from python_calamine import CalamineWorkbook

    workbook = CalamineWorkbook.from_path(str(path))
    count = 0
    for name in workbook.sheet_names:
        sheet = workbook.get_sheet_by_name(name)
        for row in sheet.to_python(skip_empty_area=False):
            for value in row:
                # Calamine pads the used range with "" for absent cells.
                if value is None or value == "":
                    continue
                count += 1
    return count


def _read_forge_rust(binary: Path, path: Path) -> dict[str, Any]:
    result = subprocess.run(
        [str(binary), "import", str(path)],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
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
    names = ["grid-smoke"] if smoke else ["grid-10000", "grid-100000"]
    rust_bin: Path | None = None
    try:
        rust_bin = ensure_rust_example("bench_xlsx")
    except (OSError, subprocess.SubprocessError) as exc:
        results.append(skipped("forge-rust.build", "xlsx-read", f"rust example unavailable: {exc}"))

    have_openpyxl = True
    have_calamine = True
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        have_openpyxl = False
    try:
        import python_calamine  # noqa: F401
    except ImportError:
        have_calamine = False

    for name in names:
        meta = ensure_fixture(name, fixture_dir, smoke=smoke)
        xlsx = Path(meta["xlsx"])
        expected = fixture_specs(smoke=smoke)[name].cells

        def forge_py(path=xlsx):
            return _read_forge_python(path)

        samples, count = measure(forge_py, warmup=warmup, repeats=repeats)
        results.append(
            summarize(
                f"{name}.forge-python",
                "xlsx-read",
                samples,
                ok=count == expected,
                detail={"cells": count, "expected": expected, "fingerprint": meta["fingerprint"]},
            )
        )

        if have_calamine:

            def calamine(path=xlsx):
                return _read_calamine(path)

            samples, count = measure(calamine, warmup=warmup, repeats=repeats)
            results.append(
                summarize(
                    f"{name}.python-calamine",
                    "xlsx-read",
                    samples,
                    ok=count == expected,
                    detail={"cells": count, "expected": expected},
                )
            )
        else:
            results.append(skipped(f"{name}.python-calamine", "xlsx-read", "python-calamine not installed"))

        if have_openpyxl:
            for mode, read_only in (("openpyxl-read-only", True), ("openpyxl-editable", False)):

                def openpyxl_read(path=xlsx, flag=read_only):
                    return _read_openpyxl(path, read_only=flag)

                samples, count = measure(openpyxl_read, warmup=warmup, repeats=repeats)
                results.append(
                    summarize(
                        f"{name}.{mode}",
                        "xlsx-read",
                        samples,
                        ok=count == expected,
                        detail={"cells": count, "expected": expected},
                    )
                )
        else:
            results.append(skipped(f"{name}.openpyxl-read-only", "xlsx-read", "openpyxl not installed"))
            results.append(skipped(f"{name}.openpyxl-editable", "xlsx-read", "openpyxl not installed"))

        if rust_bin is not None:

            def forge_rust(bin_path=rust_bin, path=xlsx):
                return _read_forge_rust(bin_path, path)

            samples, payload = measure(forge_rust, warmup=warmup, repeats=repeats)
            cells = int(payload.get("cells", -1))
            results.append(
                summarize(
                    f"{name}.forge-rust",
                    "xlsx-read",
                    samples,
                    ok=cells == expected,
                    detail={"cells": cells, "expected": expected, "rust_payload": payload},
                )
            )
    return results
