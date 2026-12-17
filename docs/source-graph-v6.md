# Source graph profile 6: bounded XLOOKUP generation

Profile 6 extends the versioned generated-source dialect with XLOOKUP while
leaving profiles 2–5 unchanged. The packaged `workbook-forge-compile` command
defaults to `graph-v24` after profile 24; pass `--profile graph-v6` for this
dialect. The compatibility launcher `tools/source_compiler.py` keeps its
numeric-v1 default. The Python library's `compile_workbook()` API still selects
graph-v2 unless `version=6` is supplied. Current tip: [source profile 24](source-graph-v24.md).

## Source runtime version matrix

Each profile embeds an independent stdlib runtime template. Profiles are
additive and frozen once shipped; prefer a new profile over editing an older
template. Human docs for v3 and v4 are thin beside v2/v5/v6 — use this matrix
when choosing a template. Profiles 3–6 are stored as unified diffs layered on
profile 2 and assembled by `source_graph.template`.

| Profile | Python template | Rust template | Doc | Notable dialect |
| --- | --- | --- | --- | --- |
| 2 | `source_runtime_v2.py` | `source_runtime_v2.rs` | [source-graph-v2.md](source-graph-v2.md) | SUM, scalar arithmetic, references |
| 3 | `source_runtime_v3.py.udiff` | `source_runtime_v3.rs.udiff` | [source-graph-v3.md](source-graph-v3.md) | Multi-sheet, lazy IF/IFERROR |
| 4 | `source_runtime_v4.py.udiff` | `source_runtime_v4.rs.udiff` | [source-graph-v4.md](source-graph-v4.md) | Comparisons |
| 5 | `source_runtime_v5.py.udiff` | `source_runtime_v5.rs.udiff` | [source-graph-v5.md](source-graph-v5.md) | AVERAGE |
| 6 | `source_runtime_v6.py.udiff` | `source_runtime_v6.rs.udiff` | this page | Bounded XLOOKUP |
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

The cumulative review brief through profile 5 is [compiler-review-brief.md](compiler-review-brief.md);
it notes that profile 6 landed later. Profiles 7–13 add ABS, SIGN, SQRT, LOG10, INT, LN, then EXP on top of
this matrix.

```sh
workbook-forge-compile compile input.xlsx bundle --language rust --profile graph-v6
workbook-forge-compile translate bundle/program.rs second.py --origin rust --destination python
workbook-forge-compile emit second.py bundle/manifest.json output.xlsx --language python --inputs "{}"
```

The generated Rust and Python runtimes are independent stdlib programs. On
disk they are stored as `source_runtime_v2` plus successive unified diffs for
profiles 3–6; `source_graph.template` applies those diffs so each scaffold
still starts with one self-contained program whose bytes stay pinned. The
compiler driver, parser, source validator, intake, and lowering remain Python;
Rust export still requires the separately built `compiler_roundtrip` adapter.
Source profile versions are distinct from workbook schema/model versions.

## XLOOKUP argument contract

Profile 6 retains Microsoft's six positional parameters:

```text
=XLOOKUP(lookup_value, lookup_array, return_array, [if_not_found], [match_mode], [search_mode])
```

The parser represents an omitted argument explicitly. Generated source includes
all six slots, so an omitted fallback and match mode do not shift a supplied
search mode. For example, `=XLOOKUP("pear",A1:A4,B1:B4,,,-1)` still means reverse
search. An omitted `lookup_value` means search for blank cells. The fallback is
evaluated only after a miss; an omitted fallback produces `#N/A`.

The implemented subset is deliberately narrow:

- `lookup_array` and `return_array` must be direct cell references or contiguous
  one-dimensional row/column ranges with the same number of cells.
- The result is one scalar cell value; fallback values must also be scalar.
- `match_mode` may be omitted or `0` (exact match).
- `search_mode` may be omitted or `1` (forward linear search), or `-1` (reverse
  linear search).
- Blank lookups, type-aware exact comparison, duplicate selection order, typed
  cell errors, and lazy fallback evaluation are covered by generated-runtime
  tests in both languages.

Microsoft also documents approximate match modes `-1` and `1`, wildcard mode
`2`, and binary search modes `2` and `-2`. This profile-6 dialect still compiles
only exact linear search; a request for the other modes fails with
`unsupported_formula` rather than being silently treated as exact search.
[Profile 24](source-graph-v24.md) widens generated-source `match_mode` to
`-1/0/1/2` with linear `search_mode` `1/-1` while binary `±2` stays refused.
The dual engines implement approximate and wildcard match with linear search,
exact-match binary search_mode ±2 on sorted inputs, and bounded multi-cell
return arrays (no spill). Array constants and computed array expressions
remain outside this source dialect. Worksheet spill placement is unsupported.

## Evidence and limits

`fixtures/xlookup-source-cases.v1.json` supplies independently derived expected
values for default and omitted positions, a missing lookup value, forward and
reverse duplicate selection, not-found behavior, and lazy `if_not_found`.
`python/tests/test_source_graph_v6.py` executes and translates the generated
source through all four same-language/cross-language routes, checks shape and
mode refusals, and exercises XLSX export/reopen in both writer paths.

The expected values establish the local implementation profile, not an Excel
observation. Microsoft documents the syntax and broader matching/search modes in
the [XLOOKUP function reference](https://support.microsoft.com/en-us/excel/functions/xlookup-function).
No fresh Excel Desktop recalculation, no-repair opening, or broad compatibility
claim follows from this source-profile coverage.
