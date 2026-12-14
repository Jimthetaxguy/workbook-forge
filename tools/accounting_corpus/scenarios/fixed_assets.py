"""Fixed asset schedule with SLN / DDB depreciation."""

from __future__ import annotations

import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import detail_rows


def _sln(cost: float, salvage: float, life: float) -> float:
    return (cost - salvage) / life


def _ddb_year1(cost: float, salvage: float, life: float, factor: float = 2.0) -> float:
    # Excel DDB year-1: min(cost * factor/life, cost - salvage)
    return min(cost * factor / life, cost - salvage)


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # Asset rows: id, cost, salvage, life, sln, ddb, accum, nbv ≈ 8 cells.
    rows = detail_rows(target_cells, 8, overhead=16)
    rng = random.Random(seed)
    bundle = FixtureBundle(
        scenario="fixed_assets",
        preset=preset,
        seed=seed,
        sheet_names=["Assets"],
        cells={},
        inputs={},
        expected={},
        invariants=[],
        edit_effects=[],
        functions_used=[],
        description="Fixed asset register with SLN and year-1 DDB depreciation.",
        notes=[
            "Wanted FORECAST/TREND for residual-value curves are unsupported; "
            "schedule uses SLN/DDB only."
        ],
    )
    sheet = "Assets"
    headers = ["Asset", "Cost", "Salvage", "Life", "SLN", "DDB_Y1", "AccumSLN", "NBV"]
    for col, header in enumerate(headers, 1):
        from ..builder import col_letters

        put_value(bundle, sheet, f"{col_letters(col)}1", header)

    costs = []
    slns = []
    ddbs = []
    for index in range(rows):
        row = index + 2
        cost = round(rng.uniform(5_000, 80_000), 2)
        salvage = round(cost * rng.uniform(0.0, 0.15), 2)
        life = float(rng.choice([3, 5, 7, 10]))
        sln = _sln(cost, salvage, life)
        ddb = _ddb_year1(cost, salvage, life)
        costs.append(cost)
        slns.append(sln)
        ddbs.append(ddb)
        put_value(bundle, sheet, f"A{row}", f"FA-{index + 1:04d}")
        put_value(bundle, sheet, f"B{row}", cost)
        put_value(bundle, sheet, f"C{row}", salvage)
        put_value(bundle, sheet, f"D{row}", life)
        put_formula(bundle, sheet, f"E{row}", f"=SLN(B{row},C{row},D{row})", sln, "SLN")
        put_formula(bundle, sheet, f"F{row}", f"=DDB(B{row},C{row},D{row},1)", ddb, "DDB")
        # Year-1 accum under SLN equals one period.
        put_formula(bundle, sheet, f"G{row}", f"=E{row}", sln)
        put_formula(bundle, sheet, f"H{row}", f"=B{row}-G{row}", cost - sln)

    last = rows + 1
    total_cost = sum(costs)
    total_sln = sum(slns)
    put_value(bundle, sheet, f"A{last + 1}", "Total")
    put_formula(bundle, sheet, f"B{last + 1}", f"=SUM(B2:B{last})", total_cost, "SUM")
    put_formula(bundle, sheet, f"E{last + 1}", f"=SUM(E2:E{last})", total_sln, "SUM")
    put_formula(bundle, sheet, f"F{last + 1}", f"=SUM(F2:F{last})", sum(ddbs), "SUM")
    put_formula(
        bundle,
        sheet,
        f"H{last + 1}",
        f"=SUM(H2:H{last})",
        total_cost - total_sln,
        "SUM",
    )
    # NBV total should equal cost total minus SLN accum total.
    put_formula(
        bundle,
        sheet,
        f"I{last + 1}",
        f"=B{last + 1}-E{last + 1}",
        total_cost - total_sln,
    )

    bundle.invariants = [
        {
            "name": "nbv_equals_cost_minus_sln",
            "left": f"Assets!H{last + 1}",
            "right": f"Assets!I{last + 1}",
            "relation": "eq",
        }
    ]
    new_cost = round(costs[0] + 500.0, 2)
    new_sln = _sln(new_cost, float(bundle.inputs["Assets!C2"]), float(bundle.inputs["Assets!D2"]))
    new_ddb = _ddb_year1(
        new_cost, float(bundle.inputs["Assets!C2"]), float(bundle.inputs["Assets!D2"])
    )
    bundle.edit_effects = [
        {
            "edit": {"sheet": sheet, "address": "B2", "value": new_cost},
            "expected_changes": {
                "Assets!E2": new_sln,
                "Assets!F2": new_ddb,
                "Assets!G2": new_sln,
                "Assets!H2": new_cost - new_sln,
                f"Assets!B{last + 1}": total_cost - costs[0] + new_cost,
                f"Assets!E{last + 1}": total_sln - slns[0] + new_sln,
            },
        }
    ]
    return bundle
