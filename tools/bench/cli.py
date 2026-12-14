"""CLI for ``python -m tools.bench``."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from tools.bench.compare import compare_files
from tools.bench.fixtures import default_fixture_root, generate_suite
from tools.bench.harness import machine_context, write_csv, write_json
from tools.bench.report import write_html
from tools.bench.suites import SUITE_RUNNERS

SUITES = ("all", "xml", "xlsx-read", "xlsx-write", "calc", "journey", "memory", "smoke")


def _default_out_dir() -> Path:
    root = Path(__file__).resolve().parents[2]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return root / ".verification" / "bench" / "runs" / stamp


def cmd_generate(args: argparse.Namespace) -> int:
    out = Path(args.out) if args.out else default_fixture_root()
    smoke = args.suite == "smoke" or args.smoke
    records = generate_suite(args.suite, out, smoke=smoke)
    print(json.dumps({"fixture_dir": str(out), "fixtures": records}, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    fixture_dir = Path(args.fixture_dir) if args.fixture_dir else default_fixture_root()
    out_dir = Path(args.out) if args.out else _default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    smoke = args.suite == "smoke" or args.smoke
    warmup = args.warmup if args.warmup is not None else (0 if smoke else 1)
    repeats = args.repeats if args.repeats is not None else (1 if smoke else 5)

    selected = list(SUITE_RUNNERS) if args.suite in {"all", "smoke"} else [args.suite]
    if args.suite == "smoke":
        # Smoke exercises every runner with tiny fixtures.
        selected = list(SUITE_RUNNERS)

    results = []
    for suite in selected:
        runner = SUITE_RUNNERS[suite]
        results.extend(
            runner(
                fixture_dir=fixture_dir,
                warmup=warmup,
                repeats=repeats,
                smoke=smoke,
            )
        )

    payload = {
        "schema": "workbook-forge.bench.v1",
        "suite": args.suite,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "context": machine_context(),
        "fixture_dir": str(fixture_dir),
        "warmup": warmup,
        "repeats": repeats,
        "smoke": smoke,
        "results": [item.to_dict() for item in results],
    }
    json_path = write_json(out_dir / "results.json", payload)
    csv_path = write_csv(out_dir / "results.csv", results)
    html_path = write_html(out_dir / "report.html", payload)
    print(
        json.dumps(
            {
                "out_dir": str(out_dir),
                "json": str(json_path),
                "csv": str(csv_path),
                "html": str(html_path),
                "result_count": len(results),
                "failed": sum(1 for item in results if not item.ok and not item.skipped),
                "skipped": sum(1 for item in results if item.skipped),
            },
            indent=2,
        )
    )
    return 1 if any(not item.ok and not item.skipped for item in results) else 0


def cmd_compare(args: argparse.Namespace) -> int:
    report = compare_files(Path(args.baseline), Path(args.candidate), threshold=args.threshold)
    text = json.dumps(report, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["ok"] else 2


def cmd_report(args: argparse.Namespace) -> int:
    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    comparison = None
    if args.baseline and args.candidate:
        comparison = compare_files(Path(args.baseline), Path(args.candidate))
    elif args.comparison:
        comparison = json.loads(Path(args.comparison).read_text(encoding="utf-8"))
    out = Path(args.out) if args.out else Path(args.input).with_suffix(".html")
    if args.format != "html":
        print(f"unsupported format: {args.format}", file=sys.stderr)
        return 2
    write_html(out, payload, comparison)
    print(json.dumps({"html": str(out)}, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tools.bench", description="Workbook Forge benchmark suite")
    sub = parser.add_subparsers(dest="command", required=True)

    generate = sub.add_parser("generate", help="Generate deterministic fixtures on demand")
    generate.add_argument("--suite", required=True, choices=SUITES)
    generate.add_argument("--out", help="Fixture directory (default: .verification/bench/fixtures)")
    generate.add_argument("--smoke", action="store_true", help="Use tiny smoke sizes")
    generate.set_defaults(func=cmd_generate)

    run = sub.add_parser("run", help="Run a benchmark suite")
    run.add_argument("--suite", required=True, choices=SUITES)
    run.add_argument("--fixture-dir")
    run.add_argument("--out")
    run.add_argument("--warmup", type=int)
    run.add_argument("--repeats", type=int)
    run.add_argument("--smoke", action="store_true")
    run.set_defaults(func=cmd_run)

    compare = sub.add_parser("compare", help="Compare baseline and candidate JSON results")
    compare.add_argument("--baseline", required=True)
    compare.add_argument("--candidate", required=True)
    compare.add_argument("--threshold", type=float, default=0.10)
    compare.add_argument("--out")
    compare.set_defaults(func=cmd_compare)

    report = sub.add_parser("report", help="Render a self-contained HTML report")
    report.add_argument("--input", required=True, help="results.json from a run")
    report.add_argument("--format", default="html", choices=["html"])
    report.add_argument("--out")
    report.add_argument("--baseline")
    report.add_argument("--candidate")
    report.add_argument("--comparison")
    report.set_defaults(func=cmd_report)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
