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

**Scope snapshot (from the appendix).** 471 implemented / 50 catalog-only of
521 inventory functions; shared fixture cases and semantic specs match the
appendix; most remain `evidence_grade: dual_engine` with a small
`expected_value` set (including `ENCODEURL`); a reviewed set carries
`profile_class` (`semantic` for prior batches plus zero-arg / scalar volatiles
`NOW`/`TODAY`/`RAND`/`RANDBETWEEN`, Excel-regex `REGEXTEST`/`REGEXEXTRACT`/
`REGEXREPLACE`, `ENCODEURL`, and `FILTERXML`, `cosmetic` for zero-arg
`TRUE`/`FALSE`/`NA`/`PI`) with nothing left `unclassified`; zero `excel_observed`.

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

### P0-6 — Financial / coupon / date error precedence ~~(closed)~~

| | |
| --- | --- |
| **Status** | Closed: both engines share the scalar-math left-to-right helper (`scalar_arguments` / `_scalar_arguments`, with optional omitted slots). TVM / IPMT / PPMT / CUM* / COUP* / NPER / depreciation / VDB / WORKDAY* evaluate while holding Excel errors as values, refuse ranges first, then return the first error before coercion/domain. Differential probe cases that previously disagreed (`FV(#N/A,1/0,…)`, `IPMT(#N/A,1E308*10,…)`, COUP domain-vs-error, WORKDAY domain-vs-error) now agree. Fixtures `fv-first-error-in-argument-order-profile`, `coup-error-precedes-domain-profile`, `workday-error-precedes-domain-profile`, etc. |
| **Evidence** | Shared helper + profile fixtures; `docs/behavior-profiles.md` TVM / coupon / WORKDAY notes. Excel not observed — Jim spot-check still useful for holiday-range error cells and any Excel divergence from the profile. |

### P0-7 — Scalar / `INDEX` criteria and scalar-array lookups ~~(closed)~~

| | |
| --- | --- |
| **Status** | Closed end-to-end. Criteria INDEX and typed-scalar `MATCH`/`XMATCH`/`VLOOKUP`/`XLOOKUP` already agreed. Typed-literal criteria/sum ranges now refuse in both engines (`=COUNTIF(1,1)` → `#VALUE!`): Python wraps only worksheet cells, INDEX/OFFSET, and IF-family selected references before `_function` strips `_Referenced`, matching Rust `criteria_grid` and Microsoft's range-of-cells wording. Approximate `MATCH` type ±1 / `VLOOKUP` TRUE now share Python's scan-and-break (Microsoft ascending/descending rule; `=MATCH(40,B2:B5,-1)` on ascending → `#N/A`). HLOOKUP still refuses one-cell INDEX and typed scalar tables (both engines). |
| **Evidence** | `test_criteria_literal_range.py`; `test_approximate_match_order.py`; dual-engine criteria + approximate-order cases; Rust unit asserts; `docs/behavior-profiles.md`. |

### P1-8 — `=""+1` empty-text numeric coercion

| | |
| --- | --- |
| **Evidence** | Both engines return `1` (Python probe). Audits flag this as needing Excel confirmation, not as an engine split. |
| **Impact** | If Excel returns `#VALUE!`, every arithmetic path that treats `""` as 0 is wrong in both engines. |
| **Effort** | `S`. |
| **PR slice** | Excel observation of `=""+1`, `=0+""`, `=--""`; if Excel disagrees, one coercion PR for both engines + fixtures. |

### P1-9 — Zero Excel-observed evidence on implemented functions

| | |
| --- | --- |
| **Evidence** | Appendix: dual_engine floor for most functions plus a small `expected_value` set; reviewed `profile_class` classifications exist (`semantic` + a few `cosmetic`), but zero `excel_observed`. Uncommitted Excel 16.113.4 operating-scenario receipt (`CONTEXT.md`, proposed spec 01). |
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

50 catalog-only names. **Skipped families** from the appendix: `BESSELJ`,
`ARRAYTOTEXT`. `ENCODEURL` and `FILTERXML` (local XML + bounded XPath) shipped 2026-12-17;
`ENCODEURL` is UTF-8 percent-encoding matching
Microsoft's printed SharePoint example; pure calc despite the Web category.
`REGEXEXTRACT`/`REGEXREPLACE`/`REGEXTEST` shipped 2026-12-16 (Excel-regex
profile, not full PCRE). `TEXTSPLIT` shipped 2026-12-15 (array result, no
spill). `LET`, `VALUETOTEXT`, and `BESSELI`/`BESSELK`/`BESSELY` shipped
2026-12-15 (feasibility re-audit). Odd coupon (`ODDF*`/`ODDL*`), matrix
(`MMULT`/…), `LOOKUP`, and `PERCENTOF` shipped 2026-12-15 (batch thirteen).
Rank 6 reciprocal trigonometry and rank 7 simple
financial leftovers (`EFFECT`/`NOMINAL`/`RRI`/`PDURATION`/`FVSCHEDULE`/
`DOLLARDE`/`DOLLARFR`/`ISPMT`) shipped 2026-12-13 / 2026-12-14. Rank 3 ledger
text formats (`TEXT`/`FIXED`/`NUMBERVALUE`/`DOLLAR`) plus
`CEILING.PRECISE`/`FLOOR.PRECISE`/`ISO.CEILING` shipped 2026-12-14. Rank 4
array shaping shipped 2026-12-14. Discount/maturity securities
(`TBILL*`/`DISC`/`INTRATE`/`RECEIVED`/`PRICEDISC`/`YIELDDISC`/`PRICEMAT`/
`YIELDMAT`) shipped 2026-12-14. Coupon
`PRICE`/`YIELD`/`DURATION`/`MDURATION`/`ACCRINT`/`ACCRINTM` plus
`SUBTOTAL`/`AGGREGATE` shipped 2026-12-14 (odd first/last `ODDF*`/`ODDL*`
followed 2026-12-15 with batch thirteen). Math/
engineering leftovers `SQRTPI`/`ARABIC`/`ROMAN`/`MULTINOMIAL`/`SERIESSUM`/
`SUMX*`/`DELTA`/`GESTEP` shipped 2026-12-14 with ACCRINT basis-2 / day-anchor
and SUBTOTAL COUNT/COUNTA error-cell fidelity fixes from the #264 review.
Hypothesis tests, `BINOM.DIST.RANGE`, regression/correlation/covariance,
percentiles/ranks, and descriptive aggregates shipped 2026-12-15. `KURT`,
`PROB`, `FREQUENCY`, hypergeometric/negative binomial, `*A` aggregates, and
`LOGINV` shipped 2026-12-15 (batch eleven).

Catalog-only by category: see the regenerated appendix
(`docs/insights-audit.generated.md`); Statistical shrank again after the
hypothesis/descriptive batch (2026-12-15).

### Ranked implementation batches

| Rank | Batch | Why | Effort | PR slice |
| ---: | --- | --- | --- | --- |
| 1 | **Type / info:** `TYPE`, `N`, `T`, `ERROR.TYPE`, `ISNONTEXT` | Tiny scalar kernels; unlock agent introspection and `IS*` completeness (`ISNONTEXT` pairs with existing `ISTEXT`). | `S` | Closed: type/info five-pack shipped (dual-engine + Microsoft-example fixtures + semantic specs). |
| 2 | **Grid identity:** `ROW`, `COLUMN`, `ADDRESS`, `AREAS` | Near-universal in authored workbooks. `ROW`/`COLUMN`/`ADDRESS` landed in #213; `AREAS` and `OFFSET` shipped 2026-12-13. | `M` | Closed for this slice. Remaining lookup/reference catalog-only names are a later batch. |
| 3 | **Text formatting / cleanup:** `TEXT`, `FIXED`, `CLEAN`, `TRIM`-adjacent `T`, `UNICHAR`, `UNICODE`, `NUMBERVALUE` | Completes text family used in finance models; `TEXT` needs a bounded format subset (profile). | `M`–`L` | Closed 2026-12-14 for the ledger subset: `TEXT`/`FIXED`/`NUMBERVALUE`/`DOLLAR` plus `CEILING.PRECISE`/`FLOOR.PRECISE`/`ISO.CEILING`. Follow-up deepened `TEXT` with `mmm`/`dddd`, mixed `0`/`#` trim and Microsoft `# ?/?` fractions; scientific `0.00E+00` / `##0.0E+0` landed 2026-12-16; 12-hour `AM/PM` / `A/P` and 24-hour clocks without meridiem landed 2026-12-16; elapsed `[h]`/`[mm]`/`[ss]` (+ residual `mm`/`ss`) landed 2026-12-17. Remaining TEXT refusals: colour/condition/locale brackets, fractional-second elapsed, section `;`, `@`. |
| 4 | **Array shaping (pre-spill):** `TRANSPOSE`, `TOCOL`, `TOROW`, `HSTACK`, `VSTACK`, `CHOOSECOLS`, `CHOOSEROWS`, `TAKE`, `DROP`, `EXPAND` | Returns `ArrayValue` without worksheet spill; unblocks Formula Lab preview usefulness and spec 14 prep. | `L` | Closed 2026-12-14 for the ten-function shaping family. Follow-on `WRAPCOLS`/`WRAPROWS`/`SORTBY`/`TRIMRANGE` shipped 2026-12-14; `ARRAYTOTEXT` deferred (General-format rendering). Still no spill placement. |
| 5 | **Bitwise + BASE/DECIMAL** | Small, deterministic, good dual-engine tests; Engineering without BESSEL/complex cost. | `S`–`M` | Closed: bitwise five-pack + `BASE`/`DECIMAL` shipped; follow-on twelve-function base-conversion family (`BIN2*`/`DEC2*`/`HEX2*`/`OCT2*`) shipped 2026-12-14. |
| 6 | **Hyperbolic + reciprocal trig** | Natural sequel to `SIN`/`COS`/… already shipped; Microsoft pages + identity fixtures. | `M` | Closed: hyperbolic shipped 2026-12-13; reciprocal (`COT`/`CSC`/`SEC`/`ACOT`/`COTH`/`CSCH`/`SECH`/`ACOTH`) shipped 2026-12-13. |
| 7 | **Simple financial leftovers:** `EFFECT`, `NOMINAL`, `RRI`, `PDURATION`, `FVSCHEDULE`, `DOLLARDE`, `DOLLARFR`, `ISPMT` | Closed forms; matches existing TVM style. | `M` | Closed 2026-12-14. Discount/maturity securities shipped 2026-12-14. Coupon `PRICE`/`YIELD`/`DURATION`/`MDURATION`/`ACCRINT*` and `SUBTOTAL`/`AGGREGATE` shipped 2026-12-14. Odd first/last (`ODDF*`/`ODDL*`) shipped 2026-12-15 with matrix/`LOOKUP`/`PERCENTOF`. |
| 8 | **Compatibility aliases** | Remaining aliases for still-catalog-only modern names — **do not** add aliases before the modern function. | — | Track only. |
| 9 | **Statistical distributions / forecast** | Core distribution family and ERF shipped 2026-12-15; hypothesis tests, `BINOM.DIST.RANGE`, regression/`FORECAST.LINEAR`, percentiles/ranks, descriptive aggregates, `FREQUENCY`/`KURT`/`PROB`/`HYPGEOM*`/`NEGBINOM*`/`*A`, and single-variable `LINEST`/`LOGEST`/`TREND`/`GROWTH` shipped the same day. Multi-IV `LINEST` coefficients/stats shipped 2026-12-16; multi-IV `LOGEST`/`TREND`/`GROWTH` followed the same day. Leftover `FORECAST.ETS*` remain. | `L` | Closed for the erf/distributions, hypothesis/descriptive, and multi-IV LINEST/LOGEST/TREND/GROWTH slices; leave ETS for later. |
| 10 | **Engineering BESSEL** (complex/CONVERT closed), Database, Cube, Web, LAMBDA family | Large surface or host-dependent (`HYPERLINK`, `STOCKHISTORY`, `CUBE*`, `LAMBDA`/`MAP`/…). | `L` / never for some | Complex/CONVERT shipped 2026-12-14; `BESSELI`/`K`/`Y` + `LET`/`VALUETOTEXT` shipped 2026-12-15; `ENCODEURL` shipped 2026-12-17 (pure percent-encoding); `BESSELJ` deferred (printed digits ≠ independent series). Explicit refuse with typed reason remains correct for host-dependent / network names (`WEBSERVICE`, cube, LAMBDA; `FILTERXML` and `ENCODEURL` are dual-engine as of 2026-12-17). |

---

## 3. Code bloat, duplication, and Python/Rust drift

Measured sizes: [`insights-audit.generated.md`](insights-audit.generated.md).

### P1-B1 — Evaluator monoliths ~~(AMOR* + Rust LEFT…EOMONTH peels landed)~~

| | |
| --- | --- |
| **Status** | Eleventh extract: dual-engine `TEXTJOIN`/`CONCAT` plus the shared bounded join kernel (`_join_text_bounded` / `join_values_bounded`) into `worksheet_functions`. Earlier peels covered scalar math/XOR/bit, TVM, NPER/depreciation/VDB, `WORKDAY*`/`NETWORKDAYS*`, AMOR*, Rust+Python positional text/date (`LEFT`…`EOMONTH`), TEXTBEFORE/TEXTAFTER (+ delimiter matches), MOD/QUOTIENT, coupon day-count, and Rank 13 family dispatch. Remaining debt: `WEEK*` / `DATEDIF` / `DATEVALUE`/`TIMEVALUE`; integer formulas (`GCD`…); TEXTSPLIT; lookup/criteria; Python collector catch-up; leftover `NOT`/`ABS`/`ROUND*`/`INT`; mega-collector unification is a follow-up. |
| **Evidence** | Appendix paired sizes for `__init__.py`/`lib.rs` and `worksheet_functions.py`/`worksheet_functions.rs`. |
| **Impact** | TEXTJOIN/CONCAT and the join kernel live in `worksheet_functions`; `CONCATENATE` and `&` call the relocated kernel. |
| **Effort** | Remaining program `S`. |
| **PR slice** | Next dual leftover ≈ `WEEK*`; mega-collector mode-flagged unification (Rank 13 PR2). |

### P1-B2 — Toolkit / XLSX twins oversized and skewed ~~(xlsx seam split landed)~~

| | |
| --- | --- |
| **Status** | Rust `xlsx.rs` seam split is on `main` (`rust/src/xlsx/mod.rs` plus generate/preserve/bytes modules). Remaining skew: see appendix paired sizes for `xlsx.py` / `xlsx/mod.rs`, `python_engine.py` / `toolkit.rs`, `agent.py` / `agent.rs`. Browser/event-log still beside toolkit (`event_log.rs`, `browser_contract.rs`, `wasm.rs`). |
| **PR slice** | Mirror any shared refusal table in a single documented list; further toolkit splits only when a vertical needs it. |

### P2-B3 — Source-compiler runtime copies ~~(udiff layers landed)~~

| | |
| --- | --- |
| **Status** | Since #204, profiles 3–6 are udiff layers over `source_runtime_v2`; appendix lists only the v2 full module. Remaining: shared lowering helpers still duplicated across layers. |
| **Impact** | Profile fixes can still need layer-by-layer patches. |
| **Effort** | `M`. |
| **PR slice** | Document the version matrix in `docs/source-graph-v6.md` (pointer table); later PR collapses shared lowering helpers. Do not delete a profile runtime without compiler tests. |

### P2-B4 — Formula Lab acceptance spec as mega-module ~~(split landed)~~

| | |
| --- | --- |
| **Status** | Acceptance Playwright file split by FLOWS.md groups on `main`. Appendix largest web tests: see `insights-audit.generated.md` (edit-export / fill-clipboard / touch; `adapter.ts` still large). |

### P2-B5 — Duplicated coercion / whole-number helpers

| | |
| --- | --- |
| **Status** | P0-1 closed with Rust `to_whole_number` beside Python `_whole_number` for the refused character-count family. Truncating helpers remain for `REPT`/`REPLACE`/`INDEX` positions. P0-6 closed: one precedence helper per language now covers financial/coupon/date scalar slots. |
| **PR slice** | Done with P0-6. |

---

## 4. Documentation holes

### P1-D1 — Implemented functions lack `semantic_specs` ~~(closed)~~

| | |
| --- | --- |
| **Status** | Closed: appendix reports **0** implemented functions without a semantic spec (backfill batches landed). |
| **Evidence** | `docs/insights-audit.generated.md` "Implemented without a semantic_spec (0)". |

### P1-D2 — Evidence / profile classification unused in practice ~~(pilot + expand)~~

| | |
| --- | --- |
| **Status** | Reviewed set closed on the live catalog: four hundred sixty-seven `semantic` (prior expand batches, volatile drain `NOW`/`TODAY`/`RAND`/`RANDBETWEEN`, Excel-regex `REGEXTEST`/`REGEXEXTRACT`/`REGEXREPLACE`, `ENCODEURL`, and `FILTERXML`) and four `cosmetic` zero-arg constants (`TRUE`, `FALSE`, `NA`, `PI`). Nothing remains `unclassified`. Still zero `excel_observed`. |
| **Evidence** | `catalog/formulas.json` `profile_class`; `docs/evidence-grades.md`; appendix profile-class counts. |
| **Impact** | Strict export passes pure cosmetic calls; semantic names still need Excel receipts for `excel_observed`. Further growth only arrives with new catalog names or Excel receipts. |
| **Effort** | `S` per new catalog family or Excel observation. |
| **PR slice** | Attach `excel_observed` only with a committed receipt; classify new dual-engine names when catalog growth lands. |

### P2-D3 — Public export / module mention gaps ~~(closed)~~

| | |
| --- | --- |
| **Status** | Closed: `docs/primitives.md` documents `FormulaAnalysis` / `FormulaReference`; `docs/defined-names.md` documents `DefinedName` / `DefinedNames`. Source-runtime v3/v4 full modules are gone after #204 (udiff layers). |
| **Evidence** | Those doc sections; appendix unmentioned-modules list empty. |

### P2-D4 — CONTEXT / README count drift risk ~~(guard landed)~~

| | |
| --- | --- |
| **Status** | `python/tests/test_context_counts.py` asserts README Status table and CONTEXT catalog/fixture sentences against `catalog/formulas.json` and `fixtures/formula-cases.jsonl`. Keep those sentences current when fixtures or catalog entries change. |

### P2-D5 — Proposed-spec vs shipped behavior ~~(index table landed)~~

| | |
| --- | --- |
| **Status** | `docs/specs/proposed/README.md` has a shipped-vs-proposed table (CalculationSession, convert edges, envelope, typed-bindings refusal, spill, view modules). Specs 09 steps 2+ and spill (14) remain proposed. |
| **Evidence** | That README table; typed bindings still refused on `workbook-forge calculate --bindings`. |

---

## Suggested PR sequence (actionable roadmap)

1. ~~**Parity fix P0-1…P0-5**~~ — closed (fractional integers; DATE month-zero; TEXTAFTER empty; lookup error-cell policy; mixed-type approximate match). Excel spot-check still open where noted as profile.
2. **Excel observation pack** for closed P0 profiles and P1-8 (Mac session; sanitize receipts).
3. ~~**P0-6**~~ financial precedence closed (shared helper + profile fixtures). ~~**P0-7**~~ closed (criteria INDEX, typed-scalar lookups, typed-literal criteria refuse).
4. ~~**ROW/COLUMN/ADDRESS**~~ and array-shaping batches closed on `main`.
5. ~~**Python `worksheet_functions` extract**~~ — text/lookup/type-info, aggregates/cash-flow, scalar math/XOR/bit, TVM (both engines), NPER/depreciation/WORKINGDAY*, AMOR*, Rust+Python LEFT…EOMONTH, TEXTBEFORE/TEXTAFTER, MOD/QUOTIENT, coupon day-count, and TEXTJOIN/CONCAT (+ join kernel) peels landed; remaining ≈ `WEEK*`, date-text/`DATEDIF`, integer formulas, TEXTSPLIT, lookup/criteria.
6. Further catalog families only after observation capacity and spec 14 decisions.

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
