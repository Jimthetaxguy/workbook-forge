# Workbook Forge

**North Star:** [docs/vision.md](docs/vision.md). Compiler stages and shared-model contract: [docs/specs/compiler-pipeline.md](docs/specs/compiler-pipeline.md). Red-flag specs: [docs/specs/red-flags.md](docs/specs/red-flags.md).

Current state: the versioned workbook model, the operating-scenario calculation binding, Python/Rust calculation, canonical export, and Python intake are in place. Both engines write the canonical binding's calculation report (`schemas/calculation-report.v1.schema.json`). `CalculationSession` in each lane writes the session report (`schemas/calculation-report.v2.schema.json`). Python intake can also print a summary, a Markdown scan, a cell map, or those two views together. Serialized models, those views, and the report name a file by a `sha256` fingerprint and by package-part names. They do not copy the path you passed. A target-gated Rust/WASM byte API now opens, edits, calculates, and exports imported workbooks in a browser runtime; it is still a library prototype, not an MCP endpoint. Main now has a browser canvas at `web/univer-spike`. The browser command session keeps an append-only event log (schema v1) in memory for edit, undo, and redo intents and for replay. That log is not durable, not the sealed cell-store log in the North Star, not a third workbook schema, and not an Excel observation. Replay of an imported workbook checks the baseline sha256 and byte length, and checks that the engine's recomputed calc deltas match the recorded ones. Excel Desktop evidence exists but none of it is committed. On 2026-10-14, Excel 16.113.4 observed the canonical scalar operating scenario (open, edit, full recalculation, save, reimport); that receipt is uncommitted because the saved package held a machine-local path. The earlier SDK export round trip of 12 of 12 cell checks (Excel 16.113.2, 2026-09-28) has no receipt in this tree either. Next: sanitise and commit the scalar receipt with a value-level regression link, then close the full red-flag Spec 2 (export parity) gate, including spill placement, volatile, iterative and quirk cases. The receipt harness is `tools/excel_oracle.py`, driven by `tools/canonical_excel_receipt.py`. The joined headless workflow waits until that gate is closed. See the [compiler pipeline spec](docs/specs/compiler-pipeline.md) and [model versioning](docs/specs/model-versioning.md).

**Workbook Forge is an SDK for Excel in formats agents can use.** Its goal is to
make supported workbook data, formulas, dependencies, presentation, and business
inputs available as structured objects that agents can inspect, calculate,
compose, and deliver back as editable Excel workbooks.

The SDK implements spreadsheet primitives and workbook calculation independently
in Python and Rust. Each language has its own formula evaluator, typed
expressions, workbook validation, dependency calculation, editing sessions, and
conservative `.xlsx` reader, generator, and patch writer.

The Python distribution, import package, and Rust crate use the consistent name `workbook_forge`.

Workbook workflows connect sheets and named inputs, calculate dependent outputs,
apply validated input changes, and exchange supported workbook content with Excel.
The operating scenario demonstrates the behavior with public synthetic data:

| Named output | Unit price 20 | Unit price 25 |
| --- | ---: | ---: |
| Total revenue | 7,400 | 9,250 |
| Total profit | 1,440 | 3,290 |
| Break-even units per period | 83.3333 | 58.8235 |

Each language computes those results using its own code. Shared test data checks
agreement and established expected values; it does not replace either implementation.

## Choose an entry point

| Task | Start here |
| --- | --- |
| Read the North Star (Excel compiler, three directions, build rules) | [Vision](docs/vision.md) |
| Understand how intake, Python/Rust, agents/apps and OOXML fit as one compiler | [Compiler pipeline and shared-model contract](docs/specs/compiler-pipeline.md) |
| Compile supported workbook formulas to executable Rust/Python, translate edited source, and export it | [Source compiler profile 6](docs/source-graph-v6.md) and [four-route benchmarks](docs/compiler-benchmarks.md) |
| Inspect every pinned function's Python/Rust implementation and translation status | [Versioned compiler coverage mapping](catalog/compiler-coverage.v1.json) |
| Red-flag build contracts (schema, export parity, detectors, model versioning) | [Red-flag specs](docs/specs/red-flags.md) |
| Run a formula against supplied cell values | [Python evaluator](#python-quick-start) |
| Compose calculations with named inputs and no workbook | [Native primitives](docs/primitives.md) |
| Author or modify a workbook and calculate its outputs | [Programmable workbooks](#programmable-workbooks) |
| Inspect XML records, formulas and source locations | [Extraction guide](docs/extraction-patterns.md) |
| See which XLSX shapes and features are supported, kept as-is, or refused | [XLSX capabilities](docs/capabilities-xlsx.md) and [corpus report](docs/corpus-report.md) |
| Give an agent bounded workbook operations | [Agent quick start](#agent-sdk-quick-start) and [operation contract](docs/agent-protocol.md) |
| Understand product goals and planned behavior | [Product specifications](docs/product-specifications.md) |
| Assess behavior and verification limits | [Behavior profiles](docs/behavior-profiles.md) and [delivery evidence](docs/toolkit-delivery.md#current-state-findings) |

Use Python 3.12 or later for the Python package. From a source checkout:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

Rust consumers need Rust 1.88 or later. The standalone examples under `rust/examples/`
run with Cargo; they do not require Python. The examples below use synthetic data
and write only to new output paths.

## What agent-ready means

The product contract is to preserve workbook meaning across three surfaces:

| Surface | Purpose | Current status |
| --- | --- | --- |
| Python and Rust SDKs | Construct and execute workbook operations through typed primitives | Independent implementations for the supported profile |
| Structured interchange and reports | Give agents cell identities, formulas, named bindings, constraints, calculated values, revisions, and diagnostics | Versioned workbook JSON, a shared calculation report, intake views, and a JSON CLI exist |
| Editable Excel files | Exchange workbooks with people and existing Excel workflows | Bounded generation/import/export exist; complete live Excel roundtrip acceptance remains outstanding |

The agent SDK exposes nine schema-described operations through independent
Python and Rust adapters: discover, describe, read, calculate, explain,
preview_inputs, set_inputs, edit, and export. Focused views page through a sheet,
range, or output's dependency closure. Previews calculate before/after results
without mutating the session; edits and exports require an expected revision.
Explanations retain source formulas and distinguish calculated values from
imported caches. Application names such as `unit_price` remain explicit bindings
supplied by the author or caller.

Both implementations provide a JSON-lines tool transport, and Python exposes
the same operations as callable dictionaries for agent-framework integration.
An MCP server and automatic business meaning inference remain future work.

The core promise is a workbook's supported meaning and executable behavior,
with clear reports for features that can only be preserved. JSON, human-readable
views, and tool calls are interfaces to that meaning, not separate calculation
implementations. See the [agent interface direction](docs/toolkit-delivery.md#agent-interface-direction)
and the [versioned operation contract](docs/agent-protocol.md) for the interface
and its acceptance evidence.

## Native spreadsheet primitives

Spreadsheet calculations are also available without creating a workbook. The
`primitives` modules expose nine native functions in each language and
inspectable compositions of calls, named inputs and operators. They reuse each
language's independent evaluator directly; no Excel file, cell addresses or
formula-string translation is required. Native compositions and cell-based
workbook expressions are currently separate APIs. Explicit transformation between
them is the [next proposed milestone](docs/toolkit-delivery.md#next-integration-milestone-one-authored-calculation).

```python
from workbook_forge import primitives as xl

quantity = xl.call("SUM", xl.input("volumes"))
revenue = quantity * xl.input("unit_price")
result = revenue.evaluate({"volumes": xl.range_values([[100], [120], [150]]), "unit_price": 25})
assert result == 9250
assert "excel.SUM" in revenue.inspect()["operations"]
```

The [primitive contract](docs/primitives.md) explains direct calls, composition,
value types and known compatibility differences. The catalog identifies both
public language entry points and distinguishes inherited reference documentation
from the implemented behavior. Extraction, programmatic workbook creation and
editable Excel output remain part of the platform; a spreadsheet-like interface
is a later use of the same foundation.

## Agent SDK quick start

After installing the Python package, an agent host can register the schemas from
`operation_catalog()` and route chosen calls through one owned adapter:

```python
from workbook_forge.agent import AgentWorkbook, operation_catalog
from workbook_forge.toolkit import operating_scenario

tools = operation_catalog()["operations"]
workbook = AgentWorkbook(operating_scenario(), output_dir="exports")
context = workbook.call("read", {"output": "profit", "limit": 10})
proposal = {"values": {"unit_price": 25}, "expected_revision": 0}
preview = workbook.call("preview_inputs", proposal)
assert preview["ok"] and not preview["result"]["applied"]
changed = workbook.call("set_inputs", proposal)
assert changed["ok"]
result = workbook.call("explain", {"output": "profit", "expected_revision": 1})
assert result["ok"] and result["result"]["value"] == 3290
exported = workbook.call("export", {"filename": "scenario.xlsx", "expected_revision": 1})
assert exported["ok"]
```

For a process boundary, start either independent runner and write one JSON
request per line to stdin. Replies carry the call ID, revision, and either a
structured result or an error. EOF closes the transient session.

```sh
workbook-forge agent --scenario --output-dir exports-python
cargo run --manifest-path rust/Cargo.toml --example agent_workbook -- --scenario --output-dir exports-rust
```

```json
{"id":"step-1","operation":"discover","arguments":{}}
{"id":"step-2","operation":"describe","arguments":{}}
{"id":"step-3","operation":"read","arguments":{"output":"profit","limit":10}}
```

To load a workbook, replace `--scenario` with its path and add `--bindings` with
an explicit input/output JSON file. The host selects the source and export
directory; tool calls cannot read arbitrary paths. Imported agent edits allow
value/formula changes to existing cells and to absent cells inside Excel's
grid (inserted on export). Style edits, grouped or table results,
preserved-only cells, merged non-anchor cells, and addresses outside the grid
are rejected before committing. Requests are bounded to 1 MiB, responses to 256 KiB, and context
pages to 100 cells, with explicit continuation and truncation metadata.

A bindings file for `agent`, `run` and `inspect` names each input and output
cell. Inputs need a `kind` (`number`, `text` or `boolean`) and may add
`required` (default `true`), `min`, `max` (numbers only) and `choices` (1 to 32
values). Save this as `bindings.json` beside a `scenario.xlsx` from
`workbook-forge scenario --xlsx scenario.xlsx`:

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

`workbook-forge calculate --bindings` reads the canonical model's bindings
instead, which carry only `sheet` and `address`; it refuses `kind` and the
other input fields with `unknown_field` until typed bindings land
([spec 06](docs/specs/proposed/06-typed-bindings-model-v2.md)).

`python examples/agent_scenario.py NEW_DIRECTORY` records a deterministic replay
and verifies the exported workbook by reimport. It is a reproducible SDK example,
not an LLM agent. Live-agent evidence is tracked separately in the delivery record.

## Formula-aware XML extraction

Both languages have an independent OOXML pattern engine that matches namespace
and structural path. Ten built-in patterns cover cells, formulas, shared strings,
names, tables and their column formulas, validations, merged ranges and columns.
A formula record retains original text and source location, then uses the existing
formula parser to expose typed references, function categories and implementation
status from the 521-function catalog. Catalogued functions can remain unsupported.
Generate a new input with `workbook-forge scenario --xlsx scenario.xlsx`, then inspect it:

```python
from workbook_forge.extraction import extract_xlsx, pattern_catalog

patterns = pattern_catalog()["patterns"]
report = extract_xlsx("scenario.xlsx", patterns=["formula"], sheet="Forecast", limit=20)
for record in report["records"]:
    print(record["cell"], record["text"], record["data"]["analysis"])
```

```sh
workbook-forge extract scenario.xlsx --pattern formula --pattern validation --limit 20
cargo run --manifest-path rust/Cargo.toml --example extract_xlsx -- scenario.xlsx --pattern formula --limit 20
```

Shared-formula followers can expose a derived expression using the master's
relative and absolute references. This is inspection only: the existing grouped
formula calculation/edit protections remain. Invalid groups return diagnostics
and original text. Extraction is read-only, paginated, and bounded; extension XML
with cell-shaped tags cannot become worksheet data. See the [extraction contract](docs/extraction-patterns.md)
and [report schema](catalog/extraction-report.schema.json).

## Programmable workbooks

The toolkit supports three connected workflows: extract a supported model from
Excel, build and execute a tool without Excel, and produce an editable workbook.
Python runs its own implementation by default and does not call Rust. The Rust
crate independently implements the same model and calculation contract. Shared
cases compare their behavior. Application input names bind to cells and are
distinct from Excel defined-name formulas.

Install the pure Python package with `pip install .`; no Rust toolchain or native
extension is required. The Python example below is the older toolkit form:
`operating_scenario()` generates the workbook, and `export_xlsx` and
`import_xlsx` apply a preservation-aware patch. The canonical path is
`workbook-forge intake` and `workbook-forge calculate`, in the command
examples that follow.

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
```

```sh
workbook-forge scenario --inputs '{"unit_price":25}' --xlsx scenario.xlsx
workbook-forge inspect scenario.xlsx
workbook-forge capabilities
workbook-forge intake scenario.xlsx --summary
workbook-forge intake scenario.xlsx --paired
workbook-forge calculate fixtures/operating-scenario.workbook.json
cargo run --manifest-path rust/Cargo.toml --example operating_scenario
cargo run --manifest-path rust/Cargo.toml --example xlsx_scenario -- generate rust-scenario.xlsx
cargo run --manifest-path rust/Cargo.toml --example xlsx_scenario -- edit rust-scenario.xlsx rust-updated.xlsx 25
```

`workbook-forge intake` and `workbook-forge calculate` are the canonical path. The
`scenario`, `inspect`, and `capabilities` commands, and the Rust examples in
the block above, are the older toolkit form (generate and preservation-aware
patch). `intake` prints the canonical model. `--summary`, `--markdown`, `--map`,
and `--paired` are views of that same model. `calculate` prints the shared
report for a canonical JSON file or an `.xlsx` file. `--model` and `--xlsx`
write new files and do not replace the input. `workbook-forge --help` lists the
commands with examples, `workbook-forge COMMAND --help` describes each option, and
`workbook-forge --version` prints the installed version. A failure on stderr is one JSON
object with `error` and, when the failure has a stable name, `code`; the message
names the argument at fault (`source`, `--bindings file`, `--inputs`, `--xlsx file`)
but never its path. Duplicate
keys in a canonical document or in an agent request are refused. A document
nested deeper than 128 containers is refused with `resource_limit`.

Python typed expressions expose separate copy anchors and use the Python parser:

```python
from workbook_forge.expressions import CellReference, Expression

price = Expression.reference(CellReference(1, 2, "Assumptions", True, True))
quantity = Expression.reference(CellReference(2, 2))
formula = price * quantity
print(formula.copy(rows=1).formula)
```

`WorkbookModel` accepts a versioned interchange document or a sequence of sheet
names, explicit input/output bindings, and atomic cell edits. `to_dict()` returns
a detached snapshot. Calculation reports identify their model revision,
evaluated cells, diagnostics, and stale status. Incremental sessions operate in
process; there is no durable database or distributed synchronization promise.

An optional PyO3 bridge permits explicit comparison with the Rust implementation.
Install development requirements first, then build the bridge with
`WORKBOOK_FORGE_BUILD_NATIVE=1 pip install --no-build-isolation -e .`.
Select it with `operating_scenario(backend="rust")`,
`WorkbookModel(..., backend="rust")`, or `workbook-forge scenario --backend rust`.
Selecting an unavailable Rust bridge raises an explicit error; Python never
silently substitutes Rust for its own implementation.

Rust's `workbook_forge::xlsx` module is the same older toolkit form: it generates
a workbook and applies a preservation-aware patch. It provides its own
import/export workflow and uses only low-level ZIP/XML libraries. The Rust
examples run without Python. Fresh generation supports sparse authored models
in either language. Rust's preservation-aware imported editing accepts
existing-cell content edits and absent-cell value/formula insertion within
the session grid bound. It refuses insertion into merged non-anchor cells or
outside that bound (`out_of_bounds`), imported style/layout/validation changes,
1904 formula calculation and edits, and grouped/table result edits. Python's
imported export follows the same insertion rules against Excel's grid; its
agent reports an address outside the grid as `invalid_reference`. An inserted
cell grows the worksheet dimension and row spans and takes the row or column
style; it does not extend a table, defined name, merged range, or validation
range to cover it. Defined names are read-only and calculated
([docs/defined-names.md](docs/defined-names.md)).

In this older toolkit form, imported packages retain an immutable baseline.
Supported edits and results are patched into a private reconstruction,
preserving untouched part payloads.
Unsupported formulas outside the selected output closure remain preserved;
dependencies on unsupported content fail explicitly. Export refuses array spill
placement, stale results, and unsupported changes to imported structure/styles.
Input bindings are explicit application metadata and must be supplied again
when importing an XLSX. Nonpositive scenario contribution margin produces
`#N/A` for break-even units. Imported 1904-date workbooks preserve formula text
but cannot receive new formulas or calculated caches through this toolkit.

See [toolkit delivery](docs/toolkit-delivery.md), the
[capability map](catalog/workbook-capabilities.json), and
[Excel observations](docs/excel-observations.md) for supported boundaries and evidence.

The Microsoft function index currently contributes 521 named entries across its published categories. That inventory is a vocabulary and discovery aid, not a claim that every function has a complete behavioral specification or is supported by the evaluator. Availability labels are preserved when the source exposes them; desktop availability can vary by Excel build and rollout.

## Project map

- `catalog/function_inventory.json` — dated snapshot of function names, source categories, and linked provenance.
- `catalog/formulas.json` — implementation statuses, source links, and detailed semantic specs for the current evaluator slices.
- `catalog/open_source_patterns.json` — permissively licensed (no copyleft) architecture references, license evidence, adaptation decisions, and provenance; no source code is copied.
- `catalog/open-source-patterns.schema.json` — schema for the permitted-source pattern catalog.
- `catalog/formula-support.schema.json` — JSON Schema for the support catalog and semantic glossary.
- `fixtures/formula-cases.jsonl` — language-neutral expected outcomes loaded by both evaluators.
- `python/workbook_forge/` — independent standard-library formula and workbook engines, typed expressions, catalog API, and `.xlsx` adapter.
- `rust/` — standalone Rust formula evaluator, typed model, calculation sessions, independent `.xlsx` adapter, and examples.
- `native/` — optional PyO3 bridge to the Rust engine; pure Python does not require it.
- `catalog/primitive-catalog.json` and `docs/primitives.md` — native operation identities, language entry points, composition and explicit behavior profiles.
- `catalog/workbook-capabilities.json` — primitive support across read, construct, calculate, transform, and export.
- `catalog/agent-operations.json` — versioned operation descriptions and request/response schemas; a checked identical copy is embedded in the Rust crate.
- `catalog/extraction-patterns.json` and `catalog/extraction-report.schema.json` — structural patterns, formula mappings, and the extraction report contract.
- `docs/agent-protocol.md` — agent operation semantics, provenance, pagination, errors, and transport limits.
- `docs/extraction-patterns.md` — extraction semantics, provenance, shared-formula inspection, and resource limits.
- `docs/toolkit-delivery.md` — architecture, delivery evidence, dependency audit, and remaining acceptance gates.
- `docs/excel-observations.md` — independent Excel observation harness and its recorded evidence.
- `tools/gate.sh` — the one command that decides whether a commit is acceptable; `tools/` also holds installed-package checks, Excel observations, the review protocol tools, and catalog synchronization.
- `docs/behavior-profiles.md` — behavior notes and Workbook Forge profiles by function family, plus workbook adapter limits.
- `docs/run-history.md` — dated project activity and what each autoresearch run added, preserving the facts at each checkpoint.
- `.autoresearch/` — loop configuration (`config.json`) and the accepted-run ledger (`state.json`).
- `docs/specs/` — the specs in force: the compiler pipeline, the red-flag specs, model versioning rules and the model changelog; `schemas/` holds the canonical workbook schema.
- `docs/specs/proposed/` — proposed specs 01–15, not yet accepted contracts; its README gives the working order and the decisions waiting on James. Where a proposal conflicts with `CONTEXT.md`, `README.md` or a spec in force, those win.
- `docs/history/` — superseded briefs, notes and Jev advisory receipts, kept for the record.
- `receipts/` — preflight packages for the Excel round-trip harness.

Catalogs under `catalog/` are the maintained sources. Rust embeds the agent-operation,
extraction and primitive catalogs, along with the primitive expression schema,
so the crate works independently of this checkout. Contract tests check the
embedded copies for drift. After changing formula mappings, run
`python tools/sync_extraction_catalog.py --write` and
`python tools/sync_primitive_catalog.py --write` to refresh their projections
and Rust copies. Build outputs, local verification receipts, and
archives are ignored; they are not part of the distributed source.

## Status

| Measure | Count |
|---|---|
| Functions implemented and conformance-tested in both engines | 222 |
| Inventory functions that are still catalog-only | 299 of 521 |
| Shared fixture cases | 3,244 |
| Native primitive interface | 9 functions and 10 binary operators in each language |
| Agent workbook operations | 9 |
| XML extraction patterns | 10 |
| Detailed semantic specs | 222 |
| Formula and compatibility source records | 251 |
| Direct Excel Desktop observations | two runs, no committed receipt: the SDK export round trip of 12 of 12 cell checks (Excel 16.113.2, 2026-09-28) and the canonical scalar operating scenario (Excel 16.113.4, 2026-10-14). The scalar receipt is uncommitted because the saved package held a machine-local path; committing it with a value-level regression link is the next step |

The Python and Rust evaluators currently cover 222 functions, including scalar arithmetic, references, text and logical functions, the periodic financial functions FV, PV, PMT, NPER, IPMT, PPMT, CUMIPMT, CUMPRINC, EFFECT, NOMINAL, RRI, PDURATION, FVSCHEDULE, DOLLARDE, DOLLARFR, ISPMT, SLN, SYD, DB, DDB, VDB, AMORLINC, and AMORDEGRC (deprecated legacy), dates, lookups, `TEXTBEFORE`/`TEXTAFTER`, error predicates (`ISNA`, `ISERR`, `ISERROR`), `NA`, `COUNTBLANK`, six conditional aggregations (`COUNTIF(S)`, `SUMIF(S)`, `AVERAGEIF(S)`), conditional extrema (`MINIFS`, `MAXIFS`), date/time functions (`HOUR`, `MINUTE`, `SECOND`, `TIME`, `WEEKDAY`, `WEEKNUM`, `ISOWEEKNUM`, `DAYS360`, `YEARFRAC`, `WORKDAY`, `NETWORKDAYS`, `WORKDAY.INTL`, `NETWORKDAYS.INTL`, `COUPDAYBS`, `COUPDAYS`, `COUPDAYSNC`, `COUPNCD`, `COUPNUM`, `COUPPCD`), `DATEDIF` and the text readers `DATEVALUE` and `TIMEVALUE` (unambiguous forms only, see [docs/date-text-functions.md](docs/date-text-functions.md)), the volatile `NOW`, `TODAY`, `RAND`, `RANDBETWEEN` and `RANDARRAY` (one pinned clock and seed per recalculation, see [docs/volatile-functions.md](docs/volatile-functions.md)), and scalar rounding/remainder functions (`EVEN`, `ODD`, `INT`, `TRUNC`, `ROUND`, `ROUNDUP`, `ROUNDDOWN`, `MOD`, and `QUOTIENT`), plus parity predicates (`ISEVEN` and `ISODD`), plus factorial and combinatorics (`FACT`, `FACTDOUBLE`, `COMBIN`, `COMBINA`, `PERMUT`, and `PERMUTATIONA`), plus integer math (`GCD` and `LCM`), and bounded array generation with `SEQUENCE`, row/column ordering with `SORT`, and stable distinct-row/column selection with `UNIQUE`. Function batch 1 (2026-11-12) added scalar math and logical constants (`SQRT`, `POWER`, `EXP`, `LN`, `LOG`, `LOG10`, `PI`, `SIGN`, `CEILING`, `FLOOR`, `CEILING.MATH`, `FLOOR.MATH`, `MROUND`, `TRUE`, `FALSE`, `XOR`), range statistics (`PRODUCT`, `SUMSQ`, `SUMPRODUCT`, `MEDIAN`, `LARGE`, `SMALL`, `RANK.EQ`, `RANK`, `STDEV.S`, `STDEV.P`, `VAR.S`, `VAR.P`, `AVERAGEA`, `MODE.SNGL`), text, selection and dimensions (`CONCATENATE`, `EXACT`, `PROPER`, `REPT`, `REPLACE`, `VALUE`, `CHAR`, `CODE`, `CHOOSE`, `HLOOKUP`, `ROWS`, `COLUMNS`), and cash-flow finance (`NPV`, `IRR`, `XNPV`, `XIRR`, `RATE`, `MIRR`). `IRR`, `XIRR` and `RATE` use Newton's method as a Workbook Forge profile, because Microsoft documents their accuracy and number of tries but not their technique; see [docs/behavior-profiles.md](docs/behavior-profiles.md#cash-flow-finance). Circular trigonometry adds `SIN`, `COS`, `TAN`, `ASIN`, `ACOS`, `ATAN`, `ATAN2`, `DEGREES` and `RADIANS`. Hyperbolic trigonometry adds `SINH`, `COSH`, `TANH`, `ASINH`, `ACOSH` and `ATANH`; expected values are Microsoft's printed examples and independent hyperbolic identities, with `ACOSH` below 1 and `ATANH` outside (-1, 1) returning `#NUM!` as Workbook Forge profiles. Reciprocal trigonometry adds `COT`, `CSC`, `SEC`, `ACOT`, `COTH`, `CSCH`, `SECH` and `ACOTH`; expected values are Microsoft's printed examples and independent reciprocal identities, with `|number| >= 2^27` returning `#NUM!` as documented, `COT(0)` returning `#DIV/0!` as documented, and `ACOTH` outside `|number| > 1` returning `#NUM!`. Simple financial leftovers add `EFFECT`, `NOMINAL`, `RRI`, `PDURATION`, `FVSCHEDULE`, `DOLLARDE`, `DOLLARFR` and `ISPMT`; expected values are Microsoft's printed examples and independent closed-form arithmetic, with `npery`/`fraction` truncation and even-principal `ISPMT` profiles recorded where Microsoft is silent or conflicting. Type and information predicates add `TYPE`, `N`, `T`, `ERROR.TYPE` and `ISNONTEXT`; expected values are Microsoft's printed examples and table codes, with blank `TYPE`=1 and `T` over an error documented as Workbook Forge profiles. Bitwise operators and base conversion add `BITAND`, `BITOR`, `BITXOR`, `BITLSHIFT`, `BITRSHIFT`, `BASE` and `DECIMAL`; expected values are Microsoft's printed examples and independent binary arithmetic, with a left-shift result above `(2^48)-1` returning `#NUM!` as a Workbook Forge profile. Grid identity adds `ROW`, `COLUMN` and `ADDRESS`; expected values are Microsoft's printed examples and independent worksheet-bound arithmetic, with scalar first-row/leftmost-column results for multi-cell ranges and toward-zero truncation of fractional ADDRESS arguments as Workbook Forge profiles. Lookup and reference add `AREAS` and `OFFSET`; expected values are Microsoft's printed examples and independent arithmetic over the shifted cells. Union references are not parsed, so Microsoft's multi-area `AREAS` example cannot be entered; `OFFSET` requires a cell or range written in the formula. Text cleanup adds `CLEAN`, `UNICHAR` and `UNICODE`; expected values are Microsoft's printed examples, Microsoft's 0-through-31 and surrogate remarks, and independent Unicode code points. `CLEAN` keeps character 127; `UNICHAR` returns `#N/A` for UTF-16 surrogates; empty `UNICODE` is `#VALUE!` as a Workbook Forge profile.

Formulas may use the workbook's Excel defined names. Every engine (Python and Rust toolkit, Python and Rust canonical model) reads `definedName` from `xl/workbook.xml`, resolves workbook and sheet scopes case-insensitively, and calculates names that refer to absolute sheet-qualified cells or ranges, constants, formulas or other names, with dependencies through the name. Cycles, hidden and built-in `_xlnm.` names, external links, relative references and dynamic `INDIRECT` names are typed refusals; a name that uses `OFFSET` is calculated; `#REF!` targets give `#REF!` and unknown names `#NAME?`. Names are read-only: no edit or protocol operation changes them. The toolkit export writes `xl/workbook.xml` back byte-for-byte; the canonical writer writes each name back and renumbers `localSheetId` to the fresh sheet order. See [docs/defined-names.md](docs/defined-names.md).

Catalog status means:

- `catalogued`: included in the source-derived inventory.
- `parsed`: syntax is recognized, but evaluation is incomplete.
- `evaluated`: implemented in the language engine, but lacks a shared golden fixture.
- `conformance-tested`: both engines pass at least one shared golden fixture for the feature/function.

`conformance-tested` means fixture parity only; it is not a claim of full Excel compatibility. `semantic_specs` records arguments, return shape, behavior, known implementation limits, and source IDs where that detail has been researched.

## Evaluator resource limits

Both evaluators cap formulas at 8,192 UTF-16 code units and function nesting at 64 levels, matching documented Excel limits. Workbook Forge also caps parenthesis nesting at 96 levels and wildcard matching at 5,000,000 matching-state steps per formula evaluation. The latter two are local safety profiles. Long unary, postfix, and left-associated arithmetic chains are processed iteratively. Wildcard literal comparisons use per-character Unicode lowercase expansion; locale-specific Excel collation remains unmodeled. These limits and profiles protect evaluator resources and keep the engines aligned; shared fixtures establish parity, not Excel compatibility.

## Python quick start

From the repository root, install the package with `python -m pip install .`, then:

```python
from workbook_forge import evaluate

result = evaluate("=IF(A1>2, SUM(A1:A3), 0)", {"A1": 3, "A2": 4, "A3": 5})
print(result)  # 12
```

For formulas that return rectangular arrays, use the shape-preserving API:

```python
from workbook_forge import ArrayValue, evaluate_result

result = evaluate_result("=SEQUENCE(2, 3, 10, 10)")
assert isinstance(result, ArrayValue)
print(result.shape, result.rows)  # (2, 3), ((10.0, 20.0, 30.0), (40.0, 50.0, 60.0))
```

FILTER works with a vertical row mask or horizontal column mask. Binary comparisons and arithmetic build elementwise masks, with scalar operands broadcast across the array shape:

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

`evaluate_result` also materializes a top-level cell range as an `ArrayValue`. The scalar `evaluate` API returns `#VALUE!` for top-level arrays or ranges. FILTER, SORT, and UNIQUE return bounded, shape-preserving formula results; worksheet spill placement remains outside the evaluator.

To inspect the function glossary:

```python
from workbook_forge.catalog import function_status, implementation_patterns, lookup_function

print(lookup_function("XLOOKUP")["category"])
print(function_status("SUM", "python"))  # conformance-tested

patterns = implementation_patterns()
print(patterns["patterns"][0]["id"])
```

The `.xlsx` adapter uses only Python's standard library:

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

## Verification

One command decides whether a commit is acceptable:

```sh
bash tools/gate.sh
```

It rebuilds the native bridge from the checkout's `.venv`, runs both test suites,
ruff, clippy and rustfmt, builds the headless browser engine for wasm32 and runs
its Node tests (the `web/forge-engine` wasm32 build and its `npm test`), fails
on a skipped test, and files its log under
`.verification/gates/` by commit. The pieces it runs, for working on one side:

```sh
python -m pytest -q
python -m ruff check python tools examples setup.py
(cd rust && cargo fmt --check && CARGO_TARGET_DIR="$PWD/target" cargo check --locked && CARGO_TARGET_DIR="$PWD/target" cargo test --locked && CARGO_TARGET_DIR="$PWD/target" cargo clippy --all-targets --locked -- -D warnings)
```

The Rust core uses Serde for the typed interchange model and quick-xml/zip for
low-level file decoding. The optional Python extension uses PyO3. The default
Python runtime uses only the standard library. Exact dependency versions,
permissive licenses, and source checksums are
recorded in `catalog/dependency-licenses.json` and checked against both lockfiles.
Before bumping a crate, run `python tools/review_crate_licenses.py` (add `--all`
to list every locked package). It is read-only: it reports version or checksum
drift, missing reviews, and non-permissive SPDX expressions without editing the
catalog.
`tools/verify_toolkit.sh` is the part of the gate that compares both engines. To run it alone, install the
verified development lock and explicitly build the optional bridge first:

```sh
python -m pip install -r requirements-dev.lock
WORKBOOK_FORGE_BUILD_NATIVE=1 python -m pip install --no-build-isolation -e .
WORKBOOK_PYTHON=python bash tools/verify_toolkit.sh
```

The Python tests need the `test` extra in `pyproject.toml`, including build tools
for the dependency-license checks. Pure Python tests also run without the bridge;
only cross-engine comparisons are skipped then. `rust/Cargo.toml` declares Rust 1.88 as the
minimum supported version; the suite passes on 1.88.0 and 1.98.1. Build the optional
native extension when running comparisons between language engines.
Installed-wheel smoke checks use a fresh environment containing the built wheel,
with no editable installation. With that environment activated, copy the checker
out of the source checkout and run it there:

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
The lockfiles identify tested versions; minimum Python/Rust language versions
describe compatibility and do not mean old dependency packages are selected.

## License and source policy

Original project code is MIT. Workbook Forge must stay usable in enterprise settings, so third-party components, whether used at runtime or only in development and including transitive dependencies, must carry a permissive open-source license with no copyleft terms. The accepted SPDX licenses are MIT, MIT-0, Apache-2.0, BSD-2-Clause, BSD-3-Clause, 0BSD, ISC, Zlib, PSF-2.0, Unicode-3.0, Unicode-DFS-2016, BSL-1.0, CC0-1.0, and Unlicense. A dual-licensed package qualifies when one of its options is on that list. Copyleft licenses (GPL, LGPL, AGPL, MPL, EPL, EUPL, CDDL) and source-available licenses (SSPL, BUSL) are excluded. `python/tests/test_project_policy.py` checks the installed Python dependency tree against this list, and it fails if a Rust crate is added without a license review. The original Python formula evaluator remains standard-library-only; the native workbook engine and bridge use the reviewed dependencies recorded with the catalog. Microsoft documentation is linked as provenance; the catalog records names and categories rather than copying function descriptions. Open-source implementation patterns are separately catalogued with license evidence and an explicit adopt/defer decision; no third-party implementation code is copied. The Python wheel installs catalog JSON into `share/workbook_forge/catalog` and the API reads the source-tree copy during development. Jev is an advisory development-time critic and is not part of either package runtime.

Source compiler [profile 3](docs/source-graph-v3.md) adds multiple sheets, quoted references, nine scalar errors and independent lazy IF/IFERROR code generation.
Source compiler [profile 4](docs/source-graph-v4.md) adds six typed comparison operators; [stage-four review](docs/source-compiler-review-stage4.md) records adversarial validation and fidelity fixes.
Source compiler [profile 5](docs/source-graph-v5.md) adds origin-aware AVERAGE, a packaged `workbook-forge-compile` CLI and verified writer publication. Its [cumulative review brief](docs/compiler-review-brief.md) records interfaces and unresolved evidence, including conflicting AVERAGE documentation.
Source compiler [profile 6](docs/source-graph-v6.md) adds bounded XLOOKUP source generation with all six positional arguments, lazy scalar fallback, exact one-dimensional lookup arrays, and forward/reverse linear search. Approximate/wildcard/binary modes and multi-cell spill results remain unsupported; generated agreement is not Excel compatibility evidence.
