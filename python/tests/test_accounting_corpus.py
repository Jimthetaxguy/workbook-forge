"""Accounting workload corpus: generate small presets and score both engines."""

from __future__ import annotations

import importlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.accounting_corpus import (  # noqa: E402
    PRESETS,
    SCENARIO_NAMES,
    SUPPORTED_FUNCTIONS,
    UNSUPPORTED_WANTED,
    assert_supported,
    build_scenario,
    evaluate_fixture,
    generate_fixture,
    preset_target_cells,
)
from tools.accounting_corpus.presets import MAX_POPULATED_CELLS  # noqa: E402

RUST_AVAILABLE = importlib.util.find_spec("workbook_forge._native") is not None
BACKENDS = ["python"] + (["rust"] if RUST_AVAILABLE else [])

# Seed matrix used to catch overflow / float fragility at large presets.
LARGE_PRESET_SEEDS = (1, 2, 7, 42, 99)


@pytest.fixture(scope="module")
def small_corpus(tmp_path_factory):
    """Generate every scenario at the 1k preset once for this module."""
    out = tmp_path_factory.mktemp("accounting_corpus_1k")
    paths = []
    for scenario in SCENARIO_NAMES:
        paths.append(generate_fixture(scenario, "1k", out, seed=42, export_xlsx=True))
    return out, paths


def test_presets_and_scenarios_are_stable():
    assert set(PRESETS) == {"1k", "10k", "50k", "100k", "250k", "500k", "1m"}
    assert PRESETS["1m"] == MAX_POPULATED_CELLS
    assert len(SCENARIO_NAMES) == 11
    assert "trial_balance" in SCENARIO_NAMES
    assert "cash_flow" in SCENARIO_NAMES


def test_corpus_functions_are_catalogued():
    for scenario in SCENARIO_NAMES:
        bundle = build_scenario(scenario, "1k", seed=7)
        assert bundle.populated_cells() <= preset_target_cells("1k") + 50
        assert bundle.populated_cells() <= MAX_POPULATED_CELLS
        assert_supported(bundle.functions_used)
        assert set(name.upper() for name in bundle.functions_used) <= SUPPORTED_FUNCTIONS
        assert bundle.expected, f"{scenario} must declare expected formula results"
        assert bundle.invariants, f"{scenario} must declare invariants"
        assert bundle.edit_effects, f"{scenario} must declare edit effects"


def test_unsupported_wanted_are_documented_findings():
    assert UNSUPPORTED_WANTED
    for item in UNSUPPORTED_WANTED:
        assert item["name"].upper() not in SUPPORTED_FUNCTIONS
        assert item["want"] and item["workaround"]


@pytest.mark.parametrize("scenario", SCENARIO_NAMES)
def test_sidecar_expected_never_comes_from_engines(scenario, tmp_path):
    bundle = build_scenario(scenario, "1k", seed=42)
    # Ground truth is attached before any engine import path runs.
    assert bundle.expected
    for value in bundle.expected.values():
        assert isinstance(value, float)
    sidecar = generate_fixture(scenario, "1k", tmp_path, seed=42, export_xlsx=False)
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    assert "never taken from the Python or Rust engines" in data["expected_source"]
    assert data["cell_count"] == bundle.populated_cells()


def test_generate_and_evaluate_small_presets(small_corpus):
    out, paths = small_corpus
    assert len(paths) == len(SCENARIO_NAMES)
    reports = []
    for sidecar in paths:
        assert sidecar.exists()
        xlsx = out / json.loads(sidecar.read_text(encoding="utf-8"))["workbook"]
        assert xlsx.exists(), "XLSX must be written for small presets in tests"
        for backend in BACKENDS:
            report = evaluate_fixture(sidecar, backend=backend, check_edits=True)
            reports.append(report)
            assert report.available, report.failures
            assert report.percent_evaluated == 100.0, report.failures
            assert report.percent_accuracy == 100.0, report.failures
            assert report.invariants_passed == report.invariants_checked, report.failures
            assert report.edit_effects_passed == report.edit_effects_checked, report.failures
    assert reports
    if not RUST_AVAILABLE:
        # Honest coverage note for the docs table; do not fail the suite.
        rust = evaluate_fixture(paths[0], backend="rust", check_edits=False)
        assert rust.available is False
        assert "unavailable" in rust.failures[0]


@pytest.mark.parametrize("scenario", SCENARIO_NAMES)
@pytest.mark.parametrize("preset", ["10k", "50k", "100k"])
@pytest.mark.parametrize("seed", LARGE_PRESET_SEEDS)
def test_large_presets_build_within_cap(scenario, preset, seed):
    """Every scenario×large-preset×seed builds without overflow and stays ≤ 100k cells."""
    bundle = build_scenario(scenario, preset, seed=seed)
    target = preset_target_cells(preset)
    assert bundle.populated_cells() <= MAX_POPULATED_CELLS
    # Stay near the advertised preset (consolidation historically undershot ~20%).
    assert bundle.populated_cells() >= int(target * 0.85), (
        f"{scenario}/{preset}/seed={seed} cells={bundle.populated_cells()} "
        f"below 85% of target {target}"
    )
    assert bundle.invariants
    for value in bundle.expected.values():
        assert value == value  # not NaN
        assert abs(value) != float("inf")


def test_partnership_shares_are_non_negative():
    for seed in LARGE_PRESET_SEEDS:
        bundle = build_scenario("partnership", "1k", seed=seed)
        for key, value in bundle.expected.items():
            if key.startswith("Partners!D") and key != "Partners!D1":
                # D column is TotalShare for partners and the total row.
                assert value >= -1e-12, (seed, key, value)


def test_package_is_importable_for_future_bench_suite():
    package = importlib.import_module("tools.accounting_corpus")
    assert hasattr(package, "generate_all")
    assert hasattr(package, "evaluate_fixture")
    assert "bench" not in Path(package.__file__).parts
