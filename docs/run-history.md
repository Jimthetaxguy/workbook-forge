---
author: unknown
created: null
agent: codex/Codex
date: '2026-11-12'
type: project-history
task: Preserve historical Workbook Forge checkpoints
status: active
summary: Dated project activity and accepted evaluator runs; current compiler contract lives in docs/specs/compiler-pipeline.md and current state lives in CONTEXT.md.
next_steps: [Prepend new project activity and retain checkpoint meaning and technical evidence]
remaining: []
open_questions: []
provenance_note: Original authors remain attributed inside their entries; the document creator and creation time were not recorded.
---
# Workbook Forge run history

This historical record preserves the run notes moved from `README.md` and `CONTEXT.md` on 2026-09-25, plus project activity moved intact from `CONTEXT.md` on 2026-09-28. Counts, architecture decisions, repository visibility and next steps inside each entry describe that checkpoint; they may have been superseded. Current guidance is in [CONTEXT.md](../CONTEXT.md), and current delivery evidence is in [toolkit delivery](toolkit-delivery.md). `.autoresearch/state.json` remains the authoritative ledger of accepted runs.

The 2026-09-28 documentation review removed personal conversation references and machine-specific locations. Historical results and decisions were retained and were not rerun as part of that edit.

Earlier notes counted "evaluator slices". Slices 2–10 predate the autoresearch loop (the 65-function baseline). Slice *N* for *N* from 11 to 23 is Run *N*−10. From Run 14 onward the notes use run numbers only.

## 2026-12-19 — Evaluator peel (TEXTJOIN/CONCAT)

- **Change:** Behavior-preserving dual-engine move of `TEXTJOIN` / `CONCAT`
  bodies and the shared bounded join kernel (`_join_text_bounded` /
  `join_values_bounded`) into `worksheet_functions._text_join_concat_call` /
  `textjoin_call` + `concat_call` + `join_values_bounded`. Thin `_function` /
  `eval_call` arms keep arity / first-error / flatten / range-array gates in
  the entry modules. `CONCATENATE` and `&` call the relocated kernel. No
  fixture / catalog / version churn; neighbors (coupon day-count,
  `MOD`/`QUOTIENT`, positional LEFT…EOMONTH, TEXTBEFORE/TEXTAFTER, TEXTSPLIT,
  WEEK*, DATEVALUE, MATCH/VLOOKUP) untouched.
- **Expected values:** Unchanged — Microsoft / Excel / independent arithmetic
  only; never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Branched from
  `main` after coupon peel (#431) and source profile 26 (#429).

## 2026-12-19 — PERCENTILE / QUARTILE thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine inclusive-cutoff
  compatibility aliases `PERCENTILE` / `QUARTILE` left at three / three cases
  on `origin/main` @ `ac703a0` (ISERR profile 26 #429 / coupon peel #431).
  Fixtures 4,905→4,917 (+12; 6+6). Does not touch `PERCENTILE.INC` / `QUARTILE.INC`,
  exclusive `.EXC` names, `RANK*`, `STDEVA`, or other lanes.
- **Names:** `PERCENTILE`, `QUARTILE` only. Case ids avoid existing
  `percentile-alias-*` / `percentile-matches-*` / `percentile-k-out-of-range`
  / `quartile-alias-*` / `quartile-matches-*` / `quartile-quart-out-of-range`
  rows and sibling densify lanes.
- **Expected values:** Microsoft Support PERCENTILE / QUARTILE published
  remarks, parameter tables and example digits, plus independent inclusive
  interpolation (`pos = k·(n−1)`; `QUARTILE(array,q) ≡ PERCENTILE(array,q/4)`
  for `q∈{0,1,2,3,4}`) — never either engine. Prefer exact terminating values.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-18 — Evaluator peel (coupon day-count)

- **Change:** Behavior-preserving dual-engine move of `DAYS360` / `YEARFRAC` /
  `COUPDAYBS`…`COUPPCD` bodies and private schedule / serial / DAYS360 /
  Actual/Actual helpers into `worksheet_functions._day_count_coupon_call` /
  `worksheet_functions::day_count_call` + `coupon_call`. Thin `_function` /
  `eval_call` arms keep arity / first-error / flatten in the entry modules.
  Closes `worksheet_functions` → `__init__` backward imports for coupon
  schedule helpers. No fixture / catalog / version churn; neighbors
  (`MOD`/`QUOTIENT`, `TEXTJOIN`/`CONCAT`, positional LEFT…EOMONTH,
  TEXTBEFORE/TEXTAFTER, `join_values_bounded` in `lib.rs`) untouched.
- **Expected values:** Unchanged — Microsoft / Excel / independent arithmetic
  only; never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Stacked on MOD/QUOTIENT
  peel (#424).

## 2026-12-17 — Evaluator peel (MOD/QUOTIENT)

- **Change:** Behavior-preserving dual-engine move of `MOD` / `QUOTIENT`
  bodies into `worksheet_functions._mod_quotient_call` /
  `worksheet_functions::mod_quotient_call`. Thin `_function` / `eval_call`
  arms keep arity / first-error / flatten in the entry modules. No fixture /
  catalog / version churn; neighbors (`TEXTJOIN`/`CONCAT`, `COUP*`,
  `YEARFRAC`/`DAYS360`, positional LEFT…EOMONTH, TEXTBEFORE/TEXTAFTER)
  untouched.
- **Expected values:** Unchanged — Microsoft / Excel / independent arithmetic
  only; never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Landed on `main`
  after TEXTBEFORE/TEXTAFTER peel (#420).

## 2026-12-18 — MODE.MULT / MODE thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine mode leftovers
  `MODE.MULT` / `MODE` left at two / three cases on the PERCENTILE.INC /
  QUARTILE.INC densify tip (`89e6f27`, #425). Fixtures 4,893→4,905
  (+12; 6+6). Does not touch `MODE.SNGL`, `PERCENTILE*` / `QUARTILE*`,
  `STDEVA`, or other lanes.
- **Names:** `MODE.MULT`, `MODE` only. Case ids avoid existing
  `mode-mult-*` / `mode-alias-*` / `mode-matches-*` / `mode-no-duplicates`
  rows and sibling densify lanes.
- **Expected values:** Microsoft Support MODE.MULT / MODE / MODE.SNGL
  published remarks, table examples and notes, plus independent
  mode-frequency arithmetic (count occurrences; every value tied at the
  maximum frequency for `MODE.MULT`; the unique most-frequent scalar for
  `MODE`) — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-18 — PERCENTILE.INC / QUARTILE.INC thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine inclusive percentile /
  quartile leftovers `PERCENTILE.INC` / `QUARTILE.INC` left at two / two cases
  after #355 (still thin on post–#420 integration `main`). Fixtures 4,881→4,893
  (+12; 6+6). Based on `origin/main` @ `298c56f` (reference union/intersection
  #422). Does not touch compatibility `PERCENTILE` / `QUARTILE`, exclusive
  `.EXC`, `RANK.AVG`, `STDEVA`, MODE*, or other lanes.
- **Names:** `PERCENTILE.INC`, `QUARTILE.INC` only. Case ids avoid existing
  `percentile-inc-*` / `quartile-inc-*` rows and sibling densify lanes.
- **Expected values:** Microsoft PERCENTILE.INC / QUARTILE.INC published
  remarks / parameter tables and independent inclusive interpolation
  (`pos = k·(n−1)`; `QUARTILE.INC(array,q) ≡ PERCENTILE.INC(array,q/4)`) —
  never either engine. Prefer exact terminating values.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-17 — Evaluator peel (TEXTBEFORE/TEXTAFTER + delimiter)

- **Change:** Behavior-preserving dual-engine move of `TEXTBEFORE` /
  `TEXTAFTER` bodies into `worksheet_functions._text_extract_call` /
  `worksheet_functions::text_extract`, plus shared
  `_text_delimiter_matches` / `text_delimiter_matches` so TEXTSPLIT keeps
  calling the relocated helper. Thin `_eval` / `eval_call` arms stay in the
  entry modules; TEXTSPLIT early/array wiring stays put. No fixture /
  catalog / version churn; neighbors (positional LEFT…EOMONTH, TEXT format,
  REGEX*, COUP*, YEARFRAC) untouched.
- **Expected values:** Unchanged — Microsoft / Excel / independent arithmetic
  only; never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Stacked after
  Python positional peel (#412).

## 2026-12-17 — Evaluator peel (Python positional text/date)

- **Change:** Behavior-preserving Python-only move of `_function` bodies for
  positional text/date (`LEFT`/`RIGHT`/`MID`/`LEN`/`UPPER`/`LOWER`/`TRIM`/
  `SUBSTITUTE`/`FIND`/`SEARCH`/`DATE`/`MONTH`/`DAY`/`YEAR`/`DAYS`/`EDATE`/
  `EOMONTH`) into `worksheet_functions._positional_text_date_call`. The
  arity / first-error / flatten gate stays in `__init__._function`. Deleted
  the unreachable post-DATE `DAY`/`YEAR` arm. Rust twin already landed (#387).
  No fixture / catalog / version churn; neighbors (`MOD`/`QUOTIENT`/
  `TEXTJOIN`/`DAYS360`/`YEARFRAC`/`COUP*`) untouched.
- **Expected values:** Unchanged — Microsoft / Excel / independent arithmetic
  only; never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Stacked after
  Rank 13 family dispatch (#393).

## 2026-12-16 — Rank 13 family dispatch registry (structure only)

- **Change:** Replaced table-keyed `if name in FAMILY → family_call` / `eval_call`
  match arms with an explicit name→handler registry in each engine
  (`_FAMILY_DISPATCH` in Python `_eval`; `family_handler` in Rust `eval_call`).
  Kernels stay in `worksheet_functions.*`. Early array/lazy/REGEX/
  `TEXTBEFORE`/`TEXTAFTER`/`TRUNC` arms and Rust positional tails stay explicit.
- **Expected values:** unchanged — Microsoft / independent / Excel only; no
  fixture edits; no engine-derived expecteds.
- **Boundary:** Dual-engine structure only. No `schema_version` /
  `model_version` bump. No mega-collector unification (follow-up). No REGEX or
  AMOR semantic churn.
## 2026-12-17 — ENCODEURL (UTF-8 percent-encoding)

- **Change:** Dual-engine `ENCODEURL(text)` percent-encodes UTF-8 octets
  outside the RFC 3986 unreserved set `A–Z a–z 0–9 - . _ ~` with uppercase
  hex. Hand-rolled kernels in `worksheet_functions` (no `urllib` / URL crate).
  Coverage 469→470 implemented; catalog-only 52→51; fixtures 4,723→4,734;
  sources 499→500; semantic specs 469→470. Removed from
  `tools/compiler_coverage.py` `_UNSUPPORTED_BY_NAME` (was incorrectly lumped
  as "Web / network"; encoding is pure calc).
- **Expected values:** Microsoft Support printed SharePoint example
  (`http%3A%2F%2F…Profit%20and%20Loss…`) and independent RFC 3986 arithmetic
  (space → `%20`, unreserved kept, UTF-8 multi-byte) — never either engine.
- **Profiles:** shared text coercion; scalar range `#VALUE!`; 32,767 UTF-16
  result bound. Not an Excel Desktop / Windows `UrlEscape` observation.
- **Boundary:** No `schema_version` / `model_version` bump. `FILTERXML` /
  `WEBSERVICE` stay catalog-only (true network).
## 2026-12-16 — TEXT 24-hour clocks (no meridiem)

- **Change:** Dual-engine `TEXT` format helpers deepen the ledger subset with
  Microsoft 24-hour clocks: `H`/`HH` plus optional `M`/`MM` minutes /
  `S`/`SS` and **no** `AM/PM` or `A/P`. Reuses the shared day-fraction →
  clock arithmetic from the 12-hour path (serial half-second ties). Flips
  former `text-unsupported-24h-clock-profile` to a hit; elapsed
  `[h]`/`[mm]`/`[ss]` stay refused. Fixtures 4,723→4,732 (+9 on post-#396
  `origin/main` @ `b8d74dc`). No `schema_version` / `model_version` bump.
- **Expected values:** Microsoft TEXT times prose + independent day-fraction /
  TIME arithmetic — never either engine.
- **Boundary:** Format helpers only (`worksheet_functions.*`); no Call-arm
  peels. 12-hour AM/PM subset unchanged from #394/#396.
## 2026-12-17 — TEXT elapsed clocks `[h]` / `[mm]` / `[ss]`

- **Change:** Dual-engine `TEXT` format helpers deepen the ledger subset with
  Microsoft elapsed clocks: exactly one of `[h]` / `[mm]` / `[ss]`
  (case-insensitive) plus residual unbracketed `mm`/`ss` (or unpadded `m`/
  `s`). Full-serial day→second arithmetic (no 24-hour wrap); day→second uses
  serial-unit half-second ties (same rule as TEXT AM/PM clocks) so ULP-low
  products and exact halves such as `59.5/86400` do not lose a second;
  day magnitudes that cannot fit signed-64-bit second totals return `#NUM!`
  (IFERROR-catchable) in both engines. Elapsed unit unpadded; residual minutes/seconds
  zero-padded. Colour/condition/locale brackets, fractional-second elapsed,
  section `;`, `@`, and mixing with AM/PM stay refused. Fixtures use exact
  binary64 day counts / `TIME(...)` / `n/86400` (avoid non-dyadic `n/1440`),
  plus near-miss `TIME(0,0,11)` / `TIME(1,0,1)` pins and an overflow
  `#NUM!` / `IFERROR` pair. Fixtures 4,723→4,740 (+17 on `origin/main` @
  `b8d74dc`). No `schema_version` / `model_version` bump.
- **Expected values:** Microsoft TEXT / number-format elapsed shape tables +
  independent full-serial / `TIME(...)` arithmetic — never either engine.
- **Boundary:** Format helpers only (`worksheet_functions.*`); no Call-arm
  peels. Compatible with 12-hour AM/PM on main and with the open 24h tip
  (#398) when restacked.
## 2026-12-16 — LOWER / UPPER / TRIM thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine text-case / whitespace
  helpers `LOWER` / `UPPER` / `TRIM`. Fixtures 4,723→4,735 (+12). Based on
  post-#396 `main` (integrate #381–#387 / #394); does not touch IM*/database,
  PERCENTRANK-info, BIT*/octal, regression, securities, ISERR*, CONVERT,
  SUMX*, DELTA/GESTEP, MINA/COUNTBLANK, MULTINOMIAL/SERIESSUM, or TEXT
  format-code name sets beyond this case/trim pack.
- **Names:** `LOWER`, `UPPER`, `TRIM` only. Case ids avoid the six existing tip
  `lower*` / `upper*` / `trim*` / nested-TRIM rows and sibling densify lanes.
- **Expected values:** Microsoft LOWER/UPPER/TRIM published examples / remarks
  (cell case transforms; ASCII-space trim; non-letters unchanged; internal space
  collapse) and independent exact string transforms — never either engine.
## 2026-12-16 — HEX2OCT / BIN2OCT / OCT2BIN thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine cross-base converters
  `HEX2OCT` / `BIN2OCT` / `OCT2BIN`. Fixtures 4,723→4,735 (+12). Based on
  post-#396 `main` (`b8d74dc`; integrate #381–#387 + AM/PM #394); does not
  stack on open LOWER/UPPER/TRIM #392; does not touch IM*/database,
  PERCENTRANK-info, BIT*/OCT2DEC/DEC2OCT/OCT2HEX, regression, securities,
  ISERR*, CONVERT, SUMX*, DELTA/GESTEP, MINA/COUNTBLANK,
  MULTINOMIAL/SERIESSUM, LOWER/UPPER/TRIM, or TEXT format-code name sets.
- **Names:** `HEX2OCT`, `BIN2OCT`, `OCT2BIN` only. Case ids avoid the nine
  existing tip `hex2oct*` / `bin2oct*` / `oct2bin*` rows and sibling densify
  lanes.
- **Expected values:** Independent exact octal/binary/hex convert text plus
  Microsoft-remark `#NUM!` rejects (bad digit / places too small) — never
  either engine. Returns are text or `#NUM!` only (no float `General`).
## 2026-12-17 — FLOOR.PRECISE / CEILING.PRECISE / ISO.CEILING thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine absolute-significance
  floor/ceiling names `FLOOR.PRECISE` / `CEILING.PRECISE` / `ISO.CEILING`.
  Fixtures 4,723→4,735 (+12). Based on post-#396 `main` (`b8d74dc`); does not
  stack on open LOWER/UPPER/TRIM #392 or HEX2OCT/BIN2OCT/OCT2BIN #397; does not
  touch classic `FLOOR` / `CEILING` / `FLOOR.MATH` / `CEILING.MATH`, IM*/database,
  PERCENTRANK-info, BIT*, regression, securities, ISERR*, CONVERT, SUMX*,
  DELTA/GESTEP, MINA/COUNTBLANK, MULTINOMIAL/SERIESSUM, LOWER/UPPER/TRIM,
  HEX2*/BIN2OCT/OCT2BIN, TEXT format-code, Spec12, Rank13, or ISLOGICAL surfaces.
- **Names:** `FLOOR.PRECISE`, `CEILING.PRECISE`, `ISO.CEILING` only. Case ids
  avoid the ten existing tip `floor-precise-*` / `ceiling-precise-*` /
  `iso-ceiling-*` rows and sibling densify lanes.
- **Expected values:** Microsoft Support published table rows and zero remarks,
  plus independent absolute-significance floor/ceiling-of-multiple arithmetic
  (`s * floor(number/s)` / `s * ceil(number/s)` with `s = |significance|`) —
  never either engine. Exact integers and `.5` multiples only (no float
  `General` without an Excel pin).
## 2026-12-17 — STDEVPA / VARA / VARPA thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine A-aggregate
  population / sample stdev and variance leftovers `STDEVPA` / `VARA` /
  `VARPA` left at one / one / two cases after #355 (and still thin after
  SKEW densify). Fixtures 4,771→4,783 (+12; 4+4+4). Stacked on
  SKEW/SKEW.P/DEVSQ densify tip (`a77b3c2` /
  `cursor/skew-skew-p-devsq-densify-9170`). Does not touch `STDEVA`,
  `AVERAGEA`, `MAXA`, `MINA`, SKEW*, DEVSQ, COVARIANCE*, CORREL/SLOPE, or
  other densify lanes.
- **Names:** `STDEVPA`, `VARA`, `VARPA` only. Case ids avoid existing tip
  `stdevpa-*` / `vara-*` / `varpa-*` rows and sibling densify lanes.
- **Expected values:** Microsoft STDEVPA / VARA / VARPA published remarks /
  example digits and independent A-aggregate arithmetic (TRUE→1, FALSE→0;
  text in refs ignored) — never either engine. Floats wrapped in `ROUND`
  to published digit counts where needed.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-17 — SKEW / SKEW.P / DEVSQ thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine sample / population
  skewness and sum-of-squared-deviations leftovers `SKEW` / `SKEW.P` /
  `DEVSQ` left at two / one / one cases after #355 (and still thin after
  COVARIANCE densify). Fixtures 4,759→4,771 (+12; 4+4+4). Stacked on
  COVARIANCE.P/S densify tip (`e910498` /
  `cursor/covariance-p-s-densify-447b`). Does not touch `AVEDEV`, `KURT`,
  `COVAR`, COVARIANCE*, CORREL/SLOPE, PEARSON/RSQ/INTERCEPT/STEYX/FORECAST*,
  or DEVSQ evaluator multiply simplify.
- **Names:** `SKEW`, `SKEW.P`, `DEVSQ` only. Case ids avoid existing tip
  `skew-*` / `skew-p-*` / `devsq-*` rows and sibling densify lanes.
- **Expected values:** Microsoft SKEW / SKEW.P / DEVSQ published remarks /
  example digits and independent skewness / Σ(x−x̄)² arithmetic — never
  either engine. Floats wrapped in `ROUND` to published digit counts.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-17 — COVARIANCE.P / COVARIANCE.S thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine population / sample
  covariance leftovers `COVARIANCE.P` / `COVARIANCE.S` left at two / one cases
  after #355 (CORREL/SLOPE densify left them thin). Fixtures 4,747→4,759
  (+12; 6+6). Stacked on CORREL/SLOPE densify tip (`6a889f7` /
  `cursor/correl-slope-densify-444d`). Does not touch `COVAR`, CORREL/SLOPE,
  PEARSON/RSQ/INTERCEPT/STEYX/FORECAST*, LINEST/LOGEST/TREND/GROWTH, SKEW*,
  DEVSQ, or other densify lanes.
- **Names:** `COVARIANCE.P`, `COVARIANCE.S` only. Case ids avoid existing tip
  `covariance-*` / `covar-*` rows and sibling densify lanes.
- **Expected values:** Microsoft COVARIANCE.P/S published remarks / example
  digits and independent `/n` vs `/n−1` covariance arithmetic — never either
  engine. Floats wrapped in `ROUND` to published digit counts.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-17 — CORREL / SLOPE thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine regression leftovers
  `CORREL` / `SLOPE` left at two cases each after #355. Fixtures 4,735→4,747
  (+12; 6+6). Stacked on NOT/OR densify tip (`2c14963` /
  `cursor/not-or-densify-001d`). Does not touch PEARSON/RSQ/INTERCEPT/STEYX/
  FORECAST*, LINEST/LOGEST/TREND/GROWTH, COVAR*, or other densify lanes.
- **Names:** `CORREL`, `SLOPE` only. Case ids avoid existing tip
  `correl-*` / `slope-*` rows and sibling densify lanes.
- **Expected values:** Microsoft CORREL/SLOPE published remarks / example
  digits and independent Pearson product-moment / OLS slope arithmetic —
  never either engine. Floats wrapped in `ROUND` to published or stated
  independent digit counts.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-17 — NOT / OR thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine logicals `NOT` /
  `OR`. Fixtures 4,723→4,735 (+12; 6+6). Based on post-#396 `main`
  (`b8d74dc`); parallel with in-flight FLOOR.PRECISE densify (restack if
  `formula-cases.jsonl` conflicts). Does not stack on open LOWER/UPPER/TRIM
  #392, HEX2 #397, TEXT 24h #398, Spec12 #388, Rank13 #393, or ISLOGICAL
  #390; does not touch XOR (already dense), AND/TRUE/FALSE/IF, IM*/database,
  PERCENTRANK-info, BIT*/octal, regression, securities, ISERR*, CONVERT,
  SUMX*, DELTA/GESTEP, MINA/COUNTBLANK, or MULTINOMIAL/SERIESSUM.
- **Names:** `NOT`, `OR` only. Case ids avoid existing tip `not` / `or` /
  `scalar-range-not-refused` / `sequence-or-array-consumer-profile` rows and
  sibling densify lanes.
- **Expected values:** Microsoft NOT/OR published remarks / example tables
  and independent exact boolean truth-table arithmetic — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-19 — Source compiler profile 27 ISERROR

- **Change:** Added scalar `ISERROR` to generated-source profile 27 for
  independent Rust and Python runtimes. Profiles 2–26 stay frozen (including
  ISERR, ISNA and XLOOKUP mode widening). Packaged CLI default moves to
  `graph-v27`. `iserror_value` type-tests the evaluated value after `unref`:
  TRUE for every supported Excel error, including `#N/A`; numbers, text,
  blanks, and logicals → FALSE (errors do not propagate). Ranges refused at
  compile time (`unsupported_shape`); wrong arity → `unsupported_formula`.
  Third `ISERR*` step on the source route; leaves `NA()` for a later profile.
- **Expected values:** Microsoft IS functions Example 2 + catalog
  `semantic_specs.ISERROR` on `fixtures/iserror-source-cases.v1.json` — exact
  booleans from cell-held errors and error literals; never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. No engine /
  densify / simplify / Rank 13 edits.

## 2026-12-18 — Source compiler profile 26 ISERR

- **Change:** Added scalar `ISERR` to generated-source profile 26 for
  independent Rust and Python runtimes. Profiles 2–25 stay frozen (including
  ISNA and XLOOKUP mode widening). Packaged CLI default moves to `graph-v26`.
  `iserr_value` type-tests the evaluated value after `unref`: TRUE for every
  supported Excel error except `#N/A`; `#N/A`, numbers, text, blanks, and
  logicals → FALSE (errors do not propagate). Ranges refused at compile time
  (`unsupported_shape`); wrong arity → `unsupported_formula`. Second `ISERR*`
  step on the source route; leaves `ISERROR` / `NA()` for later profiles.
- **Expected values:** Microsoft IS functions Example 2 + catalog
  `semantic_specs.ISERR` on `fixtures/iserr-source-cases.v1.json` — exact
  booleans from cell-held errors and error literals; never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. No engine /
  densify / simplify / Rank 13 edits.

## 2026-12-18 — Source compiler profile 25 ISNA

- **Change:** Added scalar `ISNA` to generated-source profile 25 for
  independent Rust and Python runtimes. Profiles 2–24 stay frozen (including
  XLOOKUP mode widening). Packaged CLI default moves to `graph-v25`.
  `isna_value` type-tests the evaluated value after `unref`: TRUE only for
  `#N/A`; other errors, numbers, text, blanks, and logicals → FALSE (errors do
  not propagate). Ranges refused at compile time (`unsupported_shape`); wrong
  arity → `unsupported_formula`. First `ISERR*` step on the source route;
  leaves `ISERR` / `ISERROR` / `NA()` for later profiles.
- **Expected values:** Microsoft IS functions Example 2 + catalog
  `semantic_specs.ISNA` on `fixtures/isna-source-cases.v1.json` — exact
  booleans from cell-held errors and error literals; never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. No engine /
  densify / simplify / Rank 13 edits.

## 2026-12-17 — Source compiler profile 24 XLOOKUP approx / wildcard

- **Change:** Widened generated-source XLOOKUP modes as profile 24
  (`FUNCTIONS_BY_VERSION[24]` same names through ISLOGICAL). Profiles 2–23 stay
  frozen — profile 6 remains exact-linear. Packaged CLI default moves to
  `graph-v24`. New `source_runtime_v24` accepts `match_mode` `-1/0/1/2` with
  linear `search_mode` `1/-1`; binary `±2` stays `unsupported_formula`; invalid
  other modes → `#VALUE!`. Approx + wildcard helpers are self-contained in the
  generated stdlib (no engine / Call-arm / `worksheet_functions` peels).
- **Expected values:** Microsoft XLOOKUP/XMATCH examples + independent
  arithmetic on range-backed fixtures
  (`fixtures/xlookup-modes-source-cases.v1.json`) — never either engine.
  Equivalence probe removes approx/wildcard/`search_mode_zero` divergences;
  binary rows stay pinned refusals on the generated route.
- **Boundary:** No `schema_version` / `model_version` bump. No new function
  name. Binary search, 2-D return / spill, and `XMATCH` source stay deferred.

## 2026-12-16 — Source compiler profile 23 ISLOGICAL

- **Change:** Added scalar `ISLOGICAL` to generated-source profile 23 for
  independent Rust and Python runtimes. Profiles 2–22 stay frozen; packaged CLI
  default moves to `graph-v23` (later tip moves default again). Runtime
  type-tests the evaluated value (no shared `number()` coercer): TRUE for
  Boolean `TRUE`/`FALSE` (`b` / `V::B`); numbers, text (including `"TRUE"` /
  `"FALSE"`), blanks, and errors → FALSE (errors do not propagate). Ranges
  refused at compile time (`unsupported_shape`); wrong arity →
  `unsupported_formula`. Continues the info batch after ISBLANK.
- **Expected values:** Microsoft IS functions + catalog type_profile exact
  booleans only (`ISLOGICAL(TRUE)`/`ISLOGICAL(FALSE)` = TRUE;
  `ISLOGICAL("TRUE")` / numbers / blanks / `#N/A` → FALSE) — never either
  engine.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN/EXP/DEGREES/RADIANS/TRUNC/PI/COS/SIN/ISNUMBER/ISTEXT/ISBLANK/ISLOGICAL
  remain `translated_source: not_implemented`. Profile 6 XLOOKUP stays
  exact-linear in generated source until profile 24.

## 2026-12-16 — Combined clock, regression and source profile checks

The combined corpus has 4,723 cases. Both engines compare clock boundaries
in serial units so that 59.5 seconds carries to the next minute even with a
date attached. Multi-predictor predictions retain the intercept terms until
the final sum. Additional cases cover large predictor offsets, subnormal
cross-products, exponent gaps and overflow. The two ISBLANK changes share
one profile 22 runtime per language.

## 2026-12-16 — TEXT 12-hour AM/PM / A/P clocks

- **Change:** Dual-engine `TEXT` format helpers deepen the ledger subset with
  Microsoft 12-hour clocks: `AM/PM` or `A/P` plus `H`/`HH` and optional
  `M`/`MM` minutes / `S`/`SS`. Independent day-fraction → clock arithmetic
  (exact dyadic fractions `0`/`0.25`/`0.5`/`0.75` and `TIME(...)` parts);
  uppercase meridiem spelling matches the MS `1:29 PM` overview shape as a
  Workbook Forge profile. 24-hour bare clocks and elapsed `[h]`/`[mm]`/`[ss]`
  stay refused. Day-fraction → seconds uses half-away-from-zero in both
  engines (locks `3/256` → `12:16:53 AM`). Fixtures 4,671→4,681 (+10 on
  post-#380 main incl. half-second pin; former `text-unsupported-ampm-profile`
  becomes hit coverage; new `text-unsupported-24h-clock-profile`). No
  `schema_version` / `model_version` bump.
- **Expected values:** Microsoft TEXT times prose + independent day-fraction /
  TIME arithmetic — never either engine.
- **Boundary:** Format helpers only (`worksheet_functions.*`); no Call-arm
  peels. Scientific subset unchanged from #340.

## 2026-12-16 — Evaluator peel (Rust positional text/date)

- **Change:** Behavior-preserving Rust-only move of `eval_call` bodies for
  positional text/date (`LEFT`/`RIGHT`/`MID`/`LEN`/`UPPER`/`LOWER`/`TRIM`/
  `SUBSTITUTE`/`FIND`/`SEARCH`/`DATE`/`MONTH`/`DAY`/`YEAR`/`DAYS`/`EDATE`/
  `EOMONTH`) into `worksheet_functions::positional_text_date_call`. The
  positional range-refuse / first-error / convert gate stays in `lib.rs`.
  `TEXTBEFORE`/`TEXTAFTER`/`TEXTSPLIT`, math positionals, Python, fixtures,
  and version numbers are unchanged.
- **Expected values:** Unchanged — Microsoft / Excel / independent arithmetic
  only; never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Follow-ups:
  optional TEXTBEFORE/TEXTAFTER + delimiter helpers; Python LEFT…EOMONTH
  mirror; coupon helpers / family dispatch map.

## 2026-12-16 — Source compiler profile 22 ISBLANK

- **Change:** Added scalar `ISBLANK` to generated-source profile 22 for
  independent Rust and Python runtimes. Profiles 2–21 stay frozen; packaged CLI
  default moves to `graph-v22`. Runtime blank-tests the evaluated value (no
  shared `number()` coercer): TRUE for empty cell/reference blank (`z` /
  `V::Z`); empty text `""`, numbers, logicals, non-blank text, and errors →
  FALSE (errors do not propagate). Ranges refused at compile time
  (`unsupported_shape`); wrong arity → `unsupported_formula`. Continues the
  info batch after ISTEXT.
- **Expected values:** Microsoft IS functions + catalog blank_profile exact
  booleans only (`ISBLANK` empty cell = TRUE; `ISBLANK("")` / numbers /
  logicals / text / `#N/A` → FALSE) — never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN/EXP/DEGREES/RADIANS/TRUNC/PI/COS/SIN/ISNUMBER/ISTEXT/ISBLANK
  remain `translated_source: not_implemented`. Profile 6 XLOOKUP stays
  exact-linear in generated source.

## 2026-12-16 — Source compiler profile 21 ISTEXT

- **Change:** Added scalar `ISTEXT` to generated-source profile 21 for
  independent Rust and Python runtimes. Profiles 2–20 stay frozen; packaged CLI
  default moves to `graph-v21`. Runtime type-tests the evaluated value (no
  shared `number()` coercer): TRUE for text tags including empty text `""`;
  numbers, logicals, blanks, and errors → FALSE (errors do not propagate).
  Ranges refused at compile time (`unsupported_shape`); wrong arity →
  `unsupported_formula`. Continues the info batch after ISNUMBER.
- **Expected values:** Microsoft IS functions + catalog type_profile exact
  booleans only (`ISTEXT("abc")=TRUE`, `ISTEXT("")=TRUE`, `ISTEXT("2")=TRUE`,
  numbers/logicals/blanks/`#N/A` → FALSE) — never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN/EXP/DEGREES/RADIANS/TRUNC/PI/COS/SIN/ISNUMBER/ISTEXT
  remain `translated_source: not_implemented`. Profile 6 XLOOKUP stays
  exact-linear in generated source.

## 2026-12-16 — MULTINOMIAL / SERIESSUM thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine math leftovers
  `MULTINOMIAL` / `SERIESSUM`. Fixtures 4,105→4,117 (+12). Stacked on
  MINA/COUNTBLANK densify (#376 on #374→…→BIT); does not touch IM*/database,
  PERCENTRANK-info, BIT*/octal, regression, securities, ISERR*, CONVERT,
  SUMX*, DELTA/GESTEP, or MINA/COUNTBLANK name sets.
- **Names:** `MULTINOMIAL`, `SERIESSUM` only. Case ids avoid the four existing
  main `multinomial*` / `seriessum*` rows and sibling densify lanes.
- **Expected values:** Independent exact multinomial coefficients
  `N!/(n1!…nk!)` and finite integer power-series partial sums
  `Σ a_i · x^(n+i·m)` — never either engine. No new float `General` SERIESSUM
  rows (MS cosine example already on tip).
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-16 — Multi-IV LOGEST / TREND / GROWTH

- **Change:** Dual-engine multi-IV `LOGEST` (exp of LINEST on `ln(y)`) plus
  multi-x `TREND`/`GROWTH` predictions in `worksheet_functions` (Python + Rust).
  Shared observation/new_x design with LINEST; coefficients `{mn,...,m1,b}`;
  singular designs `#NUM!`; new_x width/height mismatches `#REF!`. Fixtures
  4,673→4,695 (exact 2-IV exponential coeffs, ROUND stats, TREND/GROWTH
  predictions, wide-x log-space GROWTH + canceling TREND new_x). Coverage/catalog
  counts unchanged (already conformance-tested).
  Reuses centered/column-scaled/rank-aware multi-IV `fit_multiple` from the LINEST tip (exact-preserving observation anchors; frexp-aligned Dekker intercept products; scale-before-mean predictors and response; frexp-fold scale restore; frexp `X'X`/`X'y` without materializing `x/x_scale`; compensated `X'y` product sums with frexp overflow fallback; response-scaled residual SS with range-safe `y_scale` restore through stats; zero-safe scale restore; coeff-only skips residual squares; constant-predictor refuse; residuals in solve coords; crossed single-IV orientations; scaled SE via `(sey·√diag_scaled)/scale` without materializing unscaled covariance). Multi-x GROWTH predicts via `exp` of a range-safe log-space sum; multi-x TREND uses `_linest_sum_of_products` / `linest_sum_of_products` so canceling ±huge slope·x terms stay finite.
- **Deferred / skipped:** Microsoft collinear-column dropping; `FORECAST.ETS*`;
  worksheet spill.
- **Boundary:** No `schema_version`/`model_version` bump. Expected values from
  Microsoft shape rules and independent arithmetic (often via `ROUND`) —
  never from either engine. Array preview only. Did not edit `__init__.py` /
  `lib.rs` Call early arms.

## 2026-12-16 — Multi-IV LINEST (2+ independent variables)

- **Change:** Dual-engine `LINEST` multiple regression via normal equations in
  `worksheet_functions` (Python + Rust). Column (or transposed row) known_y's
  with multi-column/row known_x's return `{mn,...,m1,b}` and the optional stats
  block (se from `(X'X)^-1`, df=`n-k-1`, F with k numerator df). With `const`
  TRUE, predictors are centered before the solve so large-offset known_x stay
  well-conditioned (independent `{3,2,-199999995}` offset fixture). Predictor
  columns are max-abs scaled before a scale-aware pivot floor (coeffs and
  covariance transformed back) so mixed-unit full-rank designs succeed while
  centered collinear predictors still return `#NUM!`; predictor count is
  capped at the matrix 64-dimension bound and underdetermined designs refuse
  before allocating normal equations. Covariance unscale runs only when stats
  are requested so tiny-scale underflow cannot spoil coefficient-only results.
  Fixtures also pin exact 2-IV coefficients and ROUND/F/r² stats; singular
  designs `#NUM!` (no collinear-column drop). Covariance unscale divides each
  column scale separately so large-scale products do not overflow representable
  SE. Constant predictors with const TRUE stay zero after centering (no
  roundoff-normalized unit column); residuals use centered/scaled coordinates
  so large-offset perfect fits keep R²=1. Predictor means use an
  observation-sized anchor before averaging (predictors and response);
  equal-length single-predictor vectors keep the one-variable path across
  orientations. Intercept reconstruction keeps anchors and mean-shifts
  separate so large-magnitude means cannot round away the shift; coefficient-
  only fits return before residual squares so huge slopes cannot overflow
  `ssresid`. Multi-IV standard errors use scaled `(X'X)^-1` diagonals divided
  by column scales after the square root so an unrepresentable original-space
  covariance cannot spoil a representable SE. Intercept reconstruction
  frexp-aligns signed anchor/mean-shift products (with Dekker product errors)
  before a compensated sum; observation anchoring falls back when opposite-sign
  subtraction overflows or when `anchor+(value-anchor)` cannot restore a
  smaller observation; `X'y` uses raw working responses (no materialized
  `y/y_scale`) with a frexp/Dekker `(inv·scaled_x)·y/x_scale` fallback when
  intermediates overflow; residual/total SS use response-scaled coordinates
  so tiny finite y cannot underflow into a false perfect fit. Wide-range y
  (const TRUE/FALSE), huge finite y, canceling anchors, and tiny unused
  predictors cannot drop or overflow representable coeffs. Coverage/catalog
  counts unchanged (`LINEST` already conformance-tested); fixtures continued
  through densify packs on main, then +1 wide-xp-cancel → 4,672, then +1
  exp-bucket-residual → 4,673, then +1 expansion-overflow-round → 4,674.
  Displayed multi-IV SS restore uses range-safe `value·scale·scale` (no
  materialized `y_scale²`) so scales near `1e154` keep representable ssreg /
  ssresid. Multi-IV `X'y` uses compensated product sums so canceling huge y
  (e.g. `±1e16` with ±1 leftovers) cannot drop a unit from a representable
  cross-product. Predictor columns and the anchored response scale before mean
  subtraction so `±1.7e308` zero-anchor designs and asymmetric opposite-sign y
  stay finite; `X'X`/`X'y` frexp-fold
  `design·y/scale` so tiny predictors under a huge column scale are not lost.
  Working slopes use a direct normal-equation solve (exact zeros survive);
  response-scale restore frexp-folds `working·response_scale/x_scale` so a
  nonzero working slope cannot underflow through `/x_scale` before units are
  restored. Full-array scale-before-y-mean fixture `{0,1.7e308,0}`; combine
  response/x-scale underflow guard. Frexp product sums fold via a two-sum
  `(mantissa, exp)` expansion (not same-exponent bucket collapse) so canceling
  ±1e200 cross-products cannot underflow ±1e-200 terms (`{5e199,5e-201,0}`
  wide-xp-cancel) and same-exponent rounding residuals survive across bucket
  boundaries (`{4503599627370496,0.75,0}` exp-bucket-residual). Completing an
  expansion rounds as a whole before range-checking so a leading overflow-scale
  component with a canceling residual cannot spuriously `#NUM!` near
  `MAX_FLOAT` (`{2^970,-2^970,MAX_FLOAT}` expansion-overflow-round).
- **Deferred / skipped:** Microsoft
  collinear-column dropping; `FORECAST.ETS*`; worksheet spill.
- **Boundary:** No `schema_version`/`model_version` bump. Expected values from
  independent arithmetic (often via `ROUND`) only — never from either engine.
  Array preview only (no spill). Did not edit `__init__.py` / `lib.rs` Call
  early arms.

## 2026-12-17 — FILTERXML dual-engine

- **Change:** Dual-engine `FILTERXML(xml, xpath)` for local XML text and a
  bounded XPath profile (unprefixed name tests, `/` child, `//` descendant,
  `@attr` only). No `WEBSERVICE` / network. Invalid XML and undeclared namespace
  prefixes return `#VALUE!` per Microsoft. Zero matches and out-of-profile
  xpath (predicates, axes, functions, namespaces, wildcards) return `#VALUE!`
  as Workbook Forge profiles. One match is scalar text; two or more are a
  column `ArrayValue` without worksheet spill. Python parses via
  `xml_patterns`/ElementTree; Rust uses a hand-rolled DOM in the evaluator
  (no `quick-xml` / no XPath crate). Abbreviated `//name` excludes the
  context element; element matches are unique by node identity; Rust rejects
  duplicate attrs and literal `<` in attribute values and normalizes
  attribute whitespace like XML 1.0 / Python. Rust DOM construction caps
  nesting at `xml_patterns.MAX_XML_DEPTH` (128), rejects XML-forbidden
  character references, and requires whitespace between attributes.
- **Coverage:** implemented 469→470, catalog-only 52→51, fixtures 4,723→4,741
  (+18), sources 499→500, semantic specs 469→470.
- **Expecteds:** Microsoft FILTERXML page rules plus independent XPath on fixed
  XML literals (never either engine).
- **Deferred:** `WEBSERVICE`, `ENCODEURL`, full XPath 1.0, Excel Desktop
  observation, worksheet spill.

## 2026-12-16 — REGEXEXTRACT / REGEXREPLACE / REGEXTEST

- **Change:** Dual-engine `REGEXTEST`, `REGEXEXTRACT`, and `REGEXREPLACE`
  behind an explicit Excel-regex semantic profile (not a full PCRE2 claim).
  Shared subset covers Microsoft's documented examples; lookaround,
  PCRE `(?<name>…)` named capturing groups, pattern backreferences,
  possessive quantifiers, nested quantified groups, recursion/verbs, Unicode
  property escapes, and empty patterns refuse with `#VALUE!`. Escape- and
  class-aware refuse scans; `$` is absolute end; `$n`/`$$` replacement only.
  `REGEXEXTRACT` modes 1/2 return bounded `1×n` arrays (no spill).
- **Deps:** Rust `regex` 1.13.2 (MIT OR Apache-2.0) plus reviewed transitive
  crates in `catalog/dependency-licenses.json`.
- **Coverage:** implemented 466→469, catalog-only 55→52, fixtures 4,404→4,445
  (+41), sources 496→499, semantic specs 466→469.
- **Codex tip fix (`40674f4` follow-up):** ReDoS nested-group refuse; Rust
  `$1x` expander parity; `$` trailing-newline absolute-end; `\++` / `[?+]`
  false-refuse fixed with shared fixtures.
- **Codex tip fix (`fd22394` follow-up):** Bound `REGEXREPLACE` UTF-16 length
  while building; normalize adjacent empty matches (Python/PCRE-like) for
  replace/extract; fixtures for `a*`/`xx`, extract mode-1 width, and
  oversized replace `#VALUE!`.
- **Codex tip fix (`9df7243` follow-up):** ASCII-only `\w`/`\d`/`\s`/`\b`
  shorthands in both engines (Python `re.ASCII`; Rust ASCII rewrite with Unicode mode on so `.`/`[^…]`/`\W` stay UTF-8-safe).
- **Restack:** onto `main` @ `bafe82e` (through PI #348 / COS #358 and intervening source-compiler profiles).
- **Deferred:** full PCRE2 parity; Excel Desktop observation; ARRAYTOTEXT /
  BESSELJ / FORECAST.ETS* / LAMBDA / spill / INDIRECT remain out of scope.
- **Base:** Restacked onto `main` after #289 (`8a2c886`).

## 2026-12-16 — INDEX typed-vs-reference second mark

- **Change:** Dual-engine INDEX attaches reference provenance only when its
  first argument is a cell, range, or already-referenced value; a typed value
  or computed array stays typed. `COUNT`/`AND`/`OR` and selecting functions
  honor that mark, so `=COUNT(INDEX(TRUE,1))` is 1 and
  `=SUM(IF(TRUE,INDEX(TRUE,1)))` is 1, while cell `INDEX` behind the same
  callers stays a reference. Typed INDEX in a criteria slot is `#VALUE!` like
  a typed literal. One-cell INDEX is accepted as an `HLOOKUP` table the same
  way as a direct cell. Fourteen shared fixtures (including one-cell
  `INDEX(OFFSET(…))`); no version bump.
- **Docs:** `behavior-profiles.md` records the second mark; CONTEXT/README
  fixture counts 4,404→4,418.
- **Follow-up:** one-cell OFFSET returns a bare scalar and relies on AST
  `returns_reference`; INDEX now treats that first argument as a reference
  source so `COUNT(INDEX(OFFSET(A1,0,0),1))` stays 0 with TRUE.

## 2026-12-16 — Evaluator peels (Python TVM catch-up + AMOR*)

- **Change:** Zero-behavior moves: Python TVM payment family (`FV`/`PV`/`PMT`/
  `IPMT`/`PPMT`/`CUMIPMT`/`CUMPRINC` + log helpers) from `__init__.py` into
  `worksheet_functions.py` (parity with the earlier Rust TVM peel); both
  engines move `AMORLINC`/`AMORDEGRC` into `worksheet_functions.*`. No fixture
  or version bump. Scalar math/XOR were already peeled (#279).
- **Left in entry modules:** coupon day-count helpers; Rust positional
  text/date tails (`LEFT`…`EOMONTH`, `TEXTBEFORE`/`TEXTAFTER`; delimiter
  helper still shared with TEXTSPLIT).
- **Docs:** P1-B1 advanced; insights audit regenerated.
- **Restack note:** Rebased onto `main` through #287 (`33824d1`).

## 2026-12-16 — Spec 12 nine-function composition catalog

- **Change:** Composition extract / place allowlist expands from `SUM` / `IF`
  to the closed nine-function primitive catalog: `AVERAGE`, `MIN`, `MAX`,
  `COUNT`, `IFERROR`, `ROUND`, `ABS` (plus existing arithmetic / `SUM` /
  `IF`). Aggregate range flattening and place fold-back cover all five
  flatten hosts. Shared `fixtures/composition-cases.jsonl` gains happy-path
  and `profile_difference` cases (bool/text under AVERAGE / COUNT; text under
  AVERAGE). Expecteds from independent arithmetic / Microsoft profile notes;
  never either engine. No `schema_version` / `model_version` bump.
- **Out of slice:** array constants, spill, structured refs, defined-name
  placement, agent `extract` operation, adding `NA` to the catalog.

## 2026-12-16 — Docs hygiene (insights ranks / leftovers narrative)

- **Change:** Docs-only. Marked insights implementation ranks 1 and 5 as
  closed (type/info and bitwise+BASE/DECIMAL already shipped). Rewrote §2
  “odd first/last remain” (ODDF*/ODDL* shipped 2026-12-15). Confirmed
  grammar already split: `function.let` = `conformance-tested`,
  `function.lambda` = `catalogued`. Leftovers unchanged: `ARRAYTOTEXT`,
  `BESSELJ`, `FORECAST.ETS*`, LAMBDA/host families.
- **Restack note:** Rebased onto `main` through #285 / #294, profile
  batches #299–#346, and #351 (tip `762f376`). Kept their `profile_class` /
  P1-D2 / evidence-grades Current values wording; did not reintroduce “all
  unclassified” or the stale 222 floor. Scope snapshot on tip already
  defers fixture counts to the appendix (4,404).
- **Boundary:** No evaluator or catalog behavior change; no
  `schema_version` / `model_version` bump.

## 2026-12-16 — IM*/database densify (twenty-sixth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMDIV`, `IMSQRT`, `IMPOWER`, `IMLOG2`,
  `IMPRODUCT`, `IMSUM`, `IMLOG10`, `DCOUNTA`. Fixtures 4,392→4,404.
  Excel-blocked float `IM*` densify stays deferred. All twelve plan backlog
  ids were free on the densify batch-25 tip (no optional swaps); batch-25
  optional identities `#1–7` / `#12` were unused on that tip and are promoted
  here.
- **Expected values:** Independent IMSUB(14,14)→`"0"` / IMDIV(14,14)→`"1"` /
  IMSQRT(784)→`"28"` / IMPOWER(24,0)→`"1"` / IMLOG2(134217728)→`"27"` /
  IMPRODUCT(14,14)→`"196"` / IMSUM(14,14)→`"28"` / IMLOG2(268435456)→`"28"` /
  IMLOG10(1000000000000000)→`"15"` / IMSQRT(841)→`"29"` / IMPOWER(25,0)→`"1"`;
  independent DCOUNTA of Apple-or-Pear Ages `{20,12,15,8,9}` = 5 — never
  either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (twenty-fifth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMDIV`, `IMSQRT`, `IMPOWER`, `IMLOG2`,
  `IMPRODUCT`, `IMSUM`, `IMLOG10`, `DCOUNT`. Fixtures 4,380→4,392.
  Excel-blocked float `IM*` densify stays deferred. All twelve plan backlog
  ids were free on the densify batch-24 tip (no optional swaps); batch-24
  optional identities `#1–7` / `#12` were unused on that tip and are promoted
  here.
- **Expected values:** Independent IMSUB(13,13)→`"0"` / IMDIV(13,13)→`"1"` /
  IMSQRT(676)→`"26"` / IMPOWER(22,0)→`"1"` / IMLOG2(33554432)→`"25"` /
  IMPRODUCT(13,13)→`"169"` / IMSUM(13,13)→`"26"` / IMLOG2(67108864)→`"26"` /
  IMLOG10(100000000000000)→`"14"` / IMSQRT(729)→`"27"` / IMPOWER(23,0)→`"1"`;
  independent DCOUNT of Apple-or-Pear Ages `{20,12,15,8,9}` = 5 — never
  either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (twenty-fourth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMDIV`, `IMSQRT`, `IMPOWER`, `IMLOG2`,
  `IMPRODUCT`, `IMSUM`, `IMLOG10`, `DMIN`. Fixtures 4,368→4,380.
  Excel-blocked float `IM*` densify stays deferred. All twelve plan backlog
  ids were free on the densify batch-23 tip (no optional swaps); batch-23
  optional identities `#1–7` / `#12` were unused on that tip and are promoted
  here.
- **Expected values:** Independent IMSUB(12,12)→`"0"` / IMDIV(12,12)→`"1"` /
  IMSQRT(576)→`"24"` / IMPOWER(20,0)→`"1"` / IMLOG2(8388608)→`"23"` /
  IMPRODUCT(12,12)→`"144"` / IMSUM(12,12)→`"24"` / IMLOG2(16777216)→`"24"` /
  IMLOG10(10000000000000)→`"13"` / IMSQRT(625)→`"25"` / IMPOWER(21,0)→`"1"`;
  independent DMIN of Apple-or-Pear Ages `{20,12,15,8,9}` = 8 — never
  either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (twenty-third slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMDIV`, `IMSQRT`, `IMPOWER`, `IMLOG2`,
  `IMPRODUCT`, `IMSUM`, `IMLOG10`, `DMAX`. Fixtures 4,356→4,368.
  Excel-blocked float `IM*` densify stays deferred. All twelve plan backlog
  ids were free on the densify batch-22 tip (no optional swaps); batch-22
  optional identities `#1–7` / `#12` were unused on that tip and are promoted
  here.
- **Expected values:** Independent IMSUB(11,11)→`"0"` / IMDIV(11,11)→`"1"` /
  IMSQRT(484)→`"22"` / IMPOWER(18,0)→`"1"` / IMLOG2(2097152)→`"21"` /
  IMPRODUCT(11,11)→`"121"` / IMSUM(11,11)→`"22"` / IMLOG2(4194304)→`"22"` /
  IMLOG10(1000000000000)→`"12"` / IMSQRT(529)→`"23"` / IMPOWER(19,0)→`"1"`;
  independent DMAX of Apple-or-Pear Ages `{20,12,15,8,9}` = 20 — never
  either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (twenty-second slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMDIV`, `IMSQRT`, `IMPOWER`, `IMLOG2`,
  `IMPRODUCT`, `IMSUM`, `IMLOG10`, `DSUM`. Fixtures 4,344→4,356.
  Excel-blocked float `IM*` densify stays deferred. All twelve plan backlog
  ids were free on the densify batch-21 tip (no optional swaps); batch-21
  optional identities `#1–7` / `#12` were unused on that tip and are promoted
  here.
- **Expected values:** Independent IMSUB(10,10)→`"0"` / IMDIV(10,10)→`"1"` /
  IMSQRT(400)→`"20"` / IMPOWER(16,0)→`"1"` / IMLOG2(524288)→`"19"` /
  IMPRODUCT(10,10)→`"100"` / IMSUM(10,10)→`"20"` / IMLOG2(1048576)→`"20"` /
  IMLOG10(100000000000)→`"11"` / IMSQRT(441)→`"21"` / IMPOWER(17,0)→`"1"`;
  independent DSUM of Apple-or-Pear Ages `{20,12,15,8,9}` = 64 — never
  either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (twenty-first slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMDIV`, `IMSQRT`, `IMPOWER`, `IMLOG2`,
  `IMPRODUCT`, `IMSUM`, `IMLOG10`, `DPRODUCT`. Fixtures 4,332→4,344.
  Excel-blocked float `IM*` densify stays deferred. All twelve plan backlog
  ids were free on the densify batch-20 tip (no optional swaps); batch-20
  optional identities `#1–7` / `#12` were unused on that tip and are promoted
  here.
- **Expected values:** Independent IMSUB(9,9)→`"0"` / IMDIV(9,9)→`"1"` /
  IMSQRT(324)→`"18"` / IMPOWER(14,0)→`"1"` / IMLOG2(131072)→`"17"` /
  IMPRODUCT(9,9)→`"81"` / IMSUM(9,9)→`"18"` / IMLOG2(262144)→`"18"` /
  IMLOG10(10000000000)→`"10"` / IMSQRT(361)→`"19"` / IMPOWER(15,0)→`"1"`;
  independent DPRODUCT of Apple-or-Pear Heights 18×12×14×9×8=217728 — never
  either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (twentieth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMDIV`, `IMSQRT`, `IMPOWER`, `IMLOG2`,
  `IMPRODUCT`, `IMSUM`, `IMLOG10`, `DCOUNTA`. Fixtures 4,320→4,332.
  Excel-blocked float `IM*` densify stays deferred. All twelve plan backlog
  ids were free on the densify batch-19 tip (no optional swaps).
- **Expected values:** Independent IMSUB(8,8)→`"0"` / IMDIV(8,8)→`"1"` /
  IMSQRT(256)→`"16"` / IMPOWER(12,0)→`"1"` / IMLOG2(32768)→`"15"` /
  IMPRODUCT(8,8)→`"64"` / IMSUM(8,8)→`"16"` / IMLOG2(65536)→`"16"` /
  IMLOG10(1000000000)→`"9"` / IMSQRT(289)→`"17"` / IMPOWER(13,0)→`"1"`;
  independent DCOUNTA of Apple-or-Pear Heights is 5 — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (nineteenth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMDIV`, `IMSQRT`, `IMPOWER`, `IMLOG2`,
  `IMPRODUCT`, `IMSUM`, `IMLOG10`, `DCOUNT`. Fixtures 4,308→4,320.
  Excel-blocked float `IM*` densify stays deferred. All twelve plan backlog
  ids were free on the densify batch-18 tip (no optional swaps).
- **Expected values:** Independent IMSUB(7,7)→`"0"` / IMDIV(7,7)→`"1"` /
  IMSQRT(196)→`"14"` / IMPOWER(10,0)→`"1"` / IMLOG2(8192)→`"13"` /
  IMPRODUCT(7,7)→`"49"` / IMSUM(7,7)→`"14"` / IMLOG2(16384)→`"14"` /
  IMLOG10(100000000)→`"8"` / IMSQRT(225)→`"15"` / IMPOWER(11,0)→`"1"`;
  independent DCOUNT of Apple-or-Pear Heights is 5 — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (eighteenth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMDIV`, `IMSQRT`, `IMPOWER`, `IMLOG2`,
  `IMPRODUCT`, `IMSUM`, `IMLOG10`, `DMIN`. Fixtures 4,296→4,308.
  Excel-blocked float `IM*` densify stays deferred. All twelve plan backlog
  ids were free on the densify batch-17 tip (no optional swaps).
- **Expected values:** Independent IMSUB(6,6)→`"0"` / IMDIV(6,6)→`"1"` /
  IMSQRT(144)→`"12"` / IMPOWER(8,0)→`"1"` / IMLOG2(2048)→`"11"` /
  IMPRODUCT(6,6)→`"36"` / IMSUM(6,6)→`"12"` / IMLOG2(4096)→`"12"` /
  IMLOG10(10000000)→`"7"` / IMSQRT(169)→`"13"` / IMPOWER(9,0)→`"1"`;
  independent DMIN of Apple-or-Pear Heights is 8 — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (seventeenth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMDIV`, `IMSQRT`, `IMPOWER`, `IMLOG2`,
  `IMPRODUCT`, `IMSUM`, `IMLOG10`, `DMAX`. Fixtures 4,284→4,296.
  Excel-blocked float `IM*` densify stays deferred. All twelve plan backlog
  ids were free on the densify batch-16 tip (no optional swaps).
- **Expected values:** Independent IMSUB(5,5)→`"0"` / IMDIV(5,5)→`"1"` /
  IMSQRT(121)→`"11"` / IMPOWER(7,0)→`"1"` / IMLOG2(1024)→`"10"` /
  IMPRODUCT(5,5)→`"25"` / IMSUM(5,5)→`"10"` / IMLOG2(512)→`"9"` /
  IMLOG10(1000000)→`"6"` / IMSQRT(100)→`"10"` / IMPOWER(6,0)→`"1"`;
  independent DMAX of Apple-or-Pear Heights is 18 — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (sixteenth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMPRODUCT`, `IMSUM`, `IMLOG2`, `IMLOG10`,
  `IMSQRT`, `IMPOWER`, `DSUM`, `IMSUB`, `IMDIV`. Fixtures 4,272→4,284.
  Excel-blocked float `IM*` densify stays deferred. Plan cases
  `imsub-three-minus-three`, `imdiv-three-over-three`, `imsqrt-of-thirty-six`,
  `impower-four-to-zero`, and `imlog2-of-sixty-four` were already on the densify
  batch-15 tip, so optionals `imsub-four-minus-four`,
  `imdiv-four-over-four`, `imsqrt-of-eighty-one`, `impower-minus-one-to-zero`,
  and `imlog2-of-two-fifty-six` replaced them.
- **Expected values:** Independent IMPRODUCT(4,4)→`"16"` / IMSUM(4,4)→`"8"` /
  IMLOG2(128)→`"7"` / IMLOG10(100000)→`"5"` / IMSQRT(49)→`"7"` /
  IMPOWER(5,0)→`"1"`; independent DSUM of Apple-or-Pear Heights is 61;
  independent IMSUB(4,4)→`"0"` / IMDIV(4,4)→`"1"` / IMSQRT(81)→`"9"` /
  IMPOWER(-1,0)→`"1"` / IMLOG2(256)→`"8"` — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (fifteenth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMLOG2`, `IMLOG10`, `IMSQRT`, `IMPOWER`,
  `IMPRODUCT`, `IMSUM`, `DGET`, `IMSUB`, `IMDIV`. Fixtures 4,260→4,272.
  Excel-blocked float `IM*` densify stays deferred. Plan cases
  `imsub-two-minus-two`, `imdiv-two-over-two`, `imsqrt-of-sixteen`,
  `impower-i-to-zero`, and `imlog2-of-sixteen` were already on the densify
  batch-14 tip, so optionals `imsub-three-minus-three`,
  `imdiv-three-over-three`, `imsqrt-of-thirty-six`, `impower-four-to-zero`,
  and `imlog2-of-sixty-four` replaced them.
- **Expected values:** Independent IMLOG2(32)→`"5"` / IMLOG10(10000)→`"4"` /
  IMSQRT(25)→`"5"`; independent IMPOWER(3,0)→`"1"`; independent
  IMPRODUCT(3,3)→`"9"` / IMSUM(3,3)→`"6"`; independent DGET of Apple-or-Pear
  Profits is `#NUM!` (multi-match); independent IMSUB(3,3)→`"0"` /
  IMDIV(3,3)→`"1"` / IMSQRT(36)→`"6"` / IMPOWER(4,0)→`"1"` /
  IMLOG2(64)→`"6"` — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (fourteenth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMLOG2`, `IMLOG10`, `IMSQRT`, `IMPOWER`,
  `IMPRODUCT`, `IMSUM`, `DCOUNTA`, `IMSUB`, `IMDIV`. Fixtures 4,248→4,260.
  Excel-blocked float `IM*` densify stays deferred. Plan cases
  `imcosh-of-zero`, `imsinh-of-zero`, `imsech-of-zero`, `imsec-of-zero`, and
  `imtan-of-zero` were already on the densify batch-13 tip, so optionals
  `imsub-two-minus-two`, `imdiv-two-over-two`, `imsqrt-of-sixteen`,
  `impower-i-to-zero`, and `imlog2-of-sixteen` replaced them.
- **Expected values:** Independent IMLOG2(4)→`"2"` / IMLOG10(1000)→`"3"` /
  IMSQRT(9)→`"3"`; independent IMPOWER(2,0)→`"1"`; independent
  IMPRODUCT(2,2)→`"4"` / IMSUM(2,2)→`"4"`; independent DCOUNTA of
  Apple-or-Pear Profits is 5; independent IMSUB(2,2)→`"0"` / IMDIV(2,2)→`"1"`
  / IMSQRT(16)→`"4"` / IMPOWER("i",0)→`"1"` / IMLOG2(16)→`"4"` — never either
  engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (thirteenth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMABS`, `IMSUM`, `IMSUB`, `IMPRODUCT`, `IMDIV`,
  `DPRODUCT`, `IMPOWER`, `IMCOSH`, `IMSINH`, `IMSECH`, `IMSEC`, `IMTAN`.
  Fixtures 4,236→4,248. Excel-blocked float `IM*` densify stays deferred.
  Plan cases `imconjugate-of-minus-one` and `imaginary-of-minus-one` were
  already on the densify batch-12 tip; `imreal-of-minus-one`, `imexp-of-zero`,
  and `imsqrt-of-one` were also already present (and plan optionals
  `imcos-of-zero` / `imsin-of-zero` were taken earlier), so optionals
  `imcosh-of-zero`, `imsinh-of-zero`, `imsech-of-zero`, `imsec-of-zero`, and
  `imtan-of-zero` replaced them.
- **Expected values:** Independent IMABS(−1)→1; independent IMSUM(0,0)→`"0"` /
  IMSUB(0,0)→`"0"` / IMPRODUCT(0,1)→`"0"` / IMDIV(0,1)→`"0"`; independent
  DPRODUCT of Apple-or-Pear Profits `{105,96,75,77,45}` is 2619540000;
  independent IMPOWER(1,0)→`"1"`; independent IMCOSH(0)→`"1"` / IMSINH(0)→`"0"`
  / IMSECH(0)→`"1"` / IMSEC(0)→`"1"` / IMTAN(0)→`"0"` — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (twelfth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMAGINARY`, `IMCONJUGATE`, `IMLOG10`, `IMLOG2`,
  `IMABS`, `IMPRODUCT`, `IMDIV`, `IMSUB`, `DCOUNT`, `IMSUM`. Fixtures
  4,224→4,236. Excel-blocked float `IM*` densify stays deferred. Plan cases
  `imlog10-of-one` and `imlog2-of-one` were already on the densify batch-11
  tip, so optionals `imaginary-of-minus-one` and `imconjugate-of-minus-one`
  replaced them.
- **Expected values:** Independent IMAGINARY(−1)→0; independent
  IMCONJUGATE(−1)→`"-1"`; independent IMLOG10(10)→`"1"` / IMLOG2(2)→`"1"`;
  independent IMABS(`-i`)→1; independent IMCONJUGATE(`i`)→`"-i"`; independent
  IMPRODUCT(1,1)→`"1"` / IMDIV(1,1)→`"1"` / IMSUB(1,1)→`"0"`; independent
  DCOUNT of five numeric Apple-or-Pear Profits; independent IMSUM(1,−1)→`"0"`
  / IMPRODUCT(−1,−1)→`"1"` — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (eleventh slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMABS`, `IMCONJUGATE`, `DMAX`, `IMREAL`,
  `IMAGINARY`, `DSUM`, `IMLOG10`, `IMLOG2`. Fixtures 4,212→4,224.
  Excel-blocked float `IM*` densify stays deferred. Plan case
  `imdiv-minus-i-over-i` was already on the densify batch-10 tip (optional
  `imlog10-of-one`); plan `imsqrt-of-minus-one` swapped for optional
  `imlog2-of-one` because polar √(−1) currently emits a float real residue
  (same deferred class as `impower-i-squared`).
- **Expected values:** Independent IMSUB `i-0`→`"i"`; independent IMABS
  `|0|=0` / `|1|=1` / `|i|=1`; independent IMCONJUGATE(1)→`"1"`; independent
  max of Apple-or-Pear Profits `{105,96,75,77,45}` is 105; independent
  IMREAL(1)→1 / IMREAL(0)→0 / IMAGINARY(1)→0; independent sum of those
  Profits is 398; independent IMLOG10(1)→`"0"` / IMLOG2(1)→`"0"` — never
  either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (tenth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMPOWER`, `DCOUNT`, `IMDIV`, `IMABS`, `IMSQRT`,
  `IMSUM`, `IMPRODUCT`, `IMREAL`, `IMAGINARY`, `DMIN`. Fixtures 4,200→4,212.
  Excel-blocked float `IM*` densify stays deferred. Plan case
  `impower-minus-one-squared` swapped for optional `imdiv-minus-i-over-i`
  because polar `(-1)^2` currently emits a float imag residue (same deferred
  class as `impower-i-squared`); expected values stay independent arithmetic.
- **Expected values:** Microsoft IMPOWER logical `#VALUE!` (same refuse as
  IMABS / IMCOS); independent DCOUNT of five numeric Apple-or-Pear Yields;
  independent IMDIV `i/i`→`"1"`; independent IMABS `|3+4i|=5`; independent
  IMSQRT(0)→`"0"` / IMSQRT(1)→`"1"`; independent IMSUM / IMPRODUCT of unit
  minus-imag →`"-i"`; independent IMREAL(`-1`)→−1 / IMAGINARY(0)→0;
  independent IMDIV `-i/i`→`"-1"`; independent min of Apple-or-Pear
  Profits `{105,96,75,77,45}` is 45 — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (ninth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMPRODUCT`, `IMABS`, `IMSUB`, `DCOUNTA`, `IMSIN`,
  `IMCOS`, `IMSUM`, `IMREAL`, `IMAGINARY`, `IMCONJUGATE`. Fixtures 4,188→4,200.
  Excel-blocked float `IM*` densify stays deferred.
- **Expected values:** Independent IMPRODUCT non-complex text `#NUM!` (same
  parse rule as IMABS / prior densify); independent IMABS `|4|=4`; independent
  IMSUB `z-0`→`"3+4i"`; independent DCOUNTA of five nonblank Apple-or-Pear
  Yields; independent IMSIN(0)→`"0"` / IMCOS(0)→`"1"`; independent IMSUM /
  IMPRODUCT of unit imag →`"i"`; independent IMSUB `i-i`→`"0"`; independent
  IMREAL(`"i"`)→0 / IMAGINARY(`"i"`)→1; independent IMCONJUGATE(`"-i"`)→`"i"`
  — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (eighth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSUB`, `IMDIV`, `IMSUM`, `IMPRODUCT`, `IMPOWER`,
  `DMIN`. Fixtures 4,176→4,188. Excel-blocked float `IM*` densify stays
  deferred.
- **Expected values:** Independent logical `#VALUE!` for IMSUB/IMDIV/IMSUM/
  IMPRODUCT and non-complex text `#NUM!` for IMSUB/IMDIV/IMSUM (same
  parse/refuse rules as IMABS / prior densify); independent IMPOWER `1^5`→`"1"`;
  independent IMDIV `z/1`→`"3+4i"`; independent IMSUM of `-1`→`"-1"`;
  independent IMPRODUCT of `-1`→`"-1"`; independent min of Apple-or-Pear Yields
  `{14,10,6,10,8}` is 6 — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (seventh slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMARGUMENT`, `IMCONJUGATE`, `IMSUM`, `IMREAL`,
  `IMAGINARY`, `IMPRODUCT`, `DMAX`. Fixtures 4,164→4,176. Excel-blocked float
  `IM*` densify stays deferred.
- **Expected values:** Independent logical `#VALUE!` for
  IMARGUMENT/IMCONJUGATE/IMAGINARY and non-complex text `#NUM!` for
  IMCONJUGATE/IMREAL/IMAGINARY (same parse/refuse rules as IMABS / prior densify);
  independent IMCONJUGATE of `0`→`"0"`; independent IMSUM of `1`→`"1"`;
  independent IMSUM `i+(-i)`→`"0"`; independent IMPRODUCT of `0`→`"0"`;
  independent IMREAL of `-i` is 0; independent max of Apple-or-Pear Yields
  `{14,10,6,10,8}` is 14 — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (sixth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMSIN`, `IMEXP`, `IMLN`, `IMSQRT`, `IMLOG10`,
  `IMLOG2`, `IMARGUMENT`, `IMREAL`, `IMDIV`, `IMAGINARY`, `IMPOWER`,
  `DPRODUCT`. Fixtures 4,152→4,164. Excel-blocked float `IM*` densify stays
  deferred.
- **Expected values:** Independent logical `#VALUE!` for
  IMSIN/IMEXP/IMLN/IMSQRT/IMLOG10/IMLOG2/IMREAL and non-complex text `#NUM!`
  for IMARGUMENT (same parse/refuse rules as IMABS / prior densify);
  independent IMDIV `(10+20i)/2`→`"5+10i"`; independent imag part of `4` is 0;
  independent IMPOWER `2^3`→`"8"`; independent product of Apple-or-Pear Yields
  `{14,10,6,10,8}` is 67200 — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (fifth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMCOSH`, `IMSINH`, `IMSECH`, `IMCSCH`, `IMCOT`,
  `IMCSC`, `IMTAN`, `IMSEC`, `IMLOG10`, `IMLOG2`, `IMPRODUCT`, `DSUM`. Fixtures
  4,140→4,152. Excel-blocked float `IM*` densify stays deferred.
- **Expected values:** Independent non-complex text `#NUM!` for
  IMCOSH/IMCSCH/IMCSC/IMTAN/IMLOG10/IMLOG2 and logical `#VALUE!` for
  IMSINH/IMSECH/IMCOT/IMSEC (same parse/refuse rules as IMABS / prior densify);
  independent IMPRODUCT `i*i`→`"-1"`; independent sum of Apple-or-Pear Yields
  `{14,10,6,10,8}` is 48 — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (fourth slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMCOSH`, `IMSINH`, `IMSECH`, `IMCSCH`, `IMCOT`,
  `IMCSC`, `IMPRODUCT`, `IMSUM`, `IMAGINARY`, `DAVERAGE`. Fixtures
  4,128→4,140. Excel-blocked float `IM*` densify stays deferred.
- **Expected values:** Independent logical `#VALUE!` for IMCOSH/IMCSCH/IMCSC
  and non-complex text `#NUM!` for IMSINH/IMSECH/IMCOT (same parse/refuse
  rules as IMABS / batch-1 IMCOS); independent IMPRODUCT/IMSUM identities
  (`"1"`, `"0"`); independent imag part of `-i` is −1; independent mean of
  Apple-or-Pear Yields `{14,10,6,10,8}` is 48/5=9.6 — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (third slice)

- **Change:** Added 12 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMARGUMENT`, `IMREAL`, `IMCONJUGATE`, `IMDIV`,
  `IMSUB`, `IMCOS`, `IMLN`, `IMSQRT`, `IMTAN`, `IMSEC`, `DCOUNT`, `DSTDEV`.
  Fixtures 4,116→4,128. Excel-blocked float `IM*` densify stays deferred.
- **Expected values:** Independent exact argument/real/conjugate/div/sub edges
  (`0`, `7`, `"5"`, `"1"`, `"0"`); independent non-complex text `#NUM!` for
  IMCOS/IMLN/IMSQRT/IMSEC and logical `#VALUE!` for IMTAN (same parse/refuse
  rules as IMABS / batch-1 IMCOS); Microsoft DCOUNT height-band Age count 1;
  independent sample stdev of Apple-or-Pear Yields `{14,10,6,10,8}` as
  `ROUND(√8.8,8)=2.96647939` — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (second slice)

- **Change:** Added 6 shared fixture cases densifying remaining ready-now
  `IM*` / database names: `IMLOG10`, `IMLOG2`, `DVARP`, `DSTDEVP`, `IMSIN`,
  `IMEXP`. Fixtures 4,110→4,116. Excel-blocked float `IM*` densify stays
  deferred.
- **Expected values:** Independent exact complex text (`"2"`, `"3"`);
  independent population variance / stdev of Apple-or-Pear Yields
  `{14,10,6,10,8}` (7.04 and `ROUND(√7.04,8)=2.65329983`); independent
  non-complex text `#NUM!` for IMSIN/IMEXP (same parse rule as IMABS) —
  never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — IM*/database densify (first slice)

- **Change:** Added 12 shared fixture cases densifying 1-mention `IM*` /
  database names: `IMCONJUGATE`, `IMSUB`, `IMCOS`, `IMPOWER`, `IMSQRT`,
  `IMEXP`, `IMLN`, `DMAX`, `DMIN`, `DPRODUCT`, `DVAR`, `DCOUNTA` (IMPOWER via
  nonnumeric `#VALUE!`; polar `i^2` deferred). Fixtures 4,098→4,110.
  Excel-blocked float `IM*` densify and ready-now `DVARP`/`DSTDEVP` Yield
  backlog stay for a later pass.
- **Expected values:** Microsoft IMCOS logical `#VALUE!` remark; Microsoft
  IMPOWER nonnumeric power `#VALUE!` (substituted for polar `i^2`→`"-1"`, which
  needs an Excel pin / near-zero imag peel); independent exact complex text
  (`"-i"`, `"3+2i"`, `"2"`, `"1"`, `"0"`); Microsoft tree-table
  DMAX/DMIN/DPRODUCT/DVAR/DCOUNTA examples (96 / 75 / 800 / 8.8 / 1) — never
  either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; no REGEX.

## 2026-12-16 — Thin-fixture densification (1-mention aliases)

- **Change:** Added 89 shared fixture cases lifting 1-mention compatibility
  aliases (`BETAINV`, `BINOMDIST`, `CHIDIST`, `CHITEST`, `CONFIDENCE`, `COVAR`,
  `CRITBINOM`, `EXPONDIST`, `FTEST`, `HYPGEOMDIST`, `MODE`, `NEGBINOMDIST`,
  `NORMDIST`, `NORMSDIST`, `NORMSINV`, `PERCENTILE`, `PERCENTRANK`, `POISSON`,
  `QUARTILE`, `STDEV`, `STDEVP`, `TDIST`, `TTEST`, `VAR`, `VARP`, `WEIBULL`,
  `ZTEST`) and cheap statistical/engineering names (`GAUSS`, `PHI`,
  `STANDARDIZE`, `CHISQ.INV`, `CONFIDENCE.NORM`/`T`, `GAMMALN.PRECISE`,
  `FISHERINV`, `T.DIST.2T`, `NORMINV`, `BITOR`, `BITXOR`, `ERFC.PRECISE`).
  Fixtures 4,009→4,098. The twelve formerly zero-`shared_case_ids` names were
  already densified on 2026-12-15.
- **Expected values:** Microsoft function pages (via `ROUND` when printed
  digits are truncated), alias identity against modern counterparts, and
  independent arithmetic / MS domain `#NUM!` / `#N/A` / `#DIV/0!` remarks —
  never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump. `BETA.INV` remains unimplemented
  (no alias-identity fixture against it).
## 2026-12-16 — Evidence / profile_class expand batch 16 (REGEX* drain)

- **Change:** Docs + evidence count pins only (no engine, fixture, catalog
  flip, or version bump). The REGEX\* catalog growth (#286) landed
  `REGEXTEST` / `REGEXEXTRACT` / `REGEXREPLACE` already `semantic` under the
  Excel-regex profile in `docs/behavior-profiles.md` (claimed subset versus
  refuse list; extract modes; occurrence / `$n` / `$$` replacement). This
  batch records that post-volatile free-set drain and reconciles
  count-bearing prose to the live catalog: unclassified 0 / semantic 465 /
  cosmetic 4 on n 469 (volatile tip was 462 semantic on n 466; +3 REGEX\*).
  No reclaim; no new `cosmetic`; did not retouch volatiles or batches 1–15.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence module docstring, evidence-grade tests (named REGEX\* pins) and the
  Rust catalog check comment updated.
- **Left unclassified:** none; still zero `excel_observed`.

## 2026-12-16 — Evidence / profile_class volatile drain (NOW/TODAY/RAND/RANDBETWEEN)

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Explicit Rank 9 policy review flipped the four remaining zero-arg /
  scalar volatiles from `unclassified` to `semantic` where
  `docs/volatile-functions.md` documents Forge pass-context rules that
  can change a calculated value (`NOW`/`TODAY` clock serial from
  `now_ms` + `utc_offset_minutes`; `RAND`/`RANDBETWEEN` seed + site
  draws and refuse paths). Not `cosmetic`: cosmetics are fixed constants
  whose rules cannot change a value. Did not retouch `RANDARRAY` (already
  semantic in batch 14). No new `cosmetic` entries. Appendix counts:
  unclassified 0 / semantic 462 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  `docs/behavior-profiles.md` cross-link, evidence-grade tests and the Rust
  catalog check updated; insights audit regenerated.
- **Left unclassified:** none; still zero `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 15 (final drain)

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified fifteen additional `semantic` names where
  `docs/behavior-profiles.md` (and the workbook-metadata pack notes in this
  file) show a Forge rule can change a value (database `D*` variance
  remainders `DSTDEV`/`DSTDEVP`/`DVAR`/`DVARP`, compatibility
  `STDEV`/`STDEVP`/`VAR`/`VARP`/`PERCENTILE`/`QUARTILE`, and
  workbook-metadata info pack `FORMULATEXT`/`ISFORMULA`/`ISREF`/`SHEET`/
  `SHEETS`). Final catalog drain on the batch-14 tip; no reclaim (all
  batch-14 primaries already semantic). Zero-arg volatiles
  `NOW`/`TODAY`/`RAND`/`RANDBETWEEN` stay `unclassified`. No new
  `cosmetic` entries. Appendix counts: unclassified 4 / semantic 458 /
  cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights audit
  regenerated.
- **Left unclassified:** zero-arg volatiles `NOW`/`TODAY`/`RAND`/
  `RANDBETWEEN`; still zero `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 14

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified twenty-nine additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (complex hyperbolic/reciprocal `IM*`, chi compatibility aliases,
  `DATEDIF`, descriptive/moment remainders, engineering/`SUMX*`/
  `SERIESSUM`/`ROMAN` leftovers, and shaped `RANDARRAY`). The optional
  `IMSQRT`/`IMEXP`…`IMTAN` +1 walk was already semantic on the batch-13
  tip, so this slice stops at twenty-nine. No new `cosmetic` entries.
  Appendix counts: unclassified 19 / semantic 443 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions (zero-arg volatiles
  `NOW`/`TODAY`/`RAND`/`RANDBETWEEN`, info helpers, compatibility
  `STDEV`/`VAR`/`PERCENTILE`/`QUARTILE` and `D*` stdev/var remainders);
  still zero `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 13

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (complex `IM*` remainders beyond `COMPLEX`/`IMABS`, and compatibility /
  PMF aliases). Most original plan primary names were already classified
  on the batch-11 tip (array generators, single-IV regression,
  Bessel/step/unit, normal/gamma-ln, percent-rank); eight primary `IM*`
  names plus twenty-two reserve/backfill names
  (`IMSQRT`…`IMTAN`, `BETADIST`/`GAMMAINV`/`CRITBINOM`/`BINOM.INV`/
  `HYPGEOMDIST`/`NEGBINOMDIST`/`CHITEST`/`FTEST`/`TTEST`/`ZTEST`/
  `CONFIDENCE`/`COVAR`/`MODE`) fill this slice. No new `cosmetic`
  entries. Appendix counts: unclassified 48 / semantic 414 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 12

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (compatibility distribution aliases, Student-t/F/chi-square RT
  remainders, database `D*` criteria family, exact-integer
  `GCD`/`LCM`/`FACTDOUBLE`, and `LET`). All thirty plan names were
  unclassified on the batch-11 tip; no reserve backfill was required.
  No new `cosmetic` entries. Appendix counts: unclassified 78 /
  semantic 384 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 11

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (inverse/distribution remainders, odd-coupon siblings,
  normal/gamma-ln/Bessel/engineering reserves, single-IV regression,
  percent-rank, array generators). Most original plan names were already
  classified on the batch-10 tip; plan remainders plus reserve/backfill
  names (`BETAINV` for missing `BETA.INV`, `PHI`/`GAUSS`/`BESSEL*`/
  `CONVERT`/`DELTA`/`GESTEP`, `GAMMALN*`, `LINEST` family, percent-rank,
  `FILTER`/`SORT`/`UNIQUE`/`SEQUENCE`) fill this slice. No new
  `cosmetic` entries. Appendix counts: unclassified 108 / semantic 354 /
  cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 10

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (A-variants/array modes, distribution remainders/inverses,
  matrix/LOOKUP/PERCENTOF, combinatorics/forecast/odd-coupon).
  Two original plan names were already classified on the batch-9 tip
  (`MODE.MULT`, `KURT`); twenty-eight plan remainders plus two
  reserve names (`CHISQ.INV`, `ODDFYIELD`) fill this slice. No new
  `cosmetic` entries. Appendix counts: unclassified 138 / semantic 324 /
  cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 9

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (securities/coupon remainders, accrual/French depreciation, array text,
  hypothesis/regression helpers, confidence/distribution remainders).
  Two original plan names were already classified on the batch-8 tip
  (`PEARSON`, `COVARIANCE.P`); twenty-eight plan remainders plus two
  reserve names (`MODE.MULT`, `KURT`) fill this slice. No new `cosmetic`
  entries. Appendix counts: unclassified 168 / semantic 294 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 8

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (depreciation, T-bill/bond/coupon securities, percentile/quartile,
  regression pairing, distribution kernels). Two original plan names
  were already classified on the batch-7 tip (`RANK`, `RANK.EQ`);
  twenty-eight plan remainders plus two reserve names (`PEARSON`,
  `COVARIANCE.P`) fill this slice. No new `cosmetic` entries. Appendix
  counts: unclassified 198 / semantic 264 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 7

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (array shaping, remaining ERF/normal kernels, complex parse,
  TVM/payment components, plus reserve array/TVM helpers). Seven of the
  original batch-7 plan names were already classified on the batch-6 tip
  (`ERF`, `ERFC`, `NORM.DIST`, `AGGREGATE`, `SUBTOTAL`, `LARGE`, `SMALL`);
  twenty-three plan remainders plus seven reserve names fill this slice.
  No new `cosmetic` entries. Appendix counts: unclassified 228 /
  semantic 234 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 6

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (rate/dollar finance, engineering base conversion, cash-flow finance,
  remaining base cross-paths, `AGGREGATE`/`SUBTOTAL`, and
  `ERF`/`ERFC`/`NORM.DIST`). Nine of the original batch-6 plan names were
  already classified on the batch-5 tip (reciprocal trigonometry plus
  `EFFECT`); twenty-one plan remainders plus nine reserve names fill this
  slice. No new `cosmetic` entries. Appendix counts: unclassified 258 /
  semantic 204 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 5

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (day-count calendars, circular/hyperbolic/reciprocal trigonometry,
  `FACT`/`TEXT`/`DATEVALUE`/`TIMEVALUE`, and `EFFECT`). Nine of the
  original batch-5 plan names were already classified on the batch-4 tip;
  twenty-one plan remainders plus nine reserve names fill this slice. No
  new `cosmetic` entries. Appendix counts: unclassified 288 / semantic 174
  / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 4

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (precise ceiling/floor siblings, text/code-point helpers,
  dimensions/address, bitwise/base conversion, locale text formatters,
  remaining IS* predicates). Seventeen of the original batch-4 plan names
  were already classified on the batch-3 tip; thirteen plan remainders
  plus seventeen reserve names fill this slice. No new `cosmetic` entries.
  Appendix counts: unclassified 318 / semantic 144 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 3

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty-four additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (remaining lookups/`OFFSET`/`COUNTBLANK`, range statistics, scalar math
  domain/coercers, rounding multiples, text/type helpers, information
  predicates). Fifteen of the original batch-3 plan names were already
  classified on the batch-2 tip; seventeen plan remainders plus seventeen
  reserve names fill this slice. No new `cosmetic` entries. Appendix
  counts: unclassified 348 / semantic 114 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand batch 2

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Classified thirty-six additional `semantic` names where
  `docs/behavior-profiles.md` shows a Forge rule can change a value
  (lookups/`XOR`, criteria/conditional aggregates, date/time extractors and
  week numbers, business calendars, rounding siblings `TRUNC`/`EVEN`/`ODD`,
  text slot/split helpers, `RANK`/`RANK.EQ`). No new `cosmetic` entries
  (zero-arg volatiles `NOW`/`TODAY`/`RAND` stay unclassified). Appendix
  counts: unclassified 382 / semantic 80 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class expand (after pilot)

- **Change:** Catalog + docs only (no engine, fixture, or version bump).
  Expanded `profile_class` beyond the pilot: thirty-five additional
  `semantic` names where `docs/behavior-profiles.md` shows a Forge rule can
  change a value (averages/selection, argument/fractional-slot/text helpers,
  date parts, counts/min/max, concat/textjoin, `INDEX`, `LARGE`/`SMALL`), and
  four `cosmetic` zero-arg constants (`TRUE`, `FALSE`, `NA`, `PI`). Appendix
  counts: unclassified 418 / semantic 44 / cosmetic 4.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  evidence-grade tests and the Rust catalog check updated; insights appendix
  regenerated.
- **Left unclassified:** remaining implemented functions; still zero
  `excel_observed`.

## 2026-12-16 — Evidence / profile_class pilot

- **Change:** Classified nine dual-engine catalog functions' `profile_class`
  as `semantic` (no engine, fixture, or version bump): `SUM`, `IF`, `DATE`,
  `LEFT`, `MID`, `SUBSTITUTE`, `LEN`, `TRIM`, `EXACT`. An earlier cosmetic
  cut for `LEN`/`TRIM`/`EXACT` was withdrawn: their shared Forge
  `text_profile` / `argument_profile` can change values (e.g. `EXACT(1,"1")`),
  so they stay `semantic` under the written definition. No `cosmetic` entries
  yet.
- **Docs / tests:** `CONTEXT.md`, `docs/evidence-grades.md`, `docs/insights.md`,
  and `export_canonical` docstring no longer claim every function is
  unclassified; evidence-grade tests and the Rust catalog check expect nine
  `semantic` pilot names; insights appendix regenerated.
- **Left unclassified:** all other implemented functions; still zero
  `excel_observed`.
## 2026-12-16 — Source compiler profile 20 ISNUMBER

- **Change:** Added scalar `ISNUMBER` to generated-source profile 20 for
  independent Rust and Python runtimes. Profiles 2–19 stay frozen; packaged CLI
  default moves to `graph-v20`. Runtime type-tests the evaluated value (no
  shared `number()` coercer): TRUE for numeric / date-time serial tags; numeric
  text, logicals, blanks, and errors → FALSE (errors do not propagate). Ranges
  refused at compile time (`unsupported_shape`); wrong arity →
  `unsupported_formula`. Opens the info batch after the ABS…SIN math/trig tip.
- **Expected values:** Microsoft IS functions + catalog type_profile exact
  booleans only (`ISNUMBER(4)=TRUE`, `ISNUMBER("2")=FALSE`, blanks/logicals/
  `#N/A` → FALSE; date serial literal TRUE) — never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN/EXP/DEGREES/RADIANS/TRUNC/PI/COS/SIN/ISNUMBER
  remain `translated_source: not_implemented`. Profile 6 XLOOKUP stays
  exact-linear in generated source.

## 2026-12-16 — Source compiler profile 19 SIN

- **Change:** Added scalar `SIN` to generated-source profile 19 for independent
  Rust and Python runtimes. Profiles 2–18 stay frozen; packaged CLI default
  moves to `graph-v19`. Runtime uses the shared Forge scalar numeric coercer
  then platform `math.sin` / `f64::sin`; non-finite → `#NUM!`; unsigned zero.
  Ranges refused at compile time (`unsupported_shape`); wrong arity →
  `unsupported_formula`. Completes the forward circular pair after COS once
  PI+RADIANS are on the dialect.
- **Expected values:** Independent `SIN(0)=0` (unsigned); Microsoft-printed
  `SIN(RADIANS(30))=0.5` / `SIN(30*PI()/180)=0.5` pinned as independent
  platform binary64 `0.49999999999999994` (formula-cases use `ROUND(...,1)` for
  the printed surface) — never either engine. Approximate `SIN(PI())≈0`
  omitted.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN/EXP/DEGREES/RADIANS/TRUNC/PI/COS/SIN
  remain `translated_source: not_implemented`. Profile 6 XLOOKUP stays
  exact-linear in generated source.

## 2026-12-16 — Source compiler profile 18 COS

- **Change:** Added scalar `COS` to generated-source profile 18 for independent
  Rust and Python runtimes. Profiles 2–17 stay frozen; packaged CLI default
  moves to `graph-v18`. Runtime uses the shared Forge scalar numeric coercer
  then platform `math.cos` / `f64::cos`; non-finite → `#NUM!`; unsigned zero.
  Ranges refused at compile time (`unsupported_shape`); wrong arity →
  `unsupported_formula`. Unlocks Microsoft half-angle nests once PI+RADIANS
  are on the dialect.
- **Expected values:** Independent `COS(0)=1`; Microsoft-printed
  `COS(RADIANS(60))=0.5` / `COS(60*PI()/180)=0.5` pinned as independent
  platform binary64 `0.5000000000000001` (formula-cases use `ROUND(...,1)` for
  the printed surface) — never either engine. Float-displayed `COS(1.047)`
  omitted.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN/EXP/DEGREES/RADIANS/TRUNC/PI/COS
  remain `translated_source: not_implemented`. Profile 6 XLOOKUP stays
  exact-linear in generated source.

## 2026-12-16 — Source compiler profile 17 PI

- **Change:** Added nullary `PI` to generated-source profile 17 for independent
  Rust and Python runtimes. Profiles 2–16 stay frozen; packaged CLI default
  moves to `graph-v17`. Runtime returns platform binary64 π (`math.pi` /
  `std::f64::consts::PI`); no coercer (arity 0). Wrong arity refused at compile
  time (`unsupported_formula`). Unlocks nested Microsoft surface
  `DEGREES(PI())=180` on the source route.
- **Expected values:** Catalog / independent platform π
  `3.141592653589793` and Microsoft `DEGREES(PI())=180` — never either engine.
  Float-displayed half-π rows omitted.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN/EXP/DEGREES/RADIANS/TRUNC/PI
  remain `translated_source: not_implemented`. Profile 6 XLOOKUP stays
  exact-linear in generated source.

## 2026-12-16 — Source compiler profile 16 TRUNC

- **Change:** Added scalar `TRUNC` to generated-source profile 16 for
  independent Rust and Python runtimes. Profiles 2–15 stay frozen; packaged CLI
  default moves to `graph-v16`. One required scalar plus optional `num_digits`
  (omitted → 0); shared Forge numeric coercer (blank/Boolean/numeric text);
  toward-zero truncation (not floor) with the shared boundary rule; fractional
  `num_digits` truncate toward zero; `num_digits` outside -308..308 → `#NUM!`;
  scale overflow preserves finite values with nothing below the place (else
  typed `#NUM!`); unsigned zero; ranges refused at compile time.
- **Expected values:** Microsoft / independent `TRUNC(8.9)=8`, `TRUNC(-8.9)=-8`,
  `TRUNC(8.9,0)=8`, boundary pins `TRUNC(19.99,2)=19.99` / `TRUNC(0.29,2)=0.29`,
  and `TRUNC(10,308)=10`, plus coercion arithmetic — never either engine.
  Other float-displayed Microsoft precision rows omitted.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN/EXP/DEGREES/RADIANS/TRUNC
  remain `translated_source: not_implemented`. Profile 6 XLOOKUP stays
  exact-linear in generated source.

## 2026-12-16 — Source compiler profile 15 RADIANS

- **Change:** Added scalar `RADIANS` to generated-source profile 15 for
  independent Rust and Python runtimes. Profiles 2–14 stay frozen; packaged CLI
  default moves to `graph-v15`. Exactly one scalar argument; shared Forge
  numeric coercer (blank/Boolean/numeric text); factor `π/180` formed before
  multiply; non-finite → `#NUM!`; unsigned zero; ranges refused at compile time.
- **Expected values:** Microsoft / independent `RADIANS(180)=π` via
  factor-first multiply producing authored binary64 π plus coercion arithmetic
  — never either engine. Float-displayed rows such as `RADIANS(270)` omitted;
  nested `RADIANS`/`PI` waits for PI.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN/EXP/DEGREES/RADIANS
  remain `translated_source: not_implemented`. Profile 6 XLOOKUP stays
  exact-linear in generated source.

## 2026-12-16 — Source compiler profile 14 DEGREES

- **Change:** Added scalar `DEGREES` to generated-source profile 14 for
  independent Rust and Python runtimes. Profiles 2–13 stay frozen; packaged CLI
  default moves to `graph-v14`. Exactly one scalar argument; shared Forge
  numeric coercer (blank/Boolean/numeric text); factor `180/π` formed before
  multiply; non-finite → `#NUM!`; unsigned zero; ranges refused at compile time.
- **Expected values:** Microsoft / independent `DEGREES(π)=180` via authored
  binary64 π cell plus coercion arithmetic — never either engine.
  Float-displayed rows such as `DEGREES(1)` omitted; nested `DEGREES(PI())`
  waits for PI.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN/EXP/DEGREES
  remain `translated_source: not_implemented`. Profile 6 XLOOKUP stays
  exact-linear in generated source.

## 2026-12-16 — Source compiler profile 13 EXP

- **Change:** Added scalar `EXP` to generated-source profile 13 for independent
  Rust and Python runtimes. Profiles 2–12 stay frozen; packaged CLI default
  moves to `graph-v13`. Exactly one scalar argument; shared Forge numeric
  coercer (blank/Boolean/numeric text); non-finite / overflow → `#NUM!`;
  ranges refused at compile time.
- **Expected values:** Microsoft / independent `EXP(0)=1` plus coercion and
  overflow arithmetic — never either engine. Float-displayed rows such as
  `EXP(1)` omitted; nested `LN(EXP(…))` / `EXP(LN(…))` wait for a later slice.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN/EXP remain
  `translated_source: not_implemented`. Profile 6 XLOOKUP stays exact-linear
  in generated source.

## 2026-12-16 — Source compiler profile 12 LN

- **Change:** Added scalar `LN` to generated-source profile 12 for independent
  Rust and Python runtimes. Profiles 2–11 stay frozen; packaged CLI default
  moves to `graph-v12`. Exactly one scalar argument; shared Forge numeric
  coercer (blank/Boolean/numeric text); ≤0 → `#NUM!`; ranges refused at
  compile time.
- **Expected values:** Microsoft / independent `LN(1)=0` plus domain and
  coercion arithmetic — never either engine. Float-displayed rows such as
  `LN(86)` omitted; nested `LN(EXP(…))` waits for EXP.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT/LN remain
  `translated_source: not_implemented`. Profile 6 XLOOKUP stays exact-linear
  in generated source.

## 2026-12-16 — Source compiler profile 11 INT

- **Change:** Added scalar `INT` to generated-source profile 11 for independent
  Rust and Python runtimes. Profiles 2–10 stay frozen; packaged CLI default
  moves to `graph-v11`. Exactly one scalar argument; shared Forge numeric
  coercer (blank/Boolean/numeric text); floor toward −∞; ranges refused at
  compile time.
- **Expected values:** Microsoft INT examples (`INT(8.9)=8`, `INT(-8.9)=-9`)
  plus independent coercion arithmetic — never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10/INT remain
  `translated_source: not_implemented`. Profile 6 XLOOKUP stays exact-linear
  in generated source.

## 2026-12-16 — Source compiler profile 10 LOG10

- **Change:** Added scalar `LOG10` to generated-source profile 10 for independent
  Rust and Python runtimes. Profiles 2–9 stay frozen; packaged CLI default
  moves to `graph-v10`. Exactly one scalar argument; shared Forge numeric
  coercer (blank/Boolean/numeric text); ≤0 → `#NUM!`; ranges refused at
  compile time.
- **Expected values:** Microsoft LOG10 examples (`LOG10(10)`, `LOG10(100000)`)
  plus independent coercion arithmetic — never either engine. Nested
  `LOG10(10^5)` is covered by the literal `100000` fixture (`^` not in dialect).
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT/LOG10 remain
  `translated_source: not_implemented`. Profile 6 XLOOKUP stays exact-linear
  in generated source.

## 2026-12-16 — Source compiler profile 9 SQRT

- **Change:** Added scalar `SQRT` to generated-source profile 9 for independent
  Rust and Python runtimes. Profiles 2–8 stay frozen; packaged CLI default
  moves to `graph-v9`. Exactly one scalar argument; shared Forge numeric
  coercer (blank/Boolean/numeric text); negative → `#NUM!`; ranges refused at
  compile time.
- **Expected values:** Microsoft SQRT examples (`SQRT(16)`, `SQRT(-16)`,
  `SQRT(ABS(-16))`) plus independent coercion arithmetic — never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN/SQRT remain
  `translated_source: not_implemented`. Profile 6 XLOOKUP stays exact-linear
  in generated source.

## 2026-12-16 — Source compiler profile 8 SIGN

- **Change:** Added scalar `SIGN` to generated-source profile 8 for independent
  Rust and Python runtimes. Profiles 2–7 stay frozen; packaged CLI default
  moves to `graph-v8`. Exactly one scalar argument; shared Forge numeric
  coercer (blank/Boolean/numeric text); ranges refused at compile time.
- **Expected values:** Microsoft SIGN examples (`SIGN(10)`, `SIGN(4-4)`,
  `SIGN(-0.00001)`) plus independent coercion arithmetic — never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS/SIGN remain
  `translated_source: not_implemented`. Profile 6 XLOOKUP stays exact-linear
  in generated source.

## 2026-12-16 — Source compiler profile 7 ABS

- **Change:** Added scalar `ABS` to generated-source profile 7 for independent
  Rust and Python runtimes. Profiles 2–6 stay frozen; packaged CLI default
  moves to `graph-v7`. Exactly one scalar argument; shared Forge numeric
  coercer (blank/Boolean/numeric text); ranges refused at compile time.
- **Expected values:** Microsoft ABS examples (`ABS(2)`, `ABS(-2)`, cell `-4`)
  plus independent coercion arithmetic — never either engine.
- **Boundary:** No `schema_version` / `model_version` bump. Inventory names
  outside SUM/IF/IFERROR/AVERAGE/XLOOKUP/ABS remain
  `translated_source: not_implemented`. Profile 6 XLOOKUP stays exact-linear
  in generated source.

## 2026-12-16 — TEXT scientific notation (`0.00E+00` / `##0.0E+0`)

- **Change:** Dual-engine `TEXT` format deepen for scientific codes
  (`0.00E+00`, `##0.0E+0`, and the same mantissa/`E`/`e`/`+/-`/exponent-width
  grammar). AM/PM clocks stay refused. Fixtures 4,418→4,435 on restack onto main (+17 scientific TEXT, including underflow/subnormal/rounding/group-overflow/large-boundary guards). No `schema_version` / `model_version` bump.
- **Expected values:** Microsoft TEXT page
  (`TEXT(12200000,"0.00E+00")=1.22E+07`) and independent mantissa/exponent
  arithmetic (including Excel built-in `##0.0E+0` engineering-style exponent
  grouping) — never either engine. Subnormal rows use independent IEEE
  binary64 literal rounding plus log10 mantissa (e.g. `5E-324` → `4.94E-324`).
- **P1 fix:** Scientific normalize no longer builds `10**raw_exp` (which
  underflows to zero for tiny magnitudes and hung the ×10 loop). Both
  engines form the mantissa as `10^(log10 − floor(log10))`, snap the
  exponent group, and refuse a non-finite/zero mantissa with `#NUM!`.
- **P2 fix:** Prefer `magnitude / 10**raw_exp` when that scale is a finite
  *normal* so rounding boundaries stay exact (`TEXT(10050,"0.00E+00")` →
  `1.01E+04`); use fractional-log10 when the scale is zero/non-finite/
  subnormal so precision-depleted powers of ten cannot distort the mantissa
  (`1E-322` → `9.88E-323`). Integer-placeholder groups above 308 (where
  `10**group` is not finite in binary64) return `#NUM!` so IFERROR can
  catch them. Decimal `1eN` powers of ten (not integer `powi`) keep large
  half-boundaries inside the two-ULP snap (`1.675E57` → `1.68E+57`).
- **Boundary:** Section separators, colour/condition brackets, `@`, and AM/PM
  remain `#VALUE!`. Excel Desktop not observed; grades stay `dual_engine`.
## 2026-12-16 — XLOOKUP/XMATCH binary search_mode ±2 (exact)

- **Change:** Dual-engine exact `match_mode` `0` accepts binary
  `search_mode` `2` (ascending) and `-2` (descending) on fixture-authored
  sorted inputs. Approximate or wildcard combined with binary stays a typed
  `unsupported_formula` refusal. Fixtures 4,009→4,017. No
  `schema_version` / `model_version` bump. Source profile 6 remains
  exact-linear only (engines ahead; equivalence-probe divergence).
- **Expected values:** Independent positions on authored sorted vectors and
  Microsoft's sorted-input contract — never either engine; no Jim Excel;
  unsorted / approx+binary / wildcard+binary out of fixture claims.
- **Profiles:** `docs/behavior-profiles.md` quotes the MS ascending/
  descending contract and unsorted warning. Mixed-type midpoints during
  binary search refuse (`unsupported_formula`) rather than a false `#N/A`.

## 2026-12-16 — Spec 12 composition extract/place (bounded first slice)

- **Change:** New `python/workbook_forge/compositions.py` and
  `rust/src/compositions.rs` with `extract` / `place` / `render` for scalar
  arithmetic (`+ - * /`, unary `-`), `SUM`, and `IF`. Companion schema
  `schemas/composition-extraction.v1.schema.json` and shared fixture
  `fixtures/composition-cases.jsonl` (hand-derived expecteds). Dual-engine
  round-trip and value checks. No `schema_version` / `model_version` bump; no
  agent wire-format change. Inherited refusal codes gain the PrimitiveError /
  composition blocker tokens.
- **Out of slice:** full nine-function catalog, array constants, spill,
  structured refs, defined-name placement, agent `extract` operation.

## 2026-12-16 — PERCENTRANK* / thin ISBLANK·ISTEXT·ISLOGICAL densify

- **Change:** Added 12 shared fixture cases densifying thin `PERCENTRANK*`,
  `ISTEXT`, `ISLOGICAL`, and `ISBLANK` coverage outside the IM*/database and
  BIT/engineering densify lanes. Fixtures 4,021→4,033. Avoided #284 tip ids
  `percentrank-matches-percentrank-inc` / `percentrank-min`.
- **Expected values:** Microsoft PERCENTRANK / PERCENTRANK.INC / PERCENTRANK.EXC
  printed example digits and significance `< 1 → #NUM!` remarks; Microsoft IS
  functions examples (`ISTEXT("Region1")`, `ISLOGICAL("TRUE")`, `ISBLANK` on
  `"Gold"`) plus type-table negatives for numbers — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; stacked on sparse-stats #329.

## 2026-12-16 — Sparse stats/compat fixtures (AVEDEV family)

- **Change:** Added 12 shared fixture cases densifying thin descriptive-stats
  coverage outside the IM*/database densify ladder: `AVEDEV`, `GEOMEAN`,
  `HARMEAN`, `TRIMMEAN`, and one integer `STANDARDIZE` case. Fixtures
  4,418→4,430. Skipped duplicate tip ids already on main via #284 (`standardize-nonpos-sd`,
  `standardize-independent-zero`).
- **Expected values:** Microsoft AVEDEV / TRIMMEAN printed digits (via
  `ROUND`); Microsoft GEOMEAN/HARMEAN/TRIMMEAN/STANDARDIZE domain `#NUM!`
  remarks; independent exact integers / halves (`AVEDEV(1,3)=1`,
  `GEOMEAN(1,4)=2`, `HARMEAN(2,6)=3`, `STANDARDIZE(5,3,1)=2`) — never either
  engine.
- **Boundary:** Fixtures/docs/coverage regen only; no engine behavior changes;
  no `schema_version` / `model_version` bump; independent of #323 / batch 11+.

## 2026-12-16 — MINA / COUNTBLANK thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine A-variant min and blank
  counter helpers `MINA` / `COUNTBLANK`. Fixtures 4,093→4,105 (+12). Stacked on
  DELTA/GESTEP densify (#374 on #370→…→BIT); does not touch IM*/database,
  PERCENTRANK-info, BIT*/octal, regression, securities, ISERR*, CONVERT,
  SUMX*, or DELTA/GESTEP name sets. `MAXA` left alone (still 5 on tip).
- **Names:** `MINA`, `COUNTBLANK` only. Case ids avoid the five existing main
  `mina*` / `countblank*` rows and sibling densify lanes.
- **Expected values:** Microsoft MINA/COUNTBLANK published examples / remarks
  (empty→0, TRUE/FALSE coercion, text-in-ref ignored, direct numeric text,
  COUNTBLANK layout / empty text / zeros) and independent exact integer min /
  blank counts — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-16 — DELTA / GESTEP thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine engineering equality /
  threshold helpers `DELTA` / `GESTEP`. Fixtures 4,081→4,093 (+12). Stacked on
  SUMX* densify (#370 on CONVERT→…→BIT); does not touch IM*/database,
  PERCENTRANK-info, BIT*/octal, regression, securities, ISERR*, CONVERT, or
  SUMX* name sets.
- **Names:** `DELTA`, `GESTEP` only. Case ids avoid the seven existing main
  `delta*` / `gestep*` rows and sibling densify lanes.
- **Expected values:** Microsoft DELTA/GESTEP published examples / remarks
  (omitted defaults, filter-sum counting) and independent Kronecker / `≥`
  exact integers `0`/`1`/`2` — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-16 — SUMX* pairwise thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine pairwise sum-of-squares
  helpers `SUMX2MY2` / `SUMX2PY2` / `SUMXMY2`. Fixtures 4,069→4,081 (+12).
  Stacked on CONVERT densify (#365 on #363/#360/#355/#350); does not touch
  IM*/database, PERCENTRANK-info, BIT*/octal, regression, securities,
  ISERR*, or CONVERT name sets.
- **Names:** `SUMX2MY2`, `SUMX2PY2`, `SUMXMY2` only. Case ids avoid the four
  existing main `sumx*` rows and sibling densify lanes.
- **Expected values:** Microsoft SUMX* published examples / remarks and
  independent exact integer `Σ` arithmetic — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-16 — CONVERT unit thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine `CONVERT` unit groups
  still uncovered after the initial complex/CONVERT catalog batch. Fixtures
  4,057→4,069 (+12). Stacked on ISERR/ISERROR/ISNA densify (#363 on #360/#355/#350);
  does not touch IM*/database, PERCENTRANK-info, BIT*/octal, regression,
  securities, HEX2OCT*, or DELTA/GESTEP name sets.
- **Names:** `CONVERT` only. Case ids avoid the sixteen existing main
  `convert-*` rows and sibling densify lanes.
- **Expected values:** Microsoft CONVERT unit-table / remarks and independent
  SI arithmetic (atm, dyne, gauss, hectare, mph, yard, Nmi, ozm, Wh) — never
  either engine.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-16 — ISERR/ISERROR/ISNA info-error thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine info-error predicates
  (`ISERR`, `ISERROR`, `ISNA`). Fixtures 4,045→4,057 (+12). Stacked on
  securities / discount–maturity densify (#360 on #355/#350); does not touch
  IM*/database, PERCENTRANK-info (`ISBLANK`/`ISTEXT`/`ISLOGICAL`), BIT*,
  regression, or securities name sets.
- **Names:** `ISERR`, `ISERROR`, `ISNA` only. Case ids avoid collisions with
  the eight existing main ISERR* rows and sibling densify lanes.
- **Expected values:** Microsoft IS-functions Example 2 / taxonomy and
  independent exact booleans — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-16 — Securities / discount–maturity thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine discount / maturity /
  treasury helpers (`RECEIVED`, `YIELDDISC`, `YIELDMAT`, `TBILLYIELD`,
  `INTRATE`, `TBILLEQ`, `PRICEDISC`). Fixtures 4,033→4,045 (+12). Stacked on
  regression-family densify (#355 on BIT #350); does not touch IM*/database,
  PERCENTRANK, or BIT*/engineering name sets.
- **Names:** `RECEIVED`, `YIELDDISC`, `YIELDMAT`, `TBILLYIELD`, `INTRATE`,
  `TBILLEQ`, `PRICEDISC`. Case ids avoid collisions with #350/#355 tip rows and
  existing main securities fixtures.
- **Expected values:** Microsoft Support domain remarks and independent
  day-count / discount arithmetic (short-period RECEIVED Actual/360;
  TBILLYIELD from independent TBILLPRICE at 5%) — never either engine. Floats
  wrapped in `ROUND` where needed.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-16 — Regression-family thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine regression /
  forecast helpers (`INTERCEPT`, `PEARSON`, `RSQ`, `STEYX`, `FORECAST`,
  `FORECAST.LINEAR`). Fixtures 4,430→4,442 (+12). Stacked on BIT*/engineering
  densify tip; does not touch IM*/database densify or PERCENTRANK lanes.
- **Names:** `PEARSON`, `RSQ`, `STEYX`, `INTERCEPT`, `FORECAST.LINEAR`,
  `FORECAST`. Case ids avoid collisions with BIT tip, IM densify stacks, and
  existing main regression rows.
- **Expected values:** Microsoft Support published examples / domain remarks
  and independent OLS arithmetic (LINEST sales month-9 → 11000) — never
  either engine. Floats wrapped in `ROUND` to published digit counts.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-16 — BIT*/engineering thin-fixture densify

- **Change:** Fixtures-only densify for thin dual-engine BIT* remainders and
  cheap engineering base-conversion names. Fixtures 4,418→4,430 (+12) after
  restack onto current main.
- **Names:** `BITOR`, `BITXOR`, `BITLSHIFT`, `BITRSHIFT`, `BITAND`, `OCT2DEC`,
  `DEC2OCT`, `OCT2HEX`.
- **Expected values:** Microsoft domain remarks and independent binary /
  octal/hex arithmetic — never either engine.
- **Boundary:** Fixtures/docs/coverage regen only. No engine edits; no
  `schema_version` / `model_version` bump.

## 2026-12-15 — Evaluator peels (NPER / depreciation / WORKINGDAY*)

- **Change:** Zero-behavior moves of `NPER`, depreciation (`SLN`/`SYD`/`DB`/
  `DDB`/`VDB`), and `WORKDAY*`/`NETWORKDAYS*` from Python `__init__.py` /
  Rust `lib.rs` into `worksheet_functions.*`. AVERAGEA shares the A-collector
  via a `text_in_ref` mode (`zero` vs `skip`). No fixture or version bump.
- **Left in entry modules:** AMORLINC/AMORDEGRC, coupon day-count helpers,
  Rust positional text/date tails (`LEFT`…`EOMONTH`, `TEXTBEFORE`/`TEXTAFTER`).
- **Docs:** P1-B1 advanced; `shared-numeric-kernels.md` notes the A-collector
  mode; insights appendix regenerated.

## 2026-12-15 — XLOOKUP/XMATCH mode expansion

- **Change:** Dual-engine XLOOKUP/XMATCH expand beyond exact linear search:
  approximate `match_mode` `-1`/`1` (next smaller/larger), wildcard
  `match_mode` `2`, and multi-column/row return arrays as bounded
  `ArrayValue` results (no spill). Binary `search_mode` `±2` stays a typed
  `unsupported_formula` refusal. Fixtures 3,997→4,009.
- **Expected values:** Microsoft XLOOKUP/XMATCH pages (including
  `XMATCH(4.5,{5,4,3,2,1},1)=1`) and independent hand arithmetic — never
  either engine.
- **Profiles:** approximate skips mixed types and error cells; text order is
  case-insensitive; ties follow search direction. Not MATCH's ordered-scan
  approximate profile.
- **Boundary:** No `schema_version` / `model_version` bump. Source-compiler
  profile 6 remains exact-linear only.

## 2026-12-15 — TEXTSPLIT (array result, no spill)

- **Change:** Dual-engine `TEXTSPLIT` returns a bounded `ArrayValue` (no
  worksheet spill), matching FILTER/SORT/UNIQUE/SEQUENCE. Supports column and
  optional row delimiters (scalar or array-constant / range lists),
  `ignore_empty`, `match_mode` 0/1, and `pad_with` (default `#N/A`). Coverage
  465→466 implemented; catalog-only 56→55; fixtures 3,977→3,997; sources
  495→496; semantic specs 465→466. `ARRAYTOTEXT` stays catalog-only pending
  Jim's en-US General+thousands-grouping profile pin.
- **Expected values:** Microsoft TEXTSPLIT examples (support.microsoft.com)
  and independent split arithmetic — never either engine.
- **Profiles:** empty delimiter string → `#VALUE!`; all segments removed by
  `ignore_empty` → `#CALC!`; case-insensitive matching reuses TEXTBEFORE/
  TEXTAFTER Unicode case folding.
- **Boundary:** No `schema_version` / `model_version` bump.

## 2026-12-15 — P0-6 financial / coupon / date error precedence

- **Change:** Shared left-to-right scalar error-precedence helpers
  (`_scalar_arguments` / `scalar_arguments`, with optional omitted slots) now
  cover TVM (`FV`/`PV`/`PMT`), `IPMT`/`PPMT`/`CUM*`, `COUP*`, `NPER`,
  depreciation/`VDB`, and `WORKDAY*`/`NETWORKDAYS*` scalar slots in both
  engines. Rust no longer short-circuits on `eval_scalar()?` for operator
  errors such as `1/0`, and coupon/WORKDAY no longer interleave domain checks
  before later formula errors. Ten profile fixtures (3,967 → 3,977). Docs:
  `behavior-profiles.md`, `shared-numeric-kernels.md`, `insights.md` P0-6
  closed; appendix regenerated.
- **Expected values:** Profile rule already settled by scalar math /
  `db-error-precedes-domain` (never from either engine). Excel not observed.
- **Left for Excel:** holiday-*range* error-cell order; any Excel divergence
  from the shared profile on mixed `#N/A` vs domain `#VALUE!`/`#NUM!`.
- **Boundary:** No `schema_version` / `model_version` bump.

## 2026-12-15 — Evaluator peels: Python scalar math/XOR + Rust TVM

- **Change:** Behavior-preserving extract only. Python moves scalar math
  (including reciprocal trig), bitwise/BASE helpers, and XOR from
  `python/workbook_forge/__init__.py` into
  `python/workbook_forge/worksheet_functions.py`. Rust peels the TVM payment
  family (`FV`/`PV`/`PMT`/`IPMT`/`PPMT`/`CUMIPMT`/`CUMPRINC` and the stable
  log helpers) from `rust/src/lib.rs` into `rust/src/worksheet_functions.rs`.
  Docs: `docs/insights.md` P1-B1 status advanced; appendix regenerated.
  Docs hygiene items from the ranked audit (stale “249 dual_engine”,
  `function.let` / `function.lambda` grammar split) were already on `main`
  via the thin-fixture densification pass.
- **Deferred:** P0-6 financial error-precedence helper — not a safe zero-
  behavior peel (engines can still disagree on mixed `#NUM!`/`#VALUE!`; needs
  a differential harness + profile/fixture decisions). Optional further Rust
  peels: positional text/date tails and depreciation/`NPER`/`WORKINGDAY*`.
- **Boundary:** No fixture changes; no `schema_version`/`model_version` bump;
  no intentional evaluator behavior change.

## 2026-12-15 — Workbook metadata pack: FORMULATEXT / ISFORMULA / SHEET / SHEETS / ISREF

- **Change:** Dual-engine workbook-metadata functions over authored formula
  text and sheet identity: `FORMULATEXT`, `ISFORMULA`, `SHEET`, `SHEETS`, and
  `ISREF`. Evaluate gains optional `formulas=` / `sheet_names=`; toolkit /
  session passes graph formula text and workbook sheet order. Coverage
  460→465 implemented; catalog-only 61→56; fixtures 3945→3967 (on top of the
  thin-fixture densification below); sources 490→495; semantic specs
  460→465. Expected values from Microsoft pages
  (FORMULATEXT/ISFORMULA/SHEET/SHEETS/IS examples) or hand reasoning
  (out-of-grid ISREF, single-sheet SHEETS). Remaining catalog-only names keep
  a precise `unsupported_reason` in `catalog/compiler-coverage.v1.json` and
  `tools/compiler_coverage.py`.
- **Deferred / skipped:** `BESSELJ`, `ARRAYTOTEXT`, `TEXTSPLIT`, `REGEX*`,
  `FORECAST.ETS*`, cube, web, LAMBDA closures, locale/DBCS, host `CELL`/`INFO`.
  3-D `SHEETS` spans stay unparsed.
- **Boundary:** No `schema_version`/`model_version` bump. Out-of-grid A1
  tokens such as `XYZ1` still fail workbook graph analysis before ISREF runs;
  standalone evaluate covers Microsoft's `ISREF(XYZ1)=FALSE`.
  Independent review: Python workbook calculate passed AST-rendered
  formula text into FORMULATEXT; switched to authored `cell.formula` for
  parity with Rust (casing/spacing). Added `formulatext-preserves-authored-casing`.

## 2026-12-15 — Thin-fixture densification + docs hygiene

- **Change:** Added 37 shared fixture cases for the twelve implemented names that
  previously had zero formula mentions (`BETADIST`, `CHIINV`, `FINV`,
  `GAMMADIST`, `GAMMAINV`, `LOGNORMDIST`, `TINV`, `F.DIST.RT`, `F.INV`,
  `F.INV.RT`, `T.DIST.RT`, `T.INV.2T`), plus one densifying `BETA.DIST` case.
  Expected values from Microsoft function pages (via `ROUND` where printed
  digits are truncated) or independent arithmetic / published Student-t
  tables — never from either engine. Independent review (PR #277) added four
  coverage fills: `BETADIST` domain `#NUM!`, `BETA.DIST` bounded PDF,
  `GAMMADIST`↔`GAMMA.DIST` alias identity, and `TINV`≠ left-tailed `T.INV`.
  Fixtures 3904→3945. Split catalog grammar `function.let-lambda` into
  `function.let` (conformance-tested) and `function.lambda` (catalogued).
  Fixed stale “249 dual_engine” wording in `docs/insights.md` and the
  `LET`/`uncatalogued` example in `docs/evidence-grades.md`.
- **Boundary:** No evaluator behavior change intended; no
  `schema_version`/`model_version` bump. Microsoft `T.INV.2T` remark digit
  2.28139 for `(0.05,10)` was not used (disagrees with published t tables
  ≈2.228).

## 2026-12-15 — Feasibility re-audit: LET, VALUETOTEXT, BESSELI/K/Y

- **Change:** Dual-engine `LET` (parser Ident + runtime bindings),
  `VALUETOTEXT` (concise/strict from Microsoft examples), and
  `BESSELI`/`BESSELK`/`BESSELY` (independent series matching Microsoft printed
  digits after `ROUND`). Coverage 455→460 implemented; catalog-only 66→61;
  fixtures 3876→3892; sources 485→490; semantic specs 455→460. Remaining
  catalog-only names keep a precise `unsupported_reason` in
  `catalog/compiler-coverage.v1.json` and `tools/compiler_coverage.py`.
  Independent review (PR #275) fixed LET error-value binding (store errors so
  `IFERROR` can catch them; unused error bindings do not poison the result)
  and Python General/`VALUETOTEXT` uppercase-`E` parity with Rust; fixtures
  3892→3904.
- **Deferred / skipped:** `BESSELJ` (Microsoft `BESSELJ(1.9,2)=0.329925829`
  disagrees with independent `J_2(1.9)≈0.329925728` at ~1e-7; needs Excel
  observation); `ARRAYTOTEXT` (concise General+thousands grouping /
  currency-cell rendering); `FORECAST.ETS*` (seasonal state); cube, web,
  LAMBDA closures, locale/DBCS, host/info.
- **Boundary:** No `schema_version`/`model_version` bump. Expected values from
  Microsoft pages (often via `ROUND`) or independent arithmetic only. LET is
  not a LAMBDA runtime; name bindings do not require closures.

## 2026-12-15 — Odd coupon / matrix / LOOKUP / PERCENTOF catalog batch

- **Change:** Dual-engine `ODDFPRICE`/`ODDFYIELD`/`ODDLPRICE`/`ODDLYIELD`,
  `MMULT`/`MINVERSE`/`MDETERM`/`MUNIT`, `LOOKUP`, and `PERCENTOF` with shared
  fixtures. Coverage 445→455 implemented; catalog-only 76→66; fixtures
  3823→3846; sources 475→485; semantic specs 445→455. Remaining catalog-only
  inventory names carry an explicit `unsupported_reason` in
  `catalog/compiler-coverage.v1.json`.
- **Deferred / skipped:** `BESSEL*` (series still not matched to Microsoft
  printed digits without a heavy special-function dependency); `ARRAYTOTEXT`/
  `VALUETOTEXT`/`TEXTSPLIT` (display/spill); `FORECAST.ETS*` (not verifiable
  from published closed forms here); cube, web, LAMBDA runtime, locale/DBCS
  text, and host/info surfaces.
- **Boundary:** No `schema_version`/`model_version` bump. Expected values from
  Microsoft pages (often via `ROUND`) or independent arithmetic only. Matrix
  results are preview arrays without worksheet spill. Odd-coupon kernels reuse
  existing day-count/coupon helpers; ODDFYIELD Newton-searches ODDFPRICE.

## 2026-12-15 — Database D* and single-variable LINEST/LOGEST/TREND/GROWTH batch

- **Change:** Dual-engine database aggregates `DSUM`/`DAVERAGE`/`DCOUNT`/
  `DCOUNTA`/`DGET`/`DMAX`/`DMIN`/`DPRODUCT`/`DSTDEV`/`DSTDEVP`/`DVAR`/
  `DVARP` and single-variable array regression `LINEST`/`LOGEST`/`TREND`/
  `GROWTH` (with LINEST stats layout). Coverage 429→445 implemented;
  catalog-only 92→76; fixtures 3771→3793 (independent review later 3793→3823);
  sources 459→475; semantic specs 429→445.
- **Deferred / skipped:** `BESSEL*` (series still not matched to Microsoft
  printed digits without a heavy special-function dependency); `ARRAYTOTEXT`
  (General-format array rendering); `ODDF*`/`ODDL*` (odd coupon cash-flows
  only printed to 2 d.p. on Microsoft pages; need higher-precision independent
  verification); `FORECAST.ETS*` (not verifiable from published closed forms
  here); multiple regression; computed database criteria formulas; cube, web,
  LAMBDA runtime, matrix (`MMULT`/`MINVERSE`/…), locale/DBCS text, and host
  information functions.
- **Boundary:** No `schema_version`/`model_version` bump. Expected values from
  Microsoft pages (often via `ROUND`) or independent arithmetic only. Criteria
  rows OR, same-row AND; bare text begins-with; shared criteria/regression
  kernels reused.

## 2026-12-15 — Kurtosis / frequency / hypgeom / *A aggregates catalog batch

- **Change:** Dual-engine `KURT`, `PROB`, `FREQUENCY`, `HYPGEOM.DIST`/
  `HYPGEOMDIST`, `NEGBINOM.DIST`/`NEGBINOMDIST`, `MAXA`/`MINA`/`STDEVA`/
  `STDEVPA`/`VARA`/`VARPA`, and compatibility `LOGINV`. Coverage 415→429
  implemented; catalog-only 106→92; fixtures 3725→3771 after independent
  review (22 batch + 24 adversarial); sources 445→459; semantic specs 415→429.
- **Deferred / skipped:** `BESSEL*` (series still not matched to Microsoft
  printed digits without a heavy special-function dependency); `ARRAYTOTEXT`
  (General-format array rendering); `ODDF*`/`ODDL*` (odd coupon cash-flows not
  pinned in this batch); `LINEST`/`LOGEST`/`TREND`/`GROWTH` and `FORECAST.ETS*`
  (full regression/ETS array surfaces); database `D*`, cube, web, LAMBDA
  runtime, and locale/DBCS text.
- **Boundary:** No `schema_version`/`model_version` bump. Expected values from
  Microsoft pages (often via `ROUND`) or independent arithmetic only.
  Independent review added adversarial fixtures (truncation, *A text/bool
  ranges, FREQUENCY empty/unsorted/duplicate bins, PROB domain, LOGINV alias).

## 2026-12-15 — Hypothesis tests + descriptive/regression catalog batch

- **Change:** Dual-engine hypothesis tests and remaining verifiable descriptive
  / regression statistics that reuse the #269 gamma/beta/normal helpers:
  `CHISQ.TEST`/`CHITEST`, `T.TEST`/`TTEST`, `F.TEST`/`FTEST`, `Z.TEST`/`ZTEST`,
  `BINOM.DIST.RANGE`, `SLOPE`/`INTERCEPT`/`FORECAST.LINEAR`/`FORECAST`/`STEYX`/
  `RSQ`/`CORREL`/`PEARSON`, `COVARIANCE.P`/`COVARIANCE.S`/`COVAR`,
  `PERCENTILE.INC`/`EXC`/`PERCENTILE`, `QUARTILE.INC`/`EXC`/`QUARTILE`,
  `PERCENTRANK.INC`/`EXC`/`PERCENTRANK`, `RANK.AVG`, `DEVSQ`/`AVEDEV`/
  `GEOMEAN`/`HARMEAN`/`SKEW`/`SKEW.P`/`TRIMMEAN`/`MODE.MULT`/`FISHER`/
  `FISHERINV`, plus `MODE`/`STDEV`/`STDEVP`/`VAR`/`VARP` aliases. Coverage
  370→415 implemented; catalog-only 151→106; fixtures 3652→3725; sources
  400→445; semantic specs 370→415.
- **Deferred / skipped:** `BESSEL*` (series still not matched to Microsoft
  printed digits without a heavy special-function dependency); `ARRAYTOTEXT`
  (General-format array rendering); `ODDF*`/`ODDL*` (odd first/last coupon
  cash-flows not pinned to a Microsoft example in this batch);
  `FORECAST.ETS*`, `LINEST`/`LOGEST`/`TREND`/`GROWTH`, `FREQUENCY`, `KURT`,
  `PROB`, `HYPGEOM*`, `NEGBINOM*`, and `*A` aggregate variants.
- **Boundary:** No `schema_version`/`model_version` bump. Expected values from
  Microsoft pages (often via `ROUND`) or independent arithmetic only.

## 2026-12-15 — Statistical distributions + ERF catalog batch

- **Change:** Dual-engine `ERF`/`ERF.PRECISE`/`ERFC`/`ERFC.PRECISE` plus the
  statistical distribution family that shares erf / lgamma / incomplete
  gamma-beta / Acklam normal-quantile kernels: `NORM.*`/`NORMDIST`/
  `NORMSDIST`/`NORMSINV`/`NORMINV`, `GAUSS`/`PHI`/`STANDARDIZE`,
  `LOGNORM.*`/`LOGNORMDIST`, `EXPON.DIST`/`EXPONDIST`, `WEIBULL.DIST`/
  `WEIBULL`, `GAMMA`/`GAMMALN`/`GAMMALN.PRECISE`/`GAMMA.DIST`/`GAMMA.INV`
  and aliases, `BETA.DIST`/`BETADIST`/`BETAINV`, `BINOM.DIST`/`BINOM.INV`/
  `BINOMDIST`/`CRITBINOM`, `POISSON.DIST`/`POISSON`, `CHISQ.*`/`CHI*`,
  `T.*`/`TDIST`/`TINV`, `F.*`/`FDIST`/`FINV`, `CONFIDENCE.*`/`CONFIDENCE`.
  Coverage 310→370 implemented; catalog-only 211→151; fixtures 3574→3652;
  sources 340→400; semantic specs 310→370.
- **Deferred / skipped:** `BESSEL*`, `ARRAYTOTEXT`; `CHISQ.TEST`/`T.TEST`/
  `F.TEST` (array hypothesis tests); `BINOM.DIST.RANGE`. Microsoft printed
  inverse digits for `LOGNORM.INV` and `CHISQ.INV.RT` page examples were not
  matched to fixture tolerance — independent CDF round-trips used instead.
- **Boundary:** No `schema_version`/`model_version` bump. Expected values from
  Microsoft pages (often via `ROUND`) or independent arithmetic only.

## 2026-12-14 — Engineering complex + CONVERT catalog batch

- **Change:** Dual-engine `COMPLEX`, IM* family (`IMABS`, `IMAGINARY`,
  `IMARGUMENT`, `IMCONJUGATE`, `IMCOS`, `IMCOSH`, `IMCOT`, `IMCSC`, `IMCSCH`,
  `IMDIV`, `IMEXP`, `IMLN`, `IMLOG10`, `IMLOG2`, `IMPOWER`, `IMPRODUCT`,
  `IMREAL`, `IMSEC`, `IMSECH`, `IMSIN`, `IMSINH`, `IMSQRT`, `IMSUB`, `IMSUM`,
  `IMTAN`), and `CONVERT` (Microsoft unit table, metric/binary prefixes,
  Kelvin temperature). Shared complex parse/format helpers and SI unit maps
  in each engine. Coverage 283→310 implemented; catalog-only 238→211;
  fixtures 3513→3574; sources 313→340; semantic specs 283→310.
- **Deferred:** `BESSEL*` (independent series for `BESSELJ` did not match
  Microsoft printed digits to fixture tolerance without a heavy special-
  function dependency); `ARRAYTOTEXT` (General-format array rendering).
- **Boundary:** No `schema_version`/`model_version` bump. Expected values from
  Microsoft pages or independent SI/complex arithmetic only.

## 2026-12-14 — Base conversion + array-shaping follow-ons

- **Change:** Dual-engine `BIN2DEC`/`BIN2HEX`/`BIN2OCT`, `DEC2BIN`/`DEC2HEX`/
  `DEC2OCT`, `HEX2BIN`/`HEX2DEC`/`HEX2OCT`, `OCT2BIN`/`OCT2DEC`/`OCT2HEX`, plus
  `WRAPCOLS`/`WRAPROWS`/`SORTBY`/`TRIMRANGE`. Shared two's-complement parse/
  format helpers in each engine; wrap/sortby/trim extend the existing array-
  shaping path. Coverage 267→283 implemented; catalog-only 254→238; fixtures
  3456→3513; sources 297→313; semantic specs 267→283. `BASE`/`DECIMAL` were
  already on main and are unchanged.
- **Review follow-up:** SORTBY `sort_order` now coerces bool/`"-1"`/`"1"` in
  both engines; a non-numeric scalar after `by_array` is the next key, not a
  failed coerce. Three shared fixtures added (independent arithmetic).
- **Deferred:** `ARRAYTOTEXT` (concise General-format rendering is locale/
  display dependent); Engineering BESSEL/complex/CONVERT; odd first/last
  (`ODDF*`/`ODDL*`); Statistical distributions; LAMBDA/Cube/Web; trim-ref
  syntax (`.:.`).
- **Boundary:** No `schema_version`/`model_version` bump. Expected values from
  Microsoft pages or independent arithmetic only.

## 2026-12-14 — Math/engineering catalog batch + ACCRINT/COUNT fidelity

- **Change:** Dual-engine `SQRTPI`, `ARABIC`, `ROMAN`, `MULTINOMIAL`, `SERIESSUM`,
  `SUMX2MY2`, `SUMX2PY2`, `SUMXMY2`, `DELTA` and `GESTEP` with Microsoft /
  independent-arithmetic fixtures. Also fixed three post-#264 Excel gaps both
  engines shared: SUBTOTAL/AGGREGATE COUNT/COUNTA on error cells; ACCRINT basis 2
  NL=`360/frequency`; ACCRINT first_interest day-of-month anchor on multi-period
  walks. Coverage 257→267 implemented; catalog-only 264→254; fixtures
  3420→3456; sources 286→297; semantic specs 257→267. Independent review
  aligned Python `SERIESSUM` with `math.pow` / Rust so a negative base with a
  non-integer exponent returns `#NUM!` (not `#VALUE!` from a complex leak).
- **Deferred:** Odd first/last (`ODDF*`/`ODDL*`); WRAPCOLS/WRAPROWS/SORTBY/
  TRIMRANGE and base-conversion (both closed later the same day); Engineering
  BESSEL/complex/CONVERT; Statistical distributions; LAMBDA/Cube/Web/host-
  dependent names. ROMAN concise forms use replacement tables that reproduce
  Microsoft's printed examples (architecture informed by Apache-2.0 POI; no
  source copied).
- **Boundary:** No `schema_version`/`model_version` bump.

## 2026-12-14 — Typed-literal criteria + approximate MATCH order parity

- **Change:** Python criteria/sum range args refuse typed literals (`#VALUE!`),
  matching Rust `criteria_grid` and Microsoft's range-of-cells wording. Cells,
  INDEX/OFFSET, and IF-family selected references still wrap as one-cell
  ranges before `_function` strips `_Referenced`. Rust approximate `MATCH`
  type ±1 and `VLOOKUP` TRUE now scan-and-break like Python (Microsoft
  ascending/descending rule; `=MATCH(40,B2:B5,-1)` on ascending → `#N/A`).
  Sparse `IS*`/`TYPE`/`N`/`T` unit coverage added without catalog fixtures.
  Docs: P0-7 closed; stale bloat notes trimmed toward the generated appendix.
- **Tests:** `test_criteria_literal_range.py`, `test_approximate_match_order.py`,
  dual-engine criteria + approximate-order cases, Rust
  `approximate_match_stops_on_unsorted_or_wrong_order`,
  `test_type_info_sparse_coverage.py`. Expected values from Microsoft MATCH /
  range / type-info pages and independent order arithmetic.
- **Review follow-up:** Python VLOOKUP TRUE now shares MATCH's last-≤ scan
  (no early break on an exact hit) and both approximate paths skip
  bool-among-numbers via `_approximate_lookup_cmp`, closing residual
  Py/Rust splits on unsorted exact hits, duplicate keys, and `TRUE` in a
  numeric column.
- **Left:** P0-6 financial precedence (coupon/price helpers elsewhere);
  HLOOKUP still refuses typed scalar / one-cell INDEX tables. No catalog /
  worksheet_functions / shared fixture / version bump.

## 2026-12-14 — Coupon PRICE/YIELD/DURATION and SUBTOTAL/AGGREGATE batch

- **Change:** Dual-engine `PRICE`, `YIELD`, `DURATION`, `MDURATION`, `ACCRINT`,
  `ACCRINTM`, `SUBTOTAL` and `AGGREGATE` with Microsoft/independent-arithmetic
  fixtures. Coverage 249→257 implemented; catalog-only 272→264; fixtures
  3374→3420; sources 278→286; semantic specs 249→257.
- **Boundary:** Odd first/last (`ODDF*`/`ODDL*`) remain catalog-only. ACCRINT
  refuses settlement after first_interest; AGGREGATE refuses function_num
  16-19; SUBTOTAL/AGGREGATE hidden-row options are no-ops without row-hidden
  metadata. No `schema_version`/`model_version` bump.


## 2026-12-14 — Typed-scalar lookup parity (MATCH/XMATCH/VLOOKUP)

- **Change:** Python accepts a typed scalar as a one-element lookup/table array
  for `MATCH`, `XMATCH` and `VLOOKUP` via shared `_as_lookup_range`, matching
  Rust and the existing XLOOKUP profile. Removed the duplicated XLOOKUP wrap.
  Docs: `behavior-profiles.md`, `insights.md` (P0-7 / stale P1-D1 / P2-D3).
- **Tests:** `test_scalar_lookup_arrays.py`, dual-engine session case, Rust
  `typed_scalars_are_one_element_lookup_arrays`. Expected values are
  one-element identity arithmetic, not engine outputs.
- **Left at the time:** `COUNTIF(1,1)` Rust `#VALUE!` / Python wrap (closed in
  the criteria-literal parity entry above); HLOOKUP still refuses typed scalar
  tables. No catalog/fixture edits; no version bump.

## 2026-12-14 — Discount/maturity securities catalog batch

- **Change:** Dual-engine `TBILLPRICE`, `TBILLYIELD`, `TBILLEQ`, `DISC`, `INTRATE`,
  `RECEIVED`, `PRICEDISC`, `YIELDDISC`, `PRICEMAT` and `YIELDMAT` with Microsoft/
  independent-arithmetic fixtures. Coverage 239→249 implemented; catalog-only
  282→272; fixtures 3343→3374; sources 268→278; semantic specs 239→249.
- **Boundary:** Coupon `PRICE`/`YIELD`/`DURATION`/`MDURATION`/`ACCRINT*` and odd
  first/last remain catalog-only. TBILLEQ DSM>182 uses the longer bond-equivalent
  branch as a Workbook Forge profile. No `schema_version`/`model_version` bump.

## 2026-12-14 — Array shaping batch (TRANSPOSE…EXPAND)

Adds ten lookup/reference array-shaping functions in both engines with shared
fixtures from Microsoft pages and independent SEQUENCE/array-constant
arithmetic: `TRANSPOSE`, `TOCOL`, `TOROW`, `HSTACK`, `VSTACK`, `CHOOSECOLS`,
`CHOOSEROWS`, `TAKE`, `DROP`, `EXPAND`. Coverage 229→239 implemented;
fixtures 3,299→3,343. Worksheet spill projection remains unsupported.
DROP(array,0) keeps the array (profile vs Microsoft's TAKE-copied wording).
EXPAND pad_with error expressions (`1/0`, `IF(TRUE,1/0)`, `"x"&1/0`) fill
padded cells with the error value in both engines; rows/columns still propagate.

## 2026-12-14 — INDEX criteria-range parity and Cargo license field

Rust `criteria_grid` accepts `INDEX`/`OFFSET` (and other `returns_reference`
expressions) as a one-cell criteria range, matching Python and Microsoft's
INDEX reference form. `=COUNTIF(INDEX(A1:A2,1),1)` with `A1=1` is 1 in both
engines; HLOOKUP still refuses one-cell INDEX as table_array. Dropped the
duplicate `license-file` from `rust/Cargo.toml` (proposed spec 04 partial)
and added a policy test that each Cargo package sets exactly one of
`license` / `license-file`. No catalog, fixture, or `worksheet_functions`
edits; no version bump.

## Project activity

### 2026-12-21 — claude-code/Claude — math and statistics cases from the Excel for Mac 16.118 receipts
- Changed: both engines now return what Excel for Mac 16.118 returned on 2026-12-20 (dynamic and legacy entry) for `POWER(0,0)` (`#NUM!`), `POWER(-8,1/3)` (-1.9999999999999998, the real odd root for an exponent that is the reciprocal of an odd integer), `PERMUT(0,0)` (1), `PERMUTATIONA(0,1)` (0), `GAMMA.INV`/`GAMMAINV(0,9,2)` (0), `COTH(2^27)` (1), `CSCH(2^27)` and `SECH(200000000)` (0; no 2^27 bound and limits past overflow for the three hyperbolic reciprocals), `ROUND(RATE(360,-1798.65,300000)*12,4)` (0.06), `PROB` with probabilities 1.5, 0.3, 0.1, -0.9 (0.1), `TINV(1.5,60)` (-0.6786007206481388) and `BINOM.INV(6,1,0.75)`/`CRITBINOM(6,0,0.75)` (`#NUM!`). The `^` operator follows POWER's observed rule. RATE falls back to a bracketed, safeguarded Newton search with its own 20 tries when plain Newton fails.
- Why: the receipts under `receipts/excel-desktop-vs-forge-2026-12-20/` showed both engines disagreeing with Excel on these cases.
- Evidence: the receipt values only (source `excel-mac-16118-receipts-2026-12-20`), never either engine. Existing fixtures that contradicted the observations were updated, and unobserved neighbours (`0^0`, `(-8)^(1/3)`, `PERMUTATIONA(0,2)`, `COTH/CSCH/SECH(1000)`, PROB with a zero probability, PERMUT over a blank or -0.9) follow them as labelled profiles.
- Boundaries: `^`, `COT`/`CSC`/`SEC`, `T.INV.2T` above 1, `TINV` at exactly 1, `PERMUTATIONA(0,0)` (kept 1) and `POWER(0,-1)` were not observed. `TINV(1.5,60)` matches Excel within the fixture tolerance in both engines, but the engines differ from each other in the 14th digit through the shared T.INV kernel (pre-existing). Evidence grades were not changed.

### 2026-12-18 — claude-code/Claude — reference union and intersection operators
- Changed: both engines parse Excel's reference operators. A space between two references is their intersection (it binds tighter than negation and percent, looser than `:`): an overlapping intersection is an ordinary cell or range everywhere a reference works, and a non-overlapping one is `#NULL!`. A comma inside extra parentheses is a union; `AREAS` counts it, and anywhere else it is refused as `unsupported_formula` (`reference union (A1,B1) is only calculated by AREAS`). Intersections whose sides name different sheets (or one qualified, one not) are refused (`reference intersection across worksheets is not calculated`). The parse tree keeps both operands, so rendering, formula copy and dependencies see them; evaluation replaces each intersection with the cells it names. Seven shared fixtures (4,874 → 4,881) and one source record (`ms-correct-null-error`, 501 → 502). No `schema_version` / `model_version` bump.
- Why: an external eval (the CC BY 4.0 "Can I Spreadsheet?" dataset) failed Microsoft's `AREAS((B2:D4,E5,F6:I9))`, `AREAS(B2:D4 B2)` and an `ERROR.TYPE` of a `#NULL!` intersection with `parse_error` in both engines.
- Evidence: Microsoft's AREAS examples (3 and 1), ERROR.TYPE table (`#NULL!` is 1), the "Correct a #NULL! error" and "Detect formula errors" pages (`=SUM(C2:C3 E4:E6)` is `#NULL!`), the operator precedence page, and hand arithmetic (`SUM(A1:C3 B2:B5)` reads B2:B3). Never from either engine. Python and Rust tests hold both engines, through the native bridge, to the same values and refusal messages.
- Boundaries: a union is calculated only as the whole argument of `AREAS`; nested unions and unions used outside `AREAS` are refused, and an intersection with a computed reference (`INDEX(...) B2`), a LET-bound name or a value is a parse error. Excel Desktop not observed; grades stay `dual_engine`.
- Next/remaining: union semantics for other reference-taking functions (`SUM((A1,B1))`, `INDEX` area_num) if a workbook needs them.

- **2026-12-14 (America/New_York) — PR #268 independent review:** IMSUM/IMPRODUCT now flatten ranges/arrays in both engines (was `#VALUE!`). Added 16 edge fixtures (mixed i/j suffix, IMDIV by zero → `#NUM!`, Kelvin, case-sensitive `KM`, scientific complex text, bool/empty/bad parse). Fixture count 3,558→3,574. Local gate PASS; squash-merged after review.


### 2026-12-14 — cursor/Composer — TEXT month/weekday, mixed #/0, fractions, IFS blanks
- Changed: deepened the Wave 5 `TEXT` subset in both engines with English `mmm`/`mmmm`/`mmmmm` and `ddd`/`dddd`, mixed `0`/`#` fractional digit trimming, and Microsoft `# ?/?` fraction codes (best-fraction independent arithmetic). Eighteen shared fixtures on top of main's 3,281 (→ 3,299), including Microsoft TEXT fraction/date examples, format-code table cases for `#.0#`, `SUMIFS`/`COUNTIFS`/`AVERAGEIFS` blank-criterion edges, and three large-magnitude `# ?/?` whole-part cases above signed 64-bit (Rust formats via `unsigned_integer_digits`, not `i64`). Semantic spec, behavior-profile and Formula Lab notes updated. No new catalog functions; no `schema_version` / `model_version` bump.
- Why: PR #256 review residuals and Wave 5 remaining-gap notes; ledger labels and period headings need month names and mixed formats, and IFS blank criteria were thin.
- Evidence: Microsoft TEXT page (`TEXT(4.34,"# ?/?")=4 1/3`, `TRIM(TEXT(0.34,"# ?/?"))=1/3`, `DDDD` weekday), Microsoft number-format codes (`#.0#`, `mmm`/`dddd`), civil-calendar Wednesday for `DATE(2012,3,14)`, and independent blank-criterion sums/averages. Never from either engine.
- Boundaries: scientific notation, AM/PM times, multi-section `;` formats and colour/condition brackets still `#VALUE!`. English month/weekday names only. Excel Desktop not observed; grades stay `dual_engine`.
- Next/remaining: scientific/AM/PM TEXT; array shaping; P0-6/P0-7; SUBTOTAL/AGGREGATE.

### 2026-12-14 — cursor/Composer — Excel Desktop observation harness
- Changed: added `tools/excel_desktop/` (generate / observe / compare), receipt and manifest schemas, VBA + Office Script macros, synthetic fixture receipts under `fixtures/excel_desktop/`, and docs (`docs/excel-desktop-harness.md`, cross-links). Reuses `tools/accounting_corpus` and `tools/bench` fixtures. No `schema_version` / `model_version` bump. No engine behavior change.
- Why: Excel Desktop cannot run in the cloud; Jim needs a lean local observe loop with sanitized receipts and independent expected values.
- Evidence: tests use hand-authored synthetic receipts (clearly labelled, not real Excel output). Local gate results are pasted on the pull request.
- Boundaries: expected values never from either engine; receipts forbid usernames, home paths, machine names, and licence fields.
- Next/remaining: Jim runs `observe` on a Desktop machine and may commit a sanitized receipt later.

### 2026-12-14 — cursor/Composer — Deterministic preview comparison context
- Changed: `preview_inputs` now shares one calculation context across the before and after passes by default (Python `CalculationSession`, Rust `preview_inputs` / `preview_inputs_with`, and both agent adapters). Ordinary `calculate` still captures a fresh context per call. Docs: `docs/volatile-functions.md`, proposed spec 05, README compare-inputs section. Tests with independent arithmetic (A1×2 → 40/50; pinned RAND seed 42 → `0.25625134560188256` at `S!B1`). No `schema_version` / `model_version` bump. Did not touch `worksheet_functions` / `lib.rs` function-family files.
- Why: default preview captured separate contexts per pass, so a volatile cell such as `RAND()` appeared to change because of an unrelated input proposal.
- Evidence: reproduced on `main` in both engines with env pins cleared; after the fix before/after RAND and `calc` agree. `bash tools/gate.sh` on the working tree (see the pull request).
- Boundaries: comparison mode is for preview/compare only; live recalculation and undo/redo/replay keep per-pass or recorded contexts.
- Next/remaining: none for this defect.

### 2026-12-14 — cursor/Composer — Spec 15 D3.6 twin alignment
- Changed: Python `check_bound_form` now refuses non-`workbook_binding` slots as `invalid_manifest` at `slots.inputs.*` / `slots.outputs.*` before source checks, matching TypeScript. Shared refusal case `bound-form-non-workbook-binding-slot`. Proposed README Notes no longer attribute `98b4d5b` to the shared validator twin (#235 was view-composition; #236 was the twin). Spec 15 base rebased. No `schema_version` / `model_version` change. Did not touch evaluators or `worksheet_functions`.
- Why: independent review of #236 found a Python/TS twin gap on Spec D3.6 and a docs SHA misattribution after #236 merged.
- Evidence: `bash tools/gate.sh` on the working tree (see the pull request).
- Boundaries: Formula Lab prototype companion only; G-D still open.
- Next/remaining: James on G-D.

### 2026-12-14 — cursor/Composer — ledger text formats and precise ceiling/floor
- Changed: implemented `TEXT`, `FIXED`, `NUMBERVALUE`, `DOLLAR`, `CEILING.PRECISE`, `FLOOR.PRECISE` and `ISO.CEILING` in both engines. Catalog entries, semantic specs and Microsoft source records for all seven. Thirty-seven shared fixtures on top of main's 3,244 (→ 3,281), including Microsoft printed examples, independent ROUND/serial arithmetic, date-path refusals for `;`/`]`/`@`/`?` (bounded subset; Microsoft uses those characters for multi-section, bracket, text, and fraction formats), and large-magnitude FIXED/DOLLAR/TEXT cases above signed 64-bit integer range (independent decimal arithmetic of 10^20). README/CONTEXT/status counts updated (222 → 229 implemented; 299 → 292 catalog-only). Insights rank 3 ledger subset marked closed. Aligned Rust date-path forbidden characters with Python; clippy-clean TEXT padding; Rust formats magnitudes without `i64` saturation.
- Why: Wave 5 accounting fidelity — insights rank 3 leftover plus precise ceiling/floor used in tax/accounting rounding; accounting corpus wanted `TEXT`.
- Evidence: expected values from Microsoft's TEXT, FIXED, NUMBERVALUE, DOLLAR, CEILING.PRECISE, FLOOR.PRECISE and ISO.CEILING pages (FIXED(1234.567,1)=1,234.6; NUMBERVALUE("2.500,27",",",".")=2500.27; TEXT(1234.567,"$#,##0.00")=$1,234.57; CEILING.PRECISE(-4.3)=-4) plus independent DOLLAR parentheses and DATE(2012,3,14)→serial 40982 date text. Never from either engine.
- Boundaries: `TEXT` format subset refuses fractions, scientific and AM/PM; `DOLLAR`/`FIXED`/`NUMBERVALUE` omitted separators use a US/en profile. Excel Desktop not observed; grades stay `dual_engine`. No `schema_version` / `model_version` bump.
- Next/remaining: broader `TEXT` formats; array shaping (`TRANSPOSE`/`TOCOL`/…); P0-6/P0-7; SUBTOTAL/AGGREGATE.

### 2026-12-14 — cursor/Composer — simple financial leftovers
- Changed: implemented `EFFECT`, `NOMINAL`, `RRI`, `PDURATION`, `FVSCHEDULE`, `DOLLARDE`, `DOLLARFR` and `ISPMT` in both engines as standalone helpers in `worksheet_functions` (Python and Rust), with thin dispatch only. Catalog entries, semantic specs and Microsoft source records for all eight. Forty-two shared fixtures on top of main's 3,202 (→ 3,244), including Microsoft printed examples, independent closed-form arithmetic, and six parity cases for DOLLARDE half-away ties, PDURATION log1p tiny rates, and EFFECT mixed-error precedence. README/CONTEXT/status counts updated (214 → 222 implemented; 307 → 299 catalog-only). Insights rank 7 marked closed.
- Why: insights rank 7 after reciprocal trigonometry; coherent closed-form financial family beside existing TVM.
- Evidence: expected values from Microsoft's EFFECT, NOMINAL, RRI, PDURATION, FVSCHEDULE, DOLLARDE, DOLLARFR and ISPMT pages (EFFECT(0.0525,4)=0.0535427; NOMINAL(0.053543,4)=0.05250032; RRI(96,10000,11000)=0.0009933; PDURATION examples 3.86 and 87.6; FVSCHEDULE(1,{0.09,0.11,0.1})=1.3309; DOLLARDE/DOLLARFR printed pairs) plus independent equations. Never from either engine.
- Boundaries: `npery`/`fraction` truncate toward zero as documented. `ISPMT` uses `pv*rate*(per/nper-1)` without an extra 1..nper gate (Microsoft zero-based vs 1..nper conflict). Excel Desktop not observed; grades stay `dual_engine`. No `schema_version` / `model_version` bump.
- Next/remaining: `TEXT`/`FIXED`/`NUMBERVALUE`; array shaping; P0-6/P0-7.

### 2026-12-13 — cursor/Composer — Shared view-module validator twin
- Changed: Spec 15 shared fail-closed validator. Python `validate_ui_module_manifest` mirrors Formula Lab `validateManifest` / `parseManifest` (structure + correspondence, including `check_function_reference` and optional composition registry / workbook binding checks). Shared refusal fixture `fixtures/ui-modules/manifest-refusals.v1.json` exercised by pytest and Node. Docs/VIEW_MODULES/status tables. No `schema_version` / `model_version` change. Did not touch evaluators, `worksheet_functions`, or `rust/src/lib.rs`.
- Why: generated manifests need one refusal contract on both sides after panel kinds and view-composition; G-D stays open.
- Evidence: `bash tools/gate.sh` on the working tree (see the pull request).
- Boundaries: Formula Lab prototype companion only; not a public host API.
- Next/remaining: James on G-D.

### 2026-12-13 — cursor/Composer — View-composition and panel UX consistency
- Changed: Spec 15 Formula Lab-internal `view-composition` kind (`layout` of panel→module_id; fixture `formula-lab-chrome.v1.json`) plus shared empty/aria chrome across Functions, Bindings, Formula issues and Array result (`mountEmpty`/`setEmptyState`/`formatObservationValue`, shared `refuse`, `#formula-issues-empty` / `#array-result-empty`). Docs/VIEW_MODULES status tables. No `schema_version` / `model_version` change. Did not touch evaluators or `rust/src/lib.rs`.
- Why: open question 4 on Spec 15 (composition) plus UI/UX consistency across mounted panels without a public host promise (G-D).
- Evidence: `bash tools/gate.sh` on the working tree (see the pull request).
- Boundaries: Formula Lab prototype only; composition is not a host API.
- Next/remaining: James on G-D.

### 2026-12-13 — cursor/Composer — Array-preview view module
- Changed: additive `array-preview` kind on the Formula Lab UI module companion. Schema enum and `if`/`then` for `array_preview` → `session.array_result`; fixture `fixtures/ui-modules/formula-lab-array-preview.v1.json`; TypeScript model/mount keeping `#array-note` / `#array-table` with `vm-array-table`; Formula Lab chrome mounts via `renderModule` + `mountRenderedModule` over session array observations (view does not calculate or spill). Python `check_array_preview`. Node and pytest coverage; docs/VIEW_MODULES/FLOWS. No `schema_version` / `model_version` change. Did not touch `rust/src/lib.rs` or Python formula evaluators.
- Why: proposed spec 15 next panel kind after formula-issues — same fail-closed companion path for multi-cell formula results already projected by the session.
- Evidence: `bash tools/gate.sh` on the working tree (see the pull request).
- Boundaries: Formula Lab prototype only; not a host API (G-D). View composition remains.
- Next/remaining: James on G-D; view composition.

### 2026-12-13 — cursor/Composer — Formula-issues view module
- Changed: additive `formula-issues` kind on the Formula Lab UI module companion. Schema enum and `if`/`then` for `diagnostics` → `session.diagnostics`; fixture `fixtures/ui-modules/formula-lab-issues.v1.json`; TypeScript model/mount keeping `#formula-issue-list` / `.issue` with `vm-issue` / `vm-issue-list`; Formula Lab chrome mounts via `renderModule` + `mountRenderedModule` over calculate diagnostics (view does not calculate). Python `check_formula_issues`. Node and pytest coverage; docs/VIEW_MODULES/FLOWS. No `schema_version` / `model_version` change. Did not touch `rust/src/lib.rs` or Python formula evaluators.
- Why: proposed spec 15 next panel kind after Functions and Bindings — same fail-closed companion path for session diagnostics.
- Evidence: `bash tools/gate.sh` on the working tree (see the pull request).
- Boundaries: Formula Lab prototype only; not a host API (G-D). `array-preview` and view composition remain.
- Next/remaining: James on G-D; `array-preview` / view composition.

### 2026-12-13 — cursor/Composer — reciprocal trigonometry
- Changed: implemented `COT`, `CSC`, `SEC`, `ACOT`, `COTH`, `CSCH`, `SECH` and `ACOTH` in both engines. Catalog entries, semantic specs and Microsoft source records for all eight. Seventy-eight shared fixtures on top of main's 3,124 (→ 3,202), including Microsoft printed examples, reciprocal identities, the `|number| < 2^27` magnitude bound, `COT(0)=#DIV/0!`, `ACOTH` domain refusals, and hyperbolic overflow profiles. README/CONTEXT/status counts updated (206 → 214 implemented; 315 → 307 catalog-only). Catalog `coverage.note` counts match 214/307. Insights skipped-family list drops reciprocal trig.
- Why: insights rank 6 second slice after hyperbolic trigonometry; clean scalar kernels with Microsoft pages.
- Evidence: expected values from Microsoft's COT, CSC, SEC, ACOT, COTH, CSCH, SECH and ACOTH pages (COT(30)=-0.156; COT(45)=0.617; CSC(15)=1.538; SEC(45)=1.90359; SEC(30)=6.48292; ACOT(2)=0.4636; COTH(2)=1.037; CSCH(1.5)=0.4696; SECH(45)=5.73E-20; SECH(30)=1.87E-13; ACOTH(6)=0.168) and independent reciprocal identities. Never from either engine.
- Boundaries: `|number| >= 2^27` returns `#NUM!` as Microsoft documents. `COT(0)` is `#DIV/0!` as documented; `CSC(0)`, `COTH(0)` and `CSCH(0)` return `#DIV/0!` as Workbook Forge profiles. `ACOTH` outside `|number| > 1` returns `#NUM!`. Excel Desktop not observed; grades stay `dual_engine`.
- Next/remaining: `TEXT`/`FIXED`/`NUMBERVALUE`; simple financial leftovers; P0-6/P0-7.

### 2026-12-13 — cursor/Composer — Mount bound-form in Formula Lab chrome
- Changed: Formula Lab Bindings panel mounts `bound-form` from `generateBoundForm` (companion manifest), shared `mountRenderedModule` dispatch, session observations via snapshot/calculate (view does not calculate), `viewModuleErrorText` on mount failure. Playwright and Node coverage. No `schema_version` / `model_version` change. Did not touch `rust/src/lib.rs` or Python formula evaluators.
- Why: proposed spec 15 next slice — show declared v1 inputs/outputs beside the sheet without hardcoding the form.
- Evidence: `bash tools/gate.sh` on the working tree (see the pull request).
- Boundaries: Formula Lab prototype only; not a host API (G-D). Browser command API unchanged; companions attach by workbook name for known operating-scenario exports.
- Next/remaining: James on G-D; other panel kinds / view composition.

### 2026-12-13 — cursor/Composer — hyperbolic trigonometry
- Changed: implemented `SINH`, `COSH`, `TANH`, `ASINH`, `ACOSH` and `ATANH` in both engines. Catalog entries, semantic specs and Microsoft source records for all six. Sixty shared fixtures on top of main's 3,064 (→ 3,124), including Microsoft printed examples, odd/even identities, inverse round-trips, and domain refusals. README/CONTEXT/status counts updated (200 → 206 implemented; 321 → 315 catalog-only). Catalog `coverage.note` counts match 206/315. Insights skipped-family list drops hyperbolic; reciprocal trig remains.
- Why: insights rank 6 first slice after circular trigonometry; clean scalar kernels with Microsoft pages.
- Evidence: expected values from Microsoft's SINH, COSH, TANH, ASINH, ACOSH and ATANH pages (2.868*SINH(0.0342*1.03)=0.1010491; COSH(4)=27.308233; COSH(EXP(1))=7.6101251; TANH(-2)=-0.964028; TANH(0)=0; TANH(0.5)=0.462117; ASINH(-2.5)=-1.647231146; ASINH(10)=2.99822295; ACOSH(1)=0; ACOSH(10)=2.9932228; ATANH(0.76159416)=1.00000001; ATANH(-0.1)=-0.100335348) and independent hyperbolic identities. Never from either engine.
- Boundaries: `ACOSH` below 1 and `ATANH` outside (-1, 1) return `#NUM!` as Workbook Forge profiles (Microsoft states the domains and does not name the errors). Non-finite results return `#NUM!`. Excel Desktop not observed; grades stay `dual_engine`.
- Next/remaining: reciprocal trig (`COT`/`CSC`/`SEC`/…); `TEXT`/`FIXED`/`NUMBERVALUE`; P0-6/P0-7.

### 2026-12-13 — cursor/Grok — Formula Lab view-module UI consistency
- Changed: shared `vm-*` panel list, empty and labeled meta styles for view modules; `dom.ts` / `labels.ts` helpers used by `function-reference` and `bound-form`; accessibility labels on bound-form Cell/Value lines; empty-state for a form with no slots; authoring contract `web/univer-spike/VIEW_MODULES.md`; Python `view_module_error_text` for notice wording. No `schema_version` or `model_version` change. Bound-form still not mounted in page chrome. Did not touch `rust/src/lib.rs` or Python formula evaluators.
- Why: bound-form and Functions painted with different markup and no shared empty/error copy; review asked for labeled fields and a documented authoring path.
- Evidence: `bash tools/gate.sh` on the working tree (see the pull request).
- Boundaries: Formula Lab prototype only; not a host API (G-D).
- Next/remaining: James on G-D; whether bound-form is mounted in Formula Lab chrome.

### 2026-12-13 — cursor/Composer — CLEAN, UNICHAR and UNICODE
- Changed: implemented `CLEAN`, `UNICHAR` and `UNICODE` in both engines. Catalog entries, semantic specs and Microsoft source records for all three. Twenty-five shared fixtures on top of main's 3,039 (→ 3,064), including C1 keep, `U+DFFF`, and an astral round-trip. README/CONTEXT/status counts updated (197 → 200 implemented; 324 → 321 catalog-only). Catalog `coverage.note` counts match 200/321. Insights audit continues to skip gitignored `pkg/`.
- Why: insights rank 3 first slice after `T` already shipped with TYPE; `TEXT`/`FIXED`/`NUMBERVALUE` stay catalog-only because format parsing is a larger profile.
- Evidence: expected values from Microsoft's CLEAN, UNICHAR and UNICODE pages (CLEAN of CHAR(9)&"Monthly report"&CHAR(10) is Monthly report; UNICHAR(66)=B, UNICHAR(32) is a space, UNICHAR(0)=#VALUE!; UNICODE(" ")=32, UNICODE("B")=66), Microsoft's 0-through-31 and partial-surrogate remarks, and independent Unicode (UNICHAR(169)=©, UNICODE("BA")=66, UNICHAR(128512) round-trip). Never from either engine.
- Boundaries: CLEAN keeps character 127 and the named C1 controls, as Microsoft documents. UNICHAR surrogates are `#N/A`; empty UNICODE is `#VALUE!` as a Workbook Forge profile. Excel Desktop not observed; grades stay `dual_engine`.
- Next/remaining: `TEXT`/`FIXED`/`NUMBERVALUE`; P0-6/P0-7; INDIRECT.

### 2026-12-13 — cursor/Composer — AREAS and OFFSET
- Changed: implemented `AREAS` and `OFFSET` in both engines. Catalog entries, semantic specs and Microsoft source records for both. Thirty shared fixtures on top of main's 3,009 (→ 3,039), including `AREAS(OFFSET(...))` and zero/negative width cases. Defined-name `Dynamic=OFFSET(Inputs!$A$1,1,0)` now calculates as 1000 (`Inputs!A2`); `INDIRECT` names stay refused. Compiler coverage treats `OFFSET` as deterministic Excel semantics, not a planned provider binding. README/CONTEXT/status counts updated (195 → 197 implemented; 326 → 324 catalog-only). Formula analysis follows literal OFFSET targets so workbook graphs include the computed range. Catalog `coverage.note` counts match 197/324. Insights audit skips gitignored `pkg/` so regenerating with a local wasm build does not pollute the appendix.
- Why: insights rank 2 leftover `AREAS` plus an INDEX-style reference helper used in authored workbooks and defined names, after ROW/COLUMN/ADDRESS landed in #213.
- Evidence: expected values from Microsoft's AREAS and OFFSET pages (AREAS(B2:D4)=1; OFFSET(D3,3,-2,1,1) is B6=4; SUM(OFFSET(D3:F5,3,-2,3,3)) is B6:D8=34 reconstructed as 4+10+8+3+6+1+0+2+0; OFFSET(D3,-3,-3)=#REF!) and independent arithmetic. Never from either engine.
- Boundaries: union references and space intersection are not parsed; OFFSET of INDEX/CHOOSE is `#VALUE!` because this evaluator does not keep addresses on selected ranges; negative height/width refused as `#VALUE!` per Microsoft's positive-number sentence; OFFSET is not volatile. Excel Desktop not observed; grades stay `dual_engine`. INDIRECT is deferred.
- Next/remaining: INDIRECT; union parsing if AREAS multi-area is needed.

### 2026-12-13 — cursor/Grok — Bound-form view module (proposed spec 15)
- Changed: additive `bound-form` kind on the Formula Lab UI module companion. Schema enum and `if`/`then` for `workbook_binding` slots; deterministic generator (`python/workbook_forge/ui_modules.py` and `generateBoundForm`) from a workbook's declared v1 `bindings.inputs` / `outputs`; fixture `fixtures/ui-modules/operating-scenario-bound-form.v1.json`; TypeScript renderer that paints observations and refuses undeclared names. No `schema_version` or `model_version` change. Shared `shell.css` unchanged; bound-form is not mounted in the page chrome.
- Why: vision "Model → software" needs a validated layout over named bindings without a second calculator or a workbook version bump.
- Evidence: `bash tools/gate.sh` on the working tree (see the pull request). Generator output matches the fixture; generated names are exactly the declared bindings; a ghost name and missing workbook context are refused; missing observations stay `missing`.
- Boundaries: Formula Lab prototype only; not a public host contract (G-D). Renderer does not calculate or write cells. `formula-issues`, `array-preview`, and view composition are not built.
- Next/remaining: James on G-D; whether bound-form is mounted in Formula Lab chrome.

### 2026-12-13 — cursor/Grok — Formula Lab view-module companion (proposed spec 15)
- Changed: proposed spec 15 (`docs/specs/proposed/15-view-modules.md`) for a declarative UI module manifest (slots and bindings onto existing catalog / workbook-binding / session surfaces). Companion schema `schemas/ui-module-manifest.v1.schema.json` with `manifest_version` 1; `schema_version` and `model_version` do not appear and do not move. Formula Lab's Functions panel is built from `fixtures/ui-modules/formula-lab-functions.v1.json` by a fail-closed renderer (`web/univer-spike/src/view-modules/`). Shared shell styles were not changed. `tools/insights_audit.py` skips `pkg/` so wasm output is not counted as source.
- Why: a host or an AI can compose a UI from a validated document instead of bespoke panel code, without inventing engine behaviour.
- Evidence: `bash tools/gate.sh` passed on the working tree (see the pull request). Schema and renderer tests refuse unknown kinds, extra properties, and a function-reference bound to a workbook input.
- Boundaries: Formula Lab prototype only; not a public host contract (G-D). Kinds other than `function-reference`, bound-form generation, and view composition are not built.
- Next/remaining: James on G-D; whether `bound-form` is the next additive kind.

### 2026-12-13 — cursor/Composer — P0 Python/Rust parity gaps
- Changed: closed insights P0-1…P0-5. Both engines refuse fractional character/position/occurrence/`VLOOKUP` column args with `#VALUE!`; Rust `DATE(1900,0,256)` matches independent serial arithmetic (`225`); omitted/empty `TEXTAFTER`/`TEXTBEFORE` text is empty text; exact `HLOOKUP` returns a leading error cell like exact `MATCH`/`VLOOKUP`; approximate `MATCH`/`VLOOKUP` skip mixed types like `HLOOKUP`. Nineteen shared fixtures (2,960 → 2,979). Semantic specs, `docs/behavior-profiles.md` and `docs/insights.md` updated; derived catalogs regenerated.
- Why: dual-engine disagreement or self-inconsistent lookup profiles blocked Formula Lab / Python SDK parity.
- Evidence: expected values from Microsoft docs (DATE serial 1 = 1900-01-01; month &lt; 1 rolls), independent arithmetic for month-zero day overflow with the 1900 leap-day offset, or explicit Workbook Forge refuse/same-type profiles where Microsoft is silent. Never from either engine.
- Boundaries: Excel Desktop not observed for these cases; grades stay `dual_engine` / profile. P0-6 and P0-7 remain open. ROW/COLUMN/ADDRESS left to a separate worker.
- Next/remaining: Excel spot-check of the closed profiles; P0-6/P0-7; grid identity functions.


### 2026-12-13 — cursor/Composer — ROW, COLUMN and ADDRESS in both evaluators
- Changed: `ROW`, `COLUMN` and `ADDRESS` are implemented by hand in the Python and Rust evaluators, with a catalog entry, a semantic spec, a Microsoft source record and a Formula Lab note for each, and 25 shared fixture cases. `ROWS` and `COLUMNS` were already on main. No `schema_version` or `model_version` change, and no new error code.
- Why: ranked insight #2 from the codebase-gap insights list: grid identity functions that authored workbooks and Formula Lab hit often as unsupported.
- Evidence: the catalog went from 192 to 195 implemented functions (326 of 521 remain catalog-only), from 192 to 195 semantic specs, from 221 to 224 source records and from 2,979 to 3,004 fixture cases. Expected values are Microsoft's printed examples and independent worksheet-bound arithmetic. Scalar first-row/leftmost-column results for multi-cell ranges and toward-zero truncation of fractional ADDRESS arguments are documented Workbook Forge profiles. None of those expected values was taken from either engine.
- Boundaries: nothing was observed in Excel. Vertical/horizontal array returns for multi-cell `ROW`/`COLUMN`, multi-area references and `AREAS` remain outside this slice. The source compiler's function table was not extended.
- Next/remaining: Excel observation of fractional ADDRESS arguments and of `ROW`/`COLUMN` over a multi-cell range in array context; `AREAS` as a follow-up.

### 2026-12-10 — claude-code/Claude Opus 5.5 — INDEX with one position on a one-row array or reference
- Changed: in both engines, `INDEX` with no `column_num` over a source of one row reads the single position as the column. `=INDEX({1,2},2)` is 2 and `=INDEX(A1:C1,2)` is `B1`; before, both engines returned `#REF!`. A one-column source still reads the position as the row, and a two-dimensional source is unchanged. Two fixtures that asserted `#REF!` (`index-array-constant-supplied-row`, `index-supplied-row-on-one-row-reference`) now expect the element and are renamed; five cases were added (2,892 to 2,897).
- Why: Excel selects the element. Microsoft's `WorksheetFunction.Index` page (learn.microsoft.com/office/vba/api/excel.worksheetfunction.index) says to use `INDEX(reference,column_num)` for a single row reference; the earlier profile followed the `INDEX(reference,,column_num)` wording on another Microsoft page and read the supplied position as the row.
- Evidence: the new cases failed in Python before the change. `bash tools/gate.sh` passed on the working tree: pytest 6,153 passed, ruff clean, `cargo fmt --check` and `cargo clippy -D warnings` clean, every Rust test passed, the wasm build and Node tests passed. An INDEX parity probe over 793 forms (13 sources of every shape, crossed with positions 0 to 4, fractional, text, logical, negative, error and blank, plain and inside `SUM`) agreed between the Python engine and the rebuilt Rust bridge on 791.
- Pre-existing difference, not changed here: `=INDEX(A1,,)` with both positions blank on a one-cell reference is a one-by-one range in Python and a scalar in Rust; main already behaves this way.
- Boundaries: the array-constant result was reported from Excel by James, not captured in a committed receipt, so the grade stays `dual_engine`. `INDEX` with one position on a source of several rows and columns (`=INDEX({1,2;3,4},2)`) still returns the first column of that row in both engines; whether Excel returns the whole row there was not checked.
- Next/remaining: an Excel observation for `=INDEX({1,2},2)`, `=INDEX(A1:C1,2)` and `=INDEX({1,2;3,4},2)`.

### 2026-12-10 — grok — Rust INDEX positions and two-dimensional MATCH ranges
- Changed: Rust `INDEX` returns `#VALUE!` when `row_num`, `column_num` or `area_num` is a computed array, and an error value in those arguments is still returned first, so `=INDEX(A1,1/0,1,2)` stays `#DIV/0!`. Rust `MATCH` returns `#VALUE!` when `lookup_array` is a range with more than one row and more than one column, the same limit already applied to a computed array. Eleven shared fixture cases were added, 2,881 to 2,892. Nothing here was checked in Excel.

### 2026-12-10 — cursor/Grok 4.7 — Formula Lab shell design system
- Changed: `web/univer-spike/src/shell.css` only. The shell now has tokens for type, space, color (light and dark), elevation, radii, focus and motion. The app bar and the status bar are an ink frame; the panel and the grid keep the canvas neutrals that match `forgeTheme`. Control borders are darker than the grid lines. A stopped calculation and the status dots use light colors on the ink, because the canvas green and red do not read there. An empty function search is a centered card. Focus rings sit outside the control. `prefers-reduced-motion` still turns animation and transitions off, and `forced-colors` replaces the ink frame with the system colors.
- Why: the frame was already usable and already cleared 4.5:1, and it still looked like a plain toolbar around the grid.
- Evidence: branch-local. No Playwright test was edited. `CHROMIUM_PATH` set, `npm run test:e2e` in `web/univer-spike` — 70 passed, including the tablet status line, the phone status line, the 44px touch targets and the function-search focus tests. Screenshots at 375, 768 and 1280 in light and dark, before and after, are in the pull request. Text pairs used by the shell were measured above 4.5:1, and the control borders above 3:1.
- Boundaries: headless Chromium only; no physical phone. The grid's own colors are unchanged. GitHub Actions is blocked by billing, so the local checks in the pull request are the evidence.
- Next/remaining: none for this pass.

### 2026-12-11 — cursor/Composer — bitwise operators and base conversion in both evaluators
- Changed: `BITAND`, `BITOR`, `BITXOR`, `BITLSHIFT`, `BITRSHIFT`, `BASE` and `DECIMAL` are implemented by hand in the Python and Rust evaluators, with a catalog entry, a semantic spec, a Microsoft source record and a Formula Lab note for each, and 18 shared fixture cases. No `schema_version` or `model_version` change, and no new error code.
- Why: ranked insight #5 from the codebase-gap insights list: engineering bitwise operators and base conversion that agents need for bit masks and radix work.
- Evidence: the catalog went from 185 to 192 implemented functions (329 of 521 remain catalog-only), from 185 to 192 semantic specs, from 214 to 221 source records (the `main` counts after the semantic-spec backfills) and from 2,939 to 2,965 fixture cases (18 bitwise/base cases plus 3 DECIMAL edge cases, plus 5 review cases: `DECIMAL` refuses any non-ASCII digit in both engines and counts its 255-character limit in UTF-16 units in Python as in Rust, and `BASE(-0.5,2)` is `#NUM!` because a negative argument is refused before truncation). Expected values are Microsoft's printed examples and independent binary arithmetic. A left-shift result above `(2^48)-1` returns `#NUM!` as a documented Workbook Forge profile. None of those expected values was taken from either engine.
- Boundaries: nothing was observed in Excel. The source compiler's function table was not extended.
- Next/remaining: Excel observation of the left-shift result bound and of fractional bitwise arguments.

### 2026-12-11 — cursor/Composer — type and information predicates in both evaluators
- Changed: `TYPE`, `N`, `T`, `ERROR.TYPE` and `ISNONTEXT` are implemented by hand in the Python and Rust evaluators, with a catalog entry, a semantic spec, a Microsoft source record and a Formula Lab note for each, and 42 shared fixture cases. No `schema_version` or `model_version` change, and no new error code.
- Why: ranked insight #1 from the codebase-gap insights list: tiny scalar kernels that complete `IS*` introspection for agents.
- Evidence: the catalog went from 180 to 185 implemented functions (336 of 521 remain catalog-only), from 180 to 185 semantic specs, from 209 to 214 source records (the `main` counts after the semantic-spec backfills) and from 2,897 to 2,939 fixture cases. Expected values are Microsoft's printed examples and table codes. Blank `TYPE`=1 and `T` over an error are documented Workbook Forge profiles. None of those expected values was taken from either engine.
- Boundaries: nothing was observed in Excel. `#GETTING_DATA` is not produced. `#CALC!` and `#SPILL!` follow ERROR.TYPE's "anything else" row. The source compiler's function table was not extended.
- Next/remaining: Excel observation of blank `TYPE` and of `T` over an error.

### 2026-12-09 — cursor/Grok 4.7 — circular trigonometry in both evaluators
- Changed: `SIN`, `COS`, `TAN`, `ASIN`, `ACOS`, `ATAN`, `ATAN2`, `DEGREES` and `RADIANS` are implemented by hand in the Python and Rust evaluators, with a catalog entry, a semantic spec, a Microsoft source record and a Formula Lab note for each, and 122 shared fixture cases. `ATAN2` keeps Excel's argument order, x then y. `ASIN` and `ACOS` return `#NUM!` outside -1 to 1. `ATAN2(0, 0)` returns `#DIV/0!`. No `schema_version` or `model_version` change, and no new error code.
- Why: these nine functions are the circular-trigonometry family still missing from the 521-entry inventory, and their Microsoft pages publish numeric examples that do not need an Excel session.
- Evidence: the catalog went from 171 to 180 implemented functions (341 of 521 remain catalog-only), from 134 to 143 semantic specs, from 171 to 180 source records and from 2,759 to 2,881 fixture cases. Expected values are the numbers printed on each Microsoft page, compared after rounding to those digits, and exact identities (the sine of 0 is 0, `ATAN2(0, 0)` is `#DIV/0!`). An 80-digit series for `cos(1.047)`, `tan(0.785)`, `pi/6`, `2*pi/3`, `pi/4`, `3*pi/4` and `3*pi/2` rounds to the same digits Microsoft prints. None of those expected values was taken from either engine.
- Boundaries: nothing was observed in Excel, and every new function stays at evidence grade `dual_engine`. Microsoft's `ASIN` and `ACOS` pages state the domain and do not name the error; `#NUM!` is this evaluator's existing code for a math argument outside its documented domain. A zero `ATAN2` coordinate is read as unsigned zero, so the negative x-axis is +pi, inside the documented interval that excludes -pi. `DEGREES` and `RADIANS` form `180/pi` or `pi/180` before multiplying, so a converted value that fits in binary64 is not lost to an intermediate overflow. Platform sine, cosine and tangent can differ in the last digit between Python, native Rust and WebAssembly. The source compiler's function table was not extended.
- Next/remaining: an Excel observation for the domain error and for arguments where the platform function is not exactly the mathematical value, such as `SIN(PI())`.

### 2026-12-08 — cursor/Claude Opus 5.5 — Formula Lab keeps `Not downloaded` in view on a phone
- Changed: `web/univer-spike/src/shell.css` only, plus tests and FLOWS.md. At 480 px wide or less, the ready calculation state shows its green dot without the words `All changes calculated` (they stay in the DOM, so the status region still reads them), and the separator after it is dropped. `Calculating…` and a stopped engine keep their words.
- Why: walking the flows at phone sizes found the status line cut off on the right. With touch sizes at 390 px, and with a mouse at 320 px, `· Not downloaded`, the only sign that the work exists nowhere else, was clipped, and the file name was cut to its first letters.
- Evidence: branch-local. New Playwright tests `narrow screen: the status line keeps the version and the Not downloaded mark in view at 375px and 320px` and, with emulated touch, `the status line keeps the version and the Not downloaded mark in view on a phone, down to 320px`. Without the CSS change both fail (the mark ends at 414 px in a 382 px line at 390 px with touch, and at 355 px in a 312 px line at 320 px with a mouse). The suite and `bash tools/gate.sh` results are in the pull request.
- Boundaries: emulated phone sizes in headless Chromium; no real phone. Very long file names are still shortened to a few letters on a phone; the full name is in the tab title.
- Next/remaining: none for this flow.

### 2026-12-08 — cursor/Claude Opus 5.5 — Formula Lab: Ctrl+S and Ctrl+O, and a value still being typed is kept
- Changed: `web/univer-spike` only, on top of the `Changes not downloaded` dialog. Ctrl+S (Cmd+S) downloads and Ctrl+O (Cmd+O) opens the file picker; both are taken from the browser and do nothing while the dialog is open. Download, New workbook, Open and a drop first end a cell edit in progress with Univer's `endEditingAsync(true)`, which commits it as Enter would, and wait for Forge. The Download and Open tooltips name the keys, and both controls carry `aria-keyshortcuts`. FLOWS.md has a row for the flow.
- Why: a keyboard walk through the flows found two problems. Ctrl+S opened the browser's Save page as for the app page, and Ctrl+O opened a file in place of Formula Lab, leaving it; Excel uses both keys for save and open. And a value typed but not yet entered was left out of a download: clicking Download while the cell editor was open saved the previous version (the typed 20 came back as 10) and left the editor open, so the copy silently missed the last entry.
- Evidence: branch-local. New Playwright test `keyboard save and open: Ctrl+S downloads and Ctrl+O opens instead of the browser, and a value still being typed is kept first` reads each downloaded copy back in a fresh worker. With the commit step removed from Download it fails (A1 is 10, expected 20). The suite and `bash tools/gate.sh` results are in the pull request.
- Boundaries: headless Chromium only. Whether a browser lets a page take Ctrl+O and Ctrl+S everywhere (for example in a kiosk or with an extension bound to them) was not checked. An edit that Forge refuses is committed and refused as it would be with Enter.
- Next/remaining: none for this flow.

### 2026-12-08 — cursor/Claude Opus 5.5 — Formula Lab: the keyboard can leave the grid (Ctrl+F6, Escape)
- Changed: `web/univer-spike` only. Ctrl+F6 and Ctrl+Shift+F6 (and F6 and Shift+F6 where the browser passes them on) move the focus between the page's regions: the app bar, the Developer strip in `?dev=1`, the grid, the side panel when open, the status bar when it has a button, and a message when one is shown. Regions with nothing to use are passed over. Escape in the app bar returns to the grid, and dismissing a message from the keyboard puts the focus on the grid instead of a hidden button. Nothing moves while a modal dialog is open. FLOWS.md has a row for the flow.
- Why: a walk through the flows with the keyboard only found no way out of the grid. The grid has the focus when the page loads, and Univer uses Tab and Shift+Tab to move the selection, as Excel does, so Undo, New workbook, Open, Download, Functions and a message's Dismiss button could not be reached without a mouse. Microsoft documents Ctrl+F6 and Ctrl+Shift+F6 for cycling between landmark regions in Excel for the web ("Keyboard shortcuts in Excel", Web tab, and "Use a screen reader to explore and navigate Excel"), where F6 alone belongs to the browser.
- Evidence: branch-local. New Playwright test `keyboard regions: Ctrl+F6 and Ctrl+Shift+F6 move between the app bar, the grid, the side panel and a message, and Escape in the app bar returns to the grid`, which also checks that Tab and the arrow keys still move the selection once the grid has the focus again. The suite and `bash tools/gate.sh` results are in the pull request.
- Boundaries: tested in headless Chromium. Whether a given browser hands plain F6 to the page was not checked; Ctrl+F6 is the documented key. Not tried with a screen reader. The sheet tabs and zoom control are part of Univer's grid area and are not a separate region.
- Next/remaining: a visible hint for the keys (for example in the Functions panel or a keyboard help list) is not added.

### 2026-12-08 — cursor/Claude Opus 5.5 — Formula Lab disables Undo and Redo when there is nothing to undo or redo
- Changed: `web/univer-spike` only. The adapter counts this tab's steps that Forge can undo and redo, following the worker's per-actor stacks in `rust/src/event_log.rs`: an applied edit adds an undo step and clears the redo steps, an applied undo or redo moves one step across, a `nothing_to_undo` or `nothing_to_redo` refusal sets its count to zero, and New and Open start both at zero. The Undo and Redo buttons are disabled while their count is zero. A mouse click on either returns the keyboard to the grid; from the keyboard the focus stays on the button and moves to the other one, or to the grid, when its button becomes disabled. FLOWS.md has a row for the flow.
- Why: both buttons always looked available. Pressing Undo on a fresh workbook only produced a notice, and after a mouse click on Undo the focus stayed on the button, so typing, Ctrl+Z and Ctrl+Y did nothing until the grid was clicked again.
- Evidence: branch-local. New Playwright test `undo and redo: the buttons are disabled with nothing to take back or forward, follow each step, and a mouse click leaves the keyboard on the grid`. The expected cell values are the fixture's own (A1 = 10, B1 = A1*2) and the typed inputs. The suite and `bash tools/gate.sh` results are in the pull request.
- Boundaries: the counts follow this tab only. An undo that Forge refuses with `undo_conflict` keeps its step, so Undo stays enabled and says why when pressed. Another client undoing this tab's step by event id is not reflected until this tab's next refusal.
- Next/remaining: none for this flow.

### 2026-12-08 — cursor/Claude Opus 5.5 — Formula Lab asks before New, Open or a drop replaces a version not downloaded
- Changed: `web/univer-spike` only. New workbook, Open .xlsx and a dropped `.xlsx` first wait for any change still on its way to Forge, then, when the current version has not been downloaded (the mark #161 added), open a modal `<dialog>`, `Changes not downloaded`, naming the version, the workbook and what would replace it. Its buttons are Download first (saves the current version under its own name, then replaces it), Discard changes and Cancel. The focus starts on Download first and stays in the dialog; Escape and Cancel change nothing and return the focus. A drop while the dialog is open is ignored, and the file picker is cleared at once so the same file can be chosen again after Cancel. The buttons and Escape answer the question directly: the dialog's `close` event arrives a task later, and in an early version a leftover one answered the next question as Cancel; the test checks that order. Download moved into one function shared by the Download button and the dialog. Four existing tests that replace a workbook after a change now press Discard changes. FLOWS.md has a row for the flow, and the "do not ask" sentence left in the unsaved-changes row by #161 is gone.
- Why: the only copy of a person's work was thrown away by one click on New workbook or by choosing a file, with no question asked; #161 listed this as a known gap.
- Evidence: branch-local. New Playwright test `replacing a workbook with a change not downloaded asks first: Cancel and Escape keep it, Discard replaces it, Download first saves and then replaces`, which also reads the downloaded bytes back in a fresh worker and finds the typed 7. The suite and `bash tools/gate.sh` results are in the pull request.
- Boundaries: the question is asked after the file is chosen, so a file that turns out not to be a workbook is refused after Discard changes, and the current workbook stays as before. No phone was used; the dialog was checked at 375 px with emulated touch.
- Next/remaining: none for this flow.

### 2026-11-15 — claude-code/Claude Fable 5.2 — thirteen open pull requests joined into one tree
- Changed: #118, #122 to #127 and #136 to #141 were merged together. Git merged twelve without a code conflict; the three entries above this history's earlier ones conflicted only with each other. #118 was resolved by hand: its per-cell versions read the revision from the workbook model, which spec 09 step 1 removed, so a written cell's version is now the session's new revision, the opening revision is the session's seed, and a fork carries the versions. The snapshot keeps the presentation fields and `cellRevision`. #127's temp-directory test wrote under `/dev/shm`; on a host without it the test now runs under the pytest directory with that directory's root taken out of the static list. A `set_cells` command with no edits is refused after the staleness check.
- Why: James asked for every open pull request to be merged. The empty-command refusal came from a review of the hand-resolved parts: an empty command was logged as applied at an unchanged revision, was named as the writer of a stale cell, and stopped the log from replaying.
- Evidence: `bash tools/gate.sh` on the joined tree. The gate ran on `418792e1` (the merge's second parent): pytest 5,493 passed, cargo test 312 passed and 1 ignored, and Node 32 (`web/forge-engine`) and 32 (`web/univer-spike` unit tests). Three reviewers read the #118 Rust resolution, the #118 TypeScript resolution and the #127 test change; a second agent had to reproduce each finding. Three were confirmed, none from the resolution itself. `rust/tests/cell_versions.rs` gains a test for the empty command, and the #127 test was shown to fail with the sanitiser's change switched off.
- Boundaries: nothing was observed in Excel. Replay opens a blank baseline at revision 0, so a command session over a session seeded at another revision does not replay; no shipped entry point builds one.
- Next/remaining: read the seed from `session.opened` in replay; the decisions listed in #139 and #140 still wait on James.

### 2026-11-14 — claude-code/Claude Fable 5.2 — module layering is a test
- Changed: `python/tests/test_architecture.py` reads the imports of every module in `python/workbook_forge` and the `crate::` paths of every file in `rust/src`, and fails when a module uses one from a later layer, when a module has no place in the order, when either evaluator imports file or process work, or when a generated source runtime imports anything beyond `math`, `re` and `sys`. Each failure says what to do. The places where the code goes the other way today are listed by name and must be removed from the list when they are fixed. No source file changed.
- Why: nothing held the layering that makes the evaluators reusable, and the measured graph showed how little it would take to lose it. In Rust, eleven of the nineteen modules form one dependency cycle through six uses: the evaluator reads the function list of the extraction pattern catalog and resolves names through `names`, `volatile` takes its clock from `event_log`, `xml_patterns` reports failures as `xlsx::XlsxError`, `envelope` and `xlsx` use each other, and `event_log` and `browser_contract` use each other. Python has one cycle, `envelope` and `xlsx`.
- Evidence: branch-local. The twelve tests pass on `main` at `c27ac63` and the three layering tests pass against the sources of the spec 09 step 1 branch, whose two new `session` modules already have a place in the order. The `tools/gate.sh` result is in the pull request.
- Boundaries: the check sees direct uses in the source text, not what a module reaches through another, and it does not look inside the two largest files: the Python evaluator is 7,018 lines in the package root and the Rust evaluator is 9,260 lines in the crate root.
- Next/remaining: remove the six recorded uses one at a time, cheapest first (`xml_patterns` owning its own error type; a clock passed into the volatile context; the pattern function list handed to the evaluator). Splitting the two evaluator files by function family should wait until the open drafts that edit them have merged.

### 2026-11-14 — claude-code/Claude Fable 5.2 — spec 09 step 1: the session runs over the owner model and `revision` leaves the document
- Changed: no writer in either language emits a document `revision` key any more (snapshots, conversions, imports, the scenario and the default document); the counter is state on the engine session (`python_engine.Session`, `toolkit::Session`), and the field is gone from the Rust `WorkbookModel`. A v1 toolkit document that still carries the key is accepted: the value is checked, seeds an engine session built from document text (so both JSON-lines agent runners answer the revision the document carried, as before), is echoed by the stateless `calculate` and `inspect`, and is never written back. A new contract layer, `CalculationSession` (`python/workbook_forge/session.py`, `rust/src/session.rs`), takes the owner model or opens either v1 shape through step 0's `to_toolkit`, always starts at revision 0, and offers `revision`, `preview_inputs`, `set_inputs` and `calculate`, which returns `calculation-report.v2` (`schemas/calculation-report.v2.schema.json`, 18 keys, closed). A pass that ends early (a graph-level refusal, the result budget, a worker failure) is returned and not published, in the legacy report path too. The two formula counts in the v2 report range over the pass's closure. The native bridge gains the seed, `revision`, `snapshot_with_revision`, `fork` and `calculate_report`, and its `set_inputs` conflict now carries the code `revision_conflict`. Spec 05 is rewritten as the session contract and states the nine requirements of spec 09 section 10; `CONTEXT.md`, `docs/defined-names.md` and the proposed-spec index follow. `schema_version` and `model_version` are unchanged, and the catalog, the TypeScript contract, `web/`, the v1 schemas, the version documents, `red-flags.md` and spec 09 were not edited.
- Why: decision G-A made the toolkit shape the base of the owner contract, and step 1 is the first unbuilt step on the path every later step (typed bindings, agent operations, the browser session, the source compiler) depends on.
- Evidence: branch-local, not accepted on `main`. A shared fixture, `fixtures/session-input-change.v1.json`, is replayed by `python/tests/test_canonical_session.py` on both backends and by `rust/tests/canonical_session.rs`: four input changes over the operating scenario and an inline planner, a stale apply, an unknown name, an atomic refusal, a preview, a legacy-revision document, a cached-value document and a document with formulas outside the output closure, with every v2 field compared except `engine`. Its expected values are worked by hand in the fixture (for example price 25, cost 10, fixed 1020 gives profits 480, 780 and 1230, total 2490, break-even 1020/15 = 68; the serial date 46023 is 25569 + 20454 days) and none was copied from an engine. Tests named by spec 05 exist under those names. Before any code was written, two critics read the plan against the code and four of their findings changed it (the legacy key seeding, the publish rule for a failed pass, the closure counts, a broken round-trip test). After the build, seven reviewers each took one dimension and a second agent had to reproduce each finding: 18 of 20 were confirmed, none blocking, and 17 are fixed here (the eighteenth was this entry). The most serious was that the v2 report copied an array into `outputs` past the result budget the legacy report enforces; the others were error codes that differed between the two backends for a bad argument, an unsorted `evaluated_cells` on an early-ended Rust pass, and gaps in what the fixture could detect. The files spec 09 says must pass unchanged (`test_python_engine.py`, `test_agent_python.py`, `rust/tests/command_envelope.rs`) and the agent contract tests have an empty diff. The `tools/gate.sh` result for the final commit is recorded in the pull request.
- Boundaries: nothing was observed in Excel. Written artefacts lose the `revision` key while `schema_version` stays 1: the CLI scenario model file, the browser `snapshotJson` and the replay summary's snapshot; no TypeScript reads it. A snapshot reloaded into a new session therefore starts at 0. The two document readers differ on `"revision": -0` and on a duplicated key (Python accepts, Rust refuses), and on the refusal code for three unreadable documents; the fixture lists each and the tests assert those are the only differences. Section 10's requirements are stated, not all built: `stale` is still one boolean, publication compares the revision and not the base pass, validation is whole-candidate, and there is no `changes_since` or interleaving test. `inputs[].origin` records only writes made through the session. An output later in name order than one the result budget refused is reported `not_calculated`, mirroring the legacy report. The Rust `calculate_with` still takes an unchecked UTC offset on the typed struct. The wasm test edit in `rust/src/wasm.rs` compiles for wasm32 and was not executed.
- Next/remaining: decisions for James, each with the default taken, are listed in the pull request: the legacy-key rule; whether `docs/specs/model-changelog.md` takes a dated behaviour note for writers dropping the key; `model_version` null in a v2 report for a toolkit-shape session; `calc` always present; the meaning of `base_revision`; the diagnostic vocabulary in v2; committing the v2 schema before step 6; wording for `docs/specs/red-flags.md`, which still says sessions take the canonical `Workbook`. PR #118 rewrites the same `SessionState` and `apply` block and will need a rebase at three points whichever merges second. Then spec 09 step 2, typed bindings in the owner contract.

### 2026-11-14 — claude-code/Claude Fable 5.2 — the Python evaluator no longer lets another function hide a refusal
- Changed: the Python evaluator carried a refusal (an unsupported `XLOOKUP` or `XMATCH` mode, a function it does not implement) as an ordinary error value until the formula's result was read. `IFERROR` and `IFNA` replaced it, `ISERROR` and the other `IS` functions answered for it, `COUNT`, `COUNTA` and the criteria functions read past it, and a function that checks another argument first returned that argument's error. With `B1` holding 1 and `C1` holding 2, `=IFERROR(XLOOKUP(1,B1:B1,C1:C1,,1),5)` calculated to 5 in Python and was refused as `unsupported_formula` in Rust. A refusal is now raised where it is met (`_FormulaRefusal` in `python/workbook_forge/__init__.py`) and caught only by `evaluate_result`, which returns the same error value and message as before for a formula that is refused, so `python_engine` reports the same `unsupported_formula` diagnostic. The standalone `evaluate` and `evaluate_result` change the same way: `=IFERROR(NOSUCHFUNCTION(1),5)` returned 5 and now returns `#NAME?` with the message `unsupported function NOSUCHFUNCTION`. A branch that is not evaluated still refuses nothing: `=IF(TRUE,1,XLOOKUP(1,B1:B1,C1:C1,,1))` is 1 in both engines. No Rust source, fixture, catalog entry, `schema_version` or `model_version` changed.
- Why: the project's rule for an unsupported construct is a typed refusal, never a result that was not calculated. This is the item the function batch 1 review entry of 2026-11-12 left open ("give the Python evaluator a refusal that other arguments cannot mask").
- Evidence: branch-local, not accepted on `main`. `python/tests/test_refusal_not_masked.py` runs 29 wrapping formulas with three unsupported calls on both engines; 74 of its Python cases failed before the change and none of its Rust cases did. A sweep put an unsupported call into every argument position of the 166 non-volatile implemented functions, at every argument count the catalog allows up to four, beside numbers, text, logical values, error values, an error cell and a range, and into both sides of the twelve binary operators: 30,696 formulas, each calculated by the Python engine and by the native Rust engine built from this tree. Before the change the two differed on 8,286, and on 911 of those Python returned a value that is not an error where Rust refused the formula (807) or returned an error (104). After it they differ on 6,637 and Python returns no such value. The expectations in the test file follow from the rule above, not from either engine.
- Boundaries: nothing was observed in Excel. The engines still disagree where an error value comes before the unsupported call. In `=1/0+XLOOKUP(1,B1:B1,C1:C1,,1)`, `=SUM(1/0,…)` or `=AND(NA(),…)` Rust stops at the error and returns it; Python evaluates every argument first and refuses. Excel's result there is the first error whatever the call would have returned, so neither answer is a wrong value, but this class grew from 224 formulas of the sweep to 6,533 because Python used to return the error too. The reverse, Python returning an error value where Rust refuses, fell from 5,811 to 30. The sweep also shows three differences this change does not touch: all 30 of those are `SWITCH` with an error value as its expression, where Python returns the error and Rust goes on to evaluate the cases; `SWITCH`, `TEXTBEFORE`, `TEXTAFTER` and `XLOOKUP` return a different one of two error values in the two engines (73); and `=XLOOKUP(1,1,1,…)` over typed values is 1 in Rust and `#VALUE!` in Python. Canonical `calculate` in Python still stores an unsupported `XLOOKUP` mode as `#VALUE!` without a diagnostic; that is pull request #126, which applies unchanged on top of this.
- Next/remaining: decide one rule for both engines where an error value and an unsupported call meet in one formula (stop at the first error, as Rust does, or refuse whenever the call is evaluated, as Python now does) and apply it to the other engine; the `SWITCH`, error-precedence and typed-value `XLOOKUP` differences above.

### 2026-11-13 — perplexity-computer — the SUM and AVERAGE change joined with the Formula Lab follow-ups on `main`
- Changed: `main` was merged into `builder/sum-average-selected-references` after the Formula Lab follow-ups (#134) were merged. Git merged every file without a conflict, including `catalog/capability-matrix.v0.json` and this file. `python tools/capability_matrix.py --write` and `python tools/sync_primitive_catalog.py --write` changed nothing, and `python tools/compiler_coverage.py --check` passed. No evaluator, fixture or catalog entry changed in this step; `schema_version` and `model_version` are unchanged.
- Why: the Rust evaluator is compiled into the Formula Lab's WASM engine, so the engine change had to be run in the browser together with the web code now on `main`.
- Evidence: branch-local at the time of writing. On the merged tree, with the WASM engine rebuilt from it, `npm run test:e2e` passed all 56 Playwright tests against the production build (repaint median 46.1 ms, gate 100), `web/forge-engine` `npm test` passed 31, `npm run test:unit` passed 32, and `typecheck`, `check:functions` (171 notes for 171 functions), `check:licenses` and `size` passed. No browser test puts a logical value or text behind `IF` or `CHOOSE` into `SUM` or `AVERAGE`, so these runs show that nothing else in the page moved, not that the page shows the new results. The full `tools/gate.sh` result for this commit is recorded in pull request #135.
- Boundaries: nothing was observed in Excel, and no phone or tablet was used. The boundaries and open decisions in the entry below are unchanged by this step.
- Next/remaining: as in the entry below.

### 2026-11-12 — perplexity-computer — SUM and AVERAGE read a selected one-cell reference as a reference
- Changed: with `A1` holding TRUE or the text `5`, `=SUM(IF(TRUE,A1))` and `=SUM(CHOOSE(1,A1))` returned 1 or 5 and `=AVERAGE(IF(TRUE,A1),10)` returned 5.5 or 7.5 in both engines, although `=SUM(A1)` is 0 and `=AVERAGE(A1,10)` is 10. Both engines now give 0 and 10. `SUM` and `AVERAGE` read a one-cell reference selected by `IF`, `IFERROR`, `IFNA`, `IFS`, `SWITCH`, `CHOOSE` or `XLOOKUP`, and the cell `INDEX` returns from a range, as a reference, through the marker `COUNT`, `AND` and `OR` already used (Python `_as_reference_argument`, Rust `keeps_reference`). A value typed directly and selected the same way is still typed: `=SUM(IF(TRUE,TRUE))` is 1. `INDEX` counts only when its first argument is a range, so `=SUM(INDEX(A1:A2,1),2)` with `A1` holding TRUE is 2. The Rust `INDEX` also accepts a typed value or one cell as its first argument, and directly inside `SUM` or `AVERAGE` that result is read as on `main` (Rust `eval_sum_argument`): `=SUM(INDEX(TRUE,1))` is 1, `=SUM(INDEX("5",1))` is 5 and `=AVERAGE(INDEX(TRUE,1),10)` is 5.5. Python needed no change for this, because the Python `INDEX` returns `#VALUE!` unless its first argument is a range. The marker now also travels with a selected empty cell (Python `_with_reference`, Rust `retain_reference`), so `=AVERAGE(IF(TRUE,A1),10)` with `A1` empty is 10 instead of 5. That second step moves other functions as well. Each result that follows was run on `main` and on this branch with `A1` empty and now equals what the directly named cell gives; the list holds what was found and is not claimed to be complete. In both engines `=XOR(IF(TRUE,A1))` is `#VALUE!` instead of FALSE, `=RANK(1,IF(TRUE,A1))` and `=RANK.EQ(1,IF(TRUE,A1))` are `#N/A` instead of `#VALUE!`, `=HLOOKUP(1,IF(TRUE,A1),1)` is `#N/A` instead of `#VALUE!` and `=HLOOKUP(1,IF(TRUE,A1),2)` is `#REF!` instead of `#VALUE!`. In Rust only, where Python already gave the new result, `=AND(IF(TRUE,A1),TRUE)` is TRUE instead of FALSE and `=AND(IF(TRUE,A1))` and `=OR(IF(TRUE,A1))` are `#VALUE!` instead of FALSE. Also in Rust only, each of these was `#VALUE!` and is now the Python result: `=COUNTIF(IF(TRUE,A1),1)` and `=COUNTIFS(IF(TRUE,A1),1)` are 0, `=COUNTIF(IF(TRUE,A1),"")` and `=COUNTIFS(IF(TRUE,A1),"")` are 1, `=SUMIF(IF(TRUE,A1),1)` is 0, `=SUMIF(B1:B1,1,IF(TRUE,A1))` with `B1` holding 1 is 0 (the selected cell is the sum range), `=AVERAGEIF(IF(TRUE,A1),1)` and `=AVERAGEIF(B1:B1,1,IF(TRUE,A1))` are `#DIV/0!`, `=SUMIFS(IF(TRUE,A1),IF(TRUE,A1),"")`, `=MAXIFS(IF(TRUE,A1),IF(TRUE,A1),"")` and `=MINIFS(IF(TRUE,A1),IF(TRUE,A1),"")` are 0, and `=AVERAGEIFS(IF(TRUE,A1),IF(TRUE,A1),"")` is `#DIV/0!`. Sixty-two fixture cases were added (2,565 to 2,627): 23 for `SUM` and 22 for `AVERAGE` through `IF`, `IFERROR`, `IFNA`, `IFS`, `SWITCH`, `XLOOKUP` and `INDEX`, 10 through `CHOOSE`, and 7 for a selected empty cell in `AND`, `XOR`, `COUNTIF`, `RANK`, `RANK.EQ` and `HLOOKUP`. The catalog keeps 171 functions and 134 semantic specs and goes from 169 to 170 source records: `ms-and` is Microsoft's AND page, which the two `AND` cases quote. `SUM` gains a `selected_reference_profile` note on its function entry, the `AVERAGE` spec gains `selected_reference_profile`, and the `CHOOSE` `reference_profile` names the one-cell case. `docs/behavior-profiles.md` has a new section, "Selected references in SUM and AVERAGE". `catalog/capability-matrix.v0.json` and `catalog/compiler-coverage.v1.json` were regenerated because they record the catalog and fixture hashes, and the primitive catalog was regenerated with `tools/sync_primitive_catalog.py --write` because it copies the `AVERAGE` spec text. `schema_version`, `model_version` and `catalog_version` are unchanged.
- Why: a review found that the two engines agreed with each other and disagreed with their own rule. The reference marker existed and `COUNT` honored it (`=COUNT(IF(TRUE,A1))` was already 0), but the argument preparation for `SUM` and `AVERAGE` looked only at whether the argument was written as a cell. A second review on 2026-11-13 found that the first version of this change read every Rust `INDEX` result as a reference, which moved `=SUM(INDEX(TRUE,1))` from 1 to 0 in Rust only, and that one fixture pinned a value that a Microsoft sentence contradicts. The `INDEX` rule above and the removal of that fixture (`average-ifna-selected-empty-reference-profile`, which made 63 cases 62) answer it.
- Evidence: branch-local, not accepted on `main`. Before the change, at `bf2dd07`, Python and Rust agreed on the `SUM`, `AVERAGE` and `CHOOSE` formulas in the first lines of this entry and both gave the wrong values; after it both give the values stated. Measured on 2026-11-13: of the 62 new cases, 41 fail with the Python engine of `bf2dd07` and 44 fail with the Rust engine of `bf2dd07` (its `rust/src/lib.rs` put into this tree with a temporary test that was not committed); all 62 pass in both engines on this branch. The rest are typed-value, number and error controls that must not move. The same day every `INDEX` formula in this entry was run on the Rust engine of `bf2dd07`, on the first version of this change and on this branch: the forms over a typed value or one cell are back to their `bf2dd07` results, and the forms over a range stay at 2. A further 1,708 formulas put `INDEX` over typed values, one cell and ranges into `SUM` and `AVERAGE`: the `INDEX` rule changed 277 Rust results, each back to its `bf2dd07` value, and no Python result. A sweep of 604 formulas put a number, a logical value, numeric text, other text, an empty cell and two error values behind each selecting function and into `SUM` and `AVERAGE`, alone and beside a number, with expected values written from the rule: no difference between the engines, and 601 as expected. The other three are `=SUM(IFERROR(A1,99))` forms with `A1` empty, which stay 0 or 10 under the older `IFERROR` empty-text rule. The expected values of that sweep for `IFNA` over an empty cell follow the engines' older `IFNA` behavior and not Microsoft's sentence quoted under Boundaries. A wider set of 12,202 formulas put one selected empty cell into each argument of all 171 functions and into 36 operator forms. Against `bf2dd07` it showed 103 changed results in Python (`AVERAGE`, `XOR`, `RANK`, `RANK.EQ`, `HLOOKUP`) and 180 in Rust (the same five plus `AND`, `OR`, `COUNTIF`, `COUNTIFS`, `SUMIF`, `AVERAGEIF`), each now equal to the directly named cell, and 77 fewer differences between the engines with none added. That set selects one cell per formula, so it did not reach `SUMIFS`, `AVERAGEIFS`, `MINIFS` and `MAXIFS`, which need a selected cell in two arguments at once; those were run by hand as listed under Changed. A survey of 93,120 formulas put a logical value, numeric text and other text into each argument position of every function, once typed, once as a cell and once behind each selecting function. It found 27 functions that tell typed from referenced, four of them (`COUNTIF`, `COUNTIFS`, `SUMIF`, `AVERAGEIF`) in Rust only. Before the change only `SUM` and `AVERAGE` failed to honor a reference selected by `IF`, `IFERROR`, `IFNA`, `IFS`, `SWITCH`, `CHOOSE` or `XLOOKUP`; after it none fails. The sweep, the wider set and the survey gave the same Rust results after the `INDEX` rule as before it, apart from formulas that draw random numbers. Expected values come from Microsoft's sentences and arithmetic, never from an engine. The sentences relied on are quoted in the behavior profile and the catalog: for `SUM`, `=SUM("5", 15, TRUE)` = 21 and `=SUM(A5,A6, 2)` = 2 because "non-numeric values in references are not translated"; for `AVERAGE`, "If a range or cell reference argument contains text, logical values, or empty cells, those values are ignored; however, cells with the value zero are included."; for `CHOOSE`, "The CHOOSE function is evaluated first, returning the reference B1:B10."; for `AND`, "If an array or reference argument contains text or empty cells, those values are ignored." and "If the specified range contains no logical values, the AND function returns the #VALUE! error."
- Boundaries: nothing was observed in Excel. No Microsoft sentence says what `SUM` or `AVERAGE` does with a one-cell reference selected by `IF` or the other functions; treating it as a reference is a Workbook Forge profile, the rule the project already applied to `COUNT`, `AND` and `OR`. Microsoft's SUM function page itself does not carry the typed-against-referenced sentence; the page "Use the SUM function to sum numbers in a range" does, and it is the existing source record `ms-sum-coercion`. `IFERROR` still turns a selected empty cell into empty text, so `=AVERAGE(IFERROR(A1,0),10)` with `A1` empty is `#VALUE!`. `IFNA` does not: Microsoft's IFNA page says "If value or value_if_na is an empty cell, IFNA treats it as an empty string value ("").", but both engines keep the empty cell as an empty reference, so `=ISBLANK(IFNA(A1,1))` is TRUE while `=ISBLANK(IFERROR(A1,1))` is FALSE. That is older than this entry and was not changed. One result that rests on it did move here: `=AVERAGE(IFNA(A1,0),10)` with `A1` empty was 5 and is now 10 in both engines. Neither value follows from Microsoft's sentence, under which it would be `#VALUE!` as for `IFERROR`, so no fixture pins it. `COUNT`, `AND`, `OR`, `XOR` and the range statistics still read every `INDEX` result as a reference in Rust, including `INDEX` over a typed value, as they did before this entry: `=COUNT(INDEX(TRUE,1))` is 0 in Rust at `bf2dd07` and on this branch while `=COUNT(TRUE)` is 1, and `=AND(INDEX("x",1),TRUE)` is TRUE in Rust while `=AND("x",TRUE)` is `#VALUE!`. Python gives 0 and `#VALUE!` for the two `INDEX` forms, because its `INDEX` returns `#VALUE!` there. One Rust case is not back to its `bf2dd07` result: an `INDEX` over a typed value or one cell that sits behind `IF` or another selecting function. The selecting function marks every `INDEX` result as a reference and `SUM` and `AVERAGE` now honor the mark, so in Rust `=SUM(IF(TRUE,INDEX(TRUE,1)))` is 0 (it was 1), `=AVERAGE(IF(TRUE,INDEX(TRUE,1)),10)` is 10 (it was 5.5) and `=SUM(IF(TRUE,INDEX(A1,1)),2)` with `A1` holding the text `bad` is 2 (it was `#VALUE!`). Python returns `#VALUE!` for all three before and after, so the last one is a new difference between the engines. In a set of 576 such formulas, 428 Rust results differ from `bf2dd07` and 110 of those are new differences from Python. A second review on 2026-11-13 found the same mark reaching the functions that read a selected empty cell: with `A1` empty and the Rust `INDEX(A1,1)` behind `IF`, `COUNTIF`, `SUMIF`, `SUMIFS`, `AVERAGEIF`, `RANK`, `RANK.EQ` and `HLOOKUP` now return a result in Rust where both engines returned `#VALUE!`. In its set of 440,660 formulas built around `INDEX` it counted 5,259 new differences between the engines of this kind (`SUM` 2,263, `AVERAGE` 2,068, `COUNTIF` 232, and 116 each for the other six), all with `INDEX` over a typed value, one cell or a selected cell, and none with `INDEX` over a range. Most lost an agreement on `#VALUE!`; a few lost an agreement on a number, for example `=AVERAGE(IFERROR(INDEX(A1,1),0),10)` with `A1` holding FALSE, 5 in both engines before and now 10 in Rust. It also found three formulas of a second kind: `XLOOKUP` with a one-cell lookup array and a one-cell return array inside `SUM` or `AVERAGE`, which Python refuses and Rust now reads as a reference (`=SUM(XLOOKUP(1,C1,A1))` with `C1` holding 1 and `A1` holding `bad` is 0 in Rust and `#VALUE!` in Python; both were `#VALUE!`). Its other set of 1,048,572 formulas showed 876 fewer differences between the engines than `bf2dd07` and those three new ones. `docs/behavior-profiles.md` lists the examples. The source compiler runtimes for profiles 3 to 6 read a selected cell as a value, so a compiled `SUM(IF(TRUE,A1))` still counts a logical value; they are versioned and were not changed.
- Next/remaining: an Excel observation, with the `IFERROR` and `IFNA` cases first: `=SUM(IFERROR(A1,0))`, `=AVERAGE(IFERROR(A1,0),10)`, `=SUM(IFNA(A1,0))` and `=AVERAGE(IFNA(A1,0),10)` with a logical value, text and an empty cell in `A1`. It is a judgement that has not been verified, not a fact, that these two functions may hand back a value and not a reference in Excel, in which case `SUM` and `AVERAGE` would count a logical value there. After those, `=SUM(IF(TRUE,A1))`, `=AVERAGE(IF(TRUE,A1),10)` and the `CHOOSE` forms with the same three contents. A decision on the Rust `INDEX` over a typed value or one cell behind a selecting function: leave it as recorded under Boundaries, carry a second mark that tells it from a cell, or stop marking it, which would also change what `COUNT`, `AND` and `OR` read for those forms. The second review's suggestion is to settle it at the root in its own change: either the Rust `INDEX` refuses a first argument that is not a range, as the Python one does, or `INDEX` sets the mark itself from its first argument. `MIN` and `MAX` ignore values typed directly (`=MIN(TRUE,5)` and `=MAX("7",5)` are 5), where Microsoft's MIN page says such values are counted; that is older and separate. A cell returned by `INDEX` is refused as an `HLOOKUP` table in both engines (`=HLOOKUP(1,INDEX(A1:A2,1),1)` is `#VALUE!`) and as a criteria range in Rust only (`=COUNTIF(INDEX(A1:A2,1),1)` is `#VALUE!` in Rust and 1 in Python). The surveys also met older differences between the engines that this entry does not touch: Python accepts a typed value as a criteria range (`=COUNTIF(1,1)` is 1 in Python and `#VALUE!` in Rust), and Python refuses one cell as a lookup array where Rust accepts it (`=MATCH(1,A1,0)`, `=XMATCH(1,A1)`, `=XLOOKUP(1,A1,A2)` and `=VLOOKUP(1,A1,1,FALSE)` are `#VALUE!` in Python and a result in Rust). Whether the source compiler runtimes should follow the rule needs a decision, because their profiles are versioned.

### 2026-11-12 — perplexity-computer — function batch 1 joined with the Formula Lab changes on `main`
- Changed: `main` was merged into `builder/function-batch-1` after the five Formula Lab pull requests (#128, #129, #130, #132, #133) were merged. Git merged every file without a conflict. Two things had to follow by hand: `web/univer-spike/src/function-notes.ts` gains a note for each of the 48 batch functions (123 to 171 notes), because the Formula Lab's function reference and its `check:functions` step require one note per catalog function, and `catalog/capability-matrix.v0.json` was regenerated with `python tools/capability_matrix.py --write`. No evaluator, fixture or catalog entry changed in this step; `schema_version` and `model_version` are unchanged.
- Why: each side passed its checks alone, but the Formula Lab lists every function the catalog says Forge calculates, so the batch could not land on the new `main` without its notes.
- Evidence: branch-local at the time of writing. The resulting tree is identical to the preview branch `builder/integration-preview` at `e227835`, on which `npm run test:e2e` passed 51 tests, `npm run test:unit` passed 30, and `typecheck` and `check:functions` passed. The full `tools/gate.sh` result for this commit is recorded in pull request #131.
- Boundaries: nothing was observed in Excel. The open decisions listed in the batch entries below (`POWER(0,0)` and `^`, the search method for `IRR`, `XIRR` and `RATE`) are unchanged by this step. The touch and phone work merged in #133 has not been tried on a phone.
- Next/remaining: an Excel observation for the profiles named in the batch entries; the phone check list in `web/univer-spike/FLOWS.md`.

### 2026-11-12 — perplexity-computer — function batch 1 review fixes
- Changed: an independent read-only review of function batch 1 (branch `builder/function-batch-1` at `fed40c0`) found one engine disagreement and several labelling and disclosure gaps; this entry fixes them. Rust `RANK` and `RANK.EQ` returned `#VALUE!` where Python returned the error when ref was an error value that is not a reference, such as `=RANK(1,NA())` or `=RANK(1,#N/A)`; Rust now returns the error value before the `#VALUE!` for a directly typed value, as `HLOOKUP` already did for its table. Twenty-four fixture cases were added (2,541 to 2,565): six each for `RANK.EQ` and `RANK` on an error value as ref and its order against the other arguments, a computed array as ref for each, five for `FLOOR.MATH` with mode 0 and a positive mode, three for `CEILING.MATH` (mode 0 and a number above the printed range), `POWER(0,0)` on its own, and an error value typed directly in `NPV`. All but `rank-eq-computed-array-ref` are labelled as Workbook Forge profiles. Eight existing cases changed their notes, and four of those also gained source references, with formulas, cells and expected values untouched: `stdev-s-example-full-precision` (the note's square root was wrong; it is 27.46391571984349552), `stdev-s-microsoft-example` (the layout against the printed table), `concatenate-result-at-text-limit`, `xnpv-same-day-is-not-discounted` and the two directly typed `NPV` cases (relabelled as profiles that depart from a Microsoft sentence), and the two `POWER` zero cases (third-party reports named).
- Why: both engines must agree, and a case that departs from a sentence on Microsoft's page must say so instead of reading as arithmetic or as a silent page.
- Evidence: branch-local, not accepted on `main`. The disagreement was confirmed by running both engines before the change and is gone after it. A sweep of 3,456 formulas put error values (`NA()`, `#N/A`, `#DIV/0!`, `1/0`, error cells and ranges, errors selected by `IF`, `IFERROR` and `CHOOSE`), text, logical values, empty arguments, ranges and arrays into every argument position of the 45 batch functions that take arguments, singly and in pairs, and compared Python with native Rust: 22 differences before the change, all `RANK` and `RANK.EQ`, none after. Expected values for the new cases come from the stated profile rule and arithmetic (for example -5.5/2 = -2.75), not from either engine. The semantic specs now quote the sentences they depart from: `FLOOR.MATH` (`documentation_conflict`: the remark "By using 0 or a negative number as the Mode argument, you can change the direction of the rounding for negative numbers." against the example's "using a non-zero Mode, which reverses rounding direction"), `CEILING.MATH` (`number_range_profile`), `RANK` (`ref_profile`), `XNPV` (`same_day_profile`), `NPV` (`value_profile`), `IRR` (`sign_profile`) and `CHOOSE` (`reference_profile`: Microsoft's Example 2, `=SUM(A2:CHOOSE(2,A3,A4,A5))` = 80, is refused and has no fixture). `POWER` (`domain_profile`) says it follows the `^` operator that `main` already had, and records three third-party reports that Excel returns `#NUM!` for `POWER(0,0)` and `#DIV/0!` for `POWER(0,-1)` as source records (169 source records, from 166). `docs/behavior-profiles.md` carries the same statements and `python/tests/test_catalog.py` pins the new spec text.
- Boundaries: nothing was observed in Excel. `POWER` and `^` were not changed; whether to follow the third-party reports is an open decision. The same sweep with an unsupported `XLOOKUP` match mode as one argument found a second, older disagreement that this entry does not fix: where another argument is a range or an error value, Python returns that argument's `#VALUE!` or error while Rust refuses the formula as `unsupported_formula`. It affects the 13 batch functions that read all their scalar arguments before checking them (`POWER`, `LOG`, `CEILING`, `FLOOR`, `CEILING.MATH`, `FLOOR.MATH`, `MROUND`, `EXACT`, `REPT`, `REPLACE`, `CONCATENATE`, `SUMPRODUCT`, `RATE`) and it shows in the same form in functions this branch did not change (`IFERROR`, `ISERROR`, `ROUND`, `MOD`, `LEFT` and `GCD`, run on this branch), because the Python evaluator carries a refusal as an ordinary error value until it reaches the top of the formula. Python and Rust also give different diagnostic codes for a function as a range endpoint (`parse_error` against `unsupported_formula`); that parser path predates the batch.
- Next/remaining: decide `POWER(0,0)` and `POWER(0,-1)` together with `^` after an Excel observation; give the Python evaluator a refusal that other arguments cannot mask; Excel observations for the profiles named above.

### 2026-11-12 — perplexity-computer — function batch 1: 48 everyday functions in both evaluators
- Changed: 48 functions were added to the Python and Rust evaluators, each written by hand in each language, with 850 shared fixture cases, a catalog entry, a semantic spec and a Microsoft source record apiece. Scalar math and logical constants: SQRT, POWER, EXP, LN, LOG, LOG10, PI, SIGN, CEILING, FLOOR, CEILING.MATH, FLOOR.MATH, MROUND, TRUE, FALSE, XOR (200 cases). Range statistics: PRODUCT, SUMSQ, SUMPRODUCT, MEDIAN, LARGE, SMALL, RANK.EQ, RANK, STDEV.S, STDEV.P, VAR.S, VAR.P, AVERAGEA, MODE.SNGL (219 cases). Text, selection and dimensions: CONCATENATE, EXACT, PROPER, REPT, REPLACE, VALUE, CHAR, CODE, CHOOSE, HLOOKUP, ROWS, COLUMNS (257 cases). Cash-flow finance: NPV, IRR, XNPV, XIRR, RATE, MIRR (174 cases). The Rust code for the batch is in the new module `rust/src/worksheet_functions.rs`. The Rust parser now accepts `TRUE()` and `FALSE()` as function calls, as the Python parser already did. `docs/behavior-profiles.md` gained four family sections.
- Why: closer parity with Excel for everyday workbooks; the cash-flow functions are the ones tax and deal models lean on.
- Evidence: the catalog went from 123 to 171 implemented functions (350 of the 521 inventoried remain catalog-only), from 86 to 134 semantic specs, from 116 to 166 source records and from 1,691 to 2,541 fixture cases. Expected values come from the examples on each function's Microsoft support page, exact rational arithmetic, 60-digit decimal evaluation, and closed forms; none was taken from either engine. Roots for IRR, XIRR and RATE fixtures were found separately by bisection in 60-digit decimal arithmetic and are compared after rounding to the documented accuracy, with a check that each root is farther from a rounding boundary than that accuracy. A 4,000-formula random comparison of the six cash-flow functions gave identical Python and Rust reports; that is agreement between the engines, not an Excel check. The same exercise showed RATE settling on -100 percent, where the annuity equation can hold although it is not a rate, so RATE returns `#NUM!` there and two fixtures with closed forms pin the rule.
- Boundaries: no behaviour of these functions was checked in Excel, and every one stays at evidence grade `dual_engine`. Microsoft documents the accuracy and number of tries of IRR, XIRR and RATE but not their technique; Newton's method from the guess is a Workbook Forge profile, so Excel can return a different rate, or a rate where Workbook Forge returns `#NUM!`, when a series has several rates or the search does not settle. Error values inside references propagate although several Microsoft pages say they are ignored. Microsoft's XIRR example prints 0.373362535 where its equation solves to 0.3733625335; the fixture compares at seven places. Array constants are not parsed, so Microsoft's `{...}` examples are not covered. CHAR 128 to 255, non-ASCII CODE, regional number and date text in VALUE, a fractional k in LARGE and SMALL, an array index in CHOOSE, and references of more than 100,000 cells in ROWS and COLUMNS are refused. XNPV, XIRR, RATE and MIRR use the platform power, exponential and logarithm functions, which can differ in the last digit between Python, native Rust and WebAssembly. `POWER(0,0)` is 1 and `POWER(0,-1)` is `#NUM!`, as the `^` operator already was. The source compiler's function table was not extended, and `docs/specs/proposed/` was not touched. No `schema_version`, `model_version` or `catalog_version` changed and no dependency was added.
- Other edits: `tools/corpus/capabilities.py` no longer says `hb_google_sheets_like.xlsx` reports `unsupported_formula` for CONCATENATE, and `docs/corpus-report.md` and `docs/capabilities-xlsx.md` were regenerated: that workbook and `op_text_cells.xlsx` now calculate. The LOG10 case in `python/tests/test_python_engine.py`, which used LOG10 as an example of an unknown function whose name looks like a cell reference, now uses a made-up name and a second test covers LOG10 itself. Pinned counts were updated in `python/tests/test_capability_matrix.py`, `README.md`, `CONTEXT.md` and the documents that carry them; the generated catalogs were rewritten by their own tools.
- Next/remaining: Excel observations for the profiles above, first the iterative finance functions on series with more than one rate; ROW, COLUMN, OFFSET and INDIRECT, which need worksheet context; array constants.

### 2026-11-09 — claude-code/Claude Fable 5.1 — decision G-A recorded: Base B, the amended toolkit binding shape, both version fields to 2
- Changed: spec 09 section 3 carries the statement James adopted on 2026-11-09 and the measured basis for it; section 6's alignment is applied (spec 05 reframed to the owner model with `calculation-report.v2`; spec 06 amended to the toolkit binding shape with `kind` optional and `required: false` on migrated bindings, its non-goal against the toolkit schema retired); spec 14's four G-A questions are marked answered; the proposed README and `CONTEXT.md` drop G-A from the open gates, leaving G-B, G-C and G-D. The decision memo, its two-pass refutation and the three measurement scripts with their recorded output are kept under `docs/history/g-a-decision-2026-11-08/`.
- Why: spec 09 could only estimate each base's cost from the import map. Step 0's `Conversion` records measured what each shape holds that the other refuses, on every converting corpus workbook: 204,679 canonical-only field paths, all derived, against 298 toolkit-only paths of authored content or import guards in 14 of 80 workbooks; 17 of the 48 conversion diagnostics come from the defined-name table living beside the toolkit document rather than in it. Neither of spec 09's two reversal conditions fired, so the lean became a recommendation and James adopted it.
- Evidence: the memo's first draft was refuted independently (4 refuted, 15 weakened, 5 citation errors; the measurement scripts reran byte-identical) and corrected; a second pass confirmed the 24 corrections and added four points, all applied; the recommendation held through both passes. The measurement reproduces against a checkout of PR #119 with the commands at the end of the memo. Checks on this branch: ruff clean over python, tools, examples and the history bundle's scripts; `pytest -q` 4065 passed with 150 skipped in a fresh worktree without the native bridge binary, then the eleven bridge-dependent test files rerun with the bridge present: 725 passed, 0 skipped; whitespace clean; the committed measurement script reran byte-identical to its recorded output. No Rust file changed, so `cargo test` was not rerun; the gate passed on #119's head 8277a99, which this branch extends with documentation only.
- Boundaries: documentation only; no code, schema or version changed, and `model-versioning.md` and `model-changelog.md` take the v2 entry at spec 09 step 6. Specs 05 and 06 keep their `base` lines because only the G-A alignment was edited, not their other claims. No Excel behaviour claimed.
- Next/remaining: spec 09 step 1 (the session over the owner model, with section 10's nine requirements) and step 2 (typed bindings under the amended shape, where the untyped-binding rule moves into `to_toolkit`); spec 10's inventory definition; spec 12's binding record reads `kind` as optional when it is next edited.

### 2026-11-07 — claude-code/Claude Fable 5.1 — spec 09 step 0: shape conversion edges and the in-memory preservation envelope
- Changed: `to_toolkit` and `to_canonical` in both languages (`python/workbook_forge/convert.py`, `rust/src/convert.rs`) convert between the canonical and toolkit workbook shapes and return a `Conversion` naming every field path dropped and added, in the canonical hydrator's path grammar; a refusal by the target shape's reader passes through as `ConversionError` with that reader's code. `import_xlsx` in both languages assembles a `PreservationEnvelope` (`envelope.py`, `envelope.rs`) from what it already held, with a path-free `describe()` projection. The Rust importer keeps the compatibility version as an integer, the sheet-entry order and the fingerprint of the bytes it decoded; the Python package reader reads the file once and fingerprints those bytes. One hand-authored fixture, `fixtures/shape-conversion-cases.v1.json`, pins the drop and add lists for both engines and states every rule the cases rely on.
- Why: spec 09 section 5 row 0 names these edges as the first, decision-free step of the convergence; they become the step 6 migrator. Spec 10 Design 1 names the envelope the importers held implicitly. Nothing here waits on decision G-A: binding typing is carried only when the caller supplies a kind, and the envelope's `inventory` is omitted because its definition follows G-A.
- Evidence: both importers accept 82 of the 90 corpus `.xlsx`; both conversions refuse the same two (`hb_data_table_formula.xlsx`, `hb_shared_formulas.xlsx`, an empty shared-formula follower the canonical reader refuses, as canonical intake refuses those files); the other 80 convert, hydrate, validate against the v1 schema and round-trip with exactly the listed drops and additions in both languages; converted imports agree with canonical intake cell for cell on the 73 workbooks both importers accept; the Python and Rust envelopes agree on identity, part fingerprints, merged ranges, date system, compatibility version, text cells and insertion bound for all 82. Adversarial review in two stages per `docs/review-protocol.md`: 25 expectations written from the specs before any code, two of which corrected the fixture (`model_version` is listed as added; no provenance is invented without an envelope); stage 2 reproduced 11 findings, five fixed on the branch (post-import edits no longer stamped `imported`; a refused formula leaves a diagnostic, not a silent empty list; the Python fingerprint covers the decoded bytes; deep immutability; no handle in `repr` or `Debug`), two recorded as pre-existing engine divergences (duplicate sheet-name folding, canonical float text), four notes.
- Boundaries: binding `kind` and `required` wait on G-A; `inventory` omitted; `baseline.document`, `tables`, `guards` and `text.layouts` are not asserted equal across languages (spec 10's lane); a formula gains the canonical leading `=` and `#N/A!` is spelled `#N/A`, both unlisted representation changes; no `schema_version` or `model_version` change; `metadata.source` is an optional key of the open `metadata` object; no Excel behaviour claimed. The conversion also exposed two analyzer divergences on the corpus (`hb_long_formula.xlsx`, `hb_many_sheets.xlsx`), recorded for the parity lane with the two above.
- Repository gate: `bash tools/gate.sh` passed on `8277a99` with 4220 Python tests (no skips), 260 Rust tests and one ignored benchmark, ruff clean, wasm build and Node tests, whitespace clean.
- Next/remaining: the G-A memo from the per-fixture conversion records; spec 10's own pull request for the guard entry point and invalidation rules; step 1 (session over the owner model) after G-A.

### 2026-10-25 — codex/Codex — Formula Lab test-server ownership
- Changed: both the shell launcher and direct Playwright runs now use Playwright's server lifecycle and refuse an occupied port. The shell no longer starts a second server, probes an unrelated listener, or writes a shared temporary log. `SPIKE_PORT` and `SPIKE_SKIP_BUILD` remain supported; the internal `SPIKE_EXTERNAL_SERVER` bypass is removed. Listing tests no longer builds or starts a server.
- Why: reproduced a passing browser test against an existing server even though the launcher's own server failed to bind. A reachable URL alone did not establish that the intended build was under test.
- Evidence: three new regressions failed before the correction; all six launcher checks pass afterward via `node --test web/univer-spike/scripts/e2e-launcher.test.mjs`. They use real HTTP listeners and Playwright to cover occupied ports in both launch paths, invalid ports, discovery, and server cleanup after successful and failed tests. The existing browser suite passes all 12 tests on a nondefault port, the stock-calculator control passes separately on default port 4179, and TypeScript checking passes. Independent scoped review found no actionable issue.
- Boundaries: Vite rebuilt the browser bundle using the existing WASM package. The browser tests verify Forge worker calculation, imported-cell edits, native macOS undo, adapter redo, and export/reimport in tested scenarios; they do not establish Microsoft Excel Desktop compatibility. No product calculation behavior or schema changed.
- Repository gate: `bash tools/gate.sh` passed with 3,491 Python tests and 148 Rust tests (one pre-existing release benchmark ignored), native bridge rebuild, compilation, lint, formatting, catalog and whitespace checks.
- Next/remaining: retain the separate Excel observation gate and existing imported absent-cell/spill limitations; run the launcher regressions alongside browser acceptance when changing test infrastructure.

### 2026-10-24 — codex — blank-workbook Formula Lab and XLOOKUP argument handling
- Changed: added a blank-workbook constructor and authored-cell editing to the Rust/WASM browser session, then exposed `newWorkbook` through the typed worker client. The Univer demo can create a sheet, enter formulas through the formula bar and grid, calculate in the Forge worker, export an `.xlsx`, and reopen the bytes. The browser page states its privacy boundary and supported formula slice. Rust and Python preserve XLOOKUP's six positional arguments, treat an omitted lookup value as blank, honor an optional `if_not_found`, and apply defaults when optional middle arguments are omitted. Python and Rust normalize `_xlfn.XLOOKUP`/`_xlfn.XMATCH` at the OOXML boundary and write the markers back for Excel. The adapter now splits `Sheet!A1` keys at the final delimiter, restores projected values with their original scalar type, and validates a replacement import before disposing the current Univer workbook. A reproducible edge fixture covers `Sales!2026` and a Boolean cell.
- Why: prove the first local browser authoring and round-trip path without server-side workbook computation, while making the XLOOKUP demo honest about its exact argument contract.
- Evidence: `bash tools/gate.sh` passed with 3,477 Python tests; Rust tests passed (121 unit, 5 browser-contract, 14 decimal-rounding, 6 limit-boundary and 2 number-format; 1 release benchmark ignored), as did Rust/native checks and Clippy, formatting, catalog verification and whitespace checks. The browser acceptance suite passed all 12 Playwright cases, including XLOOKUP positional omissions, blank lookup, export/reopen, malformed-file recovery, `!` sheet-name handling, Boolean restoration and a no-request-body network check. Vite build, WASM build, TypeScript typecheck, 3 worker-client tests and the permissive-license audit passed. No new Excel Desktop observation was made.
- Boundaries: XLOOKUP supports blank/scalar lookup values, one-dimensional row/column ranges, exact match, forward/reverse linear search and scalar `if_not_found`. Approximate/wildcard/binary modes, multi-cell returns and worksheet spill projection remain unsupported. Imported workbook edits still reject previously absent cells. A local MCP companion, in-page host bridge and host-to-tab round trip are not implemented or verified; the static-hosted browser demo is not evidence that Railway has been deployed or privacy-audited.
- Next/remaining: retain the browser demo as a prototype, then separately prove imported-workbook editing and array projection. Verify one real MCP host integration before claiming an agent can access the browser session; preserve Excel compatibility claims as unverified until observed in Excel.

### 2026-10-23 — codex — byte-based XLSX and browser/WASM boundary
- Changed: Rust XLSX import and export now accept and return caller-owned bytes. Path imports retain their original-path overwrite guard; byte imports retain no path. A target-gated `wasm-bindgen` facade exposes workbook snapshot JSON, bounded revision-checked existing-cell edits, calculation JSON and XLSX export bytes. Added a real headless Chrome test for open/edit/recalculate/export/reopen, plus native byte round-trip and package-preservation tests. Updated the API inventory, current project context and Rust license evidence for 33 newly locked crates.
- Why: establish local browser execution on the existing Rust workbook session before building the canvas or a host-specific MCP bridge; keep file selection and destination control with the browser caller.
- Evidence: `bash tools/gate.sh` passed with 3,142 Python tests, Rust tests (113 unit, 14 decimal-rounding, 6 limit-boundary and 2 number-format tests), Rust/native checks, toolkit verification and whitespace checks. The WASM target check and headless Chrome browser test passed separately. No browser UI, blank-workbook WASM constructor or MCP server was added. Existing imported-cell edits still reject cells absent from the source model. Excel Desktop behavior was not retested.
- Next/remaining: build the browser canvas on this byte boundary, settle blank-workbook authoring and imported absent-cell insertion behavior, then verify the local MCP companion separately. Keep privacy claims scoped to the code actually served and inspect the future app's network behavior.

### 2026-10-22 — hark — evidence grades become first-class
- Changed: every `catalog/formulas.json` function carries `evidence_grade` (`profile`, `dual_engine`, `expected_value`, `excel_observed`) and `profile_class` (`semantic`, `cosmetic`, `unclassified`, default `unclassified`); `excel_observed` requires an `excel_observation` (receipt and workbook paths and sha256, Excel version, `event_time`), and `excel_compatible: true` is refused on any other grade. The schema, `workbook_forge.evidence` with the Python catalog loader, and `rust/src/evidence.rs` enforce this independently. `tools/excel_oracle.py` adds an `excel_observation` block to `observed` receipts and `--check-receipt` reports `current`, `stale`, `missing` or `not_an_observation`. `export_canonical(..., strict_evidence=True)` refuses cells that call semantic, unclassified or uncatalogued functions without a current Excel observation (`EvidenceGateRefused`, `evidence_insufficient`); the default export is unchanged.
- Why: two engines agreeing is not evidence against Excel, and the four grades were collapsed into one support status.
- Evidence: all 115 functions are graded `dual_engine` and `unclassified`; none is `excel_observed` because no function-family receipt is committed. The catalog metadata contract is recorded as `0.23.0`; `schema_version` and `model_version` remain unchanged. No Excel run.
- Review follow-up (2026-10-23 — Codex): freshness checks now validate the receipt status, saved-workbook hash, workbook path, Excel version and event time against the catalog claim; repeated checks are cached only for one strict-export pass. Added regression cases for forged or malformed receipts and repeated formulas. Full-gate evidence is recorded on PR #13.
- Next/remaining: classify functions cosmetic or semantic, commit the first function-family receipts, then make strict export the default. Operators are not graded, and Rust export has no strict gate yet.

### 2026-10-14 — grok — scalar Excel observation, then one shared script frame
- Changed: the file-open Excel harnesses share one AppleScript frame, and roundtrip automation failures go through one classifier that keeps the previous reason order. The unsaved live-scenario script turns alerts off before it creates a workbook and restores them on the success path and the error path, without closing a workbook from the error path. Excel 16.113.4 observed the canonical operating scenario (unit price edited to 25): revenue 9250, profit 3290, break-even 58.8235294117647. The working copy omitted `Forecast!J2` (`=1+`). `save targetBook` wrote the open file after full rebuild. A changed cache counts only when the calc chain names the cell.
- Why: `save workbook as` returns -50 after a full rebuild on this Excel, and `<f>1+</f>` never opens while alerts are off. The two script builders had copied the path handler, so the next save or path fix could land in only one of them.
- Evidence: two `--excel` receipts agreed, status `observed`, mismatches empty, `spec2_passed` false, array spill blocked. `bash tools/gate.sh` on the parent of that work exited 0 with 3108 Python tests and no unexpected skip. The receipt stays out of git because the saved package contains a machine-local path. Spec 2 was not marked passed.
- Next/remaining: spill placement, then the volatile, iteration, scalar-array, and Excel-quirk classes. The joined headless path waits on Spec 2.

### 2026-10-14 — cursor — calculation report, path redaction, and intake views
- Changed: both engines emit `schemas/calculation-report.v1.schema.json` for a calculated canonical workbook. Python intake prints a summary, Markdown scan, cell map, or the pair. Canonical JSON, those views, and the report omit filesystem paths and identify input bytes with a sha256 fingerprint. Intake provenance uses OOXML part names. Duplicate JSON keys and documents nested past 128 containers are refused. `workbook-forge calculate` prints the report. `ruff` is pinned to 0.16.9.
- Why: the compiler spec already required the report and the privacy rule, and the dev lock could not be installed with hashes because `typing-extensions` was missing.
- Evidence: local pytest, ruff, cargo test, rustfmt, and clippy, recorded in the pull request. No Excel Desktop observation was run. `model_version` stayed 1.
- Next/remaining: the scalar Excel receipt, the rest of Spec 2, and the joined headless workflow. Rust still does not print the Markdown scan or cell map.

### 2026-10-01T19:56:55-04:00 — codex/Codex — compiler stages and privacy-safe evidence
- Changed: specified the shared model as compiler IR for Excel intake, structured calculations, Python/Rust runtimes, agent/application operations, and OOXML output. Clarified code-to-code reuse, paired Markdown/cell-map review, feature-evidence levels, application use, formula hypotheses, research questions, and stage boundaries. Added the default rule that resolved local paths stay out of serialized models and agent-facing reports; updated the product order so the full Excel gate precedes the joined headless path.
- Why: make the compiler stages useful and testable without overstating Excel support, creating pairwise translators, or leaking machine-local paths into shared artifacts.
- Evidence: documentation-only update to the product spec, red-flag Spec 1, vision links, project vocabulary, README, and this history. The committed canonical receipt is preflight-only and explicitly leaves spill placement, volatile, iteration, array, and quirk coverage unobserved or blocked. No runtime, code or schema change was made.
- Next/remaining: implement path redaction/fingerprinting in intake and summaries; complete the shared calculation report; record the scalar Excel observation; close full Spec 2 before integrating the paired report and proven path behind the headless interface.

### 2026-10-01T20:10:08-04:00 — codex/Codex — compare adjacent spreadsheet layers
- Changed: added a capability-layer comparison of OpenPyXL, HyperFormula and Workbook Forge to the compiler spec, with official documentation links, a current-version note and a license boundary for implementation references.
- Why: explain the compiler's intended role without presenting it as a replacement for a workbook file library or a headless JavaScript calculation engine, and preserve the call's “examples, not a tool bundle” direction.
- Evidence: OpenPyXL's official docs describe OOXML workbook reading/writing and distinguish formula text from the last stored value; HyperFormula's docs describe a headless formula engine, an external XLSX parser for import, an MCP integration marked unavailable, and GPLv3/commercial licensing. No dependency or source code was added.
- Next/remaining: refresh the linked capability and license notes before any dependency decision; the compiler, privacy, and Excel acceptance gaps recorded above still stand.

### 2026-09-30 — claude-code — repository cleanup and ten defect fixes
- Cleanup: superseded briefs, notes and Jev receipts moved to `docs/history/`; the findings schema sits beside the review tools; an orphaned rename table and `setup.cfg` are gone; test scratch files go under `tmp_path`; README example output is ignored.
- Gate: `tools/gate.sh` runs the suite once and runs ruff with an explicit rule set; `.autoresearch/config.json` calls the gate instead of a second pinned command. A policy test now fails on home-directory paths and personal addresses in tracked files.
- Guides: README names the gate and the observed 12 of 12 round trip; toolkit-delivery labels its counts as a checkpoint; product-specifications uses "product spec N" so "Spec N" means only the red-flag specs; CONTEXT's dated entries live here.
- `COUNT` no longer returns an error found in its range and `COUNTA` counts error cells; the values come from Microsoft's COUNT and COUNTA examples. `SUM`, `AVERAGE`, `MIN` and `MAX` still propagate.
- Criteria functions skip error cells unless the criterion is `<>` or names that error (`"#N/A"`, `NA()`); a matched error in the summed range still propagates. The Rust matcher now types its operand and compares within one type, as Python did. Both rules are in `docs/behavior-profiles.md` as profiles not checked in Excel; the numeric-text case (`COUNTIF(A7,2)` over text `2` is 0) is the one most likely to differ from Excel.
- Rust text functions (`LEN`, `LEFT`, `RIGHT`, `MID`, `FIND`, `SEARCH`, `UPPER`, `LOWER`, `CONCAT`, `&`) propagate error values instead of rendering them as text. `+`, `-`, `*` and `/` return `#NUM!` when the result is not finite, in both engines, and text that spells `inf` or `nan` is `#VALUE!`. `EDATE` and `EOMONTH` refuse results before serial 0. Toolkit expression depth counts the root as level 1 in Rust as in Python. A poisoned session lock is recovered instead of turning every later call into a panic.
- Both readers and both writers decode and encode OOXML `_xHHHH_` text escapes. The toolkit workbook form refuses a missing `schema_version`; canonical writers refuse an unsupported version before producing a file; a scalar formula over a blank reference has result 0 in both engines.
- Evidence: gate passes at each merge; the final tree runs 3,080 or more Python tests and 118 Rust tests; the fixture corpus holds 1,490 cases. Fixture values come from Microsoft's examples where one exists, otherwise from the stated rule, marked `-profile` and not checked in Excel.
- Next: the Excel session that settles the new profiles and produces the canonical receipt; the remaining 23 findings; the twelve decision briefs.

### 2026-09-29 — claude-code — every local branch brought into one
- One branch now holds the work of every agent: the review fixes, pull request 5 with Grok's two later commits, the Jev critic, the product specification, and Codex's spine documents.
- Codex's documents described a shape of the model that `main` did not adopt. They now describe version 1 as built, and `docs/specs/red-flags.md` has a table of which requirements the code meets.
- Intake from `impl/v1-intake` is ported to the canonical model. It reuses the existing package reader and adds no address parser of its own.
- Not carried over, because each needs a decision or a change in both engines: typed binding constraints, the calculation session with revisions, refusal of duplicate JSON keys.
- Intake returns nothing the canonical reader would refuse, and lists by name everything in the file that version 1 does not carry in `metadata.intake.not_carried`. The table at the top of `docs/specs/red-flags.md` says which requirements are met.
- The Jev critic reads its key from `TYPESAFE_API_KEY`, a `.env` file, or the command in `TYPESAFE_KEY_COMMAND`. It names no secret store and no directory. `tools/with-typesafe-key.sh` asks the critic for the key, so the two follow one rule.
### 2026-09-29 — claude-code — adversarial review, gate and first fixes
- `main` failed its own checks: `cargo clippy -D warnings` rejected `rust/src/model.rs`. Fixed. Nothing had been running the checks.
- Added the gate, the review protocol and its tools. Seven reviewers, each given one lens and no history, reported 56 findings. Eleven were planted defects. Of the other 45, independent refuters knocked down four and the rest were reproduced on unchanged code.
- Twelve small deliberate faults in limit checks were applied one at a time. Nine left every test passing. Tests now catch eight; the ninth is a redundant check.
- Fixed in the Python canonical model: a diagnostic filed against the wrong cell, and formula references past XFD1048576 treated as ordinary references.
- The rounding functions round the stored value exactly, except that a number within two binary64 values of a boundary is taken as lying on it. A two-decimal amount is no longer moved by a cent. The rule is in `docs/behavior-profiles.md` and has not been checked in Excel.
- **Boundary allowance:** the two binary64 values either side of a rounding boundary within which a number is taken as lying on the boundary.
- Known and not yet fixed, most serious first: counting functions return an error when any cell in the range holds one; the engines disagree on criteria over mixed cell types. Both were fixed on 2026-09-30.
### 2026-09-28 — codex/Codex — canonical model and export evidence
- Updated the v1 dependency order: the shared JSON model is on `impl/v1-intake`, direct Python/Rust calculation is in progress on `impl/v1-calc-binding`, and headless wiring follows the bound export proof.
- Recorded the existing Python SDK Excel round trip (12/12 checks) separately from the still-blocked full export gate (dynamic spill placement unsupported; global Excel settings unverified).
- Rechecked PR #2: its remote head advanced and is now mergeable, but remains draft with no CI checks; no merge or conflict-fix push was made from this checkout.
### 2026-09-28 — codex/Codex — public documentation review
- Reviewed all project guides and historical notes, verified portable examples, and removed unnecessary personal context and machine locations.
- Recorded the contributor checks and separate published-history decision in [toolkit delivery](toolkit-delivery.md#activity).
### 2026-09-28 — codex/Codex — native primitives and reviewed boundaries
- Added reusable calculations without workbooks, preserving the four product uses: extraction, software execution, programmatic Excel generation and a later application interface.
- Recorded independent contributor verification and reference-project analysis in [toolkit delivery](toolkit-delivery.md). Known behavior differences remain explicit.
- Prior branch organization and implementation checkpoints remain in the delivery record and [project history](run-history.md#project-activity).

### 2026-09-29 — cursor agent — export harness restarted on the combine tip
- Changed: the export branch now starts at `agent/combine-calc-best-20260928` @ `4d56af6` (draft PR #3). Schema path stays `schemas/workbook-model.v1.schema.json`. Fixture path stays `fixtures/operating-scenario.workbook.json`. Mac multi-case goldens stay. The Excel harness is still `origin/impl/v1-export` @ `bea3ee1`. PR #2 stays open.
- Evidence: focused tests on this host. Excel Desktop did not run. Spec 2 is not passed. Array spill stays blocked.
- Next/remaining: on a Mac with Excel, run `python3 tools/canonical_excel_receipt.py --fixture fixtures/operating-scenario.workbook.json --output-dir receipts/canonical-operating-scenario-excel --excel`.

### 2026-09-29 — cursor agent — canonical fixture through the export harness
- Changed: replayed `tools/excel_oracle.py`, the round-trip contract schema, and the red-flag contract from `origin/impl/v1-export` at `bea3ee1` onto the Grok calc-binding tip `3cc1efd`. `tools/canonical_excel_receipt.py` exports `fixtures/operating-scenario.workbook.json` and calls that harness. A lineage receipt records how Mac `origin/impl/v1-calc-binding` at `c69300e` differs; that model stays on its own branch.
- Evidence: on this host the scenario contract reaches `prepared` and the red-flag contract stays `blocked` on `worksheet_dynamic_array_spill_placement`. Python and Rust still match the fixture before the input change and in the unit_price=25 engine preview. Excel Desktop did not run. Spec 2 is not passed. Focused tests cover the harness and the canonical export.
- Next/remaining: on a Mac with Excel, run `python3 tools/canonical_excel_receipt.py --fixture fixtures/operating-scenario.workbook.json --output-dir receipts/canonical-operating-scenario-excel --excel`. Spill placement and the other red-flag classes remain outstanding. Agent-headless stays unstarted.

### 2026-09-28 — codex/Codex — SDK export round-trip trust harness
- Changed: added a versioned cell contract and reusable `--roundtrip` CLI path. It copies an SDK-generated workbook, applies declared edits, invokes Excel full rebuild, saves and closes the scratch copy, reimports it, and reports exact formula and typed-result differences in a JSON receipt. Volatile predicates, iteration settings, exact formula allowlists and dynamic-array spill cells are explicit.
- Evidence: Excel 16.113.2 completed the `operating_scenario()` export cycle after changing `Assumptions!B1` from 20 to 25. Twelve values matched; nine exact, per-cell quote-normalization formula changes were allowlisted; the source stayed unchanged. The full red-flag receipt remains blocked because SDK export refuses worksheet spill caches. AppleScript did not expose this Excel build's global calculation/iteration settings; the receipt marks them unavailable and unverified. Focused tests: 34 passed; full Python suite in an isolated environment with declared test dependencies: 883 passed, 56 skipped; AppleScript compile, schema validation and Python compilation pass.
- Next/remaining: the canonical fixture is now the export input on the Grok calc-binding tip. Spill placement and observed iteration/volatile/quirk classes remain required before the full export gate is complete.

### 2026-09-28 — codex/Codex — formula-aware XML extraction
- Changed: independent Python/Rust namespace/path primitives now drive XLSX extraction and existing readers; ten patterns attach original XML provenance, typed formula references and catalog support mappings. Shared formulas can be reconstructed for inspection only.
- Evidence: 640 Python and 78 Rust tests, including 82 cross-language extraction checks; Rust 1.88, strict lint/compile gates, fresh pure/native wheels and external Rust consumer verification. Scenario extraction agrees on 12 formulas and 3 validations. No dependencies were added. A fresh official-registry audit confirmed all 15 Python locks and all direct Rust dependencies are latest stable; the upstream-required Syn 2 branch uses its latest compatible release.
- Next/remaining: expand patterns against concrete workbook tasks; keep original text/caches distinct from derived meaning. Existing grouped-calculation restrictions and the outstanding Excel Desktop acceptance gate remain.

### 2026-09-28 — codex/Codex — agent SDK implementation
- Changed: both independent SDKs now expose discovery, focused paged reads, calculated provenance, input previews, atomic revision-checked changes and export; shared schemas ship in both packages.
- Evidence: 512 Python and 69 Rust tests pass, including 91 cross-language contract checks. Pure/native wheels pass outside the checkout on Python 3.12/3.14; an external packaged Rust consumer passes. A real agent discovered bindings, changed price to 25, explained profit 3290, exported and reopened both language outputs while preserving unsupported content.
- Next/remaining: live Excel Desktop edit/save/reimport acceptance remains outstanding. The JSON-lines interface is implemented; an MCP server, broader workbook features and durable/distributed sessions remain future work. Details and local receipts are in docs/toolkit-delivery.md.

### 2026-09-28 — codex/Codex — Excel SDK product direction
- Changed: adopted "SDK for Excel in Agent Ready Formats" as the product purpose; linked the implemented engines and file workflows to an explicit agent interface direction.
- Evidence: existing versioned model JSON, named bindings, bounded edits and calculation reports are the foundation. Discoverable operation schemas, focused context views and source/revision-aware explanations are the next contract work, not newly implemented features.
- Next/remaining: prove an agent can inspect the scenario, identify explicit bindings, run a bounded change, explain the resulting outputs and export the workbook through the SDK. Complete the existing live Excel acceptance gate; retain independent Python/Rust ownership and explicit unsupported-feature reports.

### 2026-09-28 — codex/Codex — clarified language independence
- Changed: made complete, independent Python and Rust implementations an explicit requirement. Both now independently implement workbook calculation and OOXML workflows; Python defaults to its own engine and the Rust bridge is optional.
- Evidence: 375 Python tests, 62 Rust tests, strict lint/format checks and Rust 1.88 gates pass. Pure Python and optional native wheels pass on Python 3.12/3.14 outside the checkout; a packaged Rust consumer generates/edits/reimports XLSX without Python. The 1,371-case corpus and seven file-interchange tests cover agreement. Current stable dependency versions and permissive licenses are locked and reviewed.
- Next/remaining: live Excel edit/save/reimport acceptance remains outstanding; implementation is on the feature branch, not merged. Rust imported edits require existing cells. Python worker threads show no useful heavy-workload CPU speedup on the measured GIL build.

### 2026-09-28 — codex/Codex
- Changed: initial programmable workbook delivery candidate used Rust-owned models/sessions and Python authoring/OOXML adaptation. The later clarification above supersedes that ownership split.
- Evidence: full regression and package checks, minimum Rust compiler, fresh Python 3.12/3.14 wheel installations, independent semantic review and three live Excel formula observations; details in docs/toolkit-delivery.md.
- Next/remaining: generated-XLSX Excel edit/save/reimport acceptance remains outstanding. GitHub visibility is now verified public. Storage and distributed editing are deferred.

### 2026-09-28T00:34:00-04:00 — codex/Codex
- Changed: staged a 22-file main-only public candidate in a separate release staging directory; curated its README and created a file-hash manifest plus a history-free tarball.
- Why/where: continue public release preparation without exposing the private development log or prior Git history.
- Evidence: source snapshot is from `main` at `6f4d4470cef55e72909f2359877bd83b9ae1b352`; checksum manifest and tarball match all 22 files. Relative Markdown links resolve; scans found no email, recognized credential, absolute local path, internal artifact path, or legacy Formula Atlas branding matches. Product source files were not edited.
- Next/remaining: review the candidate and decide whether to create a fresh public repository. The existing GitHub repo remains private, and its non-main branch and history are unchanged.

### 2026-09-27T16:47:03-04:00 — codex/Codex
- Changed: updated local `origin` to `https://github.com/Jimthetaxguy/workbook-forge.git` after GitHub began returning the renamed repository; confirmed `main` is clean and synced at `6dba619`.
- Why/where: continued Workbook Forge release preparation while keeping GitHub visibility private.
- Evidence: GitHub metadata reports canonical name `workbook-forge`, visibility `private`, and admin permission. A read-only scan of the tracked tree and reachable Git history found no email or recognized credential patterns; it flagged absolute local paths in two `_working-files` notes. The current files now use relative paths, though older commits retain those historical paths. Upstream license evidence was checked for all five source projects in the pattern catalog; recorded licenses match the live source pages. The tracked `.autoresearch/` receipts and `_working-files/` notes remain a release curation decision.
- Next/remaining: prepare a public-only export and decide history treatment before any visibility change; continue the Excel Desktop differential oracle as the next evaluator milestone.

### 2026-09-27T14:52:20-04:00 — codex/Codex
- Changed: completed the Workbook Forge prose/data rename, renamed the catalog decision field and schema IDs, switched Python project license metadata to SPDX string form, archived generated wheel-build copies, and moved the checkout to a directory matching the project name.
- Why/where: consolidate local work, confirm the remote, and remove duplicate source files during repository cleanup.
- Evidence: live `git ls-remote` confirmed the pre-cleanup `main` at `e4ce4ba`; commit `15140a1` was pushed as a fast-forward to private `origin/main`. The remote agent branch remains at `8175b89`; its merged local pointer was removed. Python (190 tests, compileall), Rust (31 tests, fmt, check, Clippy), schema/policy tests, wheel build, and `git diff --check` pass. Nine active source paths (eight tracked Python/Rust files plus one ignored tool scratch file) have zero byte-identical duplicates; eight generated build files are preserved under the ignored archive with SHA-256 manifest.
- Next/remaining: keep the repository private pending the public-release privacy/provenance review and GitHub slug rename; continue the Excel Desktop differential oracle separately.

### 2026-09-26T00:58:12-04:00 — codex/Codex
- Changed: independently verified the Workbook Forge package/crate rename, committed it as `8175b89`, and created local `main` at that commit. The existing agent branch remains at the same tip.
- Why/where: Workbook Forge was selected as the project name; this checkout had no `main` branch or configured remote.
- Evidence: Python (190 tests, compileall), Rust (31 tests, fmt, check, Clippy) pass. `main` and `agent/codex-formula-atlas` both resolve to `8175b89`.
- Next/remaining: the GitHub remote was created privately on 2026-09-27. Complete the remaining release checks before changing visibility.

### 2026-09-26T00:52:52-04:00 — claude-code/Claude
- Changed: the Python distribution and Rust crate now use `workbook_forge`, matching the import and library name. The installed catalog folder (`share/workbook_forge/catalog`) and temporary-file prefix use the same spelling.
- Why/where: use one spelling, `workbook_forge`, across package, crate, import, and library names.
- Evidence: the crate tripwire in `test_project_policy.py` failed first on the old `workbook-forge` lock entry. After the change, `eval_command` exits 0 (Python 190 passed; Rust 31 passed; fmt, `check --locked`, and Clippy clean). A fresh-venv install of the new wheel reports metadata Name `workbook_forge`, evaluates `=SUM(1,2,3)` to 6, and reads its catalog from `share/workbook_forge/catalog`. `cargo metadata` reports crate and library `workbook_forge`. The name is unregistered on PyPI and crates.io, and both registries treat it and `workbook-forge` as one name.
- Next/remaining: uncommitted, together with the rename below.
### 2026-09-26T00:46:21-04:00 — claude-code/Claude
- Changed: renamed the Python distribution `formula-atlas` and the Rust crate `formula-atlas-rust` to `workbook-forge`, with import and library name `workbook_forge`. `python/formula_atlas/` moved to `python/workbook_forge/`, and installed catalog data moved from `share/formula-atlas/catalog` to `share/workbook_forge/catalog`. The wheel now ships only `workbook_forge`; before, namespace discovery also packaged `python/tests`. Test imports, the Rust crate tripwire in `test_project_policy.py`, `Cargo.lock`, and the README/CONTEXT package references were updated. At that checkpoint, prose, data labels, and history still used the Formula Atlas name.
- Why/where: align the Python package and Rust crate with the selected project name.
- Evidence: the tests failed first on the missing `workbook_forge` module. After the rename, the full `eval_command` exits 0 (Python 190 passed; Rust 31 passed; fmt, `check --locked`, and Clippy clean). The wheel built from HEAD contained a top-level `tests` package; wheels built from clean and cache-laden copies of the new tree contain only `workbook_forge` and six catalog files. In a fresh venv, run outside the repo, the installed wheel evaluates `=SUM(1,2,3)` to 6 and reads its catalog from the venv's `share/workbook_forge/catalog`. `formula_atlas` and `tests` are not importable. `cargo metadata` reports crate `workbook-forge` with library target `workbook_forge`.
- Next/remaining: uncommitted at this historical checkpoint; the prose/data rename and repository-folder move were still pending then.
### 2026-09-26T00:40:00-04:00 — claude-code/Claude
- Changed: recorded Workbook Forge as the planned public name under Purpose, and listed the release-prep work it depends on under `remaining`.
- Why/where: the naming decision had been approved but was not yet recorded in project documentation.
- Evidence: `workbook-forge` and `workbookforge` are unregistered on PyPI, crates.io, and npm (HTTP 404 on 2026-09-26). A GitHub search found one undescribed, 0-star `workbook-forge-portfolio` repo and unrelated hits, and a web search found no software product with the name. This is not a trademark search. setuptools 84.0.0 source gives the license-table removal date.
- Next/remaining: this edit is uncommitted. The rename itself waits for release prep.
### 2026-09-25T16:13:46-04:00 — claude-code/Claude
- Changed: replaced the MIT-or-Apache-2.0-only rule with a policy allowing permissive open-source licenses and excluding copyleft. The change covers README, this file, the loop config, and the pattern catalog's data, schema, validator, and tests. Added `python/tests/test_project_policy.py` (schema validation, license check of installed Python dependencies, Rust crate review tripwire). Declared the `test` extra and `rust-version = "1.88"`.
- Why/where: clarify the requirement for permissive open source without copyleft. The current test tools (pytest pulls in BSD-2-Clause pygments) already comply with that rule but broke the old wording.
- Evidence: the full `eval_command` gate (Python 3.13, 190 passed), Rust 1.88.0 tests with the declared minimum, a 10-case SPDX evaluator check, and a crate tripwire that fails as intended. The pre-change suite also passed on Python 3.12 and 3.14. Running the new policy tests on those versions needs jsonschema's dependencies, which were not in uv's offline cache.
- Next/remaining: Rust toolchain pinning is deferred, because pinning 1.98.1 downloads a separate toolchain.
### 2026-09-25T11:15:29-04:00 — claude-code/Claude
- Changed: moved the per-run history to `docs/run-history.md` and the long behavior notes to `docs/behavior-profiles.md`, word for word, and refreshed the Current State counts. Archived the pre-git backup copies into `_archive-2026-09-25-L1/`.
- Why/where: consolidate the repository documentation and archived backups during a pause in implementation.
- Evidence: a sentence-level no-loss check against HEAD, and the full Python/Rust gates.
- Next/remaining: Codex remains the coordinating writer of this file. Future run notes go in `docs/run-history.md`.

## Baseline, before Run 1 (slices 2–10)

- The second evaluator slice adds `IFNA`, `ISBLANK`/`ISNUMBER`/`ISTEXT`/`ISLOGICAL`, `UPPER`/`LOWER`/`TRIM`/`SUBSTITUTE`, `FIND`/`SEARCH`, and `TEXTJOIN`; these are only promoted to `conformance-tested` after shared-fixture parity.

- `SEARCH` currently uses case-insensitive literal matching; Excel wildcard interpretation and locale-specific collation are documented gaps.

- The third lookup slice adds scalar `XLOOKUP`/`XMATCH` exact matching with forward or reverse search, equal-size one-dimensional vectors, lazy `if_not_found`, and explicit rejection of other modes.

- The fourth slice adds `COUNTIF(S)`, `SUMIF(S)`, and `AVERAGEIF(S)` in both engines, with comparison criteria, case-insensitive text, wildcard escapes, blank criteria, and matched logical values in sum ranges. All six have shared conformance cases.

- The fifth slice adds `COUNTBLANK`, `MINIFS`, and `MAXIFS`. The conditional extrema reuse the existing criteria matcher, enforce equal range shapes, ignore nonnumeric result cells, and return zero when no numeric result matches. `COUNTBLANK` counts empty cells and empty text, excluding zero, logicals, and errors. Error-valued cells are represented directly in the Python API and tested against equivalent Rust values.

- The sixth slice adds `TEXTBEFORE` and `TEXTAFTER` with omitted optional arguments, negative instance numbers, case mode, `match_end`, empty delimiters, and lazy `if_not_found`. Matching is scalar-only; locale collation and supplementary-plane character parity with Excel remain unverified.

- The seventh slice adds `ISNA`, `ISERR`, `ISERROR`, and `NA()`. Error predicates distinguish `#N/A` from other supported Excel error values and intercept calculation errors; Workbook Forge' internal unsupported-syntax result remains distinct from an Excel error.

- The eighth slice adds `INT`, `TRUNC`, `ROUNDUP`, `ROUNDDOWN`, `MOD`, and `QUOTIENT`, and aligns `ROUND` precision handling across Python and Rust. Floor, truncation, directed rounding, divisor-sign remainder, and truncating quotient behavior have shared cases. Precision is bounded to -308 through 308; fractional `num_digits` values are truncated toward zero as an implementation rule that still needs direct Excel spot-checking.

- The ninth slice adds `MONTH`, `DAYS`, `EDATE`, and `EOMONTH`, and unifies Python/Rust date-serial conversion around floor-based 1900-system semantics. Shared cases cover serial 60, fractional serials, time-preserving `DAYS`, month-end clamping, leap-year February, fractional month offsets, range errors, and locale text-date rejection. `EDATE` and `EOMONTH` return whole-day serials and discard start-date time fractions as profile behavior that still needs an Excel spot-check.

- The tenth slice adds `IFS` and `SWITCH` with first-match behavior, shape-aware arity checks, defaults, typed scalar comparisons, and shared error/selection cases. Both use ordered short-circuit evaluation as an explicit profile rule; Microsoft does not specify evaluation strictness, so this behavior still needs an Excel spot-check. SWITCH compares ASCII text without case and non-ASCII text exactly; cross-type coercion, locale collation, and array results remain unsupported. The comparison profile also needs an Excel spot-check.

## Run 1 (slice 11): HOUR, MINUTE, SECOND, TIME

- The eleventh slice adds `HOUR`, `MINUTE`, `SECOND`, and `TIME`. The extractors read whole-second fields from 1900-system serial fractions; `TIME` normalizes components and returns a day fraction. Human-readable time parsing is not implemented; the 1900 serial ceiling is an unverified evaluator boundary; and the half-ULP correction and fractional-component truncation need Excel spot-checks.

- The 1900 date boundary now covers serials 0, 1, 59, 60, and 61 and the DATE year/result bounds. The evaluator assumes the 1900 system; workbook-specific 1904 settings are not modeled.

## Run 2 (slice 12): WEEKDAY, WEEKNUM, ISOWEEKNUM

- The twelfth slice adds `WEEKDAY`, `WEEKNUM`, and `ISOWEEKNUM`. Both evaluators cover documented return selectors, System 1 and ISO week rules, omitted-selector defaults, fractional-selector truncation as an unverified profile, date/time flooring, and serials 0, 59, 60, and 61. Microsoft documents WEEKDAY’s historical pre-March 1900 anomaly; exact week-number behavior at serial 60 still needs Excel spot-checking. Shared regressions distinguish each WEEKNUM first-weekday selector and both ISO year-rollover directions. An oversized integer selector also verifies matching `#NUM!` behavior across Python and Rust.

## Run 3 (slice 13): WORKDAY, NETWORKDAYS

- The thirteenth slice adds `WORKDAY` and `NETWORKDAYS`. Both evaluators support the standard Saturday/Sunday calendar, scalar or cell-range holidays, date serials, and documented WORKDAY truncation. Non-finite numeric date inputs return #NUM! as unverified evaluator profiles; Python API integers beyond binary64 are outside Excel and Rust numeric domains. Shared cases include Microsoft examples, negative and positive offsets, holiday filtering, and serial-boundary behavior from 0 through 2,958,465. Reversed NETWORKDAYS sign, zero-offset weekend behavior, fractional date serials, holiday-cell coercion, serial 0 and 60 semantics, and the tested maximum-date boundary remain explicit unverified profiles; holiday array constants, locale date text, and workbook-specific 1904 dates are unsupported.

## Run 4 (slice 14): WORKDAY.INTL, NETWORKDAYS.INTL

- The fourteenth slice adds `WORKDAY.INTL` and `NETWORKDAYS.INTL`. Both evaluators support numeric weekend selectors 1-7 and 11-17, Monday-first seven-character masks, scalar or cell-range holidays, and the documented function-specific date/count behavior. Its 58 shared cases cover every numeric selector, Microsoft examples, omitted weekend with holidays, invalid masks, all-one masks, and supported date boundaries. `NETWORKDAYS.INTL` returns zero for an all-one mask; `WORKDAY.INTL` rejects it, with the exact error code still unverified. Numeric selector coercion, fractional dates, holiday-cell handling, serial boundaries, and workbook-specific 1904 dates need Excel spot-checks; holiday array constants and locale date text remain unsupported. Apache POI supplied an Apache-2.0 architecture reference for separating weekend selection, weekday classification, and holiday exclusion; no code was copied.

## Run 5 (slice 15): DAYS360, YEARFRAC

- The fifteenth slice adds `DAYS360` and `YEARFRAC` with shared Python/Rust cases for both 30/360 methods, all five YEARFRAC bases, Microsoft examples, reverse intervals, February month ends, truncation, invalid inputs, and serial boundaries. Basis 1 uses a year-segmented Actual/Actual profile; negative YEARFRAC direction, non-month-end US endpoint interpretation, numeric-text method rejection, formula-error propagation, fractional DAYS360 serials, and serial 60 still need direct Excel checks. Apache POI supplies an Apache-2.0 organization reference only; no code was copied.

## Run 6 (slice 16): coupon schedule functions

- The sixteenth slice adds `COUPDAYBS`, `COUPDAYS`, `COUPDAYSNC`, `COUPNCD`, `COUPNUM`, and `COUPPCD`. All six Microsoft examples are shared cases. Both engines use a maturity-anchored schedule with separate function-specific outputs; frequency 1/2/4, bases 0-4 and default, argument truncation, documented errors, month-end maturities, coupon-date equality, and leap-year cases are represented. Schedule construction, basis details, serial 60, and the reported leap-year COUPDAYS compatibility difference remain evaluator profiles pending an Excel spot-check. COUPDAYS basis 3 retains fractional 365/frequency results (91.25 quarterly). Microsoft defines COUPNCD/COUPPCD with strict after/before boundaries; schedule generation and coupon-date equality for day-count outputs and COUPNUM remain evaluator profiles needing an Excel spot-check. ExcelFinancialFunctions is an Apache-2.0 architecture and compatibility reference; no code was copied.

## Run 7 (slice 17): FV, PV, PMT

- The seventeenth slice adds FV, PV, and PMT with a shared periodic cash-flow model in both evaluators. It covers Microsoft examples, positive/negative sign conventions, per-period rate and period units, type 0/1 timing, omitted payment slots when an endpoint value is supplied, zero-rate limits, tiny-rate stability, coercion profiles, and PV/FV round trips. It includes PMT's nonzero future-value example; the source table has a period-label inconsistency, recorded alongside the fixture. log1p/expm1 factorization is independently implemented in Python and Rust; negative periods, rates at or below -100%, invalid type selectors, zero-period PMT division, overflow, and exact internal precision remain evaluator profiles pending direct Excel spot-checks. ExcelFinancialFunctions supplies an Apache-2.0 organization reference only; no code was copied.

## Run 8 (slice 18): NPER

- The eighteenth slice adds NPER as the inverse of the periodic cash-flow model. Both evaluators preserve negative and fractional period counts, use a separate exact zero-rate equation, normalize finite cash flows before combining rate terms, and check signs/zeros before logarithms. The shared corpus covers Microsoft examples, both payment timings, omitted optional slots, PV/FV/PMT round trips, tiny positive and negative rates, coercion profiles, zero-payment solutions, logarithm-domain boundaries, non-unique cases, and large finite cash flows. Undocumented type/coercion/error rules, Excel internal precision, and all numerical profile boundaries remain unverified against Excel. ExcelFinancialFunctions is an Apache-2.0 equation reference only; no code was copied.

## Run 9 (slice 19): IPMT, PPMT

- The nineteenth slice adds IPMT and PPMT. IPMT calculates the period interest component from the prior-period balance; PPMT is defined as PMT minus IPMT, preserving the existing PMT sign and timing conventions. Microsoft’s examples are shared fixtures. Zero/negative rates, fractional period values, optional-slot coercion, invalid-input errors, error precedence, and numerical limits remain explicit evaluator profiles until checked against Excel. ExcelFinancialFunctions provides an Apache-2.0 equation and organization reference only; no source code was copied.

## Run 10 (slice 20): CUMIPMT, CUMPRINC

- The twentieth slice adds CUMIPMT and CUMPRINC. Both require the six documented arguments, enforce Microsoft's positive rate/nper/pv and period/type constraints, and aggregate the inclusive integer periods represented by the requested range. Python and Rust use the same stable O(1) range equations with an average-balance limit for near-zero total rates. Type 1 omits first-period interest; principal is evaluated independently by a direct geometric balance sum to avoid cancellation, with the payment-minus-interest identity retained as a mathematical check. Fractional range endpoints, fractional nper, end_period beyond nper, coercion, 2^53 period limits, and numerical boundaries are evaluator profiles. Apache ExcelFinancialFunctions is an aggregation/equation reference only; no code was copied. No direct Excel spot-checks were run.

## Run 11 (slice 21): SLN, SYD

- The twenty-first slice adds `SLN` and `SYD`: straight-line depreciation spreads cost minus salvage evenly; SYD applies decreasing weights and conserves the depreciable amount over an integer full-life schedule. Microsoft examples and independently derived period cases are shared fixtures. Nonnegative cost/salvage, positive life, fractional inputs, invalid period ranges, coercion, and numeric limits are labeled evaluator profiles where Excel documentation is silent. ExcelFinancialFunctions supplies an Apache-2.0 kernel/validation and golden-data organization reference; no code was copied. No direct Excel spot-checks were run.

## Run 12 (slice 22): DB, DDB

- The twenty-second slice adds DB and DDB. DB uses Microsoft's three-decimal rounded rate, month-sensitive first/final periods, and extra final period; DDB applies a factor-based declining balance capped at the remaining salvage basis. Both engines calculate periods in constant time and share source-linked fixtures. Input bounds, truncation/coercion, exact-period limits, explicit empty optional slots, and errors are evaluator profiles where Microsoft is silent or contradictory. Microsoft examples anchor both functions; Apache ExcelFinancialFunctions and dual MIT/Apache Formualizer are organization/equation references only. No code was copied; no direct Excel spot-checks were run. The implementation catalog now has 96 functions, 425 inventory-only functions, 62 semantic specs, and 779 fixtures.

## Run 13 (slice 23): VDB

- The twenty-third slice adds VDB. Microsoft examples anchor the default factor, fractional fiscal-year example, and depreciation over a subrange. Python and Rust independently implement a geometric interval kernel plus binary-searched transition to straight-line depreciation; `no_switch=TRUE` disables that transition. Forty-three source-linked shared cases cover examples, switching boundaries, partial periods, omission versus blank arguments, error behavior, and high-range numeric profiles. Apache ExcelFinancialFunctions compatibility notes warn that Excel fractional intervals may not be additive, so the corpus makes no split-interval additivity claim. Microsoft's prose has a positivity statement that conflicts with its zero-salvage example and zero start period; the evaluator records its own bounded profile. Jev was used only as an advisory evidence reviewer. No code was copied, runtime dependencies remain empty, and no direct Excel spot-checks were run. The catalog now has 97 implemented functions, 424 inventory-only functions, 63 semantic specs, 822 fixtures, and 75 source records.

## Run 14: AMORLINC, AMORDEGRC

- Run 14 adds AMORLINC and deprecated AMORDEGRC, bringing coverage to 99 implemented formulas, 886 shared fixtures, 65 detailed specs, 83 source records, and 422 catalog-only inventory functions. Basis 1 uses the inclusive-interval leap-day denominator, including the serial-60 compatibility profile. The Apache-2.0 reference supplies the zero-stub full-rate fallback; AMORDEGRC extends schedule life only for a positive unrounded stub and is retained as a legacy function. Jev assessed Microsoft’s deprecation wording as supporting a narrower claim (0.43 peakedness; advisory only); independent semantic review and Python/Rust gates cleared the slice. No Excel spot-checks were run and no source code was copied.

## Run 15: EVEN, ODD, ISEVEN, ISODD

- Run 15 (previous accepted slice) adds EVEN, ODD, ISEVEN, and ISODD, bringing coverage to 103 conformance-tested formulas, 954 shared fixtures, 69 detailed specs, 90 formula/compatibility source records, and 418 catalog-only inventory functions. The 68 new fixtures cover the documented positive/negative rounding direction and truncation, coercion/error profiles, ranges, and binary64 boundaries (EVEN 16, ODD 19, ISEVEN 17, ISODD 16). Microsoft’s Office formula specification says EVEN/ODD use implicit intersection in normal formulas and lists ISEVEN/ISODD as range-capable; this evaluator remains scalar-only, so all eight range `#VALUE!` fixtures are local limit outputs rather than Excel results. Microsoft documents 15-digit worksheet precision, so the five 16-digit 2^53 boundary cases are binary64 evaluator probes, not Excel oracles. Jev assessed both the scalar claim (0.49 peakedness) and the range claim (0.50 peakedness) as supporting narrower claims; these are advisory only. Independent semantic/catalog reviews, shared Python/Rust gates, and all three schemas cleared the slice. No Excel spot-checks were run, no third-party implementation code was copied, and no new OSS code or dependencies were introduced.

Run 15 adds `EVEN` and `ODD`, which round away from zero to an even or odd integer, and `ISEVEN`/`ISODD`, which truncate fractional numeric values before testing parity. Microsoft’s [function references](https://support.microsoft.com/en-us/excel/functions/even-function), [ODD](https://support.microsoft.com/en-us/excel/functions/odd-function), [ISEVEN](https://support.microsoft.com/en-us/excel/functions/iseven-function), [ISODD](https://support.microsoft.com/en-us/excel/functions/isodd-function), and [IS-functions](https://support.microsoft.com/en-us/excel/functions/is-functions) document those scalar rules and the nonnumeric-input behavior. Blank/Boolean coercion for the IS functions, shared numeric coercion for EVEN/ODD, formula-error precedence, and binary64 boundaries are Workbook Forge profiles without direct Excel spot-checks. Microsoft’s [Office formula specification](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oe376/a099ce9e-4eaf-4664-8086-9649d11723cc) distinguishes implicit intersection in normal formulas, full-range inputs and array results for array-entered formulas, and explicitly lists ISEVEN/ISODD as range-capable. Workbook Forge has no formula-cell or array-result context; its range `#VALUE!` cases mark a scalar implementation boundary, not Excel results. Microsoft’s [calculation limits](https://support.microsoft.com/en-us/excel/excel-specifications-and-limits) list 15-digit worksheet precision, so the 16-digit 2^53 boundary literals in this corpus test the Workbook Forge binary64 profile and are not Excel numerical oracles.

## Run 16: FACT, COMBIN, COMBINA

- Run 16 adds FACT, COMBIN, and COMBINA, bringing coverage to 106 conformance-tested formulas, with 1,050 shared fixtures, 72 detailed specs, 93 formula/compatibility source records, and 415 catalog-only inventory functions. The 96 new cases cover published examples, exact factorial/binomial rounding, integer and overflow boundaries, range limits, truncation/coercion, mixed-error precedence, large source-token parsing, and discriminating multiplication. Standalone arithmetic can still preserve Python integers where Rust uses binary64 operators; exact-source parity is asserted only for the three named function arguments in this run. Exact integer results are rounded once to binary64 using ties-to-even; Python uses the standard library and Rust uses a dependency-free limb integer. Within FACT, COMBIN, and COMBINA arguments, plain integer literals, unary signs, `+`, `-`, `*`, and nonnegative integer-power expressions preserve exact source integers through the 2^53 input check, subject to a 65,536-bit exact-intermediate cap. Exact integer division forms a ratio and rounds once to binary64; mixed or decimal operands use binary64 division. Decimal/scientific tokens can round before the check. Range rejection precedes existing formula errors, which precede scalar coercion; Microsoft does not specify these mixed-error rules. Microsoft’s [FACT](https://support.microsoft.com/en-us/excel/functions/fact-function), [COMBIN](https://support.microsoft.com/en-us/excel/functions/combin-function), and [COMBINA](https://support.microsoft.com/en-us/excel/functions/combina-function) pages support the documented examples, truncation, domains, and error classes. Negative-fraction ordering, mixed-error precedence, and function-specific overflow errors remain evaluator profiles. Jev assessed the narrow truncation-before-domain claim as supporting a narrower claim (0.67 peakedness; advisory only). Apache Commons Math informs the symmetric multiplicative pattern; no code was copied or dependency added. No direct Excel spot-checks were run.

Run 16 adds `FACT`, `COMBIN`, and `COMBINA` with 96 new shared cases (FACT 18, COMBIN 51, COMBINA 27). Microsoft documents truncation, core domains, error classes, and examples in the [FACT](https://support.microsoft.com/en-us/excel/functions/fact-function), [COMBIN](https://support.microsoft.com/en-us/excel/functions/combin-function), and [COMBINA](https://support.microsoft.com/en-us/excel/functions/combina-function) references. The local kernels form exact integer factorial/binomial values before one ties-to-even binary64 conversion. Within FACT, COMBIN, and COMBINA arguments, plain integer literals, unary signs, `+`, `-`, `*`, and nonnegative integer-power expressions preserve exact source integers through the 2^53 input check, subject to a 65,536-bit exact-intermediate cap. Exact integer division forms a ratio and rounds once to binary64; mixed or decimal operands use binary64 division. Decimal and scientific literals can round before the argument check. Mixed errors follow range rejection, then first formula error, then scalar coercion. Negative-fraction truncation order, mixed-error precedence, and overflow errors remain profiles without direct Excel checks. Apache Commons Math's symmetry and multiplicative pattern informed the design ([pinned source](https://github.com/apache/commons-math/blob/MATH_3_6_1/src/main/java/org/apache/commons/math3/util/CombinatoricsUtils.java)); no source code or runtime dependency was copied. Standalone arithmetic can still preserve Python integers where Rust uses binary64 operators; exact-source parity is asserted only for the three named function arguments in this run.

## Run 17: FACTDOUBLE, PERMUT, PERMUTATIONA

- Run 17 adds FACTDOUBLE, PERMUT, and PERMUTATIONA, bringing coverage to 109 conformance-tested formulas, 1,131 shared fixtures, 75 detailed specs, 96 formula/compatibility source records, and 412 catalog-only inventory functions. Its 77 formula-specific cases cover Microsoft examples, truncation, numeric and error boundaries, scalar range limits, exact-integer inputs, and overflow; four additional regressions pin down mixed-input precedence for two-argument combinatorics. The kernels use independent bounded stride-two products, falling products, and exponentiation by squaring, with one final binary64 conversion. The shared exact-source argument path covers all six factorial/combination/permutation functions. A parity review found and fixed Rust’s early negative-domain check, which had masked later nonnumeric arguments; the documented Workbook Forge profile now coerces all scalar arguments before function-domain validation. Jev assessed the narrow claim as supporting a narrower claim (0.53 peakedness; shadow/advisory only). Independent semantic, Rust parity, and catalog reviews cleared the candidate; Python and Rust gates and all schemas pass. MS-OE376 lists FACTDOUBLE as range-capable, but this scalar evaluator’s range #VALUE! output is only a local boundary. No Excel spot-checks were run, no source code was copied, and no runtime dependencies were added.

Run 17 adds `FACTDOUBLE`, `PERMUT`, and `PERMUTATIONA` with 77 function-specific cases (FACTDOUBLE 20, PERMUT 29, PERMUTATIONA 28) and four additional two-argument mixed-input precedence regressions across the combinatorics functions. Microsoft documents truncation, numeric domains, principal errors, and examples in the [FACTDOUBLE](https://support.microsoft.com/en-us/excel/functions/factdouble-function), [PERMUT](https://support.microsoft.com/en-us/excel/functions/permut-function), and [PERMUTATIONA](https://support.microsoft.com/en-us/excel/functions/permutationa-function) references. The Python and Rust kernels independently use a stride-two product, a falling product, and bounded exponentiation by squaring; exact integer results are rounded once to binary64. The shared exact-source argument path preserves plain integer literals, unary signs, `+`, `-`, `*`, and nonnegative integer powers through the 2^53 boundary, subject to a 65,536-bit intermediate cap. A Rust parity review caught that a negative first count could mask nonnumeric text in a later argument; both engines now finish scalar coercion before applying function-specific domains. The four regression outcomes are local precedence profiles because Microsoft does not specify mixed-input ordering. The Office formula specification lists FACTDOUBLE as range-capable, but Workbook Forge lacks formula-cell and array-entry context, so its range `#VALUE!` remains a local scalar boundary. Overflow codes, coercion details, negative-fraction ordering, and PERMUTATIONA `0^0` remain evaluator profiles. Jev assessed the narrow source-backed/profile-separated claim as `supports_narrower_claim` (0.53 peakedness; advisory only, shadow mode, no automatic merge). Apache Commons Math informed architecture only; no source code was copied and no runtime dependency was added. No direct Excel spot-checks were run.

- At the Run 17 checkpoint, the shared corpus covered all 109 implemented functions with 1,131 cases; 412 of the source-inventory functions were catalog-only, and 75 functions had detailed argument, result, behavior, and provenance records.

- At the Run 17 checkpoint, open-source architecture review had recorded thirteen reusable patterns: subsystem layering, independent-vs-shared language cores, dependency-aware recalculation, cache invalidation after mutation, business-calendar weekend-mask separation, day-count basis separation, coupon-schedule-derived outputs, periodic annuity-factor reuse, stable period-count inversion, payment-component partitioning, cumulative payment-range aggregation with a stable closed-form sum, and pure depreciation kernels with explicit profile validation. Run 21 adds a static AST-derived dependency closure for requested scalar calculations; incremental dirty propagation after edits and a persistent evaluator cache remain future work.

## Run 18: GCD, LCM

- Run 18 adds GCD and LCM with 57 shared cases (GCD 28, LCM 29), bringing coverage to 111 conformance-tested functions, 1,188 fixtures, 77 detailed specs, 98 formula/compatibility sources, and 410 catalog-only inventory functions. Microsoft examples, 1–255 arity, truncation, error codes, exact 2^53 input/result boundaries, numeric coercion, error ordering, ranges, zeros, and overflow are covered. GCD uses Euclid; LCM divides by the GCD and checks its result bound before multiplication. GCD/LCM ranges are range-capable in MS-OE376, but this evaluator keeps a local scalar-range boundary because formula context is not modeled. GCD(0,0), LCM zero handling, coercion, mixed-error order, and negative-fraction order remain local profiles. Jev assessed the source/profile claim as supports_narrower_claim (0.59 confidence; 0.67 peakedness; advisory/shadow only). Independent semantic, Rust parity, and catalog reviews cleared after correcting a late-zero derivation and pinning the Commons Math license URL. All three schemas and Python/Rust checks pass. No Excel spot-checks were run; no source code was copied or runtime dependency added.

Run 18 adds `GCD` and `LCM` with 57 shared cases (28 and 29 respectively). Microsoft documents their 1–255 argument limits, truncation, main error classes, examples, and distinct boundaries: GCD rejects an argument at 2^53, while LCM rejects a result at 2^53 ([GCD](https://support.microsoft.com/en-us/excel/functions/gcd-function), [LCM](https://support.microsoft.com/en-us/excel/functions/lcm-function)). The Office formula specification lists all arguments of both functions as range-capable ([MS-OE376](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oe376/a099ce9e-4eaf-4664-8086-9649d11723cc)); Workbook Forge still returns a local scalar-boundary error for ranges because it does not model formula-cell or array-entry context. The GCD Euclidean loops and LCM divide-before-multiply kernels are independently implemented; LCM checks its result limit before multiplying. `GCD(0,0)`, LCM zero results, mixed coercion/error order, and negative-fraction truncation order are local profiles, not Excel claims. Jev rated the narrow source-backed/profile-separated claim `supports_narrower_claim` (0.59 confidence, 0.67 peakedness; advisory only). Python (136) and Rust (23) checks and all three schemas pass. No Excel spot-checks or source-code copying occurred, and no runtime dependencies were added.

## Run 19: ArrayValue, evaluate_result, SEQUENCE

- Run 19 adds a bounded rectangular `ArrayValue` and shape-preserving `evaluate_result` in Python and Rust, with `SEQUENCE` as the first array generator. Fifty shared cases (38 core cases plus 12 audit regressions) cover Microsoft’s 4×5 example, row-major progression, omitted arguments, shape materialization, local coercion/error and 100,000-cell limits, selected array results through `IF`, `IFERROR`, `IFNA`, `IFS`, and `SWITCH`, and aggregate, text, and logical array consumers. A shared case pins array multiplication as unsupported: Microsoft’s [array-formula examples](https://support.microsoft.com/en-us/excel/guidelines-and-examples-of-array-formulas) use element-wise operators, while Workbook Forge still keeps operators scalar. Another case records that `IFERROR` passes a range error cell through unchanged; Microsoft documents element-wise array replacement. Microsoft documents `SEQUENCE` defaults and array output; its introduction marker is 2021, while current Microsoft 365 desktop rollout is unknown. Local dimension coercion, error order, and cell cap are Workbook Forge profiles. The catalog also records Microsoft’s [IF](https://support.microsoft.com/en-us/excel/functions/if-function), [IFERROR](https://support.microsoft.com/en-us/excel/functions/iferror-function), and [IFNA](https://support.microsoft.com/en-us/excel/functions/ifna-function) behavior separately from local array and explicit-empty-argument profiles. [FILTER](https://support.microsoft.com/en-us/excel/functions/filter-function), [SORT](https://support.microsoft.com/en-us/excel/functions/sort-function), and [UNIQUE](https://support.microsoft.com/en-us/excel/functions/unique-function) remain source-linked catalog entries without evaluator kernels. Spill-cell placement, blockers, spill references, implicit intersection, and legacy array-entry behavior remain unsupported. Formualizer v0.7.0 informs pre-allocation bounds and spill-projection separation; only MIT/Apache-2.0 source evidence is recorded, with no code copied or runtime dependency added. No Excel spot-checks were run.

## Run 20: elementwise array operators, FILTER

- Run 20 accepts elementwise binary arithmetic, comparisons, and concatenation over bounded arrays plus FILTER row/column selection. Sixty-three new shared cases cover Microsoft AND/OR mask examples, scalar broadcasting, exact shape matching, per-cell errors, all comparison operators, include coercion and errors, no-match #CALC!, and scalar/array fallback behavior. Explicit missing `if_empty` returns a scalar blank as a local profile. Binary comparison collation/coercion and left-to-right binary operand error precedence, plus blank/empty-text/numeric mask coercion, row-major mask error order, fallback laziness and array shape, are Workbook Forge profiles. The public formula-result API preserves filtered shape; worksheet spill placement remains unmodeled. Jev assessed a narrow Microsoft source claim as supports (0.87 confidence/peakedness; advisory only). Independent semantic and catalog reviews, all three schemas, and full Python/Rust gates passed. No direct Excel spot-checks were run.

Run 19 added a bounded rectangular ArrayValue, shape-preserving evaluate_result, and SEQUENCE. Run 20 adds elementwise binary arithmetic, comparisons, concatenation, and FILTER row/column selection over bounded arrays. Its 63 new shared cases include Microsoft's AND/OR mask examples, scalar broadcasting, equal-shape rules, per-cell errors, all six comparison operators, comparison coercion, collation, and operand error-precedence profiles, vertical and horizontal masks, include errors, empty results, lazy fallbacks, and selected-source error preservation. Microsoft documents matching include height or width, errors for invalid masks, #CALC! when no items match without if_empty, and elementwise array operators ([FILTER](https://support.microsoft.com/en-us/excel/functions/filter-function), [array formulas](https://support.microsoft.com/en-us/excel/guidelines-and-examples-of-array-formulas)). Numeric, blank, and empty-text mask coercion; explicit missing fallback; row-major mask error order; fallback laziness and array shape; ASCII-insensitive versus exact non-ASCII comparison; mixed text/numeric comparison, finite binary64 numeric precision, nonfinite-operand #NUM!, and left-to-right binary operand error precedence are Workbook Forge profiles, not Excel claims. The 16-digit comparison cases are parity probes beyond Microsoft’s documented 15-digit precision, not Excel result oracles. Results preserve shape but do not project worksheet spill cells. SORT, UNIQUE, array constants, general broadcasting, implicit intersection, legacy array entry, spill references, and spill blockers remain unsupported. Formualizer v0.7.0 informs pre-allocation bounds and the separation between selection and spill projection; only MIT/Apache-2.0 source evidence is used, no code is copied, and no runtime dependency is added. No direct Excel spot-checks were run.

## Run 21: Workbook.calculate_cells_to and text limits

- Run 21 adds `Workbook.calculate_cells_to` for explicit scalar formula targets and their static dependency closure. It ignores cached formula values, preflights bounded dependencies, stages typed scalar caches, preserves untouched package parts, and refuses unsupported closures before writing output. Twenty-one shared text fixtures pin CONCAT numeric rendering, argument limits, and UTF-16 text limits. Python workbook and evaluator suites, Rust gates, catalog schemas, package review, and semantic review cleared. No direct Excel checks were run.

Run 21 adds `Workbook.calculate_cells_to` for explicitly targeted scalar formulas and their bounded static dependency closure. It ignores cached formula values, stages typed cache writes, preserves package parts, and refuses unsupported closures before writing output. Twenty-one new shared text cases cover CONCAT numeric rendering, the 253-argument limit, and UTF-16 text limits. No worksheet spill projection or direct Excel check is claimed.

## Run 22: SORT, UNIQUE

- Run 22 adds `SORT` and `UNIQUE` to both array evaluators. The slice has 44 shared cases, including four review regressions for over-limit ranges, binary64 output, and reversed-range normalization, plus direct Python/Rust API checks for non-finite sort-key precedence and numeric payloads. SORT uses stable order for ties and homogeneous finite numeric or text keys; UNIQUE preserves first-seen order and uses frequency counts for `exactly_once`. Their text comparison, type-tagged equality, strict selectors, numeric output, range cap, and empty result behavior are labeled Workbook Forge profiles. Results preserve shape without worksheet spill projection. Catalog/package and semantic reviews cleared; all schemas and full Python/Rust gates pass. Jev supplied advisory source-scope evidence only. No direct Excel Desktop checks were run, no code was copied, and no runtime dependency was added.

Run 22 adds `SORT` and `UNIQUE` to the Python and Rust array evaluators. Forty shared core cases cover row/column sorting, stable ties, selectors, comparison and equality profiles, exactly-once records, errors, and FILTER composition; four review regressions pin oversized ranges, binary64 output, and reversed-range normalization. Direct API tests cover source-ordered non-finite SORT key errors and exact binary64 payloads. The engines return shaped formula values but do not project spill cells. Microsoft documents the function signatures and broad behavior ([SORT](https://support.microsoft.com/en-us/excel/functions/sort-function), [UNIQUE](https://support.microsoft.com/en-us/excel/functions/unique-function)); text collation, type equality, numeric output normalization, strict selector coercion, and empty UNIQUE output are Workbook Forge profiles. The catalog links these functions to the 2021 introduction marker; current desktop availability is unknown. Independent semantic and catalog reviews, shared fixtures, direct API checks, schemas, and full Python/Rust gates passed. No Excel Desktop checks were run; no source code was copied and no runtime dependency was added.

## Run 23: .xlsx package hardening

- Run 23 hardens the bounded `.xlsx` package boundary without changing formula behavior. The reader caps compressed input at 130 MiB, expanded members at 128 MiB total, XML parts and the ZIP central directory at 32 MiB, entries at 10,000, and member read requests at 64 KiB. It scans central records before constructing `ZipInfo` objects, rejects multi-disk entry markers and inconsistent declared counts, detects DTD/entity declarations in UTF-16/32 XML, and closes owned streams on early failures. Regression coverage includes ZIP64, an actual 10,001-entry archive, nonzero per-entry disk starts, low declared counts, bounded DEFLATE reads, and cleanup failures. The gate now isolates Cargo artifacts under the checkout's `rust/target`. Python (182 tests), Rust (29 tests), compilation, schemas, and independent package review pass. CPython's private ZIP end-record helper is feature-detected and unsupported runtimes fail closed. No formula coverage or Excel compatibility claim changed; direct Excel checks remain outstanding.

## Run 24: formula size, nesting, and wildcard work bounds

- Run 24 bounds formula parsing and evaluation work in both languages. Inputs are capped at 8,192 UTF-16 units, 64 nested function calls, and a local 96-level parenthesis limit; long unary, postfix, and left-associated binary chains are evaluated iteratively. Wildcard criteria and exact lookups use rolling-row matching with a shared 5,000,000-step budget per formula evaluation; literal-only escaped patterns use linear work, and tilde escape handling is aligned between engines. Literal comparisons use per-character Unicode lowercase expansion as a Workbook Forge profile, without locale-specific Excel collation. Five shared cases cover escape, Unicode, lookup-text-length, and work-budget boundaries; one confirms a 16,385 UTF-16-unit MATCH pattern is accepted even though its UTF-8 encoding is 32,769 bytes. The long literal-only pattern also has a naive DP cost above budget while the formula remains within the input cap. The existing large-integer cancellation fixture was shortened to fit the documented formula-length limit while retaining its expected result. Python (185 tests), Rust (31 tests), formatting, compilation, Clippy, and all three schemas pass. Independent review found and helped correct wildcard work-accounting, tilde escape, Unicode case, and UTF-8-versus-UTF-16 differences; final review found no remaining blocker for Excel-sized inputs. These checks establish implementation safety and Python/Rust parity only; no Excel Desktop observations were added.

## Run 25: source compiler, TypeScript client, and Stage 9 validation optimization

- **Agent:** Codex, requested by James; October 23, 2026.
- **Change:** Added the bounded OOXML-to-Python/Rust source compiler and edited-source round trips across all four same-language/cross-language routes, independent execution/export paths, and a typed TypeScript client for the existing local agent-workbook protocol. Stage nine adds per-validation range-address reuse without caching values or changing occurrence accounting.
- **Evidence:** The first gate run exposed two tests that launched `compiler_roundtrip` before the gate built it. `tools/gate.sh` now builds that example through its existing locked/offline Cargo path. The full gate then passed 3,441 Python tests with no skips, 112 Rust unit tests, 14 rounding tests, 6 limit tests, and 2 number-format tests; one scheduler benchmark remains intentionally ignored. `cd typescript && npm test` passed strict TypeScript/declaration checks and all 21 Node tests. The independent bounded Stage 9 review reproduced the targeted range-compile improvement and measured approximately 0.80 MB additional traced peak allocation in its 100,000-reference probe.
- **Boundary and remaining work:** Four partial source-function profiles do not imply broad Excel compatibility. No fresh Excel recalculation/no-repair opening was performed; AVERAGE direct-argument behavior and other listed semantic gaps remain provisional. The Cargo manifest continues to warn that both `license` and `license-file` are specified. The overnight candidate is submitted for review; it is not Excel-verified.

## Run 26: source compiler profile 6 XLOOKUP

- **Agent:** Codex, requested by James; October 24, 2026.
- **Change:** Added XLOOKUP to generated-source profile 6 for independent Rust and Python runtimes. The six positional slots are retained, including omitted `lookup_value`, `if_not_found`, `match_mode`, and `search_mode`; `lookup_array` and `return_array` accept direct, one-dimensional cell/range references with equal element counts. The bounded implementation supports exact matching and forward/reverse linear search, with lazy scalar fallback and `#N/A` when the fallback is omitted. The fixture now includes a successful call with all six arguments explicitly supplied, plus omitted-slot, blank-lookup, duplicate-order, fallback, and error cases.
- **Evidence:** All four source translation routes and both same-language export/reopen routes are covered. The focused profile-5/profile-6 tests passed (28); the full gate passed 3,491 Python tests and all Rust/toolkit targets. The current Rust/WASM build, three worker-client tests, browser typecheck, and all 12 Playwright acceptance tests also passed. Ruff and `git diff --check` passed. The first gate run exposed three old-profile diagnostic regressions; the version guard was corrected before the passing rerun.
- **Boundary and remaining work:** Microsoft documents approximate match modes `-1`/`1`, wildcard mode `2`, binary search modes `2`/`-2`, and multi-cell return arrays. Profile 6 explicitly refuses those modes and does not project worksheet spills. Expected fixture values are independently derived implementation cases, not Excel Desktop observations. No fresh Excel recalculation or no-repair opening was performed.

## Run 27: Formula Lab browser verification and test-port alignment

- **Agent:** Codex, requested by James; October 24, 2026.
- **Change:** The Playwright base URL and its optional static server now use the same validated `SPIKE_PORT` value as `scripts/e2e.sh`. A custom test port previously moved the server but left Playwright pointed at port 4179, so those tests failed before loading the app.
- **Evidence:** `SPIKE_PORT=41883 npm run test:e2e` passed all 12 browser acceptance tests against the static bundle. `bash tools/gate.sh` passed 3,491 Python tests, 148 Rust tests across the core/browser/rounding/limit/number-format targets, toolkit verification, native checks, and whitespace checks; one Rust benchmark was ignored. Cargo still reports the existing `license` plus `license-file` manifest warning. The isolated UI checks establish Forge-only calculation in `not-execute` and `load-only`, while the `univer-default` control confirms that Univer's calculator runs there.
- **Boundary and remaining work:** This verifies only the documented prototype paths. Imported workbook edits still cannot add cells absent from the imported model; formatting and structural operations are blocked; generated-source `INDEX`/`MATCH` and broader XLOOKUP modes are not implemented; array results do not spill into sheet cells; and no MCP host-to-browser bridge exists. No fresh Excel Desktop reopen/recalculation test was run for this Formula Lab output, and the browser tests are not a Railway deployment or formal privacy audit. The default URL selects `not-execute`; `univer-default` is an explicit comparison mode.

## Run 28: Formula Lab product shell and display fidelity

- **Agent:** Perplexity Computer (Builder), requested by James; November 12, 2026.
- **Change:** Web only; no Rust, Python, catalog or fixture file changed, and `schema_version` and `model_version` are unchanged. The browser engine's `snapshot` now carries read-only presentation the model already held: a cell `style` (number format, bold, italic, font color, fill, horizontal alignment, wrap) and a sheet's `columnWidths`. Both fields are optional additions. The Univer view draws them, with `@univerjs/sheets-numfmt` 1.2.0 rendering number formats and `@univerjs/themes` 1.2.0 supplying the theme type (both Apache-2.0). The page around the grid was rebuilt: an app bar, a searchable function reference generated from `catalog/formulas.json` with a note per function in `src/function-notes.ts`, a formula issues panel whose entries select their cell, a preview panel for multi-cell results, Average/Count/Sum for the selection, toast notices, light and dark themes with no workbook data or preference written to browser storage (Univer creates an empty `UniverLocalStorage` IndexedDB database at load; the theme test asserts every store holds zero entries), and a layout that works at 375 px. Refused actions now say what is unavailable in plain words; the command id stays in the audit and the Developer panel. In the modes where Forge calculates, Univer's suggestion list and argument help are replaced with Forge's function list, so the editor no longer suggests functions Forge refuses. Univer's own toolbar and context menu are off.
- **Evidence (branch-local, not accepted-main):** `npm run typecheck`, `npm run check:licenses` and the new `npm run check:functions` (123 notes agree with the catalog's argument counts) pass. `npm run test:e2e` passed all 25 Playwright tests against the production build (the 19 existing tests, updated for the new page, plus display, status bar, functions, array result, theme and narrow screen). `web/forge-engine` `npm test` passed 25 Node tests against a WASM build made from this branch, including a new test that the snapshot carries presentation and column widths. `ruff` passed, and `python/tests/test_project_policy.py` with `python/tests/test_review_tools.py` passed (102 tests). Display expectations come from the fixture's XML (stored value plus format code) and independent arithmetic, not from either engine. Screens were checked by eye in light and dark at 1280 px, 820 px and 375 px.
- **Boundary and remaining work:** The full `tools/gate.sh` was not run on this branch when this entry was written: the diff touches no file the Rust and Python suites compile or read except the documents the two policy test files cover, and the sandbox's disk was shared with a second build. The pull request records any later full run. Correction, same day: that reasoning was wrong. `catalog/capability-matrix.v0.json` records a hash of `web/forge-engine/src/protocol.ts`, which this branch changed, so the first full gate run on the stacked branch failed four tests in `python/tests/test_capability_matrix.py`. The matrix was regenerated with `tools/capability_matrix.py --write` (one hash changed, nothing else). No Excel Desktop observation was made; the display strings are Univer's rendering of the stored format codes, and column widths are an approximation (7 px per character unit). Presentation is read only: borders, row heights, conditional formats and theme colors are not drawn, and formatting commands are refused. Delete, paste and fill remain refused. Array results are previewed in a panel and are not placed into neighboring cells; spill placement, blockers and spill references remain unimplemented and unclaimed. A function outside the catalog leaves its cell blank rather than showing `#NAME?`.

## Run 29: Formula Lab clear, paste and fill

- **Agent:** Perplexity Computer (Builder), requested by James; November 12, 2026.
- **Change:** Delete, Ctrl+C then Ctrl+V, the fill handle, Ctrl+D and Ctrl+R now work in the Formula Lab view. Each is one Forge `set_cells` intent, so one version step and one undo step, and a refusal changes nothing. They write values and formulas, never formats. The browser engine gains one stateless command, `copyFormulas`, backed by a new WASM export `copyFormulasJson` over the existing `toolkit::copy_formula`: it says what a formula becomes when its cell is copied elsewhere, reads no workbook and is not logged. The typed spelling is kept when the toolkit reads the moved text back as the same formula as its own copy, and the toolkit's bracketed text is used otherwise. No Python, catalog or fixture file changed; `schema_version` and `model_version` are unchanged; no Cargo or npm package was added. In the view, a copy made on the page is a snapshot of what Forge held; other clipboard content is pasted as text, read as if typed; a paste lands once at the selection's top left, or repeats when the selection is a whole multiple of the copy; the grid grows to hold a long paste; the limit is 20,000 cells per action. A fill handle drag that Excel would continue as a series (two or more numbers, a date, text ending in a number, a day or month name) is refused rather than copied, per Microsoft's fill and series articles; a single number copies. The page never calls the browser's clipboard read functions. Two faults in Univer 1.2.0's selection drawing are repaired in the adapter: the fill handle replaying a stale drag when clicked, and a formula cell losing its outline and fill handle when it is clicked while another cell is being edited. `tools/gate.sh` now also runs `npm run test:unit` in `web/univer-spike` (plain Node, no packages).
- **Evidence (branch-local, not accepted-main):** `npm run test:e2e` passed all 35 Playwright tests against the production build (the 25 from Run 28, with the refusal test updated, plus ten for clear, paste and fill); the twelve editing and refusal tests also passed twice in a row with `--repeat-each 2`. Repaint median 43.9 ms (gate 100). `npm run test:unit` passed 11 tests of the paste and fill rules. `web/forge-engine` `npm test` passed 30 Node tests against a WASM build made from this branch, including `copyFormulas` against Microsoft's reference table (`=$A$1+A$1+$A1+A1` copied from D3 to F5 is `=$A$1+C$1+$A3+C3`). `npm run typecheck`, `check:licenses` and `check:functions` pass; `cargo fmt --check`, `ruff`, and `python/tests/test_project_policy.py` with `python/tests/test_review_tools.py` (102 tests) pass. Two tests were checked by removing the repair they cover and watching them fail: the stale fill handle test and the outline test. Expected values are Microsoft's published examples or hand arithmetic written in the tests, never an engine's output. Startup size is 8785 KiB raw, 2432 KiB gzip.
- **Boundary and remaining work:** The full `tools/gate.sh` had not run on this branch when this entry was written; the pull request records any later full run. Correction, same day: the first full gate run failed four tests in `python/tests/test_capability_matrix.py`. The matrix records a hash of `web/forge-engine/src/protocol.ts`, and `tools/capability_matrix.py` lists the browser commands by name, so the new `copyFormulas` command stopped the tool. `copyFormulas` is now listed there as a command outside the seven matrix operations (it reads and changes no workbook) and the matrix was regenerated (one hash changed, nothing else). No Excel Desktop observation was made. Repeating a copy over a larger selection, and the tiling order when filling up or left, are Workbook Forge's rules and are not checked against Excel. Double-click fill uses Univer's range rule; the only Microsoft support found for it was a Q&A answer. A formula that would point outside the sheet refuses the whole action where Excel writes `#REF!`. Formulas with array constants, whole-column or whole-row references, defined names, table references or `A1#` cannot be copied. Pasted text such as `1,234`, `12%` or a date stays text, as typing it does. Cut, menu paste, Paste Special, clearing formats, series fill and all formatting edits remain refused. The two selection repairs depend on Univer 1.2.0 internals, one of them on two private fields; their tests fail if an upgrade moves them. Clipboard behavior was tested in headless Chromium only, not in Safari or Firefox.

## Run 30: Formula Lab series fill

- **Agent:** Perplexity Computer (Builder), requested by James; November 12, 2026.
- **Change:** The fill handle in the Formula Lab view now continues three kinds of series instead of refusing them: two or more typed numbers (1, 3 gives 5, 7, 9), text that ends in a whole number (Item1 gives Item2, Item3), and day and month names, short or long (Mon gives Tue; January gives February), which wrap at the end of the list. Dragging up or left runs a series backwards. A single number still copies, and Ctrl+D and Ctrl+R always copy. Each fill is still one Forge `set_cells` intent, so one version step and one undo step. Everything else Excel would continue is refused with a notice that says what is available: dates and times, `Q1 2024`, text numbers with a leading zero (`Item 01`), a line that mixes kinds, a formula or blank among the series cells, a text series that would go below zero, and a lone `May` (also a word). Only `web/univer-spike` source, tests and documents changed; no engine, Python, catalog or fixture file changed; `schema_version` and `model_version` are unchanged; no package was added.
- **Evidence (branch-local, not accepted-main):** `npm run test:e2e` passed all 36 Playwright tests against the production build (the 35 from Run 29, with the series refusal test replaced by a series test, plus one for the date refusal); the twelve editing and refusal tests also passed twice in a row with `--repeat-each 2`. Repaint median 45.9 ms (gate 100). `npm run test:unit` passed 16 tests, five of them new and built on Microsoft's printed examples (1, 2 gives 3, 4, 5; 2, 4 gives 6, 8; 1, 3 gives 5, 7, 9; Jan, Feb; Mon; drag up or left for a decreasing series). `npm run typecheck`, `check:licenses`, `check:functions` and `size` pass; startup size is 8787 KiB raw, 2433 KiB gzip. Expected values are Microsoft's published examples or hand arithmetic written in the tests, never an engine's output.
- **Boundary and remaining work:** No Excel Desktop observation was made. These rules are Workbook Forge's own and are not taken from Microsoft or seen in Excel: three or more unevenly spaced numbers continue along the least-squares line (Microsoft calls the fill a "linear best-fit trend" and states least squares only for the Series command); names wrap around the end of the list; names and text numbers run backwards when dragged up or left; a name keeps the capitals it was typed with. Series numbers are unrounded doubles and may differ from Excel in the last digit. Date and time series, growth series, custom lists and the Auto Fill Options button are not implemented. Tested in headless Chromium only.

## Run 31: Formula Lab General number display

- **Agent:** Perplexity Computer (Builder), requested by James; November 12, 2026.
- **Change:** In the Formula Lab view, a cell with no number format whose number is too long for its column is now drawn with its decimals rounded to what fits, as Microsoft describes Excel's General format, instead of in scientific notation. In a default 88 px column 0.08663094803653162 was drawn as 8.6631E-02 and -2683.3114976001525 as -2.68E+03; they are now drawn as 0.0866309 and -2683.3115. Scientific notation is kept for a whole-number part of 12 or more digits (123456789012 is 1.23457E+11, or a shorter mantissa in a narrow column), for a whole-number part that does not fit, and for a number below 0.001 when it shows more digits; number signs still fill a cell in which nothing fits. Only the drawn text changes: the number Forge holds, Univer's raw value, the formula bar, a copy and the export are untouched, and cells with a number format of their own are drawn as before. The scientific notation came from Univer's renderer (`SpreadsheetSkeleton._applyNumberDisplay` in `@univerjs/engine-render` 1.2.0), not from the adapter. Univer has no setting or public hook at that step, so `src/general-display.ts` wraps that private method and `src/general-number.ts` holds the rule as a pure function. Only `web/univer-spike` source, tests and documents changed, with one sentence each in `web/README.md` and `CONTEXT.md`; no engine, Python, catalog or fixture file changed; `schema_version` and `model_version` are unchanged; no package was added and nothing in `node_modules` is patched.
- **Evidence (branch-local, not accepted-main):** `npm run test:e2e` passed all 39 Playwright tests against the production build (the 36 from Run 30 plus three for General numbers, which record the text the grid canvas is asked to draw). Repaint median 45.6 ms (gate 100). `npm run test:unit` passed 29 tests, 13 of them new, built on Microsoft's printed example (25.76 shows as 26), the 12-digit and 11-character limits Microsoft publishes, Arial's published character widths and rounding worked by hand. The three browser tests were checked by taking the drawing rule out and watching all three fail. `npm run typecheck`, `check:licenses`, `check:functions` and `size` pass; the main script grows by 3 KiB raw and 2 KiB gzip. `ruff` passed, and `python/tests/test_capability_matrix.py`, `python/tests/test_project_policy.py` and `python/tests/test_review_tools.py` passed (115 tests). Expected values are Microsoft's published examples, hand arithmetic or a stated rule of this project, never Univer's or an engine's output.
- **Boundary and remaining work:** No Excel Desktop observation was made, and the full `tools/gate.sh` was not run on this branch. These parts of the rule are Workbook Forge's own and are not taken from Microsoft or seen in Excel: a number that fits is drawn as typed even beyond 11 characters (the Office Open XML notes Microsoft prints cap General at 11 characters at any width, so by their text a wide column would show 2683.311498 where this view shows 2683.3114976); "12 or more digits" is read as digits of the whole-number part; "fits" is the text plus one digit of clearance within the column less 2 px of padding each side, which is Univer's test and can differ from Excel by a character or two for the same nominal width; rounding is half away from zero on the decimal digits; a tie between decimal and scientific notation stays decimal; a small number with no room is drawn as 0 without a minus sign; and the count of number signs. The hook depends on a private method of Univer 1.2.0; its test fails if an upgrade moves it, and the view then falls back to Univer's drawing. Two things found on the way are older than this change and were left alone: Univer's formula bar and the text it copies for other programs show a General number trimmed to 12 to 15 significant digits (0.0866309480365 for 0.08663094803653162), and `divergence()` reports a "displayed" difference for every General number with more than 12 significant digits, `=1/3` included, although the raw value matches Forge. The view still cannot resize a column, so the narrow-column test narrows one with Univer's own column-width change. Tested in headless Chromium only, with the system font that stands in for Arial.
- **Correction (November 12, 2026, second commit on the branch):** The entry above is left as written; one of its rules was wrong and is replaced. It drew a number as typed whenever it fitted, even beyond 11 characters, following the owner's brief. The Office Open XML notes Microsoft prints cap General at 11 characters, not counting a minus sign, at any width, and the owner ruled that the primary source outranks the brief. The cap now applies everywhere: in a wide column 2683.3114976001525 is drawn as 2683.311498, 0.08663094803653162 as 0.086630948, 0.0000123456789 as 1.23457E-05 and `=PI()` as 3.141592654; 12345678901 is still drawn in full and 123456789012 as 1.23457E+11. "As typed beyond 11 characters" is therefore no longer one of Workbook Forge's own rules. Each of those texts was worked by hand from the standard's wording. Two points of that wording are settled by a choice of this project and are listed in the spec: the standard says a number with too many digits "shall be truncated" (which would give 2683.311497 and 3.141592653) where Microsoft's Support page says it "rounds" (25.76 shows as 26), and rounding is followed; and the standard does not say how the "exponent" in "less than -3" is counted, though 0.0000123456789 is 1.23457E-05 on either reading. The same commit rounds the number the cell holds instead of the number Univer shows: Univer trims 1.23456789049999 to 1.2345678905, which then rounded up to 1.234567891 where the number itself rounds to 1.23456789. Evidence for the second commit (branch-local, not accepted-main): `npm run test:e2e` passed all 39 Playwright tests (the wide-column test now asserts the 11-character texts and fails when the rounding is put back on Univer's shown number), repaint median 43.8 ms (gate 100); `npm run test:unit` passed 30 tests, 14 of them for General numbers; `npm run typecheck`, `check:licenses`, `check:functions` and `size` pass, with the startup size unchanged from the first commit; `ruff` passed and the three Python test files passed (115 tests). No Excel Desktop observation was made.

## Run 32: Formula Lab touch and phone use

- **Agent:** Perplexity Computer (Builder), requested by James; November 12, 2026.
- **Change:** Two commits on `builder/mobile-touch`, web only. The first is a data loss fix that also affects mouse and keyboard users: editing a cell in place (a double click, F2 or a double tap, then added characters) emptied the cell, because Univer 1.2.0 sends such an entry as rich text with a null value and the adapter read only the value; an entry of two lines (Alt+Enter) arrived the same way. The adapter now reads the text as typed, keeps a line feed between lines, and keeps a cell that holds forced text (`007` entered with a leading apostrophe) as text when it is edited in place, a rule that is Workbook Forge's own. The second makes the view usable with a finger, following the owner's request that a tap should not open the keyboard and that the page should not jump in size. On a touch device a tap selects a cell while Univer's focused hidden editor carries `inputmode="none"`; typing starts from a double tap, a new Edit button in the formula bar row, or a tap in the formula bar, each of which sets `inputmode="text"` and focuses inside the tap's handler; Enter, the check mark and the X end it and restore `none`. Text that takes the focus is 16 px on touch, and pinch zoom of the page is not disabled. The viewport meta gains `interactive-widget=resizes-content`, and the shell is sized to `visualViewport` so the formula bar and the cell being edited stay in the visible area, with the app bar and status bar hidden while typing in under 520 px. A swipe scrolls the grid with a short glide (Univer's desktop plugins dragged a selection instead), a held finger selects a range, and two fingers zoom the grid. Under `(pointer: coarse)` the shell's controls are at least 44 by 44 px with 8 px between them; row heights and column widths are not changed and the default grid zoom stays 100 percent (`TOUCH_DEFAULT_ZOOM`). Sizes and the Edit button follow `(pointer: coarse)`; `inputmode` follows the last pointer used, so a laptop with a touch screen and a mouse keeps working. Univer 1.2.0's separate mobile plugins were examined and not used: they replace the whole interface, must be chosen when Univer is created, and offer actions Forge refuses. The work is in `src/touch.ts`, one section of `src/shell.css`, `src/main.ts`, `index.html` and `src/adapter.ts`, with tests and documents, and one sentence each in `web/README.md` and `CONTEXT.md`; no engine, Python, catalog or fixture file changed; `schema_version` and `model_version` are unchanged; no package was added and nothing in `node_modules` is patched.
- **Evidence (branch-local, not accepted-main):** `npm run test:e2e` passed all 51 Playwright tests against the production build: the 39 from Run 31 unchanged, one for editing in place, ten in a touch context and one asserting that a mouse context is unchanged. Repaint median 45.1 ms (gate 100). The first commit alone passed 40. `npm run test:unit` passed 30 tests, none new (the adapter imports Univer and has no unit tests). `npm run typecheck`, `check:licenses`, `check:functions` and `size` pass; the main script is 6099 KiB raw against 6088 recorded at Run 31 and the main CSS 127 KiB against 123. `ruff` passed, and `python/tests/test_capability_matrix.py`, `python/tests/test_project_policy.py` and `python/tests/test_review_tools.py` passed (115 tests). Each repair was taken out of the build in turn and the tests run: without the adapter change the editing in place test fails at its first step; without the `inputmode` painting six touch tests fail (tap, double tap, Edit, formula bar, swipe, last pointer); without the visual viewport sizing both keyboard layout tests fail; without the finger layer on the grid four fail (double tap, the iOS style layout, swipe, long press and pinch); without the 16 px rule two fail (tap, formula bar); without the editor repositioning the Android style layout test fails. What was emulated: headless Chromium in a Playwright context with `hasTouch` and `isMobile` at 390 by 664 (375 by 667 for sizes); taps from `page.touchscreen.tap`; swipes, holds and pinches from CDP `Input.dispatchTouchEvent`; a keyboard as iOS reports it by replacing `visualViewport.height` with half the page height and dispatching `resize`; a keyboard as Chrome on Android reports it by making the window half as tall; typing from Playwright's keyboard, which the page sees as a hardware keyboard. Expected values are hand arithmetic. Platform claims are quoted with their URLs in the spec from the HTML standard, MDN, Chrome for Developers, Apple's documentation and the WebKit source.
- **Boundary and remaining work:** No phone was used. Headless Chromium has no on-screen keyboard and is not Safari, so none of this is verified: that `inputmode="none"` keeps an iPhone or Android keyboard closed after a tap and on load; that the keyboard opens from each of the three routes on iOS, where the focus call follows a blur of an element that was already focused; that it closes after Enter, the check mark and the X; that Safari does not zoom now that the editors are 16 px; what Enter does on an Android keyboard that reports key code 229; predictive text, autocorrect and dictation; iOS's real visual viewport reports and the layout while the keyboard animates; that Chrome on Android honours `interactive-widget=resizes-content` as emulated; the feel of the glide; double tap timing with a finger; tablets with a hardware keyboard, and a pen. `web/univer-spike/FLOWS.md` has a numbered check list for iPhone Safari and Android Chrome. No primary source in words was found for two iOS rules: the 16 px zoom threshold is quoted from the WebKit source code, and the rule that a keyboard opens only from a focus made inside a user gesture is quoted from Apple's page for the older `UIWebView`. Limits: the formula bar's drawn text stays about 14.7 px on touch because Univer draws it on a canvas (the brief asked for 16 px; the two ways to change it are in the spec and neither was done); a phone held sideways shows about five rows when nothing is being typed; column and row resizing and the sheet tab menu have no touch gesture; while typing, the cell editor follows a scroll only while its whole cell is in view. The touch layer depends on private parts of Univer 1.2.0 (the ids of its two hidden editors, the grid canvas id, the formula bar's `data-u-comp` names, the `sheet.operation.set-cell-edit-visible` operation); the first touch test asserts they were found. Two faults of Univer 1.2.0 found on the way also happen with a mouse on the build before this change: Escape after the `fx` button throws `n.getActiveSheet is not a function` inside Univer (left alone; the edit still closes), and the X and check mark colors are swapped in the dark theme (corrected on touch only, so that the mouse layout is unchanged). The full `tools/gate.sh` was not run on this branch.

## Run 33: Formula Lab review follow-ups

- **Agent:** Perplexity Computer (Builder), requested by James; November 12, 2026.
- **Change:** Four findings from a review of the Formula Lab view, one commit each on `builder/review-followups-web`, followed by two corrections from a second review of the branch (described at the end of this paragraph). (1) A text paste is now checked against the 20,000 cell limit before any cell is built. The clipboard text was first padded into a full rectangle, so one row of 20,000 cells followed by 20,000 one-cell rows (60,000 characters) asked for 400,020,000 cells and the tab ran out of memory before the limit was read. Rows are now kept as written, the width is the longest row, and a cell a short row does not reach is written as empty. (2) A copy pressed while an earlier change is still on its way to Forge and back is refused with a notice. Before, Delete followed at once by Ctrl+C and a paste brought the deleted cells back, because the copy read cells the view had not yet cleared. Refusing was chosen over taking the copy later in the edit queue: Univer writes its own, equally old, cells to the system clipboard, and a clipboard write cannot wait for the change because browsers allow it only during the key press. (3) On a tablet whose page shrinks for its keyboard but stays 520 px or taller, the cell being edited is brought back into view; the layout step compared only whether something was covered and whether the compact mode switched, and neither moves in that case, so it now compares the visible size as well. (4) A workbook saved with the 1904 date system shows its dates counted from January 1, 1904. The snapshot carries an optional `date1904: true`, read from a new WASM export `usesDate1904` over a new `ImportedWorkbook::uses_date1904`, and the adapter creates the Univer workbook with its 1904 date system. Stored serials are not converted. This is the only Rust change (an accessor, the export and one test); no evaluator, Python, catalog function or fixture file changed; `schema_version` and `model_version` are unchanged because the field is outside the workbook model, as the Text layouts are; no package was added. `catalog/capability-matrix.v0.json` was regenerated for the new hash of `web/forge-engine/src/protocol.ts` (one hash changed, nothing else). Corrections from the second review: (a) the size comparison added for (3) also fired when a desktop window was resized with a mouse while a cell was open, so the cell is brought back only when the last pointer was a finger or part of the page is covered, and a mouse resize is left to Univer as before; (b) copying text selected while a cell is being edited, in the cell or in the formula bar, was refused by (2) while a change was pending, and without a pending change it was recorded as a copy of the whole cell, so a paste wrote the cell and not the selected characters. The check meant to leave editor copies alone looked at the focused unit, which stays the workbook while a cell is edited, so it never applied (this part is older than this branch). The adapter now asks whether the editor is open; an editor copy is neither refused nor recorded.
- **Evidence (branch-local, not accepted-main):** Each finding was reproduced by a test that fails on the code without its fix and passes with it. (1) Before the fix the unit run ended in "JavaScript heap out of memory" on the reviewer's input and `Math.max(...)` threw "Maximum call stack size exceeded" at 200,000 rows; with the fix removed the browser test crashes its tab. (2) Before the fix the paste four rows down wrote `=A5*2` and `=B5+5`, the deleted formulas moved with the copy. (3) Before the fix the edited cell stayed with its bottom edge at 852 px in a 600 px window. (4) Before the fix `fixtures/corpus/op_1904_dates.xlsx` showed 2017-05-31 for 42886; it now shows 2021-06-01, and `xw_1904_dates.xlsx` shows 2022-05-17 for 43236; with the adapter line taken out again the test shows 2017-05-31, and with the engine line taken out the engine test fails. Microsoft, "Date systems in Excel" (https://support.microsoft.com/en-us/office/date-systems-in-excel-e7fe7167-48a9-4b96-bb53-5612a800b487): "In the 1904 date system, dates are calculated by using January 1, 1904, as a starting point. When you enter a date, it is converted into a serial number that represents the number of days elapsed since January 1, 1904. For example, if you enter July 5, 2011, Excel converts the date to the serial number 39267." and "The difference between the two date systems is 1,462 days." By hand: 1904 to 2020 is 117 years with 30 leap days, 42,735 days, so serial 42735 is 2021-01-01; 42886 less 42735 is 151, the days of January to May 2021, so 2021-06-01; 43236 is 136 days into 2022, so 2022-05-17. For (b), with the adapter change taken out the new test fails at its first check: selecting the last two letters of "hello" in the editor, copying and pasting wrote "hello", not "lo". `npm run test:e2e` passed all 56 Playwright tests against the production build (the 51 from Run 32, one per finding and one for the editor copy), repaint median 43.0 ms (gate 100). `npm run test:unit` passed 32 tests (30 before, with the clipboard test replaced by three). `web/forge-engine` `npm test` passed 31 Node tests against a WASM build made from this branch, one of them new. `cargo test --locked --lib date` passed 6 tests, one of them new; `cargo fmt --check` passed. `npm run typecheck`, `check:licenses`, `check:functions` and `size` pass; startup size is 8868 KiB raw, 2461 KiB gzip. `ruff` passed, and `python/tests/test_capability_matrix.py`, `python/tests/test_project_policy.py` and `python/tests/test_review_tools.py` passed (115 tests). Expected values are Microsoft's published examples, hand arithmetic or a stated rule of this project, never Univer's or an engine's output.
- **Boundary and remaining work:** No Excel Desktop observation was made, and no phone or tablet was used. The full `tools/gate.sh` passed on the branch before correction (b) (commit `aab6a0b`, 5,115 Python tests); this entry cannot name a run on the commit that contains it, so the pull request records the full run on the final head. Still open after the second review, all older than this branch: Ctrl+Z pressed inside the cell editor is sent to Forge as an undo (the same focused-unit check); a copy pressed while a workbook is still loading is not refused; the page allows 20,000 cells in one paste while the engine refuses more than 10,000 edits in one batch, with a technical notice; and on a touch device whose last pointer was a mouse, the tablet keyboard case in (3) does not bring the cell back. The WASM-side export has no `wasm_bindgen_test`; it is covered through the built WASM by the engine and browser tests. The tablet case was emulated in headless Chromium by making the window shorter, with typing from Playwright's keyboard; whether Chrome on Android resizes the page this way on a real tablet is not verified. The copy refusal means a copy pressed within one worker round trip of a change (normally a few milliseconds) must be pressed again; clipboard behavior was tested in headless Chromium only. Seen with the 1904 fixtures and older than this change: formulas in a 1904 workbook are not calculated, so the cell is empty and Formula issues lists it; Download is refused with a notice while such a formula exists; and a typed date is kept as text in either date system, so editing a date cell in place and changing a digit turns it into text. A 1904 workbook that Excel itself shows was not compared. `docs/specs/proposed/08-meaning-ownership-map.md` lists the snapshot's fields as of its own date and was left as written.
