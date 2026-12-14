"""Cash-flow model with operating/investing/financing and NPV."""

from __future__ import annotations

import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import detail_rows


def _npv(rate: float, cashflows: list[float]) -> float:
    """Excel-like NPV: sum CF_i / (1+rate)^i for i=1..n (no CF0 in the sum)."""
    total = 0.0
    for index, cash in enumerate(cashflows, start=1):
        total += cash / ((1.0 + rate) ** index)
    return total


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # Periods: op, inv, fin, net, ending ≈ 5 formula/value cells + labels.
    periods = detail_rows(target_cells, 6, overhead=30)
    periods = max(3, periods)
    rng = random.Random(seed)
    bundle = FixtureBundle(
        scenario="cash_flow",
        preset=preset,
        seed=seed,
        sheet_names=["CashFlow"],
        cells={},
        inputs={},
        expected={},
        invariants=[],
        edit_effects=[],
        functions_used=[],
        description="Periodic cash-flow statement with ending cash rollforward and NPV.",
    )
    sheet = "CashFlow"
    opening = round(rng.uniform(20_000, 100_000), 2)
    discount = round(rng.uniform(0.05, 0.12), 4)
    put_value(bundle, sheet, "A1", "OpeningCash")
    put_value(bundle, sheet, "B1", opening)
    put_value(bundle, sheet, "A2", "DiscountRate")
    put_value(bundle, sheet, "B2", discount)

    put_value(bundle, sheet, "A4", "Period")
    put_value(bundle, sheet, "B4", "Operating")
    put_value(bundle, sheet, "C4", "Investing")
    put_value(bundle, sheet, "D4", "Financing")
    put_value(bundle, sheet, "E4", "NetCF")
    put_value(bundle, sheet, "F4", "EndingCash")

    ops = []
    nets = []
    endings = []
    cash = opening
    for index in range(periods):
        row = index + 5
        operating = round(rng.uniform(5_000, 40_000), 2)
        investing = round(-rng.uniform(0, 15_000), 2)
        financing = round(rng.uniform(-8_000, 12_000), 2)
        net = operating + investing + financing
        cash = cash + net
        ops.append(operating)
        nets.append(net)
        endings.append(cash)
        put_value(bundle, sheet, f"A{row}", index + 1)
        put_value(bundle, sheet, f"B{row}", operating)
        put_value(bundle, sheet, f"C{row}", investing)
        put_value(bundle, sheet, f"D{row}", financing)
        put_formula(
            bundle, sheet, f"E{row}", f"=B{row}+C{row}+D{row}", net
        )
        if index == 0:
            put_formula(bundle, sheet, f"F{row}", f"=$B$1+E{row}", cash)
        else:
            prev = row - 1
            put_formula(bundle, sheet, f"F{row}", f"=F{prev}+E{row}", cash)

    last = periods + 4
    npv_value = _npv(discount, nets)
    put_value(bundle, sheet, f"A{last + 1}", "TotalNetCF")
    put_formula(bundle, sheet, f"E{last + 1}", f"=SUM(E5:E{last})", sum(nets), "SUM")
    put_value(bundle, sheet, f"A{last + 2}", "NPV")
    # Excel NPV(rate, values...) — pass the net CF range.
    put_formula(
        bundle,
        sheet,
        f"E{last + 2}",
        f"=NPV(B2,E5:E{last})",
        npv_value,
        "NPV",
    )
    put_value(bundle, sheet, f"A{last + 3}", "BridgeCheck")
    # Ending cash = opening + total net CF.
    put_formula(
        bundle,
        sheet,
        f"E{last + 3}",
        f"=$B$1+E{last + 1}",
        opening + sum(nets),
    )
    put_formula(
        bundle,
        sheet,
        f"F{last + 3}",
        f'=IF(ABS(F{last}-E{last + 3})<0.01,1,0)',
        1.0,
        "IF",
        "ABS",
    )

    bundle.invariants = [
        {
            "name": "ending_equals_opening_plus_nets",
            "left": f"CashFlow!F{last}",
            "right": f"CashFlow!E{last + 3}",
            "relation": "eq",
        },
        {"name": "cash_bridge_flag", "cell": f"CashFlow!F{last + 3}", "equals": 1},
    ]
    new_opening = round(opening + 5_000.0, 2)
    delta = new_opening - opening
    bundle.edit_effects = [
        {
            "edit": {"sheet": sheet, "address": "B1", "value": new_opening},
            "expected_changes": {
                "CashFlow!F5": endings[0] + delta,
                f"CashFlow!F{last}": endings[-1] + delta,
                f"CashFlow!E{last + 3}": new_opening + sum(nets),
            },
        }
    ]
    return bundle
