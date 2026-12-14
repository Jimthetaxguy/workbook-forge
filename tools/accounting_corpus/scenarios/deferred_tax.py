"""Deferred tax rollforward (beginning + originating − reversing = ending)."""

from __future__ import annotations

import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import detail_rows


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # Items: label, begin, originate, reverse, end, tax ≈ 6 cells.
    rows = detail_rows(target_cells, 6, overhead=20)
    rng = random.Random(seed)
    rate = 0.21
    bundle = FixtureBundle(
        scenario="deferred_tax",
        preset=preset,
        seed=seed,
        sheet_names=["DTA"],
        cells={},
        inputs={},
        expected={},
        invariants=[],
        edit_effects=[],
        functions_used=[],
        description="Deferred tax asset/liability rollforward at a flat rate.",
    )
    sheet = "DTA"
    put_value(bundle, sheet, "A1", "Item")
    put_value(bundle, sheet, "B1", "Beginning")
    put_value(bundle, sheet, "C1", "Originating")
    put_value(bundle, sheet, "D1", "Reversing")
    put_value(bundle, sheet, "E1", "Ending")
    put_value(bundle, sheet, "F1", "TaxEffect")
    put_value(bundle, sheet, "H1", "TaxRate")
    put_value(bundle, sheet, "I1", rate)

    beginnings = []
    endings = []
    taxes = []
    for index in range(rows):
        row = index + 2
        beginning = round(rng.uniform(-50_000, 80_000), 2)
        originating = round(rng.uniform(0, 25_000), 2)
        reversing = round(rng.uniform(0, 20_000), 2)
        ending = beginning + originating - reversing
        tax = ending * rate
        beginnings.append(beginning)
        endings.append(ending)
        taxes.append(tax)
        put_value(bundle, sheet, f"A{row}", f"TempDiff-{index + 1}")
        put_value(bundle, sheet, f"B{row}", beginning)
        put_value(bundle, sheet, f"C{row}", originating)
        put_value(bundle, sheet, f"D{row}", reversing)
        put_formula(
            bundle, sheet, f"E{row}", f"=B{row}+C{row}-D{row}", ending
        )
        put_formula(bundle, sheet, f"F{row}", f"=E{row}*$I$1", tax)

    last = rows + 1
    put_value(bundle, sheet, f"A{last + 1}", "Total")
    put_formula(bundle, sheet, f"B{last + 1}", f"=SUM(B2:B{last})", sum(beginnings), "SUM")
    put_formula(
        bundle,
        sheet,
        f"E{last + 1}",
        f"=SUM(E2:E{last})",
        sum(endings),
        "SUM",
    )
    put_formula(
        bundle,
        sheet,
        f"F{last + 1}",
        f"=SUM(F2:F{last})",
        sum(taxes),
        "SUM",
    )
    # Rollforward identity on totals: End = Begin + Orig - Rev
    put_formula(
        bundle,
        sheet,
        f"C{last + 1}",
        f"=SUM(C2:C{last})",
        sum(float(bundle.inputs[f"DTA!C{i}"]) for i in range(2, last + 1)),
        "SUM",
    )
    put_formula(
        bundle,
        sheet,
        f"D{last + 1}",
        f"=SUM(D2:D{last})",
        sum(float(bundle.inputs[f"DTA!D{i}"]) for i in range(2, last + 1)),
        "SUM",
    )
    put_formula(
        bundle,
        sheet,
        f"G{last + 1}",
        f"=B{last + 1}+C{last + 1}-D{last + 1}",
        sum(endings),
    )
    put_formula(
        bundle,
        sheet,
        f"H{last + 1}",
        f'=IF(ABS(E{last + 1}-G{last + 1})<0.01,1,0)',
        1.0,
        "IF",
        "ABS",
    )

    bundle.invariants = [
        {
            "name": "rollforward_identity",
            "left": f"DTA!E{last + 1}",
            "right": f"DTA!G{last + 1}",
            "relation": "eq",
        },
        {"name": "rollforward_flag", "cell": f"DTA!H{last + 1}", "equals": 1},
    ]
    new_rate = 0.25
    bundle.edit_effects = [
        {
            "edit": {"sheet": sheet, "address": "I1", "value": new_rate},
            "expected_changes": {
                "DTA!F2": endings[0] * new_rate,
                f"DTA!F{last + 1}": sum(endings) * new_rate,
            },
        }
    ]
    return bundle
