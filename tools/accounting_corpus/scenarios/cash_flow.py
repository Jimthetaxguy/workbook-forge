"""Cash-flow model with operating/investing/financing and NPV."""

from __future__ import annotations

import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import period_streams


def _npv(rate: float, cashflows: list[float]) -> float:
    """Excel-like NPV: sum CF_i / (1+rate)^i for i=1..n (no CF0 in the sum).

    Uses iterative discounting so large period counts never overflow float64.
    """
    total = 0.0
    discount = 1.0
    step = 1.0 / (1.0 + rate)
    for cash in cashflows:
        discount *= step
        total += cash * discount
    return total


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # Each period: label, op, inv, fin, net, ending ≈ 6 cells; streams stay ≤ 600 periods.
    stream_lengths = period_streams(
        target_cells, 6, overhead_per_stream=22, max_periods=600
    )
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
        notes=[
            "Large presets add parallel cash-flow streams (≤600 periods each) so "
            "NPV discounting stays within float64; expected NPV uses iterative factors."
        ],
    )
    sheet = "CashFlow"
    discount = round(rng.uniform(0.05, 0.12), 4)
    put_value(bundle, sheet, "A1", "DiscountRate")
    put_value(bundle, sheet, "B1", discount)

    # Layout: stream blocks stacked vertically. First stream drives edit-effect checks.
    cursor = 3
    first_opening = 0.0
    first_opening_addr = ""
    first_ending_label = ""
    first_bridge_label = ""
    first_endings: list[float] = []
    first_nets: list[float] = []
    first_f5 = ""
    first_totals_bridge = ""
    first_last_ending = 0.0
    all_bridge_flags: list[str] = []

    for stream_index, periods in enumerate(stream_lengths):
        periods = max(3, periods)
        opening = round(rng.uniform(20_000, 100_000), 2)
        header = cursor
        put_value(bundle, sheet, f"A{header}", f"Stream{stream_index + 1}Opening")
        put_value(bundle, sheet, f"B{header}", opening)
        put_value(bundle, sheet, f"A{header + 1}", "Period")
        put_value(bundle, sheet, f"B{header + 1}", "Operating")
        put_value(bundle, sheet, f"C{header + 1}", "Investing")
        put_value(bundle, sheet, f"D{header + 1}", "Financing")
        put_value(bundle, sheet, f"E{header + 1}", "NetCF")
        put_value(bundle, sheet, f"F{header + 1}", "EndingCash")

        first_data = header + 2
        nets: list[float] = []
        endings: list[float] = []
        cash = opening
        for index in range(periods):
            row = first_data + index
            operating = round(rng.uniform(5_000, 40_000), 2)
            investing = round(-rng.uniform(0, 15_000), 2)
            financing = round(rng.uniform(-8_000, 12_000), 2)
            net = operating + investing + financing
            cash = cash + net
            nets.append(net)
            endings.append(cash)
            put_value(bundle, sheet, f"A{row}", index + 1)
            put_value(bundle, sheet, f"B{row}", operating)
            put_value(bundle, sheet, f"C{row}", investing)
            put_value(bundle, sheet, f"D{row}", financing)
            put_formula(bundle, sheet, f"E{row}", f"=B{row}+C{row}+D{row}", net)
            if index == 0:
                put_formula(
                    bundle, sheet, f"F{row}", f"=B{header}+E{row}", cash
                )
            else:
                put_formula(
                    bundle, sheet, f"F{row}", f"=F{row - 1}+E{row}", cash
                )

        last = first_data + periods - 1
        totals = last + 1
        npv_value = _npv(discount, nets)
        put_value(bundle, sheet, f"A{totals}", "TotalNetCF")
        put_formula(
            bundle, sheet, f"E{totals}", f"=SUM(E{first_data}:E{last})", sum(nets), "SUM"
        )
        put_value(bundle, sheet, f"A{totals + 1}", "NPV")
        put_formula(
            bundle,
            sheet,
            f"E{totals + 1}",
            f"=NPV($B$1,E{first_data}:E{last})",
            npv_value,
            "NPV",
        )
        put_value(bundle, sheet, f"A{totals + 2}", "BridgeCheck")
        put_formula(
            bundle,
            sheet,
            f"E{totals + 2}",
            f"=B{header}+E{totals}",
            opening + sum(nets),
        )
        put_formula(
            bundle,
            sheet,
            f"F{totals + 2}",
            f'=IF(ABS(F{last}-E{totals + 2})<0.01,1,0)',
            1.0,
            "IF",
            "ABS",
        )
        all_bridge_flags.append(f"{sheet}!F{totals + 2}")
        if stream_index == 0:
            first_opening = opening
            first_opening_addr = f"B{header}"
            first_ending_label = f"{sheet}!F{last}"
            first_bridge_label = f"{sheet}!E{totals + 2}"
            first_endings = endings
            first_nets = nets
            first_f5 = f"{sheet}!F{first_data}"
            first_totals_bridge = f"{sheet}!E{totals + 2}"
            first_last_ending = endings[-1]
        cursor = totals + 4

    bundle.invariants = [
        {
            "name": "ending_equals_opening_plus_nets",
            "left": first_ending_label,
            "right": first_bridge_label,
            "relation": "eq",
        },
        {"name": "cash_bridge_flag", "cell": all_bridge_flags[0], "equals": 1},
    ]
    for flag in all_bridge_flags[1:]:
        bundle.invariants.append({"name": "cash_bridge_flag", "cell": flag, "equals": 1})

    new_opening = round(first_opening + 5_000.0, 2)
    delta = new_opening - first_opening
    bundle.edit_effects = [
        {
            "edit": {
                "sheet": sheet,
                "address": first_opening_addr,
                "value": new_opening,
            },
            "expected_changes": {
                first_f5: first_endings[0] + delta,
                first_ending_label: first_last_ending + delta,
                first_totals_bridge: new_opening + sum(first_nets),
            },
        }
    ]
    return bundle
