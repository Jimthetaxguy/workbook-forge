"""Consolidation with intercompany eliminations."""

from __future__ import annotations

import random

from ..builder import FixtureBundle, put_formula, put_value
from .scale import detail_rows


def build(preset: str, target_cells: int, *, seed: int = 42) -> FixtureBundle:
    # Entities: name, revenue, cogs, interco_sales, elim, consol_rev ≈ 6 cells.
    entities = detail_rows(target_cells, 10, overhead=40)
    entities = max(2, entities)
    rng = random.Random(seed)
    bundle = FixtureBundle(
        scenario="consolidation",
        preset=preset,
        seed=seed,
        sheet_names=["Consol"],
        cells={},
        inputs={},
        expected={},
        invariants=[],
        edit_effects=[],
        functions_used=[],
        description="Multi-entity consolidation with intercompany revenue eliminations.",
        notes=[
            "INDIRECT for dynamic entity sheets is unsupported; all entities share "
            "one consolidation sheet with fixed ranges."
        ],
    )
    sheet = "Consol"
    put_value(bundle, sheet, "A1", "Entity")
    put_value(bundle, sheet, "B1", "Revenue")
    put_value(bundle, sheet, "C1", "COGS")
    put_value(bundle, sheet, "D1", "IntercoSales")
    put_value(bundle, sheet, "E1", "Eliminated")
    put_value(bundle, sheet, "F1", "ConsolRevenue")
    put_value(bundle, sheet, "G1", "ConsolCOGS")
    put_value(bundle, sheet, "H1", "ConsolGP")

    revenues = []
    cogss = []
    intercos = []
    consol_revs = []
    consol_cogs = []
    for index in range(entities):
        row = index + 2
        revenue = round(rng.uniform(100_000, 900_000), 2)
        cogs = round(revenue * rng.uniform(0.4, 0.7), 2)
        interco = round(revenue * rng.uniform(0.0, 0.15), 2)
        elim = interco  # full elimination of intercompany sales
        consol_rev = revenue - elim
        # Eliminate matching COGS amount (simplified synthetic).
        consol_c = cogs - elim
        revenues.append(revenue)
        cogss.append(cogs)
        intercos.append(interco)
        consol_revs.append(consol_rev)
        consol_cogs.append(consol_c)
        put_value(bundle, sheet, f"A{row}", f"ENT-{index + 1}")
        put_value(bundle, sheet, f"B{row}", revenue)
        put_value(bundle, sheet, f"C{row}", cogs)
        put_value(bundle, sheet, f"D{row}", interco)
        put_formula(bundle, sheet, f"E{row}", f"=D{row}", elim)
        put_formula(bundle, sheet, f"F{row}", f"=B{row}-E{row}", consol_rev)
        put_formula(bundle, sheet, f"G{row}", f"=C{row}-E{row}", consol_c)
        put_formula(bundle, sheet, f"H{row}", f"=F{row}-G{row}", consol_rev - consol_c)

    last = entities + 1
    put_value(bundle, sheet, f"A{last + 1}", "Combined")
    put_formula(bundle, sheet, f"B{last + 1}", f"=SUM(B2:B{last})", sum(revenues), "SUM")
    put_formula(bundle, sheet, f"D{last + 1}", f"=SUM(D2:D{last})", sum(intercos), "SUM")
    put_formula(bundle, sheet, f"E{last + 1}", f"=SUM(E2:E{last})", sum(intercos), "SUM")
    put_formula(
        bundle, sheet, f"F{last + 1}", f"=SUM(F2:F{last})", sum(consol_revs), "SUM"
    )
    put_formula(
        bundle, sheet, f"G{last + 1}", f"=SUM(G2:G{last})", sum(consol_cogs), "SUM"
    )
    put_formula(
        bundle,
        sheet,
        f"H{last + 1}",
        f"=F{last + 1}-G{last + 1}",
        sum(consol_revs) - sum(consol_cogs),
    )
    # Elimination identity: combined revenue - elims = consol revenue.
    put_formula(
        bundle,
        sheet,
        f"I{last + 1}",
        f"=B{last + 1}-E{last + 1}",
        sum(revenues) - sum(intercos),
    )
    put_formula(
        bundle,
        sheet,
        f"J{last + 1}",
        f'=IF(ABS(F{last + 1}-I{last + 1})<0.01,1,0)',
        1.0,
        "IF",
        "ABS",
    )

    bundle.invariants = [
        {
            "name": "elim_bridges_combined_to_consol",
            "left": f"Consol!F{last + 1}",
            "right": f"Consol!I{last + 1}",
            "relation": "eq",
        },
        {"name": "elim_flag", "cell": f"Consol!J{last + 1}", "equals": 1},
    ]
    new_interco = round(intercos[0] + 1000.0, 2)
    new_consol_rev0 = revenues[0] - new_interco
    new_consol_c0 = cogss[0] - new_interco
    bundle.edit_effects = [
        {
            "edit": {"sheet": sheet, "address": "D2", "value": new_interco},
            "expected_changes": {
                "Consol!E2": new_interco,
                "Consol!F2": new_consol_rev0,
                "Consol!G2": new_consol_c0,
                f"Consol!E{last + 1}": sum(intercos) - intercos[0] + new_interco,
                f"Consol!F{last + 1}": sum(consol_revs) - consol_revs[0] + new_consol_rev0,
            },
        }
    ]
    return bundle
