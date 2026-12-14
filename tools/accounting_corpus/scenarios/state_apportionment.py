"""State apportionment factors (property, payroll, sales)."""

from __future__ import annotations

import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import detail_rows


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # States: name + 3 everywhere + 3 in-state + 3 factors + apportioned ≈ 11 cells.
    states = detail_rows(target_cells, 12, overhead=40)
    states = max(2, states)
    rng = random.Random(seed)
    bundle = FixtureBundle(
        scenario="state_apportionment",
        preset=preset,
        seed=seed,
        sheet_names=["Apportion"],
        cells={},
        inputs={},
        expected={},
        invariants=[],
        edit_effects=[],
        functions_used=[],
        description="Three-factor state apportionment with AVERAGE factors.",
        notes=[
            "MMULT for factor matrices is unsupported; factors use column arithmetic "
            "and AVERAGE."
        ],
    )
    sheet = "Apportion"
    headers = [
        "State",
        "PropAll",
        "PayAll",
        "SalesAll",
        "PropIn",
        "PayIn",
        "SalesIn",
        "PropF",
        "PayF",
        "SalesF",
        "AvgF",
        "Apportioned",
    ]
    from ..builder import col_letters

    for col, header in enumerate(headers, 1):
        put_value(bundle, sheet, f"{col_letters(col)}1", header)

    taxable = round(rng.uniform(500_000, 5_000_000), 2)
    put_value(bundle, sheet, "N1", "TaxableIncome")
    put_value(bundle, sheet, "O1", taxable)

    # Shared everywhere bases.
    prop_all = round(rng.uniform(1_000_000, 9_000_000), 2)
    pay_all = round(rng.uniform(800_000, 4_000_000), 2)
    sales_all = round(rng.uniform(2_000_000, 12_000_000), 2)

    avg_factors = []
    apportioned = []
    for index in range(states):
        row = index + 2
        # In-state slices that cannot exceed everywhere.
        prop_in = round(prop_all * rng.uniform(0.01, 0.4), 2)
        pay_in = round(pay_all * rng.uniform(0.01, 0.4), 2)
        sales_in = round(sales_all * rng.uniform(0.01, 0.4), 2)
        pf = prop_in / prop_all
        yf = pay_in / pay_all
        sf = sales_in / sales_all
        avg = (pf + yf + sf) / 3.0
        dollars = taxable * avg
        avg_factors.append(avg)
        apportioned.append(dollars)
        put_value(bundle, sheet, f"A{row}", f"ST-{index + 1:02d}")
        put_value(bundle, sheet, f"B{row}", prop_all)
        put_value(bundle, sheet, f"C{row}", pay_all)
        put_value(bundle, sheet, f"D{row}", sales_all)
        put_value(bundle, sheet, f"E{row}", prop_in)
        put_value(bundle, sheet, f"F{row}", pay_in)
        put_value(bundle, sheet, f"G{row}", sales_in)
        put_formula(bundle, sheet, f"H{row}", f"=E{row}/B{row}", pf)
        put_formula(bundle, sheet, f"I{row}", f"=F{row}/C{row}", yf)
        put_formula(bundle, sheet, f"J{row}", f"=G{row}/D{row}", sf)
        put_formula(
            bundle, sheet, f"K{row}", f"=AVERAGE(H{row}:J{row})", avg, "AVERAGE"
        )
        put_formula(bundle, sheet, f"L{row}", f"=$O$1*K{row}", dollars)

    last = states + 1
    put_value(bundle, sheet, f"A{last + 1}", "Total")
    put_formula(
        bundle, sheet, f"K{last + 1}", f"=SUM(K2:K{last})", sum(avg_factors), "SUM"
    )
    put_formula(
        bundle, sheet, f"L{last + 1}", f"=SUM(L2:L{last})", sum(apportioned), "SUM"
    )
    # Factors are positive and each <= 1.
    put_formula(
        bundle,
        sheet,
        f"M{last + 1}",
        f'=IF(AND(MIN(K2:K{last})>=0,MAX(K2:K{last})<=1),1,0)',
        1.0,
        "IF",
        "AND",
        "MIN",
        "MAX",
    )

    bundle.invariants = [
        {
            "name": "factors_in_unit_interval",
            "cell": f"Apportion!M{last + 1}",
            "equals": 1,
        }
    ]
    new_taxable = round(taxable * 1.1, 2)
    bundle.edit_effects = [
        {
            "edit": {"sheet": sheet, "address": "O1", "value": new_taxable},
            "expected_changes": {
                "Apportion!L2": new_taxable * avg_factors[0],
                f"Apportion!L{last + 1}": new_taxable * sum(avg_factors),
            },
        }
    ]
    return bundle
