# View-module authoring contract

Formula Lab companion for [proposed spec 15](../../docs/specs/proposed/15-view-modules.md).
Not a public host API (**G-D**). Not the workbook contract: do not bump
`schema_version` or `model_version`.

## What a module is

A **UI module manifest** (`schemas/ui-module-manifest.v1.schema.json`) is a
closed companion document: identity, registered `kind`, typed slots, and
bindings onto surfaces that already exist (catalog, v1 workbook bindings,
session diagnostics / array preview). The page validates every manifest —
hand-written or generated — with the same schema and correspondence rules,
then paints a model. The renderer never calculates, never writes cells, and
never invents a function, binding, diagnostic, or value.

Registered kinds today:

| Kind | Source | Mounted in Formula Lab chrome |
| --- | --- | --- |
| `function-reference` | `fixtures/ui-modules/formula-lab-functions.v1.json` | Yes — Functions panel |
| `bound-form` | Generated from v1 `bindings.inputs` / `outputs` via `generateBoundForm` | Yes — Bindings panel |
| `formula-issues` | `fixtures/ui-modules/formula-lab-issues.v1.json` | Yes — Formula issues panel |
| `array-preview` | `fixtures/ui-modules/formula-lab-array-preview.v1.json` | Yes — Array result panel |

## Authoring checklist

1. **Add a kind only by extending the companion.** Enum member on the schema,
   TypeScript `ModuleKind`, Python generator/correspondence if needed, Node and
   pytest refusals. Old readers refuse unknown kinds. That is not a workbook
   version bump.
2. **Fail closed.** Unknown properties, unbound required slots, incompatible
   sources, undeclared workbook binding names → typed `ViewModuleError` codes
   (`additional_property`, `unbound_slot`, `incompatible_binding`,
   `unknown_binding`, `unknown_kind`, `missing_context`, …).
3. **Bind only to declared surfaces.** Do not invent `Sheet!A1` targets or
   promote cell labels into slots. `bound-form` names must match
   `workbook.bindings` keys. `formula-issues` binds only to
   `session.diagnostics`. `array-preview` binds only to `session.array_result`.
4. **Separate model from mount.** `renderModule` → kind model; `mountRenderedModule`
   (or kind `mount*`) paints DOM from that result. Bound-form fields,
   formula-issues rows, and array-preview cells come from the
   manifest/context, not hardcoded HTML. Interaction (search filter, issue
   click → go to cell) stays on the model or a mount callback; it does not
   call the engine.
5. **Reuse shared panel chrome.** Mounts use `src/view-modules/dom.ts` and
   `labels.ts`. Emit both `vm-*` and legacy `fn-*` / `empty` classes so
   `shell.css` and existing Playwright selectors stay aligned. Panel notes use
   `.panel-note`; empty lists use `mountEmpty` (`.vm-empty.empty`); labeled
   meta lines use `mountMetaLine` (Cell / Value) so screen readers hear the
   label. Formula issues keep `#formula-issue-list`, `.issue-list` /
   `.vm-issue-list`, and `.issue` / `.vm-issue` buttons (warn styling and
   touch targets). Array preview keeps `#array-note` / `#array-table` /
   `.array-table` with `vm-array-table` / `vm-array-scroll`.
6. **Keep FLOWS.md wording.** Product claims say Workbook Forge; the demo name
   is Formula Lab. Panel titles stay Functions / Formula issues / Bound form
   / Array result (with Inputs / Outputs groups). Error notices use
   `viewModuleErrorText` / Python `view_module_error_text` (`code: message`),
   never a leading `Error:`. Formula Lab calls `viewModuleErrorText` when a
   mount fails.
7. **Tests.** Schema + fixture in `python/tests/test_ui_module_manifest.py`;
   model, refusals, mount markup and empty/missing states in
   `web/univer-spike/test/view-modules.node.test.mjs`. Playwright covers the
   mounted Functions, Bindings, Formula issues, and Array result panels.

## Shared styling tokens

| Class | Role |
| --- | --- |
| `.vm-group` (+ `.fn-group`) | Sticky section heading + list |
| `.vm-item` (+ `.fn`) | One list row |
| `.vm-meta` / `.vm-label` / `.vm-missing` | Labeled Cell/Value lines |
| `.vm-empty` (+ `.empty`) | Empty search or empty bound-form |
| `.panel-note` | Kind-level explanatory sentence |
| `.vm-issue-list` (+ `.issue-list`) | Formula issues list host |
| `.vm-issue` (+ `.issue`) | Clickable diagnostic row (warn styling) |
| `.vm-array-scroll` (+ `.array-scroll`) | Array preview scroll host |
| `.vm-array-table` (+ `.array-table`) | Array preview observation grid |

Do not invent a second list visual for a new kind. Extend these selectors.

## Layout of the TypeScript package

```
src/view-modules/
  types.ts                 manifests, context, models, ViewModuleError
  validate.ts              fail-closed parse + correspondence
  render.ts                dispatch on kind → model
  mount.ts                 dispatch on kind → DOM mount
  companion.ts             host-side BoundFormSource (no command-API change)
  session-observations.ts  snapshot/calc → observation maps (read-only)
  labels.ts                shared copy and error text
  dom.ts                   shared mount helpers (group, item, meta, empty)
  function-reference.ts    Functions model + mount
  bound-form.ts            generator, model + mount
  formula-issues.ts        diagnostics model + mount
  array-preview.ts         array-result observation model + mount
```

Python twin: `python/workbook_forge/ui_modules.py` (`generate_bound_form`,
`check_formula_issues`, `check_array_preview`, correspondence). Fixtures under
`fixtures/ui-modules/`.
