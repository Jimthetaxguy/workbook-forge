# View-module authoring contract

Formula Lab companion for [proposed spec 15](../../docs/specs/proposed/15-view-modules.md).
Not a public host API (**G-D**). Not the workbook contract: do not bump
`schema_version` or `model_version`.

## What a module is

A **UI module manifest** (`schemas/ui-module-manifest.v1.schema.json`) is a
closed companion document: identity, registered `kind`, typed slots, and
bindings onto surfaces that already exist (catalog, v1 workbook bindings,
session diagnostics / array preview). Every manifest — hand-written or
generated — is validated with the same fail-closed rules on both sides:
Python `validate_ui_module_manifest` and TypeScript `validateManifest` /
`parseManifest`. Shared refusal cases live in
`fixtures/ui-modules/manifest-refusals.v1.json`. The JSON Schema remains the
machine-readable contract (pytest uses `jsonschema`); the twins enforce
structure and Spec 15 correspondence without inventing values. The renderer
never calculates, never writes cells, and never invents a function, binding,
diagnostic, or value.

Registered kinds today:

| Kind | Source | Mounted in Formula Lab chrome |
| --- | --- | --- |
| `function-reference` | `fixtures/ui-modules/formula-lab-functions.v1.json` | Yes — Functions panel |
| `bound-form` | Generated from v1 `bindings.inputs` / `outputs` via `generateBoundForm` | Yes — Bindings panel |
| `formula-issues` | `fixtures/ui-modules/formula-lab-issues.v1.json` | Yes — Formula issues panel |
| `array-preview` | `fixtures/ui-modules/formula-lab-array-preview.v1.json` | Yes — Array result panel |
| `view-composition` | `fixtures/ui-modules/formula-lab-chrome.v1.json` | Layout registry for the four panels (Formula Lab-internal; not a host API) |

## Authoring checklist

1. **Add a kind only by extending the companion.** Enum member on the schema,
   TypeScript `ModuleKind`, Python generator/correspondence if needed, Node and
   pytest refusals. Old readers refuse unknown kinds. That is not a workbook
   version bump.
2. **Fail closed.** Unknown properties, unbound required slots, incompatible
   sources, undeclared workbook binding names → typed `ViewModuleError` codes
   (`additional_property`, `unbound_slot`, `incompatible_binding`,
   `unknown_binding`, `unknown_kind`, `missing_context`, `unknown_module`,
   `duplicate_panel`, …). Use shared `refuse()` / Python `_refuse`. Add a
   shared refusal case when Python and TypeScript must agree on the code.
3. **Bind only to declared surfaces.** Do not invent `Sheet!A1` targets or
   promote cell labels into slots. `bound-form` names must match
   `workbook.bindings` keys. `formula-issues` binds only to
   `session.diagnostics`. `array-preview` binds only to `session.array_result`.
   `view-composition` has empty slots/bindings and a `layout` of
   `{ module_id, panel }` entries (closed panel enum).
4. **Separate model from mount.** `renderModule` → kind model; `mountRenderedModule`
   (or kind `mount*`) paints DOM from that result. Bound-form fields,
   formula-issues rows, and array-preview cells come from the
   manifest/context, not hardcoded HTML. Interaction (search filter, issue
   click → go to cell) stays on the model or a mount callback; it does not
   call the engine.
5. **Reuse shared panel chrome.** Mounts use `src/view-modules/dom.ts` and
   `labels.ts`. Emit both `vm-*` and legacy `fn-*` / `empty` classes so
   `shell.css` and existing Playwright selectors stay aligned. Panel notes use
   `.panel-note`; empty lists use `mountEmpty` / `setEmptyState`
   (`.vm-empty.empty`, `role="status"`); labeled meta lines use `mountMetaLine`
   (Cell / Value). Observation scalars share `formatObservationValue`. Formula
   issues keep `#formula-issue-list` and `#formula-issues-empty`. Array preview
   keeps `#array-note` / `#array-table` / `#array-result-empty` with
   `vm-array-table` / `vm-array-scroll`. List and table hosts get `aria-label`.
6. **Keep FLOWS.md wording.** Product claims say Workbook Forge; the demo name
   is Formula Lab. Panel titles stay Functions / Formula issues / Bound form
   / Array result (with Inputs / Outputs groups). Error notices use
   `viewModuleErrorText` / Python `view_module_error_text` (`code: message`),
   never a leading `Error:`. Formula Lab calls `viewModuleErrorText` when a
   mount fails.
7. **Tests.** Schema + fixture + shared refusals in
   `python/tests/test_ui_module_manifest.py`; model, refusals (same fixture),
   mount markup and empty/missing states in
   `web/univer-spike/test/view-modules.node.test.mjs`. Playwright covers the
   mounted Functions, Bindings, Formula issues, and Array result panels.

## Shared styling tokens

| Class | Role |
| --- | --- |
| `.vm-group` (+ `.fn-group`) | Sticky section heading + list |
| `.vm-item` (+ `.fn`) | One list row |
| `.vm-meta` / `.vm-label` / `.vm-missing` | Labeled Cell/Value lines |
| `.vm-empty` (+ `.empty`) | Empty search, bound-form, issues, or array (`role="status"`) |
| `.panel-note` | Kind-level explanatory sentence |
| `.vm-issue-list` (+ `.issue-list`) | Formula issues list host |
| `.vm-issue` (+ `.issue`) | Clickable diagnostic row (warn styling; `aria-label`) |
| `.vm-array-scroll` (+ `.array-scroll`) | Array preview scroll host |
| `.vm-array-table` (+ `.array-table`) | Array preview observation grid |

Do not invent a second list visual for a new kind. Extend these selectors.

## Layout of the TypeScript package

```
src/view-modules/
  types.ts                 manifests, context, models, ViewModuleError, refuse
  validate.ts              validateManifest / parseManifest (structure + correspondence)
  render.ts                dispatch on kind → model
  mount.ts                 dispatch on kind → DOM mount
  companion.ts             host-side BoundFormSource (no command-API change)
  session-observations.ts  snapshot/calc → observation maps (read-only)
  labels.ts                shared copy and error text
  dom.ts                   shared mount helpers (group, item, meta, empty, format)
  function-reference.ts    Functions model + mount
  bound-form.ts            generator, model + mount
  formula-issues.ts        diagnostics model + mount
  array-preview.ts         array-result observation model + mount
  view-composition.ts      Formula Lab panel layout model + mount
```

Python twin: `python/workbook_forge/ui_modules.py`
(`validate_ui_module_manifest`, `generate_bound_form`,
`check_function_reference`, `check_formula_issues`, `check_array_preview`,
`check_view_composition`, correspondence). Fixtures under
`fixtures/ui-modules/` including `manifest-refusals.v1.json`.
