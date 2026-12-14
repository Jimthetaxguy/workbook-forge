"""Excel Desktop observation harness for synthetic workbooks.

Excel cannot run in the cloud. This package:

1. Generates synthetic workbooks (accounting corpus + bench smoke fixtures)
   and a manifest of cells to observe.
2. Observes those cells on a machine with Excel (Windows COM, macOS
   AppleScript, or a documented manual VBA / Office Script path).
3. Compares sanitized receipts to independent expected values and reports
   Python/Rust engine diffs against Excel.

Expected values never come from either Workbook Forge engine.
"""

from __future__ import annotations

from .compare import compare_receipt, compare_manifest_dir
from .generate import DEFAULT_OUT, generate_bundle
from .observe import observe_manifest, sanitize_receipt
from .receipt import RECEIPT_SCHEMA, validate_receipt

__all__ = [
    "DEFAULT_OUT",
    "RECEIPT_SCHEMA",
    "compare_manifest_dir",
    "compare_receipt",
    "generate_bundle",
    "observe_manifest",
    "sanitize_receipt",
    "validate_receipt",
]
