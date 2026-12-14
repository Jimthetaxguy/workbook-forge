---
author: Cursor Agent
created: 2026-12-14
type: engineering-guide
status: active
scope: Local Excel Desktop observation harness for synthetic workbooks
summary: Generate synthetic workbooks and an observe-cell manifest, run Excel on a local machine, compare sanitized receipts to independent expected values and to both Forge engines.
---
# Excel Desktop observation harness

Excel Desktop cannot run in the cloud. Jim runs observations on a machine with
Microsoft Excel. This harness (`tools/excel_desktop/`) prepares synthetic
workbooks, records sanitized receipts, and compares them to independent
expected values. It complements the older round-trip oracle in
`tools/excel_oracle.py` (canonical / red-flag contracts) with a corpus- and
bench-oriented observe loop.

Expected values come from accounting-corpus sidecars or pure-Python bench
arithmetic. They are **never** taken from the Python or Rust engines. Engine
results appear only as diffs against Excel and against those independent
expectations.

## Commands

From the repository root (`PYTHONPATH` including the checkout):

```sh
# 1) Generate synthetic workbooks + MANIFEST.json
python -m tools.excel_desktop generate --out .verification/excel_desktop

# 2) On a machine with Excel — automated drivers
python -m tools.excel_desktop observe --manifest .verification/excel_desktop/MANIFEST.json

#    or print the manual VBA / Office Script procedure
python -m tools.excel_desktop observe --manifest .verification/excel_desktop/MANIFEST.json --print-manual

# 3) Compare receipts to independent expected values (+ engine diffs)
python -m tools.excel_desktop compare --manifest .verification/excel_desktop/MANIFEST.json
```

Default generation mixes a few `tools/accounting_corpus` scenarios (`1k`) with
the `tools/bench` `journey-smoke` fixture. Artifacts land under
`.verification/excel_desktop/` (gitignored). Do not commit large generated
workbooks.

## Drivers (permissive only)

| Driver | Licence / deps | Notes |
| --- | --- | --- |
| `windows_com` | Optional local `pywin32` (PSF) | `CalculateFullRebuild`; not a repo dependency |
| `macos_applescript` | System `osascript` | Same full-rebuild isolation rule as `excel_oracle` |
| `manual` + VBA | None | `tools/excel_desktop/macros/ObserveManifest.bas` |
| `manual` + Office Script | None | `tools/excel_desktop/macros/ObserveManifest.office.js` (sheet `calculate` only) |

xlwings is BSD-3-Clause and may be used locally; this harness does not depend
on it. Close every other workbook before a full rebuild. The harness never
changes global calculation, iteration, or security settings, never executes
unrelated macros, and never records usernames, home paths, machine names, or
licence fields (`sanitized: true` on every receipt).

## Receipts and fixtures

- Schema: [`schemas/excel-desktop-receipt.v1.schema.json`](../schemas/excel-desktop-receipt.v1.schema.json)
- Manifest schema: [`schemas/excel-desktop-manifest.v1.schema.json`](../schemas/excel-desktop-manifest.v1.schema.json)
- Hand-authored samples under [`fixtures/excel_desktop/`](../fixtures/excel_desktop/) are labelled
  `synthetic_label` and are **not** real Excel output. Tests use those only.

Before committing a real Desktop receipt, run `tools/sanitize_receipt.py` on any
saved workbook package as described in
[Sharing observation evidence](excel-observations.md#sharing-observation-evidence).

## Related docs

- [Excel observations](excel-observations.md) — meanings, red-flag round-trip oracle
- [Accounting corpus](accounting-corpus.md) — synthetic workload generator
- [Benchmarking](benchmarking.md) — `tools/bench` fixtures
- [Evidence grades](evidence-grades.md) — when an observation can grade a function
