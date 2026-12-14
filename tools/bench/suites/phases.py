"""Fine-grained import/calc/export phase timings with optional memory probes."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from tools.bench.fixtures import ensure_fixture
from tools.bench.harness import TimedResult, measure, summarize
from tools.bench.phases import phase_results


def _profiled_journey(xlsx: Path, directory: Path, *, memory: bool) -> dict[str, Any]:
    from workbook_forge.profiling import record
    from workbook_forge.xlsx import export_xlsx, import_xlsx
    from tools.bench.fixtures import JOURNEY_EDIT_A1

    exported = directory / "phases-python.xlsx"
    if exported.exists():
        exported.unlink()
    with record(memory=memory) as phases:
        model = import_xlsx(xlsx)
        report = model.calculate()
        model.set_value("Inputs", "A1", JOURNEY_EDIT_A1)
        report = model.calculate()
        export_xlsx(model, exported, report=report)
    return {
        "phases": list(phases),
        "output": str(exported),
        "diagnostics_empty": not report.get("diagnostics"),
    }


def run(
    *,
    fixture_dir: Path,
    warmup: int,
    repeats: int,
    smoke: bool = False,
    memory: bool = False,
) -> list[TimedResult]:
    results: list[TimedResult] = []
    name = "journey-smoke" if smoke else "journey-2500-7500"
    meta = ensure_fixture(name, fixture_dir, smoke=smoke)
    xlsx = Path(meta["xlsx"])

    with tempfile.TemporaryDirectory(prefix="wf-bench-phases-") as tmp:
        directory = Path(tmp)
        snapshots: list[list[dict[str, Any]]] = []

        def once(path=xlsx, folder=directory, mem=memory):
            return _profiled_journey(path, folder, memory=mem)

        for _ in range(max(0, warmup)):
            once()
        wall_samples: list[float] = []
        ok = True
        for _ in range(max(1, repeats)):
            samples, payload = measure(once, warmup=0, repeats=1)
            wall_samples.extend(samples)
            snapshots.append(list(payload.get("phases") or []))
            ok = ok and bool(payload.get("diagnostics_empty", True))

        results.append(
            summarize(
                f"{name}.python.profiled_total",
                "phases",
                wall_samples,
                ok=ok,
                detail={
                    "fingerprint": meta["fingerprint"],
                    "memory_profile": memory,
                    "phases": snapshots[-1] if snapshots else [],
                    "expectation_source": "fixture journey path; no engine-derived expected values",
                },
            )
        )
        results.extend(
            phase_results(
                f"{name}.python",
                "phases",
                snapshots,
                ok=ok,
                detail={"fingerprint": meta["fingerprint"], "memory_profile": memory},
            )
        )
    return results
