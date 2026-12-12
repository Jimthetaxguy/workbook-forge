# Workbook Forge codebase insights

Ranked gaps across the Python and Rust engines, shared fixtures, function
catalog, tools, and Formula Lab. Expected values and Excel claims still come
from Microsoft examples, independent arithmetic, or a Desktop observation —
never from either engine (`AGENTS.md`).

**How to regenerate the measured appendix.** Run
`python tools/insights_audit.py --write`. It refreshes
[`insights-audit.generated.md`](insights-audit.generated.md) (module sizes,
paired Python/Rust line counts, catalog-only inventory, skipped families,
missing semantic specs, sparse fixture mentions, doc-mention holes). Parity
probes and Excel-observation items below stay hand-authored: they need a
dual-engine run or Desktop session. `python tools/insights_audit.py --check`
and `python/tests/test_insights_audit.py` keep the appendix current.

**Scope snapshot (from the appendix).** 180 implemented / 341 catalog-only of
521 inventory functions; 2,892 shared fixture cases; 143 semantic specs; every
implemented function is still `evidence_grade: dual_engine` and
`profile_class: unclassified`; zero `excel_observed`.

---

## How to read an insight

| Field | Meaning |
| --- | --- |
| **Evidence** | Where it shows up (paths, formulas, catalog notes). |
| **Impact** | Why it matters for parity, agents, Formula Lab, or export. |
| **Effort** | `S` one focused PR; `M` a small family; `L` a multi-PR theme. |
| **PR slice** | One mergeable change that does not bump `schema_version` / `model_version`. |

Priority bands: **P0** engines disagree or a written profile is self-inconsistent;
**P1** high-value coverage or structural debt that blocks the next product
gates; **P2** useful cleanup or later coverage.

---

## 1. Correctness and parity gaps

These include the open Excel-observation items left after the December 2026
calculation-engine audits (see project notes on PRs #160–#169 and #178–#186).
Nothing here invents an Excel result.

### P0-1 — Fractional character / position arguments disagree

| | |
| --- | --- |
| **Evidence** | `docs/behavior-profiles.md` (character-count rule): Python returns `#VALUE!` for a fractional count/position on `LEFT`, `RIGHT`, `MID`, `SUBSTITUTE`, `FIND`, `SEARCH` (and related whole-number slots); Rust truncates `LEFT` / `RIGHT` / `MID` / `VLOOKUP` column via `as isize` after `to_number` (`rust/src/lib.rs`) and returns `#VALUE!` on the others. Whole binary64 values already agree after PR #178. Python probe: `=LEFT("abcd",2.7)` → `#VALUE!`. Microsoft says the argument is an integer and does not define a fraction. |
| **Impact** | Live Formula Lab (Rust/WASM) and Python SDK can disagree on the same formula string. Blocks any claim of dual-engine conformance for these text helpers. |
| **Effort** | `S` once Excel (or an explicit profile decision) picks truncate-vs-refuse. |
| **PR slice** | Excel Mac observation of the six functions with `.7` args; then one PR that aligns both engines + shared fixtures. Do not guess. |

### P0-2 — `DATE(1900,0,256)` Python 225 / Rust 226

| | |
| --- | --- |
| **Evidence** | Prior dual-engine audit; Python probe returns `225`. ECMA-376 Part 1 §18.17.7.74 vs MS-OI29500 disagree about the 1900 leap day; the rolled day lands in December 1899, outside the usual compatibility path. Fractional `DATE` truncation already aligned (PR #180). |
| **Impact** | Rare but hard correctness bug at the date-system boundary; any workbook that rolls through month 0 near the epoch can diverge. |
| **Effort** | `S`–`M` (observation + one kernel fix in the losing engine). |
| **PR slice** | Observe Excel for `DATE(1900,0,256)` and nearby month-zero rolls; fix the engine that disagrees; add fixtures. Keep serial-0 profile separate. |

### P0-3 — `TEXTAFTER(,"x")` empty-text argument

| | |
| --- | --- |
| **Evidence** | Python returns `''`; Rust returns `#VALUE!` (audit). Catalog `semantic_specs.TEXTAFTER.semantics.empty_text` says "returns empty text". Behavior profiles do not call out the engine split. |
| **Impact** | Written catalog profile conflicts with Rust; agents reading the catalog get the wrong expectation for the browser engine. |
| **Effort** | `S`. |
| **PR slice** | Excel observation of `TEXTAFTER(,"x")` / `TEXTBEFORE(,"x")`; align the losing engine; if Excel matches neither, amend the semantic spec and both engines together. |

### P0-4 — Error cells before a match: `MATCH` / `VLOOKUP` vs `HLOOKUP`

| | |
| --- | --- |
| **Evidence** | `docs/behavior-profiles.md` lookup section: exact `MATCH` / `VLOOKUP` return an error cell reached before a match; `HLOOKUP` skips error cells even on an exact search. Python probes: `=MATCH(2,A1:A3,0)` / `=VLOOKUP(2,A1:B3,2,FALSE)` with `#N/A` in the first lookup cell → `#N/A`; `=HLOOKUP(2,A1:C2,2,FALSE)` with `#N/A` in `A1` → `20`. |
| **Impact** | Same table oriented vertically vs horizontally can produce different error behavior; Microsoft does not document the difference. |
| **Effort** | `S` observation; `M` if Excel forces a behavior change in one family. |
| **PR slice** | Excel matrix for exact/approximate × MATCH/VLOOKUP/HLOOKUP × leading error cell; one PR to unify under the observed rule and update the profile note. |

### P0-5 — Mixed-type approximate `MATCH` / `VLOOKUP`

| | |
| --- | --- |
| **Evidence** | Python `=MATCH(2,A1:A4,1)` with `{1,"x",2,3}` → `#VALUE!` ("not comparable"); Rust skips other-type values (HLOOKUP same-type profile). Homogeneous numeric approximate MATCH agrees (`3`). |
| **Impact** | Common dirty lookup columns diverge between engines. |
| **Effort** | `S` after observation. |
| **PR slice** | Excel observation; align Python or Rust; fixtures for same-type skip vs `#VALUE!`. |

### P0-6 — Financial / coupon / date error precedence

| | |
| --- | --- |
| **Evidence** | `docs/behavior-profiles.md` TVM and depreciation sections mark error precedence as unverified profiles; engine audits still list argument-order disagreements on financial, coupon, and date functions that evaluate/validate in different orders. Scalar math already has an explicit left-to-right profile with fixtures (`scalar-first-error-in-argument-order`, etc.). |
| **Impact** | Silent dual-engine drift on `#NUM!` vs `#VALUE!` vs `#N/A` when several arguments are wrong. |
| **Effort** | `M` (sweep + shared helper). |
| **PR slice** | Differential harness over FV/PV/PMT/IPMT/PPMT/CUM*/COUP*/WORKDAY* with paired errors; adopt the scalar-math precedence helper in both engines; fixtures only where Microsoft or a profile settles the order. |

### P0-7 — Scalar / `INDEX` criteria and scalar-array lookups

| | |
| --- | --- |
| **Evidence** | `docs/behavior-profiles.md`: Rust `=COUNTIF(INDEX(A1:A2,1),1)` → `#VALUE!`, Python → `1`. Audits still note criteria functions given a scalar or `INDEX` range, and `MATCH` / `XMATCH` / `VLOOKUP` / `XLOOKUP` / `INDEX` given scalar arrays, as known differences. |
| **Impact** | Formula Lab (Rust) refuses shapes Python accepts; agent previews can disagree by backend. |
| **Effort** | `M`. |
| **PR slice** | Decide range-vs-scalar acceptance per function family (one PR per family: criteria, then classic lookups, then XLOOKUP/XMATCH); document as profile until Excel-checked. |

### P1-8 — `=""+1` empty-text numeric coercion

| | |
| --- | --- |
| **Evidence** | Both engines return `1` (Python probe). Audits flag this as needing Excel confirmation, not as an engine split. |
| **Impact** | If Excel returns `#VALUE!`, every arithmetic path that treats `""` as 0 is wrong in both engines. |
| **Effort** | `S`. |
| **PR slice** | Excel observation of `=""+1`, `=0+""`, `=--""`; if Excel disagrees, one coercion PR for both engines + fixtures. |

### P1-9 — Zero Excel-observed evidence on 180 functions

| | |
| --- | --- |
| **Evidence** | Appendix: `evidence_grades = {dual_engine: 180}`, `profile_classes = {unclassified: 180}`. Uncommitted Excel 16.113.4 operating-scenario receipt (`CONTEXT.md`, proposed spec 01). |
| **Impact** | Strict export (`strict_evidence=True`) would refuse almost everything; marketing and agent claims cannot say "Excel-compatible". |
| **Effort** | `L` as a program; first slice `S`. |
| **PR slice** | Sanitize and commit the scalar operating-scenario receipt (spec 01); mark the bound cells `excel_observed`; leave function-wide grades for follow-ups. |

### P1-10 — Formula Lab: no spill projection, no MCP bridge

| | |
| --- | --- |
| **Evidence** | `CONTEXT.md`, `docs/specs/univer-spike.md`, `web/univer-spike/FLOWS.md`: array results preview in a side panel only; cut / Paste Special / date fill / structural edits refused; no MCP host bridge. `acceptance.spec.ts` is 3,707 lines and is the de-facto product spec for the UI. |
| **Impact** | Blocks red-flag Spec 2 (export parity with spill) and any agent-in-browser story. |
| **Effort** | Spill `L` (spec 14); MCP companion separate `L`. |
| **PR slice** | Keep Formula Lab honest: document remaining refusals in `FLOWS.md` / README entry; next code PR only after spec 14 link 1–3 decisions. Do not imply general spreadsheet completeness. |

---

## 2. Unimplemented catalog functions (value rank)

341 catalog-only names. **Skipped families** (still catalog-only after circular
trigonometry) from the appendix:

| Family | Names |
| --- | --- |
| Hyperbolic | `SINH`, `COSH`, `TANH`, `ASINH`, `ACOSH`, `ATANH` |
| Reciprocal trig | `COT`, `CSC`, `SEC`, `ACOT`, `COTH`, `CSCH`, `SECH`, `ACOTH` |
| Base conversion | `BASE`, `DECIMAL` |
| Bitwise | `BITAND`, `BITOR`, `BITXOR`, `BITLSHIFT`, `BITRSHIFT` |
| Type / info | `TYPE`, `N`, `T`, `ERROR.TYPE`, `ISNONTEXT` |

Catalog-only by category (appendix): Statistical 87, Engineering 54,
Compatibility 37, Math 34, Financial 28, Text 28, Lookup 25, Information 12,
Database 12, Logical 8, Cube 7, …

### Ranked implementation batches

| Rank | Batch | Why | Effort | PR slice |
| ---: | --- | --- | --- | --- |
| 1 | **Type / info:** `TYPE`, `N`, `T`, `ERROR.TYPE`, `ISNONTEXT` | Tiny scalar kernels; unlock agent introspection and `IS*` completeness (`ISNONTEXT` pairs with existing `ISTEXT`). | `S` | One dual-engine PR + Microsoft-example fixtures + semantic specs. |
| 2 | **Grid identity:** `ROW`, `COLUMN`, `ADDRESS`, `AREAS` | Near-universal in authored workbooks; Formula Lab and source compiler hit them often as unsupported. | `M` | `ROW`/`COLUMN` first (reference and omitted-arg forms); `ADDRESS` second. |
| 3 | **Text formatting / cleanup:** `TEXT`, `FIXED`, `CLEAN`, `TRIM`-adjacent `T`, `UNICHAR`, `UNICODE`, `NUMBERVALUE` | Completes text family used in finance models; `TEXT` needs a bounded format subset (profile). | `M`–`L` | Start with `CLEAN`/`UNICHAR`/`UNICODE`/`T`; isolate `TEXT` formats in a follow-up. |
| 4 | **Array shaping (pre-spill):** `TRANSPOSE`, `TOCOL`, `TOROW`, `HSTACK`, `VSTACK` (if inventoried), `CHOOSECOLS`, `CHOOSEROWS`, `TAKE`, `DROP`, `EXPAND` | Returns `ArrayValue` without worksheet spill; unblocks Formula Lab preview usefulness and spec 14 prep. | `L` | One shaping primitive per PR; shared shape fixtures; still no spill placement. |
| 5 | **Bitwise + BASE/DECIMAL** | Small, deterministic, good dual-engine tests; Engineering without BESSEL/complex cost. | `S`–`M` | Bitwise five-pack PR; `BASE`/`DECIMAL` PR. |
| 6 | **Hyperbolic + reciprocal trig** | Natural sequel to `SIN`/`COS`/… already shipped; Microsoft pages + identity fixtures. | `M` | Two PRs (hyperbolic, then reciprocal); reuse circular-trig evidence pattern. |
| 7 | **Simple financial leftovers:** `EFFECT`, `NOMINAL`, `RRI`, `PDURATION`, `FVSCHEDULE`, `DOLLARDE`, `DOLLARFR`, `ISPMT` | Closed forms; matches existing TVM style. | `M` | One cash-rate PR; leave odd/price/yield for later. |
| 8 | **Compatibility aliases** (37) | Mostly renames of Statistical modern names not yet implemented — **do not** add aliases before the modern function. | — | Track only; implement modern Statistical first when prioritized. |
| 9 | **Statistical distributions / forecast** (87) | High Excel surface, high numeric-profile risk, low agent urgency vs lookups/text. | `L` | Defer until Excel observation capacity exists. |
| 10 | **Engineering complex / BESSEL / CONVERT**, Database, Cube, Web, LAMBDA family | Large surface or host-dependent (`HYPERLINK`, `STOCKHISTORY`, `CUBE*`, `LAMBDA`/`MAP`/…). | `L` / never for some | Explicit refuse with typed reason remains correct. |

---

## 3. Code bloat, duplication, and Python/Rust drift

Measured sizes: [`insights-audit.generated.md`](insights-audit.generated.md).

### P1-B1 — Evaluator monoliths

| | |
| --- | --- |
| **Evidence** | `python/workbook_forge/__init__.py` **7,517** lines; `rust/src/lib.rs` **9,720** lines. Rust batch-1 math lives in `rust/src/worksheet_functions.rs` (**1,300**); Python has no twin module (paired audit lists `worksheet_functions.py` missing). |
| **Impact** | Review cost, merge conflicts, and asymmetric refactors (Rust splits, Python does not). |
| **Effort** | `L` as a program; first move `S`–`M`. |
| **PR slice** | Extract Python text + lookup helpers to `python/workbook_forge/worksheet_functions.py` mirroring Rust; no behavior change; keep public imports stable. |

### P1-B2 — Toolkit / XLSX twins oversized and skewed

| | |
| --- | --- |
| **Evidence** | Paired sizes: `xlsx.py` 1,275 vs `xlsx.rs` 3,768 (ratio 0.34); `python_engine.py` 973 vs `toolkit.rs` 3,743 (0.26); `agent.py` 510 vs `agent.rs` 1,311 (0.39). Rust carries browser/event-log concerns beside toolkit code (`event_log.rs` 1,234, `browser_contract.rs` 1,316, `wasm.rs` 429). |
| **Impact** | Drift risk on import/export refusal codes and agent parity; hard to see which lane owns a rule. |
| **Effort** | `M` per vertical slice. |
| **PR slice** | Split Rust `xlsx.rs` along already-named seams (generate / preserve-patch / bytes API) without changing behavior; mirror any shared refusal table in a single documented list. |

### P2-B3 — Source-compiler runtime copies

| | |
| --- | --- |
| **Evidence** | `source_runtime_v2.py` … `v6.py` total **1,645** lines beside `source_graph.py` (**812**). Appendix: `source_runtime_v3` / `v4` unmentioned in human docs. |
| **Status** | Since #204, profiles 3–6 are stored as udiff layers (`source_runtime_v{3..6}.{py,rs}.udiff`) over `source_runtime_v2.{py,rs}`; only v2 remains a full module, so the counts above describe the tree before #204. |
| **Impact** | Profile fixes must be repeated; dead narrative surface. |
| **Effort** | `M`. |
| **PR slice** | Document the version matrix in `docs/source-graph-v6.md` (pointer table); later PR collapses shared lowering helpers. Do not delete a profile runtime without compiler tests. |

### P2-B4 — Formula Lab acceptance spec as mega-module

| | |
| --- | --- |
| **Evidence** | `web/univer-spike/tests/acceptance.spec.ts` **3,707** lines; `adapter.ts` **1,369**. |
| **Impact** | Slow UI reviews; FLOWS.md ↔ test mapping is the only index. |
| **Effort** | `M`. |
| **PR slice** | Split Playwright file by flow group matching `FLOWS.md` sections (edit/export, touch, fill/clipboard). |

### P2-B5 — Duplicated coercion / whole-number helpers

| | |
| --- | --- |
| **Evidence** | Python `_whole_number` / `_number` in `__init__.py`; Rust mixes `to_number` + `as isize` truncation with separate exact-integer helpers. Financial and scalar-math precedence rules are re-stated per family in prose and code. |
| **Impact** | Root cause of P0-1 and P0-6. |
| **Effort** | `M`. |
| **PR slice** | After Excel decides P0-1, introduce one shared "Excel integer argument" helper per language used by text, lookup, and INDEX area. |

---

## 4. Documentation holes

### P1-D1 — 37 implemented functions lack `semantic_specs`

| | |
| --- | --- |
| **Evidence** | Appendix list includes core surface: `SUM`, `ABS`, `LEFT`, `RIGHT`, `MID`, `FIND`, `SEARCH`, `SUBSTITUTE`, `INDEX`, `MATCH`, `VLOOKUP`, `XLOOKUP`, `XMATCH`, `TEXTJOIN`, volatiles, etc. |
| **Impact** | Catalog claims conformance without the argument/limit contract used for newer batches. |
| **Effort** | `M`. |
| **PR slice** | Backfill semantic specs for text + lookup cores first (no evaluator change); follow with aggregates and volatiles. |

### P1-D2 — Evidence / profile classification unused in practice

| | |
| --- | --- |
| **Evidence** | All 180 functions `dual_engine` + `unclassified`. `docs/evidence-grades.md` describes grades the catalog never applies. |
| **Impact** | Strict export gate and reviewer tooling have nothing to rank. |
| **Effort** | `S` for a pilot set. |
| **PR slice** | Classify a small semantic set (`SUM`, `IF`, `DATE`, text helpers) as `semantic` vs `cosmetic`; attach `excel_observed` only with a committed receipt. |

### P2-D3 — Public export / module mention gaps

| | |
| --- | --- |
| **Evidence** | Appendix: `__all__` exports `FormulaAnalysis`, `FormulaReference`, `DefinedName`, `DefinedNames` absent from README/docs prose; modules `source_runtime_v3` / `v4` undocumented (those modules no longer exist after #204; the appendix now lists no unmentioned modules). |
| **Impact** | Agents and humans discover APIs only by reading source. |
| **Effort** | `S`. |
| **PR slice** | Cross-link those exports from `docs/defined-names.md` / `docs/primitives.md`; add a one-line runtime-version pointer in the source-graph docs. |

### P2-D4 — CONTEXT / README count drift risk

| | |
| --- | --- |
| **Evidence** | Historical audits already found CONTEXT fixture counts lagging merges. Counts now match 180 / 341 / 2,892 / 143, but nothing fails a PR when they drift. |
| **Impact** | Agents read stale coverage claims. |
| **Effort** | `S`. |
| **PR slice** | Extend `tools/insights_audit.py` (or a tiny `test_context_counts.py`) to assert README status table numbers against the catalog/fixtures. |

### P2-D5 — Proposed-spec vs shipped behavior

| | |
| --- | --- |
| **Evidence** | Specs 09 steps 2+ unstarted; typed bindings still refused on `workbook-forge calculate --bindings` (`README.md`); spill contract is proposed spec 14. |
| **Impact** | Contributors confuse proposals with accepted contracts (`docs/specs/proposed/README.md` already warns). |
| **Effort** | `S`. |
| **PR slice** | Add a one-row "shipped vs proposed" table to `docs/specs/proposed/README.md` pointing at CalculationSession / convert edges already on `main`. |

---

## Suggested PR sequence (actionable roadmap)

1. **Excel observation pack** for P0-1…P0-5 and P1-8 (Mac session; sanitize receipts).
2. **Parity fix PRs** — one concern each: fractional integers; DATE epoch roll; TEXTAFTER empty; lookup error-cell policy; mixed-type approximate match.
3. **Type/info function batch** (rank 1 unimplemented).
4. **Semantic-spec backfill** for text/lookup cores (docs-only).
5. **Python `worksheet_functions` extract** (behavior-neutral).
6. **ROW/COLUMN/ADDRESS** batch.
7. **Insights count guard** wired to README/CONTEXT figures.
8. **Array shaping** only after observation capacity and spec 14 decisions.

---

## Out of scope for this report

- Bumping `schema_version` or `model_version` (needs James / G-A migration steps).
- Committing machine-local Excel receipts without `tools/sanitize_receipt.py`.
- Implementing LAMBDA/Cube/Stock or copying non-permissive reference code.
- Merging this branch (James merges).

## Related documents

- [`insights-audit.generated.md`](insights-audit.generated.md) — reproducible measurements
- [`behavior-profiles.md`](behavior-profiles.md) — family profiles and known engine notes
- [`evidence-grades.md`](evidence-grades.md) — grade vocabulary
- [`specs/proposed/README.md`](specs/proposed/README.md) — next-work order and open gates
- [`../web/univer-spike/FLOWS.md`](../web/univer-spike/FLOWS.md) — Formula Lab flows
