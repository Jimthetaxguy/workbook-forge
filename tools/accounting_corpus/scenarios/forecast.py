"""Financial forecast with explicit growth and assumption sensitivity."""

from __future__ import annotations

import math
import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import period_streams


def _safe_growth(rng: random.Random, periods: int) -> float:
    """Pick a growth rate whose POWER chain stays finite for ``periods`` steps."""
    # Keep final factor under 1e100 so expected values and POWER stay float64-safe.
    if periods <= 1:
        return round(rng.uniform(0.02, 0.12), 4)
    max_factor = 1e100
    max_growth = max_factor ** (1.0 / (periods - 1)) - 1.0
    hi = min(0.12, max(0.02, 0.5 * max_growth))
    lo = min(0.02, hi)
    return round(rng.uniform(lo, hi), 4)


def _factor_chain(growth: float, periods: int) -> list[float]:
    """Growth factors  (1+g)^0 .. (1+g)^(periods-1) via iteration (no ** overflow)."""
    factors = []
    factor = 1.0
    for _ in range(periods):
        factors.append(factor)
        factor *= 1.0 + growth
    return factors


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # Period cells ≈ 7; large presets use parallel product-line streams ≤ 600 periods.
    stream_lengths = period_streams(
        target_cells, 7, overhead_per_stream=28, max_periods=600
    )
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
            "TREND, GROWTH, and LINEST remain unused here; growth uses "
            "POWER and prior-period links (FORECAST.LINEAR is available but "
            "not required for this corpus). Sensitivity varies one assumption. "
            "Large presets add parallel streams (≤600 periods) with growth "
            "capped for float64."
        ],
    )
    sheet = "Forecast"
    margin = round(rng.uniform(0.25, 0.45), 4)
    shock = round(rng.uniform(0.05, 0.15), 4)
    put_value(bundle, sheet, "A1", "ContributionMargin")
    put_value(bundle, sheet, "B1", margin)
    put_value(bundle, sheet, "A2", "UpsideShock")
    put_value(bundle, sheet, "B2", shock)

    cursor = 4
    first_growth = 0.0
    first_base = 0.0
    first_growth_addr = ""
    first_upside_flag = ""
    first_b_first = ""
    first_b_second = ""
    first_c_first = ""
    first_c_second = ""

    for stream_index, periods in enumerate(stream_lengths):
        periods = max(3, periods)
        base_rev = round(rng.uniform(100_000, 400_000), 2)
        growth = _safe_growth(rng, periods)
        header = cursor
        put_value(bundle, sheet, f"A{header}", f"Line{stream_index + 1}Base")
        put_value(bundle, sheet, f"B{header}", base_rev)
        put_value(bundle, sheet, f"A{header + 1}", "GrowthRate")
        put_value(bundle, sheet, f"B{header + 1}", growth)
        put_value(bundle, sheet, f"A{header + 2}", "Period")
        put_value(bundle, sheet, f"B{header + 2}", "GrowthFactor")
        put_value(bundle, sheet, f"C{header + 2}", "Revenue")
        put_value(bundle, sheet, f"D{header + 2}", "Cost")
        put_value(bundle, sheet, f"E{header + 2}", "Profit")
        put_value(bundle, sheet, f"F{header + 2}", "SensRevenue")
        put_value(bundle, sheet, f"G{header + 2}", "SensProfit")

        first_data = header + 3
        factors = _factor_chain(growth, periods)
        revenues = []
        profits = []
        sens_revs = []
        for index in range(periods):
            row = first_data + index
            period = index + 1
            factor = factors[index]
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
                f"=POWER(1+$B${header + 1},A{row}-1)",
                factor,
                "POWER",
            )
            put_formula(
                bundle, sheet, f"C{row}", f"=$B${header}*B{row}", revenue
            )
            put_formula(
                bundle, sheet, f"D{row}", f"=C{row}*(1-$B$1)", cost
            )
            put_formula(bundle, sheet, f"E{row}", f"=C{row}-D{row}", profit)
            put_formula(
                bundle, sheet, f"F{row}", f"=C{row}*(1+$B$2)", sens_rev
            )
            put_formula(bundle, sheet, f"G{row}", f"=F{row}*$B$1", sens_profit)

        last = first_data + periods - 1
        totals = last + 1
        put_value(bundle, sheet, f"A{totals}", "Total")
        put_formula(
            bundle,
            sheet,
            f"C{totals}",
            f"=SUM(C{first_data}:C{last})",
            sum(revenues),
            "SUM",
        )
        put_formula(
            bundle,
            sheet,
            f"E{totals}",
            f"=SUM(E{first_data}:E{last})",
            sum(profits),
            "SUM",
        )
        put_formula(
            bundle,
            sheet,
            f"F{totals}",
            f"=SUM(F{first_data}:F{last})",
            sum(sens_revs),
            "SUM",
        )
        put_formula(
            bundle,
            sheet,
            f"H{totals}",
            f'=IF(F{totals}>C{totals},1,0)',
            1.0 if shock > 0 else 0.0,
            "IF",
        )
        mean_p = sum(profits) / len(profits)
        var_p = sum((p - mean_p) ** 2 for p in profits) / len(profits)
        stdev_p = math.sqrt(var_p)
        put_formula(
            bundle,
            sheet,
            f"I{totals}",
            f"=STDEV.P(E{first_data}:E{last})",
            stdev_p,
            "STDEV.P",
        )
        if stream_index == 0:
            first_growth = growth
            first_base = base_rev
            first_growth_addr = f"B{header + 1}"
            first_upside_flag = f"{sheet}!H{totals}"
            first_b_first = f"{sheet}!B{first_data}"
            first_b_second = f"{sheet}!B{first_data + 1}"
            first_c_first = f"{sheet}!C{first_data}"
            first_c_second = f"{sheet}!C{first_data + 1}"
        cursor = totals + 2

    bundle.invariants = [
        {"name": "upside_exceeds_base", "cell": first_upside_flag, "equals": 1}
    ]
    new_growth = round(min(first_growth + 0.01, first_growth * 1.5 + 0.01), 4)
    # Keep edit effect inside the safe band for at least 2 periods.
    new_factor0 = 1.0
    new_factor1 = 1.0 + new_growth
    bundle.edit_effects = [
        {
            "edit": {"sheet": sheet, "address": first_growth_addr, "value": new_growth},
            "expected_changes": {
                first_b_first: new_factor0,
                first_b_second: new_factor1,
                first_c_first: first_base * new_factor0,
                first_c_second: first_base * new_factor1,
            },
        }
    ]
    return bundle
