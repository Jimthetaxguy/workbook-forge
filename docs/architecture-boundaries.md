# Architecture boundaries: Core, SDK, Formula Lab

This document states the **current** ownership boundaries among Core (the
Python and Rust engines), the headless SDK adapters, and the Formula Lab UI.
Claims are taken from the tree layout and import edges, not from planned work.
In-package module order is enforced by `python/tests/test_architecture.py`.

Related deeper maps (not replaced by this page):

- [Ownership and boundaries](toolkit-delivery.md#ownership-and-boundaries) —
  dual-engine rule and public entry points
- [Univer spike / Formula Lab](specs/univer-spike.md) — browser façade and UI
- [Meaning ownership map](specs/proposed/08-meaning-ownership-map.md) —
  field-level representation map (proposed)
- [Agent protocol](agent-protocol.md) — SDK operation contract
- [Compiler pipeline](specs/compiler-pipeline.md) — model as IR

## Layer summary

| Layer | Owns | Does not own |
| --- | --- | --- |
| **Core** | Formula evaluation, workbook/toolkit models, calculation sessions, OOXML import/export, canonical model hydrate/calculate/export, evidence grades, Rust WASM byte API, headless browser Worker façade (`web/forge-engine`) | Host GUI, agent transport framing, MCP |
| **SDK** | Thin headless adapters that map tool/CLI/process calls onto Core: agent operations, JSON-lines runners, TypeScript agent client | Formula semantics, OOXML meaning, a second evaluator |
| **Formula Lab UI** | Univer presentation and edit chrome over one Forge-owned Worker session; view-module mounts; local file open/download UX | Calculation, durable storage, agent protocol, MCP host bridge |

The installable Python package and Rust crate **contain Core plus SDK adapters**.
In everyday docs those packages are often called “the SDK”; here **SDK** means
only the agent-ready adapters and transports that sit on Core.

```
Formula Lab UI ──uses──▶ web/forge-engine ──WASM──▶ Rust Core
     │                         │
     │                         └── no Univer / React / agent-client imports
     └── fixtures + ui-module manifests (data only)

SDK adapters (agent / CLI agent / TypeScript client) ──uses──▶ Core
Python Core ──╳──▶ Rust Core   (except optional explicit native bridge)
Rust Core   ──╳──▶ Python
Core        ──╳──▶ Formula Lab UI
Python Core ──╳──▶ agent module (only `cli.py` imports `AgentWorkbook`)
Rust Core   ──⚠──▶ `crate::agent::MAX_REQUEST_BYTES` from browser façade
                    (known seam; constant should move out of `agent`)
```

## Core

### What it owns

- Independent hand-written **Python** and **Rust** formula evaluators and
  worksheet-function tables
- Toolkit workbook model, revisioned sessions, and preservation-aware `.xlsx`
  adapters in each language
- Canonical workbook model (`hydrate` / `calculate` / reports) and Python intake
- Explicit conversion edges between canonical and toolkit shapes
  (`convert` / `CalculationSession`)
- Shared catalogs and fixtures that pin engine behavior
- Target-gated Rust **WASM** `BrowserWorkbook` (bytes in/out; no path or network
  API) plus the memory-only session event log
- Headless TypeScript package `@workbook-forge/engine` (`web/forge-engine`):
  Worker host, typed command protocol, and client over that WASM surface

### Where it lives

| Area | Paths |
| --- | --- |
| Python engine package | `python/workbook_forge/` — evaluator in `__init__.py`; `worksheet_functions.py`, `expressions.py`, `primitives.py`, `python_engine.py`, `toolkit.py`, `model.py`, `session.py`, `convert.py`, `workbook.py`, `xlsx.py`, `xlsx_features.py`, `canonical_xlsx.py`, `intake.py`, `extraction.py`, `evidence.py`, `envelope.py`, … |
| Rust engine crate | `rust/src/` — evaluator in `lib.rs`; `worksheet_functions.rs`, `primitives.rs`, `toolkit.rs`, `model.rs`, `session.rs`, `convert.rs`, `xlsx/`, `extraction.rs`, `evidence.rs`, `envelope.rs`, `event_log.rs`, `browser_contract.rs`, `wasm.rs` (wasm32 only) |
| Optional Python↔Rust bridge | `native/` (PyO3); selected only when the caller asks for the Rust backend |
| Browser Worker façade | `web/forge-engine/` (`protocol.ts`, `engine.ts`, `worker.ts`, `client.ts`; builds `pkg/workbook_forge.js` from Rust) |
| In-package layer order | `PYTHON_ORDER` / `RUST_ORDER` in `python/tests/test_architecture.py` |

### Public contracts Core publishes

| Contract | Path / surface |
| --- | --- |
| Canonical workbook JSON | `schemas/workbook-model.v1.schema.json` |
| Calculation reports | `schemas/calculation-report.v1.schema.json`, `schemas/calculation-report.v2.schema.json` |
| Formula support / inventory | `catalog/formulas.json`, `catalog/function_inventory.json`, `catalog/formula-support.schema.json` |
| Shared formula cases | `fixtures/formula-cases.jsonl` (and related family fixtures under `fixtures/`) |
| Refusal codes | `catalog/refusal-codes.json` (embedded copy in Rust) |
| Primitive expression schema | `catalog/primitive-expression.schema.json`, `catalog/primitive-catalog.json` |
| Extraction patterns / report | `catalog/extraction-patterns.json`, `catalog/extraction-report.schema.json` |
| Shape conversion cases | `fixtures/shape-conversion-cases.v1.json` |
| Session input-change fixture | `fixtures/session-input-change.v1.json` |
| Operating scenario model | `fixtures/operating-scenario.workbook.json` |
| Browser command protocol | `web/forge-engine/src/protocol.ts` aligned with `rust/src/browser_contract.rs` |
| Event log (browser session) | `rust/src/event_log.rs` (schema v1; memory-only) |
| WASM exports | `openXlsx`, `createBlankWorkbook`, `copyFormulasJson`, `replayJson`, `sha256Hex`, `BrowserWorkbook` methods in `rust/src/wasm.rs` |

## SDK

### What it owns

- Nine agent-workbook operations and their request/response schemas
- Process/JSON-lines transports and host-facing CLI entry that call Core
- Optional TypeScript client that speaks the agent protocol (no evaluator)

### Where it lives

| Area | Paths |
| --- | --- |
| Python agent adapter | `python/workbook_forge/agent.py`; CLI wiring in `cli.py` (`workbook-forge agent`, …) |
| Rust agent adapter | `rust/src/agent.rs`; example runner `rust/examples/agent_workbook.rs` |
| Operation catalog | `catalog/agent-operations.json` (byte-identical embedded copy `rust/src/agent_operations.json`) |
| TypeScript agent client | `typescript/` (`@workbook-forge/client`) |
| Protocol prose | `docs/agent-protocol.md` |

Verified import direction: `agent` modules import toolkit/xlsx (Core). On the
Python side, Core modules do not import `agent` (only `cli.py` pulls
`AgentWorkbook` as an entry point). On the Rust side, `browser_contract.rs`
and `event_log.rs` import `crate::agent::MAX_REQUEST_BYTES` (five call sites)
so the browser façade currently reaches into the agent module for a shared
size limit; that is recorded as a follow-up seam below. The TypeScript client
imports only its local `contract.ts`; it does not depend on `web/forge-engine`
or Formula Lab.

### Public contracts crossing into Core

| Contract | Notes |
| --- | --- |
| `catalog/agent-operations.json` | Discoverable schemas for the nine operations |
| Toolkit workbook + companions | Agent sessions hold Core toolkit models / imported baselines |
| Revision / `expected_revision` | SDK enforces revision checks; Core session advances revision |
| Refusal / error codes | SDK maps Core refusals into the agent envelope (`docs/agent-protocol.md`) |

## Formula Lab UI

### What it owns

- Univer grid configuration that presents Forge snapshots and sends edit/undo
  intents to the Worker
- Page chrome (app bar, panels, notices, themes, touch layout)
- View-module manifests and mounts (`function-reference`, `bound-form`,
  `formula-issues`, `array-preview`, Formula Lab-internal `view-composition`)
- Local `.xlsx` file picker and download of export bytes

### Where it lives

| Area | Paths |
| --- | --- |
| Demo / adapter | `web/univer-spike/` (`src/adapter.ts`, `main.ts`, `univer-host.ts`, `view-modules/`, …) |
| Authoring notes | `web/univer-spike/VIEW_MODULES.md`, `web/univer-spike/FLOWS.md`, `web/README.md` |
| Spike record | `docs/specs/univer-spike.md` |
| UI module schema / fixtures | `schemas/ui-module-manifest.v1.schema.json`, `fixtures/ui-modules/` |

Verified dependency: Formula Lab depends on `@workbook-forge/engine`
(`file:../forge-engine`) and Univer/React. It does **not** import the agent
TypeScript client. `web/forge-engine` has **no** Univer, React, or rxjs
imports (package description and source imports).

### Public contracts Formula Lab consumes

| Contract | Notes |
| --- | --- |
| forge-engine command API | Sole calculation and workbook-authority channel |
| `schemas/ui-module-manifest.v1.schema.json` | Companion only; not a workbook `schema_version` / `model_version`; not a public host API (proposed spec 15; G-D open) |
| `fixtures/ui-modules/*.json` | Panel manifests and chrome composition |
| Catalog / bindings / session observations | Panels read catalog data, declared bindings, `session.diagnostics`, `session.array_result`; renderers must not calculate |

Python twin for bound-form generation and checks:
`python/workbook_forge/ui_modules.py` (lives in the Python package; generates
from canonical v1 bindings without calculating).

## Allowed dependency directions

1. **Formula Lab → forge-engine → Rust Core (WASM).** One direction only.
2. **SDK adapters → Core.** Agent, CLI agent entry, and the TypeScript agent
   client call Core; they do not reimplement evaluation. Python Core must not
   import the agent module. Rust Core should not either, except the recorded
   `MAX_REQUEST_BYTES` seam below until that constant moves to a shared Core
   module.
3. **Python Core and Rust Core stay independent.** Shared fixtures and catalogs
   compare them. The optional `native/` bridge is an explicit backend choice,
   never a silent fallback.
4. **Within each language package**, modules use only layers listed below them
   in `PYTHON_ORDER` / `RUST_ORDER`, except the recorded pairs in
   `PYTHON_UPWARD` / `RUST_UPWARD`. Note: `RUST_ORDER` places `agent` below
   `event_log` / `browser_contract`, so the architecture test treats those
   `crate::agent::MAX_REQUEST_BYTES` uses as downward; they still cross the
   conceptual Core→SDK boundary this document describes.
5. **Data contracts may be read across layers** (JSON schemas, catalogs,
   fixtures). That is not a code dependency.

## Explicitly not allowed

- Formula Lab (or Univer’s bundled formula engine) owning calculated values or
  rewriting cell results as authority
- SDK adapters inventing workbook meaning, formula semantics, or a third
  evaluator
- Core importing Formula Lab, Univer, or the agent TypeScript client
- Python Core importing the agent adapter module (except the CLI entry point)
- forge-engine importing Univer, React, rxjs, or `web/univer-spike`
- Python engine calling Rust (or the reverse) except through the optional,
  explicit native bridge
- WASM browser API accepting filesystem paths or performing network I/O
- Treating the browser session event log as the sealed cell-store log, a third
  workbook schema, or an Excel observation
- Treating `schemas/ui-module-manifest.v1.schema.json` as the workbook contract
  or as a committed public host API
- Executing macros or fetching external workbook data
- Bumping `schema_version` or `model_version` without an explicit project
  decision

## Follow-ups (observed seams; not fixed here)

Verified against current imports and the architecture test allow-lists:

1. **Recorded upward Core imports** in `python/tests/test_architecture.py`:
   Python `("worksheet_functions", "__init__")`, `("envelope", "xlsx")`; Rust
   `("lib", "names")`, `("lib", "extraction")`, `("volatile", "event_log")`,
   `("xml_patterns", "xlsx")`, `("envelope", "xlsx")`,
   `("event_log", "browser_contract")`. These are intentional exceptions today;
   shrinking the lists is follow-up work.
2. **Rust browser façade imports `crate::agent::MAX_REQUEST_BYTES`.**
   `browser_contract.rs` (four sites) and `event_log.rs` (one site) read the
   1 MiB request-size constant from the agent module. Move that constant into a
   Core module both layers can use so Core no longer depends on `agent`.
3. **Second relative-reference text pass** in
   `web/forge-engine/src/reference-shift.ts`. Authority remains Core
   `copy_formula` / `copyFormulasJson`; the text pass only keeps typed spelling
   when Core agrees. Still a duplicate algorithm on the Core browser façade.
4. **Formula Lab companion generator in the Python Core package**
   (`python/workbook_forge/ui_modules.py`) beside the TypeScript twin in
   `web/univer-spike/src/view-modules/`. Twin behavior is tested; package
   placement mixes UI-companion generation into Core.
5. **`@univerjs/engine-formula` remains a hard dependency of `@univerjs/sheets`**
   and is bundled even when Formula Lab is configured not to calculate
   (`docs/specs/univer-spike.md`). Adapter audits must keep Univer non-authoritative.
6. **Agent protocol and browser command protocol are separate envelopes**
   (different operations, revision types, and clients). A host cannot move a
   session between them without a new bridge; that bridge does not exist.
