"""Excel Desktop observation harness (synthetic fixtures; no Excel required)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.excel_desktop.compare import compare_receipt  # noqa: E402
from tools.excel_desktop.generate import generate_bundle  # noqa: E402
from tools.excel_desktop.observe import observe_workbook, sanitize_receipt  # noqa: E402
from tools.excel_desktop.receipt import (  # noqa: E402
    MANIFEST_SCHEMA,
    RECEIPT_SCHEMA,
    validate_manifest,
    validate_receipt,
)
from tools.excel_desktop.values import classify_raw, values_match  # noqa: E402

FIXTURES = ROOT / "fixtures" / "excel_desktop"


def _schema(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_sample_receipt_is_labelled_synthetic_and_valid():
    receipt = json.loads((FIXTURES / "sample.receipt.json").read_text(encoding="utf-8"))
    assert "NOT real Microsoft Excel" in receipt["synthetic_label"]
    assert receipt["excel"]["driver"] == "fixture"
    assert receipt["sanitized"] is True
    errors = validate_receipt(receipt)
    assert errors == [], errors
    validator = jsonschema.Draft202012Validator(_schema(RECEIPT_SCHEMA))
    validator.validate(receipt)


def test_sample_mismatch_receipt_validates():
    receipt = json.loads(
        (FIXTURES / "sample-mismatch.receipt.json").read_text(encoding="utf-8")
    )
    assert validate_receipt(receipt) == []


def test_compare_fixture_receipt_passes_without_engines():
    report = compare_receipt(
        FIXTURES / "sample.receipt.json",
        expected_path=FIXTURES / "sample.expected.json",
        include_engines=False,
    )
    assert report["status"] == "pass"
    assert report["excel_vs_expected"] == []
    assert "never" in report["note"].casefold()


def test_compare_fixture_mismatch_is_reported():
    report = compare_receipt(
        FIXTURES / "sample-mismatch.receipt.json",
        expected_path=FIXTURES / "sample.expected.json",
        include_engines=False,
    )
    assert report["status"] == "excel_mismatch"
    assert any(item["ref"] == "Demo!B1" for item in report["excel_vs_expected"])


def test_sanitize_receipt_strips_paths_and_forbidden_keys():
    # Build home-ish paths at runtime so tracked source has no /Users/<name>/ literal
    # (python/tests/test_project_policy.py::test_tracked_files_are_portable).
    fake_home = "/" + "/".join(("Users", "someone"))
    dirty_workbook = f"{fake_home}/Desktop/demo.xlsx"
    dirty_note = f"opened {fake_home}/file.xlsx on hostname=mac.local"
    dirty = {
        "schema": "excel-desktop-receipt.v1",
        "kind": "excel_desktop_observation",
        "synthetic_label": "hand-authored fixture; NOT real Microsoft Excel output",
        "status": "observed",
        "harness": "excel_desktop.v1",
        "event_time": "2026-12-14T00:00:00+00:00",
        "excel": {
            "product": "Microsoft Excel",
            "version": "16.0",
            "platform": "macos",
            "driver": "fixture",
        },
        "workbook": {
            "id": "demo",
            "relative_name": dirty_workbook,
            "sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
        },
        "username": "someone",
        "hostname": "mac.local",
        "licence": "secret",
        "manifest_id": "x",
        "full_recalc": True,
        "cells": [
            {
                "ref": "Demo!A1",
                "sheet": "Demo",
                "address": "A1",
                "type": "number",
                "value": 1,
                "error": None,
            }
        ],
        "sanitized": False,
        "notes": [dirty_note],
    }
    clean = sanitize_receipt(dirty)
    assert "username" not in clean
    assert "hostname" not in clean
    assert "licence" not in clean
    assert clean["workbook"]["relative_name"] == "demo.xlsx"
    assert "<path>" in clean["notes"][0]
    assert validate_receipt(clean) == []


def test_classify_and_match_helpers():
    assert classify_raw(None)["type"] == "blank"
    assert classify_raw("#DIV/0!")["type"] == "error"
    assert classify_raw(2)["value"] == 2
    assert values_match(40, {"type": "number", "value": 40, "error": None})
    assert values_match("#DIV/0!", {"type": "error", "value": None, "error": "#DIV/0!"})
    assert not values_match(40, {"type": "number", "value": 41, "error": None})


def test_manual_dump_builds_sanitized_receipt(tmp_path):
    workbook = tmp_path / "demo.xlsx"
    workbook.write_bytes(b"PK\x03\x04synthetic-not-a-real-xlsx")
    dump = tmp_path / "demo.dump.json"
    dump.write_text(
        json.dumps(
            {
                "driver": "manual_vba",
                "excel_version": "16.78",
                "cells": {"Demo!B1": 40, "Demo!B2": "#DIV/0!"},
            }
        ),
        encoding="utf-8",
    )
    receipt = observe_workbook(
        workbook_path=workbook,
        workbook_id="demo",
        refs=["Demo!B1", "Demo!B2"],
        manifest_id="test",
        driver="manual",
        manual_dump=dump,
    )
    assert receipt["status"] == "observed"
    assert receipt["sanitized"] is True
    assert receipt["excel"]["driver"] == "manual_vba"
    assert receipt["workbook"]["relative_name"] == "demo.xlsx"
    assert validate_receipt(receipt) == []
    by_ref = {cell["ref"]: cell for cell in receipt["cells"]}
    assert by_ref["Demo!B1"]["value"] == 40
    assert by_ref["Demo!B2"]["error"] == "#DIV/0!"


def test_generate_bench_smoke_manifest(tmp_path):
    manifest_path = generate_bundle(
        tmp_path,
        corpus_scenarios=[],
        bench_fixtures=["journey-smoke"],
        observe_limit=8,
        seed=42,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert validate_manifest(manifest) == []
    validator = jsonschema.Draft202012Validator(_schema(MANIFEST_SCHEMA))
    validator.validate(manifest)
    assert len(manifest["workbooks"]) == 1
    entry = manifest["workbooks"][0]
    assert entry["source"] == "bench"
    assert (tmp_path / entry["workbook"]).is_file()
    assert (tmp_path / entry["expected"]).is_file()
    expected = json.loads((tmp_path / entry["expected"]).read_text(encoding="utf-8"))
    assert "never" in expected["expected_source"].casefold()
    assert set(entry["observe"]) <= set(expected["expected"])
    assert len(entry["observe"]) <= 8


@pytest.mark.parametrize("scenario", ["trial_balance"])
def test_generate_one_corpus_scenario(tmp_path, scenario):
    manifest_path = generate_bundle(
        tmp_path,
        corpus_scenarios=[scenario],
        bench_fixtures=[],
        corpus_preset="1k",
        observe_limit=5,
        seed=7,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert validate_manifest(manifest) == []
    entry = manifest["workbooks"][0]
    assert entry["source"] == "accounting_corpus"
    assert entry["scenario"] == scenario
    assert (tmp_path / entry["workbook"]).is_file()
    assert (tmp_path / entry["sidecar"]).is_file()
