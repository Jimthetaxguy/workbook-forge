# Shared numeric kernels

Workbook Forge keeps independent Python and Rust evaluators. Shared *helpers*
inside each language remove copy-paste within that engine; neither engine calls
the other. Expected fixture values still come only from Microsoft docs,
published tables, or hand arithmetic — never from either engine.

## Where families live

| Family | Python | Rust | Used by |
| --- | --- | --- | --- |
| Left-to-right scalar error precedence | `_scalar_arguments` / `_number_arguments` (+ `_with_omitted`) in `__init__.py` | `scalar_arguments` / `number_arguments` (+ `_with_omitted`) in `worksheet_functions.rs` | Scalar math; TVM / IPMT / PPMT / CUM*; coupon; NPER / depreciation / VDB; WORKDAY* scalar slots |
| Positional text/date (`LEFT`…`EOMONTH`) | `_positional_text_date_call` in `worksheet_functions.py` (gate stays in `_function`) | `positional_text_date_call` in `worksheet_functions.rs` (gate stays in `lib.rs`) | Text + date positionals after eager flatten |
| Text extract (`TEXTBEFORE`/`TEXTAFTER`) + delimiter matches | `_text_extract_call` / `_text_delimiter_matches` in `worksheet_functions.py` (gate stays in `_eval`; TEXTSPLIT calls delimiter helper) | `text_extract` / `text_delimiter_matches` in `worksheet_functions.rs` (gate stays in `eval_call`; TEXTSPLIT calls delimiter helper) | `TEXTBEFORE`/`TEXTAFTER`; TEXTSPLIT delimiter scan |
| MOD / QUOTIENT | `_mod_quotient_call` in `worksheet_functions.py` (arity / first-error / flatten stay in `_function`) | `mod_quotient_call` in `worksheet_functions.rs` (arity / first-error / flatten stay in `eval_call`) | `MOD`, `QUOTIENT` |
| Bounded join kernel | `_join_text_bounded` / `_text_join_concat_call` in `worksheet_functions.py` (arity / first-error / flatten stay in `_function`; `&` stays in `__init__.py` and calls the kernel) | `join_values_bounded` / `textjoin_call` / `concat_call` in `worksheet_functions.rs` (arity / first-error / flatten stay in `eval_call`; `&` stays in `lib.rs` and calls the kernel) | `TEXTJOIN`, `CONCAT`, `CONCATENATE`, `&` |
| SUM-like number flatten | `_collect_numbers` in `worksheet_functions.py` | `collect_numbers` in `worksheet_functions.rs` | Aggregates, `PERCENTOF`, cash flows |
| A-coercion flatten | `_collect_a_numbers` (`text_in_ref="skip"`\|`"zero"`) | `collect_a_numbers` (`TextInRef::Skip`\|`Zero`) | `MAXA` / `MINA` / `STDEV*A` / `VAR*A` (`skip`); `AVERAGEA` (`zero`) |
| Reference-only numbers | `_collect_reference_numbers` | `collect_reference_numbers` | Percentile / rank / regression inputs |
| Variance / stdev | `_variance_or_stdev` | `variance_or_stdev` | `SUBTOTAL` / `AGGREGATE` cores, `STDEV*` / `VAR*` / `*A`, `DSTDEV*` / `DVAR*`; `DEVSQ` / `SKEW` / `SKEW.P` / `KURT` / `Z.TEST` use `delta * delta` in their descriptive / hypothesis arms (not the shared helper); `Z.TEST` rejects a non-finite implied sample variance with `#NUM!`, matching `_variance_or_stdev` |
| Day-count / coupon | `_security_day_count`, `_coupon_period_days`, `_coupon_days_bs`, `_optional_basis`, plus worksheet `DAYS360`/`YEARFRAC`/`COUP*` dispatch (`_day_count_coupon_call`) and private `_coupon_schedule` / `_days360_serials` / `_yearfrac_actual_actual` | Same kernels plus `day_count_call` / `coupon_call` and private schedule/serial helpers in `worksheet_functions.rs` | Discount / maturity / PRICE / YIELD / `ODDF*` / `ODDL*` / ACCRINT; worksheet `COUPDAYBS` / `COUPDAYS` / `COUP*` period arms; `YEARFRAC` basis 1 segmented Actual/Actual in `worksheet_functions` (other bases via `security_day_count`); entry `_function` / `eval_call` only route by name |
| Yield Newton | `_newton_yield` (+ thin `_yield_newton` / `_oddf_yield_newton`) | `newton_yield` (+ thin `yield_newton` / `oddf_yield_newton`) | `YIELD`, `ODDFYIELD` |
| ERF / incomplete gamma / beta | `_special_erf` … `_betai`, `_binom_pmf` | `special_erf` … `betai`, `binom_pmf` | Stat distributions, ERF, `BINOM.DIST` / `BINOM.INV` |
| Bessel I / K / Y | `_bessel_*` next to ERF | `bessel_*` next to ERF | `BESSELI`, `BESSELK`, `BESSELY` |
| Inverse monotone | `_inv_monotone` | `inv_monotone` | `*INV` distributions |
| Complex parse/format | `_parse_complex` … `_complex_div`, `_excel_general_number` | `parse_complex` … `complex_div`, `excel_general_number` | `IM*` (reciprocal trig shares one sin/cos pair), `VALUETOTEXT` General digits |
| Excel-regex profile | `_regex_call` / `_compile_excel_regex` in `worksheet_functions.py` | `regex_call` / `compile_excel_regex` in `worksheet_functions.rs` (`regex` crate) | `REGEXTEST` / `REGEXEXTRACT` / `REGEXREPLACE` (shared subset, not full PCRE) |
| Twos-complement base | `_parse_twos_complement` … | `parse_twos_complement` … | `BIN2*` / `DEC2*` / `HEX2*` / `OCT2*` |
| CONVERT units | `_init_convert_units` | `convert_units` | `CONVERT` |
| Matrix | `_numeric_matrix` … `_matrix_inverse` | `numeric_matrix` … `matrix_inverse` | `MMULT` / `MINVERSE` / `MDETERM` / `MUNIT` |
| Regression | `_regression_parts`, `_fit_line`, `_fit_multiple` | `regression_parts`, `fit_line`, `fit_multiple` | `SLOPE`… / `LINEST`/`LOGEST` (multi-x) / `TREND` / `GROWTH` |

Language-construct evaluation (lazy `IF` family, `LET` name bindings) lives in
`python/workbook_forge/__init__.py` and `rust/src/lib.rs`, not in the worksheet
helper module.

- **Dispatch registry (Rank 13):** table-keyed worksheet families route through
  `_FAMILY_DISPATCH` in Python `_eval` and `family_handler` in Rust `eval_call`.
  Early array/lazy/REGEX/`TEXTBEFORE`/`TEXTAFTER` arms stay explicit; extract
  kernels live in `worksheet_functions.*`.

## How to add a function to both engines

1. Implement the kernel in `python/workbook_forge/worksheet_functions.py` and
   `rust/src/worksheet_functions.rs` (or the `__init__.py` / `lib.rs` specials
   path when arguments must stay lazy, as with `LET` / `IF`).
2. Register the name in both language dispatch maps (`_FAMILY_DISPATCH` /
   `family_handler`, or the explicit early/lazy arm when required); add the name
   to `rust/src/toolkit.rs` `SUPPORTED_FUNCTIONS`.
3. Add a `catalog/formulas.json` function row + `semantic_specs` entry and a
   Microsoft (or independent) `sources` record.
4. Append shared cases to `fixtures/formula-cases.jsonl`. Expected values must
   cite Microsoft pages, published tables, or hand arithmetic — never an engine
   dump. Prefer `ROUND(...)` when pinning printed digits.
5. Refresh projections: `python tools/sync_extraction_catalog.py --write`,
   `python tools/compiler_coverage.py --output catalog/compiler-coverage.v1.json`
   (needs the release `compiler_roundtrip` example), 
   `python tools/capability_matrix.py --write`, and
   `python tools/insights_audit.py --write`.
6. Note the function in `web/univer-spike/src/function-notes.ts`.
7. Update counts in `README.md`, `CONTEXT.md`, and prepend
   `docs/run-history.md`.
8. If the name was listed in `tools/compiler_coverage.py`
   `_UNSUPPORTED_BY_NAME`, remove it (or keep a precise reason if it stays
   catalog-only).
9. Run `bash tools/gate.sh` and paste the results in the PR. Do not bump
   `schema_version` or `model_version` without approval.

## Parity workflow

- Shared fixtures drive both engines (`python/tests/test_evaluate.py` and the
  Rust corpus path).
- `tools/verify_toolkit.sh` (part of the gate) compares both engines on the
  shared corpus after the native bridge is built.
- A catalog function is `conformance-tested` only when both languages have
  status and at least one shared fixture names it.
- Dual-engine agreement alone is never Excel evidence; see
  `docs/evidence-grades.md`.
