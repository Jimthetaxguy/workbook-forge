"""Peak process memory: Forge vs openpyxl for 100K import+edit+export."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from tools.bench.fixtures import ensure_fixture
from tools.bench.harness import TimedResult, skipped, summarize

_WORKER = r"""
import json
import resource
import sys
from pathlib import Path

xlsx = Path(sys.argv[1])
out = Path(sys.argv[2])
engine = sys.argv[3]

def peak_rss_bytes() -> int:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return int(usage)
    return int(usage) * 1024

if engine == "forge":
    from workbook_forge.xlsx import export_xlsx, import_xlsx
    model = import_xlsx(xlsx)
    model.set_value("Data", "A1", 99)
    if out.exists():
        out.unlink()
    export_xlsx(model, out)
elif engine == "openpyxl":
    import openpyxl
    workbook = openpyxl.load_workbook(xlsx)
    workbook["Data"]["A1"] = 99
    workbook.save(out)
    workbook.close()
else:
    raise SystemExit(f"unknown engine {engine}")
print(json.dumps({"peak_rss_bytes": peak_rss_bytes()}))
"""


def _subprocess_peak(xlsx: Path, directory: Path, engine: str) -> int:
    target = directory / f"{engine}-memory.xlsx"
    if target.exists():
        target.unlink()
    result = subprocess.run(
        [sys.executable, "-c", _WORKER, str(xlsx), str(target), engine],
        check=True,
        capture_output=True,
        text=True,
        timeout=600,
    )
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    return int(payload["peak_rss_bytes"])


def run(
    *,
    fixture_dir: Path,
    warmup: int,
    repeats: int,
    smoke: bool = False,
) -> list[TimedResult]:
    del warmup  # cold subprocesses; no in-process warmup
    results: list[TimedResult] = []
    name = "grid-smoke" if smoke else "grid-100000"
    meta = ensure_fixture(name, fixture_dir, smoke=smoke)
    xlsx = Path(meta["xlsx"])
    samples = max(1, repeats)

    with tempfile.TemporaryDirectory(prefix="wf-bench-mem-") as tmp:
        directory = Path(tmp)
        forge_samples = [_subprocess_peak(xlsx, directory, "forge") for _ in range(samples)]
        forge_mib = [value / (1024 * 1024) for value in forge_samples]
        results.append(
            summarize(
                f"{name}.forge-python.peak_rss",
                "memory",
                forge_mib,
                ok=min(forge_samples) > 0,
                detail={
                    "peak_rss_bytes_samples": forge_samples,
                    "unit_note": "median_ms field holds MiB for this suite",
                    "fingerprint": meta["fingerprint"],
                },
            )
        )
        results[-1].unit = "MiB"

        try:
            import openpyxl  # noqa: F401
        except ImportError:
            results.append(skipped(f"{name}.openpyxl.peak_rss", "memory", "openpyxl not installed"))
            return results

        openpyxl_samples = [_subprocess_peak(xlsx, directory, "openpyxl") for _ in range(samples)]
        openpyxl_mib = [value / (1024 * 1024) for value in openpyxl_samples]
        forge_median = sorted(forge_samples)[len(forge_samples) // 2]
        openpyxl_median = sorted(openpyxl_samples)[len(openpyxl_samples) // 2]
        results.append(
            summarize(
                f"{name}.openpyxl.peak_rss",
                "memory",
                openpyxl_mib,
                ok=min(openpyxl_samples) > 0,
                detail={
                    "peak_rss_bytes_samples": openpyxl_samples,
                    "unit_note": "median_ms field holds MiB for this suite",
                    "ratio_forge_over_openpyxl": round(forge_median / openpyxl_median, 4)
                    if openpyxl_median
                    else None,
                },
            )
        )
        results[-1].unit = "MiB"
    return results
