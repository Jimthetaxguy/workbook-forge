"""Financial forecast with explicit growth and assumption sensitivity."""

from __future__ import annotations

import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import detail_rows


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # Periods: label, base_factor, revenue, cost, profit, sens_rev ≈ 6 cells.
    periods = detail_rows(target_cells, 7, overhead=40)
    periods = max(3, periods)
    rng = random.Random(seed)
    bundle = FixtureBundle(
        scenario="forecast",
        preset=preset,
        seed=seed,
        sheet_names=["Forecast"],
        cells={},
        inputs={},
        expected={},
        invariants=[],
        edit_effects=[],
        functions_used=[],
        description="Multi-period forecast with growth chain and sensitivity case.",
        notes=[
            "FORECAST, TREND, GROWTH, and LINEST are unsupported; growth uses "
            "POWER and prior-period links. CORREL/COVAR unsupported for joint "
            "driver shocks — sensitivity varies one assumption."
        ],
    )
    sheet = "Forecast"
    base_rev = round(rng.uniform(100_000, 400_000), 2)
    growth = round(rng.uniform(0.02, 0.12), 4)
    margin = round(rng.uniform(0.25, 0.45), 4)
    shock = round(rng.uniform(0.05, 0.15), 4)

    put_value(bundle, sheet, "A1", "BaseRevenue")
    put_value(bundle, sheet, "B1", base_rev)
    put_value(bundle, sheet, "A2", "GrowthRate")
    put_value(bundle, sheet, "B2", growth)
    put_value(bundle, sheet, "A3", "ContributionMargin")
    put_value(bundle, sheet, "B3", margin)
    put_value(bundle, sheet, "A4", "UpsideShock")
    put_value(bundle, sheet, "B4", shock)

    put_value(bundle, sheet, "A6", "Period")
    put_value(bundle, sheet, "B6", "GrowthFactor")
    put_value(bundle, sheet, "C6", "Revenue")
    put_value(bundle, sheet, "D6", "Cost")
    put_value(bundle, sheet, "E6", "Profit")
    put_value(bundle, sheet, "F6", "SensRevenue")
    put_value(bundle, sheet, "G6", "SensProfit")

    revenues = []
    profits = []
    sens_revs = []
    for index in range(periods):
        row = index + 7
        period = index + 1
        factor = (1.0 + growth) ** index
        revenue = base_rev * factor
        cost = revenue * (1.0 - margin)
        profit = revenue - cost
        sens_rev = revenue * (1.0 + shock)
        sens_profit = sens_rev * margin
        revenues.append(revenue)
        profits.append(profit)
        sens_revs.append(sens_rev)
        put_value(bundle, sheet, f"A{row}", period)
        put_formula(
            bundle,
            sheet,
            f"B{row}",
            f"=POWER(1+$B$2,A{row}-1)",
            factor,
            "POWER",
        )
        put_formula(bundle, sheet, f"C{row}", f"=$B$1*B{row}", revenue)
        put_formula(bundle, sheet, f"D{row}", f"=C{row}*(1-$B$3)", cost)
        put_formula(bundle, sheet, f"E{row}", f"=C{row}-D{row}", profit)
        put_formula(bundle, sheet, f"F{row}", f"=C{row}*(1+$B$4)", sens_rev)
        put_formula(bundle, sheet, f"G{row}", f"=F{row}*$B$3", sens_profit)

    last = periods + 6
    put_value(bundle, sheet, f"A{last + 1}", "Total")
    put_formula(
        bundle, sheet, f"C{last + 1}", f"=SUM(C7:C{last})", sum(revenues), "SUM"
    )
    put_formula(
        bundle, sheet, f"E{last + 1}", f"=SUM(E7:E{last})", sum(profits), "SUM"
    )
    put_formula(
        bundle, sheet, f"F{last + 1}", f"=SUM(F7:F{last})", sum(sens_revs), "SUM"
    )
    # Sensitivity revenue exceeds base when shock > 0.
    put_formula(
        bundle,
        sheet,
        f"H{last + 1}",
        f'=IF(F{last + 1}>C{last + 1},1,0)',
        1.0 if shock > 0 else 0.0,
        "IF",
    )
    # Dispersion of period profits (supported STDEV.P).
    mean_p = sum(profits) / len(profits)
    var_p = sum((p - mean_p) ** 2 for p in profits) / len(profits)
    stdev_p = var_p**0.5
    put_formula(
        bundle,
        sheet,
        f"I{last + 1}",
        f"=STDEV.P(E7:E{last})",
        stdev_p,
        "STDEV.P",
    )

    bundle.invariants = [
        {
            "name": "upside_exceeds_base",
            "cell": f"Forecast!H{last + 1}",
            "equals": 1,
        }
    ]
    new_growth = round(growth + 0.01, 4)
    new_factor0 = 1.0
    new_factor1 = (1.0 + new_growth) ** 1
    bundle.edit_effects = [
        {
            "edit": {"sheet": sheet, "address": "B2", "value": new_growth},
            "expected_changes": {
                "Forecast!B7": new_factor0,
                "Forecast!B8": new_factor1,
                "Forecast!C7": base_rev * new_factor0,
                "Forecast!C8": base_rev * new_factor1,
            },
        }
    ]
    return bundle
