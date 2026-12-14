"""Fast smoke coverage for tools.bench (tiny fixtures, no large files)."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load():
    import sys

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module("tools.bench.cli")


def test_bench_generate_and_smoke_run(tmp_path):
    cli = _load()
    fixtures = tmp_path / "fixtures"
    out = tmp_path / "run"
    assert (
        cli.main(["generate", "--suite", "smoke", "--out", str(fixtures)]) == 0
    )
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
    # Comparison libraries may be absent; Forge-only paths should still pass.
    payload = json.loads((out / "results.json").read_text(encoding="utf-8"))
    assert payload["schema"] == "workbook-forge.bench.v1"
    assert payload["context"]["commit"]
    assert payload["results"]
    forge = [
        item
        for item in payload["results"]
        if "forge" in item["name"] and not item.get("skipped")
    ]
    assert forge, "expected at least one Forge measurement"
    assert all(item["ok"] for item in forge)
    assert (out / "results.csv").is_file()
    assert (out / "report.html").is_file()
    assert code in {0, 1}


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
