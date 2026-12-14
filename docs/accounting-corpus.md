# Accounting workload corpus

Development-only generator under [`tools/accounting_corpus/`](../tools/accounting_corpus/).
It builds **seeded, fully synthetic** `.xlsx` workbooks (no taxpayer data) plus a
JSON sidecar of known inputs, independently calculated expected results,
reconciliation invariants, and expected edit effects.

Ground truth is plain Python arithmetic inside the generator. Expected values are
**never** taken from the Python or Rust engines.

The package is importable (`import tools.accounting_corpus`) so a later benchmark
suite can reuse the same fixtures without owning generation. This tree does not
modify `tools/bench`. The Excel Desktop observation harness
([`docs/excel-desktop-harness.md`](excel-desktop-harness.md)) reuses corpus
fixtures (and bench smoke workbooks) when Jim records local Excel receipts.

## Workloads

| Scenario | Sheet focus | Invariants (examples) |
| --- | --- | --- |
| `trial_balance` | Debit/credit trial balance | Debits equal credits |
| `general_ledger` | Journal lines + `SUMIF` summary | Summary totals match GL |
| `book_to_tax` | Permanent/temporary differences | Taxable = book + diffs; kinds partition rows |
| `fixed_assets` | `SLN` / `DDB` depreciation | NBV = cost − SLN accum |
| `partnership` | Ownership + special allocations | Interests sum to 100%; allocations sum to profit |
| `state_apportionment` | Property/payroll/sales factors | Average factors in \[0, 1\] |
| `deferred_tax` | DTA/DTL rollforward | Ending = begin + originating − reversing |
| `consolidation` | Intercompany eliminations | Combined − elims = consolidated |
| `forecast` | Growth chain + upside sensitivity | Upside revenue exceeds base when shock \> 0 |
| `cash_flow` | Op/inv/fin + `NPV` | Ending cash = opening + net CF |
| `lookup_tables` | Exact `VLOOKUP` / `XLOOKUP` / `MATCH` / `INDEX` / `SUMIF` / `COUNTIFS` | Probe lookups match table amounts; edit moves first-key probes |

## Size presets

| Preset | Target populated cells | Notes |
| --- | ---: | --- |
| `1k` | 1,000 | Default for tests |
| `10k` | 10,000 | Local stress |
| `50k` | 50,000 | Large local runs |
| `100k` | 100,000 | Large local runs |
| `250k` | 250,000 | Scale suite |
| `500k` | 500,000 | Scale suite |
| `1m` | 1,000,000 | Engines' `MAX_WORKBOOK_CELLS` production cap |

Generated artifacts default to `fixtures/accounting_corpus/` (gitignored). Do not
commit large generated files.

```sh
python -m tools.accounting_corpus --out fixtures/accounting_corpus --preset 1k
python -m tools.accounting_corpus --scenario trial_balance --preset 100k --document-only
```

Each fixture writes:

- `{scenario}_{preset}.xlsx` — workbook (unless `--document-only`)
- `{scenario}_{preset}.json` — sidecar oracle
- `{scenario}_{preset}.document.json` — toolkit document for engine reload / bench import
- `MANIFEST.json` — batch manifest when generating many fixtures

## Sidecar contract (`accounting-corpus-sidecar.v1`)

- `inputs` — authored cell values
- `expected` — formula results from independent Python arithmetic
- `invariants` — reconciliation checks (equality, flags, partitions)
- `edit_effects` — change input X; cells Y/Z become V
- `functions_used` — names asserted against `catalog/formulas.json` dual-engine status
- `expected_source` — states that engines are not the oracle

## Coverage findings

Measured on 2026-12-14 (America/New_York) with the corpus generator in this
change. Small (`1k`) presets were generated, loaded, calculated, checked against
sidecar expected values and invariants, and edit effects were applied on both
engines after building `workbook_forge._native` (rustc/cargo 1.100.1).

| Scenario | Backend | % formulas evaluated | Calc accuracy vs expected | Invariants | Edit effects | Notes |
| --- | --- | ---: | ---: | --- | --- | --- |
| trial_balance | python | 100% | 100% | pass | pass | `SUM`, `IF`, `ABS` |
| trial_balance | rust | 100% | 100% | pass | pass | same |
| general_ledger | python | 100% | 100% | pass | pass | `SUMIF` account rolls |
| general_ledger | rust | 100% | 100% | pass | pass | same |
| book_to_tax | python | 100% | 100% | pass | pass | `SUMIF` / `COUNTIF` |
| book_to_tax | rust | 100% | 100% | pass | pass | same |
| fixed_assets | python | 100% | 100% | pass | pass | `SLN`, `DDB` |
| fixed_assets | rust | 100% | 100% | pass | pass | same |
| partnership | python | 100% | 100% | pass | pass | shares ≥ 0 and sum to 1 |
| partnership | rust | 100% | 100% | pass | pass | same |
| state_apportionment | python | 100% | 100% | pass | pass | `AVERAGE` factors |
| state_apportionment | rust | 100% | 100% | pass | pass | same |
| deferred_tax | python | 100% | 100% | pass | pass | rollforward identity |
| deferred_tax | rust | 100% | 100% | pass | pass | same |
| consolidation | python | 100% | 100% | pass | pass | elim bridge |
| consolidation | rust | 100% | 100% | pass | pass | same |
| forecast | python | 100% | 100% | pass | pass | `POWER`, `STDEV.P`; ≤600 periods/stream |
| forecast | rust | 100% | 100% | pass | pass | same |
| cash_flow | python | 100% | 100% | pass | pass | iterative `NPV`; ≤600 periods/stream |
| cash_flow | rust | 100% | 100% | pass | pass | same |

No formula failures were observed on either engine for the `1k` corpus. Large
presets (`10k`/`50k`/`100k`) stay within the 100 000-cell cap: `forecast` and
`cash_flow` add parallel streams (≤600 periods each) with float64-safe growth /
iterative NPV instead of a single huge exponential series. Document-only builds
for every scenario×large-preset×seed matrix are covered by
`test_large_presets_build_within_cap`.

### Wanted but unsupported functions

These would help some accounting layouts. They are **not** implemented by this
corpus (and must not be added to engines from this change). Workarounds are what
the fixtures use today.

| Function | Wanted for | Workaround in corpus |
| --- | --- | --- |
| `INDIRECT` | Dynamic consolidation refs | Fixed sheet-qualified ranges |
| `TRANSPOSE` | Allocation matrices | Explicit transposed layout |
| `MMULT` | Multi-factor matrices | Column arithmetic + `AVERAGE` / `SUMPRODUCT` |
| `MINVERSE` | Linear allocation solves | Closed-form percentage shares + `SUM` checks |
| `LOOKUP` | Legacy approximate lookup | `VLOOKUP` / `XLOOKUP` / `INDEX`+`MATCH` (supported; unused here) |
| `FORECAST` | Statistical revenue forecast | `POWER` growth chains |
| `TREND` | Linear projections | Authored slope-style growth inputs |
| `GROWTH` | Exponential projections | `POWER` / successive factors |
| `LINEST` | Regression sensitivity | Authored coefficients; `STDEV.P` for dispersion |
| `PERCENTILE` / `QUARTILE` | Stress bands | Authored cutoffs / `SMALL`/`LARGE` if needed |
| `STDEV` / `VAR` | Compatibility aliases | `STDEV.P` / `STDEV.S` / `VAR.P` / `VAR.S` |
| `CORREL` / `COVAR` | Joint driver shocks | One-assumption sensitivity cases |

## Tests

`python/tests/test_accounting_corpus.py` generates `1k` fixtures for every
scenario, evaluates the Python engine (and Rust when `_native` is importable),
and asserts 100% evaluation, accuracy, invariants, and edit effects. It also
builds every scenario at `10k`/`50k`/`100k` for seeds `(1, 2, 7, 42, 99)`
(document-only) and checks the cell cap, finite expected values, and invariants.

## Constraints

- No secrets, home paths, or real taxpayer data
- Permissive-license dependencies only (generator uses the in-tree toolkit writer)
- No `schema_version` / `model_version` bump
- No engine behavior changes
