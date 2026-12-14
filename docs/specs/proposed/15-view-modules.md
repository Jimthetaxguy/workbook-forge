---
type: technical-specification
status: proposed
base: main 91d9589
summary: A companion, schema-driven view layer for Formula Lab. Reusable UI modules declare a typed manifest (slots and bindings onto existing workbook or catalog surfaces). A host or an AI may compose only registered kinds, including a Formula Lab-internal view-composition layout. Generated documents must pass the same schema and correspondence checks as hand-written ones via a shared Python/TypeScript validator twin, and the renderer must not calculate, invent cells, or claim engine or Excel behaviour. No workbook schema_version or model_version change. Not a public host contract (G-D).
---

# 15 — Declarative view modules

## Problem

Formula Lab's chrome is hand-wired TypeScript (`web/univer-spike/src/main.ts`).
The Functions, Issues and array-preview panels began as that page. The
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
- A Formula Lab renderer materialises only registered kinds. `function-reference`
  rebuilds the existing Functions panel from a committed manifest so the page's
  DOM ids, classes and copy stay as they are. `bound-form` is a layout over
  declared v1 `bindings.inputs` / `outputs`; a deterministic generator emits
  that layout from a workbook. Writes still go through the existing session.
  `formula-issues` lists session diagnostics in the Formula issues panel from
  a committed manifest; values are observations from the host's calculate
  pass. `array-preview` shows a multi-cell formula result observation in the
  Array result panel without placing spill cells. `view-composition` is a
  Formula Lab-internal layout registry that names which module fills each
  chrome panel; it is not a public host contract.
- Every manifest, including one an AI emitted, is valid only when it passes
  the JSON Schema **and** the correspondence rules below. Unknown kinds,
  unknown properties, unbound required slots and incompatible sources are
  refused. The renderer never calculates, never writes cells, never invents a
  function, a binding, a diagnostic, or a value, and never claims Excel
  behaviour.

## Scope

- `schemas/ui-module-manifest.v1.schema.json` (companion; Draft 2020-12,
  `additionalProperties: false` at every object). `kind` enum:
  `function-reference`, `bound-form`, `formula-issues`, `array-preview`,
  `view-composition`.
- `fixtures/ui-modules/formula-lab-functions.v1.json` (the Functions panel).
- `fixtures/ui-modules/operating-scenario-bound-form.v1.json` (bound form of
  the operating-scenario workbook's declared bindings).
- `fixtures/ui-modules/formula-lab-issues.v1.json` (the Formula issues panel).
- `fixtures/ui-modules/formula-lab-array-preview.v1.json` (the Array result
  panel).
- `fixtures/ui-modules/formula-lab-chrome.v1.json` (Formula Lab panel
  composition layout).
- `python/workbook_forge/ui_modules.py`: `validate_ui_module_manifest` (structure
  + correspondence twin of TypeScript `validateManifest`); deterministic
  `generate_bound_form` from a v1 workbook; correspondence checks that named
  bindings are declared; `check_function_reference`, `check_formula_issues`,
  `check_array_preview` and `check_view_composition`.
- TypeScript in `web/univer-spike/src/view-modules/`: `validateManifest` /
  `parseManifest`, kind-specific correspondence, panel kind models,
  `view-composition`, shared `dom.ts` / `labels.ts` mount helpers (empty
  `role="status"`, `aria-label`, shared observation formatting), DOM mount
  into the existing panel bodies including `#formula-issues-empty` /
  `#array-result-empty`. Authoring contract: `web/univer-spike/VIEW_MODULES.md`.
- Shared refusal fixture `fixtures/ui-modules/manifest-refusals.v1.json`
  (Python and Node must refuse each case with the same code and path).
- Tests: schema + fixtures + generator + shared refusals in Python
  (`python/tests/test_ui_module_manifest.py`); renderer refusals (same
  fixture), panel observations, empty/aria states and composition in Node
  (`web/univer-spike/test/view-modules.node.test.mjs`).
- Index this proposal as spec 15. `docs/specs/univer-spike.md` layout names
  the files.

## Non-goals

- Any change to `schema_version` or `model_version`, to
  `schemas/workbook-model.v1.schema.json`, to the agent protocol, or to the
  browser command API.
- A public host contract, tagged release, or MCP view tool (**G-D**; this
  stays a Formula Lab prototype companion until James says otherwise).
- Shared `vm-*` list, empty and labeled meta styles are the Formula Lab panel
  pattern; `function-reference` keeps its ids and also emits `vm-*`;
  `bound-form` uses the same pattern; `formula-issues` keeps warn-styled
  `.issue` buttons and also emits `vm-issue` / `vm-issue-list`;
  `array-preview` keeps `.array-table` and also emits `vm-array-table`.
  Empty states share `role="status"`.
- Promoting `view-composition` to a public host contract, tagged release, or
  MCP tool (**G-D**). The composition document stays Formula Lab-internal.
- The renderer calling `calculate`, `applyEdits`, or inventing spill
  placement, typed-binding constraints (spec 06 / 09 steps 2 and 6), or Excel
  results. Bound-form values, formula-issues rows and array-preview cells are
  session observations, not a second calculator.

## Design

### D1. Companion, not the workbook

The manifest is a new artifact, as `calculation-report.v2` and the proposed
composition record are. Workbook meaning stays on the owner model. A view
may **name** a v1 binding (`unit_price` → `Assumptions!B1`); it may not add
a cell, a formula, or a kind the model does not have. Fail closed: an unknown
key is invalid, not ignored.

### D2. Vocabulary

*Module kind*: a registered renderer, closed enum. v1: `function-reference`,
`bound-form`, `formula-issues`, `array-preview`, `view-composition`.
*Slot*: a named input or output on the module, with a `value_type`.
*Binding*: the slot's source, one of `catalog.functions`,
`workbook.bindings.input` / `output` plus the binding **name** (not an ad-hoc
`Sheet!A1`), `session.diagnostics`, `session.array_result`.
*Layout entry* (composition only): `{ module_id, panel }` where `panel` is
one of `functions` | `bindings` | `issues` | `array`.
*Host context*: read-only data the page already has (catalog, notes, optional
workbook bindings, optional session observations / diagnostics / array
result, optional module registry for composition). Missing context for a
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
   kind consumes it. `bound-form` consumes those names; `function-reference`
   does not.
6. `bound-form` slots are all `workbook_binding`. Each input slot name binds
   to `workbook.bindings.input` with that same name; each output slot name
   binds to `workbook.bindings.output` with that same name. A name may not be
   both an input and an output. The schema pins slot types with `if`/`then`;
   the renderer repeats the name rule.
7. `formula-issues` requires input slot `diagnostics` of type `diagnostics`
   bound to `session.diagnostics`, and no other required slots. The schema
   pins this with `if`/`then`; the renderer repeats it. An empty diagnostics
   array is valid context (no issues); a missing `context.diagnostics` is
   `missing_context`.
8. `array-preview` requires input slot `preview` of type `array_preview`
   bound to `session.array_result`, and no other required slots. The schema
   pins this with `if`/`then`; the renderer repeats it. A missing
   `context.arrayResult` key is `missing_context`; `null` means no preview
   for the current selection; a present observation is display-clipped only.
9. `view-composition` requires empty slots and bindings, and a non-empty
   `layout` of unique panels and unique `module_id`s. Other kinds must not
   carry `layout`. When `context.modules` is supplied, every `module_id`
   must resolve and its kind must match the panel (`PANEL_MODULE_KIND`).

### D4. Renderer

`renderModule(manifest, context)` validates, then dispatches on `kind`.
Unknown kind → `unknown_kind`. `function-reference` reads `context.catalog`
and the existing function notes / category labels, and returns a model the
mount function paints with the same DOM as `buildFunctionReference` on
`main` `f162723` (`web/univer-spike/src/main.ts`). Search filtering stays an
interaction on that model; it does not go back to an engine.

`bound-form` reads `context.workbook.bindings` for sheet and address, and
`context.observations` for values. An observation that is absent is
`missing`, not a guessed number or blank cell. An error object in an
observation is shown as its error code. The mount writes a read-only list;
it does not call `calculate` or `applyEdits`.

`formula-issues` reads `context.diagnostics` in session order. Each row shows
the cell location and the diagnostic message (or code). The mount keeps
`#formula-issue-list` and `.issue` buttons; click-to-select is a host
callback. The host may call `calculate` to refresh observations; the
renderer/mount do not.

`array-preview` reads `context.arrayResult` (`address` + rectangular cells).
The mount keeps `#array-note` / `#array-table` and paints observation cells
only (display clip; no spill). The host supplies the observation from the
session projection it already holds; the renderer/mount do not calculate.

`view-composition` reads `manifest.layout` and optional `context.modules`.
It does not calculate. Formula Lab uses it to wire panel titles; a mount may
paint the layout as a read-only list for tests.

The Functions mount writes only into the Functions panel body. Bound-form
mounts into the Bindings panel body. Formula issues mounts into the Formula
issues panel body. Array preview mounts into the Array result panel body.
None restyle the app bar, grid, or shared tokens. Empty states use shared
`role="status"` hosts; interactive rows keep keyboard focus behaviour.

### D5. Generation

A host or an AI may emit a manifest. Acceptance is the same schema and
correspondence, in CI and at render time. Generation rules:

- Bind only to names already on `workbook.bindings` or to the catalog /
  session sources above. Do not invent `Sheet!A1` targets. Do not promote a
  cell label (`Unit price`) into a slot.
- Do not emit an unregistered `kind`.
- Do not put calculated values, Excel claims, or function behaviour into the
  manifest; those stay in the catalog, the engines, and the session report.
- A generated `bound-form` is a layout over declared inputs and outputs.
  `generate_bound_form` (Python) and `generateBoundForm` (TypeScript) take the
  workbook's `bindings.inputs` / `outputs` maps, sort the names, and emit one
  required `workbook_binding` slot per name. Writes still go through the
  existing session / worker commands. The view does not grow a second
  calculator.

Determinism: the same valid manifest, the same registered kinds, and the same
host context produce the same model (coverage text, group order, item text,
bound-form field order and observation status). Category order is
`CATEGORY_LABELS` then any remaining catalog categories sorted as today.
Bound-form field order is sorted input names then sorted output names.
The generator's `id` is `{slug(metadata.name)}-bound-form` when the slug
matches the manifest id pattern, else `bound-form`. Title is
`metadata.name` when non-empty, else `Bound form`.

## Schema / model-version impact

None to `schemas/workbook-model.v1.schema.json`. `schema_version` and
`model_version` stay 1. The companion file is `schemas/ui-module-manifest.v1.schema.json`
with `manifest_version` const 1. Adding a kind is an additive enum change on
this companion; old readers refuse the new kind. That is not a workbook
version bump and is not a public contract until G-D says so.

## Acceptance tests

```python
# python/tests/test_ui_module_manifest.py
def test_schema_is_draft_2020_12_and_closed(): ...
def test_functions_panel_manifest_validates(): ...
def test_unknown_kind_is_refused(): ...
def test_additional_property_is_refused(): ...
def test_function_reference_requires_catalog_binding(): ...
def test_incompatible_source_for_slot_type_is_refused(): ...
def test_bound_form_fixture_validates(): ...
def test_generator_matches_operating_scenario_fixture(): ...
def test_generator_names_only_declared_bindings(): ...
def test_undeclared_binding_name_is_refused(): ...
def test_issues_panel_manifest_validates(): ...
def test_formula_issues_requires_diagnostics_binding(): ...
def test_array_preview_manifest_validates(): ...
def test_array_preview_requires_session_array_binding(): ...
def test_shared_manifest_refusals(): ...  # fixtures/ui-modules/manifest-refusals.v1.json
def test_committed_fixtures_pass_shared_validator(): ...
```

```javascript
# web/univer-spike/test/view-modules.node.test.mjs
test('the committed Functions manifest renders the catalog, grouped as today')
test('an unknown kind is refused and does not render')
test('a function-reference bound to a workbook input is refused')
test('missing catalog context is missing_context, not an invented list')
test('the generator matches the committed operating-scenario bound-form fixture')
test('the generator names only declared workbook bindings, not cell labels')
test('the committed bound-form renders observations and does not invent missing values')
test('a bound-form with no slots mounts the shared empty state')
test('viewModuleErrorText keeps the typed code and message')
test('missing workbook context is missing_context, not an invented form')
test('a bound-form that names an undeclared binding is refused')
test('the committed formula-issues manifest renders session diagnostics without inventing cells')
test('an empty diagnostics list mounts an empty formula-issues panel')
test('missing diagnostics context is missing_context, not an invented list')
test('a formula-issues manifest bound to the catalog is refused')
test('the committed array-preview manifest renders session observations without inventing cells')
test('a null arrayResult observation mounts an empty array-preview panel')
test('missing arrayResult context is missing_context, not an invented grid')
test('an array-preview manifest bound to diagnostics is refused')
test('shared manifest refusals match Python validate_ui_module_manifest')
test('validateManifest matches parseManifest for committed fixtures')
```

The Playwright Functions, Formula issues and Array result tests in
`web/univer-spike/tests/edit-export.spec.ts` stay the behavioural check that
those panels still list content and keep their ids.

## Open questions for James

1. **G-D.** Is this companion a public host contract (published schema, tagged
   promise), or Formula Lab-internal until a later decision? Default taken:
   internal prototype; the schema file is in-tree evidence, not a promise.
2. Next kind: `bound-form` generated from v1 `bindings.inputs` / `outputs`,
   still without a workbook version bump? Default taken and implemented:
   yes, as an additive enum member; writes through the existing session;
   values are observations. `formula-issues` and `array-preview` are also
   implemented as additive kinds.
3. May a generated manifest name a cell that is not a declared binding?
   Default taken and enforced: no.
4. Next after panel kinds: a multi-module view composition document?
   Default taken and implemented as Formula Lab-internal `view-composition`
   until G-D.
5. Shared Python/TypeScript validator for generated manifests?
   Default taken and implemented: `validate_ui_module_manifest` /
   `validateManifest` with `fixtures/ui-modules/manifest-refusals.v1.json`.
