---
author: Cursor Agent
created: 2026-12-14
updated: 2026-12-14
type: engineering-guide
status: active
scope: Permanent development-only XLSX/XML/calc benchmark suite under tools/bench
summary: How to generate fixtures, run suites, compare runs with MAD noise handling, and read HTML/JSON phase breakdowns without committing large files or runtime comparison deps.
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
python -m tools.bench run --suite all|xml|xlsx-read|xlsx-write|calc|lookup|journey|memory|phases|agent-context|wasm|scale
python -m tools.bench compare --baseline X --candidate Y
python -m tools.bench report --format html --input path/to/results.json
```

`--suite scale` is **opt-in** (not included in `all`): it builds accounting-corpus
`trial_balance` workbooks at 250k / 500k / 1m cells and times Python/Rust
import, calc, export, and agent views with peak RSS. See
[performance.md](performance.md).

`--suite smoke` (or `--smoke`) uses tiny fixtures for a fast local check.
`--memory-profile` on `run` records peak RSS and tracemalloc peaks per phase
(for the `phases` suite).

Fixtures and run outputs land under `.verification/bench/` (gitignored). Large
XLSX files are generated on demand and must not be committed.

## Suites

| Suite | What it measures |
| --- | --- |
| `xml` | ZIP decompress; quick-xml stream scan; lxml; ElementTree; Forge `_safe_xml` on 10K/100K worksheet XML |
| `xlsx-read` | python-calamine; openpyxl read-only and editable; Forge Python and Rust import |
| `xlsx-write` | XlsxWriter; openpyxl write-only; rust_xlsxwriter (if built); Forge Python/Rust export; single-cell patch export with cProfile `_digest` call counts |
| `calc` | Initial calculate and single-edit recalc on the journey workbook (Python and Rust) |
| `lookup` | Exact VLOOKUP / XLOOKUP / SUMIF / COUNTIFS over a 50k-row table (smoke: 200 rows), comparing indexed vs unindexed Python evaluate medians via `workbook_forge.lookup_index.LookupCaches`; expectations from fixture arithmetic |
| `journey` | Import → initial calc → edit+recalc → export → reimport (Python and Rust). After timing, openpyxl checks every exported formula and cached value against **fixture arithmetic** (not either engine) |
| `memory` | Peak process RSS for 100K import+edit+export vs openpyxl |
| `phases` | Opt-in Forge Python phase timings (import zip/XML/SST/styles/cells/formulas, calc, export serialize/zip/digest) with optional per-phase memory |
| `agent-context` | Byte/token cost of intake summaries, insights, describe, full vs paged markdown/cell_map, and model JSON on accounting-corpus 10k/100k (1k when `--smoke`) |
| `wasm` | Forge WASM package size, Node open/calc/describe timing, and sidecar parity on an accounting-corpus workbook (skips when `web/forge-engine/pkg` is not built) |
| `scale` | Accounting-corpus `trial_balance` at 250k / 500k / 1m (1k when `--smoke`): Python/Rust import, calc, export, agent views, peak RSS (self-attributed per engine); sidecar expected values on both engines |
| `all` | Every suite above except `scale` (scale stays opt-in) |

## Phase instrumentation

`workbook_forge.profiling` is **off by default**. When off, `phase()` returns a
shared null context after one module-level flag check; import cell loops take
the unprofiled path with **no per-cell probe**. When `tools.bench` runs the
`phases` suite it enables `record()` (and optionally tracemalloc via
`--memory-profile`).

Stable phase names (also listed in `results.json` under `phase_schema`):

| Area | Phases |
| --- | --- |
| Import | `import.zip_open`, `import.xml_parse`, `import.shared_strings`, `import.styles`, `import.cells`, `import.formulas` |
| Calc | `calc` |
| Export / patch | `export.serialize`, `export.zip_write`, `export.digest` |

Memory fields when profiling is on: `peak_rss_bytes`, `tracemalloc_peak_bytes`
per phase. JSON schema id remains `workbook-forge.bench.v1` (additive
`phase_schema` / phase detail; workbook `schema_version` / `model_version`
unchanged).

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
  --candidate .verification/bench/runs/B/results.json \
  --threshold 0.10 \
  --mad-factor 3.0
```

A measurement is flagged as a regression when **both**:

1. the candidate median is more than **`--threshold`** (default 10%) slower
   than baseline, and
2. the absolute delta exceeds **`--mad-factor`** × (MAD_baseline + MAD_candidate),
   using the run’s `elapsed_ms` samples (falls back to the single median when
   only one sample exists).

Breaches that fail the MAD noise floor are reported under `noisy` and do **not**
fail the compare exit status. Exit status is `2` when any true regression is
present.

## Reading results

- `results.json` — machine-readable payload (`schema: workbook-forge.bench.v1`)
- `results.csv` — flat suite/name/median/spread table
- `report.html` — single self-contained HTML page with a **phase breakdown**
  section (also written by `run`)

For memory rows, the numeric “median” field is **MiB** of peak RSS (`unit: MiB`).

## Read-path note (Wave 2)

On one Linux cloud host after the import optimizations (rebased through PR
#250 phase instrumentation), the seeded 100K grid reported about **2.0–2.2 s**
Forge Python import (was ~2.7–3.1 s on the same host before the change), Rust
import within noise, and ~277 MiB Forge peak RSS for import+edit+export. The
`phases` suite still splits `import.cells` / `import.formulas` when profiling
is on. Use `compare` against a baseline `results.json` from the same machine;
cloud VM numbers are not comparable to M5.

## Smoke test

```sh
python -m pytest -q python/tests/test_bench_smoke.py
```

That test generates tiny fixtures, runs a smoke suite pass (including `phases`),
checks compare (threshold + MAD noise), HTML phase breakdown, and measures that
disabled `phase()` stays near zero-cost. It skips comparison-library assertions
when those packages are not installed.
