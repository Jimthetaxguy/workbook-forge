---
author: Cursor Agent
created: 2026-12-14
type: engineering-guide
status: active
scope: Permanent development-only XLSX/XML/calc benchmark suite under tools/bench
summary: How to generate fixtures, run suites, compare runs, and read HTML/JSON results without committing large files or runtime comparison deps.
---
# Benchmarking Workbook Forge

`tools/bench` is a **development-only** suite for comparing Workbook Forge to
other permissive-licensed XLSX/XML libraries on the same machine. It does not
change engine behavior and is not part of `tools/gate.sh`. The Excel Desktop
harness may reuse bench smoke fixtures when building an observe manifest
([Excel Desktop harness](excel-desktop-harness.md)).

Cloud VM numbers are useful for relative comparisons on that host. They are
**not comparable** to Apple silicon (M5) measurements Jim recorded elsewhere.

## Setup

From the repository root, with the project package installed for development:

```sh
python -m pip install -e ".[test]"
python -m pip install -r tools/bench/requirements.txt
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
export CARGO_TARGET_DIR="$PWD/rust/target"
```

Comparison packages (openpyxl, XlsxWriter, python-calamine, lxml) stay in
`tools/bench/requirements.txt` only. Do not add them to runtime dependencies.
Licenses are MIT / BSD-2-Clause / BSD-3-Clause (see comments in that file).

Optional Rust writer comparison:

```sh
cargo build --release --manifest-path tools/bench/rust_writer/Cargo.toml
```

## Commands

```sh
python -m tools.bench generate --suite <name>
python -m tools.bench run --suite all|xml|xlsx-read|xlsx-write|calc|journey|memory
python -m tools.bench compare --baseline X --candidate Y
python -m tools.bench report --format html --input path/to/results.json
```

`--suite smoke` (or `--smoke`) uses tiny fixtures for a fast local check.

Fixtures and run outputs land under `.verification/bench/` (gitignored). Large
XLSX files are generated on demand and must not be committed.

## Suites

| Suite | What it measures |
| --- | --- |
| `xml` | ZIP decompress; quick-xml stream scan; lxml; ElementTree; Forge `_safe_xml` on 10K/100K worksheet XML |
| `xlsx-read` | python-calamine; openpyxl read-only and editable; Forge Python and Rust import |
| `xlsx-write` | XlsxWriter; openpyxl write-only; rust_xlsxwriter (if built); Forge Python/Rust export; single-cell patch export with cProfile `_digest` call counts |
| `calc` | Initial calculate and single-edit recalc on the journey workbook (Python and Rust) |
| `journey` | Import → initial calc → edit+recalc → export → reimport (Python and Rust). After timing, openpyxl checks every exported formula and cached value against **fixture arithmetic** (not either engine) |
| `memory` | Peak process RSS for 100K import+edit+export vs openpyxl |
| `all` | Every suite above |

## Methodology

Each result file records:

- git commit SHA
- CPU model
- Python and rustc versions
- comparison package versions when installed
- fixture fingerprint (SHA-256 of the generated `.xlsx`)

Runs use a warmup pass, then repeated timings. Medians and population standard
deviation (spread) are reported. Journey openpyxl verification runs **after**
`measure()` returns, so it is outside both the per-phase timers and the
reported `*.total` wall samples. Expected caches come from
`tools.bench.fixtures.journey_expected_caches` (seeded fixture arithmetic),
never from either Forge engine.

Compare two `results.json` files with:

```sh
python -m tools.bench compare \
  --baseline .verification/bench/runs/A/results.json \
  --candidate .verification/bench/runs/B/results.json
```

A measurement is flagged as a regression when the candidate median is more than
**10%** slower than baseline (`--threshold` overrides). Exit status is `2` when
any regression is present.

## Reading results

- `results.json` — machine-readable payload (`schema: workbook-forge.bench.v1`)
- `results.csv` — flat suite/name/median/spread table
- `report.html` — single self-contained HTML page (also written by `run`)

For memory rows, the numeric “median” field is **MiB** of peak RSS (`unit: MiB`).

## Smoke test

```sh
python -m pytest -q python/tests/test_bench_smoke.py
```

That test generates tiny fixtures, runs a smoke suite pass, and checks compare
and HTML report helpers. It skips comparison-library assertions when those
packages are not installed.
