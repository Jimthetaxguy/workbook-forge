# Workbook Forge

Workbook Forge is an Excel SDK for Python, Rust and agents. It reads supported
`.xlsx` files, traces formula dependencies, previews edits and writes editable
workbooks. The Python and Rust engines calculate independently. You can run
both without installing Excel.

[Run a formula](#python-quick-start) · [Edit an XLSX](#programmable-workbooks) ·
[Connect an agent](#agent-sdk-quick-start) · [Check coverage](#status) ·
[Verify a change](#verification)

## Try a price change

The synthetic operating scenario sells 370 units across three periods. What
happens if the price rises from 20 to 25? With costs unchanged, the extra
5 per unit adds 1,850 to both revenue and profit. If the contribution margin
falls to zero or below, the scenario returns `#N/A` for break-even units.

| Named output | Unit price 20 | Unit price 25 |
| --- | ---: | ---: |
| Total revenue | 7,400 | 9,250 |
| Total profit | 1,440 | 3,290 |
| Break-even units per period | 83.3333 | 58.8235 |

Choose either path below. Run the commands from the repository root in a
POSIX shell. Both use a fresh temporary directory so you can repeat the run.

### Python and the agent SDK

Use a Python 3.12 or newer interpreter for `python3`. The base package has no
runtime dependencies beyond the standard library.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
demo="$(mktemp -d)"
python examples/agent_scenario.py "$demo/run"
```

Look for `"status": "passed"` and profit of 3,290. The script reads the
dependencies of profit, previews and applies the change, exports
`$demo/run/agent-scenario.xlsx`, and checks the outputs after reimport.
Open `$demo/run/transcript.json` to inspect each request and response.
The script calls the SDK directly and uses no language model.

### Standalone Rust

Use Rust 1.88 or newer. These examples need only Cargo and the Rust toolchain.

```sh
demo="$(mktemp -d)"
cargo run --locked --manifest-path rust/Cargo.toml --example xlsx_scenario -- generate "$demo/base.xlsx"
cargo run --locked --manifest-path rust/Cargo.toml --example xlsx_scenario -- edit "$demo/base.xlsx" "$demo/updated.xlsx" 25
cargo run --locked --manifest-path rust/Cargo.toml --example xlsx_scenario -- inspect "$demo/updated.xlsx"
```

Check `report.outputs.profit` in the last response. It should be 3,290.
The two files let you compare the original and edited workbooks.

**Compatibility boundary.** These examples check Workbook Forge's own
calculations. For an existing file, review the [XLSX capabilities](docs/capabilities-xlsx.md)
and [Excel evidence](#status) before relying on the result. Worksheet spill
placement is unsupported.

## Choose an entry point

[Install Python](#python-and-the-agent-sdk) or [use Cargo](#standalone-rust)
from a source checkout. The package name in either language is `workbook_forge`.

| Goal | Use | What to check |
| --- | --- | --- |
| See what Core, the SDK adapters, and Formula Lab each own | [Architecture boundaries](docs/architecture-boundaries.md) | Dependency directions and crossing contracts before changing layers. |
| Inspect an unfamiliar file | `intake --summary`, then `intake --paired` | Review `not_carried` before rebuilding a workbook. |
| Recalculate a canonical model | `calculate` with a JSON or XLSX source | Check diagnostics, unresolved formulas and output origins. |
| Keep unrelated parts of an existing file | [`import_xlsx` and `export_xlsx`](#what-survives-an-imported-edit) | Supply named bindings again on import. Keep the original file for comparison. |
| Compare alternative inputs | [CalculationSession](#compare-inputs-with-a-fixed-clock-and-seed) | Use the same revision and calculation context for the comparison. |
| Let an agent make approved edits | [AgentWorkbook](#agent-sdk-quick-start) | Read a bounded view, preview changes and submit the revision you reviewed. |
| Inspect XML records and formula sources | [Extraction patterns](docs/extraction-patterns.md) | Match worksheet locations and namespace paths. |
| Build a calculation without cells | [Native primitives](docs/primitives.md) | Bind inputs by name. |
| Translate formulas into executable source | [Source compiler profile 27](docs/source-graph-v27.md) | Check the [compiler coverage map](catalog/compiler-coverage.v1.json) for your functions. |
| Compare XLSX/XML/calc performance (dev-only) | [Performance](docs/performance.md), [Benchmarking](docs/benchmarking.md) | Methodology and current numbers in the performance guide; `tools/bench` fixtures are generated on demand. |
| Observe synthetic workbooks in Excel Desktop (local) | [Excel Desktop harness](docs/excel-desktop-harness.md) | Generate → Jim runs Excel locally → compare sanitized receipts to independent expected values. |
| Explore a workbook in the browser | [Formula Lab](web/README.md) | The browser runs Rust/WASM in a worker. The in-memory command log lasts for the session. |

The [compiler pipeline](docs/specs/compiler-pipeline.md) and
[model versioning rules](docs/specs/model-versioning.md) describe how the
representations fit together. Canonical JSON, intake views and reports use a
source fingerprint and package-part names for provenance. The browser
[command log](web/README.md) records edit, undo and redo intents. Imported
replay checks the source hash and byte length and compares recomputed changes
with those in the log.

## What agent-ready means

The host selects one workbook, names business inputs such as `unit_price`
and chooses an export directory. The adapter exposes nine
[schema-defined operations](catalog/agent-operations.json).

| Stage | Operations | What the caller receives |
| --- | --- | --- |
| Inspect | `discover`, `describe`, `read` | Tool schemas, bindings and a page of cells or dependencies |
| Evaluate | `calculate`, `explain`, `preview_inputs` | Values, source formulas, diagnostics and proposed changes |
| Apply | `set_inputs`, `edit`, `export` | A revision-checked update or a new workbook file |

The adapter distinguishes imported caches from newly calculated values.
[Python and Rust](docs/agent-protocol.md) both accept JSON lines. Python
hosts can also call the adapter in process. An MCP server and automatic
inference of business bindings remain [future work](docs/toolkit-delivery.md#agent-interface-direction).

## Native spreadsheet primitives

The [primitive API](docs/primitives.md) combines calls, named inputs and
operators without a workbook. It uses the engine directly. Conversion
between these compositions and cell expressions is a
[proposed feature](docs/toolkit-delivery.md#next-integration-milestone-one-authored-calculation).

```python
from workbook_forge import primitives as xl

quantity = xl.call("SUM", xl.input("volumes"))
revenue = quantity * xl.input("unit_price")
result = revenue.evaluate({"volumes": xl.range_values([[100], [120], [150]]), "unit_price": 25})
assert result == 9250
assert "excel.SUM" in revenue.inspect()["operations"]
```

## Agent SDK quick start

A host registers the schemas from `operation_catalog()` and owns the workbook
and export directory. The example below checks the proposed profit before
applying the edit. In an interactive host, pause at that point for approval.

```python
from pathlib import Path
from tempfile import mkdtemp

from workbook_forge.agent import AgentWorkbook, operation_catalog
from workbook_forge.toolkit import operating_scenario

tools = operation_catalog()["operations"]
directory = Path(mkdtemp())
workbook = AgentWorkbook(operating_scenario(), output_dir=directory)
page = workbook.call("read", {"output": "profit", "limit": 10})
assert page["ok"]
proposal = {"values": {"unit_price": 25}, "expected_revision": page["revision"]}
preview = workbook.call("preview_inputs", proposal)
assert preview["ok"] and not preview["result"]["applied"]
assert preview["result"]["before"]["outputs"]["profit"] == 1440
assert preview["result"]["after"]["outputs"]["profit"] == 3290

changed = workbook.call("set_inputs", proposal)
assert changed["ok"]
revision = changed["revision"]
result = workbook.call("explain", {"output": "profit", "expected_revision": revision})
assert result["ok"] and result["result"]["value"] == 3290
exported = workbook.call("export", {"filename": "scenario.xlsx", "expected_revision": revision})
assert exported["ok"]
print(directory / exported["result"]["filename"])
```

### Run the JSON-lines protocol

Start **one** runner and paste the requests below, one complete line at a
time. Each runner owns a separate session. EOF closes the session. For
example, use Ctrl+D on an empty line in a POSIX terminal.

```sh
workbook-forge agent --scenario --output-dir exports-python
```

```sh
cargo run --locked --manifest-path rust/Cargo.toml --example agent_workbook -- --scenario --output-dir exports-rust
```

```json
{"id":"step-1","operation":"discover","arguments":{}}
{"id":"step-2","operation":"describe","arguments":{}}
{"id":"step-3","operation":"read","arguments":{"output":"profit","limit":10}}
{"id":"step-4","operation":"preview_inputs","arguments":{"values":{"unit_price":25},"expected_revision":0}}
{"id":"step-5","operation":"set_inputs","arguments":{"values":{"unit_price":25},"expected_revision":0}}
{"id":"step-6","operation":"explain","arguments":{"output":"profit","expected_revision":1}}
```

The preview leaves the session at revision 0. Step 5 advances it to 1, and
step 6 returns `result.value` of 3,290. Send step 5 twice to see a
`revision_conflict`. The rejected request leaves revision 1 intact.

| Response | How to continue |
| --- | --- |
| `next_offset` is an integer | Read the next page with that offset and the previous response's revision as `expected_revision`. |
| `error.code` is `revision_conflict` | Read the current state and preview the proposal again before approving it. |
| `error.code` is `invalid_input` | Use `describe` to check the binding name, type and constraints. |
| `error.code` is `export_error` | Check the configured directory, choose a fresh filename and review unsupported workbook features. |

### Connect your own workbook

Replace `--scenario` with the source file and pass a bindings file with
`--bindings`. The host controls file paths. Requests are limited to 1 MiB,
responses to 256 KiB and pages to 100 cells. See
[imported edit rules](#what-survives-an-imported-edit) before writing changes.

A bindings file for `agent`, `run` and `inspect` names each input and output
cell. Inputs need a `kind` (`number`, `text` or `boolean`) and may add
`required` (default `true`), `min`, `max` (numbers only) and `choices` (1 to 32
values). For the sample, run `workbook-forge scenario --xlsx scenario.xlsx`
in a fresh directory. Save this as `bindings.json` beside the workbook.

```json
{
  "inputs": {
    "unit_price": {"sheet": "Assumptions", "address": "B1", "kind": "number", "min": 0}
  },
  "outputs": {
    "profit": {"sheet": "Forecast", "address": "F3"}
  }
}
```

```sh
workbook-forge run scenario.xlsx --bindings bindings.json --inputs '{"unit_price": 25}'
workbook-forge agent scenario.xlsx --bindings bindings.json --output-dir exports-python
```

`workbook-forge calculate --bindings` reads the canonical model's bindings,
which carry only `sheet` and `address`. It refuses `kind` and the
other input fields with `unknown_field` until typed bindings land
([spec 06](docs/specs/proposed/06-typed-bindings-model-v2.md)).

The [agent protocol](docs/agent-protocol.md) defines request limits, error
codes and field semantics. The [TypeScript client](docs/typescript-client.md)
uses the same protocol with either runner.

## Formula-aware XML extraction

Both languages have an independent OOXML pattern engine that matches namespace
and structural path. Ten built-in patterns cover cells, formulas, shared strings,
names, tables and their column formulas, validations, merged ranges and columns.
A formula record retains original text and source location, then uses the existing
formula parser to expose typed references, function categories and implementation
status from the 521-function catalog. Catalogued functions can remain unsupported.
Generate a new input with `workbook-forge scenario --xlsx scenario.xlsx`, then inspect it.

```python
from workbook_forge.extraction import extract_xlsx, pattern_catalog

patterns = pattern_catalog()["patterns"]
report = extract_xlsx("scenario.xlsx", patterns=["formula"], sheet="Forecast", limit=20)
for record in report["records"]:
    print(record["cell"], record["text"], record["data"]["analysis"])
```

```sh
workbook-forge extract scenario.xlsx --pattern formula --pattern validation --limit 20
cargo run --locked --manifest-path rust/Cargo.toml --example extract_xlsx -- scenario.xlsx --pattern formula --limit 20
```

Shared-formula followers can expose a derived expression using the master's
relative and absolute references. This is inspection only: the existing grouped
formula calculation/edit protections remain. Invalid groups return diagnostics
and original text. Extraction is read-only, paginated, and bounded. Extension XML
with cell-shaped tags cannot become worksheet data. See the [extraction contract](docs/extraction-patterns.md)
and [report schema](catalog/extraction-report.schema.json).

## Programmable workbooks

Use the toolkit for authoring and patching a workbook. Use the canonical
model for interchange, inspection and calculation reports. A business binding
maps an application name to a cell. An [Excel defined name](docs/defined-names.md)
belongs to the workbook and can appear in its formulas.

### Generate a workbook and check the round trip

The toolkit example starts with a new model. It exports a new file and
reimports it with the original input and output bindings. Use an empty working
directory for file-writing Python examples, or choose fresh output paths.

```python
from workbook_forge.toolkit import operating_scenario
from workbook_forge.xlsx import export_xlsx, import_xlsx

model = operating_scenario()
model.set_inputs({"unit_price": 25})
result = model.calculate()
print(result["outputs"])  # revenue 9250, profit 3290, break_even_units 1000/17
export_xlsx(model, "scenario.xlsx", report=result)  # requires a new path

definition = model.to_dict()
restored = import_xlsx("scenario.xlsx", inputs=definition["inputs"], outputs=definition["outputs"])
assert restored.calculate()["outputs"] == result["outputs"]

restored.set_inputs({"unit_price": 20})
revised = restored.calculate()
assert revised["outputs"]["profit"] == 1440
export_xlsx(restored, "revised.xlsx", report=revised)
```

### Inspect and rebuild from the command line

Run these commands in a fresh directory with the Python environment active.
The scenario has 33 cells and 12 formulas. The summary lists package features
that canonical intake leaves out. Review them before choosing a canonical
rebuild over a preservation-aware edit.

```sh
workbook-forge scenario --inputs '{"unit_price":25}' --xlsx scenario.xlsx
workbook-forge inspect scenario.xlsx
workbook-forge capabilities
workbook-forge intake scenario.xlsx --summary
workbook-forge intake scenario.xlsx --paired
workbook-forge calculate scenario.xlsx --model calculated.json
```

The last command should report 12 calculated formulas and zero unresolved
formulas. Empty named outputs are expected when the source carries no
application bindings. To generate a new workbook on the same pass, add
`--xlsx rebuilt.xlsx` to the last command.

From the repository root, compare the supplied canonical fixture and the
standalone Rust toolkit scenario.

```sh
workbook-forge calculate fixtures/operating-scenario.workbook.json --xlsx fixture-rebuilt.xlsx
cargo run --locked --manifest-path rust/Cargo.toml --example operating_scenario
```

Without an option, `intake` prints the canonical model. `--summary`,
`--markdown`, `--map` and `--paired` give views of that model. `calculate`
accepts a canonical JSON file or a workbook. Its `--model` and `--xlsx`
options require new paths.

Run `workbook-forge COMMAND --help` for command options. On failure, inspect
the JSON object on stderr for `error` and an optional [code](docs/refusal-codes.md).
It identifies the argument without exposing a local path. The canonical
reader and agent refuse duplicate keys. Canonical documents nested deeper
than 128 containers fail with `resource_limit`.

### Compare inputs with a fixed clock and seed

Use `CalculationSession` for repeated calculation with a revision check.
`preview_inputs` shares one [calculation context](docs/volatile-functions.md)
across its before and after passes by default (deterministic comparison), so
volatile cells such as `RAND()` do not appear to change solely because of the
proposal. Ordinary `calculate` still captures a fresh context per call. Pass
an explicit context when you need a known clock and seed for the comparison
or a later calculate.

```python
from workbook_forge.session import CalculationSession
from workbook_forge.toolkit import operating_scenario
from workbook_forge.volatile import CalcContext

session = CalculationSession(operating_scenario().to_dict())
context = CalcContext(now_ms=0, seed=7)
inputs = {"unit_price": 25}
preview = session.preview_inputs(inputs, session.revision, context=context)
assert session.revision == preview["base_revision"] == 0
assert preview["before"]["values"]["Forecast!F3"] == 1440
assert preview["after"]["values"]["Forecast!F3"] == 3290

revision = session.set_inputs(inputs, expected_revision=preview["base_revision"])
report = session.calculate(context=context)
assert report["revision"] == revision == 1
assert not report["diagnostics"] and not report["stale"]
assert report["values"]["Forecast!F3"] == 3290
```

A session uses [calculation report v2](schemas/calculation-report.v2.schema.json).
The canonical `calculate` command produces [report v1](schemas/calculation-report.v1.schema.json).
The version numbers describe report shapes. See [model versioning](docs/specs/model-versioning.md)
for the separate workbook versions.

### Copy a formula

Python typed expressions let you choose which row and column references stay
fixed when copying a formula.

```python
from workbook_forge.expressions import CellReference, Expression

price = Expression.reference(CellReference(1, 2, "Assumptions", True, True))
quantity = Expression.reference(CellReference(2, 2))
formula = price * quantity
assert formula.copy(rows=1).formula == "=('Assumptions'!$B$1*B3)"
```

`WorkbookModel` accepts a versioned interchange document or a sequence of sheet
names, explicit input/output bindings, and atomic cell edits. `to_dict()` returns
a detached snapshot. Calculation reports identify their model revision,
evaluated cells, diagnostics, and stale status. Incremental sessions operate in
process. Save a snapshot or export the workbook to retain your work.

### Select the Rust engine from Python

An optional PyO3 bridge permits explicit comparison with the Rust implementation.
Install development requirements first, then build the bridge with
`WORKBOOK_FORGE_BUILD_NATIVE=1 pip install --no-build-isolation -e .`.
Select it with `operating_scenario(backend="rust")`,
`WorkbookModel(..., backend="rust")`, or `workbook-forge scenario --backend rust`.
If the bridge is missing, the explicit Rust selection raises an error.

### What survives an imported edit

The toolkit keeps an immutable baseline of an imported package and patches
a private reconstruction. Untouched part payloads survive export. Supply
business bindings again when reimporting the file.

| Edit | Result |
| --- | --- |
| Write a value or formula | Accepted in supported cells, including missing cells inside the grid. |
| Insert a missing cell | The worksheet dimension and row spans grow as needed. The cell inherits the row or column style. Tables, merged ranges, names and validation ranges keep their boundaries. |
| Edit a grouped or table result, a preserved-only cell or a merged non-anchor | Refused before committing the edit. |
| Change imported styling, layout or validation | Outside the supported patch operations. |
| Calculate an output that depends on unsupported content | The calculation reports a diagnostic. Unrelated unsupported formulas remain preserved. |
| Write new formulas or calculated caches into a 1904-date import | Refused. The original formulas remain in the package. |
| Export stale results or project an array into worksheet cells | Refused. |

The Rust session can impose a narrower grid bound and reports
`out_of_bounds` beyond it. The Python agent reports `invalid_reference`
outside Excel's grid. See [XLSX capabilities](docs/capabilities-xlsx.md),
[defined names](docs/defined-names.md) and [corpus results](docs/corpus-report.md).

## Source compiler profiles

The [source compiler](docs/source-graph-v27.md) generates executable Python
or Rust for a smaller set of formulas than the evaluators support. Check
the [coverage map](catalog/compiler-coverage.v1.json) before choosing this path.

| Profile | Added behavior |
| --- | --- |
| [2](docs/source-graph-v2.md) | Executable formula graphs |
| [3](docs/source-graph-v3.md) | Multiple sheets, quoted references, scalar errors, lazy `IF` and `IFERROR` |
| [4](docs/source-graph-v4.md) | Six comparison operators and [validation checks](docs/source-compiler-review-stage4.md) |
| [5](docs/source-graph-v5.md) | Origin-aware `AVERAGE` and the packaged CLI, with a [review brief](docs/compiler-review-brief.md) |
| [6](docs/source-graph-v6.md) | `XLOOKUP` with six argument positions, exact one-dimensional lookup, lazy scalar fallback and forward or reverse linear search |
| [7](docs/source-graph-v7.md) | Scalar `ABS` with the shared Forge numeric coercer |
| [8](docs/source-graph-v8.md) | Scalar `SIGN` with the shared Forge numeric coercer |
| [9](docs/source-graph-v9.md) | Scalar `SQRT` with the shared Forge numeric coercer (`#NUM!` for negatives) |
| [10](docs/source-graph-v10.md) | Scalar `LOG10` with the shared Forge numeric coercer (`#NUM!` for ≤0) |
| [11](docs/source-graph-v11.md) | Scalar `INT` with the shared Forge numeric coercer (floor toward −∞) |
| [12](docs/source-graph-v12.md) | Scalar `LN` with the shared Forge numeric coercer (`#NUM!` for ≤0) |
| [13](docs/source-graph-v13.md) | Scalar `EXP` with the shared Forge numeric coercer (`#NUM!` on overflow) |
| [14](docs/source-graph-v14.md) | Scalar `DEGREES` with the shared Forge numeric coercer (factor `180/π` first; non-finite → `#NUM!`) |
| [15](docs/source-graph-v15.md) | Scalar `RADIANS` with the shared Forge numeric coercer (factor `π/180` first; non-finite → `#NUM!`) |
| [16](docs/source-graph-v16.md) | Scalar `TRUNC` with the shared Forge numeric coercer (toward zero; optional `num_digits`) |
| [17](docs/source-graph-v17.md) | Nullary `PI` (platform binary64 π; nested `DEGREES(PI())=180`) |
| [18](docs/source-graph-v18.md) | Scalar `COS` (shared coercer + platform cosine; `COS(0)=1`; MS half-angle nests) |
| [19](docs/source-graph-v19.md) | Scalar `SIN` (shared coercer + platform sine; `SIN(0)=0`; MS half-angle nests) |
| [20](docs/source-graph-v20.md) | Scalar `ISNUMBER` (type-test; TRUE for numbers / date serials; text/logicals/blanks/errors → FALSE) |
| [21](docs/source-graph-v21.md) | Scalar `ISTEXT` (type-test; TRUE for text including empty text; numbers/logicals/blanks/errors → FALSE) |
| [22](docs/source-graph-v22.md) | Scalar `ISBLANK` (blank-test; TRUE for empty cell; empty text/numbers/logicals/text/errors → FALSE) |
| [23](docs/source-graph-v23.md) | Scalar `ISLOGICAL` (type-test; TRUE for Boolean TRUE/FALSE; numbers/text/blanks/errors → FALSE) |
| [24](docs/source-graph-v24.md) | `XLOOKUP` approx/wildcard `match_mode` `-1/0/1/2` with linear search; binary `±2` refused |
| [25](docs/source-graph-v25.md) | Scalar `ISNA` (TRUE only for `#N/A`; other errors/values → FALSE) |
| [26](docs/source-graph-v26.md) | Scalar `ISERR` (TRUE for any supported error except `#N/A`; `#N/A` and non-errors → FALSE) |
| [27](docs/source-graph-v27.md) | Scalar `ISERROR` (TRUE for any supported error including `#N/A`; non-errors → FALSE) |

The packaged `workbook-forge-compile` defaults to profile 27. Profile 6 excludes
approximate, wildcard and binary lookup modes and multi-cell spill results.
Profile versions are independent of workbook model versions.

## Project map

Start with the [vision](docs/vision.md), [product specifications](docs/product-specifications.md)
and [compiler pipeline](docs/specs/compiler-pipeline.md) for design decisions.

| Location | Contents |
| --- | --- |
| [Architecture boundaries](docs/architecture-boundaries.md) | Core, SDK adapters, and Formula Lab ownership, dependency directions, and crossing contracts |
| [Python](python/workbook_forge/), [Rust](rust/) and [native bridge](native/) | Independent engines, workbook models, OOXML adapters and optional PyO3 integration |
| [Catalogs](catalog/) | Function inventory, primitive definitions, agent operations, extraction patterns, licenses and schemas |
| [Shared cases](fixtures/formula-cases.jsonl) | Expected outcomes for both evaluators |
| [Specifications](docs/specs/) and [schemas](schemas/) | Current contracts and machine-readable formats |
| [Proposals](docs/specs/proposed/README.md) | Proposed changes, dependencies and open decisions. Current contracts take precedence. |
| [Delivery record](docs/toolkit-delivery.md), [run history](docs/run-history.md) and [receipts](receipts/) | Checkpoints, implementation evidence and Excel preflight packages |

Rust embeds copies of the agent, extraction and primitive catalogs and the
primitive expression schema. After changing formula mappings, run
`python tools/sync_extraction_catalog.py --write` and
`python tools/sync_primitive_catalog.py --write` to refresh the projections.
Contract tests check the embedded copies for drift.

## Status

| Measure | Count |
|---|---|
| Functions implemented and conformance-tested in both engines | 471 |
| Inventory functions that are still catalog-only | 50 of 521 |
| Shared fixture cases | 4,938 |
| Native primitive interface | 9 functions and 10 binary operators in each language |
| Agent workbook operations | 9 |
| XML extraction patterns | 10 |
| Detailed semantic specs | 471 |
| Formula and compatibility source records | 503 |
| Committed Excel Desktop observations for the scenario | 0 |

### How to interpret coverage

The [function catalog](catalog/formulas.json) records the implemented
functions and their sources. The [behavior profiles](docs/behavior-profiles.md)
explain choices that can change the result. Some common cases deserve a
closer look.

| If the workbook uses | Check |
| --- | --- |
| Dates and business calendars | [Date text](docs/date-text-functions.md) accepts unambiguous forms. Review the workbook's date system before editing. |
| `NOW`, `TODAY`, `RAND`, `RANDBETWEEN`, `RANDARRAY` | [Calculation context](docs/volatile-functions.md) controls time and randomness for one pass. |
| `IRR`, `XIRR`, `RATE` | Both engines use Newton's method under the [cash-flow profile](docs/behavior-profiles.md#cash-flow-finance). |
| `SEQUENCE`, `FILTER`, `SORT`, `UNIQUE`, `TEXTSPLIT` | [Formula results](#python-quick-start) retain their shape in memory. Worksheet spills and [Excel in-cell arrays](docs/in-cell-arrays.md) have separate limits. |
| `OFFSET` and `AREAS` | `OFFSET` needs a written cell or range. A reference union such as `(A1,B1)` is calculated only as the whole argument of `AREAS`; anywhere else it is refused as `unsupported_formula`. A space intersection works wherever a reference does; both sides must name the same sheet, or both be unqualified. |
| Conditional aggregation, text or numeric conversions | Check [criteria rules](docs/behavior-profiles.md#criteria-and-conditional-aggregation) and [text limits](docs/behavior-profiles.md#text-limits-and-number-to-text-conversion) against your inputs. |

### Excel evidence

The [committed scenario receipt](receipts/canonical-operating-scenario/receipt.md)
records package preparation. Its Excel Desktop step is pending. Two historical
checks are described in the [delivery record](docs/toolkit-delivery.md) and
[Excel observation notes](docs/excel-observations.md). The September 28,
2026 SDK run reported 12 of 12 cell checks in Excel 16.113.2. The October 14
scalar scenario used Excel 16.113.4. Neither run has a committed receipt.
The October file contained a machine-local path.

The [export acceptance criteria](docs/specs/red-flags.md) also cover spill
placement, volatile functions, iteration and Excel-specific behavior. The
combined headless workflow is pending that verification. For details, see
the [evidence grades](docs/evidence-grades.md) and the receipt tools
[`canonical_excel_receipt.py`](tools/canonical_excel_receipt.py) and
[`excel_oracle.py`](tools/excel_oracle.py).

### Defined names and support labels

Both engines resolve [Excel defined names](docs/defined-names.md) at workbook
or sheet scope, including dependencies through other names. The names are
read-only. Use the linked guide for supported references, typed refusals,
and how the two export paths handle `xl/workbook.xml`.

| Catalog label | Meaning |
| --- | --- |
| `catalogued` | The inventory includes the function. |
| `parsed` | The parser recognizes the syntax. Evaluation is incomplete. |
| `evaluated` | The language engine implements the operation. A shared fixture is still missing. |
| `conformance-tested` | Both engines pass at least one shared fixture for the feature or function. |

The `semantic_specs` entries record arguments, return shape, behavior, known
limits and source IDs. A fixture establishes agreement on that case. A
current Excel observation requires a separate receipt.

## Evaluator resource limits

| Limit | Maximum |
| --- | ---: |
| Formula length in UTF-16 code units | 8,192 |
| Nested function calls | 64 |
| Nested parentheses | 96 |
| Wildcard matching steps per evaluation | 5,000,000 |

Both engines process long unary, postfix and left-associated arithmetic
chains iteratively. Wildcard literals use per-character Unicode lowercase
expansion. Locale-specific Excel collation remains unmodeled.

## Python quick start

After [installing the package](#python-and-the-agent-sdk), call `evaluate`
with an Excel formula and a mapping of cell addresses to values.

```python
from workbook_forge import evaluate

result = evaluate("=IF(A1>2, SUM(A1:A3), 0)", {"A1": 3, "A2": 4, "A3": 5})
print(result)  # 12
```

For formulas that return rectangular arrays, use the shape-preserving API.

```python
from workbook_forge import ArrayValue, evaluate_result

result = evaluate_result("=SEQUENCE(2, 3, 10, 10)")
assert isinstance(result, ArrayValue)
print(result.shape, result.rows)  # (2, 3), ((10.0, 20.0, 30.0), (40.0, 50.0, 60.0))
```

FILTER works with a vertical row mask or horizontal column mask. Binary comparisons and arithmetic build elementwise masks, with scalar operands broadcast across the array shape.

```python
result = evaluate_result(
    '=FILTER(A1:B3,(B1:B3="apples")*(A1:A3="east"),"")',
    {
        "A1": "east", "B1": "apples",
        "A2": "west", "B2": "apples",
        "A3": "east", "B3": "pears",
    },
)
print(result.rows)  # (("east", "apples"),)
```

`evaluate_result` also materializes a top-level cell range as an `ArrayValue`. The scalar `evaluate` API returns `#VALUE!` for top-level arrays or ranges. FILTER, SORT, and UNIQUE return bounded, shape-preserving formula results. Worksheet spill placement remains outside the evaluator.

Look up a function’s category and implementation status in the catalog.

```python
from workbook_forge.catalog import function_status, implementation_patterns, lookup_function

print(lookup_function("XLOOKUP")["category"])
print(function_status("SUM", "python"))  # conformance-tested

patterns = implementation_patterns()
print(patterns["patterns"][0]["id"])
```

The `.xlsx` adapter uses only Python's standard library.

```python
from workbook_forge.toolkit import operating_scenario
from workbook_forge.workbook import Workbook
from workbook_forge.xlsx import export_xlsx

export_xlsx(operating_scenario(), "source.xlsx")  # a synthetic workbook to edit

with Workbook.open("source.xlsx") as book:
    print(book.get("Assumptions", "B1").value)  # 20
    book.set_value("Assumptions", "B1", 25)
    book.set_formula("Assumptions", "C1", "=B1*2")
    book.save_as("updated.xlsx")

with Workbook.open("source.xlsx") as book:
    book.calculate_cells_to("calculated.xlsx", ["Forecast!F3"])
```

`calculate_cells_to` writes a new workbook after calculating the requested formula and dependencies. It refuses the operation if the dependency closure crosses the bounded evaluator's supported features.

Package limits, dependency-closure bounds, and the adapter's supported scope are described in [`docs/behavior-profiles.md`](docs/behavior-profiles.md#workbook-adapter).

## Behavior and history

[`docs/behavior-profiles.md`](docs/behavior-profiles.md) summarizes detailed behavior by function family, including every Workbook Forge profile that still needs an Excel check. [`docs/run-history.md`](docs/run-history.md) records what each run added.

## Adding a worksheet function

Both engines must grow together. The short checklist, fixture-source rule, and
map of shared numeric helpers are in
[`docs/shared-numeric-kernels.md`](docs/shared-numeric-kernels.md). Expected
fixture values come from Microsoft docs, published tables, or hand arithmetic —
never from either engine. After wiring, refresh extraction / coverage /
capability / insights tools named in that page, then run the gate below.

## Verification

The full local check uses the checkout's `.venv`, Rust with `rustfmt` and
`clippy`, the `wasm32-unknown-unknown` target, and Node.js with npm and
`--experimental-strip-types` support. The `wasm-bindgen` CLI must match
the version pinned in [rust/Cargo.lock](rust/Cargo.lock). From the repository
root with the Python environment activated, install the development packages
and check the tool versions.

```sh
python -m pip install -r requirements-dev.lock
rustup target list --installed
wasm-bindgen --version
node --version
```

Run the full gate before submitting a change.

```sh
bash tools/gate.sh
```

The gate rebuilds the native bridge, checks Python and Rust, builds the WASM
engine, runs the browser engine and Formula Lab Node suites, and compares
function notes with the catalog. It rejects unapproved Python test skips
and records logs by commit under `.verification/gates/`. Browser interaction
tests and Excel Desktop observations are separate.

For a focused check during development, choose the relevant command.

```sh
python -m pytest -q python/tests/test_readme_examples.py python/tests/test_context_counts.py
python -m ruff check python tools examples setup.py
(cd rust && cargo fmt --check && CARGO_TARGET_DIR="$PWD/target" cargo check --locked)
(cd rust && CARGO_TARGET_DIR="$PWD/target" cargo test --locked)
(cd rust && CARGO_TARGET_DIR="$PWD/target" cargo clippy --all-targets --locked -- -D warnings)
```

### Performance checks

Follow the [performance guide](docs/performance.md) for benchmark scope and
interpretation. To measure agent reads, build the Rust JSON-lines example
and run the [page benchmark](tools/agent_page_benchmark.py) from the repository
root. It checks both adapters on a 10,000-cell model before and after an edit.

```sh
(cd rust && CARGO_TARGET_DIR="$PWD/target" cargo build --locked --release --example agent_workbook)
python tools/agent_page_benchmark.py
```

The Rust [dependency graph](docs/specs/persistent-graph-spike.md#integration-on-2026-12-13)
keeps edges across edits. Compare a one-row edit with a change that affects
thousands of formulas. Run both release examples on the same machine.

```sh
cargo run --locked --release --manifest-path rust/Cargo.toml --example incremental_benchmark
cargo run --locked --release --manifest-path rust/Cargo.toml --example command_latency
```

The first measures session edits and calculation. The second measures the
Rust command path after a warm-up and compares final values with a fresh
calculation. Browser rendering and opening the file occur outside that timed
path. The [source compiler benchmarks](docs/compiler-benchmarks.md) measure
a different workflow. For library-to-library XLSX/XML timing, use
[tools/bench](docs/benchmarking.md).

### Dependencies and packaging

The Rust core uses Serde for the typed interchange model and quick-xml/zip for
low-level file decoding. The optional Python extension uses PyO3. The default
Python runtime uses only the standard library. Exact dependency versions,
permissive licenses, and source checksums are
recorded in `catalog/dependency-licenses.json` and checked against both lockfiles.
Before bumping a crate, run `python tools/review_crate_licenses.py` (add `--all`
to list every locked package). It reports version or registry-checksum
drift, missing reviews, license-file checksum drift against the local cargo
registry cache (or `license-files=not available` when that cache is missing),
and non-permissive SPDX expressions without editing the catalog. The accepted
SPDX list is imported from `workbook_forge.catalog`, the same source the policy
tests use.
`tools/verify_toolkit.sh` is the part of the gate that compares both engines. To run it alone, install the
verified development lock and explicitly build the optional bridge first.

```sh
python -m pip install -r requirements-dev.lock
WORKBOOK_FORGE_BUILD_NATIVE=1 python -m pip install --no-build-isolation -e .
WORKBOOK_PYTHON=python bash tools/verify_toolkit.sh
```

Pure Python examples work without the bridge. Install the bridge before
running cross-engine comparisons. For a wheel smoke check, activate a fresh
environment containing the installed wheel, then copy the checker outside
the source checkout and run it there.

```sh
WORKBOOK_SMOKE_DIR="$(mktemp -d)"
cp tools/verify_installed.py "$WORKBOOK_SMOKE_DIR/"
cd "$WORKBOOK_SMOKE_DIR"
python verify_installed.py results --require-pure
```

The output directory must be new. For an optional native wheel, select
`--backend rust` instead of `--require-pure`. The checker verifies that imports
come from the installed package and exercises its bundled catalogs.

Dependency updates target current stable releases. Refresh the development lock
with `uv pip compile pyproject.toml --extra test --upgrade --generate-hashes -o requirements-dev.lock`,
refresh both Cargo lockfiles, review changed licenses, and rerun the complete gate.
The lockfiles identify tested dependencies. The Python and Rust manifests
state the minimum supported language versions.

## License and source policy

[MIT](LICENSE) covers the original project code. All runtime, development
and transitive dependencies require a permissive license. A dual-licensed
package qualifies when at least one option appears on the accepted list.

- Accepted SPDX licenses are MIT, MIT-0, Apache-2.0, BSD-2-Clause,
  BSD-3-Clause, 0BSD, ISC, Zlib, PSF-2.0, Unicode-3.0, Unicode-DFS-2016,
  BSL-1.0, CC0-1.0 and Unlicense.
- Excluded licenses include GPL, LGPL, AGPL, MPL, EPL, EUPL, CDDL, SSPL and BUSL.
- [Project policy tests](python/tests/test_project_policy.py) check installed
  Python dependencies, Rust crate reviews and npm lockfiles.

The catalogs link to Microsoft sources for provenance. They record names
and categories without copying function descriptions. The [open-source
patterns](catalog/open_source_patterns.json) record license evidence and
adoption decisions. The Python wheel installs catalogs in
`share/workbook_forge/catalog`. Development uses the source-tree copy.
Jev is an advisory development reviewer and has no runtime role.
