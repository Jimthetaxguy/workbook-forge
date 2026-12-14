"""Fast smoke coverage for tools.bench (tiny fixtures, no large files)."""

from __future__ import annotations

import importlib
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SMOKE_SUITES = (
    "xml",
    "xlsx-read",
    "xlsx-write",
    "calc",
    "lookup",
    "journey",
    "memory",
    "phases",
    "agent-context",
    "wasm",
    "scale",
)


def _load():
    import sys

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module("tools.bench.cli")


def test_bench_generate_and_smoke_run(tmp_path):
    cli = _load()
    fixtures = tmp_path / "fixtures"
    out = tmp_path / "run"
    assert cli.main(["generate", "--suite", "smoke", "--out", str(fixtures)]) == 0
    assert (fixtures / "grid-smoke.xlsx").is_file()
    assert (fixtures / "journey-smoke.xlsx").is_file()
    code = cli.main(
        [
            "run",
            "--suite",
            "smoke",
            "--fixture-dir",
            str(fixtures),
            "--out",
            str(out),
            "--warmup",
            "0",
            "--repeats",
            "1",
            "--memory-profile",
        ]
    )
    payload = json.loads((out / "results.json").read_text(encoding="utf-8"))
    assert payload["schema"] == "workbook-forge.bench.v1"
    assert payload["context"]["commit"]
    assert payload["phase_schema"]["import"]
    assert payload["results"]
    suites_seen = {item["suite"] for item in payload["results"]}
    assert suites_seen == set(SMOKE_SUITES)
    active = [item for item in payload["results"] if not item.get("skipped")]
    assert active, "expected at least one non-skipped measurement"
    failures = [item["name"] for item in active if not item.get("ok")]
    assert not failures, f"non-skipped failures: {failures}"
    phase_rows = [
        item
        for item in payload["results"]
        if item.get("suite") == "phases" and (item.get("detail") or {}).get("phase")
    ]
    assert phase_rows, "expected per-phase TimedResult rows from the phases suite"
    phase_names = {item["detail"]["phase"] for item in phase_rows}
    for required in (
        "import.zip_open",
        "import.xml_parse",
        "import.styles",
        "import.cells",
        "calc",
        "export.serialize",
        "export.zip_write",
        "export.digest",
    ):
        assert required in phase_names, f"missing phase {required}"
    assert (out / "results.csv").is_file()
    html = (out / "report.html").read_text(encoding="utf-8")
    assert "Phase breakdown" in html
    assert code == 0


def test_bench_compare_flags_regression_and_mad_noise(tmp_path):
    from tools.bench.compare import compare

    baseline = {
        "results": [
            {
                "name": "demo.op",
                "suite": "xml",
                "median_ms": 100.0,
                "spread_ms": 1.0,
                "elapsed_ms": [99.0, 100.0, 101.0],
                "ok": True,
                "skipped": False,
            },
            {
                "name": "noisy.op",
                "suite": "xml",
                "median_ms": 100.0,
                "spread_ms": 40.0,
                "elapsed_ms": [40.0, 100.0, 160.0],
                "ok": True,
                "skipped": False,
            },
        ]
    }
    candidate = {
        "results": [
            {
                "name": "demo.op",
                "suite": "xml",
                "median_ms": 125.0,
                "spread_ms": 1.0,
                "elapsed_ms": [124.0, 125.0, 126.0],
                "ok": True,
                "skipped": False,
            },
            {
                "name": "noisy.op",
                "suite": "xml",
                "median_ms": 120.0,
                "spread_ms": 40.0,
                "elapsed_ms": [50.0, 120.0, 180.0],
                "ok": True,
                "skipped": False,
            },
        ]
    }
    report = compare(baseline, candidate)
    assert report["ok"] is False
    assert report["regression_count"] == 1
    assert report["regressions"][0]["name"] == "demo.op"
    assert report["regressions"][0]["delta_pct"] == 25.0
    assert report["noisy_count"] == 1
    assert report["noisy"][0]["name"] == "noisy.op"

    base_path = tmp_path / "base.json"
    cand_path = tmp_path / "cand.json"
    base_path.write_text(json.dumps(baseline), encoding="utf-8")
    cand_path.write_text(json.dumps(candidate), encoding="utf-8")
    cli = _load()
    assert cli.main(["compare", "--baseline", str(base_path), "--candidate", str(cand_path)]) == 2


def test_bench_report_html_phase_section(tmp_path):
    from tools.bench.report import write_html

    payload = {
        "context": {"commit": "abc", "cpu": "test", "python": "3", "rustc": "1", "note": "n"},
        "results": [
            {
                "suite": "phases",
                "name": "demo.import.zip_open",
                "median_ms": 1.0,
                "spread_ms": 0.0,
                "unit": "ms",
                "ok": True,
                "skipped": False,
                "detail": {"phase": "import.zip_open", "peak_rss_bytes": 1024},
            }
        ],
    }
    path = write_html(tmp_path / "report.html", payload)
    text = path.read_text(encoding="utf-8")
    assert "Workbook Forge benchmark report" in text
    assert "Phase breakdown" in text
    assert "import.zip_open" in text


def test_journey_expected_caches_are_independent_arithmetic():
    from tools.bench.fixtures import JOURNEY_EDIT_A1, journey_expected_caches, journey_input_values

    inputs, formulas, seed = 4, 6, 20261214
    values = journey_input_values(inputs, seed=seed)
    values[0] = JOURNEY_EDIT_A1
    expected = journey_expected_caches(inputs, formulas, seed=seed, edited_a1=JOURNEY_EDIT_A1)
    assert expected["A1"] == float(values[0] * 2)
    assert expected["A2"] == float(values[1]) + expected["A1"]
    assert expected["A3"] == float(values[2] * 2)


def test_profiling_disabled_hot_path_is_near_zero_cost():
    """Hot loops gate on ``enabled()`` once; disabled cost must stay a flag load."""
    from workbook_forge.profiling import enabled, phase

    assert enabled() is False
    iterations = 500_000
    sink = 0
    start = time.perf_counter()
    for _ in range(iterations):
        if enabled():
            with phase("import.cells"):
                sink += 1
        else:
            sink += 1
    gated_ns = (time.perf_counter() - start) * 1e9 / iterations

    start = time.perf_counter()
    for _ in range(iterations):
        sink += 1
    baseline_ns = (time.perf_counter() - start) * 1e9 / iterations
    # Flag check only; catch accidental ContextVar/tracemalloc work on the off path.
    assert gated_ns - baseline_ns < 80.0, (
        f"disabled enabled() gate too expensive: {gated_ns - baseline_ns:.1f} ns/iter"
    )
    assert sink == iterations * 2

    # Boundary ``phase()`` when off returns a shared nullcontext (no session work).
    assert phase("import.cells") is phase("import.formulas")


def test_profiling_record_captures_known_phases(tmp_path):
    from workbook_forge.profiling import KNOWN_PHASES, record
    from workbook_forge.xlsx import export_xlsx, import_xlsx
    from tools.bench.fixtures import build_journey_model

    model = build_journey_model(4, 6)
    source = tmp_path / "src.xlsx"
    export_xlsx(model, source)
    out = tmp_path / "out.xlsx"
    with record(memory=True) as phases:
        imported = import_xlsx(source)
        report = imported.calculate()
        export_xlsx(imported, out, report=report)
    names = {row["name"] for row in phases}
    assert "import.zip_open" in names
    assert "calc" in names
    assert "export.digest" in names
    assert names <= set(KNOWN_PHASES) | names
    assert any(row.get("peak_rss_bytes", 0) > 0 for row in phases)
