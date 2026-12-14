"""Evaluate a generated fixture against its sidecar oracle."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .builder import nearly_equal


@dataclass
class EvaluationReport:
    scenario: str
    preset: str
    backend: str
    formula_cells: int
    evaluated_ok: int
    evaluated_failed: int
    percent_evaluated: float
    accuracy_checked: int
    accuracy_matched: int
    percent_accuracy: float
    invariants_checked: int
    invariants_passed: int
    edit_effects_checked: int
    edit_effects_passed: int
    failures: list[str] = field(default_factory=list)
    available: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _load_sidecar(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _backend_model(document: dict[str, Any], backend: str):
    from workbook_forge.toolkit import NativeUnavailableError, WorkbookModel

    try:
        return WorkbookModel(document=document, backend=backend)
    except NativeUnavailableError:
        return None


def _scalar(value: Any) -> float | None:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        number = float(value)
        if math.isfinite(number):
            return number
        return None
    if isinstance(value, dict) and "error" in value:
        return None
    return None


def evaluate_fixture(
    sidecar_path: Path | str,
    *,
    backend: str = "python",
    document_path: Path | str | None = None,
    xlsx_path: Path | str | None = None,
    check_edits: bool = True,
) -> EvaluationReport:
    """Score formula coverage, accuracy vs sidecar expected, invariants, edits."""
    sidecar_path = Path(sidecar_path)
    sidecar = _load_sidecar(sidecar_path)
    scenario = str(sidecar["scenario"])
    preset = str(sidecar["preset"])
    expected: dict[str, float] = {
        key: float(value) for key, value in sidecar.get("expected", {}).items()
    }

    document: dict[str, Any] | None = None
    if document_path is not None:
        document = json.loads(Path(document_path).read_text(encoding="utf-8"))
    else:
        # trial_balance_1k.json → trial_balance_1k.document.json
        candidate = sidecar_path.with_name(f"{sidecar_path.stem}.document.json")
        if candidate.exists():
            document = json.loads(candidate.read_text(encoding="utf-8"))

    if document is None and xlsx_path is None:
        xlsx_candidate = sidecar_path.with_name(str(sidecar.get("workbook", "")))
        if xlsx_candidate.exists():
            xlsx_path = xlsx_candidate

    failures: list[str] = []
    model = None
    if document is not None:
        model = _backend_model(document, backend)
    elif xlsx_path is not None:
        from workbook_forge.xlsx import import_xlsx

        try:
            imported = import_xlsx(Path(xlsx_path))
            # Re-open through the requested backend when possible.
            model = _backend_model(imported.to_dict(), backend)
        except Exception as exc:  # noqa: BLE001 — report honestly in the coverage table
            failures.append(f"import failed: {exc}")
            return EvaluationReport(
                scenario=scenario,
                preset=preset,
                backend=backend,
                formula_cells=len(expected),
                evaluated_ok=0,
                evaluated_failed=len(expected),
                percent_evaluated=0.0,
                accuracy_checked=0,
                accuracy_matched=0,
                percent_accuracy=0.0,
                invariants_checked=0,
                invariants_passed=0,
                edit_effects_checked=0,
                edit_effects_passed=0,
                failures=failures,
                available=False,
            )
    else:
        failures.append("no document.json or xlsx available")
        return EvaluationReport(
            scenario=scenario,
            preset=preset,
            backend=backend,
            formula_cells=len(expected),
            evaluated_ok=0,
            evaluated_failed=len(expected),
            percent_evaluated=0.0,
            accuracy_checked=0,
            accuracy_matched=0,
            percent_accuracy=0.0,
            invariants_checked=0,
            invariants_passed=0,
            edit_effects_checked=0,
            edit_effects_passed=0,
            failures=failures,
            available=False,
        )

    if model is None:
        return EvaluationReport(
            scenario=scenario,
            preset=preset,
            backend=backend,
            formula_cells=len(expected),
            evaluated_ok=0,
            evaluated_failed=0,
            percent_evaluated=0.0,
            accuracy_checked=0,
            accuracy_matched=0,
            percent_accuracy=0.0,
            invariants_checked=0,
            invariants_passed=0,
            edit_effects_checked=0,
            edit_effects_passed=0,
            failures=[f"backend {backend!r} unavailable"],
            available=False,
        )

    report = model.calculate()
    values = report.get("values") or {}
    diagnostics = report.get("diagnostics") or []
    evaluated_labels = set(report.get("evaluated_cells") or [])

    formula_cells = len(expected)
    evaluated_ok = 0
    evaluated_failed = 0
    for label in expected:
        if label in evaluated_labels and _scalar(values.get(label)) is not None:
            evaluated_ok += 1
        elif label in values and _scalar(values.get(label)) is not None:
            evaluated_ok += 1
        else:
            evaluated_failed += 1
            failures.append(f"not evaluated: {label}")

    for item in diagnostics:
        failures.append(
            f"diagnostic: {item.get('code', '')} {item.get('message', '')} "
            f"@ {item.get('sheet', '')}!{item.get('address', '')}"
        )

    accuracy_checked = 0
    accuracy_matched = 0
    for label, want in expected.items():
        got = _scalar(values.get(label))
        accuracy_checked += 1
        if got is None:
            failures.append(f"accuracy missing: {label}")
            continue
        if nearly_equal(got, float(want)):
            accuracy_matched += 1
        else:
            failures.append(f"accuracy {label}: got {got}, expected {want}")

    invariants = list(sidecar.get("invariants") or [])
    invariants_passed = 0
    for invariant in invariants:
        if _check_invariant(invariant, values, failures):
            invariants_passed += 1

    edit_checked = 0
    edit_passed = 0
    if check_edits:
        for effect in sidecar.get("edit_effects") or []:
            edit_checked += 1
            if _check_edit_effect(model, effect, failures):
                edit_passed += 1

    percent_evaluated = (
        100.0 * evaluated_ok / formula_cells if formula_cells else 100.0
    )
    percent_accuracy = (
        100.0 * accuracy_matched / accuracy_checked if accuracy_checked else 100.0
    )
    return EvaluationReport(
        scenario=scenario,
        preset=preset,
        backend=backend,
        formula_cells=formula_cells,
        evaluated_ok=evaluated_ok,
        evaluated_failed=evaluated_failed,
        percent_evaluated=percent_evaluated,
        accuracy_checked=accuracy_checked,
        accuracy_matched=accuracy_matched,
        percent_accuracy=percent_accuracy,
        invariants_checked=len(invariants),
        invariants_passed=invariants_passed,
        edit_effects_checked=edit_checked,
        edit_effects_passed=edit_passed,
        failures=failures,
        available=True,
    )


def _check_invariant(
    invariant: dict[str, Any], values: dict[str, Any], failures: list[str]
) -> bool:
    name = invariant.get("name", "invariant")
    tol = float(invariant.get("tolerance", 1e-6))
    if "cell" in invariant and "equals" in invariant:
        got = _scalar(values.get(invariant["cell"]))
        want = float(invariant["equals"])
        if got is None or not nearly_equal(got, want, tol=tol):
            failures.append(f"invariant {name}: {invariant['cell']}={got}, want {want}")
            return False
        return True
    if invariant.get("relation") == "eq" and "left" in invariant and "right" in invariant:
        left = _scalar(values.get(invariant["left"]))
        right = _scalar(values.get(invariant["right"]))
        if left is None or right is None or not nearly_equal(left, right, tol=tol):
            failures.append(f"invariant {name}: {left} != {right}")
            return False
        return True
    if "equals" in invariant and "left" in invariant and "right_add" in invariant:
        left = _scalar(values.get(invariant["left"]))
        right = _scalar(values.get(invariant["right_add"]))
        want = float(invariant["equals"])
        if left is None or right is None or not nearly_equal(left + right, want, tol=tol):
            failures.append(f"invariant {name}: {left}+{right} != {want}")
            return False
        return True
    if "equals" in invariant:
        # Literal expected already recorded in sidecar (e.g. taxable income).
        want = float(invariant["equals"])
        if "left" in invariant:
            left = _scalar(values.get(invariant["left"]))
            if left is None or not nearly_equal(left, want, tol=tol):
                failures.append(f"invariant {name}: {left} != {want}")
                return False
            return True
    failures.append(f"invariant {name}: unsupported shape {sorted(invariant)}")
    return False


def _check_edit_effect(model, effect: dict[str, Any], failures: list[str]) -> bool:
    from workbook_forge.toolkit import WorkbookModel

    edit = effect["edit"]
    # Detach so the baseline fixture model stays unchanged for later checks.
    fork = WorkbookModel(document=model.to_dict(), backend=model.backend)
    fork.apply(
        [
            {
                "sheet": edit["sheet"],
                "address": edit["address"],
                "value": edit["value"],
            }
        ]
    )
    values = fork.calculate().get("values") or {}
    ok = True
    for label, want in (effect.get("expected_changes") or {}).items():
        got = _scalar(values.get(label))
        if got is None or not nearly_equal(got, float(want)):
            failures.append(
                f"edit effect {edit['sheet']}!{edit['address']}: "
                f"{label} got {got}, expected {want}"
            )
            ok = False
    return ok
