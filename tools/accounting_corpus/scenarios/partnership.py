"""Partnership profit allocations that sum to 100%."""

from __future__ import annotations

import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import detail_rows


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # Partner rows: name, interest, special, total_share, dollars ≈ 5 cells.
    partners = detail_rows(target_cells, 5, overhead=20)
    partners = max(2, partners)
    rng = random.Random(seed)
    bundle = FixtureBundle(
        scenario="partnership",
        preset=preset,
        seed=seed,
        sheet_names=["Partners"],
        cells={},
        inputs={},
        expected={},
        invariants=[],
        edit_effects=[],
        functions_used=[],
        description="Partnership ownership interests and profit allocations.",
        notes=[
            "Special allocations are scaled so every TotalShare stays non-negative "
            "while specials still sum to zero and interests sum to one."
        ],
    )
    sheet = "Partners"
    profit = round(rng.uniform(100_000, 2_000_000), 2)
    put_value(bundle, sheet, "A1", "Partner")
    put_value(bundle, sheet, "B1", "Interest")
    put_value(bundle, sheet, "C1", "Special")
    put_value(bundle, sheet, "D1", "TotalShare")
    put_value(bundle, sheet, "E1", "Allocation")
    put_value(bundle, sheet, "G1", "Profit")
    put_value(bundle, sheet, "H1", profit)

    # Positive weights → interests sum to 1.0.
    weights = [rng.uniform(0.05, 1.0) for _ in range(partners)]
    weight_sum = sum(weights)
    interests = [w / weight_sum for w in weights]
    interests[-1] = 1.0 - sum(interests[:-1])

    # Specials sum to 0 and never drive TotalShare negative.
    floor = min(interests)
    mag = min(0.02, max(0.0, 0.4 * floor))
    raw = [rng.gauss(0.0, 1.0) for _ in range(partners)]
    mean = sum(raw) / partners
    centered = [value - mean for value in raw]
    peak = max((abs(value) for value in centered), default=1.0) or 1.0
    specials = [mag * value / peak for value in centered]
    # Exact sum-to-zero plug on the last special after rounding.
    specials = [round(value, 6) for value in specials[:-1]]
    specials.append(round(-sum(specials), 6))
    # Final guard: if float noise made a share negative, zero that special.
    for index in range(partners):
        if interests[index] + specials[index] < 0:
            specials[index] = -interests[index]
    specials[-1] = round(-sum(specials[:-1]), 6)
    if interests[-1] + specials[-1] < 0:
        # Degenerate: clear all specials rather than emit negative ownership.
        specials = [0.0] * partners

    shares = []
    allocations = []
    for index in range(partners):
        row = index + 2
        interest = interests[index]
        special = specials[index]
        share = interest + special
        assert share >= -1e-12, "partnership TotalShare must be non-negative"
        share = max(0.0, share)
        dollars = profit * share
        shares.append(share)
        allocations.append(dollars)
        put_value(bundle, sheet, f"A{row}", f"Partner-{index + 1}")
        put_value(bundle, sheet, f"B{row}", interest)
        put_value(bundle, sheet, f"C{row}", special)
        put_formula(bundle, sheet, f"D{row}", f"=B{row}+C{row}", share)
        put_formula(bundle, sheet, f"E{row}", f"=$H$1*D{row}", dollars)

    last = partners + 1
    put_value(bundle, sheet, f"A{last + 1}", "Total")
    put_formula(bundle, sheet, f"B{last + 1}", f"=SUM(B2:B{last})", 1.0, "SUM")
    put_formula(bundle, sheet, f"C{last + 1}", f"=SUM(C2:C{last})", 0.0, "SUM")
    put_formula(bundle, sheet, f"D{last + 1}", f"=SUM(D2:D{last})", sum(shares), "SUM")
    put_formula(
        bundle, sheet, f"E{last + 1}", f"=SUM(E2:E{last})", sum(allocations), "SUM"
    )
    put_formula(
        bundle,
        sheet,
        f"F{last + 1}",
        f'=IF(AND(ABS(B{last + 1}-1)<1E-9,MIN(D2:D{last})>=0),1,0)',
        1.0,
        "IF",
        "AND",
        "ABS",
        "MIN",
    )

    bundle.invariants = [
        {"name": "interests_sum_to_one", "cell": f"Partners!B{last + 1}", "equals": 1.0},
        {"name": "specials_sum_to_zero", "cell": f"Partners!C{last + 1}", "equals": 0.0},
        {
            "name": "shares_sum_to_one",
            "cell": f"Partners!D{last + 1}",
            "equals": float(sum(shares)),
        },
        {
            "name": "allocations_sum_to_profit",
            "left": f"Partners!E{last + 1}",
            "right": "Partners!H1",
            "relation": "eq",
        },
        {"name": "shares_non_negative", "cell": f"Partners!F{last + 1}", "equals": 1},
    ]
    new_profit = round(profit + 10_000.0, 2)
    bundle.edit_effects = [
        {
            "edit": {"sheet": sheet, "address": "H1", "value": new_profit},
            "expected_changes": {
                "Partners!E2": new_profit * shares[0],
                f"Partners!E{last + 1}": new_profit * sum(shares),
            },
        }
    ]
    return bundle
