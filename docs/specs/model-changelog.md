# Workbook model changelog

`model_version` is the semantic generation. `schema_version` is the wire shape. See [model-versioning.md](model-versioning.md).

## 1 — 2026-09-29

- **Breaking:** no. First version.
- **schema_version:** 1
- **Summary:** Workbook, Sheet, Cell, Formula, error values, `Sheet!A1` dependencies, provenance, semantic cell bindings, and calculation diagnostics.
- **Migration:** none. Readers reject a missing `schema_version` or `model_version` instead of defaulting it. Unsupported versions fail with `unsupported_schema_version` or `unsupported_model_version`.
- **Calculation semantics:** engines recompute dependencies and formula results from formula text. Unsupported functions are classified and not evaluated. Excel errors are values on `Formula.result`. Cycles, parse failures, oversized ranges, and unknown sheets are diagnostics. Dependents of a failed formula are `blocked_dependency` and do not fall back to an imported cache.

- **Defect note (2026-09-30):** three reader and writer defects were fixed without a version bump, since each brought the code to the rule already declared for version 1: a scalar formula whose value is a blank reference now has `Formula.result` 0 in both engines instead of `null`; every writer refuses a `schema_version` or `model_version` other than 1 before producing bytes; and `_xHHHH_` escapes in string parts are decoded on intake and written on export. A document calculated before this note may hold `null` where 0 is now written.
- **Combine note (2026-09-28):** multi-case operating-scenario golden inputs live beside the shared fixture; they do not bump `model_version`. Dimension maxima were added to the v1 schema without a version bump (additive validation only).
- **Behavior note (2026-12-08):** cell and formula-result text longer than 32,767 UTF-16 code units is refused at hydrate with `resource_limit` in both engines. The wire shape is unchanged; only documents that used to load and exceed the limit are refused (spec 03; Microsoft's cell text limit).
- **Behavior note (2026-12-16):** the same `cell_text_utf16` bound is enforced at XLSX intake (shared-string table and inline/`str` cell text) before retaining oversized strings, still as `resource_limit` with limit name and observed size in the message (sheet/address when known). Wire shape, `schema_version`, and `model_version` are unchanged (spec 03 first slice).
- **Behavior note (2026-12-16):** array results whose shape exceeds `array_value_elements` (100,000) are refused with `resource_limit` before materialising when the shape is known (SEQUENCE / RANDARRAY / shared `ArrayValue` boundary and shaping builders). Messages carry limit name and observed size; sheet/address when cell-tied. Documents that previously allocated an oversize array or surfaced `#NUM!` for that budget may now refuse instead. Wire shape, `schema_version`, and `model_version` are unchanged (spec 03 slice 2).
- **Behavior note (2026-10-14):** readers still accept an optional `source_path` and a provenance `source`, then drop a filesystem path instead of copying it into the model they return. New canonical JSON omits `source_path`. Duplicate JSON keys are refused with `duplicate_key`. A document nested past 128 containers is refused with `resource_limit`. The calculation report is a separate document, not a new workbook field, so `schema_version` and `model_version` stay at 1. Cell provenance is still the origin of `Cell.value`. An output origin of `calculated` on the report means `Formula.result` was produced by the engine.
