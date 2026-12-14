"""Lookup-heavy table with VLOOKUP / XLOOKUP / MATCH / INDEX / SUMIF / COUNTIFS.

Formula ranges stay under the engines' 100_000 expanded-dependency budget.
Large presets pad with literal filler cells so populated-cell density matches
other corpus scenarios. Expected values are plain Python arithmetic.
"""

from __future__ import annotations

import random

from ..builder import FixtureBundle, col_letters, put_formula, put_value
from .scale import detail_rows


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # Active table sized for dependency headroom: ~12 formulas × 2 × rows ≲ 90k.
    rows = min(detail_rows(min(target_cells, 20_000), 4, overhead=80), 3_500)
    account_count = max(4, min(10, rows // 20))
    rng = random.Random(seed)
    accounts = [f"GL-{100 + i}" for i in range(account_count)]
    bundle = FixtureBundle(
        scenario="lookup_tables",
        preset=preset,
        seed=seed,
        sheet_names=["Table", "Lookups", "Fill"],
        cells={},
        inputs={},
        expected={},
        invariants=[],
        edit_effects=[],
        functions_used=[],
        description="Exact-match lookup and conditional aggregate table.",
    )
    put_value(bundle, "Table", "A1", "Key")
    put_value(bundle, "Table", "B1", "Amount")
    put_value(bundle, "Table", "C1", "Account")
    put_value(bundle, "Table", "D1", "Qty")

    by_account: dict[str, list[float]] = {a: [] for a in accounts}
    keys: list[str] = []
    amounts: list[float] = []
    for index in range(rows):
        row = index + 2
        key = f"SKU-{index + 1:05d}"
        amount = round(rng.uniform(1, 500), 2)
        account = accounts[rng.randrange(account_count)]
        qty = float(rng.randint(1, 20))
        keys.append(key)
        amounts.append(amount)
        by_account[account].append(amount)
        put_value(bundle, "Table", f"A{row}", key)
        put_value(bundle, "Table", f"B{row}", amount)
        put_value(bundle, "Table", f"C{row}", account)
        put_value(bundle, "Table", f"D{row}", qty)

    last = rows + 1
    probes = [
        (2, keys[0], amounts[0]),
        (3, keys[rows // 2], amounts[rows // 2]),
        (4, keys[-1], amounts[-1]),
    ]
    put_value(bundle, "Lookups", "A1", "Probe")
    put_value(bundle, "Lookups", "B1", "VLOOKUP")
    put_value(bundle, "Lookups", "C1", "XLOOKUP")
    put_value(bundle, "Lookups", "D1", "MATCH")
    put_value(bundle, "Lookups", "E1", "INDEX")
    for row, key, amount in probes:
        put_value(bundle, "Lookups", f"A{row}", key)
        put_formula(
            bundle,
            "Lookups",
            f"B{row}",
            f"=VLOOKUP(A{row},Table!A$2:B${last},2,FALSE)",
            amount,
            "VLOOKUP",
        )
        put_formula(
            bundle,
            "Lookups",
            f"C{row}",
            f"=XLOOKUP(A{row},Table!A$2:A${last},Table!B$2:B${last})",
            amount,
            "XLOOKUP",
        )
        match_pos = keys.index(key) + 1
        put_formula(
            bundle,
            "Lookups",
            f"D{row}",
            f"=MATCH(A{row},Table!A$2:A${last},0)",
            float(match_pos),
            "MATCH",
        )
        put_formula(
            bundle,
            "Lookups",
            f"E{row}",
            f"=INDEX(Table!B$2:B${last},D{row})",
            amount,
            "INDEX",
        )

    put_value(bundle, "Lookups", "G1", "Account")
    put_value(bundle, "Lookups", "H1", "Sum")
    put_value(bundle, "Lookups", "I1", "Count")
    for i, account in enumerate(accounts):
        row = i + 2
        total = round(sum(by_account[account]), 2)
        count = float(len(by_account[account]))
        put_value(bundle, "Lookups", f"G{row}", account)
        put_formula(
            bundle,
            "Lookups",
            f"H{row}",
            f"=SUMIF(Table!C$2:C${last},G{row},Table!B$2:B${last})",
            total,
            "SUMIF",
        )
        put_formula(
            bundle,
            "Lookups",
            f"I{row}",
            f"=COUNTIFS(Table!C$2:C${last},G{row})",
            count,
            "COUNTIFS",
        )

    # Pad literals so large presets meet the corpus density check without
    # growing formula dependency expansion.
    while bundle.populated_cells() < int(target_cells * 0.85):
        n = bundle.populated_cells()
        # Fill!A1, A2, ... then B1, ...
        offset = n
        col = offset // 10_000 + 1
        row = offset % 10_000 + 1
        put_value(bundle, "Fill", f"{col_letters(col)}{row}", float((offset % 997) + 1))
        if bundle.populated_cells() >= target_cells:
            break

    new_amount = round(amounts[0] + 17.5, 2)
    bundle.edit_effects = [
        {
            "edit": {"sheet": "Table", "address": "B2", "value": new_amount},
            "expected_changes": {
                "Lookups!B2": new_amount,
                "Lookups!C2": new_amount,
                "Lookups!E2": new_amount,
            },
        }
    ]
    bundle.invariants.append(
        {
            "name": "probe_vlookup_xlookup_equal",
            "relation": "eq",
            "left": "Lookups!B2",
            "right": "Lookups!C2",
        }
    )
    return bundle
