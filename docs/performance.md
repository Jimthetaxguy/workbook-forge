---
author: Codex
created: 2026-12-14
updated: 2026-12-14
editor: Cursor Agent
type: engineering-guide
status: active
scope: Session recalculation, XLSX import/export, agent views, and million-cell scale
summary: Consolidated performance guide — methodology, how to reproduce, current numbers, known limits, and what each performance wave changed.
next_steps: [Re-measure scale on Apple silicon M5; keep cloud VM numbers labelled non-comparable.]
---
# Performance

One guide for edit latency, XLSX import/export, agent context size, and
million-cell scale. Comparison-library timing lives in
[benchmarking.md](benchmarking.md). Compiler stage-nine notes stay in
[compiler-performance-stage9.md](compiler-performance-stage9.md). The
2026-12-13 persistent-graph spike reproduction is historical:
[performance-spike-reproduction.md](performance-spike-reproduction.md).

## Methodology

- **Expected values** come from Microsoft examples, independent arithmetic, or
  an Excel observation — never from either Forge engine. Accounting-corpus
  sidecars and bench journey caches follow that rule.
- **Hosts:** cloud VM numbers (Intel Xeon) are useful for relative comparisons
  on that host. They are **not comparable** to Apple silicon (M5) figures Jim
  records elsewhere. Always record CPU, Python, rustc, and commit SHA.
- **Tools:** `tools/bench` (`python -m tools.bench …`), plus
  `tools/session_benchmark.py`, `tools/agent_page_benchmark.py`, and the Rust
  `incremental_benchmark` / `command_latency` examples.
- **Memory:** peak RSS is process high-water. Python scale rows use that
  process's `ru_maxrss` (`RUSAGE_SELF`). Rust scale rows use the child's own
  peak (`VmHWM` via `/proc/self/status` on Linux, reported in the
  `bench_xlsx scale` JSON); an isolating helper falls back to
  `RUSAGE_CHILDREN` only when the child cannot self-report, so earlier Python
  or cargo peaks are never attributed to Rust. Suite runners note
  `MemAvailable` at start. No swap on the cloud VM used for Wave 6.

## How to reproduce

```sh
python -m pip install -e ".[test]"
python -m pip install -r tools/bench/requirements.txt
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
export CARGO_TARGET_DIR="$PWD/rust/target"

# Library suites (xml / xlsx-read / calc / journey / memory / phases / …)
python -m tools.bench generate --suite journey
python -m tools.bench run --suite xlsx-read --warmup 1 --repeats 3

# Million-cell accounting-corpus scale (250k / 500k / 1m); opt-in, not part of --suite all
python -m tools.bench run --suite scale --warmup 0 --repeats 1

# Session / agent page medians (10k synthetic)
cargo build --locked --release --manifest-path rust/Cargo.toml \
  --example agent_workbook --example incremental_benchmark --example command_latency
python tools/session_benchmark.py
python tools/agent_page_benchmark.py
```

Smoke (tiny fixtures, includes scale at 1k):

```sh
python -m pytest -q python/tests/test_bench_smoke.py
```

## Current limits

| Limit | Value | Notes |
| --- | ---: | --- |
| Populated cells | `MAX_WORKBOOK_CELLS` = **1,000,000** | Import / validate refuse above this (raised in Wave 6 from 100,000) |
| Compact range eval | `MAX_RANGE_EVAL_CELLS` = **1,000,000** | Multi-cell formula ranges stay compact in the graph; evaluation may materialize up to this many cells |
| Single-cell dependency edges | `MAX_DEPENDENCIES` = 100,000 | Enforced in Python `_Graph.build` and Rust `edge_total`; compact rectangles are not edges |
| Materialized result cells | `MAX_RESULT_CELLS` = 100,000 | Array / report budget unchanged |
| WASM | same 1,000,000 cell cap | Prefer `describeJson` / `snapshotPageJson` over full `snapshotJson` |
| XML part / nodes | 256 MiB / 4,000,000 nodes | Local safety profile for OOXML parts (raised in Wave 6 for million-cell sheets) |

## Choose the path that matches your task

| Task | Recommended path | Work still required |
| --- | --- | --- |
| Edit an input and inspect results in Python | Keep a [WorkbookModel](../README.md#programmable-workbooks), set inputs together, then call `calculate()` | Serialize results and fingerprint each new model revision |
| Compare a scenario before committing it | Use [preview_inputs](agent-protocol.md#operations) with an expected revision | Two calculation passes on detached state |
| Traverse a sheet or trace dependencies | Page through `read` / `cell_map` / `markdown_scan` with `limit` | Initial inspection, sorting and serialization of each returned page |
| Recalculate a Rust workbook | Reuse a [Session](../rust/src/toolkit.rs) and apply one atomic batch | Return a complete owned report even if few cells change |
| Update the browser view | Use the [command session](../rust/src/browser_contract.rs) | Send changed cells and record the event. Rendering is separate |
| First agent pass on a large book | `summarize` / `insights` / `describe_model`, then paged maps | Avoid full `cell_map` / `model.to_json` dumps |

To fetch the next page, copy the response's top-level `revision` and
`result.next_offset` into the next request. Stop when `next_offset` is null.
On `revision_conflict`, discard the partial traversal and start at offset zero.

## What a revision can reuse

- **Python** keeps a calculation plan covering dependencies, dependents and
  selected outputs. Multi-cell ranges are stored compactly (`range_precedents`);
  literals inside those ranges are read from the model at evaluation time, so a
  full-column `SUM` no longer expands hundreds of thousands of dependency nodes.
  Value edits and incremental scalar refresh still invalidate formulas whose
  compact ranges contain the edited cell.
- **Rust** shares the same compact-range graph shape and invalidation rule.
- **Both engines** keep the general calculation path for arrays, diagnostics
  and volatile workbooks.
- **Agent reads** retain one revision's inspection and the most recent ordered
  selection. Full dumps grow with every populated cell; paged views stay small.

## Wave changelog

| Wave | PR / theme | What changed |
| --- | --- | --- |
| Suite | #248 | Permanent `tools/bench` generate / run / compare / report |
| Corpus | #246 | Accounting workload generator + sidecar oracles |
| Phases | #250 | Opt-in import/calc/export phase timers |
| Import XML | #249 | Single sheetData walk, streamed SST, style memoization |
| Patch export | (xlsx patch) | Typed change set; avoid hashing every cell / reopening Workbook |
| Lookup | #252 | Pass-level `LookupCaches` for exact VLOOKUP / XLOOKUP / MATCH / equality SUMIF·COUNTIFS |
| Agent / WASM | #255 | Paged intake views; WASM describe / snapshot page limits |
| Scale (6) | this change | `MAX_WORKBOOK_CELLS` → 1M; compact range precedents; `tools.bench --suite scale` |

## Measured examples

### Session / agent paging (historical, Apple silicon)

Local measurements on Apple silicon, Python 3.13.14 and Rust 1.98.1 in release
mode. Baseline `f38fb14`. Synthetic 10,000-cell model; compare columns within a row.

| Operation on a 10,000-cell model | Before (ms) | After (ms) |
| --- | ---: | ---: |
| Python engine, set price and decode complete report | 245.89 | 1.75 |
| Python SDK, set price and return report with model digest | 249.28 | 7.05 |
| Python SDK, repeat calculation with no edit | 129.15 | 1.54 |
| Rust session, edit a value in one row | 8.256 | 0.108 |
| Python JSON-lines agent, subsequent 40-cell page | 161.40 | 0.14 |
| Rust JSON-lines agent, subsequent 40-cell page | 17.30 | 0.11 |

### Import / patch export (Linux cloud VM, 100k grid)

| 100k-cell grid | Before | After (Wave 2 import / patch) |
| --- | ---: | ---: |
| Forge Python import | ~2,747 ms | ~2,048–2,206 ms |
| Forge Rust import | ~811 ms | ~783–962 ms |
| Python single-edit patch export | ~5,400 ms | ~903 ms |
| Peak RSS import+edit+export | ~380 MiB | ~277–283 MiB |

### Agent context size (Linux cloud VM, trial_balance)

| View | 10k cells | 100k cells |
| --- | ---: | ---: |
| `summarize` / `describe_model` / `insights` | ~0.2–2 KiB | ~0.2–2 KiB |
| `markdown_scan` / `cell_map` (full) | ~0.5 MiB | ~5.5 MiB |
| paged `cell_map` (`limit=40`) | ~2–4 KiB | ~2–4 KiB |

### Million-cell scale (Wave 6, Linux cloud VM)

Host: Intel Xeon, ~16 GiB RAM, **no swap**, ~4.8 GiB `MemAvailable` at suite
start. Scenario: accounting-corpus `trial_balance` (seed 1). Correctness:
sidecar expected totals on **both** engines (independent arithmetic;
binary64-safe tolerance). Calc report holds **4** formula values (compact
ranges), not every literal. Command:
`python -m tools.bench run --suite scale --warmup 0 --repeats 1`.

| Size | Cells | Py import | Py calc | Py export | Py peak RSS | Rust import | Rust calc | Rust export | Rust peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 250k | 249,995 | 7.5 s | 2.3 s | 2.2 s | 856 MiB | 2.4 s | 0.32 s | 2.5 s | 1.0 GiB |
| 500k | 499,994 | 13.2 s | 3.5 s | 4.5 s | 1.7 GiB | 4.7 s | 0.64 s | 5.0 s | 2.0 GiB |
| 1m | 999,995 | 26.5 s | 7.5 s | 8.7 s | 3.4 GiB | 9.8 s | 1.3 s | 10.0 s | 3.9 GiB |

Rust peak RSS in the table above was measured before self-attribution; re-run
`--suite scale` after the follow-up that reports `peak_rss_mib` from the Rust
child itself (and checks sidecar values on that path).

Agent views on the same workbooks (Python): paged `cell_map` (`limit=40`) stayed
under ~1 s even at 1m; full `cell_map` was ~0.3 / 0.7 / 1.5 s at 250k / 500k / 1m
(and megabytes of JSON). Prefer paged views for LLM context.

**1m ran on this host.** Peak RSS approached available RAM; hosts with less
headroom may OOM — the suite records skips with reasons when that happens.

### Reproduce session benchmarks

```sh
export PYTHONPATH="$PWD/python"
export CARGO_TARGET_DIR="$PWD/rust/target"
cargo build --locked --release --manifest-path rust/Cargo.toml \
  --example agent_workbook --example incremental_benchmark --example command_latency
python tools/session_benchmark.py
python tools/agent_page_benchmark.py
"$CARGO_TARGET_DIR/release/examples/incremental_benchmark"
"$CARGO_TARGET_DIR/release/examples/command_latency"
```
