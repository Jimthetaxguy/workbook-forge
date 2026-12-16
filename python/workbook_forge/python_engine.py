"""Independent, standard-library Python programmable workbook implementation.

The JSON boundary matches the optional Rust bridge, but model validation,
calculation, dependency tracking, edit transactions and revision publication are
implemented here. Formulas execute through the original Python evaluator.

``_calculate_document`` is the pass orchestrator. Dirty-set expansion, chunked
formula evaluation, ready-set advance and named-output collection live in the
helpers around it so the wave loop stays readable.
"""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, field, replace
from functools import lru_cache
import json
import math
import re
from threading import Lock, RLock
from typing import Any
import unicodedata

from . import (
    ARRAY_VALUE_JSON_BYTES,
    ArrayValue,
    DefinedNames,
    ErrorValue,
    _is_unsupported_formula_message,
    _is_worksheet_refusal,
    array_value_json_bytes_message,
    defined_name_error_code,
    evaluate_result,
)
from .primitives import MAX_JSON_BYTES
from .lookup_index import LookupCaches
from .catalog import _catalog_file, unknown_function_hint
from .expressions import a1_hint, analyze_formula as _analyze_formula, copy_formula
from .suggest import unknown_name_hint
from .volatile import VOLATILE_FUNCTIONS, CalcContext, check_offset

MAX_REQUEST_BYTES = 128 * 1024 * 1024
MAX_WORKBOOK_CELLS = 1_000_000
MAX_DEPENDENCIES = 100_000
MAX_EDIT_BATCH = 10_000
MAX_WORKERS = 8
MAX_RESULT_CELLS = 100_000
# Rectangular formula ranges stay compact in the graph; evaluation still materializes
# them. Cap matches MAX_WORKBOOK_CELLS so a full-column aggregate can run at scale.
MAX_RANGE_EVAL_CELLS = 1_000_000
_UINT64_MAX = (1 << 64) - 1
_CELL = re.compile(r"\$?([A-Za-z]+)\$?([1-9][0-9]*)\Z")
_ERRORS = frozenset({"#VALUE!", "#DIV/0!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#N/A!", "#CALC!", "#NULL!", "#SPILL!"})
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


class ToolkitError(ValueError):
    """A structural or operational failure, distinct from an Excel cell error."""

    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(f"{code}: {message}")


def workbook_populated_cells_message(observed: int) -> str:
    """Spec 03 pinned phrase for the workbook-wide populated-cell budget."""
    return (
        f"workbook_populated_cells exceeded: observed {observed} "
        f"(limit {MAX_WORKBOOK_CELLS})"
    )


assert ARRAY_VALUE_JSON_BYTES == MAX_JSON_BYTES == 1_048_576


def compact_json_utf8_bytes(value: object) -> int:
    """UTF-8 length of compact JSON (no pretty-print; no ASCII-escape inflation).

    Full count for independent arithmetic on bounded fixtures (~1 MiB). Admit
    paths use :func:`admit_array_wire`, which early-exits past the budget.
    """
    count = 0
    for piece in json.JSONEncoder(
        ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).iterencode(value):
        count += len(piece.encode("utf-8"))
    return count


def admit_array_wire(wire: dict) -> dict:
    """Admit an ArrayValue wire object ``{"rows": ...}`` under Spec 03 JSON bytes.

    Early-exit streaming: refuse as soon as compact UTF-8 crosses 1 MiB so a
    text-heavy under-element-cap array is not fully re-encoded when rejected.
    """
    count = 0
    try:
        for piece in json.JSONEncoder(
            ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).iterencode(wire):
            count += len(piece.encode("utf-8"))
            if count > ARRAY_VALUE_JSON_BYTES:
                _fail("resource_limit", array_value_json_bytes_message(count))
    except ToolkitError:
        raise
    except (ValueError, UnicodeError, RecursionError) as error:
        _fail("invalid_value", f"array wire is not valid JSON: {error}")
    return wire


def _fail(code: str, message: str):
    raise ToolkitError(code, message)


def _encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _decode(source: str) -> Any:
    if not isinstance(source, str):
        _fail("invalid_json", "request must be a JSON string")
    try:
        if len(source.encode("utf-8")) > MAX_REQUEST_BYTES:
            _fail("resource_limit", "request exceeds 128 MiB")
        return json.loads(source, parse_constant=lambda value: _fail("invalid_value", f"nonfinite JSON constant {value}"))
    except (json.JSONDecodeError, UnicodeError, RecursionError) as error:
        _fail("invalid_json", str(error))


def _object(value: Any, allowed: set[str] | None = None) -> dict:
    if not isinstance(value, dict):
        _fail("invalid_model", "expected an object")
    if allowed is not None and set(value) - allowed:
        _fail("invalid_model", "unknown fields: " + ", ".join(sorted(set(value) - allowed)))
    return value


def _string(value: Any, label: str) -> str:
    if not isinstance(value, str):
        _fail("invalid_model", f"{label} must be text")
    try:
        value.encode("utf-8")
    except UnicodeError:
        _fail("invalid_value", f"{label} contains invalid Unicode")
    return value


def _units(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def _scalar(value: Any) -> Any:
    if value is None or type(value) is bool:
        return value
    if type(value) in (int, float):
        try:
            value = float(value)
        except (OverflowError, ValueError):
            _fail("invalid_value", "numbers must be finite")
        if not math.isfinite(value):
            _fail("invalid_value", "numbers must be finite")
        return value
    if isinstance(value, str):
        _string(value, "cell text")
        if _units(value) > 32_767:
            _fail("resource_limit", "cell text exceeds 32767 UTF-16 code units")
        return value
    if isinstance(value, dict):
        _object(value, {"error", "message"})
        error = _string(value.get("error"), "error")
        if error not in _ERRORS:
            _fail("invalid_value", "unknown Excel error code")
        result = {"error": error}
        if value.get("message") is not None:
            result["message"] = _string(value["message"], "error message")
        return result
    _fail("invalid_value", "cell values must be finite numbers, text, booleans, blanks or error objects")


def _style(value: Any) -> dict:
    value = _object(value, {"number_format", "bold", "font_color", "fill_color", "horizontal"})
    result = {name: item for name, item in value.items() if item is not None}
    for name, item in result.items():
        if name == "bold":
            if type(item) is not bool:
                _fail("invalid_style", "bold must be boolean")
        else:
            _string(item, name)
    if "horizontal" in result and result["horizontal"] not in {"left", "center", "right"}:
        _fail("invalid_style", "horizontal alignment must be left, center or right")
    for name in ("font_color", "fill_color"):
        if name in result and not re.fullmatch(r"(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})", result[name]):
            _fail("invalid_style", "colors must be six- or eight-digit hex")
    if "number_format" in result and len(result["number_format"].encode()) > 1024:
        _fail("resource_limit", "number format exceeds 1024 bytes")
    return result


def _coordinates(address: Any) -> tuple[int, int]:
    match = _CELL.fullmatch(address) if isinstance(address, str) else None
    if match is None:
        _fail("invalid_reference", f"invalid A1 reference: {address}" + a1_hint(address))
    column = 0
    for letter in match[1].upper():
        column = column * 26 + ord(letter) - 64
        if column > 16_384:
            _fail("invalid_reference", f"reference outside Excel grid: {address}" + a1_hint(address))
    if len(match[2]) > 7:
        _fail("invalid_reference", f"reference outside Excel grid: {address}" + a1_hint(address))
    row = int(match[2])
    if row > 1_048_576:
        _fail("invalid_reference", f"reference outside Excel grid: {address}" + a1_hint(address))
    return row, column


def _address(row: int, column: int) -> str:
    letters = ""
    while column:
        column, digit = divmod(column - 1, 26)
        letters = chr(65 + digit) + letters
    return f"{letters}{row}"


def _canonical(address: Any) -> str:
    # Import keys are already canonical A1; avoid rebuilding the same string.
    if isinstance(address, str) and address.isascii() and "$" not in address:
        match = _CELL.fullmatch(address)
        if match is not None and match[1].isupper() and match[1].isalpha():
            column = 0
            for letter in match[1]:
                column = column * 26 + ord(letter) - 64
                if column > 16_384:
                    break
            else:
                if len(match[2]) <= 7:
                    row = int(match[2])
                    if column and row <= 1_048_576:
                        return address
    return _address(*_coordinates(address))


def _resolve(model: dict, sheet: str, address: str, *, hint: bool = True) -> str:
    """``hint=False`` for a formula's reference. Its diagnostic is joined into
    the export refusal, whose code is read from the message text."""
    folded = _string(sheet, "sheet").translate(_ASCII_LOWER)
    actual = next((item["name"] for item in model["sheets"] if item["name"].translate(_ASCII_LOWER) == folded), None)
    if actual is None:
        message = f"unknown worksheet {sheet}"
        if hint:
            message += unknown_name_hint(sheet, [item["name"] for item in model["sheets"]], "worksheets")
        _fail("invalid_reference", message)
    return f"{actual}!{_canonical(address)}"


def _cells(model: dict) -> dict[str, dict]:
    return {f"{sheet['name']}!{address}": cell for sheet in model["sheets"] for address, cell in sheet["cells"].items()}


def _validate_input_value(binding: dict, value: Any):
    value = _scalar(value)
    if value is None:
        if binding["required"]:
            _fail("invalid_input", "required input is blank")
        return
    matches_kind = {
        "number": type(value) is float,
        "text": isinstance(value, str),
        "boolean": type(value) is bool,
    }
    if not matches_kind[binding["kind"]]:
        _fail("invalid_input", f"input expects {binding['kind']}")
    if type(value) is float and (binding.get("min") is not None and value < binding["min"] or binding.get("max") is not None and value > binding["max"]):
        _fail("invalid_input", "input is outside its numeric bounds")
    if "choices" in binding and not any(type(value) is type(choice) and value == choice for choice in binding["choices"]):
        _fail("invalid_input", "input is not an allowed choice")


def _normalize_model(source: Any) -> dict:
    return _read_document(source)[0]


def _read_document(source: Any) -> tuple[dict, int]:
    """Normalise a v1 document; the second item is its legacy ``revision``.

    The revision is session state, not document content (spec 09 step 1). A v1
    document may still carry the key: it is checked here and left out of the
    model, and returned beside it (0 when absent) so an engine session built
    from document text can seed its counter. Nothing writes it back.
    """
    source = _object(source, {"schema_version", "revision", "sheets", "inputs", "outputs"})
    if "schema_version" not in source:
        # A document with no version is not a version 1 document. There is no
        # compatibility window that reads it as one (docs/specs/model-versioning.md).
        _fail("schema_version", "schema_version is required")
    version, revision = source["schema_version"], source.get("revision", 0)
    if type(version) is not int or version != 1:
        _fail("schema_version", "expected workbook schema version 1")
    if type(revision) is not int or not 0 <= revision <= _UINT64_MAX:
        _fail("invalid_model", "revision must be an unsigned 64-bit integer")
    sheets = source.get("sheets")
    if not isinstance(sheets, list):
        _fail("invalid_model", "sheets must be an array")
    if len(sheets) > 1024:
        _fail("resource_limit", "at most 1024 worksheets")
    model = {"schema_version": 1, "sheets": [], "inputs": {}, "outputs": {}}
    names, identifiers, populated = set(), set(), 0
    # Many cells share one style after import/JSON decode; validate each shape once.
    style_by_id: dict[int, dict] = {}
    style_by_key: dict[tuple, dict] = {}
    for sheet in sheets:
        _object(sheet, {"id", "name", "cells", "column_widths"})
        identifier, name = _string(sheet.get("id"), "sheet ID"), _string(sheet.get("name"), "sheet name")
        folded = name.translate(_ASCII_LOWER)
        if not identifier or identifier in identifiers or not name or _units(name) > 31 or name.startswith("'") or name.endswith("'") or any(unicodedata.category(c) == "Cc" or c in "[]:*?/\\" for c in name) or folded in names:
            _fail("invalid_sheet", "sheet names and IDs must be valid and unique")
        names.add(folded)
        identifiers.add(identifier)
        cells, widths = _object(sheet.get("cells", {})), _object(sheet.get("column_widths", {}))
        populated += len(cells)
        if populated > MAX_WORKBOOK_CELLS:
            _fail("resource_limit", workbook_populated_cells_message(populated))
        normalized = {"id": identifier, "name": name, "cells": {}, "column_widths": {}}
        # Address order is not semantic; digest/export sort when they need stability.
        for address, cell in cells.items():
            if _canonical(address) != address:
                _fail("invalid_reference", "cell map keys must be canonical uppercase unanchored A1 addresses")
            _object(cell, {"value", "formula", "cached_value", "style", "blocked_reason"})
            item = {"value": _scalar(cell.get("value"))}
            if cell.get("formula") is not None:
                formula = _string(cell["formula"], "formula")
                if item["value"] is not None:
                    _fail("invalid_cell", "a formula cell cannot also contain an authored value")
                # The limit is on the formula body; the leading "=" is optional here,
                # so count without it (an 8,193-unit body must not pass unprefixed).
                if _units(formula.removeprefix("=")) > 8192:
                    _fail("resource_limit", "formula exceeds 8192 UTF-16 code units")
                item["formula"] = formula
            if cell.get("cached_value") is not None:
                item["cached_value"] = _scalar(cell["cached_value"])
            style = cell.get("style")
            if style is not None:
                cached = None
                raw_key = None
                if isinstance(style, dict):
                    cached = style_by_id.get(id(style))
                    if cached is None:
                        raw_key = tuple(
                            sorted((key, value) for key, value in style.items() if value is not None)
                        )
                        cached = style_by_key.get(raw_key)
                if cached is None:
                    cached = _style(style)
                    key = tuple(sorted(cached.items()))
                    cached = style_by_key.setdefault(key, cached)
                    if raw_key is not None:
                        style_by_key.setdefault(raw_key, cached)
                if isinstance(style, dict):
                    style_by_id[id(style)] = cached
                item["style"] = cached
            if cell.get("blocked_reason") is not None:
                item["blocked_reason"] = _string(cell["blocked_reason"], "blocked reason")
            normalized["cells"][address] = item
        for column, width in widths.items():
            if not re.fullmatch(r"[A-Z]+", column) or _coordinates(column + "1")[1] > 16384 or type(width) not in (int, float):
                _fail("invalid_layout", "column widths require A-XFD keys and finite widths in (0,255]")
            width = _scalar(width)
            if not 0 < width <= 255:
                _fail("invalid_layout", "column widths require finite widths in (0,255]")
            normalized["column_widths"][column] = width
        model["sheets"].append(normalized)
    raw_inputs, raw_outputs = _object(source.get("inputs", {})), _object(source.get("outputs", {}))
    if len(raw_inputs) > MAX_WORKBOOK_CELLS or len(raw_outputs) > MAX_WORKBOOK_CELLS:
        _fail(
            "resource_limit",
            f"input and output counts are capped at {MAX_WORKBOOK_CELLS} each",
        )
    populated_cells, bound = _cells(model), set()
    for name, binding in sorted(raw_inputs.items()):
        _string(name, "input name")
        _object(binding, {"sheet", "address", "kind", "required", "min", "max", "choices"})
        kind = binding.get("kind")
        if not name or kind not in ("number", "text", "boolean"):
            _fail("invalid_input", "inputs require nonempty names and number, text or boolean kinds")
        target = _resolve(model, binding.get("sheet"), binding.get("address"))
        if target in bound:
            _fail("invalid_input", "multiple inputs cannot bind the same cell")
        bound.add(target)
        cell = populated_cells.get(target, {})
        if cell.get("formula") is not None or cell.get("blocked_reason") is not None:
            _fail("invalid_input", "input cannot bind a formula or unsupported cell")
        required = binding.get("required", True)
        if type(required) is not bool:
            _fail("invalid_input", "required must be boolean")
        item = {"sheet": binding["sheet"], "address": binding["address"], "kind": kind, "required": required}
        for limit in ("min", "max"):
            if binding.get(limit) is not None:
                value = binding[limit]
                if type(value) not in (int, float) or kind != "number":
                    _fail("invalid_input", "numeric bounds must be finite and used only with numeric inputs")
                item[limit] = _scalar(value)
        if "min" in item and "max" in item and item["min"] > item["max"]:
            _fail("invalid_input", "numeric bounds must be ordered")
        if binding.get("choices") is not None:
            choices = binding["choices"]
            if not isinstance(choices, list) or not 1 <= len(choices) <= 32:
                _fail("invalid_input", "choice lists must contain 1 to 32 values")
            item["choices"] = [_scalar(choice) for choice in choices]
            for choice in item["choices"]:
                _validate_input_value(item, choice)
        model["inputs"][name] = item
    for name, binding in sorted(raw_outputs.items()):
        if not _string(name, "output name"):
            _fail("invalid_output", "outputs require nonempty names")
        _object(binding, {"sheet", "address"})
        _resolve(model, binding.get("sheet"), binding.get("address"))
        model["outputs"][name] = {"sheet": binding["sheet"], "address": binding["address"]}
    return model, revision


def _input_edits(model: dict, values: dict, *, cells: dict | None = None) -> list[dict]:
    _object(values)
    for name in values:
        if name not in model["inputs"]:
            _fail("unknown_input", f"unknown input {name}" + unknown_name_hint(name, model["inputs"], "inputs"))
    if not model["inputs"]:
        return []
    populated, edits = _cells(model) if cells is None else cells, []
    for name, binding in model["inputs"].items():
        target = _resolve(model, binding["sheet"], binding["address"])
        value = _scalar(values[name]) if name in values else populated.get(target, {}).get("value")
        try:
            _validate_input_value(binding, value)
        except ToolkitError as error:
            raise ToolkitError(error.code, f"{name}: {error.message}") from error
        if name in values:
            edits.append({"sheet": binding["sheet"], "address": _canonical(binding["address"]), "value": value})
    return edits


@lru_cache(maxsize=1)
def _supported_functions() -> frozenset[str]:
    catalog = json.loads(_catalog_file("formulas.json").read_text(encoding="utf-8"))
    return frozenset(item["name"] for item in catalog["functions"] if item["status"].get("python") in {"evaluated", "conformance-tested"})


def _formula_analysis(formula: str, names: Any = None) -> dict:
    """``names`` is a defined-name scope for the formula's sheet, or None."""
    try:
        return _analyze_formula(formula, names)
    except (ValueError, TypeError, RecursionError) as error:
        message = str(error)
        named = defined_name_error_code(message)
        if named is not None:
            code = named
        elif _is_unsupported_formula_message(message):
            code = "unsupported_formula"
        elif any(word in message.lower() for word in ("limit", "nesting", "depth", "8192")):
            code = "resource_limit"
        elif "bound" in message.lower():
            code = "invalid_reference"
        else:
            code = "parse_error"
        raise ToolkitError(code, message) from error


@dataclass
class _Graph:
    dependencies: dict[str, set[str]]
    errors: dict[str, ToolkitError]
    cells: dict[str, dict]
    formulas: dict[str, str]
    # Formula cells calling a volatile function: dirty on every pass.
    volatile: set[str]
    # Compact rectangular precedents: formula key → (sheet, r1, c1, r2, c2).
    # Multi-cell ranges stay here instead of expanding into dependency edges.
    range_precedents: dict[str, list[tuple[str, int, int, int, int]]]
    # The workbook's defined names, and the formula cells that name anything:
    # those evaluate their source formula with the names, not a rendering.
    names: DefinedNames | None = None
    named: set[str] | None = None
    # Workbook sheet order for SHEET / SHEETS (1-based).
    sheet_names: tuple[str, ...] = ()
    # Authored formula-bar text (Sheet!A1 → cell.formula) for FORMULATEXT /
    # ISFORMULA. Distinct from ``formulas``, which may hold an AST render.
    authored_formulas: dict[str, str] = field(default_factory=dict)

    @classmethod
    def build(cls, model: dict, names: DefinedNames | None = None) -> _Graph:
        sheet_names = tuple(sheet["name"] for sheet in model["sheets"])
        graph = cls({}, {}, _cells(model), {}, set(), {}, names, set(), sheet_names)
        expanded = 0
        for current, cell in graph.cells.items():
            if cell.get("blocked_reason") is not None:
                graph.dependencies[current] = set()
                graph.errors[current] = ToolkitError("unsupported_cell", cell["blocked_reason"])
                continue
            if "formula" not in cell:
                # Literals stay in cells only; ranges do not expand them into nodes.
                continue
            graph.authored_formulas[current] = cell["formula"]
            dependencies: set[str] = set()
            graph.dependencies[current] = dependencies
            try:
                scope = None if names is None else names.scope(current.rsplit("!", 1)[0])
                analysis = _formula_analysis(cell["formula"], scope)
                if "rendered" in analysis:
                    graph.formulas[current] = analysis["rendered"]
                else:
                    graph.formulas[current] = cell["formula"]
                    graph.named.add(current)
                unknown = set(analysis["functions"]) - _supported_functions()
                if unknown:
                    _fail("unsupported_formula", f"unsupported function {min(unknown)}" + unknown_function_hint(min(unknown)))
                if VOLATILE_FUNCTIONS.intersection(analysis["functions"]):
                    graph.volatile.add(current)
                for reference in analysis["references"]:
                    start, end = reference["start"], reference.get("end", reference["start"])
                    first_row, last_row = sorted((start["row"], end["row"]))
                    first_col, last_col = sorted((start["column"], end["column"]))
                    count = (last_row - first_row + 1) * (last_col - first_col + 1)
                    if count > MAX_RANGE_EVAL_CELLS:
                        _fail(
                            "resource_limit",
                            f"reference range exceeds {MAX_RANGE_EVAL_CELLS} cells",
                        )
                    expanded += count
                    if expanded > MAX_RANGE_EVAL_CELLS:
                        raise _GlobalGraphLimit(
                            "resource_limit",
                            f"expanded workbook references exceed {MAX_RANGE_EVAL_CELLS} cells",
                        )
                    sheet = start.get("sheet") or current.rsplit("!", 1)[0]
                    canonical_sheet = _resolve(model, sheet, "A1", hint=False).rsplit("!", 1)[0]
                    if count == 1:
                        dependencies.add(f"{canonical_sheet}!{_address(first_row, first_col)}")
                        continue
                    # Keep the rectangle compact; formula cells inside it stay
                    # as ordinary single-cell precedents for topological order.
                    graph.range_precedents.setdefault(current, []).append(
                        (canonical_sheet, first_row, first_col, last_row, last_col)
                    )
                    for row in range(first_row, last_row + 1):
                        for col in range(first_col, last_col + 1):
                            key = f"{canonical_sheet}!{_address(row, col)}"
                            other = graph.cells.get(key)
                            if other is not None and "formula" in other:
                                dependencies.add(key)
            except _GlobalGraphLimit:
                raise
            except ToolkitError as error:
                # A cached graph must not retain a parser traceback and its model.
                graph.errors[current] = ToolkitError(error.code, error.message)
        # Single-cell precedents that are themselves formulas already have nodes.
        # Referenced blanks / literals get placeholder nodes so closure walks and
        # inspect stay compatible with small workbooks.
        for referenced in set().union(*graph.dependencies.values()) if graph.dependencies else ():
            if referenced not in graph.dependencies:
                graph.dependencies[referenced] = set()
        edge_total = sum(len(deps) for deps in graph.dependencies.values())
        if edge_total > MAX_DEPENDENCIES:
            _fail(
                "resource_limit",
                f"workbook exceeds {MAX_DEPENDENCIES} dependency edges",
            )
        if len(graph.dependencies) > MAX_WORKBOOK_CELLS:
            _fail(
                "resource_limit",
                f"populated and referenced workbook cells exceed {MAX_WORKBOOK_CELLS}",
            )
        return graph

    def expanded_deps(self, current: str) -> set[str]:
        """Single-cell deps plus every address covered by compact ranges."""
        deps = set(self.dependencies.get(current, ()))
        for sheet, first_row, first_col, last_row, last_col in self.range_precedents.get(
            current, ()
        ):
            for row in range(first_row, last_row + 1):
                for col in range(first_col, last_col + 1):
                    deps.add(f"{sheet}!{_address(row, col)}")
        return deps

    def closure(self, model: dict, *, expand_ranges: bool = True) -> set[str]:
        if not model["outputs"]:
            # Formula / error nodes plus their single-cell precedents. Multi-cell
            # range literals are read from the model at evaluation time unless a
            # caller asks to expand ranges (inspect / agent dependency walks).
            pending = [
                key
                for key in self.dependencies
                if key in self.formulas or key in self.errors or "formula" in self.cells.get(key, {})
            ]
            expand_ranges = False
        else:
            pending = [
                _resolve(model, binding["sheet"], binding["address"])
                for binding in model["outputs"].values()
            ]
        selected: set[str] = set()
        while pending:
            current = pending.pop()
            if current not in selected:
                selected.add(current)
                if expand_ranges:
                    pending.extend(self.expanded_deps(current))
                else:
                    pending.extend(self.dependencies.get(current, ()))
        return selected

    def reverse(self) -> dict[str, set[str]]:
        reverse: dict[str, set[str]] = defaultdict(set)
        for current, dependencies in self.dependencies.items():
            for dependency in dependencies:
                reverse[dependency].add(current)
        return reverse

    def formulas_covering(self, cell_key: str) -> set[str]:
        """Formula cells whose compact ranges contain ``cell_key``."""
        if "!" not in cell_key:
            return set()
        sheet, address = cell_key.rsplit("!", 1)
        try:
            row, column = _coordinates(address)
        except ToolkitError:
            return set()
        hits: set[str] = set()
        for formula, ranges in self.range_precedents.items():
            for range_sheet, r1, c1, r2, c2 in ranges:
                if range_sheet == sheet and r1 <= row <= r2 and c1 <= column <= c2:
                    hits.add(formula)
                    break
        return hits


class _GlobalGraphLimit(ToolkitError):
    pass


@dataclass(frozen=True)
class _Plan:
    """Validated graph and its selected outputs, read-only across concurrent passes."""

    graph: _Graph
    selected: set[str]
    reverse: dict[str, set[str]]
    formulas: set[str]

    @classmethod
    def build(cls, model: dict, names: DefinedNames | None) -> _Plan:
        _input_edits(model, {})
        graph = _Graph.build(model, names)
        selected = graph.closure(model)
        formulas = {key for key in selected if "formula" in graph.cells.get(key, {})}
        return cls(graph, selected, graph.reverse(), formulas)

    def with_literals(self, model: dict, updates: dict[str, dict]) -> _Plan:
        cells = self.graph.cells | updates
        _input_edits(model, {}, cells=cells)
        return replace(self, graph=replace(self.graph, cells=cells))


def _diagnostic(error: ToolkitError, current: str | None = None) -> dict:
    result = {"code": error.code, "message": error.message}
    if current:
        result["sheet"], result["address"] = current.rsplit("!", 1)
    return result


def _engine_scalar(value: Any) -> Any:
    if isinstance(value, dict):
        code = "#N/A" if value["error"] == "#N/A!" else value["error"]
        # Stored messages describe provenance; the evaluator receives the Excel
        # error itself so user metadata cannot masquerade as an engine failure.
        return ErrorValue(code)
    if type(value) is float and value.is_integer():
        # The independent evaluator represents integral arguments as ints.
        # This preserves their type after the wire contract normalizes numbers.
        return int(value)
    return value


def _wire_scalar(value: Any) -> Any:
    if isinstance(value, ErrorValue):
        return {"error": value.code}
    if type(value) in (int, float):
        try:
            number = float(value)
            return number if math.isfinite(number) else {"error": "#NUM!"}
        except OverflowError:
            return {"error": "#NUM!"}
    return value


def _seed_environment_value(graph: _Graph, values: dict, key: str, environment: dict) -> None:
    """Put one Sheet!A1 scalar into ``environment`` from the pass or the model."""
    if key in environment:
        return
    # A dependency with its own graph error was never calculated for this
    # caller; surface unsupported_dependency rather than the child's code.
    if key in graph.errors:
        _fail("unsupported_dependency", f"dependency {key} could not be calculated")
    if key in values:
        value = values[key]
        if isinstance(value, dict) and "rows" in value:
            _fail(
                "unsupported_array_reference",
                f"worksheet dependency {key} is an array; spill projection is unsupported",
            )
        environment[key] = _engine_scalar(value)
        return
    cell = graph.cells.get(key, {})
    if "formula" in cell:
        _fail("unsupported_dependency", f"dependency {key} could not be calculated")
    environment[key] = _engine_scalar(deepcopy(cell.get("value")))


def _evaluate_node(
    graph: _Graph,
    current: str,
    values: dict,
    context: CalcContext | None = None,
    lookup_caches: LookupCaches | None = None,
) -> Any:
    if current in graph.errors:
        error = graph.errors[current]
        _fail(error.code, error.message)
    cell = graph.cells.get(current, {})
    if "formula" not in cell:
        return deepcopy(cell.get("value"))
    environment: dict[str, Any] = {}
    for dependency in graph.dependencies.get(current, ()):
        _seed_environment_value(graph, values, dependency, environment)
    for sheet, first_row, first_col, last_row, last_col in graph.range_precedents.get(current, ()):
        for row in range(first_row, last_row + 1):
            for col in range(first_col, last_col + 1):
                _seed_environment_value(
                    graph, values, f"{sheet}!{_address(row, col)}", environment
                )
    names = graph.names if graph.named and current in graph.named else None
    # FORMULATEXT / ISFORMULA read authored formula-bar text, not the AST
    # render used for evaluation. Rust's toolkit passes cell.formula the same way.
    result = evaluate_result(
        graph.formulas[current],
        environment,
        current.rsplit("!", 1)[0],
        context=context,
        cell_key=current,
        names=names,
        lookup_caches=lookup_caches,
        formulas=graph.authored_formulas,
        sheet_names=graph.sheet_names,
    )
    if isinstance(result, ErrorValue) and result.code == "resource_limit":
        _fail("resource_limit", result.message)
    if isinstance(result, ErrorValue) and _is_worksheet_refusal(result) is not None:
        _fail("unsupported_formula", result.message)
    if isinstance(result, ArrayValue):
        wire = {"rows": [[_wire_scalar(value) for value in row] for row in result.rows]}
        return admit_array_wire(wire)
    # Worksheet formula results store a reference to a blank as numeric zero;
    # standalone evaluate_result and authored cell blanks retain their identity.
    return 0.0 if result is None else _wire_scalar(result)


class _ResultBudget:
    def __init__(self):
        self.used = 0
        self.exhausted = False
        self.lock = Lock()

    def reserve(self, value: Any):
        count = sum(map(len, value["rows"])) if isinstance(value, dict) and "rows" in value else 1
        with self.lock:
            if self.used + count > MAX_RESULT_CELLS:
                self.exhausted = True
                _fail("resource_limit", "calculation exceeds 100000 materialized result cells")
            self.used += count


def _workers(workers: int) -> int:
    if type(workers) is not int or workers < 0:
        _fail("invalid_workers", "workers must be a nonnegative integer")
    return max(1, min(workers, MAX_WORKERS))


def _invalidated_from_dirty(
    dirty: set[str],
    reverse: dict[str, set[str]],
    graph: _Graph | None = None,
) -> set[str]:
    """``dirty`` plus every dependent reachable through the reverse graph."""
    invalidated, pending = set(dirty), list(dirty)
    while pending:
        current = pending.pop()
        for dependent in reverse.get(current, ()):
            if dependent not in invalidated:
                invalidated.add(dependent)
                pending.append(dependent)
        if graph is not None:
            for dependent in graph.formulas_covering(current):
                if dependent not in invalidated:
                    invalidated.add(dependent)
                    pending.append(dependent)
    return invalidated


def _evaluate_formula_chunk(
    chunk: list[str],
    graph: _Graph,
    values: dict,
    context: CalcContext | None,
    budget: _ResultBudget,
    lookup_caches: LookupCaches | None = None,
) -> list[tuple[str, Any, ToolkitError | None]]:
    """Evaluate one bounded chunk of formula cells against already-published values."""
    results = []
    for current in chunk:
        if budget.exhausted:
            break
        try:
            value = _evaluate_node(graph, current, values, context, lookup_caches)
            budget.reserve(value)
            results.append((current, value, None))
        except ToolkitError as error:
            results.append((current, None, error))
    return results


def _advance_ready(
    ready: list[str],
    reverse: dict[str, set[str]],
    remaining: dict[str, int],
    finished: set[str],
) -> list[str]:
    """Mark ``ready`` finished and return dependents whose remaining count hit zero."""
    next_ready = []
    for current in ready:
        finished.add(current)
        for dependent in reverse.get(current, ()):
            if dependent in remaining:
                remaining[dependent] -= 1
                if remaining[dependent] == 0:
                    next_ready.append(dependent)
    return sorted(next_ready)


def _collect_named_outputs(model: dict, report: dict) -> None:
    """Copy named outputs from the pass values; stop if the output budget is exhausted."""
    output_budget = _ResultBudget()
    for name, binding in model["outputs"].items():
        current = _resolve(model, binding["sheet"], binding["address"])
        if current in report["values"]:
            value = report["values"][current]
            try:
                output_budget.reserve(value)
            except ToolkitError as error:
                report["diagnostics"].append(_diagnostic(error, current))
                break
            report["outputs"][name] = deepcopy(value)


def _refresh_scalars(
    plan: _Plan, previous: dict, invalidated: set[str], context: CalcContext | None,
) -> tuple[dict, list[str]] | None:
    """Update a complete scalar pass on an unchanged graph.

    Each replacement costs exactly one result cell, so the published pass's
    budget still holds. Arrays and diagnostics need the regular pass to preserve
    partial results, refusal ordering and materialization limits.
    """
    affected = invalidated & plan.selected
    if not affected:
        return previous["values"], []
    values = previous["values"].copy()

    def pending_deps(key: str) -> set[str]:
        # Single-cell edges plus compact-range members that are also dirty, so a
        # SUM over literals cannot evaluate in the same wave as those literals.
        deps = plan.graph.dependencies.get(key, set()) & affected
        for sheet, first_row, first_col, last_row, last_col in plan.graph.range_precedents.get(
            key, ()
        ):
            for row in range(first_row, last_row + 1):
                for col in range(first_col, last_col + 1):
                    member = f"{sheet}!{_address(row, col)}"
                    if member in affected:
                        deps.add(member)
        return deps

    remaining = {key: len(pending_deps(key)) for key in affected}
    ready = sorted(key for key, count in remaining.items() if count == 0)
    finished: set[str] = set()
    # Fresh caches: an edit may have changed a previously indexed range.
    lookup_caches = LookupCaches()
    while ready:
        for current in ready:
            try:
                value = _evaluate_node(plan.graph, current, values, context, lookup_caches)
            except ToolkitError:
                return None
            if isinstance(value, dict) and "rows" in value:
                return None
            values[current] = value
        next_ready: list[str] = []
        for current in ready:
            finished.add(current)
            dependents = set(plan.reverse.get(current, ()))
            dependents.update(plan.graph.formulas_covering(current))
            for dependent in dependents:
                if dependent not in remaining:
                    continue
                remaining[dependent] -= 1
                if remaining[dependent] == 0:
                    next_ready.append(dependent)
        ready = sorted(next_ready)
    if len(finished) != len(affected):
        return None
    return values, sorted(affected & plan.formulas)


def _calculate_document(
    model: dict, workers: int = 1, previous: dict | None = None, dirty: set[str] | None = None,
    context: CalcContext | None = None, names: DefinedNames | None = None, *,
    revision: int = 0, trace: dict | None = None, plan: _Plan | None = None, scalar_base: bool = False,
) -> dict:
    """Run one pass and return its legacy report.

    ``revision`` is the session revision the pass read. ``trace``, when given,
    receives what the report does not carry: ``ended_early`` (the pass returned
    before every cell of its closure was evaluated, reused or given its own
    diagnostic) and ``formulas`` (the formula cells in the pass's closure, or
    None when no graph was built).
    """
    workers = _workers(workers)
    report = {"revision": revision, "outputs": {}, "values": {}, "diagnostics": [], "evaluated_cells": [], "stale": False}
    if trace is None:
        trace = {}
    # Every early return below leaves this set; only the completed path clears it.
    trace.update(ended_early=True, formulas=None)
    try:
        if plan is None:
            plan = _Plan.build(model, names)
    except ToolkitError as error:
        report["diagnostics"].append(_diagnostic(error))
        return report
    graph, selected, reverse = plan.graph, plan.selected, plan.reverse
    trace.update(formulas=plan.formulas, plan=plan)
    # A volatile formula is dirty on every pass; one context serves the pass.
    if graph.volatile & selected:
        if context is None:
            context = CalcContext.capture(0)
        report["calc"] = context.to_dict()
    dirty = set(dirty or ()) | graph.volatile
    invalidated = _invalidated_from_dirty(dirty, reverse, graph)
    if scalar_base and previous is not None and workers == 1 and not graph.volatile:
        refreshed = _refresh_scalars(plan, previous, invalidated, context)
        if refreshed is not None:
            report["values"], report["evaluated_cells"] = refreshed
            _collect_named_outputs(model, report)
            trace.update(ended_early=False, scalar_base=True)
            return report
    # Compact-range members may appear in selected without a dependencies entry.
    remaining = {current: len(graph.dependencies.get(current, ())) for current in selected}
    ready = sorted(current for current, count in remaining.items() if count == 0)
    finished, budget = set(), _ResultBudget()
    lookup_caches = LookupCaches()
    executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="workbook-forge-python") if workers > 1 else None
    try:
        while ready:
            evaluate = []
            for current in ready:
                if previous is not None and current not in invalidated and current in previous["values"]:
                    value = previous["values"][current]
                    try:
                        budget.reserve(value)
                    except ToolkitError as error:
                        report["diagnostics"].append(_diagnostic(error, current))
                        return report
                    report["values"][current] = value
                elif graph.cells.get(current, {}).get("formula") is not None and current not in graph.errors:
                    evaluate.append(current)
                else:
                    try:
                        value = _evaluate_node(
                            graph, current, report["values"], context, lookup_caches
                        )
                        budget.reserve(value)
                        report["values"][current] = value
                    except ToolkitError as error:
                        report["diagnostics"].append(_diagnostic(error, current))
                        if budget.exhausted:
                            return report

            def run_chunk(chunk: list[str]) -> list[tuple[str, Any, ToolkitError | None]]:
                return _evaluate_formula_chunk(
                    chunk, graph, report["values"], context, budget, lookup_caches
                )

            if executor is None or len(evaluate) < 2:
                chunks = [run_chunk(evaluate)]
            else:
                size = (len(evaluate) + workers - 1) // workers
                chunks = executor.map(run_chunk, [evaluate[index:index + size] for index in range(0, len(evaluate), size)])
            # Each submitted job is one bounded chunk; at most eight futures and
            # at most eight per-formula result arrays can be in flight.
            for chunk in chunks:
                for current, value, error in chunk:
                    report["evaluated_cells"].append(current)
                    if error is None:
                        report["values"][current] = value
                    else:
                        report["diagnostics"].append(_diagnostic(error, current))
            if budget.exhausted:
                return report
            ready = _advance_ready(ready, reverse, remaining, finished)
        for current in sorted(selected - finished):
            report["diagnostics"].append(_diagnostic(ToolkitError("dependency_cycle", "cell is part of, or depends on, a circular reference"), current))
        _collect_named_outputs(model, report)
        trace["ended_early"] = False
        trace["scalar_base"] = not report["diagnostics"] and not any(
            isinstance(value, dict) and "rows" in value for value in report["values"].values()
        )
        return report
    finally:
        if executor is not None:
            executor.shutdown(wait=True)
        report["evaluated_cells"].sort()
        report["diagnostics"].sort(key=lambda item: (item.get("sheet", ""), item.get("address", ""), item["code"], item["message"]))


class Session:
    """Thread-safe transient Python session; snapshots are detached JSON data.

    The revision is a counter on the session, not a field of the document. A
    legacy ``revision`` key in ``model_json`` seeds it; an explicit ``revision``
    argument wins; without either it starts at 0. No snapshot carries the key.
    """

    def __init__(self, model_json: str, names_json: str | None = None, *, revision: int | None = None):
        """``names_json`` is the workbook's defined-name table (read-only): a
        JSON array of ``{name, sheet, formula, hidden}``."""
        if revision is not None and (type(revision) is not int or not 0 <= revision <= _UINT64_MAX):
            _fail("invalid_request", "revision must be an unsigned 64-bit integer")
        self._model, legacy = _read_document(_decode(model_json))
        self._revision = legacy if revision is None else revision
        self._names = _names(names_json)
        self._published: dict | None = None
        self._plan: _Plan | None = None
        self._scalar_base = False
        self._dirty: set[str] = set()
        # Cells whose value or formula this session (or the one it was forked
        # from) wrote; calculation-report.v2 reports them as "authored".
        self._authored: set[str] = set()
        self._lock = RLock()
        self._utc_offset_minutes = 0

    @property
    def utc_offset_minutes(self) -> int:
        """The session's offset from UTC for NOW and TODAY (default 0, UTC)."""
        return self._utc_offset_minutes

    @utc_offset_minutes.setter
    def utc_offset_minutes(self, minutes: int) -> None:
        try:
            check_offset(minutes)
        except ValueError as error:
            _fail("invalid_request", str(error))
        with self._lock:
            self._utc_offset_minutes = minutes

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    def snapshot(self) -> str:
        with self._lock:
            return _encode(self._model)

    def snapshot_with_revision(self) -> tuple[str, int]:
        """The document and the revision it was read at, under one lock."""
        with self._lock:
            return _encode(self._model), self._revision

    def fork(self) -> Session:
        """Fork the immutable snapshot at this revision, without a published pass."""
        fork = object.__new__(Session)
        with self._lock:
            fork._model = self._model
            fork._plan = self._plan
            fork._revision = self._revision
            fork._authored = set(self._authored)
            fork._utc_offset_minutes = self._utc_offset_minutes
        fork._names = self._names
        fork._published = None
        fork._scalar_base = False
        fork._dirty = set()
        fork._lock = RLock()
        return fork

    def apply(self, edits_json: str, expected_revision: int | None = None) -> int:
        edits = _decode(edits_json)
        if not isinstance(edits, list):
            _fail("invalid_edit", "edit batch must be an array")
        if len(edits) > MAX_EDIT_BATCH:
            _fail("resource_limit", "edit batch exceeds 10000 edits")
        if expected_revision is not None and (type(expected_revision) is not int or not 0 <= expected_revision <= _UINT64_MAX):
            _fail("revision_conflict", "expected revision must be an unsigned 64-bit integer")
        with self._lock:
            if expected_revision is not None and expected_revision != self._revision:
                _fail("revision_conflict", f"expected revision does not match {self._revision}")
            if not edits:
                return self._revision
            # Copy just the modified sheet maps and cells. A fork or a pass
            # running without this lock can still read the old version.
            sheets = {sheet["name"]: sheet.copy() for sheet in self._model["sheets"]}
            candidate = dict(self._model, sheets=list(sheets.values()))
            copied_sheets: set[str] = set()
            changed, authored = {}, set()
            plan = self._plan
            for edit in edits:
                _object(edit, {"sheet", "address", "value", "formula", "style"})
                has_value, has_formula, has_style = "value" in edit, edit.get("formula") is not None, edit.get("style") is not None
                if has_value and has_formula or not (has_value or has_formula or has_style):
                    _fail("invalid_edit", "edit requires one value or formula, optionally a style, or a style alone")
                target = _resolve(candidate, edit.get("sheet"), edit.get("address"))
                if target in changed:
                    _fail("invalid_edit", "a batch may edit each cell only once")
                if has_value or has_formula:
                    authored.add(target)
                sheet, address = target.rsplit("!", 1)
                if sheet not in copied_sheets:
                    sheets[sheet]["cells"] = sheets[sheet]["cells"].copy()
                    copied_sheets.add(sheet)
                cells = sheets[sheet]["cells"]
                if address not in cells or has_formula or "formula" in cells[address]:
                    plan = None
                cell = cells.get(address, {"value": None}).copy()
                cells[address] = changed[target] = cell
                if cell.get("blocked_reason") is not None:
                    _fail("unsupported_edit", f"{target} contains preserved-only content")
                if has_value:
                    cell["value"] = _scalar(edit["value"])
                    cell.pop("formula", None)
                    cell.pop("cached_value", None)
                if has_formula:
                    formula = _string(edit["formula"], "formula")
                    _formula_analysis(formula, None if self._names is None else self._names.scope(sheet))
                    cell["formula"], cell["value"] = formula, None
                    cell.pop("cached_value", None)
                if has_style:
                    cell["style"] = _style(edit["style"])
            same_topology = plan is not None
            if plan is None:
                candidate = _normalize_model(candidate)
                plan = _Plan.build(candidate, self._names)
            else:
                plan = plan.with_literals(candidate, changed)
            if self._revision == _UINT64_MAX:
                _fail("resource_limit", "revision counter exhausted")
            self._model = candidate
            self._scalar_base = self._scalar_base and same_topology
            self._plan = plan
            self._revision += 1
            self._dirty.update(changed)
            self._authored.update(authored)
            return self._revision

    def set_inputs(self, inputs_json: str, expected_revision: int | None = None) -> int:
        values = _decode(inputs_json)
        if expected_revision is not None and (type(expected_revision) is not int or not 0 <= expected_revision <= _UINT64_MAX):
            _fail("revision_conflict", "expected revision must be an unsigned 64-bit integer")
        with self._lock:
            if expected_revision is not None and expected_revision != self._revision:
                _fail("revision_conflict", "model revision conflict")
            cells = self._plan.graph.cells if self._plan is not None else None
            edits = _input_edits(self._model, values, cells=cells)
            return self.apply(_encode(edits), expected_revision=self._revision)

    def _pass(self, workers: int, context: CalcContext | None) -> dict:
        """Run one pass over a coherent read and publish it if it may be.

        A pass is published only when it completed and the session is still at
        the revision it read. A pass that ended early (a graph-level refusal or
        an exhausted result budget) is returned and not published: the published
        base and the dirty set stay exactly as they were (spec 05, "a failure
        publishes nothing").
        """
        with self._lock:
            model, previous, dirty = self._model, self._published, self._dirty.copy()
            plan, scalar_base = self._plan, self._scalar_base
            offset, revision, authored = self._utc_offset_minutes, self._revision, set(self._authored)
        if context is None:
            context = CalcContext.capture(offset)
        trace: dict = {}
        # trace is filled in place; a wrapper that forwards its keyword
        # arguments sees the same dict.
        report = _calculate_document(
            model, workers, previous, dirty, context, self._names, revision=revision,
            trace=trace, plan=plan, scalar_base=scalar_base,
        )
        ended_early = trace.get("ended_early", False)
        with self._lock:
            if self._revision != report["revision"]:
                report["stale"] = True
            elif not ended_early:
                # Reports leave the session only as JSON. Never mutate a
                # published report or a shared cell in a later revision.
                self._published = report
                self._plan = trace["plan"]
                self._scalar_base = trace["scalar_base"]
                self._dirty.clear()
        return {
            "model": model,
            "report": report,
            "base_revision": previous["revision"] if previous is not None else None,
            "context": context,
            "authored": authored,
            "ended_early": ended_early,
            "formulas": trace.get("formulas"),
        }

    def calculate(self, workers: int = 1, context: CalcContext | None = None) -> str:
        """Calculate the current revision; ``context`` pins the clock and seed."""
        return _encode(self._pass(workers, context)["report"])

    def calculate_report(
        self,
        workers: int = 1,
        calc_json: str | None = None,
        *,
        model_version: int | None = None,
        source_fingerprint: str | None = None,
    ) -> str:
        """Calculate the current revision and return a ``calculation-report.v2``.

        ``calc_json`` is a JSON ``{now_ms, utc_offset_minutes, seed}`` pinning
        the clock and seed. It is the same pass and the same publish rule as
        :meth:`calculate`; only the report shape differs.
        """
        context = None
        if calc_json is not None:
            try:
                context = CalcContext.from_dict(_decode(calc_json))
            except ToolkitError:
                raise
            except (ValueError, TypeError, KeyError, AttributeError) as error:
                _fail("invalid_request", f"calc: {error}")
        passed = self._pass(workers, context)
        return _encode(_report_v2(passed, engine="python", model_version=model_version, source_fingerprint=source_fingerprint))


def _report_v2(passed: dict, *, engine: str, model_version: int | None, source_fingerprint: str | None) -> dict:
    """Assemble ``calculation-report.v2`` from one pass (all 18 keys, always).

    A formula cell's result comes only from this pass; a ``cached_value`` in
    the document is never read. A bound output is copied from the pass's
    budgeted outputs, not from its values, so this report materialises no more
    result cells than the legacy report does: a formula output the output
    result budget did not admit is ``not_calculated`` with no result.
    """
    model, report, authored = passed["model"], passed["report"], passed["authored"]
    cells, values, budgeted = _cells(model), report["values"], report["outputs"]

    def located(binding: dict) -> tuple[str, str, str]:
        key = _resolve(model, binding["sheet"], binding["address"])
        sheet, address = key.rsplit("!", 1)
        return key, sheet, address

    inputs = []
    for name in sorted(model["inputs"]):
        key, sheet, address = located(model["inputs"][name])
        inputs.append({"name": name, "sheet": sheet, "address": address, "origin": "authored" if key in authored else None, "value": deepcopy(cells.get(key, {}).get("value"))})
    outputs = []
    for name in sorted(model["outputs"]):
        key, sheet, address = located(model["outputs"][name])
        cell = cells.get(key, {})
        if "formula" in cell:
            origin, result = ("calculated", deepcopy(budgeted[name])) if name in budgeted else ("not_calculated", None)
        else:
            origin = "authored" if key in authored else None
            result = deepcopy(budgeted[name]) if name in budgeted else deepcopy(cell.get("value"))
        outputs.append({"name": name, "sheet": sheet, "address": address, "origin": origin, "result": result})
    # Both counts range over the formula cells in the pass's closure. A pass
    # refused before its graph was built has no closure of its own; it covers
    # no formula it can vouch for, so every formula cell in the document counts
    # as unresolved.
    formulas = passed["formulas"]
    if formulas is None:
        formulas = {key for key, cell in cells.items() if "formula" in cell}
    calculated = sum(1 for key in formulas if key in values)
    return {
        "report_version": 2,
        "stage": "calculate",
        "engine": engine,
        "behavior_profile": "workbook-forge",
        "schema_version": 1,
        "model_version": model_version,
        "source_fingerprint": source_fingerprint,
        "revision": report["revision"],
        "base_revision": passed["base_revision"],
        "calc": passed["context"].to_dict(),
        "inputs": inputs,
        "outputs": outputs,
        "values": report["values"],
        "evaluated_cells": report["evaluated_cells"],
        "stale": report["stale"],
        "diagnostics": report["diagnostics"],
        "calculated_formulas": calculated,
        "unresolved_formulas": len(formulas) - calculated,
    }


def calculate(
    model_json: str,
    workers: int = 1,
    context: CalcContext | None = None,
    *,
    names_json: str | None = None,
) -> str:
    """Calculate a detached model with the independent Python formula engine.

    ``context`` pins the clock and seed of volatile functions; without one the
    pass captures its own (see :meth:`CalcContext.capture`). ``names_json`` is
    the workbook's defined-name table, the same JSON array a session takes.
    Without it, a name in a formula is refused as unsupported. A stateless
    call has no session: the report's ``revision`` echoes a legacy ``revision``
    key in the document, and is 0 without one.
    """
    model, revision = _read_document(_decode(model_json))
    return _encode(_calculate_document(model, workers, context=context, names=_names(names_json), revision=revision))


def _names(names_json: str | None) -> DefinedNames | None:
    if names_json is None:
        return None
    try:
        return DefinedNames.from_json(_decode(names_json))
    except ValueError as error:
        _fail("invalid_model", str(error))


def inspect(model_json: str, names_json: str | None = None) -> str:
    """Inspect structure and unsupported features without evaluating formulas."""
    model, revision = _read_document(_decode(model_json))
    try:
        graph = _Graph.build(model, _names(names_json))
    except ToolkitError as error:
        return _encode({"revision": revision, "diagnostics": [_diagnostic(error)]})
    reported = {
        current: sorted(graph.expanded_deps(current))
        for current in graph.dependencies
    }
    # Placeholder nodes for expanded range members so agent closure walks match
    # the pre-compact-range dependency lists.
    for current, deps in list(reported.items()):
        for dep in deps:
            reported.setdefault(dep, [])
    return _encode({"revision": revision, "sheets": [{"id": sheet["id"], "name": sheet["name"], "populated_cells": len(sheet["cells"])} for sheet in model["sheets"]], "dependencies": {current: deps for current, deps in sorted(reported.items())}, "diagnostics": [_diagnostic(error, current) for current, error in sorted(graph.errors.items())], "inputs": model["inputs"], "outputs": model["outputs"]})


def analyze_formula(formula: str) -> str:
    return _encode(_analyze_formula(formula))


def scenario() -> str:
    """Construct the two-sheet operating planner entirely in Python."""
    header = {"bold": True, "font_color": "FFFFFF", "fill_color": "19324D"}
    money = {"number_format": "$#,##0.00;[Red]($#,##0.00)"}
    assumptions = {"id": "Assumptions", "name": "Assumptions", "cells": {}, "column_widths": {"A": 26, "B": 18}}
    forecast = {"id": "Forecast", "name": "Forecast", "cells": {}, "column_widths": {**{column: 20 for column in "ABCDEF"}, "G": 32}}
    for row, label, value in [(1, "Unit price", 20), (2, "Unit variable cost", 8), (3, "Fixed cost per period", 1000)]:
        assumptions["cells"][f"A{row}"] = {"value": label}
        assumptions["cells"][f"B{row}"] = {"value": value, "style": {**money, "fill_color": "E8F2FF"}}
    for column, label in zip("ABCDEF", ["Period", "Quantity", "Revenue", "Variable costs", "Profit", "Summary outputs"]):
        forecast["cells"][f"{column}1"] = {"value": label, "style": header.copy()}
    for row, quantity in [(2, 100), (3, 120), (4, 150)]:
        forecast["cells"][f"A{row}"] = {"value": f"Period {row - 1}"}
        forecast["cells"][f"B{row}"] = {"value": quantity}
        for column, source in [("C", "=B2*Assumptions!$B$1"), ("D", "=B2*Assumptions!$B$2"), ("E", "=C2-D2-Assumptions!$B$3")]:
            forecast["cells"][f"{column}{row}"] = {"value": None, "formula": copy_formula(source, row - 2, 0), "style": money.copy()}
    forecast["cells"].update({"F2": {"value": None, "formula": "=SUM(C2:C4)", "style": money.copy()}, "F3": {"value": None, "formula": "=SUM(E2:E4)", "style": money.copy()}, "F4": {"value": None, "formula": "=IF(Assumptions!B1>Assumptions!B2,Assumptions!B3/(Assumptions!B1-Assumptions!B2),NA())", "style": {"number_format": "0.00"}}})
    for address, label in [("G2", "Total revenue"), ("G3", "Total profit"), ("G4", "Break-even units per period")]:
        forecast["cells"][address] = {"value": label}
    model = {"schema_version": 1, "sheets": [assumptions, forecast], "inputs": {name: {"sheet": "Assumptions", "address": f"B{row}", "kind": "number", "required": True, "min": 0} for name, row in [("unit_price", 1), ("unit_cost", 2), ("fixed_cost", 3)]}, "outputs": {name: {"sheet": "Forecast", "address": address} for name, address in [("revenue", "F2"), ("profit", "F3"), ("break_even_units", "F4")]}}
    return _encode(_normalize_model(model))
