---
author: Cursor cloud agent
created: 2026-12-13
type: performance-reproduction
status: docs + graduation PR1 in progress (persistent dependency graph)
branches:
  main: 3ac616be71abccbb409b4a9033b15b5e8e390cca
  spike: 9c913f9f82f47b8fabd4e11a8e1ae2b9a1997f69
  spike_base: 79b3db2e06109978a18337e6a85f6084dfbb54d9
summary: "Independent reproduction of spike/persistent-graph latency claims against current main. Direction and order of magnitude confirmed; absolute main numbers are higher on this host than the spike report's 79b3db2 baseline. Correctness checks passed with zero incremental/full divergence. Graduation split into four stacked PRs is proposed; not implemented here."
---

# Persistent-graph spike — independent reproduction

Source report: `docs/specs/persistent-graph-spike.md` on
`origin/spike/persistent-graph`. This document records a fresh measurement of
**current main** versus that spike tip, correctness checks, and a graduation
plan. No spike code is merged here.

## Headline numbers (this reproduction)

Better of two consecutive release runs on the same host (same method as the
spike report). Absolute milliseconds differ from the spike’s published table
because the host and the main tip differ; **ratios** are what matter.

| Path | Workload | main p50 | spike p50 | ≈speedup |
|---|---|---:|---:|---:|
| command | grid 10k, edit one row | 73.45 ms | 0.03 ms | ~2400× |
| command | grid 50k, edit one row | 399.84 ms | 0.04 ms | ~10000× |
| command | financial 15k cells, edit one row | 208.39 ms | 0.04 ms | ~5200× |
| legacy (`realtime_latency`) | financial 3000 rows (~18k cells), edit one row | 253.1 ms | 3.2 ms | ~79× |
| legacy | chain 50k, edit head | 698.3 ms | 245.9 ms | ~2.8× |
| legacy | chain 10k, edit tail | 77.7 ms | 1.1 ms | ~71× |

Spike report’s cited examples (against main `79b3db2` on their machine) were
40.3→0.02 ms (10k grid command), 146.1→1.3 ms (18k financial legacy), and
353.6→106.1 ms (50k chain-head legacy). This run reproduces the same qualitative
gains; small-edit command path remains sub-0.1 ms on spike.

## Hardware and environment

| Item | Value |
|---|---|
| When | 2026-12-13 23:51–23:54 America/New_York |
| Host | Linux 6.12.115+, KVM guest |
| CPU | 4× Intel Xeon (family 6 model 207), 1 thread/core, 2400 MHz (reported), BogoMIPS 4800 |
| Caches | L1d 192 KiB, L1i 128 KiB, L2 8 MiB, L3 320 MiB |
| RAM | 15 GiB (≈4–5 GiB available during runs; no swap) |
| Toolchain | `rustc 1.88.0 (6b00bc388 2025-06-23)`, `cargo 1.88.0` |
| Profile | `--release` |
| Target dirs | `CARGO_TARGET_DIR` under each worktree (`…/main/rust/target`, `…/spike/rust/target`) — never shared, nothing gitignored deleted |

Worktrees:

- main: `/tmp/wf-worktrees/main` @ `3ac616b` (`Add simple financial leftovers…`)
- spike: `/tmp/wf-worktrees/spike` @ `9c913f9` (`Spike: report the second pass…`)

`origin/main` later moved to `9b701e0` (UI/docs only; `git diff 3ac616b..9b701e0 -- rust/` empty). Latency figures above are for `3ac616b`.

Spike merge-base with main: `79b3db2` (325 commits behind the benched main tip).

## Exact commands

```bash
git fetch origin main spike/persistent-graph
git worktree add /tmp/wf-worktrees/main origin/main   # resolved to 3ac616b at bench time
git worktree add /tmp/wf-worktrees/spike origin/spike/persistent-graph

# command_latency exists only on the spike; copy the harness onto main for a
# fair API-path comparison (no spike session logic).
cp /tmp/wf-worktrees/spike/rust/examples/command_latency.rs \
   /tmp/wf-worktrees/main/rust/examples/command_latency.rs

# Main
cd /tmp/wf-worktrees/main/rust
export CARGO_TARGET_DIR="$PWD/target"
cargo run --release --example command_latency
cargo run --release --example command_latency   # second run
cargo run --release --example realtime_latency -- 'chain 10000, edit tail'
cargo run --release --example realtime_latency -- 'financial 3000 rows, edit one row'
cargo run --release --example realtime_latency -- 'chain 50000, edit head'
# …repeat the three realtime filters for run 2

# Spike (same sequence)
cd /tmp/wf-worktrees/spike/rust
export CARGO_TARGET_DIR="$PWD/target"
cargo run --release --example command_latency
cargo run --release --example command_latency
cargo run --release --example realtime_latency -- 'chain 10000, edit tail'
cargo run --release --example realtime_latency -- 'financial 3000 rows, edit one row'
cargo run --release --example realtime_latency -- 'chain 50000, edit head'
# …repeat realtime for run 2

# Correctness on spike
cargo test --locked
cargo test --locked --test incremental_delta
cargo test --locked persistent_graph_and_incremental_reports_match_full_rebuilds
cargo test --locked shared_golden_formula_cases --lib
```

## Browser command path (`command_latency`)

One `set_cells` envelope through `CommandSession::apply_and_calculate` on an
imported workbook (apply → calculate → diff → log → respond). Twenty-five timed
commands after a priming command; table shows **better** of two p50s.

| Workload | Cells | Eval | main p50 / p95 (run1, run2) | spike p50 / p95 (run1, run2) | best main → best spike |
|---|---:|---:|---|---|---|
| chain 10k, edit tail | 10000 | 1 | 83.26/85.09 ; 85.85/88.38 | 0.03/0.12 ; 0.02/0.03 | 83.26 → **0.02** ms |
| chain 10k, edit head | 10000 | 9999 | 162.6/167.66 ; 152.8/159.97 | 68.71/108.61 ; 71.51/73.9 | 152.8 → **68.71** ms |
| grid 10k, edit one row | 10000 | 3 | 76.17/78.87 ; 73.45/76.01 | 0.03/0.05 ; 0.04/0.05 | 73.45 → **0.03** ms |
| financial 2.5k rows (15k), edit one row | 15023 | 3 | 216.85/245.28 ; 208.39/212.8 | 0.04/0.06 ; 0.04/0.05 | 208.39 → **0.04** ms |
| financial 2.5k rows, edit growth | 15023 | 7500 | 272.99/290.95 ; 269.58/272.86 | 53.28/53.76 ; 54.58/56.31 | 269.58 → **53.28** ms |
| grid 50k, edit one row | 50000 | 3 | 444.21/644.53 ; 399.84/407.41 | 0.04/0.05 ; 0.04/0.05 | 399.84 → **0.04** ms |
| chain 50k, edit tail | 50000 | 1 | 461.92/496.44 ; 457.97/488.77 | 0.03/0.05 ; 0.03/0.05 | 457.97 → **0.03** ms |

Compared with the spike report’s command table (main `79b3db2`): this host’s
main is roughly 1.8–2.3× slower on small edits and ~2× slower on 50k workloads;
spike small-edit numbers stay at tens of microseconds. Large-invalidation edits
(chain head / growth) still improve, but remain dominated by evaluator work.

## Legacy path (`realtime_latency`)

`apply_edits_envelope` → `ImportedWorkbook::calculate(1)` →
`serde_json::to_string(report)`. Better of two **total** p50s.

| Workload | Cells | Eval | main total p50 | spike total p50 |
|---|---:|---:|---:|---:|
| chain 10000, edit tail A9990 | 10000 | 10 | **77.7** ms (77.9 / 77.7) | **1.1** ms (1.1 / 1.1) |
| financial 3000 rows, edit one row | 18024 | 4 | **253.1** ms (253.1 / 256.6) | **3.2** ms (3.2 / 3.2) |
| chain 50000, edit head A1 | 50000 | 49999 | **698.3** ms (698.3 / 701.2) | **245.9** ms (245.9 / 254.9) |

Spike report: 39.4→0.4, 146.1→1.3, 353.6→106.1 ms. Same shape: small dirty sets
collapse; head-of-chain remains O(evaluated cells) plus full-report serialize on
the legacy path.

## Correctness (zero divergence)

| Check | Result |
|---|---|
| `cargo test --locked` on spike | **172 passed**, 1 ignored, 0 failed (matches spike report) |
| `incremental_delta_matches_the_full_diff_and_full_calculations` | **ok** (incremental command delta ≡ full-diff wrapper ≡ full calc) |
| `persistent_graph_and_incremental_reports_match_full_rebuilds` | **ok** (session ≡ forced full rebuild/validation) |
| `shared_golden_formula_cases` on spike | **ok** (1,572 cases in spike’s `fixtures/formula-cases.jsonl`) |
| `shared_golden_formula_cases` on main | **ok** (3,244 cases on current main) |
| Fixture ID overlap | all **1,572** spike case IDs ⊆ main’s fixture set (0 spike-only IDs) |
| `command_latency` post-condition | each workload asserts imported `calculate` values ≡ fresh `calculate(&snapshot)` |

No correctness regressions observed for the spike’s shared fixtures or for its
incremental-vs-full equivalence suite. Spike does not carry main’s newer 1,672
fixture rows (branch is based on `79b3db2`); those are out of scope for this
spike tip.

## What the wins buy

- **Small dirty sets** (one-row grid / tail-of-chain / local financial row):
  command path drops from tens–hundreds of ms to ~0.02–0.04 ms once whole-workbook
  validate/copy/diff work is gone.
- **Large dirty sets** (edit head of a long chain): remaining cost is evaluator
  work on the invalidated subgraph; session overhead is no longer the dominant
  term on the command path.
- **Legacy `calculateJson`**: still pays a full report copy + serialize
  (~0.6–5 ms here on small edits; tens of ms on 50k head), which is why legacy
  totals stay above the command path.

## Graduation plan (do not implement in this PR)

Split the spike into **four stacked, independently reviewable PRs**, ordered by
**dependency → value → risk**. Each spike commit already carries focused tests;
carry those forward. Rebase onto current main (large gap since `79b3db2`).

### PR1 — Persistent dependency graph (foundation)

- **From:** `1c4f556` — keep `Graph` across edits; `Graph::update`; dirty-subgraph
  recalculation; shared `cell_precedents` with full build.
- **Value:** unlocks every later win; alone cuts large-workbook rebuild cost
  (spike’s intermediate: 50k one-row command ~211→58 ms on their host).
- **Risk:** medium — graph/limit/rollback correctness. Mitigate with the
  existing equivalence test and limit-rollback cases.
- **Ship without:** validation shortcuts, Arc model, delta APIs.

### PR2 — Incremental validation

- **From:** `d9a5f01` — `validate_edited` for edited cells + populated-cell /
  binding checks; fall back to full validation on failure.
- **Value:** removes a duplicated O(n) validate on every `apply` (spike
  intermediate ~58→45 ms on 50k one-row).
- **Risk:** low–medium — error-message parity on the fallback path must stay
  identical to full validation.
- **Depends on:** PR1 (session already owns a live graph/model).

### PR3 — Arc-shared workbook model

- **From:** `c898166` — `Arc<WorkbookModel>`, `Arc::make_mut` edit-in-place,
  per-cell undo restore on rejection.
- **Value:** stops cloning the whole model on every calculate/apply handoff
  (spike intermediate ~45→39 ms); required for cheap incremental publish.
- **Risk:** medium — atomicity under rejection/revision conflict; panic-under-lock
  recovery tests must stay green.
- **Depends on:** PR1–PR2.

### PR4 — Changed-only calculation publish + command deltas (largest latency win)

- **From:** `c85269b` + `4aaa3cc` — `CalculationUpdate` / `calculate_changes`,
  in-place publish, `ReportsChanges`, command path diffs only listed cells
  (`incremental_delta` tests).
- **Value:** highest user-visible win for Formula Lab / browser loop (50k
  one-row command → ~0.02–0.04 ms in both the spike report and this
  reproduction).
- **Risk:** highest — public session/browser contract, event-log shape,
  concurrency caveat (single-threaded worker OK; concurrent writers need a
  policy). Keep `calculate()` full-report behavior unchanged in this PR unless
  James explicitly wants a delta `calculateJson`.
- **Depends on:** PR1–PR3.

### Ordering rationale (value vs risk)

| Order | PR | Value if shipped alone | Risk | Why this slot |
|---|---|---|---|---|
| 1 | Graph | High structural; moderate latency alone | Medium | Necessary substrate; reviewable in isolation |
| 2 | Incremental validation | Clear O(n) removal | Lower | Cheap follow-on; tight tests |
| 3 | Arc model | Enables PR4; modest alone | Medium | Ownership change before delta APIs |
| 4 | Changes + command path | **Max latency** for small edits | Highest | Land last so contract review sees a complete substrate |

Do **not** ship PR4 without PR1–PR3. Optional follow-ups (separate decisions):
delta form for `calculateJson`; Python session parity; maintaining closures when
output bindings are present.

## Out of scope / not done here

- Graduation PRs 2–4 (incremental validation, Arc model, changed-only publish)
  are not implemented in the reproduction doc PR.
- Full spike branch merge is still out of scope; ship graph-only first.

## Graduation progress

- **PR1 (persistent dependency graph):** see the follow-on PR that ports
  `Graph::update`, session-kept graph, and dirty-subgraph calculate from
  spike commit `1c4f556`, adapted to current main (defined names, volatile,
  `PassOutcome`).
