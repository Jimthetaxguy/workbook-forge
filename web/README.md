# Browser spike: Forge engine + Univer view

- `forge-engine/` is the headless package: Forge WASM in a Web Worker behind a
  typed command API (`open`, `newWorkbook`, `snapshot`, `applyEdits`,
  `calculate`, `export` with `includeLog`, `applyAndCalculate`, `log`,
  `subscribe`, `replay`, `copyFormulas`). The grid's edit loop is
  `applyAndCalculate`; `applyEdits` is still available. `copyFormulas` says
  what a formula becomes when its cell is copied elsewhere and changes
  nothing.
  It has no UI imports, so a WebView shell or in-page MCP tools can reuse it.
  `snapshot` also carries read-only presentation (cell `style`, sheet
  `columnWidths`) so a view can draw a workbook the way it was saved.
- `univer-spike/` is a Univer 1.2 adapter that uses only that API, inside a
  small product shell: app bar, function reference, formula issues, array
  preview, selection totals, light and dark themes. Delete, copy and paste,
  and fill (the handle, Ctrl+D, Ctrl+R) work on values and formulas, and the
  handle continues number, text-and-number and day and month name series.
  A number with no number format that is too long for its column is drawn
  with its decimals rounded, and never in more than 11 characters. The
  [General numbers](../docs/specs/univer-spike.md#general-numbers) section
  quotes Microsoft's General format and lists the choices that are Workbook
  Forge's own. On a touch device a tap selects without asking
  for the keyboard, a double tap, the Edit button or the formula bar starts
  typing, and a swipe scrolls the grid; this is tested with emulated touch
  only.
  [`univer-spike/FLOWS.md`](univer-spike/FLOWS.md) lists the user flows and
  a check list to run on a phone.   The Functions panel is built from the
  validated module manifest
  `fixtures/ui-modules/formula-lab-functions.v1.json` (proposed spec 15).
  The Bindings panel mounts a `bound-form` generated from a workbook's
  declared v1 bindings (`generateBoundForm` / `python/workbook_forge/ui_modules.py`);
  values come from session observations and the renderer does not calculate.
  The Formula issues panel mounts `formula-issues` from
  `fixtures/ui-modules/formula-lab-issues.v1.json` over `session.diagnostics`
  (same observation rule).   The Array result panel mounts `array-preview` from
  `fixtures/ui-modules/formula-lab-array-preview.v1.json` over
  `session.array_result` (display only; no spill). Chrome panel order comes
  from Formula Lab-internal `view-composition`
  (`fixtures/ui-modules/formula-lab-chrome.v1.json`). Manifests share one
  fail-closed validator twin (`validateManifest` /
  `validate_ui_module_manifest`) with refusals in
  `fixtures/ui-modules/manifest-refusals.v1.json`. Shared panel list,
  empty (`role="status"`), aria-labelled lists/tables, and labeled meta
  markup live under `univer-spike/src/view-modules/` with `vm-*` classes in
  `shell.css`. Authoring contract:
  [`univer-spike/VIEW_MODULES.md`](univer-spike/VIEW_MODULES.md). That
  companion is not a host API.

Findings, configuration matrix, contract and results:
[`docs/specs/univer-spike.md`](../docs/specs/univer-spike.md).
