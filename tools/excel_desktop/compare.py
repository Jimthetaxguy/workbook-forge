"""Compare Excel Desktop receipts to independent expected values and engines."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .receipt import load_json, write_json
from .values import classify_raw, values_match


def _toolkit_values(
    *,
    workbook_path: Path | None,
    document_path: Path | None,
    refs: list[str],
    backend: str,
) -> dict[str, Any] | None:
    """Calculate with one Forge backend. None when the backend is unavailable."""
    from workbook_forge.toolkit import NativeUnavailableError, WorkbookModel

    document: dict[str, Any] | None = None
    if document_path is not None and document_path.is_file():
        document = json.loads(document_path.read_text(encoding="utf-8"))
    elif workbook_path is not None and workbook_path.is_file():
        from workbook_forge.xlsx import import_xlsx

        imported = import_xlsx(workbook_path)
        document = imported.to_dict() if hasattr(imported, "to_dict") else imported.document
    if document is None:
        return None
    try:
        model = WorkbookModel(document=document, backend=backend)
    except NativeUnavailableError:
        return None
    report = model.calculate()
    values = report.get("values") or {}
    return {ref: values.get(ref) for ref in refs}


def _diff_maps(
    expected: dict[str, Any],
    observed_cells: list[dict[str, Any]],
    *,
    tol: float,
) -> list[dict[str, Any]]:
    by_ref = {cell["ref"]: cell for cell in observed_cells}
    diffs: list[dict[str, Any]] = []
    for ref, exp in expected.items():
        cell = by_ref.get(ref)
        if cell is None:
            diffs.append({"ref": ref, "kind": "missing_observation", "expected": exp})
            continue
        if not values_match(exp, cell, tol=tol):
            diffs.append(
                {
                    "ref": ref,
                    "kind": "value_mismatch",
                    "expected": exp,
                    "observed": {
                        "type": cell.get("type"),
                        "value": cell.get("value"),
                        "error": cell.get("error"),
                    },
                }
            )
    return diffs


def _expected_from_observed(cell: dict[str, Any]) -> Any:
    if cell.get("type") == "error":
        return {"error": cell.get("error")}
    if cell.get("type") == "blank":
        return None
    return cell.get("value")


def _engine_diffs(
    expected: dict[str, Any],
    engine_values: dict[str, Any] | None,
    excel_cells: list[dict[str, Any]],
    *,
    backend: str,
    tol: float,
) -> dict[str, Any]:
    if engine_values is None:
        return {"backend": backend, "available": False, "vs_expected": [], "vs_excel": []}
    excel_by_ref = {cell["ref"]: cell for cell in excel_cells}
    vs_expected: list[dict[str, Any]] = []
    vs_excel: list[dict[str, Any]] = []
    for ref, exp in expected.items():
        eng_obs = classify_raw(engine_values.get(ref))
        if not values_match(exp, eng_obs, tol=tol):
            vs_expected.append({"ref": ref, "expected": exp, "engine": eng_obs})
        excel_cell = excel_by_ref.get(ref)
        if excel_cell is not None and not values_match(
            _expected_from_observed(excel_cell), eng_obs, tol=tol
        ):
            vs_excel.append(
                {
                    "ref": ref,
                    "excel": {
                        "type": excel_cell.get("type"),
                        "value": excel_cell.get("value"),
                        "error": excel_cell.get("error"),
                    },
                    "engine": eng_obs,
                }
            )
    return {
        "backend": backend,
        "available": True,
        "vs_expected": vs_expected,
        "vs_excel": vs_excel,
    }


def compare_receipt(
    receipt_path: Path | str,
    *,
    expected_path: Path | str | None = None,
    workbook_path: Path | str | None = None,
    document_path: Path | str | None = None,
    include_engines: bool = True,
    tol: float = 1e-9,
) -> dict[str, Any]:
    """Compare one receipt to its expected JSON and optionally both engines."""
    receipt_path = Path(receipt_path)
    receipt = load_json(receipt_path)
    base = receipt_path.parent
    workbook_meta = receipt.get("workbook") or {}
    workbook_id = str(workbook_meta.get("id") or receipt_path.stem.replace(".receipt", ""))

    if expected_path is None:
        candidates = [
            base / f"{workbook_id}.expected.json",
            base.parent / f"{workbook_id}.expected.json",
        ]
        expected_path = next((path for path in candidates if path.is_file()), None)
    else:
        expected_path = Path(expected_path)
    if expected_path is None or not Path(expected_path).is_file():
        raise FileNotFoundError(f"expected JSON not found for {workbook_id}")

    expected_doc = load_json(Path(expected_path))
    expected = dict(expected_doc.get("expected", expected_doc))
    excel_diffs = _diff_maps(expected, list(receipt.get("cells") or []), tol=tol)

    resolved_workbook: Path | None
    if workbook_path is not None:
        resolved_workbook = Path(workbook_path)
    else:
        candidates = [
            base / str(workbook_meta.get("relative_name") or ""),
            base.parent / str(workbook_meta.get("relative_name") or ""),
        ]
        resolved_workbook = next((path for path in candidates if path.is_file()), None)

    resolved_document: Path | None = Path(document_path) if document_path else None
    if resolved_document is None and resolved_workbook is not None:
        alt = resolved_workbook.with_name(f"{resolved_workbook.stem}.document.json")
        resolved_document = alt if alt.is_file() else None

    engines: dict[str, Any] = {}
    if include_engines:
        refs = list(expected)
        for backend in ("python", "rust"):
            values = _toolkit_values(
                workbook_path=resolved_workbook,
                document_path=resolved_document,
                refs=refs,
                backend=backend,
            )
            engines[backend] = _engine_diffs(
                expected,
                values,
                list(receipt.get("cells") or []),
                backend=backend,
                tol=tol,
            )

    status = "pass"
    if excel_diffs:
        status = "excel_mismatch"
    elif any(
        engines.get(name, {}).get("available") and engines[name]["vs_excel"]
        for name in ("python", "rust")
    ):
        status = "engine_excel_diff"
    elif receipt.get("status") not in {"observed", "prepared"} and not receipt.get(
        "synthetic_label"
    ):
        status = "receipt_not_observed"

    if receipt.get("synthetic_label") and status == "receipt_not_observed":
        status = "pass"

    return {
        "schema": "excel-desktop-compare.v1",
        "workbook_id": workbook_id,
        "receipt": str(receipt_path.name),
        "expected_source": expected_doc.get("expected_source"),
        "status": status,
        "excel_vs_expected": excel_diffs,
        "engines": engines,
        "tol": tol,
        "note": (
            "Expected values are independent arithmetic / corpus sidecars; "
            "never taken from either engine."
        ),
    }


def compare_manifest_dir(
    manifest_path: Path | str,
    *,
    receipts_dir: Path | str | None = None,
    include_engines: bool = True,
    out_path: Path | str | None = None,
) -> dict[str, Any]:
    manifest_path = Path(manifest_path)
    manifest = load_json(manifest_path)
    base = manifest_path.parent
    receipts = Path(receipts_dir) if receipts_dir else base / "receipts"
    reports = []
    for entry in manifest.get("workbooks", []):
        receipt = receipts / f"{entry['id']}.receipt.json"
        if not receipt.is_file():
            reports.append(
                {
                    "workbook_id": entry["id"],
                    "status": "missing_receipt",
                    "excel_vs_expected": [],
                    "engines": {},
                }
            )
            continue
        doc = base / f"{Path(entry['workbook']).stem}.document.json"
        reports.append(
            compare_receipt(
                receipt,
                expected_path=base / entry["expected"],
                workbook_path=base / entry["workbook"],
                document_path=doc if doc.is_file() else None,
                include_engines=include_engines,
            )
        )
    summary = {
        "schema": "excel-desktop-compare-batch.v1",
        "manifest_id": manifest.get("id"),
        "reports": reports,
        "passed": sum(1 for item in reports if item.get("status") == "pass"),
        "total": len(reports),
    }
    if out_path is not None:
        write_json(Path(out_path), summary)
    return summary


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare Excel Desktop receipts to independent expected values."
    )
    parser.add_argument("--manifest", type=Path, help="MANIFEST.json from generate")
    parser.add_argument("--receipt", type=Path, help="single receipt JSON")
    parser.add_argument("--expected", type=Path, help="expected JSON for --receipt")
    parser.add_argument("--workbook", type=Path, help="xlsx for engine diffs")
    parser.add_argument("--receipts-dir", type=Path)
    parser.add_argument("--out", type=Path, help="write compare report JSON")
    parser.add_argument("--skip-engines", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.manifest:
        report = compare_manifest_dir(
            args.manifest,
            receipts_dir=args.receipts_dir,
            include_engines=not args.skip_engines,
            out_path=args.out,
        )
    elif args.receipt:
        report = compare_receipt(
            args.receipt,
            expected_path=args.expected,
            workbook_path=args.workbook,
            include_engines=not args.skip_engines,
        )
        if args.out:
            write_json(args.out, report)
    else:
        raise SystemExit("pass --manifest or --receipt")
    print(json.dumps(report, indent=2, sort_keys=True))
    if args.manifest:
        return 0 if report.get("passed") == report.get("total") else 1
    return 0 if report.get("status") == "pass" else 1
