"""Deterministic synthetic accounting workload corpus (development-only).

Generate seeded XLSX workbooks plus JSON sidecars of known inputs, independently
calculated expected results, reconciliation invariants, and expected edit
effects. Designed so a later benchmark suite can import this package without
depending on engine results for ground truth.

Public surface:

- ``PRESETS`` / ``SCENARIO_NAMES`` — size and workload identifiers
- ``generate_fixture`` / ``generate_all`` — write workbook + sidecar
- ``evaluate_fixture`` — load a fixture in an engine and score coverage
- ``SUPPORTED_FUNCTIONS`` / ``UNSUPPORTED_WANTED`` — catalog-backed function facts
"""

from __future__ import annotations

from .catalog import SUPPORTED_FUNCTIONS, UNSUPPORTED_WANTED, assert_supported
from .evaluate import EvaluationReport, evaluate_fixture
from .generate import generate_all, generate_fixture
from .presets import PRESETS, preset_target_cells
from .scenarios import SCENARIO_NAMES, build_scenario

__all__ = [
    "PRESETS",
    "SCENARIO_NAMES",
    "SUPPORTED_FUNCTIONS",
    "UNSUPPORTED_WANTED",
    "EvaluationReport",
    "assert_supported",
    "build_scenario",
    "evaluate_fixture",
    "generate_all",
    "generate_fixture",
    "preset_target_cells",
]
