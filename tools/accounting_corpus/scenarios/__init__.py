"""Accounting workload scenario builders."""

from __future__ import annotations

from ..builder import FixtureBundle
from ..presets import preset_target_cells
from . import (
    book_to_tax,
    cash_flow,
    consolidation,
    deferred_tax,
    fixed_assets,
    forecast,
    general_ledger,
    lookup_tables,
    partnership,
    state_apportionment,
    trial_balance,
)
from .scale import detail_rows

_BUILDERS = {
    "trial_balance": trial_balance.build,
    "general_ledger": general_ledger.build,
    "book_to_tax": book_to_tax.build,
    "fixed_assets": fixed_assets.build,
    "partnership": partnership.build,
    "state_apportionment": state_apportionment.build,
    "deferred_tax": deferred_tax.build,
    "consolidation": consolidation.build,
    "forecast": forecast.build,
    "cash_flow": cash_flow.build,
    "lookup_tables": lookup_tables.build,
}

SCENARIO_NAMES: tuple[str, ...] = tuple(_BUILDERS)

__all__ = ["SCENARIO_NAMES", "build_scenario", "detail_rows"]


def build_scenario(scenario: str, preset: str, *, seed: int = 42) -> FixtureBundle:
    key = scenario.casefold()
    if key not in _BUILDERS:
        raise ValueError(f"unknown scenario {scenario!r}; choose from {list(SCENARIO_NAMES)}")
    target = preset_target_cells(preset)
    return _BUILDERS[key](preset.casefold(), target, seed=seed)
