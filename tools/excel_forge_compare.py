#!/usr/bin/env python3
"""Compare Workbook Forge with Microsoft Excel Desktop, one formula per worksheet.

Each case is a small worksheet: typed input values written into a new synthetic
workbook, and one formula (plus any setup formulas) that Excel enters through
its own parser over AppleScript, so Excel spells function prefixes itself.
Excel recalculates only the owned workbook's used ranges, saves that workbook
in place and closes it; the harness then reads the saved value caches and
compares them with both Forge engines.

Two entry modes match the two ways a formula reaches a worksheet:

``dynamic``
    Range.Formula2 (dynamic-array Excel, what typing a formula does today).
    Excel's AppleScript dictionary has no ``formula2`` property, so the harness
    enters a unique numeric placeholder and replaces it with the formula using
    ``formula version using formula2``. An array result spills; the saved
    ``ref`` gives its shape. Range.Replace leaves its options as Excel's next
    Find and Replace defaults, and the receipt says so.
``legacy``
    Range.Formula (implicit intersection, as in a pre-365 file), or
    Range.FormulaArray over ``check_range`` for an array case.

A run without ``--run-excel`` only prepares the workbook and script. An
unavailable Excel is a blocked run, never agreement. Receipts carry Excel and
OS versions and the date, and no local paths.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
from typing import Any
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import excel_oracle as oracle  # noqa: E402

HARNESS = "excel_forge_compare_v1"
MODES = ("dynamic", "legacy")
SCALAR_ANCHOR = "F1"
ERRORS = {"#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#GETTING_DATA",
          "#SPILL!", "#CALC!", "#FIELD!", "#BLOCKED!", "#CONNECT!", "#BUSY!", "#UNKNOWN!", "#PYTHON!"}
# Functions that reach outside the workbook, reveal the machine or call code.
# The case corpus is authored input, but these never go to Excel.
DENIED_FUNCTIONS = {
    "WEBSERVICE", "FILTERXML", "RTD", "STOCKHISTORY", "INFO", "CELL", "HYPERLINK", "CALL",
    "REGISTER.ID", "IMAGE", "PY", "COPILOT", "TRANSLATE", "DETECTLANGUAGE", "SQL.REQUEST",
    "CUBEVALUE", "CUBEMEMBER", "CUBESET", "CUBERANKEDMEMBER", "CUBEKPIMEMBER", "CUBEMEMBERPROPERTY",
    "CUBESETCOUNT", "EUROCONVERT", "IMPORTRANGE",
}
# A number, not a name: a bare name entered through Range.Formula becomes
# "=@NAME" in Formula2, and the "@" would survive the replace.
PLACEHOLDER = "918273645546372"
ABS_TOL = 1e-9
REL_TOL = 1e-9
_ADDRESS = re.compile(r"\$?([A-Z]{1,3})\$?([1-9][0-9]{0,6})\Z")
_CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")

BUILTIN_CASES: list[dict[str, Any]] = [
    {
        "id": "INDEX_array_constant_row",
        "formula": "=INDEX({1,2;3,4},2)",
        "setup_cells": {},
        "source": {"kind": "builtin", "note": "Row 2 of a 2x2 array constant; Forge returns the scalar 3."},
    },
    {
        "id": "INDEX_array_constant_cell",
        "formula": "=INDEX({1,2;3,4},2,1)",
        "setup_cells": {},
        "source": {"kind": "builtin", "note": "Control: row 2, column 1 is a single value in every Excel."},
    },
]


# --------------------------------------------------------------------------
# Cases
# --------------------------------------------------------------------------

def _split(address: str) -> tuple[int, int]:
    match = _ADDRESS.fullmatch(address)
    if not match:
        raise ValueError(f"invalid cell address: {address!r}")
    return oracle._address_key(match.group(1) + match.group(2))


def range_cells(reference: str) -> tuple[str, int, int]:
    """Top-left address and [rows, columns] of ``A1`` or ``A1:B2``."""
    start, _, end = reference.partition(":")
    top, left = _split(start)
    bottom, right = _split(end or start)
    if bottom < top or right < left:
        raise ValueError(f"range is not top-left to bottom-right: {reference!r}")
    return oracle._column_name(left) + str(top), bottom - top + 1, right - left + 1


_STORAGE_PREFIX = re.compile(r"(?:_xlfn\.|_xlws\.|_xludf\.|_xlpm\.)+", re.IGNORECASE)


def _without_strings(formula: str) -> str:
    return re.sub(r'"(?:[^"]|"")*"', '""', formula)


def _function_names(formula: str) -> set[str]:
    """Every name token, called or not: LAMBDA helpers such as MAP and LET take a function as a value."""
    text = _STORAGE_PREFIX.sub("", _without_strings(formula))
    return {name.upper() for name in re.findall(r"(?<![A-Za-z0-9_.])([A-Za-z_][A-Za-z0-9_.]*)", text)}


def _check_formula(formula: Any, where: str) -> None:
    if not isinstance(formula, str) or not formula.startswith("=") or len(formula) > 8192:
        raise ValueError(f"{where}: formula must be text starting with = (at most 8192 characters)")
    if any(char in formula for char in "[]|\r\n\x00"):
        raise ValueError(f"{where}: external references, DDE and line breaks are not comparison cases")
    names = _function_names(formula)
    denied = sorted(names & DENIED_FUNCTIONS)
    if denied:
        raise ValueError(f"{where}: functions that reach outside the workbook are refused: {', '.join(denied)}")
    # A sheet reference written as Book.xlsx!Name links to another workbook even without brackets.
    if re.search(r"\.xl[a-z]*'?!", _without_strings(formula), re.IGNORECASE):
        raise ValueError(f"{where}: references to other workbooks are refused")
    # INDIRECT builds references from text at run time, so no static check can bound it.
    if "INDIRECT" in names:
        raise ValueError(f"{where}: INDIRECT is refused because its target is only known at run time")


def validate_cases(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(cases, list) or not 1 <= len(cases) <= 500:
        raise ValueError("a comparison run needs one to 500 cases")
    seen: set[str] = set()
    for case in cases:
        identifier = case.get("id")
        if not isinstance(identifier, str) or not _CASE_ID.fullmatch(identifier):
            raise ValueError(f"invalid case id: {identifier!r}")
        if identifier in seen:
            raise ValueError(f"duplicate case id: {identifier}")
        seen.add(identifier)
        _check_formula(case.get("formula"), identifier)
        if PLACEHOLDER in json.dumps(case):
            raise ValueError(f"{identifier}: case text contains the entry placeholder")
        anchor = range_cells(case["check_range"])[0] if case.get("check_range") else SCALAR_ANCHOR
        setup = case.get("setup_cells") or {}
        if not isinstance(setup, dict) or len(setup) > 200:
            raise ValueError(f"{identifier}: setup_cells must be an object of at most 200 cells")
        for address, value in setup.items():
            _split(address)
            if address == anchor:
                raise ValueError(f"{identifier}: the formula anchor {anchor} collides with a setup cell")
            if isinstance(value, str) and value.startswith("="):
                _check_formula(value, f"{identifier}!{address}")
            elif value is not None and not isinstance(value, (bool, int, float, str)):
                raise ValueError(f"{identifier}!{address}: unsupported setup value")
            elif isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"{identifier}!{address}: setup numbers must be finite")
    return cases


def cases_from_evals(evals_root: Path, statuses: tuple[str, ...] = ("mismatch", "error", "probe_fail")) -> list[dict[str, Any]]:
    """Cases the workbook-forge-evals scoreboard reports as not passing.

    Reads ``reports/spreadsheet-compat/scoreboard.json`` and the vendored
    dataset it scores, and keeps the Excel-for-the-web value beside each case
    so desktop and web can be compared too.
    """
    scoreboard = json.loads((evals_root / "reports/spreadsheet-compat/scoreboard.json").read_text(encoding="utf-8"))
    flagged: dict[str, dict[str, str]] = {}
    for item in scoreboard["mismatches"]:
        if item["status"] in statuses:
            flagged.setdefault(item["case"], {})[item["engine"]] = item["status"]
    vendor = evals_root / "vendor/spreadsheet-compat"
    raw: dict[str, dict[str, Any]] = {}
    for path in sorted((vendor / "data/tests").glob("*.json")):
        for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
            raw[case["id"]] = case
    web_results: dict[str, Any] = {}
    web_path = vendor / "results/excel-web.json"
    if web_path.is_file():
        web = json.loads(web_path.read_text(encoding="utf-8"))
        for block in web.get("function_results", {}).values():
            web_results.update(block)
    try:
        evals_commit = subprocess.run(["git", "-C", str(evals_root), "rev-parse", "HEAD"], capture_output=True,
                                      text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        evals_commit = None
    out = []
    for identifier in sorted(flagged):
        case = raw[identifier]
        web = web_results.get(identifier)
        out.append({
            "id": identifier,
            "formula": case["formula"],
            "setup_cells": dict(case.get("setup_cells") or {}),
            **({"check_range": case["check_range"]} if case.get("check_range") else {}),
            "source": {
                "kind": "workbook-forge-evals",
                "evals_commit": evals_commit,
                "scoreboard_generated_at": scoreboard.get("generated_at"),
                "scoreboard_status": flagged[identifier],
                "authored_expected": case.get("expected"),
            },
            **({"excel_web": _web_cells(web, case)} if web is not None else {}),
        })
    return out


def _web_cells(record: dict[str, Any], case: dict[str, Any]) -> list[list[Any]] | None:
    if case.get("check_range"):
        values = record.get("range_values")
        if values is None:
            return None
        _, rows, columns = range_cells(case["check_range"])
        # The web results store spilled errors as their bare names, like authored values.
        return [[_authored(values[r * columns + c]) for c in range(columns)] for r in range(rows)]
    if record.get("error"):
        return [[{"type": "error", "value": record["error"]}]]
    return [[_typed(record.get("value"))]]


# --------------------------------------------------------------------------
# Typed values
# --------------------------------------------------------------------------

def _typed(value: Any) -> dict[str, Any]:
    """Normalize a Forge, Excel-web or authored value to an observation-typed scalar."""
    if isinstance(value, dict) and "type" in value:
        return value
    if isinstance(value, dict) and "error" in value:
        return {"type": "error", "value": value["error"]}
    if value is None:
        return {"type": "blank"}
    if isinstance(value, bool):
        return {"type": "boolean", "value": value}
    if isinstance(value, (int, float)):
        return {"type": "number", "value": float(value)}
    if isinstance(value, str):
        # Forge marks errors as {"error": ...}; a plain "#N/A" string is text, as in ="#N/A".
        return {"type": "text", "value": value}
    return {"type": "other", "value": repr(value)}


def _authored(value: Any) -> dict[str, Any]:
    """A case file or Excel-web value, where an error is written as its bare name."""
    if isinstance(value, str) and value in ERRORS:
        return {"type": "error", "value": value}
    return _typed(value)


def _grid(value: Any) -> list[list[dict[str, Any]]]:
    if isinstance(value, dict) and "rows" in value:
        return [[_typed(item) for item in row] for row in value["rows"]]
    return [[_typed(value)]]


def scalar_equal(a: dict[str, Any], b: dict[str, Any]) -> bool:
    # A saved .xlsx cannot tell a formula's "" from an empty cell.
    if {a["type"], b["type"]} == {"blank", "text"}:
        return (a if a["type"] == "text" else b)["value"] == ""
    if a["type"] != b["type"]:
        return False
    if a["type"] == "number":
        x, y = a["value"], b["value"]
        return abs(x - y) <= max(ABS_TOL, REL_TOL * max(abs(x), abs(y)))
    return a == b


def grids_equal(a: list[list[dict[str, Any]]], b: list[list[dict[str, Any]]]) -> bool:
    return (len(a) == len(b) and all(len(r) == len(s) for r, s in zip(a, b))
            and all(scalar_equal(x, y) for r, s in zip(a, b) for x, y in zip(r, s)))


def describe(grid: list[list[dict[str, Any]]] | None) -> str:
    if grid is None:
        return "none"

    def one(item: dict[str, Any]) -> str:
        if item["type"] == "blank":
            return "blank"
        if item["type"] == "number":
            value = item["value"]
            return repr(int(value)) if value.is_integer() and abs(value) < 1e15 else repr(value)
        if item["type"] == "text":
            return json.dumps(item["value"], ensure_ascii=False)
        if item["type"] == "boolean":
            return "TRUE" if item["value"] else "FALSE"
        return str(item["value"])

    if len(grid) == 1 and len(grid[0]) == 1:
        return one(grid[0][0])
    return "{" + ";".join(",".join(one(item) for item in row) for row in grid) + "}"


# --------------------------------------------------------------------------
# Forge
# --------------------------------------------------------------------------

def _forge_model(case: dict[str, Any]) -> tuple[dict[str, Any], str]:
    anchor = range_cells(case["check_range"])[0] if case.get("check_range") else SCALAR_ANCHOR
    cells: dict[str, Any] = {}
    for address, value in (case.get("setup_cells") or {}).items():
        if isinstance(value, str) and value.startswith("="):
            cells[address] = {"formula": value}
        elif isinstance(value, str) and value in ERRORS:
            cells[address] = {"value": {"error": value}}
        else:
            cells[address] = {"value": value}
    cells[anchor] = {"formula": case["formula"]}
    model = {"schema_version": 1, "revision": 0, "sheets": [{"id": "s1", "name": "Sheet1", "cells": cells}],
             "inputs": {}, "outputs": {"result": {"sheet": "Sheet1", "address": anchor}}}
    return model, anchor


def forge_engines() -> dict[str, Any]:
    engines: dict[str, Any] = {}
    from workbook_forge import python_engine
    engines["python"] = python_engine
    try:
        from workbook_forge import _native
        engines["rust"] = _native
    except ImportError:
        pass
    return engines


def forge_result(engine: Any, case: dict[str, Any]) -> dict[str, Any]:
    model, anchor = _forge_model(case)
    try:
        session = engine.Session(json.dumps(model, allow_nan=False))
        report = json.loads(session.calculate(1))
    except Exception as exc:  # noqa: BLE001 - both engines raise their own error types
        message = str(exc)
        return {"status": "unsupported" if "unsupported" in message.lower() else "rejected", "detail": message[:200]}
    diagnostics = [d for d in report.get("diagnostics", []) if d.get("address") in (anchor, None)]
    if diagnostics:
        codes = sorted({d["code"] for d in diagnostics})
        detail = "; ".join(f"{d['code']}: {d.get('message', '')}"[:160] for d in diagnostics)
        return {"status": "unsupported" if "unsupported_formula" in codes else "diagnostic", "codes": codes, "detail": detail}
    if "result" not in report.get("outputs", {}):
        return {"status": "diagnostic", "detail": "no output produced"}
    return {"status": "value", "cells": _grid(report["outputs"]["result"])}


def forge_provenance() -> dict[str, Any]:
    info: dict[str, Any] = {}
    try:
        import importlib.metadata
        info["version"] = importlib.metadata.version("workbook_forge")
    except Exception:  # noqa: BLE001
        info["version"] = None
    try:
        info["commit"] = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True,
                                        text=True, check=True).stdout.strip()
        info["dirty"] = bool(subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", "python", "rust"],
                                            capture_output=True, text=True, check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        info["commit"] = None
    return info


# --------------------------------------------------------------------------
# Excel workbook and script
# --------------------------------------------------------------------------

def sheet_names(cases: list[dict[str, Any]]) -> list[str]:
    return [f"c{index:03d}" for index in range(1, len(cases) + 1)]


def write_case_workbook(path: Path, cases: list[dict[str, Any]]) -> None:
    """Input values only: every formula is entered later by Excel itself."""
    sheets: dict[str, dict[str, Any]] = {}
    errors: dict[tuple[str, str], str] = {}
    for name, case in zip(sheet_names(cases), cases):
        cells: dict[str, Any] = {}
        for address, value in (case.get("setup_cells") or {}).items():
            if isinstance(value, str) and value.startswith("="):
                continue
            if isinstance(value, str) and value in ERRORS:
                errors[(name, address)] = value
                cells[address] = {"value": None}
            else:
                cells[address] = {"value": value}
        sheets[name] = cells
    oracle.write_synthetic_workbook(path, {"sheets": sheets})
    if errors:
        _patch_error_values(path, sheets, errors)


def _patch_error_values(path: Path, sheets: dict[str, Any], errors: dict[tuple[str, str], str]) -> None:
    """Rewrite placeholder cells as typed error constants (``t="e"``)."""
    order = list(sheets)
    with zipfile.ZipFile(path) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    for (sheet, address), error in errors.items():
        part = f"xl/worksheets/sheet{order.index(sheet) + 1}.xml"
        root = ET.fromstring(parts[part])
        for cell in root.iter(oracle._q("c")):
            if cell.get("r") == address:
                cell.set("t", "e")
                for child in list(cell):
                    cell.remove(child)
                ET.SubElement(cell, oracle._q("v")).text = error
        parts[part] = oracle._xml(root)
    path.unlink()
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, contents in parts.items():
            archive.writestr(name, contents)


def _setup_formulas(case: dict[str, Any]) -> list[tuple[str, str]]:
    return sorted(((address, value) for address, value in (case.get("setup_cells") or {}).items()
                   if isinstance(value, str) and value.startswith("=")), key=lambda item: _split(item[0]))


def build_compare_applescript(cases: list[dict[str, Any]], mode: str, *, timeout_seconds: int = 300) -> str:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    q = oracle._as_string
    lines: list[str] = []
    for name, case in zip(sheet_names(cases), cases):
        sheet = f"worksheet {q(name)} of targetBook"
        for address, formula in _setup_formulas(case):
            lines.append(f"set formula of range {q(address)} of {sheet} to {q(formula)}")
        if case.get("check_range") and mode == "legacy":
            lines.append(f"set formula array of range {q(case['check_range'])} of {sheet} to {q(case['formula'])}")
            anchor = range_cells(case["check_range"])[0]
        else:
            anchor = range_cells(case["check_range"])[0] if case.get("check_range") else SCALAR_ANCHOR
            if mode == "dynamic":
                # No formula2 property in the dictionary: replace through Formula2 instead.
                # Range.Replace on one cell searches the whole sheet, so the
                # placeholder must be a token no input or case can contain.
                lines.append(f"set formula of range {q(anchor)} of {sheet} to {q('=0.' + PLACEHOLDER)}")
                lines.append(f"replace (range {q(anchor)} of {sheet}) what {q('0.' + PLACEHOLDER)} replacement {q(case['formula'][1:])} "
                             "look at part formula version using formula2")
            else:
                lines.append(f"set formula of range {q(anchor)} of {sheet} to {q(case['formula'])}")
        lines.append(f"set entered to entered & {q(name)} & (character id 9) & (formula of range {q(anchor)} of {sheet}) & linefeed")
    calculate = []
    # Two scoped passes cover the setup formulas each case depends on; nothing
    # outside the owned workbook is recalculated.
    for _ in range(2):
        for name in sheet_names(cases):
            calculate.append(f"calculate (used range of worksheet {q(name)} of targetBook)")
    body = oracle._alert_guard_open() + '''
            set modeBefore to calculation as text
            log ("excel_version=" & (version as text))
            if exists workbook workbookName then error "Synthetic workbook name is already open"
            log "stage:open"
            open workbookFile
            log "stage:identity"
            if not (exists workbook workbookName) then error "Synthetic workbook did not open"
            set targetBook to workbook workbookName
            set openedPath to my canonicalPath(full name of targetBook)
            if openedPath is not workbookPath then error "Synthetic workbook path mismatch"
            log "stage:enter"
            set entered to ""
            ''' + "\n            ".join(lines) + '''
            log "stage:calculate"
            ''' + "\n            ".join(calculate) + '''
            set metadata to "excel_version=" & (version as text) & linefeed
            set metadata to metadata & "calculation_version=" & (calculation version as text) & linefeed
            set metadata to metadata & "calculation_mode_before=" & modeBefore & linefeed
            set metadata to metadata & "calculation_mode_during=" & (calculation as text) & linefeed
            set metadata to metadata & "date_1904=" & (date 1904 of targetBook as text) & linefeed
            set metadata to metadata & "precision_as_displayed=" & (precision as displayed of targetBook as text) & linefeed
            ''' + oracle._owned_workbook_save() + '''
            log "stage:close"
            close targetBook saving no
            ''' + oracle._alert_guard_close() + '''
            return metadata & "owned_workbook_closed=true" & linefeed & "ENTERED" & linefeed & entered'''
    return oracle._excel_automation_script(timeout_seconds=timeout_seconds, body=body)


def parse_script_output(output: str) -> tuple[dict[str, str], dict[str, str]]:
    head, _, entered = output.partition("ENTERED\n")
    metadata = dict(line.split("=", 1) for line in head.strip().splitlines() if "=" in line)
    for required in ("excel_version", "calculation_version", "date_1904", "precision_as_displayed", "owned_workbook_closed"):
        if not metadata.get(required):
            raise ValueError(f"Excel metadata is missing {required}")
    if metadata["owned_workbook_closed"] != "true":
        raise ValueError("Excel did not confirm closing the owned workbook")
    formulas = {}
    for line in entered.splitlines():
        if "\t" in line:
            sheet, formula = line.split("\t", 1)
            formulas[sheet] = formula
    return metadata, formulas


def read_saved_results(path: Path, cases: list[dict[str, Any]], mode: str) -> dict[str, dict[str, Any]]:
    """Excel's saved caches per case: the anchor, plus the spill or array range it reports."""
    with zipfile.ZipFile(path) as archive:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {rel.get("Id"): rel.get("Target") for rel in rels}
        shared: list[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            shared = ["".join(node.text or "" for node in item.iter(oracle._q("t"))) for item in strings]
        by_sheet: dict[str, dict[str, ET.Element]] = {}
        for sheet in workbook.find(oracle._q("sheets")):
            target = targets[sheet.get(f"{{{oracle.REL}}}id")]
            part = target.lstrip("/") if target.startswith("/") else "xl/" + target
            root = ET.fromstring(archive.read(part))
            by_sheet[sheet.get("name")] = {cell.get("r"): cell for cell in root.iter(oracle._q("c"))}
        rich = oracle.rich_errors(archive)
    results = {}
    for name, case in zip(sheet_names(cases), cases):
        cells = by_sheet.get(name, {})
        anchor = range_cells(case["check_range"])[0] if case.get("check_range") else SCALAR_ANCHOR
        cell = cells.get(anchor)
        formula_node = None if cell is None else cell.find(oracle._q("f"))
        reference = None
        if formula_node is not None and formula_node.get("t") == "array":
            reference = formula_node.get("ref")
        top, left = _split(anchor)
        rows = columns = 1
        if reference:
            _, rows, columns = range_cells(reference)
        grid = []
        for r in range(rows):
            row = []
            for c in range(columns):
                address = oracle._column_name(left + c) + str(top + r)
                row.append(oracle.normalize_cell(cells.get(address), shared, rich))
            grid.append(row)
        changed_inputs = []
        for address, value in (case.get("setup_cells") or {}).items():
            if isinstance(value, str) and value.startswith("="):
                continue
            saved = oracle.normalize_cell(cells.get(address), shared, rich)
            if not scalar_equal(saved, _authored(value)):
                changed_inputs.append(address)
        results[case["id"]] = {
            "inputs_unchanged": not changed_inputs,
            **({"changed_inputs": sorted(changed_inputs, key=_split)} if changed_inputs else {}),
            "saved_formula": None if formula_node is None else "=" + (formula_node.text or ""),
            "array_ref": reference,
            "dynamic_array": cell is not None and cell.get("cm") is not None,
            "cells": grid,
        }
    return results


# --------------------------------------------------------------------------
# Comparison
# --------------------------------------------------------------------------

def compare_case(case: dict[str, Any], excel: dict[str, Any] | None, forge: dict[str, dict[str, Any]], mode: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for engine, result in forge.items():
        if result["status"] != "value":
            out[engine] = f"forge_{result['status']}"
            continue
        if excel is None:
            out[engine] = "excel_not_observed"
            continue
        forge_cells = result["cells"]
        excel_cells = excel["cells"]
        if mode == "legacy" and not case.get("check_range"):
            # One cell, implicit intersection: Forge's top-left against Excel's single value.
            forge_cells = [[forge_cells[0][0]]]
        if case.get("check_range") and mode == "legacy":
            _, rows, columns = range_cells(case["check_range"])
            forge_cells = _fit(forge_cells, rows, columns)
        out[engine] = "agree" if grids_equal(forge_cells, excel_cells) else "disagree"
    return out


def _fit(grid: list[list[dict[str, Any]]], rows: int, columns: int) -> list[list[dict[str, Any]]]:
    """Legacy array entry over rows x columns: broadcast a single row/column, pad with #N/A."""
    height, width = len(grid), len(grid[0])
    out = []
    for r in range(rows):
        row = []
        for c in range(columns):
            rr = r if height > 1 else 0
            cc = c if width > 1 else 0
            row.append(grid[rr][cc] if rr < height and cc < width else {"type": "error", "value": "#N/A"})
        out.append(row)
    return out


def _as_saved(grid: list[list[dict[str, Any]]]) -> list[list[dict[str, Any]]]:
    """The grid as cell values alone show it: rich errors as their #VALUE! placeholder.

    The Excel for the web results were read from a downloaded workbook's cell values, so
    a web #VALUE! may stand for #CALC! or #SPILL!; the two are compared in that form.
    """
    rich = set(oracle.RICH_ERROR_TYPES.values())
    return [[{**cell, "value": "#VALUE!"} if cell["type"] == "error" and (cell["value"] in rich or cell["value"].startswith("rich "))
             else cell for cell in row] for row in grid]


def _formula_key(formula: str | None) -> str | None:
    if formula is None:
        return None
    text = re.sub(r"_xlfn\.|_xlws\.|_xlpm\.", "", formula, flags=re.IGNORECASE)
    return re.sub(r"\s+", "", text).upper()


def run_compare(cases: list[dict[str, Any]], output_root: Path, *, mode: str, run_excel: bool = False,
                timeout: float = 300) -> tuple[Path, dict[str, Any]]:
    validate_cases(cases)
    output_root.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=f"workbook-forge-compare-{mode}-", dir=output_root)).resolve()
    path = directory / (directory.name + ".xlsx")
    write_case_workbook(path, cases)
    script = directory / "compare.applescript"
    script.write_text(build_compare_applescript(cases, mode, timeout_seconds=max(1, int(timeout))), encoding="utf-8")
    engines = forge_engines()
    receipt: dict[str, Any] = {
        "schema_version": 1, "harness": HARNESS, "mode": mode, "status": "prepared",
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "os": {"system": platform.system(), "macos_version": platform.mac_ver()[0] or None, "machine": platform.machine()},
        "forge": {**forge_provenance(), "engines": sorted(engines)},
        "case_count": len(cases),
        "cases_sha256": hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest(),
        "workbook": path.name, "generated_workbook_sha256": oracle._hash(path),
        "safety": {"synthetic_only": True, "formulas_entered_by_excel": True, "calculation_scope": "owned worksheet used ranges",
                   "global_settings_written": mode == "dynamic", "user_workbooks_opened_or_closed": False,
                   **({"find_replace_options_left_set": "Range.Replace keeps look at part and formula version formula2 "
                       "as Excel's next Find and Replace defaults; no cell or workbook outside the run is changed"}
                      if mode == "dynamic" else {})},
    }
    excel_results: dict[str, dict[str, Any]] = {}
    if run_excel:
        if platform.system() != "Darwin":
            receipt.update(status="blocked", reason="Excel automation requires macOS and Microsoft Excel Desktop.")
        else:
            try:
                completed = subprocess.run(["/usr/bin/osascript", str(script), str(path), path.name],
                                           capture_output=True, text=True, timeout=timeout, check=False)
                finished = datetime.now(timezone.utc)
                if completed.returncode:
                    error = completed.stderr
                    stages = re.findall(r"stage:(\w+)", error)
                    denied = "-1743" in error or "not authorized" in error.lower()
                    timed_out = "-1712" in error
                    code = re.search(r"\((-?\d+)\)\s*$", error)
                    receipt.update(
                        status="blocked" if denied or timed_out else "failed",
                        reason="Excel automation access denied" if denied else "Excel Apple event timed out" if timed_out else "Excel automation command failed",
                        last_stage=stages[-1] if stages else "before_open", automation_error_code=code.group(1) if code else None,
                        owned_workbook_may_remain_open=True,
                    )
                else:
                    metadata, entered = parse_script_output(completed.stdout)
                    if metadata["date_1904"] != "false" or metadata["precision_as_displayed"] != "false":
                        raise ValueError("Excel settings differ from the observation profile")
                    receipt["excel"] = {**metadata, "app_bundle_version": _bundle_version()}
                    receipt["saved_workbook_sha256"] = oracle._hash(path)
                    receipt["excel_finished_at_utc"] = finished.isoformat()
                    excel_results = read_saved_results(path, cases, mode)
                    for name, case in zip(sheet_names(cases), cases):
                        excel_results[case["id"]]["entered_formula"] = entered.get(name)
                    receipt["status"] = "observed"
            except subprocess.TimeoutExpired:
                receipt.update(status="blocked", reason="Excel automation timed out; no cleanup commands were sent", owned_workbook_may_remain_open=True)
            except (OSError, ValueError, zipfile.BadZipFile, ET.ParseError) as exc:
                receipt.update(status="failed", reason=f"{type(exc).__name__} while collecting Excel results")
    results = []
    for case in cases:
        forge = {engine: forge_result(module, case) for engine, module in engines.items()}
        excel = excel_results.get(case["id"])
        if excel is not None:
            # A formula Excel refused to parse leaves the placeholder (or nothing) behind. Excel may
            # rewrite accepted text (=.5 becomes =0.5), so the text itself is not compared.
            entered = excel.get("entered_formula") or ""
            accepted = entered.startswith("=") and PLACEHOLDER not in entered and len(entered) > 1
            excel["formula_text_matches"] = _formula_key(entered) == _formula_key(case["formula"])
            excel["formula_accepted"] = accepted
            if not excel["inputs_unchanged"]:
                receipt.setdefault("cases_with_changed_inputs", []).append(case["id"])
                excel_for_compare = None
            elif not accepted:
                excel_for_compare = None
            else:
                excel_for_compare = excel
        else:
            excel_for_compare = None
        verdict = compare_case(case, excel_for_compare, forge, mode)
        if excel is not None and not excel["inputs_unchanged"]:
            verdict = {engine: "excel_inputs_changed" for engine in verdict}
        elif excel is not None and not excel["formula_accepted"]:
            # Excel left the entry placeholder (or nothing): it refused the formula.
            verdict = {engine: "both_reject" if forge[engine]["status"] in {"diagnostic", "rejected"} else "excel_rejected_formula"
                       for engine in verdict}
        entry: dict[str, Any] = {"id": case["id"], "formula": case["formula"], "setup_cells": case.get("setup_cells") or {},
                                 **({"check_range": case["check_range"]} if case.get("check_range") else {}),
                                 "source": case.get("source"), "excel": excel, "forge": forge, "verdict": verdict}
        if "excel_web" in case and excel is not None and excel.get("formula_accepted"):
            web = case["excel_web"]
            entry["excel_web"] = web
            desk = _as_saved(excel["cells"])
            if mode == "legacy" or case.get("check_range"):
                entry["desktop_matches_web"] = web is not None and grids_equal(desk, web)
            else:
                # Without a check range Excel web recorded only the anchor, so only that can be compared.
                entry["desktop_matches_web"] = web is not None and grids_equal([[desk[0][0]]], [[web[0][0]]])
                entry["desktop_matches_web_scope"] = "anchor cell"
        results.append(entry)
    if receipt.get("cases_with_changed_inputs"):
        receipt["status"] = "failed"
        receipt["reason"] = "Excel's saved inputs differ from the case inputs; results are not evidence"
    receipt["results"] = results
    receipt["summary"] = summarize(results)
    receipt_path = directory / "receipt.json"
    receipt_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    return receipt_path, receipt


def _bundle_version() -> str | None:
    plist = Path("/Applications/Microsoft Excel.app/Contents/Info.plist")
    if not plist.is_file():
        return None
    try:
        import plistlib
        info = plistlib.loads(plist.read_bytes())
        return f"{info.get('CFBundleShortVersionString')} ({info.get('CFBundleVersion')})"
    except Exception:  # noqa: BLE001
        return None


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for engine in sorted({engine for item in results for engine in item["verdict"]}):
        counts: dict[str, int] = {}
        for item in results:
            verdict = item["verdict"].get(engine)
            counts[verdict] = counts.get(verdict, 0) + 1
        summary[engine] = dict(sorted(counts.items()))
    web = [item["desktop_matches_web"] for item in results if "desktop_matches_web" in item]
    if web:
        summary["desktop_vs_web"] = {"same": sum(web), "different": len(web) - sum(web)}
    return summary


def conflicts(receipt: dict[str, Any]) -> list[dict[str, Any]]:
    """Cases where Excel observed a value and at least one Forge engine disagrees."""
    out = []
    for item in receipt["results"]:
        if "disagree" not in item["verdict"].values():
            continue
        forge_values = {engine: describe(result.get("cells")) for engine, result in item["forge"].items()}
        out.append({
            "id": item["id"], "mode": receipt["mode"], "formula": item["formula"],
            "setup_cells": item["setup_cells"], **({"check_range": item["check_range"]} if "check_range" in item else {}),
            "excel": describe(item["excel"]["cells"]), "excel_saved_formula": item["excel"]["saved_formula"],
            "excel_dynamic_array": item["excel"]["dynamic_array"],
            "forge": forge_values, "verdict": item["verdict"],
            **({"excel_web": describe(item["excel_web"]), "desktop_matches_web": item["desktop_matches_web"]} if "excel_web" in item else {}),
            "source": item["source"],
        })
    return out


def summary_markdown(receipts: list[dict[str, Any]]) -> str:
    first = receipts[0]
    excel = first.get("excel", {})
    lines = [
        "# Excel Desktop vs Workbook Forge",
        "",
        f"- Excel: {excel.get('app_bundle_version') or excel.get('excel_version')} (calculation version {excel.get('calculation_version')})",
        f"- OS: macOS {first['os'].get('macos_version')} ({first['os'].get('machine')})",
        f"- Date (UTC): {first['recorded_at_utc'][:10]}",
        f"- Forge: {first['forge'].get('version')} at `{(first['forge'].get('commit') or '')[:12]}`, engines {', '.join(first['forge']['engines'])}",
        f"- Harness: `{HARNESS}` (`tools/excel_forge_compare.py`); formulas entered by Excel's parser, values read from Excel's saved caches.",
        "",
    ]
    for receipt in receipts:
        lines += [f"## Mode: {receipt['mode']} ({receipt['status']}, {receipt['case_count']} cases)", ""]
        keys = sorted({k for engine, s in receipt["summary"].items() if engine != "desktop_vs_web" for k in s})
        lines += ["| engine | " + " | ".join(keys) + " |", "|---|" + "---|" * len(keys)]
        for engine, counts in receipt["summary"].items():
            if engine == "desktop_vs_web":
                continue
            lines.append(f"| {engine} | " + " | ".join(str(counts.get(k, 0)) for k in keys) + " |")
        if "desktop_vs_web" in receipt["summary"]:
            dv = receipt["summary"]["desktop_vs_web"]
            lines += ["", f"Excel Desktop vs Excel for the web (evals oracle): {dv['same']} same, {dv['different']} different."]
        lines += ["", "| case | formula | Excel Desktop | Forge (python / rust) | Excel web |", "|---|---|---|---|---|"]
        for item in conflicts(receipt):
            forge = " / ".join(item["forge"].get(engine, "-") for engine in ("python", "rust"))
            formula = item["formula"].replace("|", "\\|")
            lines.append(f"| {item['id']} | `{formula}` | {item['excel']} | {forge} | {item.get('excel_web', '')} |")
        lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--evals", type=Path, help="workbook-forge-evals checkout; adds its non-passing scoreboard cases")
    parser.add_argument("--cases", type=Path, help="JSON list of extra cases")
    parser.add_argument("--no-builtin", action="store_true", help="leave out the built-in INDEX cases")
    parser.add_argument("--limit", type=int, help="run only the first N cases (start small)")
    parser.add_argument("--mode", choices=(*MODES, "both"), default="both")
    parser.add_argument("--output-dir", type=Path, default=Path(tempfile.gettempdir()))
    parser.add_argument("--run-excel", action="store_true", help="explicitly authorize Excel automation")
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--receipt-dir", type=Path, help="copy receipts and a summary here (no workbook, no paths)")
    parser.add_argument("--update-fixture", action="store_true",
                        help="merge conflicts from every mode run into fixtures/excel-observation-cases.json")
    args = parser.parse_args(argv)
    cases: list[dict[str, Any]] = [] if args.no_builtin else [dict(case) for case in BUILTIN_CASES]
    if args.evals:
        cases += cases_from_evals(args.evals)
    if args.cases:
        cases += json.loads(args.cases.read_text(encoding="utf-8"))
    if args.limit:
        cases = cases[: args.limit]
    validate_cases(cases)
    modes = MODES if args.mode == "both" else (args.mode,)
    receipts = []
    for mode in modes:
        path, receipt = run_compare(cases, args.output_dir, mode=mode, run_excel=args.run_excel, timeout=args.timeout)
        receipts.append(receipt)
        print(json.dumps({"mode": mode, "status": receipt["status"], "receipt": str(path), "summary": receipt["summary"]}))
    if args.receipt_dir:
        args.receipt_dir.mkdir(parents=True, exist_ok=True)
        for receipt in receipts:
            (args.receipt_dir / f"receipt-{receipt['mode']}.json").write_text(
                json.dumps(receipt, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        (args.receipt_dir / "summary.md").write_text(summary_markdown(receipts), encoding="utf-8")
    if args.update_fixture:
        observed = [r for r in receipts if r["status"] == "observed"]
        if not observed:
            parser.error("--update-fixture needs an observed run")
        update_fixture(oracle.DEFAULT_CASES, observed, args.receipt_dir)
    return 0 if all(r["status"] in {"prepared", "observed"} for r in receipts) else 2


def _mode_note(item: dict[str, Any]) -> str:
    """How one mode's observation reads in the fixture when it is not a disagreement."""
    verdicts = set(item["verdict"].values())
    excel = item.get("excel") or {}
    value = describe(excel["cells"]) if excel.get("cells") is not None else "not observed"
    if verdicts == {"agree"}:
        return f"{value} (agrees)"
    return f"{value} ({', '.join(sorted(verdicts))})"


def _fixture_receipt_path(receipt_dir: Path | None) -> str | None:
    """The receipt folder relative to the checkout, or nothing: a local path must not be committed."""
    if receipt_dir is None:
        return None
    resolved = (receipt_dir if receipt_dir.is_absolute() else Path.cwd() / receipt_dir).resolve()
    try:
        return resolved.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return None


def update_fixture(path: Path, receipts: list[dict[str, Any]], receipt_dir: Path | None) -> None:
    """Merge Excel-vs-Forge conflicts beside, not inside, the oracle's observation corpus.

    Entries are merged per case id and mode: a run updates only the modes and cases it observed,
    so a later single-mode or --limit run never drops conflicts it did not look at. A case whose
    every recorded mode no longer disagrees is removed.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    first = receipts[0]
    previous = data.get("excel_forge_conflicts") or {}
    merged: dict[str, dict[str, Any]] = {entry["id"]: entry for entry in previous.get("cases", [])}
    for entry in merged.values():
        # Older entries carry no conflict list: a mode without a parenthesized note was a conflict.
        entry.setdefault("conflict_in", sorted(mode for mode, text in entry.get("excel", {}).items()
                                               if not str(text).endswith(")")))
    date = first["recorded_at_utc"][:10]
    for receipt in receipts:
        for item in conflicts(receipt):
            entry = merged.setdefault(item["id"], {"id": item["id"], "excel": {}, "conflict_in": []})
            entry.update({
                "formula": item["formula"],
                **({"setup_cells": item["setup_cells"]} if item["setup_cells"] else {}),
                **({"check_range": item["check_range"]} if "check_range" in item else {}),
                "forge": item["forge"],
                **({"excel_web": item["excel_web"]} if "excel_web" in item else {}),
                "source": item["source"].get("kind") if isinstance(item["source"], dict) else item["source"],
                "observed_utc": date,
            })
            entry["excel"][item["mode"]] = item["excel"]
            entry["conflict_in"] = sorted(set(entry["conflict_in"]) | {item["mode"]})
    for receipt in receipts:
        mode = receipt["mode"]
        for item in receipt["results"]:
            entry = merged.get(item["id"])
            if entry is None or "disagree" in item["verdict"].values():
                continue
            entry["excel"][mode] = _mode_note(item)
            entry["conflict_in"] = [m for m in entry["conflict_in"] if m != mode]
    entries = [entry for entry in merged.values() if entry["conflict_in"]]
    receipts_path = _fixture_receipt_path(receipt_dir)
    data["excel_forge_conflicts"] = {
        "description": ("Cases where Microsoft Excel Desktop's saved result differs from a Workbook Forge engine. "
                        "Each value is Excel's observation, not an expectation: it does not say which side is right. "
                        "conflict_in names the modes that disagree; other modes carry their verdict in parentheses. "
                        "tools/excel_oracle.py does not run these; tools/excel_forge_compare.py produced them."),
        "observed_with": {
            "excel": first.get("excel", {}).get("app_bundle_version") or first.get("excel", {}).get("excel_version"),
            "calculation_version": first.get("excel", {}).get("calculation_version"),
            "os": f"macOS {first['os'].get('macos_version')}",
            "date_utc": date,
            "forge_commit": first["forge"].get("commit"),
            **({"receipts": receipts_path} if receipts_path else {}),
        },
        "cases": sorted(entries, key=lambda entry: entry["id"]),
    }
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

if __name__ == "__main__":
    sys.exit(main())
