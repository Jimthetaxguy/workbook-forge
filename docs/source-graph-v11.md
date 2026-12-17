# Source graph profile 11: scalar INT generation

Profile 11 extends the versioned generated-source dialect with `INT` while
leaving profiles 2–10 unchanged. The packaged `workbook-forge-compile` command
defaults to `graph-v22` after profile 22; pass `--profile graph-v11` for this
profile. The compatibility launcher `tools/source_compiler.py` keeps its
numeric-v1 default. The Python library's `compile_workbook()` API still selects
graph-v2 unless `version=11` is supplied. Current tip: [source profile 22](source-graph-v22.md).

## Source runtime version matrix

Each profile embeds an independent stdlib runtime template. Profiles are
additive and frozen once shipped; prefer a new profile over editing an older
template. Profiles 3–16 are stored as unified diffs layered on profile 2 and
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
| 11 | `source_runtime_v11.py.udiff` | `source_runtime_v11.rs.udiff` | this page | Scalar INT |
| 12 | `source_runtime_v12.py.udiff` | `source_runtime_v12.rs.udiff` | [source-graph-v12.md](source-graph-v12.md) | Scalar LN |
| 13 | `source_runtime_v13.py.udiff` | `source_runtime_v13.rs.udiff` | [source-graph-v13.md](source-graph-v13.md) | Scalar EXP |
| 14 | `source_runtime_v14.py.udiff` | `source_runtime_v14.rs.udiff` | [source-graph-v14.md](source-graph-v14.md) | Scalar DEGREES |
| 15 | `source_runtime_v15.py.udiff` | `source_runtime_v15.rs.udiff` | [source-graph-v15.md](source-graph-v15.md) | Scalar RADIANS |
| 16 | `source_runtime_v16.py.udiff` | `source_runtime_v16.rs.udiff` | [source-graph-v16.md](source-graph-v16.md) | Scalar TRUNC |
| 17 | `source_runtime_v17.py.udiff` | `source_runtime_v17.rs.udiff` | [source-graph-v17.md](source-graph-v17.md) | Nullary PI |

```sh
workbook-forge-compile compile input.xlsx bundle --language rust --profile graph-v11
workbook-forge-compile translate bundle/program.rs second.py --origin rust --destination python
workbook-forge-compile emit second.py bundle/manifest.json output.xlsx --language python --inputs "{}"
```

Source profile versions are distinct from workbook schema/model versions. This
slice does not bump `schema_version` or `model_version`.

## Exact INT profile

Independent Rust/Python implementations accept exactly one scalar argument and
return its floor toward negative infinity (negative fractions move away from
zero). Coercion follows the shared Forge scalar numeric coercer already used by
unary minus, arithmetic, ABS, SIGN, SQRT, and LOG10 in the generated runtimes:
blank → 0, Boolean → 1/0, empty text → 0, ASCII decimal/exponent numeric text →
number, nonnumeric text → `#VALUE!`, typed errors propagate, and a calculated
zero carries no sign. A non-finite floor result returns `#NUM!` through the
shared `num()` constructor. Range and array arguments are refused at compile
time (`unsupported_shape`); wrong arity fails with `unsupported_formula`.

Microsoft documents `INT(number)` and the examples `INT(8.9)=8` and
`INT(-8.9)=-9`
([INT function](https://support.microsoft.com/en-us/excel/functions/int-function)).
Mixed-error precedence and subtype coercions beyond that page remain the local
Forge profile recorded in `catalog/formulas.json`; they are not Excel-observed
here. Near-half-ULP binary64 boundary fixtures that would need the ROUND-family
allowance are out of scope for this profile.

## Still not translated

Every inventory name outside
`SUM` / `IF` / `IFERROR` / `AVERAGE` / `XLOOKUP` / `ABS` / `SIGN` / `SQRT` /
`LOG10` / `INT` still has `translated_source: not_implemented` in
`catalog/compiler-coverage.v1.json` (both language rows) for this profile.
Profile 12 adds `LN` and profile 13 adds `EXP`. Profile 6 XLOOKUP remains exact-linear only in generated
source (engines may implement additional match modes). `MIN`/`MAX`/`LEN`/
`SIN`/`TAN` and other dual-engine functions are still deferred to later
profiles. Profile 20 adds `ISNUMBER`. Profile 21 adds `ISTEXT`. Profile 19 adds `SIN`. Profile 18 adds `COS`. Profile 17 adds `PI`.

## Evidence

`fixtures/int-source-cases.v1.json` supplies independently derived expected
values for Microsoft's printed integer examples, already-integer passthrough,
blank/Boolean/numeric-text coercion, nonnumeric text, error propagation, and
unsigned zero. `python/tests/test_source_graph_v11.py` executes and translates
generated source through all four same-language/cross-language routes and
exercises XLSX export/reopen. Expected values establish the local
implementation profile, not an Excel observation.
