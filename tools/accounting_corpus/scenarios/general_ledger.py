"""Synthetic general ledger detail with per-account SUMIF totals."""

from __future__ import annotations

import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import detail_rows


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # Detail: date, account, memo, debit, credit ≈ 5 cells/row + summary block.
    rows = detail_rows(target_cells, 5, overhead=120)
    account_count = max(3, min(25, rows // 8))
    rng = random.Random(seed)
    accounts = [f"GL-{2000 + i}" for i in range(account_count)]
    bundle = FixtureBundle(
        scenario="general_ledger",
        preset=preset,
        seed=seed,
        sheet_names=["GL", "Summary"],
        cells={},
        inputs={},
        expected={},
        invariants=[],
        edit_effects=[],
        functions_used=[],
        description="General ledger journal lines with SUMIF account summaries.",
    )
    put_value(bundle, "GL", "A1", "Line")
    put_value(bundle, "GL", "B1", "Account")
    put_value(bundle, "GL", "C1", "Memo")
    put_value(bundle, "GL", "D1", "Debit")
    put_value(bundle, "GL", "E1", "Credit")

    by_account: dict[str, list[tuple[float, float]]] = {a: [] for a in accounts}
    for index in range(rows):
        row = index + 2
        account = accounts[rng.randrange(account_count)]
        if rng.random() < 0.5:
            debit, credit = round(rng.uniform(10, 2000), 2), 0.0
        else:
            debit, credit = 0.0, round(rng.uniform(10, 2000), 2)
        by_account[account].append((debit, credit))
        put_value(bundle, "GL", f"A{row}", index + 1)
        put_value(bundle, "GL", f"B{row}", account)
        put_value(bundle, "GL", f"C{row}", f"Synthetic entry {index + 1}")
        put_value(bundle, "GL", f"D{row}", debit)
        put_value(bundle, "GL", f"E{row}", credit)

    last = rows + 1
    put_value(bundle, "Summary", "A1", "Account")
    put_value(bundle, "Summary", "B1", "Debits")
    put_value(bundle, "Summary", "C1", "Credits")
    put_value(bundle, "Summary", "D1", "Net")

    debit_totals = []
    credit_totals = []
    for i, account in enumerate(accounts):
        row = i + 2
        d_sum = round(sum(item[0] for item in by_account[account]), 2)
        c_sum = round(sum(item[1] for item in by_account[account]), 2)
        debit_totals.append(d_sum)
        credit_totals.append(c_sum)
        put_value(bundle, "Summary", f"A{row}", account)
        put_formula(
            bundle,
            "Summary",
            f"B{row}",
            f'=SUMIF(GL!B2:B{last},A{row},GL!D2:D{last})',
            d_sum,
            "SUMIF",
        )
        put_formula(
            bundle,
            "Summary",
            f"C{row}",
            f'=SUMIF(GL!B2:B{last},A{row},GL!E2:E{last})',
            c_sum,
            "SUMIF",
        )
        put_formula(
            bundle,
            "Summary",
            f"D{row}",
            f"=B{row}-C{row}",
            round(d_sum - c_sum, 2),
        )

    total_row = account_count + 2
    put_value(bundle, "Summary", f"A{total_row}", "All")
    put_formula(
        bundle,
        "Summary",
        f"B{total_row}",
        f"=SUM(B2:B{account_count + 1})",
        round(sum(debit_totals), 2),
        "SUM",
    )
    put_formula(
        bundle,
        "Summary",
        f"C{total_row}",
        f"=SUM(C2:C{account_count + 1})",
        round(sum(credit_totals), 2),
        "SUM",
    )
    put_formula(
        bundle,
        "Summary",
        f"D{total_row}",
        f"=B{total_row}-C{total_row}",
        round(sum(debit_totals) - sum(credit_totals), 2),
    )
    put_formula(
        bundle,
        "GL",
        f"D{last + 1}",
        f"=SUM(D2:D{last})",
        round(sum(debit_totals), 2),
        "SUM",
    )
    put_formula(
        bundle,
        "GL",
        f"E{last + 1}",
        f"=SUM(E2:E{last})",
        round(sum(credit_totals), 2),
        "SUM",
    )

    bundle.invariants = [
        {
            "name": "summary_debits_match_gl",
            "left": f"Summary!B{total_row}",
            "right": f"GL!D{last + 1}",
            "relation": "eq",
        },
        {
            "name": "summary_credits_match_gl",
            "left": f"Summary!C{total_row}",
            "right": f"GL!E{last + 1}",
            "relation": "eq",
        },
    ]
    # Nudge first line debit.
    first_account = bundle.inputs["GL!B2"]
    first_debit = float(bundle.inputs["GL!D2"])
    new_debit = round(first_debit + 10.0, 2)
    acct_index = accounts.index(str(first_account))
    summary_row = acct_index + 2
    old_acct_debit = debit_totals[acct_index]
    new_acct_debit = round(old_acct_debit - first_debit + new_debit, 2)
    new_all_debit = round(sum(debit_totals) - first_debit + new_debit, 2)
    bundle.edit_effects = [
        {
            "edit": {"sheet": "GL", "address": "D2", "value": new_debit},
            "expected_changes": {
                f"Summary!B{summary_row}": new_acct_debit,
                f"Summary!B{total_row}": new_all_debit,
                f"GL!D{last + 1}": new_all_debit,
            },
        }
    ]
    return bundle
