# Source graph profile 18: scalar COS generation

Profile 18 extends the versioned generated-source dialect with `COS` while
leaving profiles 2–17 unchanged. The packaged `workbook-forge-compile` command
defaults to `graph-v24` after profile 24; pass `--profile graph-v18` for this
profile. The compatibility launcher `tools/source_compiler.py`
keeps its numeric-v1 default. The Python library's `compile_workbook()` API
still selects graph-v2 unless `version=18` is supplied. Current tip: [source profile 24](source-graph-v24.md).

## Source runtime version matrix

Each profile embeds an independent stdlib runtime template. Profiles are
additive and frozen once shipped; prefer a new profile over editing an older
template. Profiles 3–23 are stored as unified diffs layered on profile 2 and
assembled by `source_graph.template`.

| Profile | Python template | Rust template | Doc | Notable dialect |
| --- | --- | --- | --- | --- |
| 2 | `source_runtime_v2.py` | `source_runtime_v2.rs` | [source-graph-v2.md](source-graph-v2.md) | SUM, scalar arithmetic, references |
| 3 | `source_runtime_v3.py.udiff` | `source_runtime_v3.rs.udiff` | [source-graph-v3.md](source-graph-v3.md) | Multi-sheet, lazy IF/IFERROR |
| 4 | `source_runtime_v4.py.udiff` | `source_runtime_v4.rs.udiff` | [source-graph-v4.md](source-graph-v4.md) | Comparisons |
| 5 | `source_runtime_v5.py.udiff` | `source_runtime_v5.rs.udiff` | [source-graph-v5.md](source-graph-v5.md) | AVERAGE |
| 6 | `source_runtime_v6.py.udiff` | `source_runtime_v6.rs.udiff` | [source-graph-v6.md](source-graph-v6.md) | Bounded XLOOKUP |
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
| 18 | `source_runtime_v18.py.udiff` | `source_runtime_v18.rs.udiff` | this page | Scalar COS |
| 19 | `source_runtime_v19.py.udiff` | `source_runtime_v19.rs.udiff` | [source-graph-v19.md](source-graph-v19.md) | Scalar SIN |
| 20 | `source_runtime_v20.py.udiff` | `source_runtime_v20.rs.udiff` | [source-graph-v20.md](source-graph-v20.md) | Scalar ISNUMBER |
| 21 | `source_runtime_v21.py.udiff` | `source_runtime_v21.rs.udiff` | [source-graph-v21.md](source-graph-v21.md) | Scalar ISTEXT |
| 22 | `source_runtime_v22.py.udiff` | `source_runtime_v22.rs.udiff` | [source-graph-v22.md](source-graph-v22.md) | Scalar ISBLANK |
| 23 | `source_runtime_v23.py.udiff` | `source_runtime_v23.rs.udiff` | [source-graph-v23.md](source-graph-v23.md) | Scalar ISLOGICAL |

```sh
workbook-forge-compile compile input.xlsx bundle --language rust --profile graph-v18
workbook-forge-compile translate bundle/program.rs second.py --origin rust --destination python
workbook-forge-compile emit second.py bundle/manifest.json output.xlsx --language python --inputs "{}"
```

Source profile versions are distinct from workbook schema/model versions. This
slice does not bump `schema_version` or `model_version`.

## Exact COS profile

Independent Rust/Python implementations take one scalar argument (radians),
apply the shared Forge numeric coercer, then call the platform binary64 cosine
(`math.cos` / `f64::cos`). A non-finite result returns `#NUM!`; a zero result is
unsigned (`num()`). Ranges are refused at compile time with `unsupported_shape`;
wrong arity fails with `unsupported_formula`.

Microsoft documents `COS`
([COS function](https://support.microsoft.com/en-us/excel/functions/cos-function))
with `COS(0)=1` and printed nests `COS(RADIANS(60))=0.5` /
`COS(60*PI()/180)=0.5`. This profile pins independent `COS(0)=1` and the
independent platform binary64 nest surface `0.5000000000000001` (Microsoft
prints `0.5`; engine formula-cases wrap the same nest in `ROUND(...,1)`).
Float-displayed primary `COS(1.047)=0.5001711` is out of scope without ROUND /
Excel pin. Approximate `COS(PI()/2)≈0` pins are deferred.

## Still not translated

Every inventory name outside
`SUM` / `IF` / `IFERROR` / `AVERAGE` / `XLOOKUP` / `ABS` / `SIGN` / `SQRT` /
`LOG10` / `INT` / `LN` / `EXP` / `DEGREES` / `RADIANS` / `TRUNC` / `PI` / `COS` /
`SIN` still has `translated_source: not_implemented` in
`catalog/compiler-coverage.v1.json` (both language rows). Profile 6 XLOOKUP
remains exact-linear only in generated source (engines may implement additional
match modes). `MIN`/`MAX`/`LEN`/`TAN` and other dual-engine functions are
still deferred to later profiles. Profile 20 adds `ISNUMBER`. Profile 21 adds `ISTEXT`. Profile 19 adds `SIN`.

## Evidence

`fixtures/cos-source-cases.v1.json` supplies independently derived expected
values for `COS(0)=1`, platform nests of `RADIANS(60)` / `60*PI()/180`, and
shared coercer / error rows. `python/tests/test_source_graph_v18.py` executes
and translates generated source through all four same-language/cross-language
routes and exercises XLSX export/reopen. Expected values establish the local
implementation profile, not an Excel observation.
