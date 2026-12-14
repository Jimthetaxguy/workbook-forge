"""Observe synthetic workbooks in Excel Desktop and write sanitized receipts.

Drivers (no copyleft deps):

- ``windows_com`` — optional ``win32com.client`` (pywin32, PSF) when installed locally
- ``macos_applescript`` — ``/usr/bin/osascript`` (stdlib + system binary)
- ``manual`` — ingest a JSON cell dump produced by the VBA / Office Script macros

xlwings is BSD-3-Clause and may be used locally, but this harness does not
depend on it; AppleScript and COM cover the automated paths.
"""

from __future__ import annotations

import argparse
import platform
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .receipt import load_json, sha256_file, validate_receipt, write_json
from .values import classify_raw, split_ref

ROOT = Path(__file__).resolve().parents[2]
MACROS_DIR = Path(__file__).resolve().parent / "macros"

_PATHISH = re.compile(
    r"(?i)(?:file://)?(?:~(?=/)|/(?:Users|home|private|var|tmp|Volumes)(?=/)|[A-Za-z]:\\)[^\s\"']*"
)
_HOSTISH = re.compile(r"(?i)\b(?:hostname|computer(?:\s*name)?|user(?:name)?)\s*[:=]\s*\S+")


def sanitize_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    """Drop forbidden keys and scrub path/host fragments from strings."""
    # Basename before path scrubbing so Absolute\\path\\file.xlsx → file.xlsx.
    if isinstance(receipt, dict):
        workbook = receipt.get("workbook")
        if isinstance(workbook, dict) and "relative_name" in workbook:
            workbook["relative_name"] = Path(str(workbook["relative_name"]).replace("\\", "/")).name
    cleaned = _scrub(receipt)
    if not isinstance(cleaned, dict):
        raise TypeError("receipt must be an object")
    cleaned["sanitized"] = True
    return cleaned


def _scrub(node: Any) -> Any:
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for key, value in node.items():
            lowered = str(key).casefold()
            if lowered in {
                "username",
                "user",
                "home",
                "homedir",
                "machine",
                "hostname",
                "computer",
                "computer_name",
                "licence",
                "license",
                "license_key",
                "product_key",
                "absolute_path",
                "abspath",
                "full_path",
                "local_path",
            }:
                continue
            out[str(key)] = _scrub(value)
        return out
    if isinstance(node, list):
        return [_scrub(item) for item in node]
    if isinstance(node, str):
        text = _PATHISH.sub("<path>", node)
        text = _HOSTISH.sub("<redacted>", text)
        return text
    return node


def _cell_record(ref: str, raw: Any) -> dict[str, Any]:
    sheet, address = split_ref(ref)
    typed = classify_raw(raw)
    return {
        "ref": ref,
        "sheet": sheet,
        "address": address,
        "type": typed["type"],
        "value": typed["value"],
        "error": typed["error"],
    }


def _base_receipt(
    *,
    workbook_id: str,
    workbook_name: str,
    workbook_sha: str,
    manifest_id: str | None,
    driver: str,
    platform_name: str | None,
    version: str | None,
    full_recalc: bool | None,
    cells: list[dict[str, Any]],
    status: str,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    return sanitize_receipt(
        {
            "schema": "excel-desktop-receipt.v1",
            "kind": "excel_desktop_observation",
            "synthetic_label": None,
            "status": status,
            "harness": "excel_desktop.v1",
            "event_time": datetime.now(timezone.utc).isoformat(),
            "excel": {
                "product": "Microsoft Excel",
                "version": version,
                "platform": platform_name,
                "driver": driver,
            },
            "workbook": {
                "id": workbook_id,
                "relative_name": workbook_name,
                "sha256": workbook_sha,
            },
            "manifest_id": manifest_id,
            "full_recalc": full_recalc,
            "cells": cells,
            "sanitized": True,
            "notes": notes or [],
        }
    )


def _copy_scratch(src: Path, scratch: Path) -> Path:
    dest = scratch / src.name
    shutil.copy2(src, dest)
    return dest


def _observe_windows_com(workbook: Path, refs: list[str]) -> tuple[list[dict[str, Any]], str | None]:
    try:
        import win32com.client  # type: ignore
    except ImportError as exc:  # pragma: no cover - Windows-only optional path
        raise RuntimeError(
            "win32com is not installed. Install pywin32 locally (PSF licence) "
            "or use --driver manual with the VBA macro."
        ) from exc

    excel = win32com.client.DispatchEx("Excel.Application")
    excel.Visible = False
    excel.DisplayAlerts = False
    version = str(excel.Version)
    book = None
    try:
        book = excel.Workbooks.Open(str(workbook.resolve()), ReadOnly=True)
        # Full rebuild for the application; require a single owned workbook.
        excel.CalculateFullRebuild()
        cells: list[dict[str, Any]] = []
        for ref in refs:
            sheet_name, address = split_ref(ref)
            sheet = book.Worksheets(sheet_name)
            raw = sheet.Range(address).Value
            # Excel errors often surface as COM exception text via Text; try Text.
            try:
                text = sheet.Range(address).Text
            except Exception:  # noqa: BLE001
                text = None
            if isinstance(raw, str) and raw.startswith("#"):
                cells.append(_cell_record(ref, raw))
            elif text and isinstance(text, str) and text.startswith("#"):
                cells.append(_cell_record(ref, text))
            else:
                cells.append(_cell_record(ref, raw))
        return cells, version
    finally:
        if book is not None:
            book.Close(SaveChanges=False)
        excel.Quit()


def _applescript_for_refs(refs: list[str]) -> str:
    reads = []
    for ref in refs:
        sheet, address = split_ref(ref)
        reads.append(
            f'set cellDump to cellDump & "{ref}=" & '
            f'(my cellText(targetBook, "{sheet}", "{address}")) & linefeed'
        )
    body = "\n".join(reads)
    return f'''
on cellText(targetBook, sheetName, addr)
    try
        set theRange to range addr of worksheet sheetName of targetBook
        set raw to value of theRange
        try
            set shown to (theRange's text formula) as text
        on error
            set shown to ""
        end try
        if class of raw is list then
            return "#VALUE!"
        end if
        if raw is missing value then
            return ""
        end if
        set asText to raw as text
        if asText starts with "#" then
            return asText
        end if
        if shown starts with "#" then
            return shown
        end if
        return asText
    on error errMsg
        return "#REF!"
    end try
end cellText

on run argv
    set workbookPath to item 1 of argv
    set workbookName to item 2 of argv
    set workbookFile to POSIX file workbookPath
    tell application "Microsoft Excel"
        activate
        if (count of workbooks) is not 0 then error "Full rebuild requires Excel to have no other open workbooks"
        open workbookFile
        if not (exists workbook workbookName) then error "workbook did not open"
        set targetBook to workbook workbookName
        calculate full rebuild
        set cellDump to ""
{body}
        set excelVersion to (version as text)
        close targetBook saving no
        return "excel_version=" & excelVersion & linefeed & cellDump
    end tell
end run
'''


def _observe_macos_applescript(
    workbook: Path, refs: list[str], *, timeout: float = 180
) -> tuple[list[dict[str, Any]], str | None]:
    script = _applescript_for_refs(refs)
    with tempfile.TemporaryDirectory(prefix="wf-excel-desktop-") as tmp:
        script_path = Path(tmp) / "observe.applescript"
        script_path.write_text(script, encoding="utf-8")
        completed = subprocess.run(
            ["/usr/bin/osascript", str(script_path), str(workbook.resolve()), workbook.name],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    if completed.returncode != 0:
        err = (completed.stderr or completed.stdout or "AppleScript failed").strip()
        raise RuntimeError(err[:500])
    version = None
    cells: list[dict[str, Any]] = []
    for line in completed.stdout.splitlines():
        if line.startswith("excel_version="):
            version = line.split("=", 1)[1].strip() or None
            continue
        if "=" not in line:
            continue
        ref, raw = line.split("=", 1)
        cells.append(_cell_record(ref.strip(), raw))
    return cells, version


def _load_manual_dump(path: Path) -> tuple[list[dict[str, Any]], str | None, str]:
    payload = load_json(path)
    driver = str(payload.get("driver") or "manual_vba")
    if driver not in {"manual_vba", "manual_office_script"}:
        driver = "manual_vba"
    version = payload.get("excel_version")
    version_s = str(version) if version is not None else None
    cells_raw = payload.get("cells")
    if not isinstance(cells_raw, dict):
        raise ValueError("manual dump needs an object map cells: {ref: value}")
    cells = [_cell_record(str(ref), value) for ref, value in cells_raw.items()]
    return cells, version_s, driver


def observe_workbook(
    *,
    workbook_path: Path,
    workbook_id: str,
    refs: list[str],
    manifest_id: str | None,
    driver: str,
    manual_dump: Path | None = None,
    scratch_dir: Path | None = None,
) -> dict[str, Any]:
    """Open one workbook, force full recalc, record typed cells, sanitize."""
    if not workbook_path.is_file():
        raise FileNotFoundError(workbook_path)
    workbook_sha = sha256_file(workbook_path)
    system = platform.system().casefold()
    platform_name = (
        "windows" if system.startswith("win") else "macos" if system == "darwin" else "unknown"
    )

    if driver == "auto":
        if manual_dump is not None:
            driver = "manual"
        elif system.startswith("win"):
            driver = "windows_com"
        elif system == "darwin":
            driver = "macos_applescript"
        else:
            raise RuntimeError(
                "No Excel automation driver on this OS. Generate a dump with "
                f"the macros in {MACROS_DIR} and pass --manual-dump."
            )

    notes: list[str] = []
    cells: list[dict[str, Any]] = []
    version: str | None = None
    used_driver = driver
    status = "observed"
    full_recalc: bool | None = True

    try:
        if driver == "manual":
            if manual_dump is None:
                raise RuntimeError("manual driver requires --manual-dump PATH")
            cells, version, used_driver = _load_manual_dump(manual_dump)
            full_recalc = True
            platform_name = "unknown"
        else:
            with tempfile.TemporaryDirectory(prefix="wf-excel-obs-") as tmp:
                scratch = Path(scratch_dir) if scratch_dir else Path(tmp)
                scratch.mkdir(parents=True, exist_ok=True)
                owned = _copy_scratch(workbook_path, scratch)
                if driver == "windows_com":
                    cells, version = _observe_windows_com(owned, refs)
                    used_driver = "windows_com"
                    platform_name = "windows"
                elif driver == "macos_applescript":
                    cells, version = _observe_macos_applescript(owned, refs)
                    used_driver = "macos_applescript"
                    platform_name = "macos"
                else:
                    raise ValueError(f"unknown driver: {driver}")
        # Keep only requested refs, in manifest order.
        by_ref = {cell["ref"]: cell for cell in cells}
        ordered = [by_ref[ref] for ref in refs if ref in by_ref]
        missing = [ref for ref in refs if ref not in by_ref]
        if missing:
            notes.append(f"missing_refs:{len(missing)}")
            status = "failed" if not ordered else "observed"
            for ref in missing:
                sheet, address = split_ref(ref)
                ordered.append(
                    {
                        "ref": ref,
                        "sheet": sheet,
                        "address": address,
                        "type": "error",
                        "value": None,
                        "error": "#REF!",
                    }
                )
        cells = ordered
    except Exception as exc:  # noqa: BLE001 - receipt must record the failure
        status = "blocked" if "no other open workbooks" in str(exc).casefold() else "failed"
        notes.append(str(exc)[:400])
        cells = []
        full_recalc = False

    if used_driver in {"auto", "manual"}:
        used_driver = "manual_vba"
    receipt = _base_receipt(
        workbook_id=workbook_id,
        workbook_name=workbook_path.name,
        workbook_sha=workbook_sha,
        manifest_id=manifest_id,
        driver=used_driver,
        platform_name=platform_name,
        version=version,
        full_recalc=full_recalc,
        cells=cells,
        status=status,
        notes=notes,
    )
    issues = validate_receipt(receipt)
    if issues and status == "observed":
        receipt["status"] = "failed"
        receipt["notes"] = list(receipt.get("notes") or []) + issues[:5]
    return receipt


def observe_manifest(
    manifest_path: Path,
    *,
    out_dir: Path | None = None,
    driver: str = "auto",
    manual_dumps: dict[str, Path] | None = None,
) -> list[Path]:
    """Observe every workbook in a manifest; write one receipt JSON each."""
    manifest = load_json(manifest_path)
    base = manifest_path.parent
    dest = out_dir or (base / "receipts")
    dest.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for entry in manifest.get("workbooks", []):
        workbook = base / entry["workbook"]
        dump = None
        if manual_dumps and entry["id"] in manual_dumps:
            dump = manual_dumps[entry["id"]]
        receipt = observe_workbook(
            workbook_path=workbook,
            workbook_id=entry["id"],
            refs=list(entry["observe"]),
            manifest_id=str(manifest.get("id")),
            driver=driver,
            manual_dump=dump,
        )
        path = write_json(dest / f"{entry['id']}.receipt.json", receipt)
        written.append(path)
    return written


def print_manual_instructions(manifest_path: Path) -> None:
    manifest = load_json(manifest_path)
    print("Manual Excel Desktop observation")
    print("================================")
    print(f"Manifest: {manifest_path.name} ({manifest.get('id')})")
    print(f"VBA macro: {MACROS_DIR / 'ObserveManifest.bas'}")
    print(f"Office Script: {MACROS_DIR / 'ObserveManifest.office.js'}")
    print()
    print("1. Close every open workbook in Excel.")
    print("2. Open one synthetic workbook from the manifest directory.")
    print("3. Run the VBA or Office Script; it forces a full recalc and")
    print("   writes a cell dump JSON (basename only; no paths).")
    print("4. Re-run this tool with --driver manual --manual-dump <dump.json>")
    print("   (repeat per workbook id), or place dumps as")
    print("   <out>/manual/<workbook-id>.dump.json and pass --manual-dir.")
    print()
    for entry in manifest.get("workbooks", []):
        print(f"- {entry['id']}: {entry['workbook']} ({len(entry['observe'])} cells)")


def _parse_manual_dir(path: Path | None) -> dict[str, Path]:
    if path is None or not path.is_dir():
        return {}
    return {item.stem.replace(".dump", ""): item for item in path.glob("*.dump.json")}


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Observe synthetic workbooks in Excel Desktop (local machine)."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, help="receipt output directory")
    parser.add_argument(
        "--driver",
        choices=["auto", "windows_com", "macos_applescript", "manual"],
        default="auto",
    )
    parser.add_argument("--manual-dump", type=Path, help="single workbook dump JSON")
    parser.add_argument("--workbook-id", help="with --manual-dump, which workbook id")
    parser.add_argument("--manual-dir", type=Path, help="directory of <id>.dump.json files")
    parser.add_argument(
        "--print-manual",
        action="store_true",
        help="print the manual VBA/Office Script procedure and exit",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.print_manual:
        print_manual_instructions(args.manifest)
        return 0
    dumps = _parse_manual_dir(args.manual_dir)
    if args.manual_dump is not None:
        if not args.workbook_id:
            raise SystemExit("--manual-dump requires --workbook-id")
        dumps[args.workbook_id] = args.manual_dump
    paths = observe_manifest(
        args.manifest,
        out_dir=args.out,
        driver=args.driver,
        manual_dumps=dumps or None,
    )
    for path in paths:
        print(path)
    return 0


# Typing aid for tests that inject drivers.
DriverFn = Callable[[Path, list[str]], tuple[list[dict[str, Any]], str | None]]
