"""Book-to-tax reconciliation with permanent and temporary differences."""

from __future__ import annotations

import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import detail_rows


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    rows = detail_rows(target_cells, 4, overhead=24)
    rng = random.Random(seed)
    bundle = FixtureBundle(
        scenario="book_to_tax",
        preset=preset,
        seed=seed,
        sheet_names=["BookTax"],
        cells={},
        inputs={},
        expected={},
        invariants=[],
        edit_effects=[],
        functions_used=[],
        description="Book income plus permanent/temporary differences to taxable income.",
    )
    sheet = "BookTax"
    put_value(bundle, sheet, "A1", "Item")
    put_value(bundle, sheet, "B1", "Kind")  # P or T
    put_value(bundle, sheet, "C1", "Amount")
    put_value(bundle, sheet, "D1", "Signed")

    book_income = round(rng.uniform(50_000, 250_000), 2)
    put_value(bundle, sheet, "A2", "BookIncome")
    put_value(bundle, sheet, "B2", "Base")
    put_value(bundle, sheet, "C2", book_income)
    put_formula(bundle, sheet, "D2", "=C2", book_income)

    permanent = []
    temporary = []
    for index in range(rows):
        row = index + 3
        kind = "P" if rng.random() < 0.4 else "T"
        # Positive = add-back, negative = deduction.
        amount = round(rng.uniform(-5000, 8000), 2)
        if kind == "P":
            permanent.append(amount)
            label = f"PermDiff-{index + 1}"
        else:
            temporary.append(amount)
            label = f"TempDiff-{index + 1}"
        put_value(bundle, sheet, f"A{row}", label)
        put_value(bundle, sheet, f"B{row}", kind)
        put_value(bundle, sheet, f"C{row}", amount)
        put_formula(bundle, sheet, f"D{row}", f"=C{row}", amount)

    last = rows + 2
    sum_p = round(sum(permanent), 2)
    sum_t = round(sum(temporary), 2)
    taxable = round(book_income + sum_p + sum_t, 2)
    put_value(bundle, sheet, "F1", "PermanentTotal")
    put_formula(
        bundle,
        sheet,
        "G1",
        f'=SUMIF(B3:B{last},"P",C3:C{last})',
        sum_p,
        "SUMIF",
    )
    put_value(bundle, sheet, "F2", "TemporaryTotal")
    put_formula(
        bundle,
        sheet,
        "G2",
        f'=SUMIF(B3:B{last},"T",C3:C{last})',
        sum_t,
        "SUMIF",
    )
    put_value(bundle, sheet, "F3", "TaxableIncome")
    put_formula(bundle, sheet, "G3", "=C2+G1+G2", taxable, "SUM")
    # COUNTIF kind checks
    put_formula(
        bundle,
        sheet,
        "G4",
        f'=COUNTIF(B3:B{last},"P")',
        float(len(permanent)),
        "COUNTIF",
    )
    put_formula(
        bundle,
        sheet,
        "G5",
        f'=COUNTIF(B3:B{last},"T")',
        float(len(temporary)),
        "COUNTIF",
    )

    bundle.invariants = [
        {
            "name": "taxable_equals_book_plus_diffs",
            "left": "BookTax!G3",
            "right_expr": "book + permanent + temporary",
            "equals": taxable,
        },
        {
            "name": "diff_kinds_partition_rows",
            "left": "BookTax!G4",
            "right_add": "BookTax!G5",
            "equals": float(rows),
        },
    ]
    new_book = round(book_income + 1000.0, 2)
    bundle.edit_effects = [
        {
            "edit": {"sheet": sheet, "address": "C2", "value": new_book},
            "expected_changes": {
                "BookTax!D2": new_book,
                "BookTax!G3": round(new_book + sum_p + sum_t, 2),
            },
        }
    ]
    return bundle
