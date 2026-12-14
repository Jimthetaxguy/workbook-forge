"""Generate synthetic workbooks and an observe-cell manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .receipt import sha256_file, validate_manifest, write_json
from .values import split_ref

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = Path(".verification") / "excel_desktop"
DEFAULT_CORPUS_SCENARIOS = ("trial_balance", "fixed_assets", "cash_flow")
DEFAULT_BENCH = ("journey-smoke",)


def _observe_cap(refs: list[str], *, limit: int = 40) -> list[str]:
    """Keep manifests small enough for a manual Excel session."""
    if len(refs) <= limit:
        return refs
    # Prefer first/middle/last so chain and aggregate cells both appear.
    head = refs[: limit // 2]
    mid = refs[len(refs) // 2 : len(refs) // 2 + max(1, limit // 10)]
    tail = refs[-(limit - len(head) - len(mid)) :]
    seen: set[str] = set()
    ordered: list[str] = []
    for ref in head + mid + tail:
        if ref not in seen:
            seen.add(ref)
            ordered.append(ref)
    return ordered[:limit]


def _write_expected(path: Path, expected: dict[str, Any], *, source: str) -> Path:
    payload = {
        "schema": "excel-desktop-expected.v1",
        "expected_source": source,
        "expected": expected,
    }
    return write_json(path, payload)


def _from_accounting(
    out_dir: Path,
    *,
    scenarios: Iterable[str],
    preset: str,
    seed: int,
    observe_limit: int,
) -> list[dict[str, Any]]:
    from tools.accounting_corpus import generate_fixture

    entries: list[dict[str, Any]] = []
    for scenario in scenarios:
        sidecar_path = generate_fixture(
            scenario, preset, out_dir, seed=seed, export_xlsx=True
        )
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        workbook_name = str(sidecar["workbook"])
        xlsx = out_dir / workbook_name
        expected = dict(sidecar.get("expected", {}))
        observe = _observe_cap(sorted(expected), limit=observe_limit)
        expected_name = f"{sidecar_path.stem}.expected.json"
        _write_expected(
            out_dir / expected_name,
            {key: expected[key] for key in observe},
            source=str(sidecar.get("expected_source")),
        )
        entries.append(
            {
                "id": sidecar_path.stem,
                "source": "accounting_corpus",
                "scenario": scenario,
                "preset": preset,
                "bench_fixture": None,
                "workbook": workbook_name,
                "sidecar": sidecar_path.name,
                "expected": expected_name,
                "observe": observe,
                "sha256": sha256_file(xlsx),
                "expected_source": str(sidecar.get("expected_source")),
            }
        )
    return entries


def _journey_initial_expected(inputs: int, formulas: int, *, seed: int) -> dict[str, float]:
    """Independent arithmetic for bench journey cells (no edit)."""
    from tools.bench.fixtures import journey_input_values

    values = journey_input_values(inputs, seed=seed)
    expected: dict[str, float] = {}
    for index in range(1, formulas + 1):
        source = ((index - 1) % inputs) + 1
        source_value = float(values[source - 1])
        if index == 1 or index % 2 == 1:
            expected[f"Calc!A{index}"] = source_value * 2.0
        else:
            expected[f"Calc!A{index}"] = source_value + expected[f"Calc!A{index - 1}"]
    return expected


def _from_bench(
    out_dir: Path,
    *,
    names: Iterable[str],
    observe_limit: int,
) -> list[dict[str, Any]]:
    from tools.bench.fixtures import fixture_specs, generate_one

    specs = fixture_specs(smoke=True)
    # Also allow the non-smoke journey/grid labels when explicitly requested.
    specs.update(fixture_specs(smoke=False))
    entries: list[dict[str, Any]] = []
    for name in names:
        if name not in specs:
            raise ValueError(f"unknown bench fixture: {name}")
        spec = specs[name]
        meta = generate_one(spec, out_dir)
        workbook_name = Path(meta["xlsx"]).name
        xlsx = out_dir / workbook_name
        if spec.kind != "journey":
            # Dense grids have no independent formula oracle; skip observe cells.
            continue
        assert spec.inputs is not None and spec.formulas is not None
        expected_map = _journey_initial_expected(
            spec.inputs, spec.formulas, seed=spec.seed
        )
        observe = _observe_cap(sorted(expected_map, key=lambda ref: split_ref(ref)[1]), limit=observe_limit)
        expected_name = f"{spec.name}.expected.json"
        source = (
            "plain Python arithmetic in tools.bench.fixtures / "
            "tools.excel_desktop.generate; never from either engine"
        )
        _write_expected(
            out_dir / expected_name,
            {key: expected_map[key] for key in observe},
            source=source,
        )
        entries.append(
            {
                "id": spec.name,
                "source": "bench",
                "scenario": None,
                "preset": None,
                "bench_fixture": spec.name,
                "workbook": workbook_name,
                "sidecar": None,
                "expected": expected_name,
                "observe": observe,
                "sha256": sha256_file(xlsx),
                "expected_source": source,
            }
        )
    return entries


def generate_bundle(
    out_dir: Path | str,
    *,
    corpus_scenarios: Iterable[str] | None = None,
    corpus_preset: str = "1k",
    bench_fixtures: Iterable[str] | None = None,
    seed: int = 42,
    observe_limit: int = 40,
    manifest_id: str | None = None,
) -> Path:
    """Write workbooks, expected sidecars, and MANIFEST.json. Returns manifest path."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    scenarios = list(corpus_scenarios) if corpus_scenarios is not None else list(DEFAULT_CORPUS_SCENARIOS)
    benches = list(bench_fixtures) if bench_fixtures is not None else list(DEFAULT_BENCH)

    workbooks: list[dict[str, Any]] = []
    if scenarios:
        workbooks.extend(
            _from_accounting(
                out,
                scenarios=scenarios,
                preset=corpus_preset,
                seed=seed,
                observe_limit=observe_limit,
            )
        )
    if benches:
        workbooks.extend(
            _from_bench(out, names=benches, observe_limit=observe_limit)
        )
    if not workbooks:
        raise ValueError("no workbooks generated; pass corpus scenarios and/or bench fixtures")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    manifest = {
        "schema": "excel-desktop-manifest.v1",
        "id": manifest_id or f"excel-desktop-{stamp}",
        "seed": seed,
        "generated_note": (
            "Synthetic workbooks only. Expected values come from accounting-corpus "
            "sidecars or pure-Python bench arithmetic, never from either engine."
        ),
        "workbooks": workbooks,
    }
    issues = validate_manifest(manifest)
    if issues:
        raise ValueError("generated manifest failed schema:\n" + "\n".join(issues))
    path = write_json(out / "MANIFEST.json", manifest)
    # Stable content id for receipts that cite this batch.
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    manifest["id"] = manifest_id or f"excel-desktop-{digest}"
    return write_json(path, manifest)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate synthetic Excel Desktop observation workbooks + manifest."
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--scenario",
        action="append",
        dest="scenarios",
        help="accounting_corpus scenario (repeatable; default: trial_balance,fixed_assets,cash_flow)",
    )
    parser.add_argument("--preset", default="1k", help="accounting_corpus preset (default: 1k)")
    parser.add_argument(
        "--bench",
        action="append",
        dest="benches",
        help="bench fixture name (repeatable; default: journey-smoke)",
    )
    parser.add_argument("--no-corpus", action="store_true", help="skip accounting_corpus workbooks")
    parser.add_argument("--no-bench", action="store_true", help="skip bench workbooks")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--observe-limit", type=int, default=40)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    scenarios = [] if args.no_corpus else (args.scenarios or list(DEFAULT_CORPUS_SCENARIOS))
    benches = [] if args.no_bench else (args.benches or list(DEFAULT_BENCH))
    path = generate_bundle(
        args.out,
        corpus_scenarios=scenarios,
        corpus_preset=args.preset,
        bench_fixtures=benches,
        seed=args.seed,
        observe_limit=args.observe_limit,
    )
    print(f"wrote manifest {path}")
    return 0
