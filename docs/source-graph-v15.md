# Source graph profile 15: scalar RADIANS generation

Profile 15 extends the versioned generated-source dialect with `RADIANS` while
leaving profiles 2–14 unchanged. The packaged `workbook-forge-compile` command
defaults to `graph-v23` after profile 23; pass `--profile graph-v15` for this profile. The compatibility launcher `tools/source_compiler.py`
keeps its numeric-v1 default. The Python library's `compile_workbook()` API
still selects graph-v2 unless `version=15` is supplied.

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
| 11 | `source_runtime_v11.py.udiff` | `source_runtime_v11.rs.udiff` | [source-graph-v11.md](source-graph-v11.md) | Scalar INT |
| 12 | `source_runtime_v12.py.udiff` | `source_runtime_v12.rs.udiff` | [source-graph-v12.md](source-graph-v12.md) | Scalar LN |
| 13 | `source_runtime_v13.py.udiff` | `source_runtime_v13.rs.udiff` | [source-graph-v13.md](source-graph-v13.md) | Scalar EXP |
| 14 | `source_runtime_v14.py.udiff` | `source_runtime_v14.rs.udiff` | [source-graph-v14.md](source-graph-v14.md) | Scalar DEGREES |
| 15 | `source_runtime_v15.py.udiff` | `source_runtime_v15.rs.udiff` | this page | Scalar RADIANS |
| 16 | `source_runtime_v16.py.udiff` | `source_runtime_v16.rs.udiff` | [source-graph-v16.md](source-graph-v16.md) | Scalar TRUNC |
| 17 | `source_runtime_v17.py.udiff` | `source_runtime_v17.rs.udiff` | [source-graph-v17.md](source-graph-v17.md) | Nullary PI |
| 18 | `source_runtime_v18.py.udiff` | `source_runtime_v18.rs.udiff` | [source-graph-v18.md](source-graph-v18.md) | Scalar COS |
| 19 | `source_runtime_v19.py.udiff` | `source_runtime_v19.rs.udiff` | [source-graph-v19.md](source-graph-v19.md) | Scalar SIN |
| 20 | `source_runtime_v20.py.udiff` | `source_runtime_v20.rs.udiff` | [source-graph-v20.md](source-graph-v20.md) | Scalar ISNUMBER |
| 21 | `source_runtime_v21.py.udiff` | `source_runtime_v21.rs.udiff` | [source-graph-v21.md](source-graph-v21.md) | Scalar ISTEXT |
| 22 | `source_runtime_v22.py.udiff` | `source_runtime_v22.rs.udiff` | [source-graph-v22.md](source-graph-v22.md) | Scalar ISBLANK |
| 23 | `source_runtime_v23.py.udiff` | `source_runtime_v23.rs.udiff` | [source-graph-v23.md](source-graph-v23.md) | Scalar ISLOGICAL |

```sh
workbook-forge-compile compile input.xlsx bundle --language rust --profile graph-v15
workbook-forge-compile translate bundle/program.rs second.py --origin rust --destination python
workbook-forge-compile emit second.py bundle/manifest.json output.xlsx --language python --inputs "{}"
```

Source profile versions are distinct from workbook schema/model versions. This
slice does not bump `schema_version` or `model_version`.

## Exact RADIANS profile

Independent Rust/Python implementations accept exactly one scalar argument
(angle in degrees) and return radians. The conversion factor `π/180` is formed
before it multiplies the angle, matching `docs/behavior-profiles.md` /
`catalog/formulas.json`. A result that is not finite returns `#NUM!`. Coercion
follows the shared Forge scalar numeric coercer already used by unary minus,
arithmetic, ABS, SIGN, SQRT, LOG10, INT, LN, EXP, and DEGREES in the generated
runtimes: blank → 0, Boolean → 1/0, empty text → 0, ASCII decimal/exponent
numeric text → number, nonnumeric text → `#VALUE!`, typed errors propagate, and
a calculated zero carries no sign. Range and array arguments are refused at
compile time (`unsupported_shape`); wrong arity fails with
`unsupported_formula`.

Microsoft documents `RADIANS(angle)`
([RADIANS function](https://support.microsoft.com/en-us/excel/functions/radians-function)).
This profile pins the exact 180°→π surface with an independently authored
binary64 π expectation (`3.141592653589793`) from factor-first multiply, not by
translating `PI()` and not from either engine. Float-displayed examples such as
`RADIANS(270)` are out of scope. Nested `RADIANS`/`PI` waits until `PI` is
translated in a later profile.

## Still not translated

Every inventory name outside
`SUM` / `IF` / `IFERROR` / `AVERAGE` / `XLOOKUP` / `ABS` / `SIGN` / `SQRT` /
`LOG10` / `INT` / `LN` / `EXP` / `DEGREES` / `RADIANS` / `TRUNC` still has
`translated_source: not_implemented` in `catalog/compiler-coverage.v1.json`
(both language rows). Profile 6 XLOOKUP remains exact-linear only in generated
source (engines may implement additional match modes). `MIN`/`MAX`/`LEN`/
`SIN`/`TAN` and other dual-engine functions are still deferred to later
profiles. Profile 20 adds `ISNUMBER`. Profile 21 adds `ISTEXT`. Profile 19 adds `SIN`. Profile 18 adds `COS`. Profile 16 adds `TRUNC`. Profile 17 adds `PI`.

## Evidence

`fixtures/radians-source-cases.v1.json` supplies independently derived expected
values for Microsoft's 180°→π surface (authored binary64 π expectation), zero /
blank / FALSE / numeric-text coercion, nonnumeric text, and error propagation.
`python/tests/test_source_graph_v15.py` executes and translates generated
source through all four same-language/cross-language routes and exercises
XLSX export/reopen. Expected values establish the local implementation
profile, not an Excel observation.
