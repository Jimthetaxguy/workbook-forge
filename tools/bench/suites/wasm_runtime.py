"""WASM payload / init / parity probes against the accounting corpus.

Parity expected values come from the corpus sidecar (independent arithmetic),
never from either engine. When the wasm32 package or Node tooling is missing,
measurements are skipped with an explicit reason.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from tools.accounting_corpus.generate import generate_fixture
from tools.bench.harness import TimedResult, skipped, summarize

SUITE = "wasm"
ROOT = Path(__file__).resolve().parents[3]


def _pkg_dir() -> Path:
    return ROOT / "web" / "forge-engine" / "pkg"


def _wasm_files(pkg: Path) -> dict[str, Path]:
    return {
        "wasm": pkg / "workbook_forge_bg.wasm",
        "js": pkg / "workbook_forge.js",
        "dts": pkg / "workbook_forge.d.ts",
    }


def _ensure_corpus(fixture_dir: Path, preset: str) -> Path:
    out = fixture_dir / "accounting_corpus"
    out.mkdir(parents=True, exist_ok=True)
    generate_fixture("trial_balance", preset, out, seed=1, export_xlsx=True)
    return out / f"trial_balance_{preset}.xlsx"


def run(
    *,
    fixture_dir: Path,
    warmup: int = 1,
    repeats: int = 5,
    smoke: bool = False,
    **_kwargs: Any,
) -> list[TimedResult]:
    results: list[TimedResult] = []
    pkg = _pkg_dir()
    files = _wasm_files(pkg)
    if not files["wasm"].is_file():
        results.append(
            skipped(
                "wasm.payload",
                SUITE,
                "web/forge-engine/pkg missing; run bash web/forge-engine/build-wasm.sh",
            )
        )
        return results

    payload = {
        name: path.stat().st_size
        for name, path in files.items()
        if path.is_file()
    }
    results.append(
        TimedResult(
            name="wasm.payload_bytes",
            suite=SUITE,
            elapsed_ms=[float(payload["wasm"])],
            median_ms=float(payload["wasm"]),
            spread_ms=0.0,
            unit="bytes",
            detail={"files": payload, "limit_note": "MAX_WORKBOOK_CELLS=1000000; snapshotJson dumps all cells"},
        )
    )

    preset = "1k" if smoke else "10k"
    try:
        xlsx_path = _ensure_corpus(fixture_dir, preset)
        sidecar = xlsx_path.with_suffix(".json")
    except Exception as error:  # noqa: BLE001
        results.append(skipped("wasm.corpus", SUITE, f"corpus generate failed: {error}"))
        return results

    node_script = ROOT / "tools" / "bench" / "wasm_probe.mjs"
    if not node_script.is_file():
        results.append(skipped("wasm.init", SUITE, "tools/bench/wasm_probe.mjs missing"))
        return results

    env = {**os.environ, "WF_WASM_XLSX": str(xlsx_path), "WF_WASM_SIDECAR": str(sidecar)}
    samples: list[float] = []
    last: dict[str, Any] | None = None
    for index in range(max(0, warmup) + max(1, repeats)):
        started = time.perf_counter()
        finished = subprocess.run(
            ["node", str(node_script)],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        elapsed = (time.perf_counter() - started) * 1000.0
        if finished.returncode != 0:
            results.append(
                skipped(
                    "wasm.probe",
                    SUITE,
                    f"node probe failed: {finished.stderr.strip() or finished.stdout.strip()}",
                )
            )
            return results
        payload_out = json.loads(finished.stdout)
        last = payload_out
        if index >= warmup:
            samples.append(elapsed)

    assert last is not None
    results.append(
        summarize(
            "wasm.open_calc_describe_ms",
            SUITE,
            samples,
            ok=bool(last.get("ok")),
            detail={
                "init_ms": last.get("init_ms"),
                "open_ms": last.get("open_ms"),
                "calc_ms": last.get("calc_ms"),
                "describe_bytes": last.get("describe_bytes"),
                "snapshot_bytes": last.get("snapshot_bytes"),
                "page_bytes": last.get("page_bytes"),
                "parity_checked": last.get("parity_checked"),
                "parity_mismatches": last.get("parity_mismatches"),
                "peak_js_heap_mb": last.get("peak_js_heap_mb"),
            },
        )
    )
    if last.get("parity_mismatches"):
        results[-1].ok = False
        results[-1].detail["mismatch_sample"] = last.get("mismatch_sample")
    return results
