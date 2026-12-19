# Source graph profile 13: scalar EXP generation

Profile 13 extends the versioned generated-source dialect with `EXP` while
leaving profiles 2–12 unchanged. The packaged `workbook-forge-compile` command
defaults to `graph-v27` after profile 27; pass `--profile graph-v13` for this
profile. The compatibility launcher `tools/source_compiler.py` keeps its
numeric-v1 default. The Python library's `compile_workbook()` API still selects
graph-v2 unless `version=13` is supplied. Current tip: [source profile 27](source-graph-v27.md).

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
| 13 | `source_runtime_v13.py.udiff` | `source_runtime_v13.rs.udiff` | this page | Scalar EXP |
| 14 | `source_runtime_v14.py.udiff` | `source_runtime_v14.rs.udiff` | [source-graph-v14.md](source-graph-v14.md) | Scalar DEGREES |
| 15 | `source_runtime_v15.py.udiff` | `source_runtime_v15.rs.udiff` | [source-graph-v15.md](source-graph-v15.md) | Scalar RADIANS |
| 16 | `source_runtime_v16.py.udiff` | `source_runtime_v16.rs.udiff` | [source-graph-v16.md](source-graph-v16.md) | Scalar TRUNC |
| 17 | `source_runtime_v17.py.udiff` | `source_runtime_v17.rs.udiff` | [source-graph-v17.md](source-graph-v17.md) | Nullary PI |

```sh
workbook-forge-compile compile input.xlsx bundle --language rust --profile graph-v13
workbook-forge-compile translate bundle/program.rs second.py --origin rust --destination python
workbook-forge-compile emit second.py bundle/manifest.json output.xlsx --language python --inputs "{}"
```

Source profile versions are distinct from workbook schema/model versions. This
slice does not bump `schema_version` or `model_version`.

## Exact EXP profile

Independent Rust/Python implementations accept exactly one scalar argument and
return e raised to that power. A result that is not finite (platform overflow)
returns `#NUM!`. Coercion follows the shared Forge scalar numeric coercer
already used by unary minus, arithmetic, ABS, SIGN, SQRT, LOG10, INT, and LN in
the generated runtimes: blank → 0, Boolean → 1/0, empty text → 0, ASCII
decimal/exponent numeric text → number, nonnumeric text → `#VALUE!`, typed
errors propagate, and a calculated zero carries no sign. Range and array
arguments are refused at compile time (`unsupported_shape`); wrong arity fails
with `unsupported_formula`.

Microsoft documents `EXP(number)` and the exact surface `EXP(0)=1`
([EXP function](https://support.microsoft.com/en-us/excel/functions/exp-function)).
Float-displayed examples such as `EXP(1)` are out of scope for this profile.
Overflow to a non-finite platform result is `#NUM!`, matching the local profile
documented beside `POWER` in `docs/behavior-profiles.md`. Nested `LN(EXP(…))` /
`EXP(LN(…))` identity fixtures wait for a later slice once both profiles are
frozen.

## Still not translated

Every inventory name outside
`SUM` / `IF` / `IFERROR` / `AVERAGE` / `XLOOKUP` / `ABS` / `SIGN` / `SQRT` /
`LOG10` / `INT` / `LN` / `EXP` still has `translated_source: not_implemented` in
`catalog/compiler-coverage.v1.json` (both language rows) on this profile's
freeze. Profile 14 adds `DEGREES`. Profile 15 adds `RADIANS`. Profile 6
XLOOKUP remains exact-linear only in generated source (engines may implement
additional match modes). `MIN`/`MAX`/`LEN`/`PI` and other dual-engine
functions are still deferred.

## Evidence

`fixtures/exp-source-cases.v1.json` supplies independently derived expected
values for Microsoft's exact `EXP(0)=1` surface, overflow `#NUM!`, blank /
FALSE / numeric-text coercion, nonnumeric text, and error propagation.
`python/tests/test_source_graph_v13.py` executes and translates generated
source through all four same-language/cross-language routes and exercises
XLSX export/reopen. Expected values establish the local implementation
profile, not an Excel observation.
