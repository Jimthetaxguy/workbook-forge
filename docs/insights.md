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

**Scope snapshot (from the appendix).** 249 implemented / 272 catalog-only of
521 inventory functions; 3,374 shared fixture cases; 249 semantic specs; every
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

### P0-1 — Fractional character / position arguments ~~disagree~~ (closed)

| | |
| --- | --- |
| **Status** | Closed: both engines return `#VALUE!` for a fractional character count, position, occurrence, or `VLOOKUP` column. Shared fixtures `*-fractional-*-refused-profile`. Profile: Microsoft documents an integer and does not define a fraction, so refuse rather than truncate (`REPT`/`REPLACE`/`INDEX` positions still truncate where already settled). |
| **Evidence** | Was: Rust truncated `LEFT`/`RIGHT`/`MID`/`VLOOKUP` column. Now: Rust `to_whole_number`; Python already refused. |

### P0-2 — `DATE(1900,0,256)` ~~Python 225 / Rust 226~~ (closed)

| | |
| --- | --- |
| **Status** | Closed: both engines return `225`. Independent arithmetic from Microsoft serial 1 = 1900-01-01 with month-0 → December 1899 and the 1900 leap-day offset in serial space (`DATE(1900,0,31)=0`, `DATE(1900,0,32)=1`). Rust `date_value` now applies the pre-March-1900 serial adjustment for year &lt; 1900 as well. |
| **Evidence** | Fixtures `date-month-zero-day-*`. |

### P0-3 — `TEXTAFTER(,"x")` empty-text argument ~~(closed)~~

| | |
| --- | --- |
| **Status** | Closed: omitted or empty text returns empty text in both engines (catalog `empty_text` profile). Rust treated `Expr::Missing` as `#VALUE!`; it now coerces omitted text/delimiter to blank empty text. |
| **Evidence** | Fixtures `textafter-omitted-text-empty-profile`, `textafter-empty-text-literal-profile`, `textbefore-omitted-text-empty-profile`. |

### P0-4 — Error cells before a match: `MATCH` / `VLOOKUP` vs `HLOOKUP` ~~(closed)~~

| | |
| --- | --- |
| **Status** | Closed: exact `MATCH`, `VLOOKUP` and `HLOOKUP` all return a leading error cell; approximate modes still skip errors. |
| **Evidence** | Fixtures `*-exact-leading-error-cell-profile`. Approximate skip fixture `hlookup-error-in-first-row-skipped-profile` unchanged. |

### P0-5 — Mixed-type approximate `MATCH` / `VLOOKUP` ~~(closed)~~

| | |
| --- | --- |
| **Status** | Closed: both engines skip other-type values in approximate `MATCH`/`VLOOKUP`, matching the HLOOKUP same-type profile. |
| **Evidence** | Fixtures `match-approximate-mixed-type-skips-profile`, `vlookup-approximate-mixed-type-skips-profile`. |

### P0-6 — Financial / coupon / date error precedence

| | |
| --- | --- |
| **Evidence** | `docs/behavior-profiles.md` TVM and depreciation sections mark error precedence as unverified profiles; engine audits still list argument-order disagreements on financial, coupon, and date functions that evaluate/validate in different orders. Scalar math already has an explicit left-to-right profile with fixtures (`scalar-first-error-in-argument-order`, etc.). |
| **Impact** | Silent dual-engine drift on `#NUM!` vs `#VALUE!` vs `#N/A` when several arguments are wrong. |
| **Effort** | `M` (sweep + shared helper). |
| **PR slice** | Differential harness over FV/PV/PMT/IPMT/PPMT/CUM*/COUP*/WORKDAY* with paired errors; adopt the scalar-math precedence helper in both engines; fixtures only where Microsoft or a profile settles the order. |

### P0-7 — Scalar / `INDEX` criteria and scalar-array lookups ~~(criteria INDEX closed)~~

| | |
| --- | --- |
| **Status** | Criteria slice closed: Rust `criteria_grid` accepts `INDEX`/`OFFSET` (and other `returns_reference` expressions) as a one-cell criteria range, matching Python and Microsoft's INDEX reference form. `=COUNTIF(INDEX(A1:A2,1),1)` with `A1=1` is `1` in both engines. Typed-literal criteria ranges (`=COUNTIF(1,1)`) stay Rust `#VALUE!` / Python wrap; HLOOKUP still refuses one-cell INDEX as table. Remaining: classic lookups and XLOOKUP/XMATCH given scalar arrays. |
| **Evidence** | Was: Rust `#VALUE!` for INDEX criteria. Now: Rust unit test `index_one_cell_is_a_criteria_range`; `docs/behavior-profiles.md`. |
| **Impact** | Formula Lab (Rust) and Python SDK agree on INDEX-as-criteria; remaining scalar-array lookup gaps can still disagree by backend. |
| **Effort** | Remaining `M`. |
| **PR slice** | Next: classic lookups, then XLOOKUP/XMATCH scalar-array acceptance; document as profile until Excel-checked. |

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
| **Evidence** | `CONTEXT.md`, `docs/specs/univer-spike.md`, `web/univer-spike/FLOWS.md`: array results preview in a side panel only; cut / Paste Special / date fill / structural edits refused; no MCP host bridge. Acceptance Playwright coverage is split by FLOWS.md groups (`edit-export`, `fill-clipboard`, `touch`, helpers). |
| **Impact** | Blocks red-flag Spec 2 (export parity with spill) and any agent-in-browser story. |
| **Effort** | Spill `L` (spec 14); MCP companion separate `L`. |
| **PR slice** | Keep Formula Lab honest: document remaining refusals in `FLOWS.md` / README entry; next code PR only after spec 14 link 1–3 decisions. Do not imply general spreadsheet completeness. |

---

## 2. Unimplemented catalog functions (value rank)

272 catalog-only names. **Skipped families** from the appendix: (none). Rank 6
reciprocal trigonometry and rank 7 simple financial leftovers
(`EFFECT`/`NOMINAL`/`RRI`/`PDURATION`/`FVSCHEDULE`/`DOLLARDE`/`DOLLARFR`/`ISPMT`)
shipped 2026-12-13 / 2026-12-14. Rank 3 ledger text formats
(`TEXT`/`FIXED`/`NUMBERVALUE`/`DOLLAR`) plus `CEILING.PRECISE`/`FLOOR.PRECISE`/
`ISO.CEILING` shipped 2026-12-14. Rank 4 array shaping shipped 2026-12-14.
Discount/maturity securities (`TBILL*`/`DISC`/`INTRATE`/`RECEIVED`/`PRICEDISC`/
`YIELDDISC`/`PRICEMAT`/`YIELDMAT`) shipped 2026-12-14 as the first closed-form
slice of the deferred bond/price family.

Catalog-only by category (appendix): Statistical 87, Engineering 49,
Compatibility 37, Financial 20, Text 20, Math 15, Lookup 10, Information 8,
Database 12, Logical 8, Cube 7, …

### Ranked implementation batches

| Rank | Batch | Why | Effort | PR slice |
| ---: | --- | --- | --- | --- |
| 1 | **Type / info:** `TYPE`, `N`, `T`, `ERROR.TYPE`, `ISNONTEXT` | Tiny scalar kernels; unlock agent introspection and `IS*` completeness (`ISNONTEXT` pairs with existing `ISTEXT`). | `S` | One dual-engine PR + Microsoft-example fixtures + semantic specs. |
| 2 | **Grid identity:** `ROW`, `COLUMN`, `ADDRESS`, `AREAS` | Near-universal in authored workbooks. `ROW`/`COLUMN`/`ADDRESS` landed in #213; `AREAS` and `OFFSET` shipped 2026-12-13. | `M` | Closed for this slice. Remaining lookup/reference catalog-only names are a later batch. |
| 3 | **Text formatting / cleanup:** `TEXT`, `FIXED`, `CLEAN`, `TRIM`-adjacent `T`, `UNICHAR`, `UNICODE`, `NUMBERVALUE` | Completes text family used in finance models; `TEXT` needs a bounded format subset (profile). | `M`–`L` | Closed 2026-12-14 for the ledger subset: `TEXT`/`FIXED`/`NUMBERVALUE`/`DOLLAR` plus `CEILING.PRECISE`/`FLOOR.PRECISE`/`ISO.CEILING`. Follow-up deepened `TEXT` with `mmm`/`dddd`, mixed `0`/`#` trim and Microsoft `# ?/?` fractions; scientific and AM/PM remain refused. |
| 4 | **Array shaping (pre-spill):** `TRANSPOSE`, `TOCOL`, `TOROW`, `HSTACK`, `VSTACK`, `CHOOSECOLS`, `CHOOSEROWS`, `TAKE`, `DROP`, `EXPAND` | Returns `ArrayValue` without worksheet spill; unblocks Formula Lab preview usefulness and spec 14 prep. | `L` | Closed 2026-12-14 for the ten-function shaping family. `WRAPCOLS`/`WRAPROWS`/`SORTBY`/`TRIMRANGE` remain catalog-only; still no spill placement. |
| 5 | **Bitwise + BASE/DECIMAL** | Small, deterministic, good dual-engine tests; Engineering without BESSEL/complex cost. | `S`–`M` | Bitwise five-pack PR; `BASE`/`DECIMAL` PR. |
| 6 | **Hyperbolic + reciprocal trig** | Natural sequel to `SIN`/`COS`/… already shipped; Microsoft pages + identity fixtures. | `M` | Closed: hyperbolic shipped 2026-12-13; reciprocal (`COT`/`CSC`/`SEC`/`ACOT`/`COTH`/`CSCH`/`SECH`/`ACOTH`) shipped 2026-12-13. |
| 7 | **Simple financial leftovers:** `EFFECT`, `NOMINAL`, `RRI`, `PDURATION`, `FVSCHEDULE`, `DOLLARDE`, `DOLLARFR`, `ISPMT` | Closed forms; matches existing TVM style. | `M` | Closed 2026-12-14. Discount/maturity securities (`TBILL*`/`DISC`/`INTRATE`/`RECEIVED`/`PRICE*DISC`/`YIELD*DISC`/`PRICEMAT`/`YIELDMAT`) shipped 2026-12-14. Leave coupon `PRICE`/`YIELD`/`DURATION` and odd first/last for later. |
| 8 | **Compatibility aliases** (37) | Mostly renames of Statistical modern names not yet implemented — **do not** add aliases before the modern function. | — | Track only; implement modern Statistical first when prioritized. |
| 9 | **Statistical distributions / forecast** (87) | High Excel surface, high numeric-profile risk, low agent urgency vs lookups/text. | `L` | Defer until Excel observation capacity exists. |
| 10 | **Engineering complex / BESSEL / CONVERT**, Database, Cube, Web, LAMBDA family | Large surface or host-dependent (`HYPERLINK`, `STOCKHISTORY`, `CUBE*`, `LAMBDA`/`MAP`/…). | `L` / never for some | Explicit refuse with typed reason remains correct. |

---

## 3. Code bloat, duplication, and Python/Rust drift

Measured sizes: [`insights-audit.generated.md`](insights-audit.generated.md).

### P1-B1 — Evaluator monoliths ~~(text/lookup extract landed)~~

| | |
| --- | --- |
| **Status** | Second extract: Python aggregates/stat (`PRODUCT`…`SUMPRODUCT`) and iterative cash-flow (`NPV`…`MIRR`) join text/lookup/type-info/simple-financial in `python/workbook_forge/worksheet_functions.py`. Rust `eval_call` also peels `SUM`/`AVERAGE`/`COUNT`/`COUNTBLANK`/`AND`/`OR` into `rust/src/worksheet_functions.rs` (alongside the earlier clock/trunc/type-info peels). Paired audit lists both modules. Remaining debt: Python scalar math and XOR still in `__init__.py`; Rust `lib.rs` still holds the large positional text/date/lookup and TVM/depreciation tails. |
| **Evidence** | Appendix paired sizes for `__init__.py`/`lib.rs` and `worksheet_functions.py`/`worksheet_functions.rs`. |
| **Impact** | Review cost and merge conflicts drop for aggregate/cash-flow and core SUM/COUNT edits; further family extracts still needed. |
| **Effort** | Remaining program `M`–`L`. |
| **PR slice** | Next: move Python scalar math (including reciprocal trig) + XOR into `worksheet_functions.py`, or peel Rust positional text/date/lookup or TVM/depreciation from `eval_call`. |

### P1-B2 — Toolkit / XLSX twins oversized and skewed ~~(xlsx seam split landed)~~

| | |
| --- | --- |
| **Status** | Rust `xlsx.rs` seam split is on `main` (`rust/src/xlsx/mod.rs` plus generate/preserve/bytes modules). Remaining skew: appendix `xlsx.py` 1,275 vs `xlsx/mod.rs` 2,811; `python_engine.py` 973 vs `toolkit.rs` 3,755; `agent.py` 510 vs `agent.rs` 1,311. Browser/event-log still beside toolkit (`event_log.rs`, `browser_contract.rs`, `wasm.rs`). |
| **PR slice** | Mirror any shared refusal table in a single documented list; further toolkit splits only when a vertical needs it. |

### P2-B3 — Source-compiler runtime copies

| | |
| --- | --- |
| **Evidence** | `source_runtime_v2.py` … `v6.py` total **1,645** lines beside `source_graph.py` (**812**). Appendix: `source_runtime_v3` / `v4` unmentioned in human docs. |
| **Status** | Since #204, profiles 3–6 are stored as udiff layers (`source_runtime_v{3..6}.{py,rs}.udiff`) over `source_runtime_v2.{py,rs}`; only v2 remains a full module, so the counts above describe the tree before #204. |
| **Impact** | Profile fixes must be repeated; dead narrative surface. |
| **Effort** | `M`. |
| **PR slice** | Document the version matrix in `docs/source-graph-v6.md` (pointer table); later PR collapses shared lowering helpers. Do not delete a profile runtime without compiler tests. |

### P2-B4 — Formula Lab acceptance spec as mega-module ~~(split landed)~~

| | |
| --- | --- |
| **Status** | Acceptance Playwright file split by FLOWS.md groups on `main`. Appendix largest web tests: `edit-export.spec.ts` 1,925; `fill-clipboard.spec.ts` 743; `touch.spec.ts` 579; `adapter.ts` still 1,369. |

### P2-B5 — Duplicated coercion / whole-number helpers

| | |
| --- | --- |
| **Status** | P0-1 closed with Rust `to_whole_number` beside Python `_whole_number` for the refused character-count family. Truncating helpers remain for `REPT`/`REPLACE`/`INDEX` positions. Financial precedence (P0-6) still re-stated per family. |
| **PR slice** | After P0-6 settles, share one precedence helper per language across financial/coupon/date families. |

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

### P2-D4 — CONTEXT / README count drift risk ~~(guard landed)~~

| | |
| --- | --- |
| **Status** | `python/tests/test_context_counts.py` asserts README Status table and CONTEXT catalog/fixture sentences against `catalog/formulas.json` and `fixtures/formula-cases.jsonl`. Keep those sentences current when fixtures or catalog entries change. |

### P2-D5 — Proposed-spec vs shipped behavior

| | |
| --- | --- |
| **Evidence** | Specs 09 steps 2+ unstarted; typed bindings still refused on `workbook-forge calculate --bindings` (`README.md`); spill contract is proposed spec 14. |
| **Impact** | Contributors confuse proposals with accepted contracts (`docs/specs/proposed/README.md` already warns). |
| **Effort** | `S`. |
| **PR slice** | Add a one-row "shipped vs proposed" table to `docs/specs/proposed/README.md` pointing at CalculationSession / convert edges already on `main`. |

---

## Suggested PR sequence (actionable roadmap)

1. ~~**Parity fix P0-1…P0-5**~~ — closed (fractional integers; DATE month-zero; TEXTAFTER empty; lookup error-cell policy; mixed-type approximate match). Excel spot-check still open where noted as profile.
2. **Excel observation pack** for closed P0 profiles and P1-8 (Mac session; sanitize receipts).
3. **P0-6 / P0-7 remainder** financial precedence and scalar-array lookups (criteria INDEX slice closed).
4. **ROW/COLUMN/ADDRESS** batch (separate worker / follow-up).
5. ~~**Python `worksheet_functions` extract**~~ — text/lookup/type-info then aggregates/cash-flow landed; continue with scalar math/XOR and more Rust `eval_call` peels.
6. **Array shaping** only after observation capacity and spec 14 decisions.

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
