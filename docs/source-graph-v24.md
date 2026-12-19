# Source graph profile 24: XLOOKUP approx / wildcard modes

Profile 24 extends the versioned generated-source dialect by widening XLOOKUP
`match_mode` while leaving profiles 2–23 unchanged (including profile 6's
exact-linear dialect). The packaged `workbook-forge-compile` command defaults
to `graph-v27` after profile 27; pass `--profile graph-v24` for this dialect.
The compatibility launcher `tools/source_compiler.py` keeps its numeric-v1
default. The Python library's `compile_workbook()` API still selects graph-v2
unless `version=24` is supplied. Current tip:
[source profile 27](source-graph-v27.md).

## Source runtime version matrix

Each profile embeds an independent stdlib runtime template. Profiles are
additive and frozen once shipped; prefer a new profile over editing an older
template. Profiles 3–24 are stored as unified diffs layered on profile 2 and
assembled by `source_graph.template`.

| Profile | Python template | Rust template | Doc | Notable dialect |
| --- | --- | --- | --- | --- |
| 2 | `source_runtime_v2.py` | `source_runtime_v2.rs` | [source-graph-v2.md](source-graph-v2.md) | SUM, scalar arithmetic, references |
| 3 | `source_runtime_v3.py.udiff` | `source_runtime_v3.rs.udiff` | [source-graph-v3.md](source-graph-v3.md) | Multi-sheet, lazy IF/IFERROR |
| 4 | `source_runtime_v4.py.udiff` | `source_runtime_v4.rs.udiff` | [source-graph-v4.md](source-graph-v4.md) | Comparisons |
| 5 | `source_runtime_v5.py.udiff` | `source_runtime_v5.rs.udiff` | [source-graph-v5.md](source-graph-v5.md) | AVERAGE |
| 6 | `source_runtime_v6.py.udiff` | `source_runtime_v6.rs.udiff` | [source-graph-v6.md](source-graph-v6.md) | Bounded XLOOKUP (exact-linear) |
| 7 | `source_runtime_v7.py.udiff` | `source_runtime_v7.rs.udiff` | [source-graph-v7.md](source-graph-v7.md) | Scalar ABS |
| 8 | `source_runtime_v8.py.udiff` | `source_runtime_v8.rs.udiff` | [source-graph-v8.md](source-graph-v8.md) | Scalar SIGN |
| 9 | `source_runtime_v9.py.udiff` | `source_runtime_v9.rs.udiff` | [source-graph-v9.md](source-graph-v9.md) | Scalar SQRT |
| 10 | `source_runtime_v10.py.udiff` | `source_runtime_v10.rs.udiff` | [source-graph-v10.md](source-graph-v10.md) | Scalar LOG10 |
| 11 | `source_runtime_v11.py.udiff` | `source_runtime_v11.rs.udiff` | [source-graph-v11.md](source-graph-v11.md) | Scalar INT |
| 12 | `source_runtime_v12.py.udiff` | `source_runtime_v12.rs.udiff` | [source-graph-v12.md](source-graph-v12.md) | Scalar LN |
| 13 | `source_runtime_v13.py.udiff` | `source_runtime_v13.rs.udiff` | [source-graph-v13.md](source-graph-v13.md) | Scalar EXP |
| 14 | `source_runtime_v14.py.udiff` | `source_runtime_v14.rs.udiff` | [source-graph-v14.md](source-graph-v14.md) | Scalar DEGREES |
| 15 | `source_runtime_v15.py.udiff` | `source_runtime_v15.rs.udiff` | [source-graph-v15.md](source-graph-v15.md) | Scalar RADIANS |
| 16 | `source_runtime_v16.py.udiff` | `source_runtime_v16.rs.udiff` | [source-graph-v16.md](source-graph-v16.md) | Scalar TRUNC |
| 17 | `source_runtime_v17.py.udiff` | `source_runtime_v17.rs.udiff` | [source-graph-v17.md](source-graph-v17.md) | Nullary PI |
| 18 | `source_runtime_v18.py.udiff` | `source_runtime_v18.rs.udiff` | [source-graph-v18.md](source-graph-v18.md) | Scalar COS |
| 19 | `source_runtime_v19.py.udiff` | `source_runtime_v19.rs.udiff` | [source-graph-v19.md](source-graph-v19.md) | Scalar SIN |
| 20 | `source_runtime_v20.py.udiff` | `source_runtime_v20.rs.udiff` | [source-graph-v20.md](source-graph-v20.md) | Scalar ISNUMBER |
| 21 | `source_runtime_v21.py.udiff` | `source_runtime_v21.rs.udiff` | [source-graph-v21.md](source-graph-v21.md) | Scalar ISTEXT |
| 22 | `source_runtime_v22.py.udiff` | `source_runtime_v22.rs.udiff` | [source-graph-v22.md](source-graph-v22.md) | Scalar ISBLANK |
| 23 | `source_runtime_v23.py.udiff` | `source_runtime_v23.rs.udiff` | [source-graph-v23.md](source-graph-v23.md) | Scalar ISLOGICAL |
| 24 | `source_runtime_v24.py.udiff` | `source_runtime_v24.rs.udiff` | this page | XLOOKUP approx / wildcard modes |
| 25 | `source_runtime_v25.py.udiff` | `source_runtime_v25.rs.udiff` | [source-graph-v25.md](source-graph-v25.md) | Scalar ISNA |
| 26 | `source_runtime_v26.py.udiff` | `source_runtime_v26.rs.udiff` | [source-graph-v26.md](source-graph-v26.md) | Scalar ISERR |
| 27 | `source_runtime_v27.py.udiff` | `source_runtime_v27.rs.udiff` | [source-graph-v27.md](source-graph-v27.md) | Scalar ISERROR |

```sh
workbook-forge-compile compile input.xlsx bundle --language rust --profile graph-v24
workbook-forge-compile translate bundle/program.rs second.py --origin rust --destination python
workbook-forge-compile emit second.py bundle/manifest.json output.xlsx --language python --inputs "{}"
```

Source profile versions are distinct from workbook schema/model versions. This
slice does not bump `schema_version` or `model_version`.

## XLOOKUP mode contract (profile 24)

Independent Rust/Python implementations keep the six-slot XLOOKUP shape from
profile 6 and widen accepted modes:

| Argument | Accepted | Result otherwise |
| --- | --- | --- |
| `match_mode` omitted / `0` | exact (unchanged) | — |
| `match_mode` `-1` | exact or next smaller | — |
| `match_mode` `1` | exact or next larger | — |
| `match_mode` `2` | wildcard (`*` / `?` / `~`) linear | — |
| other `match_mode` | — | `#VALUE!` |
| `search_mode` omitted / `1` / `-1` | forward / reverse linear | — |
| `search_mode` `±2` | — | `unsupported_formula` (binary stays refused) |
| other `search_mode` | — | `#VALUE!` |

Approximate profile (parity with dual engines): set extreme (not MATCH
ordered-scan); same-type compare only; skip errors / mixed types / blanks
(blank↔blank is not an approximate hit); case-insensitive text; ties follow
search direction. Anchor: Microsoft `XMATCH(4.5,{5,4,3,2,1},1)=1` → XLOOKUP
next-larger over an equivalent range returns the paired return cell for `5`.
Wildcard matching uses the same Workbook Forge work-budget profile the engines
document (`5_000_000` steps per formula evaluation, shared across every
wildcard call inside that evaluation; pattern length capped at Excel's 32,767
UTF-16 units), re-implemented inside the generated stdlib — not imported from
Forge evaluator helpers.

Profiles 6–23 remain exact-linear only for generated XLOOKUP. Array constants,
computed arrays, 2-D returns, spill, and `XMATCH` source lowering stay outside
this dialect.

## Still not translated

Every inventory name outside
`SUM` / `IF` / `IFERROR` / `AVERAGE` / `XLOOKUP` / `ABS` / `SIGN` / `SQRT` /
`LOG10` / `INT` / `LN` / `EXP` / `DEGREES` / `RADIANS` / `TRUNC` / `PI` / `COS` /
`SIN` / `ISNUMBER` / `ISTEXT` / `ISBLANK` / `ISLOGICAL` still has
`translated_source: not_implemented` in `catalog/compiler-coverage.v1.json`
(both language rows). Binary `search_mode` ±2, worksheet spill, and multi-cell
return arrays remain deferred.

## Evidence

`fixtures/xlookup-modes-source-cases.v1.json` supplies Microsoft /
independent expecteds on **ranges** for next-smaller, next-larger (including
the XMATCH 4.5 analogue), wildcard forward/reverse, approx miss `#N/A`, and
binary refusal. Exact-mode regression rows from
`fixtures/xlookup-source-cases.v1.json` keep passing under v24.
`python/tests/test_source_graph_v24.py` executes and translates generated
source through all four same-language / cross-language routes and exercises
XLSX export/reopen. Expected values establish the local implementation
profile, not an Excel observation.
