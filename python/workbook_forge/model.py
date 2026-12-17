"""Canonical workbook model.

The serialized JSON Schema in ``schemas/workbook-model.v1.schema.json`` is the
source of truth. These types are a hydration of that document. ``schema_version``
is the wire shape. ``model_version`` is the semantic interpretation. See
``docs/specs/model-versioning.md``.
"""

from __future__ import annotations

import copy
import hashlib
import heapq
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from workbook_forge import (
    ArrayValue,
    DefinedName,
    DefinedNames,
    ErrorValue,
    _is_unsupported_formula_message,
    _is_worksheet_refusal,
    analyze_formula,
    defined_name_error_code,
    evaluate_result,
)
from workbook_forge.catalog import function_status, unknown_function_hint
from workbook_forge.suggest import suggestion_hint, unknown_name_hint
from workbook_forge.volatile import CalcContext

SCHEMA_VERSION = 1
MODEL_VERSION = 1
MAX_ROW = 1_048_576
MAX_COLUMN = 16_384
MAX_RANGE_CELLS = 100_000
# Excel's documented cell text limit, counted in UTF-16 code units
# (https://support.microsoft.com/en-us/excel/excel-specifications-and-limits).
# Spec 03 limit name: cell_text_utf16 (message token; not a schema field).
MAX_TEXT_LENGTH_UNITS = 32_767
CELL_TEXT_UTF16 = MAX_TEXT_LENGTH_UNITS

_A1 = re.compile(r"^\$?([A-Za-z]{1,3})\$?([1-9][0-9]*)$")
_CANONICAL_A1 = re.compile(r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")
_FINGERPRINT = re.compile(r"sha256:[0-9a-f]{64}\Z")
_DEPENDENCY = re.compile(r"^[^!]+![A-Z]{1,3}[1-9][0-9]{0,6}$")
_ERROR_CODES = frozenset(
    {"#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#SPILL!", "#CALC!"}
)
_DATA_TYPES = frozenset({"blank", "number", "text", "boolean", "error"})
_ORIGINS = frozenset({"authored", "imported", "calculated"})
_CLASSIFICATIONS = frozenset(
    {"unsupported", "parse_error", "cycle", "resource_limit", "invalid_reference"}
)
_DIAGNOSTIC_CODES = frozenset(
    {
        "unsupported_formula",
        "parse_error",
        "cycle",
        "resource_limit",
        "invalid_reference",
        "blocked_dependency",
    }
)
_WORKBOOK_FIELDS = frozenset(
    {
        "schema_version",
        "model_version",
        "source_path",
        "metadata",
        "provenance",
        "bindings",
        "diagnostics",
        "sheets",
    }
)
_SHEET_FIELDS = frozenset({"name", "dimensions", "cells"})
_CELL_FIELDS = frozenset(
    {"address", "value", "data_type", "number_format", "formula", "provenance"}
)
_FORMULA_FIELDS = frozenset({"expression", "dependencies", "result"})
_ERROR_FIELDS = frozenset({"error", "message"})
_PROVENANCE_FIELDS = frozenset({"origin", "source"})
_BINDING_FIELDS = frozenset({"inputs", "outputs"})
_CELL_ID_FIELDS = frozenset({"sheet", "address"})
_DIAGNOSTIC_FIELDS = frozenset(
    {"code", "classification", "message", "sheet", "address", "function"}
)


class ModelError(ValueError):
    """The canonical document is not a supported workbook model."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True, slots=True)
class Provenance:
    origin: str
    source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"origin": self.origin}
        source = _public_source(self.source)
        if source is not None:
            data["source"] = source
        return data


@dataclass(frozen=True, slots=True)
class CellId:
    sheet: str
    address: str

    def key(self) -> str:
        return f"{self.sheet}!{self.address}"

    def to_dict(self) -> dict[str, str]:
        return {"sheet": self.sheet, "address": self.address}


@dataclass(frozen=True, slots=True)
class Bindings:
    inputs: dict[str, CellId]
    outputs: dict[str, CellId]

    def to_dict(self) -> dict[str, Any]:
        return {
            "inputs": {name: target.to_dict() for name, target in self.inputs.items()},
            "outputs": {name: target.to_dict() for name, target in self.outputs.items()},
        }


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: str
    classification: str
    message: str
    sheet: str | None = None
    address: str | None = None
    function: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "code": self.code,
            "classification": self.classification,
            "message": self.message,
        }
        if self.sheet is not None:
            data["sheet"] = self.sheet
        if self.address is not None:
            data["address"] = self.address
        if self.function is not None:
            data["function"] = self.function
        return data


@dataclass(frozen=True, slots=True)
class Formula:
    expression: str
    dependencies: tuple[str, ...] = ()
    result: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "expression": self.expression,
            "dependencies": list(self.dependencies),
            "result": _copy_json(self.result),
        }


@dataclass(frozen=True, slots=True)
class Cell:
    address: str
    value: Any
    data_type: str
    number_format: str | None = None
    formula: Formula | None = None
    provenance: Provenance | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "address": self.address,
            "value": _copy_json(self.value),
            "data_type": self.data_type,
        }
        if self.number_format is not None:
            data["number_format"] = self.number_format
        if self.formula is not None:
            data["formula"] = self.formula.to_dict()
        if self.provenance is not None:
            data["provenance"] = self.provenance.to_dict()
        return data


@dataclass(frozen=True, slots=True)
class Sheet:
    name: str
    cells: dict[str, Cell]
    dimensions: tuple[int, int, int, int] | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "cells": {address: cell.to_dict() for address, cell in self.cells.items()},
        }
        if self.dimensions is not None:
            data["dimensions"] = list(self.dimensions)
        return data


@dataclass(frozen=True, slots=True)
class Workbook:
    schema_version: int
    model_version: int
    metadata: dict[str, Any]
    sheets: tuple[Sheet, ...]
    source_path: str | None = None
    provenance: Provenance | None = None
    bindings: Bindings | None = None
    diagnostics: tuple[Diagnostic, ...] = field(default_factory=tuple)

    def sheet(self, name: str) -> Sheet | None:
        for item in self.sheets:
            if item.name == name:
                return item
        return None

    def require_supported_versions(self) -> None:
        """Refuse to write a workbook whose versions this tree does not read.

        The same rule as hydration: version 1 only. A writer that emitted
        another version would produce a document no reader accepts.
        """
        _version(self.schema_version, "schema_version", "unsupported_schema_version")
        _version(self.model_version, "model_version", "unsupported_model_version")

    def to_dict(self) -> dict[str, Any]:
        self.require_supported_versions()
        data: dict[str, Any] = {
            "schema_version": self.schema_version,
            "model_version": self.model_version,
            "metadata": _copy_json(self.metadata),
            "sheets": [sheet.to_dict() for sheet in self.sheets],
        }
        if self.provenance is not None:
            data["provenance"] = self.provenance.to_dict()
        if self.bindings is not None:
            data["bindings"] = self.bindings.to_dict()
        if self.diagnostics:
            data["diagnostics"] = [item.to_dict() for item in self.diagnostics]
        return data

    def to_json(self) -> str:
        """Serialize with stable key order. Numbers follow JSON number rules."""
        return json.dumps(
            self.to_dict(),
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )


# A workbook document is a shallow tree. This cap stops a nested payload from
# depending on whichever recursion limit the JSON reader happens to use.
JSON_NESTING_LIMIT = 128


def reject_json_nesting(text: str) -> None:
    """Refuse a JSON text whose containers are nested past the reader limit."""
    depth = 0
    in_string = False
    escape = False
    for char in text:
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > JSON_NESTING_LIMIT:
                raise ModelError("resource_limit", "document nesting exceeds the reader limit")
        elif char in "]}":
            if depth:
                depth -= 1


def content_fingerprint(data: bytes | bytearray) -> str:
    """Identity of exact input bytes. Not a filesystem path."""
    if not isinstance(data, (bytes, bytearray)):
        raise ModelError("invalid_model", "fingerprint input must be bytes")
    return "sha256:" + hashlib.sha256(bytes(data)).hexdigest()


def require_fingerprint(value: str) -> str:
    if not isinstance(value, str) or _FINGERPRINT.fullmatch(value) is None:
        raise ModelError("invalid_model", "source_fingerprint must be sha256 and 64 hex digits")
    return value


def is_filesystem_path(value: str) -> bool:
    """A machine path, rather than a label or an OOXML package part."""
    if not value:
        return False
    if "\\" in value or value.startswith(("~", "/")):
        return True
    if len(value) >= 2 and value[0].isalpha() and value[1] == ":":
        return True
    if "/" not in value:
        return False
    return not (
        value.startswith("xl/")
        or value.startswith("_rels/")
        or value.startswith("[Content_Types].xml")
    )


def _public_source(source: str | None) -> str | None:
    if source is None or is_filesystem_path(source):
        return None
    return source


def _reject_duplicate_keys(pairs: list[tuple[Any, Any]]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for key, value in pairs:
        if not isinstance(key, str):
            raise ModelError("invalid_model", "JSON object keys must be strings")
        if key in data:
            raise ModelError("duplicate_key", key)
        data[key] = value
    return data


def hydrate(document: bytes | str) -> Workbook:
    """Hydrate native types from canonical JSON bytes. Does not calculate."""
    if isinstance(document, str):
        raw = document.encode("utf-8")
    elif isinstance(document, bytes):
        raw = document
    else:
        raise ModelError("invalid_model", "document must be JSON bytes or text")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ModelError("invalid_model", "document is not valid UTF-8") from exc
    reject_json_nesting(text)
    try:
        parsed = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except RecursionError as exc:
        raise ModelError("resource_limit", "document nesting exceeds the reader limit") from exc
    except json.JSONDecodeError as exc:
        raise ModelError("invalid_model", "document is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ModelError("invalid_model", "document must be an object")
    return _workbook(parsed)


def calculate(workbook: Workbook, *, context: CalcContext | None = None) -> Workbook:
    """Calculate formula results on a hydrated workbook.

    Bindings already name canonical cells. This does not build a second
    calculation document. Unsupported formulas are classified, not guessed.
    ``context`` pins the clock and seed every NOW, TODAY and RAND-family call
    in the pass reads; without one the pass captures its own (UTC).
    """
    _require_bindings(workbook)
    names = workbook_defined_names(workbook)
    if context is None:
        context = CalcContext.capture(0)
    cells = {
        f"{sheet.name}!{address}": cell
        for sheet in workbook.sheets
        for address, cell in sheet.cells.items()
    }
    sheet_of = {
        f"{sheet.name}!{address}": sheet.name
        for sheet in workbook.sheets
        for address in sheet.cells
    }
    analyzed: dict[str, tuple[tuple[str, ...], Diagnostic | None]] = {}
    for sheet in workbook.sheets:
        for address in sorted(sheet.cells):
            cell = sheet.cells[address]
            if cell.formula is None:
                continue
            key = f"{sheet.name}!{address}"
            analyzed[key] = _analyze(workbook, sheet.name, address, cell.formula.expression, names)

    formula_keys = set(analyzed)
    pending = {
        key: {item for item in deps if item in formula_keys}
        for key, (deps, _diagnostic) in analyzed.items()
    }
    # Kahn's algorithm, always taking the smallest ready key, so the order is
    # the same as re-sorting the ready list after every step. The reverse
    # index keeps it linear in the number of dependency edges.
    dependents: dict[str, list[str]] = {}
    for key, deps in pending.items():
        for dep in deps:
            dependents.setdefault(dep, []).append(key)
    ready = [key for key, deps in pending.items() if not deps]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        current = heapq.heappop(ready)
        order.append(current)
        for key in dependents.get(current, ()):
            pending[key].discard(current)
            if not pending[key]:
                heapq.heappush(ready, key)
    diagnostics = {
        key: diagnostic
        for key, (_deps, diagnostic) in analyzed.items()
        if diagnostic is not None
    }
    for key in sorted(set(formula_keys) - set(order)):
        diagnostics.setdefault(
            key,
            Diagnostic(
                "cycle",
                "cycle",
                "circular formula reference",
                sheet_of[key],
                key.rsplit("!", 1)[1],
            ),
        )

    results: dict[str, Any] = {}
    for key in order:
        diagnostic = diagnostics.get(key)
        if diagnostic is not None:
            continue
        deps = analyzed[key][0]
        blocked = sorted(
            dep
            for dep in deps
            if dep in formula_keys and (dep in diagnostics or dep not in results)
        )
        if blocked:
            upstream = diagnostics.get(blocked[0])
            classification = upstream.classification if upstream is not None else "unsupported"
            sheet_name, address = key.rsplit("!", 1)
            diagnostics[key] = Diagnostic(
                "blocked_dependency",
                classification,
                f"dependency {blocked[0]} was not calculated",
                sheet_name,
                address,
            )
            continue
        expression = cells[key].formula.expression if cells[key].formula is not None else ""
        _sheet_name, _address = key.rsplit("!", 1)
        outcome = _evaluate(workbook, _sheet_name, _address, expression, results, cells, deps, context, names)
        if isinstance(outcome, Diagnostic):
            diagnostics[key] = outcome
        else:
            results[key] = outcome

    return _with_calculation(workbook, cells, analyzed, results, diagnostics)


def calculation_report(workbook: Workbook, source: bytes | None = None) -> dict[str, Any]:
    """Report fresh formula results. This is not a second workbook.

    ``Cell.value`` keeps the stored cache and its provenance. An output origin
    of ``calculated`` means ``Formula.result`` was produced by this engine.
    A null formula result is ``not_calculated``. Passing the original file
    bytes adds a content fingerprint and does not record a path.
    """
    workbook.require_supported_versions()
    _require_bindings(workbook)
    calculated_formulas = 0
    unresolved_formulas = 0
    for sheet in workbook.sheets:
        for cell in sheet.cells.values():
            if cell.formula is None:
                continue
            if cell.formula.result is None:
                unresolved_formulas += 1
            else:
                calculated_formulas += 1
    report: dict[str, Any] = {
        "report_version": 1,
        "stage": "calculate",
        "engine": "python",
        "behavior_profile": "workbook-forge",
        "schema_version": workbook.schema_version,
        "model_version": workbook.model_version,
        "inputs": _binding_report(workbook, "input"),
        "outputs": _binding_report(workbook, "output"),
        "diagnostics": [item.to_dict() for item in workbook.diagnostics],
        "calculated_formulas": calculated_formulas,
        "unresolved_formulas": unresolved_formulas,
    }
    if source is not None:
        report["source_fingerprint"] = content_fingerprint(source)
    return report


def _binding_report(workbook: Workbook, kind: str) -> list[dict[str, Any]]:
    if workbook.bindings is None:
        return []
    mapping = workbook.bindings.inputs if kind == "input" else workbook.bindings.outputs
    rows = []
    for name in sorted(mapping):
        target = mapping[name]
        sheet = workbook.sheet(target.sheet)
        cell = None if sheet is None else sheet.cells.get(target.address)
        if cell is None:
            raise ModelError("invalid_model", f"{kind} binding '{name}' does not identify a cell")
        row = {"name": name, "sheet": target.sheet, "address": target.address}
        if kind == "input":
            row["origin"] = cell.provenance.origin if cell.provenance is not None else None
            row["value"] = _copy_json(cell.value)
        elif cell.formula is not None and cell.formula.result is None:
            row["origin"] = "not_calculated"
            row["result"] = None
        elif cell.formula is not None:
            row["origin"] = "calculated"
            row["result"] = _copy_json(cell.formula.result)
        else:
            row["origin"] = cell.provenance.origin if cell.provenance is not None else None
            row["result"] = _copy_json(cell.value)
        rows.append(row)
    return rows


def with_input(workbook: Workbook, name: str, value: Any) -> Workbook:
    """Replace one declared input and clear calculated formula state.

    ``Formula.result``, dependencies, and diagnostics belong to the previous
    inputs. ``calculate`` fills them again. Cell caches on formula cells are
    left in place; they are not calculation results.
    """
    if workbook.bindings is None or name not in workbook.bindings.inputs:
        declared = () if workbook.bindings is None else workbook.bindings.inputs
        raise ModelError(
            "invalid_model",
            f"input binding '{name}' does not exist" + unknown_name_hint(name, declared, "inputs"),
        )
    target = workbook.bindings.inputs[name]
    sheet = workbook.sheet(target.sheet)
    cell = None if sheet is None else sheet.cells.get(target.address)
    if cell is None:
        raise ModelError("invalid_model", f"input binding '{name}' does not identify a cell")
    if cell.formula is not None:
        raise ModelError("invalid_model", f"input binding '{name}' points at a formula cell")
    coerced = _coerce_input(cell.data_type, value, name)
    sheets: list[Sheet] = []
    for item in workbook.sheets:
        cells: dict[str, Cell] = {}
        for address, current in item.cells.items():
            formula = current.formula
            if formula is not None:
                formula = Formula(formula.expression, (), None)
            if item.name == target.sheet and address == target.address:
                current = Cell(
                    current.address,
                    coerced,
                    current.data_type,
                    current.number_format,
                    None,
                    current.provenance,
                )
            elif formula is not None:
                current = Cell(
                    current.address,
                    current.value,
                    current.data_type,
                    current.number_format,
                    formula,
                    current.provenance,
                )
            cells[address] = current
        sheets.append(Sheet(item.name, cells, item.dimensions))
    return Workbook(
        workbook.schema_version,
        workbook.model_version,
        copy.deepcopy(workbook.metadata),
        tuple(sheets),
        workbook.source_path,
        workbook.provenance,
        workbook.bindings,
        (),
    )


def _coerce_input(data_type: str, value: Any, name: str) -> Any:
    label = f"input binding '{name}'"
    if data_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ModelError("invalid_model", f"{label} requires a number")
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ModelError("invalid_model", f"{label} requires a finite number")
            if value.is_integer() and abs(value) <= 2**53:
                return int(value)
            return value
        if abs(value) > 2**53:
            raise ModelError("invalid_model", f"{label} exceeds the exact integer range")
        return value
    if data_type == "text":
        if not isinstance(value, str):
            raise ModelError("invalid_model", f"{label} requires text")
        return value
    if data_type == "boolean":
        if not isinstance(value, bool):
            raise ModelError("invalid_model", f"{label} requires a boolean")
        return value
    if data_type == "blank":
        if value is not None:
            raise ModelError("invalid_model", f"{label} is blank and cannot take a value")
        return None
    if data_type == "error":
        if (
            not isinstance(value, dict)
            or set(value) - _ERROR_FIELDS
            or "error" not in value
            or value["error"] not in _ERROR_CODES
            or not isinstance(value.get("message"), (str, type(None)))
        ):
            raise ModelError("invalid_model", f"{label} requires a canonical error value")
        return {"error": value["error"], "message": value.get("message")}
    raise ModelError("invalid_model", f"{label} has an unsupported data type")


def _with_calculation(
    workbook: Workbook,
    cells: dict[str, Cell],
    analyzed: dict[str, tuple[tuple[str, ...], Diagnostic | None]],
    results: dict[str, Any],
    diagnostics: dict[str, Diagnostic],
) -> Workbook:
    sheets: list[Sheet] = []
    for sheet in workbook.sheets:
        updated: dict[str, Cell] = {}
        for address, cell in sheet.cells.items():
            key = f"{sheet.name}!{address}"
            formula = cell.formula
            if formula is not None and key in analyzed:
                deps, _diagnostic = analyzed[key]
                formula = Formula(
                    formula.expression,
                    deps,
                    results.get(key) if key in results else None,
                )
            updated[address] = Cell(
                cell.address,
                _copy_json(cell.value),
                cell.data_type,
                cell.number_format,
                formula,
                cell.provenance,
            )
        sheets.append(Sheet(sheet.name, updated, sheet.dimensions))
    ordered = tuple(
        diagnostics[key]
        for key in sorted(diagnostics, key=lambda item: _diagnostic_sort(diagnostics[item]))
    )
    return Workbook(
        workbook.schema_version,
        workbook.model_version,
        copy.deepcopy(workbook.metadata),
        tuple(sheets),
        workbook.source_path,
        workbook.provenance,
        workbook.bindings,
        ordered,
    )


def _diagnostic_sort(diagnostic: Diagnostic) -> tuple[str, str, str, str, str]:
    return (
        diagnostic.sheet or "",
        diagnostic.address or "",
        diagnostic.code,
        diagnostic.function or "",
        diagnostic.message,
    )


def _require_bindings(workbook: Workbook) -> None:
    if workbook.bindings is None:
        return
    for kind, mapping in (
        ("input", workbook.bindings.inputs),
        ("output", workbook.bindings.outputs),
    ):
        for name in sorted(mapping):
            target = mapping[name]
            sheet = workbook.sheet(target.sheet)
            cell = None if sheet is None else sheet.cells.get(target.address)
            if cell is None:
                raise ModelError(
                    "invalid_model",
                    f"{kind} binding '{name}' does not identify a cell",
                )
            if kind == "input" and cell.formula is not None:
                raise ModelError(
                    "invalid_model",
                    f"input binding '{name}' points at a formula cell",
                )


def workbook_defined_names(workbook: Workbook) -> DefinedNames | None:
    """``metadata["defined_names"]``, which canonical intake fills from
    ``xl/workbook.xml`` (docs/defined-names.md). Absent means no name table:
    a name is then refused as unsupported, as before names were read.
    Shared with Rust (``defined_names`` in ``rust/src/model.rs``)."""
    items = workbook.metadata.get("defined_names")
    if items is None:
        return None
    invalid = ModelError(
        "invalid_model",
        "metadata.defined_names must list objects with name, sheet, formula and hidden",
    )
    if not isinstance(items, list):
        raise invalid
    entries = []
    for item in items:
        if not isinstance(item, dict):
            raise invalid
        name, formula = item.get("name"), item.get("formula")
        sheet, hidden = item.get("sheet"), item.get("hidden", False)
        if (
            not isinstance(name, str)
            or not isinstance(formula, str)
            or (sheet is not None and not isinstance(sheet, str))
            or type(hidden) is not bool
        ):
            raise invalid
        entries.append(DefinedName(name, sheet, formula, hidden))
    return DefinedNames(entries)


def _analyze(
    workbook: Workbook,
    sheet_name: str,
    address: str,
    expression: str,
    names: DefinedNames | None = None,
) -> tuple[tuple[str, ...], Diagnostic | None]:
    try:
        analysis = analyze_formula(expression, names=names, sheet_name=sheet_name)
    except (TypeError, ValueError, RecursionError) as exc:
        message = str(exc)
        named = defined_name_error_code(message)
        if named is not None:
            # A defined-name refusal keeps its message; a cycle among names is
            # a cycle (shared with Rust's `model::analyze`).
            code, classification = {
                "name_cycle": ("cycle", "cycle"),
                "resource_limit": ("resource_limit", "resource_limit"),
                "parse_error": ("parse_error", "parse_error"),
            }.get(named, ("unsupported_formula", "unsupported"))
            return (), _cell_diagnostic(code, classification, message, sheet_name, address)
        if _is_unsupported_formula_message(message):
            return (), _cell_diagnostic(
                "unsupported_formula", "unsupported", message, sheet_name, address
            )
        return (), _cell_diagnostic(
            "parse_error", "parse_error", "formula could not be parsed", sheet_name, address
        )
    dependencies: set[str] = set()
    unknown_sheets: list[str] = []
    oversized = False
    for reference in analysis.references:
        try:
            start_row, start_col = _parts(reference.start)
            end_row, end_col = _parts(reference.end or reference.start)
            # The formula parser accepts up to three column letters and any
            # row digits, so it lets through cells past XFD1048576, which
            # do not exist.
            if max(start_row, end_row) > MAX_ROW or max(start_col, end_col) > MAX_COLUMN:
                raise ValueError(reference.start)
        except ValueError:
            return (), _cell_diagnostic(
                "invalid_reference",
                "invalid_reference",
                f"invalid reference in {expression}",
                sheet_name,
                address,
            )
        rows = sorted((start_row, end_row))
        cols = sorted((start_col, end_col))
        count = (rows[1] - rows[0] + 1) * (cols[1] - cols[0] + 1)
        if count > MAX_RANGE_CELLS:
            oversized = True
            continue
        resolved = _resolve_sheet(workbook, reference.sheet, sheet_name)
        if resolved is None:
            unknown_sheets.append(reference.sheet or sheet_name)
            continue
        for row in range(rows[0], rows[1] + 1):
            for col in range(cols[0], cols[1] + 1):
                dependencies.add(f"{resolved}!{_encode(row, col)}")
    if oversized:
        return (), _cell_diagnostic(
            "resource_limit",
            "resource_limit",
            "reference range exceeds 100000 cells",
            sheet_name,
            address,
        )
    if unknown_sheets:
        unknown = min(unknown_sheets)
        return (), _cell_diagnostic(
            "invalid_reference",
            "invalid_reference",
            f"unknown worksheet {unknown}" + suggestion_hint(unknown, [sheet.name for sheet in workbook.sheets]),
            sheet_name,
            address,
        )
    unsupported = sorted(name for name in set(analysis.functions) if not _supported(name))
    diagnostic = None
    if unsupported:
        diagnostic = _cell_diagnostic(
            "unsupported_formula",
            "unsupported",
            f"unsupported function {unsupported[0]}" + unknown_function_hint(unsupported[0]),
            sheet_name,
            address,
            unsupported[0],
        )
    return tuple(sorted(dependencies)), diagnostic


def _cell_diagnostic(
    code: str,
    classification: str,
    message: str,
    sheet_name: str,
    address: str,
    function: str | None = None,
) -> Diagnostic:
    return Diagnostic(code, classification, message, sheet_name, address, function)


def _evaluate(
    workbook: Workbook,
    sheet_name: str,
    address: str,
    expression: str,
    results: dict[str, Any],
    cells: dict[str, Cell],
    dependencies: tuple[str, ...],
    context: CalcContext,
    names: DefinedNames | None = None,
) -> Any:
    # The environment holds only the cells the formula references. Every
    # reference the evaluator can follow is static, so `_analyze` lists them
    # all; a cell outside the list would be read as blank either way only if
    # the workbook does not hold it. Building the whole workbook per formula
    # made calculation quadratic in the cell count.
    environment: dict[str, Any] = {}
    for key in dependencies:
        cell = cells.get(key)
        if cell is None:
            continue
        if cell.formula is not None:
            if key not in results:
                continue
            scalar = _engine_scalar(results[key])
        else:
            scalar = _engine_scalar(cell.value)
        dep_sheet, other = key.rsplit("!", 1)
        environment[f"{dep_sheet.casefold()}!{other}"] = scalar
        if dep_sheet == sheet_name:
            environment[other] = scalar
    outcome = evaluate_result(
        expression,
        environment,
        sheet_name,
        context=context,
        cell_key=f"{sheet_name}!{address}",
        names=names,
    )
    if isinstance(outcome, ArrayValue):
        return _cell_diagnostic(
            "unsupported_formula",
            "unsupported",
            "array results are unsupported",
            sheet_name,
            address,
        )
    if isinstance(outcome, ErrorValue):
        if outcome.code == "resource_limit":
            return _cell_diagnostic(
                "resource_limit",
                "resource_limit",
                outcome.message,
                sheet_name,
                address,
            )
        refusal = _is_worksheet_refusal(outcome)
        if refusal is not None:
            function = (
                refusal.message.removeprefix("unsupported function ")
                if refusal.message.startswith("unsupported function ")
                else None
            )
            return _cell_diagnostic(
                "unsupported_formula",
                "unsupported",
                refusal.message,
                sheet_name,
                address,
                function,
            )
        if outcome.code not in _ERROR_CODES:
            return _cell_diagnostic(
                "parse_error", "parse_error", "formula could not be parsed", sheet_name, address
            )
        return {"error": outcome.code, "message": None}
    if outcome is None:
        # A scalar formula whose value is a blank reference is cached as 0.
        # A null result would be indistinguishable from "not calculated"
        # (docs/behavior-profiles.md).
        return 0
    return _json_scalar(outcome)


def _supported(name: str) -> bool:
    try:
        status = function_status(name, "python")
    except KeyError:
        return False
    return status in {"evaluated", "conformance-tested"}


def _engine_scalar(value: Any) -> Any:
    if isinstance(value, dict):
        return ErrorValue(str(value["error"]))
    return value


def _json_scalar(value: Any) -> Any:
    if value is None or isinstance(value, bool) or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return {"error": "#NUM!", "message": None}
        if value.is_integer() and abs(value) <= 2**53:
            return int(value)
        return value
    raise ModelError("invalid_model", "formula result is not a canonical value")


def _resolve_sheet(workbook: Workbook, raw: str | None, current: str) -> str | None:
    wanted = current if raw is None else raw
    for sheet in workbook.sheets:
        if sheet.name.casefold() == wanted.casefold():
            return sheet.name
    return None


def _parts(address: str) -> tuple[int, int]:
    match = _A1.fullmatch(address)
    if match is None:
        raise ValueError(address)
    column = 0
    for character in match.group(1).upper():
        column = column * 26 + ord(character) - ord("A") + 1
    return int(match.group(2)), column


def cell_map_dimensions(cells: Mapping[str, Any]) -> tuple[int, int, int, int] | None:
    """``(min_row, max_row, min_col, max_col)`` for a sparse A1 cell map, or None if empty.

    Shared by toolkit→canonical conversion and the canonical package importer so
    both derive the same sheet footprint from the same addresses. Parsing matches
    the former convert path's grid bound (Excel's last row and column): out-of-grid
    addresses raise ``ValueError``. Callers still validate cells before conversion;
    this bound keeps the shared helper from silently accepting a past-grid key.
    """
    if not cells:
        return None
    rows: list[int] = []
    columns: list[int] = []
    for address in cells:
        row, column = _parts(address)
        if row > MAX_ROW or column > MAX_COLUMN:
            raise ValueError(address)
        rows.append(row)
        columns.append(column)
    return (min(rows), max(rows), min(columns), max(columns))


def _encode(row: int, column: int) -> str:
    letters = ""
    while column:
        column, remainder = divmod(column - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return f"{letters}{row}"


def _refuse_workbook_populated_cells(observed: int) -> None:
    """Spec 03: workbook_populated_cells — refuse before retaining an oversize model.

    Reuses ``python_engine.MAX_WORKBOOK_CELLS`` (lazy import avoids import cycles).
    Workbook-wide: no sheet/address on the message. Same phrase as xlsx intake
    and toolkit normalize.
    """
    from .python_engine import MAX_WORKBOOK_CELLS, workbook_populated_cells_message

    if observed <= MAX_WORKBOOK_CELLS:
        return
    raise ModelError("resource_limit", workbook_populated_cells_message(observed))


def _workbook(data: dict[str, Any]) -> Workbook:
    _fields(data, _WORKBOOK_FIELDS, ("schema_version", "model_version", "metadata", "sheets"), "")
    schema_version = _version(data["schema_version"], "schema_version", "unsupported_schema_version")
    model_version = _version(data["model_version"], "model_version", "unsupported_model_version")
    if not isinstance(data["metadata"], dict):
        raise ModelError("invalid_model", "metadata must be an object")
    if "source_path" in data:
        # Accepted on old documents, then dropped. A path is not model meaning.
        _optional_string(data["source_path"], "source_path")
    source_path = None
    provenance = _provenance(data["provenance"], "provenance") if "provenance" in data else None
    bindings = _bindings(data["bindings"]) if "bindings" in data else None
    diagnostics = _diagnostics(data["diagnostics"]) if "diagnostics" in data else ()
    sheets_raw = data["sheets"]
    if not isinstance(sheets_raw, list):
        raise ModelError("invalid_model", "sheets must be an array")
    populated = 0
    built: list[Sheet] = []
    for index, item in enumerate(sheets_raw):
        sheet, populated = _sheet(item, index, populated)
        built.append(sheet)
    sheets = tuple(built)
    seen: set[str] = set()
    for sheet in sheets:
        folded = sheet.name.casefold()
        if folded in seen:
            raise ModelError("invalid_model", f"duplicate sheet name '{sheet.name}'")
        seen.add(folded)
    return Workbook(
        schema_version,
        model_version,
        _copy_json(data["metadata"]),
        sheets,
        source_path,
        provenance,
        bindings,
        diagnostics,
    )


def _sheet(data: Any, index: int, populated: int) -> tuple[Sheet, int]:
    path = f"sheets[{index}]"
    if not isinstance(data, dict):
        raise ModelError("invalid_model", f"{path} must be an object")
    _fields(data, _SHEET_FIELDS, ("name", "cells"), f"{path}.")
    name = _required_string(data["name"], f"{path}.name")
    if "!" in name:
        raise ModelError("invalid_model", f"{path}.name must not contain '!'")
    dimensions = _dimensions(data["dimensions"], f"{path}.dimensions") if "dimensions" in data else None
    cells_raw = data["cells"]
    if not isinstance(cells_raw, dict):
        raise ModelError("invalid_model", f"{path}.cells must be an object")
    populated += len(cells_raw)
    _refuse_workbook_populated_cells(populated)
    cells: dict[str, Cell] = {}
    for address in sorted(cells_raw):
        if not isinstance(address, str) or _canonical_address(address) is None:
            raise ModelError(
                "invalid_model",
                f"{path}.cells key '{address}' is not a canonical A1 reference",
            )
        cell = _cell(cells_raw[address], f"{path}.cells.{address}", sheet=name)
        if cell.address != address:
            raise ModelError(
                "invalid_model",
                f"{path}.cells.{address}.address does not match its map key",
            )
        cells[address] = cell
    return Sheet(name, cells, dimensions), populated


def _cell(data: Any, path: str, *, sheet: str | None = None) -> Cell:
    if not isinstance(data, dict):
        raise ModelError("invalid_model", f"{path} must be an object")
    _fields(data, _CELL_FIELDS, ("address", "value", "data_type"), f"{path}.")
    address = _required_string(data["address"], f"{path}.address")
    if _canonical_address(address) is None:
        raise ModelError("invalid_model", f"{path}.address is not a canonical A1 reference")
    location = f"{sheet}!{address}" if sheet else None
    value = _value(data["value"], f"{path}.value", location=location)
    data_type = data["data_type"]
    if data_type not in _DATA_TYPES:
        raise ModelError("invalid_model", f"{path}.data_type is not a supported data_type")
    if data_type != _value_type(value):
        raise ModelError("invalid_model", f"{path}.data_type does not match the cell value")
    number_format = None
    if "number_format" in data:
        number_format = _optional_string(data["number_format"], f"{path}.number_format")
    formula = (
        _formula(data["formula"], f"{path}.formula", location=location)
        if "formula" in data
        else None
    )
    provenance = _provenance(data["provenance"], f"{path}.provenance") if "provenance" in data else None
    return Cell(address, value, data_type, number_format, formula, provenance)


def _formula(data: Any, path: str, *, location: str | None = None) -> Formula:
    if not isinstance(data, dict):
        raise ModelError("invalid_model", f"{path} must be an object")
    _fields(data, _FORMULA_FIELDS, ("expression", "dependencies", "result"), f"{path}.")
    expression = _required_string(data["expression"], f"{path}.expression")
    dependencies = data["dependencies"]
    if not isinstance(dependencies, list) or not all(isinstance(item, str) for item in dependencies):
        raise ModelError("invalid_model", f"{path}.dependencies must be an array of strings")
    for index, item in enumerate(dependencies):
        if _DEPENDENCY.fullmatch(item) is None:
            raise ModelError(
                "invalid_model",
                f"{path}.dependencies[{index}] is not a Sheet!A1 reference",
            )
    result = _value(data["result"], f"{path}.result", location=location)
    return Formula(expression, tuple(dependencies), result)


def _utf16_text_units(text: str) -> int:
    """Count UTF-16 code units the way Excel's cell text limit does."""
    return len(text) + sum(ord(character) > 0xFFFF for character in text)


def _cell_text_utf16_message(observed: int, *, location: str | None = None) -> str:
    """Pinned Spec 03 phrase: limit name + observed size (no Diagnostic schema fields)."""
    body = f"cell_text_utf16 exceeded: observed {observed} (limit {CELL_TEXT_UTF16})"
    if location:
        return f"{location}: {body}"
    return body


def _value(data: Any, path: str, *, location: str | None = None) -> Any:
    if data is None or isinstance(data, bool):
        return _copy_json(data)
    if isinstance(data, str):
        observed = _utf16_text_units(data)
        if observed > CELL_TEXT_UTF16:
            raise ModelError(
                "resource_limit",
                _cell_text_utf16_message(observed, location=location or path),
            )
        return _copy_json(data)
    if isinstance(data, (int, float)) and not isinstance(data, bool):
        if isinstance(data, float) and not math.isfinite(data):
            raise ModelError("invalid_model", f"{path} must be a finite number")
        return data
    if isinstance(data, dict):
        _fields(data, _ERROR_FIELDS, ("error", "message"), f"{path}.")
        code = data["error"]
        if code not in _ERROR_CODES:
            raise ModelError("invalid_model", f"{path}.error is not a supported error")
        message = data["message"]
        if message is not None and not isinstance(message, str):
            raise ModelError("invalid_model", f"{path}.message must be a string or null")
        return {"error": code, "message": message}
    raise ModelError(
        "invalid_model",
        f"{path} must be null, a number, a string, a boolean, or an error",
    )


def _value_type(value: Any) -> str:
    if value is None:
        return "blank"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "text"
    return "error"


def _provenance(data: Any, path: str) -> Provenance:
    if not isinstance(data, dict):
        raise ModelError("invalid_model", f"{path} must be an object")
    _fields(data, _PROVENANCE_FIELDS, ("origin",), f"{path}.")
    origin = data["origin"]
    if origin not in _ORIGINS:
        raise ModelError("invalid_model", f"{path}.origin is not a supported origin")
    source = _public_source(_optional_string(data["source"], f"{path}.source")) if "source" in data else None
    return Provenance(origin, source)


def _bindings(data: Any) -> Bindings:
    if not isinstance(data, dict):
        raise ModelError("invalid_model", "bindings must be an object")
    _fields(data, _BINDING_FIELDS, ("inputs", "outputs"), "bindings.")
    return Bindings(_binding_map(data["inputs"], "bindings.inputs"), _binding_map(data["outputs"], "bindings.outputs"))


def _binding_map(data: Any, path: str) -> dict[str, CellId]:
    if not isinstance(data, dict):
        raise ModelError("invalid_model", f"{path} must be an object")
    mapped: dict[str, CellId] = {}
    for name in sorted(data):
        if not isinstance(name, str) or not name:
            raise ModelError("invalid_model", "binding name must not be empty")
        item = data[name]
        item_path = f"{path}.{name}"
        if not isinstance(item, dict):
            raise ModelError("invalid_model", f"{item_path} must be an object")
        _fields(item, _CELL_ID_FIELDS, ("sheet", "address"), f"{item_path}.")
        sheet = _required_string(item["sheet"], f"{item_path}.sheet")
        address = _required_string(item["address"], f"{item_path}.address")
        if _canonical_address(address) is None:
            raise ModelError("invalid_model", f"{item_path}.address is not a canonical A1 reference")
        mapped[name] = CellId(sheet, address)
    return mapped


def _diagnostics(data: Any) -> tuple[Diagnostic, ...]:
    if not isinstance(data, list):
        raise ModelError("invalid_model", "diagnostics must be an array")
    items = []
    for index, item in enumerate(data):
        path = f"diagnostics[{index}]"
        if not isinstance(item, dict):
            raise ModelError("invalid_model", f"{path} must be an object")
        _fields(item, _DIAGNOSTIC_FIELDS, ("code", "classification", "message"), f"{path}.")
        code = item["code"]
        classification = item["classification"]
        message = item["message"]
        if code not in _DIAGNOSTIC_CODES:
            raise ModelError("invalid_model", f"{path}.code is not a supported diagnostic")
        if classification not in _CLASSIFICATIONS:
            raise ModelError("invalid_model", f"{path}.classification is not a supported classification")
        if not isinstance(message, str):
            raise ModelError("invalid_model", f"{path}.message must be a string")
        sheet = _optional_present_string(item, "sheet", path)
        address = _optional_present_string(item, "address", path)
        if address is not None and _canonical_address(address) is None:
            raise ModelError("invalid_model", f"{path}.address is not a canonical A1 reference")
        function = _optional_present_string(item, "function", path)
        items.append(Diagnostic(code, classification, message, sheet, address, function))
    return tuple(items)


def _dimensions(data: Any, path: str) -> tuple[int, int, int, int]:
    if not isinstance(data, list) or len(data) != 4 or not all(_is_int(item) and item >= 1 for item in data):
        raise ModelError("invalid_model", f"{path} must be four positive integers")
    min_row, max_row, min_col, max_col = data
    if min_row > max_row or min_col > max_col or max_row > MAX_ROW or max_col > MAX_COLUMN:
        raise ModelError("invalid_model", f"{path} is out of order")
    return (min_row, max_row, min_col, max_col)


def _version(value: Any, path: str, unsupported: str) -> int:
    if not _is_int(value):
        raise ModelError("invalid_model", f"{path} must be an integer")
    if value != 1:
        raise ModelError(unsupported, str(value))
    return value


def _fields(data: dict[str, Any], allowed: frozenset[str], required: tuple[str, ...], prefix: str) -> None:
    for key in required:
        if key not in data:
            raise ModelError("missing_required_field", f"{prefix}{key}")
    for key in sorted(data):
        if key not in allowed:
            raise ModelError("unknown_field", f"{prefix}{key}")


def _required_string(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value:
        raise ModelError("invalid_model", f"{path} must be a non-empty string")
    return value


def _optional_string(value: Any, path: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ModelError("invalid_model", f"{path} must be a string or null")
    return value


def _optional_present_string(data: dict[str, Any], key: str, path: str) -> str | None:
    if key not in data:
        return None
    value = data[key]
    if not isinstance(value, str) or not value:
        raise ModelError("invalid_model", f"{path}.{key} must be a non-empty string")
    return value


def _canonical_address(address: str) -> str | None:
    if _CANONICAL_A1.fullmatch(address) is None:
        return None
    try:
        row, column = _parts(address)
    except ValueError:
        return None
    if row > MAX_ROW or column > MAX_COLUMN:
        return None
    return address


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _copy_json(value: Any) -> Any:
    return json.loads(json.dumps(value, allow_nan=False, ensure_ascii=False))

