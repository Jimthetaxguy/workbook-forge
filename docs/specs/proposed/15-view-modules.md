---
type: technical-specification
status: proposed
base: main f162723
summary: A companion, schema-driven view layer for Formula Lab. Reusable UI modules declare a typed manifest (slots and bindings onto existing workbook or catalog surfaces). A host or an AI may compose only registered kinds. Generated documents must pass the same schema and correspondence checks as hand-written ones, and the renderer must not calculate, invent cells, or claim engine or Excel behaviour. No workbook schema_version or model_version change. Not a public host contract (G-D).
---

# 15 — Declarative view modules

## Problem

Formula Lab's chrome is hand-wired TypeScript (`web/univer-spike/src/main.ts`).
The Functions, Issues and array-preview panels exist only as that page. The
canonical workbook already has named `bindings.inputs` / `bindings.outputs`
(`schemas/workbook-model.v1.schema.json` `$defs.bindings`; `CONTEXT.md`
"Application binding"), and vision point "Model → software" asks that those
bindings become reusable pieces. There is no typed document a host or an AI
can compose into a UI, and no check that a generated view is the same shape
as a hand-written one. A generator left unconstrained will invent widgets,
cells, or calculation behaviour the engines do not have.

## Outcome

- One companion document type, **UI module manifest v1**, describes a reusable
  view module: identity, closed `kind`, typed input/output slots, and bindings
  from those slots onto surfaces that already exist (the formula catalog, v1
  workbook bindings, session diagnostics, in-memory array preview).
- A Formula Lab renderer materialises only registered kinds. The first kind,
  `function-reference`, rebuilds the existing Functions panel from a committed
  manifest so the page's DOM ids, classes and copy stay as they are.
- Every manifest, including one an AI emitted, is valid only when it passes
  the JSON Schema **and** the correspondence rules below. Unknown kinds,
  unknown properties, unbound required slots and incompatible sources are
  refused. The renderer never calculates, never writes cells, never invents a
  function or a diagnostic, and never claims Excel behaviour.

## Scope

- `schemas/ui-module-manifest.v1.schema.json` (new companion; Draft 2020-12,
  `additionalProperties: false` at every object).
- `fixtures/ui-modules/formula-lab-functions.v1.json` (the Functions panel).
- TypeScript in `web/univer-spike/src/view-modules/`: parse, kind-specific
  correspondence, `function-reference` model, DOM mount into the existing
  panel body (`#function-coverage`, `#function-list`, `#function-empty`).
- Tests: schema + fixture in Python (`python/tests/test_ui_module_manifest.py`);
  renderer refusals and Functions-panel model in Node
  (`web/univer-spike/test/view-modules.node.test.mjs`).
- Index this proposal as spec 15. `docs/specs/univer-spike.md` layout names
  the new files.

## Non-goals

- Any change to `schema_version` or `model_version`, to
  `schemas/workbook-model.v1.schema.json`, to the agent protocol, or to the
  browser command API.
- A public host contract, tagged release, or MCP view tool (**G-D**; this
  stays a Formula Lab prototype companion until James says otherwise).
- New panel visuals, CSS tokens, or Playwright copy. Shared styles stay with
  the UI/UX consistency work; this slice reuses the Functions panel's current
  classes and ids.
- Kinds not implemented here (`formula-issues`, `array-preview`, `bound-form`)
  and a multi-module view composition document. Those are later additive
  members of this companion, not workbook fields.
- The renderer calling `calculate`, `applyEdits`, or inventing spill
  placement, typed-binding constraints (spec 06 / 09 steps 2 and 6), or Excel
  results.

## Design

### D1. Companion, not the workbook

The manifest is a new artifact, as `calculation-report.v2` and the proposed
composition record are. Workbook meaning stays on the owner model. A view
may **name** a v1 binding (`unit_price` → `Assumptions!B1`); it may not add
a cell, a formula, or a kind the model does not have. Fail closed: an unknown
key is invalid, not ignored.

### D2. Vocabulary

*Module kind*: a registered renderer, closed enum. v1: `function-reference`.
*Slot*: a named input or output on the module, with a `value_type`.
*Binding*: the slot's source, one of `catalog.functions`,
`workbook.bindings.input` / `output` plus the binding **name** (not an ad-hoc
`Sheet!A1`), `session.diagnostics`, `session.array_result`.
*Host context*: read-only data the page already has (catalog, notes, optional
workbook bindings, optional session observations). Missing context for a
declared source is `missing_context`, not a guess.

### D3. Correspondence (in addition to the schema)

1. Binding keys are a subset of slot names (`inputs` ∪ `outputs`).
2. Every slot with `required` not `false` has a binding.
3. Source `kind` matches `value_type`:

   | `value_type` | allowed `source.kind` |
   | --- | --- |
   | `catalog_functions` | `catalog.functions` |
   | `workbook_binding` | `workbook.bindings.input`, `workbook.bindings.output` |
   | `diagnostics` | `session.diagnostics` |
   | `array_preview` | `session.array_result` |
   | `text`, `number`, `boolean` | none in v1 (reserved; a literal would invent a value) |

4. `function-reference` requires input slot `functions` of type
   `catalog_functions` bound to `catalog.functions`, and no other required
   slots. The schema pins this with `if`/`then`; the renderer repeats it.
5. A `workbook.bindings.*` name must exist on the supplied workbook when the
   kind consumes it. The Functions slice does not consume workbook bindings.

### D4. Renderer

`renderModule(manifest, context)` validates, then dispatches on `kind`.
Unknown kind → `unknown_kind`. `function-reference` reads `context.catalog`
and the existing function notes / category labels, and returns a model the
mount function paints with the same DOM as `buildFunctionReference` on
`main` `f162723` (`web/univer-spike/src/main.ts`). Search filtering stays an
interaction on that model; it does not go back to an engine.

The mount writes only into the Functions panel body. It does not restyle the
app bar, grid, or shared tokens.

### D5. Generation

A host or an AI may emit a manifest. Acceptance is the same schema and
correspondence, in CI and at render time. Generation rules:

- Bind only to names already on `workbook.bindings` or to the catalog /
  session sources above. Do not invent `Sheet!A1` targets.
- Do not emit an unregistered `kind`.
- Do not put calculated values, Excel claims, or function behaviour into the
  manifest; those stay in the catalog, the engines, and the session report.
- A generated `bound-form` (later kind) is a layout over declared inputs and
  outputs. Writes still go through the existing session / worker commands.
  The view does not grow a second calculator.

Determinism: the same valid manifest, the same registered kinds, and the same
host context produce the same model (coverage text, group order, item text).
Category order is `CATEGORY_LABELS` then any remaining catalog categories
sorted as today.

## Schema / model-version impact

None to `schemas/workbook-model.v1.schema.json`. `schema_version` and
`model_version` stay 1. The new file is `schemas/ui-module-manifest.v1.schema.json`
with `manifest_version` const 1. Adding a kind later is an additive enum
change on this companion; old readers refuse the new kind. That is not a
workbook version bump and is not a public contract until G-D says so.

## Acceptance tests

```python
# python/tests/test_ui_module_manifest.py
def test_schema_is_draft_2020_12_and_closed(): ...
def test_functions_panel_manifest_validates(): ...
def test_unknown_kind_is_refused(): ...
def test_additional_property_is_refused(): ...
def test_function_reference_requires_catalog_binding(): ...
def test_incompatible_source_for_slot_type_is_refused(): ...
```

```javascript
# web/univer-spike/test/view-modules.node.test.mjs
test('the committed Functions manifest renders the catalog, grouped as today')
test('an unknown kind is refused and does not render')
test('a function-reference bound to a workbook input is refused')
test('missing catalog context is missing_context, not an invented list')
```

The Playwright Functions tests in `web/univer-spike/tests/edit-export.spec.ts`
stay the behavioural check that the panel still lists the catalog, searches,
and keeps its ids.

## Open questions for James

1. **G-D.** Is this companion a public host contract (published schema, tagged
   promise), or Formula Lab-internal until a later decision? Default taken:
   internal prototype; the schema file is in-tree evidence, not a promise.
2. Next kind: `bound-form` generated from v1 `bindings.inputs` / `outputs`,
   still without a workbook version bump? Default taken: yes, as a later
   additive enum member, writes through the existing session.
3. May a generated manifest name a cell that is not a declared binding?
   Default taken: no.
