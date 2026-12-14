"""Synthetic trial balance: debits equal credits."""

from __future__ import annotations

import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import detail_rows


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # Columns: account, debit, credit (+ header/totals) ≈ 3 cells/row.
    rows = detail_rows(target_cells, 3, overhead=12)
    rng = random.Random(seed)
    bundle = FixtureBundle(
        scenario="trial_balance",
        preset=preset,
        seed=seed,
        sheet_names=["TrialBalance"],
        cells={},
        inputs={},
        expected={},
        invariants=[],
        edit_effects=[],
        functions_used=[],
        description="Synthetic trial balance with balanced debit/credit totals.",
    )
    sheet = "TrialBalance"
    put_value(bundle, sheet, "A1", "Account")
    put_value(bundle, sheet, "B1", "Debit")
    put_value(bundle, sheet, "C1", "Credit")

    debits: list[float] = []
    credits: list[float] = []
    for index in range(rows):
        row = index + 2
        account = f"SYN-{1000 + index}"
        if index == rows - 1:
            # Final row plugs so totals match (independent of engine).
            debit_sum = sum(debits)
            credit_sum = sum(credits)
            if debit_sum >= credit_sum:
                debit, credit = 0.0, round(debit_sum - credit_sum, 2)
            else:
                debit, credit = round(credit_sum - debit_sum, 2), 0.0
        elif rng.random() < 0.55:
            debit = round(rng.uniform(50, 5000), 2)
            credit = 0.0
        else:
            debit = 0.0
            credit = round(rng.uniform(50, 5000), 2)
        debits.append(debit)
        credits.append(credit)
        put_value(bundle, sheet, f"A{row}", account)
        put_value(bundle, sheet, f"B{row}", debit)
        put_value(bundle, sheet, f"C{row}", credit)

    total_row = rows + 2
    last_data = rows + 1
    debit_total = round(sum(debits), 2)
    credit_total = round(sum(credits), 2)
    put_value(bundle, sheet, f"A{total_row}", "Total")
    put_formula(
        bundle, sheet, f"B{total_row}", f"=SUM(B2:B{last_data})", debit_total, "SUM"
    )
    put_formula(
        bundle, sheet, f"C{total_row}", f"=SUM(C2:C{last_data})", credit_total, "SUM"
    )
    put_formula(
        bundle,
        sheet,
        f"D{total_row}",
        f"=B{total_row}-C{total_row}",
        round(debit_total - credit_total, 2),
    )
    put_formula(
        bundle,
        sheet,
        f"E{total_row}",
        f'=IF(ABS(D{total_row})<0.005,1,0)',
        1.0,
        "IF",
        "ABS",
    )

    bundle.invariants = [
        {
            "name": "debits_equal_credits",
            "left": f"{sheet}!B{total_row}",
            "right": f"{sheet}!C{total_row}",
            "relation": "eq",
            "tolerance": 1e-6,
        },
        {
            "name": "balance_flag_true",
            "cell": f"{sheet}!E{total_row}",
            "equals": 1,
        },
    ]
    # Edit first debit: totals and difference move by the delta.
    first_debit = debits[0]
    new_debit = round(first_debit + 25.0, 2)
    new_debit_total = round(debit_total - first_debit + new_debit, 2)
    bundle.edit_effects = [
        {
            "edit": {"sheet": sheet, "address": "B2", "value": new_debit},
            "expected_changes": {
                f"{sheet}!B{total_row}": new_debit_total,
                f"{sheet}!D{total_row}": round(new_debit_total - credit_total, 2),
                f"{sheet}!E{total_row}": 0.0,
            },
        }
    ]
    return bundle
