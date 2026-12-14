"""Generate accounting corpus fixtures (XLSX + JSON sidecar)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Iterable

from .builder import FixtureBundle, write_fixture
from .presets import PRESETS
from .scenarios import SCENARIO_NAMES, build_scenario

DEFAULT_OUT = Path("fixtures/accounting_corpus")


def generate_fixture(
    scenario: str,
    preset: str,
    out_dir: Path | str,
    *,
    seed: int = 42,
    export_xlsx: bool = True,
) -> Path:
    """Build one scenario/preset pair and write artifacts under ``out_dir``."""
    bundle = build_scenario(scenario, preset, seed=seed)
    return write_fixture(bundle, Path(out_dir), export_xlsx=export_xlsx)


def generate_all(
    out_dir: Path | str,
    *,
    scenarios: Iterable[str] | None = None,
    presets: Iterable[str] | None = None,
    seed: int = 42,
    export_xlsx: bool = True,
) -> list[Path]:
    """Generate many fixtures; returns sidecar paths."""
    chosen_scenarios = list(scenarios) if scenarios is not None else list(SCENARIO_NAMES)
    chosen_presets = list(presets) if presets is not None else list(PRESETS)
    paths: list[Path] = []
    for scenario in chosen_scenarios:
        for preset in chosen_presets:
            paths.append(
                generate_fixture(
                    scenario,
                    preset,
                    out_dir,
                    seed=seed,
                    export_xlsx=export_xlsx,
                )
            )
    manifest = {
        "schema": "accounting-corpus-manifest.v1",
        "seed": seed,
        "scenarios": chosen_scenarios,
        "presets": chosen_presets,
        "fixtures": [path.name for path in paths],
    }
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "MANIFEST.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return paths


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate synthetic accounting workload XLSX fixtures + sidecars."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help=f"output directory (default: {DEFAULT_OUT})",
    )
    parser.add_argument(
        "--scenario",
        action="append",
        dest="scenarios",
        choices=list(SCENARIO_NAMES),
        help="scenario to generate (repeatable; default: all)",
    )
    parser.add_argument(
        "--preset",
        action="append",
        dest="presets",
        choices=sorted(PRESETS),
        help="size preset (repeatable; default: all)",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--document-only",
        action="store_true",
        help="write sidecars and toolkit documents without XLSX export",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    paths = generate_all(
        args.out,
        scenarios=args.scenarios,
        presets=args.presets,
        seed=args.seed,
        export_xlsx=not args.document_only,
    )
    print(f"wrote {len(paths)} fixtures under {args.out}")
    return 0


# Re-export for type checkers / bench importers.
__all__ = [
    "DEFAULT_OUT",
    "FixtureBundle",
    "generate_all",
    "generate_fixture",
    "main",
]
