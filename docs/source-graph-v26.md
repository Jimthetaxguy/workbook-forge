# Source graph profile 26: scalar ISERR generation

Profile 26 extends the versioned generated-source dialect with `ISERR` while
leaving profiles 2–25 unchanged. The packaged `workbook-forge-compile` command
defaults to `graph-v27` after profile 27; pass `--profile graph-v26` for this
dialect. The compatibility launcher `tools/source_compiler.py` keeps its
numeric-v1 default. The Python library's `compile_workbook()` API still selects
graph-v2 unless `version=26` is supplied. Current tip:
[source profile 27](source-graph-v27.md).

## Source runtime version matrix

Each profile embeds an independent stdlib runtime template. Profiles are
additive and frozen once shipped; prefer a new profile over editing an older
template. Profiles 3–26 are stored as unified diffs layered on profile 2 and
assembled by `source_graph.template`. Later profile 27 adds scalar `ISERROR`.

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
| 24 | `source_runtime_v24.py.udiff` | `source_runtime_v24.rs.udiff` | [source-graph-v24.md](source-graph-v24.md) | XLOOKUP approx / wildcard |
| 25 | `source_runtime_v25.py.udiff` | `source_runtime_v25.rs.udiff` | [source-graph-v25.md](source-graph-v25.md) | Scalar ISNA |
| 26 | `source_runtime_v26.py.udiff` | `source_runtime_v26.rs.udiff` | this page | Scalar ISERR |
| 27 | `source_runtime_v27.py.udiff` | `source_runtime_v27.rs.udiff` | [source-graph-v27.md](source-graph-v27.md) | Scalar ISERROR |

```sh
workbook-forge-compile compile input.xlsx bundle --language rust --profile graph-v26
workbook-forge-compile translate bundle/program.rs second.py --origin rust --destination python
workbook-forge-compile emit second.py bundle/manifest.json output.xlsx --language python --inputs "{}"
```

Source profile versions are distinct from workbook schema/model versions. This
slice does not bump `schema_version` or `model_version`.

## Exact ISERR profile

Independent Rust/Python implementations take one scalar argument and test the
already-evaluated value (after `unref`). They return `TRUE` when the value tag
is error (`e` / `V::E`) **and** the payload is a supported Excel error other
than `#N/A` (`#DIV/0!`, `#VALUE!`, `#REF!`, `#NAME?`, `#NUM!`, `#CALC!`,
`#NULL!`, `#SPILL!`). `#N/A` and every other value — including numbers, text,
blanks, and logicals — return `FALSE`; errors do **not** propagate. Unlike
ABS…SIN, `ISERR` does not use the shared Forge `number()` coercer. Ranges are
refused at compile time with `unsupported_shape`; wrong arity fails with
`unsupported_formula`.

Microsoft documents `ISERR`
([IS functions](https://support.microsoft.com/en-us/excel/functions/is-functions))
as TRUE if value refers to any error value except `#N/A`. Catalog
`semantic_specs.ISERR` matches that taxonomy (`all supported Excel error
values except #N/A`). MS Example 2 documents `ISERR(A6)` → FALSE for a `#N/A`
cell. `ISERR(A4)` → TRUE for `#REF!` follows that taxonomy. This profile pins
exact boolean expecteds only (no float General surface). Cell-held errors cover
the Example 2 sheet without requiring `NA()` on the profile.

## Still not translated

Every inventory name outside
`SUM` / `IF` / `IFERROR` / `AVERAGE` / `XLOOKUP` / `ABS` / `SIGN` / `SQRT` /
`LOG10` / `INT` / `LN` / `EXP` / `DEGREES` / `RADIANS` / `TRUNC` / `PI` / `COS` /
`SIN` / `ISNUMBER` / `ISTEXT` / `ISBLANK` / `ISLOGICAL` / `ISNA` / `ISERR` still
has `translated_source: not_implemented` in `catalog/compiler-coverage.v1.json`
(both language rows). Profile 6 XLOOKUP remains exact-linear only; profile 24
widens generated-source match modes. Other `IS*` siblings (`ISERROR`, `NA()`)
and remaining math scalars stay deferred to later profiles.

## Evidence

`fixtures/iserr-source-cases.v1.json` supplies Microsoft / catalog /
independent exact boolean expecteds for a non-`#N/A` error → TRUE, `#N/A` →
FALSE, and non-errors → FALSE. `python/tests/test_source_graph_v26.py` executes
and translates generated source through all four same-language / cross-language
routes and exercises XLSX export/reopen. Expected values establish the local
implementation profile, not an Excel observation.
