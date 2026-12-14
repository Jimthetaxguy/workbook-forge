---
author: Codex
created: 2026-12-14
updated: 2026-12-14
editor: Codex
type: engineering-guide
status: active
scope: Session recalculation, agent paging, XLSX import, and XLSX patch export
summary: How to measure edit latency, import cost, choose the appropriate API and verify revision isolation.
next_steps: [Profile representative imported workbooks before predicting end-user latency.]
---
# Editing and reading large workbooks

Keep one session open while editing a workbook. A session can reuse validated
dependencies and prior results. Reopening the file for every change discards
both. For a grid of independent rows, changing one price can require only three
formula evaluations. An assumption referenced by every row still requires work
across the sheet.

## Imported XLSX / XML read

Python import was dominated by parsing each worksheet twice, a second
sheetData walk while indexing cells, per-cell style revalidation after the
JSON session boundary, and retaining the full shared-string element tree.
This change keeps the parsed worksheet root for import/edit, indexes cells in
one walk, streams shared-string items, rejects DTD tokens without copying the
part, and memoizes validated styles by content. Rust XML parsing shares
namespace maps across sibling elements until an `xmlns*` rebind.

Measure with `python -m tools.bench run --suite xml`, `--suite xlsx-read`, and
`--suite memory` on the seeded 100,000-cell grid fixture. Figures below are
from one Linux cloud host (Intel Xeon); they are not comparable to Apple
silicon M5 numbers.

| 100k-cell grid | Before (`main` @ #249) | After (rebased on #250) |
| --- | ---: | ---: |
| Forge Python import (`xlsx-read`) | ~2,747 ms | ~2,048–2,206 ms |
| Forge Rust import (`xlsx-read`) | ~811 ms | ~783–962 ms |
| Forge `_safe_xml` worksheet parse (`xml`) | ~300 ms | ~298–301 ms |
| Forge Python peak RSS (`memory`, import+edit+export) | ~283 MiB | ~277 MiB |

Ranges reflect independent re-measure and post-rebase re-runs on the same class
of Linux cloud host; Python stays ~25% faster. Rust stays within run noise.
Phase timing from PR #250 remains: with profiling off the hot path is a flag
check; with profiling on, `import.cells` / `import.formulas` still split.
Expected cell values come from fixture arithmetic, never from either engine.

## Imported XLSX patch export

After `import_xlsx`, keep the model (and its preservation baseline) open and
call `export_xlsx` for edits. The Python writer builds a typed change set once,
reuses validated package parts, and rewrites only the affected worksheet cell
spans when the edit does not insert new cells. It does not hash every cell to
discover changes. Insertions still use the Workbook XML writer path.

Measure a seeded 100,000-cell single-edit export with
`python tools/xlsx_patch_profile.py` (sets `PYTHONPATH` itself when run from a
checkout). Figures below are from one Linux cloud host on this change; Jim's
Apple silicon M5 baseline for the same scenario was about 1,857 ms with
400,004 `_digest` calls before the patch-writer change.

| 100k-cell single-edit patch export | Before (main) | After (this change) |
| --- | ---: | ---: |
| Wall time (`tools/xlsx_patch_profile.py`) | ~5,400 ms | 903 ms |
| `_digest` calls | 400,004 | 1 |
| `Workbook.open` calls during export | 2 | 0 |
| Peak RSS (MiB) | ~380 | ~283 |

Before wall time is from an independent re-measure of `main` on a similar Linux
host (~5.4 s), not the earlier 63 s claim (that run was distorted). After
numbers are a fresh `tools/xlsx_patch_profile.py` run on this change. Jim's M5
pre-change observation was ~1,857 ms with 400,004 digest calls; digest/open
counts are host-stable. Re-run the profile script on M5 for the <600 ms check.

## Agent context size (intake views)

Full `--markdown` / `--map` / model JSON dumps grow with every populated cell.
On the accounting-corpus `trial_balance` workload (Linux cloud VM, this change):

| View | 10k cells | 100k cells |
| --- | ---: | ---: |
| `summarize` / `describe_model` / `insights` | ~0.2–2 KiB | ~0.2–2 KiB |
| `markdown_scan` / `cell_map` (full) | ~0.5 MiB (~136k tokens) | ~5.5 MiB (~1.4M tokens) |
| `model.to_json` | ~0.7 MiB | ~7.6 MiB |
| paged `cell_map`/`markdown_scan` (`limit=40`) | ~2–4 KiB | ~2–4 KiB |

Use `workbook-forge intake … --summary` or `--insights` for the first agent
pass. Page with `--map --limit 40 --offset N` (or the matching
`cell_map`/`markdown_scan` kwargs). Omitting `--limit` keeps the historical
full-dump contract. `value_diff` pages authored before/after cell changes
(default limit 100). No `schema_version` / `model_version` change.

Measure with `python -m tools.bench run --suite agent-context`.

## WASM browser boundary limits

The Formula Lab engine is the same Rust toolkit compiled to `wasm32`. Limits
that matter for hosts and agents:

| Limit | Value | Notes |
| --- | --- | --- |
| Populated cells | `MAX_WORKBOOK_CELLS` = 100,000 | Import/calculate refuse above this |
| `snapshotJson` | full model dump | Unsuitable as LLM context on large books |
| `describeJson` | compact inventory | Sheet names + counts only |
| `snapshotPageJson` | page size 1..100 (default 40) | Continuation via `paging.next_offset` |
| `calculateJson` | full `values` map | Prefer command deltas (`applyAndCalculateJson`) for edits |
| Package | `web/forge-engine/pkg/workbook_forge_bg.wasm` | Rebuild with `bash web/forge-engine/build-wasm.sh` |

Measured on this change (Linux cloud VM, `trial_balance` 10k accounting corpus,
Node open + calculate + describe):

| Metric | Value |
| --- | ---: |
| `workbook_forge_bg.wasm` | ~2.5 MiB |
| `initSync` | ~7–10 ms |
| `openXlsx` | ~140–190 ms |
| `calculateJson` | ~55–75 ms |
| `describeJson` | ~321 bytes |
| `snapshotPageJson(0,40)` | ~2.7 KiB |
| `snapshotJson` (full) | ~600 KiB |
| Sidecar parity (4 expected cells) | pass (abs tol 1e-6 for near-zero float64 residuals) |

Parity with native Rust is the same evaluator; the `wasm` bench suite checks
accounting-corpus sidecar expected values (independent arithmetic) after a
Node `openXlsx` + `calculateJson` pass when the package is present.

Measure with `python -m tools.bench run --suite wasm`.

## Choose the path that matches your task

| Task | Recommended path | Work still required |
| --- | --- | --- |
| Edit an input and inspect results in Python | Keep a [WorkbookModel](../README.md#programmable-workbooks), set inputs together, then call `calculate()` | Serialize results and fingerprint each new model revision |
| Compare a scenario before committing it | Use [preview_inputs](agent-protocol.md#operations) with an expected revision | Two calculation passes on detached state |
| Traverse a sheet or trace dependencies | Page through `read` on the same agent, keeping the selector and revision | Initial inspection, sorting and serialization of each returned page |
| Recalculate a Rust workbook | Reuse a [Session](../rust/src/toolkit.rs) and apply one atomic batch | Return a complete owned report even if few cells change |
| Update the browser view | Use the [command session](../rust/src/browser_contract.rs) | Send changed cells and record the event. Rendering is separate |

To fetch the next page, copy the response's top-level `revision` and
`result.next_offset` into the next request. Stop when `next_offset` is null.
On `revision_conflict`, discard the partial traversal and start at offset zero.
Changing a selector starts a different traversal even within the same revision.

## What a revision can reuse

- **Python** keeps a calculation plan covering dependencies, dependents and
  selected outputs. A value edit copies the changed sheet's cell map and
  affected records. In-flight readers and forks retain their earlier views.
  Formula changes and insertions rebuild the plan. Single-worker passes with
  a complete scalar baseline can refresh just the affected results. Within one
  calculate pass, `lookup_index.LookupCaches` may reuse materialized ranges and
  exact-match maps for VLOOKUP / XLOOKUP / MATCH and equality SUMIF·COUNTIFS;
  a new pass (including after an edit) starts with an empty cache.
- **Rust** shares immutable snapshots and prevalidates a batch of edits to
  existing literal cells before changing any of them. The scalar shortcut
  requires a complete prior report at the immediately preceding revision,
  no input or output bindings, and no volatile formulas. It applies to the
  single-worker session report and eligible browser commands. The provenance
  report and replay retain their full paths. The same pass-level
  `lookup_index` caches apply on the Rust evaluate path.
- **Both engines** keep the general calculation path for arrays, diagnostics
  and volatile workbooks. If a scalar result becomes an array, the general
  pass checks materialization limits. A calculation overtaken by an edit
  returns its original revision marked stale and cannot publish over the edit.
- **Agent reads** retain one revision's inspection and the most recent ordered
  selection. This trades memory for faster pagination. Changing the selection
  replaces its order. Editing the model invalidates the inspection. The Python
  adapter also checks for independent host edits. Explanations calculate their
  values afresh, including volatile functions. The index never treats a stored
  Excel cache as a calculation.

Updating three cells can still involve copying maps, a full result or a
serialized workbook. Use `evaluated_cells` to understand the affected formulas
and time the entire call your application uses.

## Measured examples

Local measurements on Apple silicon, Python 3.13.14 and Rust 1.98.1 in release
mode. The baseline is `f38fb14`. Both versions used the same benchmark drivers.
These are synthetic examples from one host. Compare columns within a row.
The Python and Rust workloads and return formats differ.

| Operation on a 10,000-cell model | Before (ms) | After (ms) |
| --- | ---: | ---: |
| Python engine, set price and decode complete report | 245.89 | 1.75 |
| Python SDK, set price and return report with model digest | 249.28 | 7.05 |
| Python SDK, repeat calculation with no edit | 129.15 | 1.54 |
| Rust session, edit a value in one row | 8.256 | 0.108 |
| Rust session, replace a formula in one row | 10.541 | 7.363 |
| Rust session, edit the first cell in a 10,000-cell chain | 17.661 | 13.793 |
| Python JSON-lines agent, first 40-cell page | 159.76 | 131.04 |
| Python JSON-lines agent, subsequent 40-cell page | 161.40 | 0.14 |
| Rust JSON-lines agent, first 40-cell page | 21.51 | 16.28 |
| Rust JSON-lines agent, subsequent 40-cell page | 17.30 | 0.11 |

After an edit the next page rebuilt the index and took 130.60 ms in Python
and 13.92 ms in Rust. Factor that cost into workflows that alternate writes
and reads. The table excludes file import, Excel Desktop and browser rendering.

## Reproduce the measurements

Run from the repository root with the development environment activated.
For a baseline comparison, use the same three benchmark files in a separate
checkout of the baseline. Keep the toolchain, build mode and host fixed.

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

- [Python session benchmark](../tools/session_benchmark.py) warms the model,
  then reports medians for five price changes and five unchanged passes.
  It checks the row total, recalculated addresses and repeated values.
- [Agent page benchmark](../tools/agent_page_benchmark.py) opens each JSON-lines
  runner, sends discovery to exclude startup, reads one first page and ten
  subsequent pages, then replaces a formula and reads again. It checks row
  order, page boundaries and dependencies. Each first and post-edit number
  is one observation. Follow-up latency is the median of ten observations.
- [Rust incremental benchmark](../rust/examples/incremental_benchmark.rs)
  reports microseconds for 25 edits per workload. Each end-to-end sample
  spans application and calculation together. Final values must agree with
  a fresh calculation. [Command latency](../rust/examples/command_latency.rs)
  separately checks seven workloads through the browser command API.

For historical context, see the [original experiment](specs/persistent-graph-spike.md)
and [independent reproduction](performance-spike-reproduction.md). Those reports
cover earlier commits. For the production of executable source, use the
[compiler benchmark guide](compiler-benchmarks.md).
