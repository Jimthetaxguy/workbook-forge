"""Fast smoke coverage for tools.bench (tiny fixtures, no large files)."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SMOKE_SUITES = ("xml", "xlsx-read", "xlsx-write", "calc", "journey", "memory")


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
        ]
    )
    payload = json.loads((out / "results.json").read_text(encoding="utf-8"))
    assert payload["schema"] == "workbook-forge.bench.v1"
    assert payload["context"]["commit"]
    assert payload["results"]
    suites_seen = {item["suite"] for item in payload["results"]}
    assert suites_seen == set(SMOKE_SUITES)
    active = [item for item in payload["results"] if not item.get("skipped")]
    assert active, "expected at least one non-skipped measurement"
    failures = [item["name"] for item in active if not item.get("ok")]
    assert not failures, f"non-skipped failures: {failures}"
    assert (out / "results.csv").is_file()
    assert (out / "report.html").is_file()
    assert code == 0


def test_bench_compare_flags_regression(tmp_path):
    from tools.bench.compare import compare

    baseline = {
        "results": [
            {
                "name": "demo.op",
                "suite": "xml",
                "median_ms": 100.0,
                "spread_ms": 1.0,
                "ok": True,
                "skipped": False,
            }
        ]
    }
    candidate = {
        "results": [
            {
                "name": "demo.op",
                "suite": "xml",
                "median_ms": 125.0,
                "spread_ms": 1.0,
                "ok": True,
                "skipped": False,
            }
        ]
    }
    report = compare(baseline, candidate)
    assert report["ok"] is False
    assert report["regression_count"] == 1
    assert report["regressions"][0]["delta_pct"] == 25.0

    base_path = tmp_path / "base.json"
    cand_path = tmp_path / "cand.json"
    base_path.write_text(json.dumps(baseline), encoding="utf-8")
    cand_path.write_text(json.dumps(candidate), encoding="utf-8")
    cli = _load()
    assert cli.main(["compare", "--baseline", str(base_path), "--candidate", str(cand_path)]) == 2


def test_bench_report_html(tmp_path):
    from tools.bench.report import write_html

    payload = {
        "context": {"commit": "abc", "cpu": "test", "python": "3", "rustc": "1", "note": "n"},
        "results": [
            {
                "suite": "xml",
                "name": "demo",
                "median_ms": 1.0,
                "spread_ms": 0.0,
                "unit": "ms",
                "ok": True,
                "skipped": False,
                "detail": {},
            }
        ],
    }
    path = write_html(tmp_path / "report.html", payload)
    text = path.read_text(encoding="utf-8")
    assert "Workbook Forge benchmark report" in text
    assert "demo" in text


def test_journey_expected_caches_are_independent_arithmetic():
    from tools.bench.fixtures import JOURNEY_EDIT_A1, journey_expected_caches, journey_input_values

    inputs, formulas, seed = 4, 6, 20261214
    values = journey_input_values(inputs, seed=seed)
    values[0] = JOURNEY_EDIT_A1
    expected = journey_expected_caches(inputs, formulas, seed=seed, edited_a1=JOURNEY_EDIT_A1)
    assert expected["A1"] == float(values[0] * 2)
    assert expected["A2"] == float(values[1]) + expected["A1"]
    assert expected["A3"] == float(values[2] * 2)
