"""Million-cell scale: accounting-corpus import / calc / export / agent views.

Measures Python and Rust wall time plus peak RSS at 250k / 500k / 1m populated
cells (trial_balance). Expected formula results come from the corpus sidecar
(independent arithmetic), never from either engine.

Large fixtures are generated under the fixture dir (gitignored). A size that
OOMs or hits a hard host limit is recorded as skipped with the reason.
"""

from __future__ import annotations

import json
import os
import resource
import subprocess
import time
from pathlib import Path
from typing import Any

from tools.accounting_corpus.generate import generate_fixture
from tools.bench.harness import TimedResult, ensure_rust_example, skipped, summarize

SUITE = "scale"
SCALE_PRESETS = ("250k", "500k", "1m")
SMOKE_PRESETS = ("1k",)


def _peak_rss_mib() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux KiB; macOS bytes.
    if os.uname().sysname == "Darwin":
        return usage / (1024 * 1024)
    return usage / 1024


def _verify_expected(report_values: dict[str, Any], expected: dict[str, float]) -> bool:
    """Compare engine results to sidecar arithmetic with binary64-safe tolerance."""
    for key, want in expected.items():
        got = report_values.get(key)
        if got is None:
            return False
        try:
            delta = abs(float(got) - float(want))
            # Large money totals accumulate binary64 noise beyond a fixed 1e-6.
            tol = max(1e-6, abs(float(want)) * 1e-12, 1e-4)
            if delta > tol:
                return False
        except (TypeError, ValueError):
            return False
    return True


def _python_paths(
    xlsx: Path,
    sidecar: dict[str, Any],
) -> dict[str, Any]:
    """Import → calc → export → agent views in one process; return timings + RSS."""
    from workbook_forge.convert import to_canonical
    from workbook_forge.intake import summarize as intake_summarize
    from workbook_forge.views import cell_map, describe_model, insights, markdown_scan
    from workbook_forge.xlsx import export_xlsx, import_xlsx

    out: dict[str, Any] = {"ok": True}
    # Baseline RSS after imports (not a true empty process, but honest for the path).
    out["rss_before_mib"] = round(_peak_rss_mib(), 1)

    start = time.perf_counter()
    model = import_xlsx(xlsx)
    out["import_ms"] = (time.perf_counter() - start) * 1000

    start = time.perf_counter()
    report = model.calculate()
    out["calc_ms"] = (time.perf_counter() - start) * 1000
    out["calc_values"] = len(report.get("values") or {})
    out["ok"] = out["ok"] and not report.get("diagnostics")
    out["ok"] = out["ok"] and _verify_expected(report.get("values") or {}, sidecar["expected"])

    exported = xlsx.with_name(xlsx.stem + ".py-export.xlsx")
    if exported.exists():
        exported.unlink()
    start = time.perf_counter()
    export_xlsx(model, exported, report=report)
    out["export_ms"] = (time.perf_counter() - start) * 1000
    out["export_bytes"] = exported.stat().st_size

    # Agent views on the toolkit document (same populated cells).
    document = json.loads(xlsx.with_suffix(".document.json").read_text(encoding="utf-8"))
    workbook, _ = to_canonical(document)
    start = time.perf_counter()
    intake_summarize(workbook)
    out["agent_summarize_ms"] = (time.perf_counter() - start) * 1000
    start = time.perf_counter()
    insights(workbook)
    out["agent_insights_ms"] = (time.perf_counter() - start) * 1000
    start = time.perf_counter()
    describe_model(workbook)
    out["agent_describe_ms"] = (time.perf_counter() - start) * 1000
    start = time.perf_counter()
    page = cell_map(workbook, limit=40)
    out["agent_cell_map_page_ms"] = (time.perf_counter() - start) * 1000
    start = time.perf_counter()
    markdown_scan(workbook, limit=40)
    out["agent_markdown_page_ms"] = (time.perf_counter() - start) * 1000
    # Full dumps are the known agent-context cost; time once, record bytes.
    start = time.perf_counter()
    full_map = cell_map(workbook)
    out["agent_cell_map_full_ms"] = (time.perf_counter() - start) * 1000
    raw = json.dumps(full_map, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    out["agent_cell_map_full_bytes"] = len(raw)
    out["agent_cell_map_page_bytes"] = len(
        json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )

    out["peak_rss_mib"] = round(_peak_rss_mib(), 1)
    out["total_ms"] = (
        out["import_ms"]
        + out["calc_ms"]
        + out["export_ms"]
        + out["agent_summarize_ms"]
        + out["agent_insights_ms"]
        + out["agent_describe_ms"]
        + out["agent_cell_map_page_ms"]
        + out["agent_markdown_page_ms"]
        + out["agent_cell_map_full_ms"]
    )
    return out


def _rust_paths(binary: Path, xlsx: Path, sidecar: dict[str, Any]) -> dict[str, Any]:
    """Run Rust ``bench_xlsx scale`` (import/calc/export, no Inputs edit).

    Prefers the child's self-reported peak RSS (attributable to this Rust
    process). Falls back to an isolating helper so ``RUSAGE_CHILDREN`` cannot
    inherit peaks from earlier Python scale children or a cargo build.
    Calculated values are checked against the corpus sidecar.
    """
    out: dict[str, Any] = {"ok": True}
    exported = xlsx.with_name(xlsx.stem + ".rs-export.xlsx")
    if exported.exists():
        exported.unlink()

    # Isolate measurement in a fresh Python child: its only waited child is
    # bench_xlsx, so RUSAGE_CHILDREN cannot inherit prior suite peaks.
    helper = xlsx.with_name(xlsx.stem + "._rust_scale_helper.py")
    helper.write_text(
        "import json, os, resource, subprocess, sys\n"
        f"binary, xlsx, exported = {str(binary)!r}, {str(xlsx)!r}, {str(exported)!r}\n"
        "proc = subprocess.run(\n"
        "    [binary, 'scale', xlsx, exported],\n"
        "    check=True, capture_output=True, text=True, timeout=1800,\n"
        ")\n"
        "payload = json.loads(proc.stdout)\n"
        "if payload.get('peak_rss_mib') is None:\n"
        "    usage = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss\n"
        "    if os.uname().sysname == 'Darwin':\n"
        "        payload['peak_rss_mib'] = round(usage / (1024 * 1024), 1)\n"
        "    else:\n"
        "        payload['peak_rss_mib'] = round(usage / 1024, 1)\n"
        "    payload['peak_rss_source'] = 'rusage_children_isolated'\n"
        "else:\n"
        "    payload['peak_rss_source'] = 'rust_self'\n"
        "print(json.dumps(payload))\n",
        encoding="utf-8",
    )
    try:
        proc = subprocess.run(
            [sys_executable(), str(helper)],
            check=True,
            capture_output=True,
            text=True,
            timeout=1800,
        )
    finally:
        helper.unlink(missing_ok=True)

    payload = json.loads(proc.stdout)
    timings = payload.get("timings") or {}
    out["import_ms"] = float(timings.get("import_ms") or 0)
    out["calc_ms"] = float(timings.get("calc_ms") or 0)
    out["export_ms"] = float(timings.get("export_ms") or 0)
    out["ok"] = out["ok"] and bool(payload.get("ok", True))
    out["ok"] = out["ok"] and _verify_expected(payload.get("values") or {}, sidecar["expected"])
    out["calc_values"] = payload.get("calc_values")
    if exported.is_file():
        out["export_bytes"] = exported.stat().st_size
    out["peak_rss_mib"] = round(float(payload.get("peak_rss_mib") or 0), 1)
    out["peak_rss_source"] = payload.get("peak_rss_source")
    out["sidecar_cells"] = sidecar.get("cell_count")
    out["expected_keys"] = len(sidecar.get("expected") or {})
    return out


def _mem_available_mib() -> float | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024.0
    except OSError:
        return None
    return None


def run(
    *,
    fixture_dir: Path,
    warmup: int = 0,
    repeats: int = 1,
    smoke: bool = False,
    **_kwargs: Any,
) -> list[TimedResult]:
    results: list[TimedResult] = []
    presets = SMOKE_PRESETS if smoke else SCALE_PRESETS
    corpus_dir = fixture_dir / "accounting_corpus_scale"
    corpus_dir.mkdir(parents=True, exist_ok=True)

    rust_bin: Path | None = None
    try:
        rust_bin = ensure_rust_example("bench_xlsx")
    except (OSError, subprocess.SubprocessError) as exc:
        results.append(skipped("forge-rust.build", SUITE, f"rust example unavailable: {exc}"))

    available = _mem_available_mib()
    results.append(
        summarize(
            "host.mem_available_mib",
            SUITE,
            [float(available or 0.0)],
            detail={"mem_available_mib": available, "note": "Linux MemAvailable at suite start"},
        )
    )

    for preset in presets:
        try:
            generate_fixture(
                "trial_balance",
                preset,
                corpus_dir,
                seed=1,
                export_xlsx=True,
            )
        except MemoryError as error:
            results.append(skipped(f"{preset}.generate", SUITE, f"MemoryError: {error}"))
            continue
        except Exception as error:  # noqa: BLE001
            results.append(skipped(f"{preset}.generate", SUITE, f"generate failed: {error}"))
            continue

        xlsx = corpus_dir / f"trial_balance_{preset}.xlsx"
        sidecar_path = corpus_dir / f"trial_balance_{preset}.json"
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        results.append(
            summarize(
                f"{preset}.fixture",
                SUITE,
                [0.0],
                detail={
                    "cell_count": sidecar.get("cell_count"),
                    "xlsx_bytes": xlsx.stat().st_size if xlsx.is_file() else None,
                    "expected_keys": len(sidecar.get("expected") or {}),
                },
            )
        )

        # Python path in a child process so peak RSS is attributable and an OOM
        # at 1m does not kill the suite runner.
        child_script = corpus_dir / f"_scale_python_{preset}.py"
        child_script.write_text(
            "import json, sys\n"
            f"sys.path.insert(0, {str(Path(__file__).resolve().parents[3])!r})\n"
            "from pathlib import Path\n"
            "from tools.bench.suites.scale import _python_paths\n"
            f"xlsx = Path({str(xlsx)!r})\n"
            f"sidecar = json.loads(Path({str(sidecar_path)!r}).read_text(encoding='utf-8'))\n"
            "print(json.dumps(_python_paths(xlsx, sidecar)))\n",
            encoding="utf-8",
        )
        try:
            for _ in range(max(0, warmup)):
                subprocess.run(
                    [sys_executable(), str(child_script)],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=1800,
                    env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[3])},
                )
            samples: dict[str, list[float]] = {}
            last: dict[str, Any] = {}
            ok = True
            for _ in range(max(1, repeats)):
                proc = subprocess.run(
                    [sys_executable(), str(child_script)],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=1800,
                    env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[3])},
                )
                if proc.returncode != 0:
                    reason = (proc.stderr or proc.stdout or f"exit {proc.returncode}")[-500:]
                    results.append(skipped(f"{preset}.python", SUITE, reason))
                    ok = False
                    break
                last = json.loads(proc.stdout)
                ok = ok and bool(last.get("ok"))
                for key in (
                    "import_ms",
                    "calc_ms",
                    "export_ms",
                    "agent_summarize_ms",
                    "agent_insights_ms",
                    "agent_describe_ms",
                    "agent_cell_map_page_ms",
                    "agent_markdown_page_ms",
                    "agent_cell_map_full_ms",
                    "peak_rss_mib",
                    "total_ms",
                ):
                    samples.setdefault(key, []).append(float(last[key]))
            if samples:
                for key, values in samples.items():
                    unit = "MiB" if key.endswith("_rss_mib") else "ms"
                    row = summarize(
                        f"{preset}.python.{key}",
                        SUITE,
                        values,
                        ok=ok,
                        detail={
                            "cell_count": sidecar.get("cell_count"),
                            "export_bytes": last.get("export_bytes"),
                            "calc_values": last.get("calc_values"),
                            "agent_cell_map_full_bytes": last.get("agent_cell_map_full_bytes"),
                            "agent_cell_map_page_bytes": last.get("agent_cell_map_page_bytes"),
                        },
                    )
                    row.unit = unit
                    results.append(row)
            elif not any(item.name.startswith(f"{preset}.python") for item in results):
                results.append(skipped(f"{preset}.python", SUITE, "no successful python samples"))
        except subprocess.TimeoutExpired:
            results.append(skipped(f"{preset}.python", SUITE, "timeout after 1800s"))
        except MemoryError as error:
            results.append(skipped(f"{preset}.python", SUITE, f"MemoryError: {error}"))

        if rust_bin is not None:
            try:
                for _ in range(max(0, warmup)):
                    _rust_paths(rust_bin, xlsx, sidecar)
                rust_samples: dict[str, list[float]] = {}
                rust_last: dict[str, Any] = {}
                rust_ok = True
                for _ in range(max(1, repeats)):
                    rust_last = _rust_paths(rust_bin, xlsx, sidecar)
                    rust_ok = rust_ok and bool(rust_last.get("ok"))
                    for key in ("import_ms", "calc_ms", "export_ms", "peak_rss_mib"):
                        rust_samples.setdefault(key, []).append(float(rust_last[key]))
                for key, values in rust_samples.items():
                    unit = "MiB" if key.endswith("_rss_mib") else "ms"
                    row = summarize(
                        f"{preset}.rust.{key}",
                        SUITE,
                        values,
                        ok=rust_ok,
                        detail={
                            "cell_count": sidecar.get("cell_count"),
                            "export_bytes": rust_last.get("export_bytes"),
                            "calc_values": rust_last.get("calc_values"),
                            "peak_rss_source": rust_last.get("peak_rss_source"),
                            "note": (
                                "agent views are Python intake adapters; "
                                "Rust uses bench_xlsx import/calc/export; "
                                "ok requires sidecar expected match"
                            ),
                        },
                    )
                    row.unit = unit
                    results.append(row)
            except (subprocess.SubprocessError, OSError, MemoryError, json.JSONDecodeError) as error:
                results.append(skipped(f"{preset}.rust", SUITE, str(error)[-500:]))

    return results


def sys_executable() -> str:
    import sys

    return sys.executable
