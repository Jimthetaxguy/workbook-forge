"""Versioned multi-cell source compiler with independent generated runtimes.

Only the bounded constructor dialect is importable. Formula source lives in
executable expressions, never in an opaque workbook/manifest restoration field.

Profile templates are stored as ``source_runtime_v2`` plus successive unified
diffs (``source_runtime_v{N}.{py,rs}.udiff``). :func:`template` applies those
diffs so each profile still embeds one self-contained stdlib program; the
assembled text is byte-identical to the former full ``v3``–``v11`` files.
"""
from __future__ import annotations

import ast
import copy
from dataclasses import dataclass
import heapq
import io
import json
import math
from functools import lru_cache
from pathlib import Path
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from . import ErrorValue
from .expressions import CellReference, parse_expression
from .source_contract import MAX_ARTIFACT_BYTES, SourceDiagnostic, manifest_bytes
from .source_package import MAIN, check_fidelity
from .source_process import run_validated_source
from .toolkit import WorkbookModel
from .xlsx import export_xlsx, import_xlsx
from .workbook import WorkbookError

FUNCTIONS_BY_VERSION = {
    2: ("SUM",),
    3: ("SUM", "IF", "IFERROR"),
    4: ("SUM", "IF", "IFERROR"),
    5: ("SUM", "IF", "IFERROR", "AVERAGE"),
    6: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP"),
    7: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS"),
    8: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN"),
    9: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT"),
    10: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10"),
    11: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT"),
    12: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN"),
    13: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP"),
    14: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES"),
    15: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS"),
    16: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC"),
    17: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC", "PI"),
    18: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC", "PI", "COS"),
    19: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC", "PI", "COS", "SIN"),
    20: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC", "PI", "COS", "SIN", "ISNUMBER"),
    21: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC", "PI", "COS", "SIN", "ISNUMBER", "ISTEXT"),
    22: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC", "PI", "COS", "SIN", "ISNUMBER", "ISTEXT", "ISBLANK"),
    23: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC", "PI", "COS", "SIN", "ISNUMBER", "ISTEXT", "ISBLANK", "ISLOGICAL"),
    24: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC", "PI", "COS", "SIN", "ISNUMBER", "ISTEXT", "ISBLANK", "ISLOGICAL"),
    25: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC", "PI", "COS", "SIN", "ISNUMBER", "ISTEXT", "ISBLANK", "ISLOGICAL", "ISNA"),
    26: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC", "PI", "COS", "SIN", "ISNUMBER", "ISTEXT", "ISBLANK", "ISLOGICAL", "ISNA", "ISERR"),
    27: ("SUM", "IF", "IFERROR", "AVERAGE", "XLOOKUP", "ABS", "SIGN", "SQRT", "LOG10", "INT", "LN", "EXP", "DEGREES", "RADIANS", "TRUNC", "PI", "COS", "SIN", "ISNUMBER", "ISTEXT", "ISBLANK", "ISLOGICAL", "ISNA", "ISERR", "ISERROR"),
}
SOURCE_FUNCTIONS = FUNCTIONS_BY_VERSION[27]
SOURCE_PROFILE_VERSIONS = frozenset(FUNCTIONS_BY_VERSION)
MAX_SOURCE_BYTES = MAX_ARTIFACT_BYTES
MAX_EDGES = 100000
ERRORS = {"#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#CALC!", "#NULL!", "#SPILL!"}
LEGACY_ERRORS = ERRORS - {"#NULL!", "#SPILL!"}
COMPARISONS = {"=":"equal", "<>":"not_equal", "<":"less", "<=":"less_equal", ">":"greater", ">=":"greater_equal"}
OPS = {"+": "add", "-": "sub", "*": "mul", "/": "div"}


@dataclass(frozen=True)
class Node:
    kind: str
    value: object = None
    args: tuple[Node, ...] = ()


@dataclass(frozen=True)
class Program:
    sheet: str
    defaults: dict[str, Node]
    formulas: dict[str, Node]
    sheets: tuple[str, ...] = ()
    version: int = 2


def fail(code, message):
    raise SourceDiagnostic(code, message)


def finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(float(value))
    except OverflowError:
        return False


def scalar(value):
    if value is None:
        return Node("blank")
    if type(value) is bool:
        return Node("boolean", value)
    if finite(value):
        return Node("num", float(value))
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeError as error:
            raise SourceDiagnostic("invalid_input", "text input must be valid UTF-8") from error
        return Node("text_hex", value)
    if isinstance(value, dict) and isinstance(value.get("error"), str) and value["error"] in ERRORS and set(value) <= {"error", "message"}:
        return Node("error", value["error"])
    fail("invalid_input", "expected a finite scalar number, text, Boolean, blank or typed Excel error")


def scalar_value(node):
    if node.kind == "blank":
        return None
    if node.kind == "error":
        return {"error": node.value}
    return node.value


def sheet_prefix(name):
    return "'" + name.replace("'", "''") + "'!"


def split_reference(value, sheet, sheets=()):
    name, address = sheet, value
    if "!" in value:
        prefix, address = value.rsplit("!", 1)
        name = prefix[1:-1].replace("''", "'") if prefix.startswith("'") and prefix.endswith("'") else prefix
    if sheets:
        names = {item.lower():item for item in sheets}
        if name.lower() not in names:
            fail("unsupported_reference", "reference sheet is absent; external/3D bindings are not enabled")
        name = names[name.lower()]
    elif name != sheet:
        fail("unsupported_reference", "cross-sheet references require source profile v3")
    try:
        return name, CellReference.parse(address)
    except ValueError as error:
        raise SourceDiagnostic("invalid_reference", str(error)) from error


def key(value, sheet, sheets=()):
    name, ref = split_reference(value, sheet, sheets)
    return (sheet_prefix(name) if sheets else "") + CellReference(ref.row, ref.column).render()


def range_keys(value, sheet, sheets=()):
    try:
        first, last = value.split(":")
    except ValueError as error:
        raise SourceDiagnostic("invalid_reference", "range needs exactly two endpoints") from error
    name, a = split_reference(first, sheet, sheets)
    end_name, b = split_reference(last, name, sheets)
    if name != end_name:
        fail("unsupported_reference", "3D range endpoints are not enabled")
    size = (abs(a.row-b.row)+1) * (abs(a.column-b.column)+1)
    if size > MAX_EDGES:
        fail("resource_limit", "range exceeds the existing 100000-cell budget")
    return [(sheet_prefix(name) if sheets else "") + CellReference(row, column).render()
            for row in range(min(a.row, b.row), max(a.row, b.row)+1)
            for column in range(min(a.column, b.column), max(a.column, b.column)+1)]


def cell_sheet(address, program):
    return split_reference(address, program.sheet, program.sheets)[0]


def xlookup_vector_length(node, context, program):
    """Return the size of a scalar cell reference or one-dimensional range."""
    if node.kind == "reference":
        split_reference(node.value, context, program.sheets)
        return 1
    if node.kind != "range_ref":
        fail("unsupported_shape", "XLOOKUP arrays must be direct cell references or ranges")
    try:
        first, last = node.value.split(":")
    except ValueError as error:
        raise SourceDiagnostic("invalid_reference", "XLOOKUP range needs two endpoints") from error
    first_sheet, start = split_reference(first, context, program.sheets)
    last_sheet, end = split_reference(last, first_sheet, program.sheets)
    if first_sheet != last_sheet:
        fail("unsupported_reference", "XLOOKUP arrays cannot span multiple worksheets")
    if start.row != end.row and start.column != end.column:
        fail("unsupported_shape", "XLOOKUP arrays must be one-dimensional; 2D spill is unsupported")
    return abs(start.row - end.row) + abs(start.column - end.column) + 1


def validate(program):
    if type(program.version) is not int or program.version not in SOURCE_PROFILE_VERSIONS:
        fail("unsupported_version", "unknown source profile contract")
    identities=list(program.sheets) if isinstance(program.sheets,(list,tuple)) else []
    if any(isinstance(name,str) and any(char in name for char in ("\u0085","\u2028","\u2029")) for name in [program.sheet,*identities]):
        fail("unsupported_reference", "sheet line-boundary characters need a later source dialect")
    if not isinstance(program.sheet, str) or not program.sheet or len(program.sheet.encode("utf-16-le"))//2 > 31:
        fail("invalid_reference", "invalid worksheet name")
    try:
        WorkbookModel(sheets=list(program.sheets) if program.sheets else [program.sheet])
    except ValueError as error:
        raise SourceDiagnostic("invalid_reference", "invalid worksheet name") from error
    if program.version == 2 and program.sheets:
        fail("unsupported_version", "unknown source profile/sheet contract")
    if program.version >= 3 and (not program.sheets or program.sheet != program.sheets[0]):
        fail("invalid_reference", "profile v3 requires ordered worksheet identities")
    if not isinstance(program.sheets,tuple) or any(not isinstance(name,str) for name in program.sheets):
        fail("invalid_source", "ordered worksheet identities must be a tuple of strings")
    if any(any(ord(c) < 32 for c in name) for name in program.sheets):
        fail("unsupported_reference", "control characters in sheet identities are not enabled")
    if any(node.kind not in {"num", "text_hex", "boolean", "blank", "error"} for node in program.defaults.values()):
        fail("invalid_source", "input defaults must be scalar literals")
    for node in program.defaults.values():
        if program.version == 2 and node.kind == "error" and node.value not in LEGACY_ERRORS:
            fail("unsupported_error", "remaining error values require source profile v3")
        if scalar(scalar_value(node)) != node:
            fail("invalid_source", "invalid default scalar literal")
    if not program.formulas or set(program.defaults) & set(program.formulas):
        fail("invalid_source", "need distinct input and formula cells")
    if len(program.defaults) + len(program.formulas) > MAX_EDGES:
        fail("resource_limit", "workbook exceeds the existing 100000-cell budget")
    for address in program.defaults.keys() | program.formulas.keys():
        if key(address, program.sheet, program.sheets) != address:
            fail("invalid_reference", "cell declarations require canonical A1 addresses")
    dependencies, all_dependencies = {}, {}
    edges = 0
    expanded = 0
    # Addresses only: one validation's sheet identities/reference text are fixed.
    # Never retain values or this cache across calls. Every occurrence below
    # still counts toward expansion limits, including cached occurrences.
    range_expansions = {}
    for address, root in program.formulas.items():
        context = cell_sheet(address, program)
        pending, deps, nodes = [(root, 1, None, None)], set(), 0
        while pending:
            node, depth, parent, parent_index = pending.pop()
            nodes += 1
            if nodes > 256 or depth > 32:
                fail("resource_limit", "source expression exceeds 256 nodes or 32 levels")
            arity = {"num": 0, "text_hex": 0, "boolean": 0, "blank": 0, "error": 0,
                     "reference": 0, "range_ref": 0, "add": 2, "sub": 2, "mul": 2, "div": 2,
                     "neg": 1, "positive": 1, "abs_value": 1, "sign_value": 1, "sqrt_value": 1, "log10_value": 1, "int_value": 1, "ln_value": 1, "exp_value": 1, "degrees_value": 1, "radians_value": 1, "trunc_value": 2, "pi_value": 0, "cos_value": 1, "sin_value": 1, "isnumber_value": 1, "istext_value": 1, "isblank_value": 1, "islogical_value": 1, "isna_value": 1, "iserr_value": 1, "iserror_value": 1, "if_value": 3, "if_error": 2,
                     "xlookup": 6, "missing": 0, **{name:2 for name in COMPARISONS.values()}}
            if node.kind not in {"sum_values","average_values"} and (node.kind not in arity or len(node.args) != arity[node.kind]):
                fail("invalid_source", "invalid expression constructor/arity")
            if program.version < 5 and node.kind == "average_values":
                fail("unsupported_formula", "AVERAGE requires source profile v5")
            if program.version < 6 and node.kind == "xlookup":
                fail("unsupported_formula", "XLOOKUP requires source profile v6")
            if program.version < 7 and node.kind == "abs_value":
                fail("unsupported_formula", "ABS requires source profile v7")
            if program.version < 8 and node.kind == "sign_value":
                fail("unsupported_formula", "SIGN requires source profile v8")
            if program.version < 9 and node.kind == "sqrt_value":
                fail("unsupported_formula", "SQRT requires source profile v9")
            if program.version < 10 and node.kind == "log10_value":
                fail("unsupported_formula", "LOG10 requires source profile v10")
            if program.version < 11 and node.kind == "int_value":
                fail("unsupported_formula", "INT requires source profile v11")
            if program.version < 12 and node.kind == "ln_value":
                fail("unsupported_formula", "LN requires source profile v12")
            if program.version < 13 and node.kind == "exp_value":
                fail("unsupported_formula", "EXP requires source profile v13")
            if program.version < 14 and node.kind == "degrees_value":
                fail("unsupported_formula", "DEGREES requires source profile v14")
            if program.version < 15 and node.kind == "radians_value":
                fail("unsupported_formula", "RADIANS requires source profile v15")
            if program.version < 16 and node.kind == "trunc_value":
                fail("unsupported_formula", "TRUNC requires source profile v16")
            if program.version < 17 and node.kind == "pi_value":
                fail("unsupported_formula", "PI requires source profile v17")
            if program.version < 18 and node.kind == "cos_value":
                fail("unsupported_formula", "COS requires source profile v18")
            if program.version < 19 and node.kind == "sin_value":
                fail("unsupported_formula", "SIN requires source profile v19")
            if program.version < 20 and node.kind == "isnumber_value":
                fail("unsupported_formula", "ISNUMBER requires source profile v20")
            if program.version < 21 and node.kind == "istext_value":
                fail("unsupported_formula", "ISTEXT requires source profile v21")
            if program.version < 22 and node.kind == "isblank_value":
                fail("unsupported_formula", "ISBLANK requires source profile v22")
            if program.version < 23 and node.kind == "islogical_value":
                fail("unsupported_formula", "ISLOGICAL requires source profile v23")
            if program.version < 25 and node.kind == "isna_value":
                fail("unsupported_formula", "ISNA requires source profile v25")
            if program.version < 26 and node.kind == "iserr_value":
                fail("unsupported_formula", "ISERR requires source profile v26")
            if program.version < 27 and node.kind == "iserror_value":
                fail("unsupported_formula", "ISERROR requires source profile v27")
            if node.kind == "missing" and not (
                (parent == "xlookup" and parent_index in {0, 3, 4, 5})
                or (parent == "trunc_value" and parent_index == 1)
            ):
                fail("unsupported_formula", "omitted arguments are supported only in XLOOKUP optional positions or TRUNC num_digits")
            if node.kind == "xlookup":
                args = node.args
                if args[1].kind not in {"reference", "range_ref"} or args[2].kind not in {"reference", "range_ref"}:
                    fail("unsupported_shape", "XLOOKUP lookup_array and return_array must be direct cell references or ranges")
                if any(args[index].kind == "range_ref" for index in (0, 3, 4, 5)):
                    fail("unsupported_shape", "XLOOKUP lookup_value, fallback and modes must be scalar")
                lookup_size = xlookup_vector_length(args[1], context, program)
                return_size = xlookup_vector_length(args[2], context, program)
                if lookup_size != return_size:
                    fail("unsupported_shape", "XLOOKUP lookup_array and return_array must have equal size")
            if node.kind == "average_values" and not node.args:
                fail("unsupported_formula", "AVERAGE requires at least one argument")
            if program.version < 4 and node.kind in COMPARISONS.values():
                fail("unsupported_formula", "comparison constructors require source profile v4")
            if program.version == 2 and node.kind in {"if_value", "if_error"}:
                fail("unsupported_formula", "lazy selections require source profile v3")
            if program.version == 2 and node.kind == "error" and node.value in {"#NULL!", "#SPILL!"}:
                fail("unsupported_error", "remaining error literals require source profile v3")
            if node.kind == "num" and not finite(node.value) or node.kind == "boolean" and type(node.value) is not bool:
                fail("invalid_source", "invalid numeric/Boolean literal")
            if node.kind == "error" and (not isinstance(node.value, str) or node.value not in ERRORS):
                fail("invalid_source", "unknown Excel error code")
            if node.kind == "blank":
                fail("unsupported_formula", "blank defaults/references are supported; an executable blank literal has no reversible formula syntax")
            if node.kind == "text_hex":
                if not isinstance(node.value, str):
                    fail("invalid_source", "text literal required")
                try:
                    node.value.encode("utf-8")
                except UnicodeError as error:
                    raise SourceDiagnostic("invalid_source", "invalid UTF-8 text") from error
            if node.kind == "reference":
                deps.add(key(node.value, context, program.sheets))
            if node.kind == "range_ref":
                if parent not in {"sum_values", "average_values"} and not (parent == "xlookup" and parent_index in {1,2}):
                    fail("unsupported_shape", "range expressions are supported as SUM/AVERAGE or XLOOKUP array arguments")
                cache_key = (context, node.value) if isinstance(node.value, str) else None
                if cache_key is not None and cache_key in range_expansions:
                    members = range_expansions[cache_key]
                else:
                    members = tuple(range_keys(node.value, context, program.sheets))
                    if cache_key is not None:
                        range_expansions[cache_key] = members
                expanded += len(members)
                if expanded > MAX_EDGES:
                    fail("resource_limit", "repeated range expansion exceeds the existing 100000-cell budget")
                deps.update(members)
            if node.kind in {"sum_values","average_values"} and len(node.args) > 255:
                fail("resource_limit", "aggregate exceeds 255 arguments")
            pending.extend((child, depth+1, node.kind, index) for index, child in enumerate(node.args))
        edges += len(deps)
        if edges > MAX_EDGES:
            fail("resource_limit", "source graph exceeds the existing 100000-edge budget")
        all_dependencies[address] = deps
        dependencies[address] = deps & program.formulas.keys()
    remaining = {cell: len(deps) for cell, deps in dependencies.items()}
    reverse = {cell: [] for cell in dependencies}
    for cell, deps in dependencies.items():
        for dep in deps:
            reverse[dep].append(cell)
    ready = [cell for cell, count in remaining.items() if not count]
    heapq.heapify(ready)
    order, depths = [], {}
    while ready:
        cell = heapq.heappop(ready)
        order.append(cell)
        depths[cell] = 1 + max((depths[dep] for dep in dependencies[cell]), default=0)
        if depths[cell] > 96:
            fail("resource_limit", "source dependency depth exceeds 96")
        for dependent in reverse[cell]:
            remaining[dependent] -= 1
            if not remaining[dependent]:
                heapq.heappush(ready, dependent)
    if len(order) != len(dependencies):
        fail("cycle", "circular references require an explicit iterative-calculation contract")
    return {cell: sorted(deps) for cell, deps in all_dependencies.items()}


def from_excel(node, sheet, depth=1, version=2):
    if depth > 32:
        fail("resource_limit", "source expression exceeds 32 levels")
    def children():
        return tuple(from_excel(child, sheet, depth+1, version) for child in node.children)
    if node.kind == "missing":
        return Node("missing")
    if node.kind == "number":
        value = float(node.value)
        if not math.isfinite(value):
            fail("unsupported_numeric_domain", "nonfinite literal")
        return Node("num", value)
    if node.kind == "literal":
        return scalar({"error": node.value.code} if isinstance(node.value, ErrorValue) else node.value)
    if node.kind in {"cell", "range"}:
        *addresses, named_sheet = node.value
        if version == 2 and named_sheet is not None and named_sheet != sheet:
            fail("unsupported_reference", "cross-sheet references need a later source profile")
        prefix = sheet_prefix(named_sheet) if named_sheet is not None else ""
        return Node("reference" if node.kind == "cell" else "range_ref", prefix + ":".join(addresses))
    if node.kind == "binary" and node.value in OPS:
        return Node(OPS[node.value], args=children())
    if version >= 4 and node.kind == "binary" and node.value in COMPARISONS:
        return Node(COMPARISONS[node.value],args=children())
    if node.kind == "unary" and node.value in {"+", "-"}:
        return Node("positive" if node.value == "+" else "neg", args=children())
    if node.kind == "call" and node.value.upper() == "AVERAGE" and version < 5:
        fail("unsupported_formula", "AVERAGE requires source profile v5")
    if node.kind == "call" and node.value.upper() == "XLOOKUP" and version < 6:
        fail("unsupported_formula", "XLOOKUP requires source profile v6")
    if node.kind == "call" and node.value.upper() == "ABS" and version < 7:
        fail("unsupported_formula", "ABS requires source profile v7")
    if node.kind == "call" and node.value.upper() == "SIGN" and version < 8:
        fail("unsupported_formula", "SIGN requires source profile v8")
    if node.kind == "call" and node.value.upper() == "SQRT" and version < 9:
        fail("unsupported_formula", "SQRT requires source profile v9")
    if node.kind == "call" and node.value.upper() == "LOG10" and version < 10:
        fail("unsupported_formula", "LOG10 requires source profile v10")
    if node.kind == "call" and node.value.upper() == "INT" and version < 11:
        fail("unsupported_formula", "INT requires source profile v11")
    if node.kind == "call" and node.value.upper() == "LN" and version < 12:
        fail("unsupported_formula", "LN requires source profile v12")
    if node.kind == "call" and node.value.upper() == "EXP" and version < 13:
        fail("unsupported_formula", "EXP requires source profile v13")
    if node.kind == "call" and node.value.upper() == "DEGREES" and version < 14:
        fail("unsupported_formula", "DEGREES requires source profile v14")
    if node.kind == "call" and node.value.upper() == "RADIANS" and version < 15:
        fail("unsupported_formula", "RADIANS requires source profile v15")
    if node.kind == "call" and node.value.upper() == "TRUNC" and version < 16:
        fail("unsupported_formula", "TRUNC requires source profile v16")
    if node.kind == "call" and node.value.upper() == "PI" and version < 17:
        fail("unsupported_formula", "PI requires source profile v17")
    if node.kind == "call" and node.value.upper() == "COS" and version < 18:
        fail("unsupported_formula", "COS requires source profile v18")
    if node.kind == "call" and node.value.upper() == "SIN" and version < 19:
        fail("unsupported_formula", "SIN requires source profile v19")
    if node.kind == "call" and node.value.upper() == "ISNUMBER" and version < 20:
        fail("unsupported_formula", "ISNUMBER requires source profile v20")
    if node.kind == "call" and node.value.upper() == "ISTEXT" and version < 21:
        fail("unsupported_formula", "ISTEXT requires source profile v21")
    if node.kind == "call" and node.value.upper() == "ISBLANK" and version < 22:
        fail("unsupported_formula", "ISBLANK requires source profile v22")
    if node.kind == "call" and node.value.upper() == "ISLOGICAL" and version < 23:
        fail("unsupported_formula", "ISLOGICAL requires source profile v23")
    if node.kind == "call" and node.value.upper() == "ISNA" and version < 25:
        fail("unsupported_formula", "ISNA requires source profile v25")
    if node.kind == "call" and node.value.upper() == "ISERR" and version < 26:
        fail("unsupported_formula", "ISERR requires source profile v26")
    if node.kind == "call" and node.value.upper() == "ISERROR" and version < 27:
        fail("unsupported_formula", "ISERROR requires source profile v27")
    if node.kind == "call" and node.value.upper() in FUNCTIONS_BY_VERSION.get(version, ()):
        name = node.value.upper()
        if name == "SUM":
            return Node("sum_values", args=children())
        if name == "AVERAGE":
            return Node("average_values", args=children())
        if name == "ABS":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "ABS requires exactly one argument")
            return Node("abs_value", args=args)
        if name == "SIGN":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "SIGN requires exactly one argument")
            return Node("sign_value", args=args)
        if name == "SQRT":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "SQRT requires exactly one argument")
            return Node("sqrt_value", args=args)
        if name == "LOG10":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "LOG10 requires exactly one argument")
            return Node("log10_value", args=args)
        if name == "INT":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "INT requires exactly one argument")
            return Node("int_value", args=args)
        if name == "LN":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "LN requires exactly one argument")
            return Node("ln_value", args=args)
        if name == "EXP":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "EXP requires exactly one argument")
            return Node("exp_value", args=args)
        if name == "DEGREES":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "DEGREES requires exactly one argument")
            return Node("degrees_value", args=args)
        if name == "RADIANS":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "RADIANS requires exactly one argument")
            return Node("radians_value", args=args)
        if name == "TRUNC":
            args = children()
            if not 1 <= len(args) <= 2:
                fail("unsupported_formula", "TRUNC requires one or two arguments")
            if len(args) == 1:
                args = (*args, Node("missing"))
            return Node("trunc_value", args=args)
        if name == "PI":
            args = children()
            if len(args) != 0:
                fail("unsupported_formula", "PI requires no arguments")
            return Node("pi_value")
        if name == "COS":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "COS requires exactly one argument")
            return Node("cos_value", args=args)
        if name == "SIN":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "SIN requires exactly one argument")
            return Node("sin_value", args=args)
        if name == "ISNUMBER":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "ISNUMBER requires exactly one argument")
            return Node("isnumber_value", args=args)
        if name == "ISTEXT":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "ISTEXT requires exactly one argument")
            return Node("istext_value", args=args)
        if name == "ISBLANK":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "ISBLANK requires exactly one argument")
            return Node("isblank_value", args=args)
        if name == "ISLOGICAL":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "ISLOGICAL requires exactly one argument")
            return Node("islogical_value", args=args)
        if name == "ISNA":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "ISNA requires exactly one argument")
            return Node("isna_value", args=args)
        if name == "ISERR":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "ISERR requires exactly one argument")
            return Node("iserr_value", args=args)
        if name == "ISERROR":
            args = children()
            if len(args) != 1:
                fail("unsupported_formula", "ISERROR requires exactly one argument")
            return Node("iserror_value", args=args)
        if name == "XLOOKUP":
            args = children()
            if not 3 <= len(args) <= 6:
                fail("unsupported_formula", "XLOOKUP requires three through six positional arguments")
            return Node("xlookup", args=(*args, *(Node("missing") for _ in range(6-len(args)))))
        if version >= 3:
            args = children()
            if name == "IF" and len(args) in {2,3}:
                return Node("if_value", args=args if len(args)==3 else (*args, Node("boolean",False)))
            if name == "IFERROR" and len(args)==2:
                return Node("if_error", args=args)
            fail("unsupported_formula", "invalid lazy selection arity")
    fail("unsupported_formula", f"source profile v{version} cannot lower {node.kind}:{node.value}")


def quote(value):
    return json.dumps(value, ensure_ascii=False)


def render(node, language):
    if node.kind == "num":
        return f"num({repr(float(node.value))})"
    if node.kind == "text_hex":
        return f'text_hex("{node.value.encode("utf-8").hex()}")'
    if node.kind == "boolean":
        value = str(node.value) if language == "python" else str(node.value).lower()
        return f"boolean({value})"
    if node.kind == "blank":
        return "blank()"
    if node.kind == "error":
        return f"error({quote(node.value)})"
    if node.kind in {"reference", "range_ref"}:
        return f"{node.kind}(e, {quote(node.value)})"
    if node.kind in {"if_value", "if_error"}:
        head = render(node.args[0], language)
        branches = [render(child, language) for child in node.args[1:]]
        closures = [f"lambda e: {branch}" if language == "python" else f"|e| {branch}" for branch in branches]
        return f"{node.kind}({head}, e, " + ", ".join(closures) + ")"
    if node.kind == "xlookup":
        lookup, lookup_array, return_array, fallback, match_mode, search_mode = node.args
        fallback_body = render(fallback, language)
        fallback_closure = (
            f"lambda e: {fallback_body}" if language == "python" else f"|e| {fallback_body}"
        )
        arguments = [lookup, lookup_array, return_array, match_mode, search_mode]
        rendered = [render(argument, language) for argument in arguments]
        return (
            f"xlookup({rendered[0]}, {rendered[1]}, {rendered[2]}, e, "
            f"{fallback_closure}, {rendered[3]}, {rendered[4]})"
        )
    arguments = ", ".join(render(child, language) for child in node.args)
    if node.kind in {"sum_values","average_values"}:
        return f"{node.kind}({'vec!' if language == 'rust' else ''}[{arguments}])"
    return f"{node.kind}({arguments})"


_UDIFF_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _apply_udiff(base: str, udiff: str) -> str:
    """Apply one unified diff produced for these runtime templates.

    Only context (`` ``), deletion (``-``), and insertion (``+``) lines are
    accepted. Hunks must be in order and match the base text exactly; there is
    no fuzz factor, so a stale diff fails loudly instead of corrupting a
    profile.
    """
    if not udiff.strip():
        return base
    base_lines = base.splitlines(True)
    lines = udiff.splitlines(True)
    index = 0
    while index < len(lines) and (lines[index].startswith("---") or lines[index].startswith("+++")):
        index += 1
    output: list[str] = []
    cursor = 0
    while index < len(lines):
        match = _UDIFF_HUNK.match(lines[index])
        if match is None:
            raise ValueError(f"source runtime diff: expected hunk header, got {lines[index]!r}")
        old_start = int(match.group(1))
        old_pos = 0 if old_start == 0 else old_start - 1
        index += 1
        if old_pos < cursor:
            raise ValueError("source runtime diff: hunks out of order or overlapping")
        output.extend(base_lines[cursor:old_pos])
        cursor = old_pos
        while index < len(lines) and not lines[index].startswith("@@"):
            line = lines[index]
            if line.startswith(" "):
                expected = line[1:]
                if cursor >= len(base_lines) or base_lines[cursor] != expected:
                    raise ValueError(f"source runtime diff: context mismatch at line {cursor + 1}")
                output.append(base_lines[cursor])
                cursor += 1
            elif line.startswith("-"):
                expected = line[1:]
                if cursor >= len(base_lines) or base_lines[cursor] != expected:
                    raise ValueError(f"source runtime diff: deletion mismatch at line {cursor + 1}")
                cursor += 1
            elif line.startswith("+"):
                output.append(line[1:])
            elif line.startswith("\\"):
                pass
            else:
                raise ValueError(f"source runtime diff: unexpected line {line!r}")
            index += 1
    output.extend(base_lines[cursor:])
    return "".join(output)


@lru_cache(maxsize=16)
def template(language, version=2):
    """Return the embedded runtime text for one language and profile version.

    The returned string is the full self-contained program header that
    generated scaffolds start with. Callers may rely on exact bytes for
    ``startswith`` version detection and regeneration checks.
    """
    if language not in {"python", "rust"}:
        fail("unsupported_language", "source profile requires Rust or Python")
    if type(version) is not int or version not in SOURCE_PROFILE_VERSIONS:
        fail("unsupported_version", "unknown source runtime profile")
    extension = "py" if language == "python" else "rs"
    here = Path(__file__).resolve().parent
    text = (here / f"source_runtime_v2.{extension}").read_text(encoding="utf-8")
    for step in range(3, version + 1):
        diff_path = here / f"source_runtime_v{step}.{extension}.udiff"
        try:
            text = _apply_udiff(text, diff_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            fail("unsupported_version", f"source runtime profile {step} is incomplete: {error}")
    return text



def generate(program, language):
    validate(program)
    marker = "#" if language == "python" else "//"
    version = program.version
    identity = program.sheet if version == 2 else json.dumps(program.sheets,ensure_ascii=False)
    header = template(language,version) + f"\n{marker} WFG{version} SHEET {identity.encode().hex()}\n{marker} WFG{version} DEFAULTS\n"
    if language == "python":
        defaults = "DEFAULTS = {\n" + "".join(f"    {quote(k)}: {render(v, language)},\n" for k,v in sorted(program.defaults.items())) + "}\n"
        formulas = "FORMULAS = {\n" + "".join(f"    {quote(k)}: lambda e: {render(v, language)},\n" for k,v in sorted(program.formulas.items())) + "}\n"
        tail = 'if __name__ == "__main__":\n    run(DEFAULTS, FORMULAS)\n'
    else:
        defaults = "fn default_values() -> BTreeMap<String,V> {\n    BTreeMap::from([\n" + "".join(f"        ({quote(k)}.to_string(), {render(v, language)}),\n" for k,v in sorted(program.defaults.items())) + "    ])\n}\n"
        formulas = "fn formula(key: &str, e: &mut Engine) -> V {\n    match key {\n" + "".join(f"        {quote(k)} => {render(v, language)},\n" for k,v in sorted(program.formulas.items())) + '        _ => panic!("unknown formula"),\n    }\n}\n'
        formulas += "fn formula_keys() -> &'static [&'static str] { &[" + ", ".join(quote(k) for k in sorted(program.formulas)) + "] }\nfn is_formula(key: &str) -> bool { formula_keys().contains(&key) }\n"
        tail = "fn main() { run(default_values()); }\n"
    if version >= 3:
        tail = 'if __name__ == "__main__":\n    run(DEFAULTS, FORMULAS, ' + json.dumps(program.sheets,ensure_ascii=False) + ')\n' if language == "python" else "fn main() { run(default_values(), &[" + ", ".join(quote(name) for name in program.sheets) + "]); }\n"
    source = header + defaults + f"{marker} WFG{version} FORMULAS\n" + formulas + f"{marker} WFG{version} MAIN\n" + tail
    if len(source.encode()) > MAX_SOURCE_BYTES:
        fail("resource_limit", "generated source exceeds 1 MiB")
    return source


def source_node(tree, depth=1):
    if depth > 32 or not isinstance(tree, ast.Call) or not isinstance(tree.func, ast.Name) or tree.keywords:
        fail("unsupported_source", "source must use the bounded constructor dialect")
    name, args = tree.func.id, tree.args
    def literal(index):
        try:
            return ast.literal_eval(args[index])
        except (ValueError, TypeError, IndexError, SyntaxError) as error:
            raise SourceDiagnostic("unsupported_source", "constructor literal required") from error
    if name == "num" and len(args) == 1 and finite(literal(0)):
        return Node(name, float(literal(0)))
    if name == "boolean" and len(args) == 1 and type(literal(0)) is bool:
        return Node(name, literal(0))
    if name == "blank" and not args:
        return Node(name)
    if name == "error" and len(args) == 1 and isinstance(literal(0), str) and literal(0) in ERRORS:
        return Node(name, literal(0))
    if name == "text_hex" and len(args) == 1 and isinstance(literal(0), str):
        try:
            return Node(name, bytes.fromhex(literal(0)).decode("utf-8"))
        except (ValueError, UnicodeError) as error:
            raise SourceDiagnostic("unsupported_source", "valid UTF-8 hex text required") from error
    if name in {"reference", "range_ref"} and len(args) == 2 and isinstance(args[0], ast.Name) and args[0].id == "e" and isinstance(literal(1), str):
        return Node(name, literal(1))
    if name in {"add", "sub", "mul", "div", *COMPARISONS.values()} and len(args) == 2 or name in {"neg", "positive"} and len(args) == 1:
        return Node(name, args=tuple(source_node(child, depth+1) for child in args))
    if name in {"if_value", "if_error"} and len(args) == (4 if name == "if_value" else 3):
        if not isinstance(args[1],ast.Name) or args[1].id != "e":
            fail("unsupported_source", "selection runtime context required")
        branches = []
        for branch in args[2:]:
            if not isinstance(branch,ast.Lambda) or ast.dump(branch.args) != ast.dump(ast.parse("lambda e: 0",mode="eval").body.args):
                fail("unsupported_source", "selection branch requires a single lazy runtime context")
            branches.append(source_node(branch.body,depth+1))
        return Node(name,args=(source_node(args[0],depth+1),*branches))
    if name == "missing" and not args:
        return Node(name)
    if name in {"sum_values","average_values"} and len(args) == 1 and isinstance(args[0], ast.List):
        if len(args[0].elts) > 255:
            fail("resource_limit", "aggregate exceeds 255 arguments")
        return Node(name, args=tuple(source_node(child, depth+1) for child in args[0].elts))
    if name == "abs_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "sign_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "sqrt_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "log10_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "int_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "ln_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "exp_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "degrees_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "radians_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "trunc_value" and len(args) == 2:
        return Node(name, args=(source_node(args[0], depth+1), source_node(args[1], depth+1)))
    if name == "pi_value" and len(args) == 0:
        return Node(name)
    if name == "cos_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "sin_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "isnumber_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "istext_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "isblank_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "islogical_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "isna_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "iserr_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "iserror_value" and len(args) == 1:
        return Node(name, args=(source_node(args[0], depth+1),))
    if name == "xlookup" and len(args) == 7:
        if not isinstance(args[3], ast.Name) or args[3].id != "e":
            fail("unsupported_source", "XLOOKUP runtime context required")
        fallback = args[4]
        if not isinstance(fallback, ast.Lambda) or ast.dump(fallback.args) != ast.dump(ast.parse("lambda e: 0",mode="eval").body.args):
            fail("unsupported_source", "XLOOKUP fallback requires a lazy runtime context")
        return Node("xlookup", args=(
            source_node(args[0],depth+1), source_node(args[1],depth+1),
            source_node(args[2],depth+1), source_node(fallback.body,depth+1),
            source_node(args[5],depth+1), source_node(args[6],depth+1),
        ))
    fail("unsupported_source", f"unsupported source constructor: {name}")


def parse_constructor(text):
    try:
        tokens = r'"(?:[^"\\]|\\.)*"|\btrue\b|\bfalse\b|vec!\[|\|e\| '
        replacements = {"true":"True", "false":"False", "vec![":"[", "|e| ":"lambda e: "}
        text = re.sub(tokens,lambda match:replacements.get(match[0],match[0]),text)
        return source_node(ast.parse(text, mode="eval").body)
    except (ValueError, TypeError, OverflowError, SyntaxError, RecursionError) as error:
        if isinstance(error, SourceDiagnostic):
            raise
        raise SourceDiagnostic("unsupported_source", "invalid source expression") from error


def import_source(source, language):
    if len(source.encode()) > MAX_SOURCE_BYTES:
        fail("resource_limit", "source exceeds 1 MiB")
    version = next((version for version in (27,26,25,24,23,22,21,20,19,18,17,16,15,14,13,12,11,10,9,8,7,6,5,4,3,2) if source.startswith(template(language,version))),2)
    prefix = template(language,version)
    if not source.startswith(prefix):
        fail("unsupported_source", "runtime scaffold was changed or has an unknown version")
    marker = "#" if language == "python" else "//"
    try:
        header, rest = source[len(prefix):].split(f"{marker} WFG{version} DEFAULTS\n", 1)
        sheet = bytes.fromhex(header.strip().removeprefix(f"{marker} WFG{version} SHEET ")).decode()
        identities = None if version == 2 else json.loads(sheet)
        if version >= 3 and not isinstance(identities,list):
            fail("invalid_source", "ordered worksheet identity list required")
        sheets = () if version == 2 else tuple(identities)
        if version >= 3:
            if not sheets or not all(isinstance(name,str) for name in sheets):
                fail("invalid_source", "ordered worksheet identities required")
            sheet = sheets[0]
        defaults_block, rest = rest.split(f"{marker} WFG{version} FORMULAS\n", 1)
        formulas_block, _ = rest.split(f"{marker} WFG{version} MAIN\n", 1)
    except (ValueError, UnicodeError, RecursionError) as error:
        if isinstance(error,SourceDiagnostic):
            raise
        raise SourceDiagnostic("unsupported_source", "source sections are incomplete") from error
    defaults, formulas = {}, {}
    for block, target, pattern in [
        (defaults_block, defaults, r'    ("(?:[^"\\]|\\.)*"): (.+),' if language == "python" else r'        \(("(?:[^"\\]|\\.)*")\.to_string\(\), (.+)\),'),
        (formulas_block, formulas, r'    ("(?:[^"\\]|\\.)*"): lambda e: (.+),' if language == "python" else r'        ("(?:[^"\\]|\\.)*") => (.+),'),
    ]:
        for line in block.splitlines():
            match = re.fullmatch(pattern, line)
            if match:
                address = json.loads(match[1])
                if address in target:
                    fail("invalid_source", "duplicate cell declaration")
                target[address] = parse_constructor(match[2])
    if any(node.kind not in {"num", "text_hex", "boolean", "blank", "error"} for node in defaults.values()):
        fail("unsupported_source", "input defaults must be typed scalar literals")
    program = Program(sheet, defaults, formulas, sheets, version)
    if generate(program, language) != source:
        fail("unsupported_source", "noncanonical edits outside source expressions/default values")
    return program


def translate(source, origin, destination):
    return generate(import_source(source, origin), destination)


def bounded_package(path):
    """Read a source-profile package before any decompression/import work."""
    with Path(path).open("rb") as stream:
        packed=stream.read(MAX_SOURCE_BYTES+1)
    if len(packed)>MAX_SOURCE_BYTES:
        fail("resource_limit", "source package exceeds the existing 1 MiB budget")
    with zipfile.ZipFile(io.BytesIO(packed)) as archive:
        entries=archive.infolist()
        if len({entry.filename for entry in entries})!=len(entries):
            fail("unsupported_fidelity", "duplicate OOXML package parts are ambiguous")
        if sum(entry.file_size for entry in entries)>MAX_SOURCE_BYTES:
            fail("resource_limit", "expanded source package exceeds the existing 1 MiB budget")
    return packed


def compile_workbook(path, language, version=2):
    try:
        packed = bounded_package(path)
        with tempfile.TemporaryDirectory(prefix="forge-package-pinned-") as directory:
            pinned=Path(directory)/"input.xlsx"
            pinned.write_bytes(packed)
            return _compile_package(pinned,language,version)
    except SourceDiagnostic:
        raise
    except (zipfile.BadZipFile, ET.ParseError, UnicodeError, KeyError, ValueError) as error:
        raise SourceDiagnostic("invalid_package", "malformed or unrepresentable source package") from error


def source_model(path, version=2):
    if type(version) is not int or version not in SOURCE_PROFILE_VERSIONS:
        fail("unsupported_version", "unknown source profile")
    model = import_xlsx(path).to_dict()
    if version == 2 and len(model["sheets"]) != 1:
        fail("unsupported_workbook_shape", "source profile v2 supports one worksheet")
    names = tuple(sheet["name"] for sheet in model["sheets"])
    with zipfile.ZipFile(path) as archive:
        worksheets = {f"xl/worksheets/sheet{i+1}.xml" for i in range(len(names))}
        if set(archive.namelist()) != {"[Content_Types].xml", "_rels/.rels", "xl/workbook.xml", "xl/_rels/workbook.xml.rels", "xl/styles.xml"} | worksheets:
            fail("unsupported_fidelity", "package parts need a richer source bundle")
        check_fidelity(archive, allow_strings=True, worksheets=sorted(worksheets))
        for part, tags in [("xl/workbook.xml", {"workbookPr", "sheets", "calcPr"}), *[(part, {"dimension", "cols", "sheetData"}) for part in worksheets]]:
            if any(child.tag.removeprefix(f"{{{MAIN}}}") not in tags for child in ET.fromstring(archive.read(part))):
                fail("unsupported_fidelity", "unrepresented worksheet/workbook metadata")
    return model


def _compile_package(path, language, version=2):
    model=source_model(path,version)
    names=tuple(sheet["name"] for sheet in model["sheets"])
    defaults, formulas = {}, {}
    for sheet in model["sheets"]:
        for address, cell in sheet["cells"].items():
            address = sheet_prefix(sheet["name"]) + address if version >= 3 else address
            if cell.get("blocked_reason"):
                fail("unsupported_fidelity", "blocked cell in source program")
            if cell.get("formula") is not None:
                formulas[address] = from_excel(parse_expression(cell["formula"]), sheet["name"],version=version)
            else:
                defaults[address] = scalar(cell.get("value"))
    program = Program(names[0], defaults, formulas, names if version >= 3 else (),version)
    code = generate(program, language)
    manifest = {"source_subset_version": version, "model": copy.deepcopy(model), "formula_addresses": sorted(formulas),
                "profile": "independent scalar runtime; versioned source dialect; Excel evidence separate"}
    if version >= 5:
        manifest["semantic_profile"]={
            "functions":list(FUNCTIONS_BY_VERSION[version]),
            "average_direct_arguments":"provisional counted booleans/decimal text; conflicting Microsoft worksheet/method documentation",
            "comparison_evidence":"72 operator/arithmetic, 168 MATCH-order inference, 246 local-profile expectations",
            "excel_observed":False,
            "driver":"Python intake/translation/lowering/checks; independently generated Rust/Python evaluators",
            "export":"fresh generation, staged writer-result verification, exclusive publication"}
    for sheet in manifest["model"]["sheets"]:
        for cell in sheet["cells"].values():
            cell.pop("formula", None)
            cell.pop("cached_value", None)
    manifest_bytes(manifest)  # A returned bundle must be consumable under the same budget.
    return code, manifest


def formula_text(node):
    if node.kind == "num":
        return repr(node.value)
    if node.kind == "text_hex":
        return '"' + node.value.replace('"', '""') + '"'
    if node.kind == "boolean":
        return str(node.value).upper()
    if node.kind == "error":
        return node.value
    if node.kind in {"reference", "range_ref"}:
        return node.value
    if node.kind == "trunc_value":
        # Omit trailing missing num_digits so TRUNC(n) round-trips without a comma.
        parts = [formula_text(child) for child in node.args if child.kind != "missing"]
        return "TRUNC(" + ",".join(parts) + ")"
    if node.kind == "pi_value":
        return "PI()"
    if node.kind in {"sum_values", "average_values", "abs_value", "sign_value", "sqrt_value", "log10_value", "int_value", "ln_value", "exp_value", "degrees_value", "radians_value", "cos_value", "sin_value", "isnumber_value", "istext_value", "isblank_value", "islogical_value", "isna_value", "iserr_value", "iserror_value", "if_value", "if_error", "xlookup"}:
        return {"sum_values":"SUM", "average_values":"AVERAGE", "abs_value":"ABS", "sign_value":"SIGN", "sqrt_value":"SQRT", "log10_value":"LOG10", "int_value":"INT", "ln_value":"LN", "exp_value":"EXP", "degrees_value":"DEGREES", "radians_value":"RADIANS", "cos_value":"COS", "sin_value":"SIN", "isnumber_value":"ISNUMBER", "istext_value":"ISTEXT", "isblank_value":"ISBLANK", "islogical_value":"ISLOGICAL", "isna_value":"ISNA", "iserr_value":"ISERR", "iserror_value":"ISERROR", "if_value":"IF", "if_error":"IFERROR", "xlookup":"XLOOKUP"}[node.kind] + "(" + ",".join("" if child.kind == "missing" else formula_text(child) for child in node.args) + ")"
    if node.kind in {"positive", "neg"}:
        return "(" + ("+" if node.kind == "positive" else "-") + formula_text(node.args[0]) + ")"
    operator = {v:k for k,v in (OPS | COMPARISONS).items()}[node.kind]
    return "(" + formula_text(node.args[0]) + operator + formula_text(node.args[1]) + ")"


def canonical_sheet_references(node, sheet, sheets):
    if node.kind in {"reference", "range_ref"} and "!" in node.value:
        parts=node.value.split(":")
        name, first=split_reference(parts[0],sheet,sheets)
        value=sheet_prefix(name)+first.render()
        if len(parts)==2:
            _,last=split_reference(parts[1],name,sheets)
            value+=":"+last.render()
        return Node(node.kind,value)
    return Node(node.kind,node.value,tuple(canonical_sheet_references(child,sheet,sheets) for child in node.args))


def lower(source, language, manifest, inputs):
    if not isinstance(manifest, dict) or type(manifest.get("source_subset_version")) is not int or manifest["source_subset_version"] not in SOURCE_PROFILE_VERSIONS:
        fail("unsupported_version", "unknown source graph manifest version")
    manifest_bytes(manifest)
    program = import_source(source, language)
    if not isinstance(manifest.get("model"), dict):
        fail("invalid_manifest", "typed model required")
    model = WorkbookModel(document=manifest["model"]).to_dict()
    names = tuple(sheet["name"] for sheet in model["sheets"])
    if names != (program.sheets or (program.sheet,)) or program.version != manifest["source_subset_version"]:
        fail("invalid_manifest", "source sheet identity/version differs from manifest")
    cells = {(sheet_prefix(sheet["name"]) if program.sheets else "")+address:cell
             for sheet in model["sheets"] for address,cell in sheet["cells"].items()}
    if set(cells) != program.defaults.keys() | program.formulas.keys() or manifest.get("formula_addresses") != sorted(program.formulas):
        fail("invalid_manifest", "source cell roles/addresses differ from manifest")
    if any(cell.get("formula") is not None or cell.get("cached_value") is not None for cell in cells.values()):
        fail("invalid_manifest", "original formulas and caches cannot be restored from a manifest")
    if not isinstance(inputs, dict) or inputs.keys() - program.defaults.keys():
        fail("invalid_input", "overrides must address declared nonformula cells")
    for address, node in program.defaults.items():
        cells[address]["value"] = scalar_value(scalar(inputs[address]) if address in inputs else node)
    for address, node in program.formulas.items():
        expression = canonical_sheet_references(node,cell_sheet(address,program),program.sheets) if program.version >= 3 else node
        cells[address]["formula"] = "=" + formula_text(expression)
        cells[address]["value"] = None
    return model


def encode(value):
    node = scalar(value)
    if node.kind == "num":
        return "n:" + repr(node.value)
    if node.kind == "text_hex":
        return "t:" + node.value.encode().hex()
    if node.kind == "boolean":
        return "b:" + str(int(node.value))
    if node.kind == "blank":
        return "z:"
    return "e:" + node.value


def decode(tag, payload):
    if tag == "n":
        value = float(payload)
        if not math.isfinite(value):
            fail("invalid_result", "runtime returned nonfinite scalar")
        return value
    if tag == "t":
        return bytes.fromhex(payload).decode()
    if tag == "b" and payload in {"0", "1"}:
        return payload == "1"
    if tag == "z" and not payload:
        return None
    if tag == "e" and payload in ERRORS:
        return {"error": payload}
    fail("invalid_result", "invalid typed runtime output")


def execute(path, language, inputs, output):
    source = read_source(path)
    program = import_source(source, language)
    if not isinstance(inputs, dict) or inputs.keys() - program.defaults.keys():
        fail("invalid_input", "overrides must address declared nonformula cells")
    if program.version == 2 and any(isinstance(value,dict) and value.get("error") in {"#NULL!","#SPILL!"} for value in inputs.values()):
        fail("unsupported_error", "remaining error values require source profile v3")
    arguments = [f"{address.encode().hex() if program.version >= 3 else address}={encode(value)}" for address,value in sorted(inputs.items())]
    payload = "\n".join(arguments).encode()
    if len(payload) > MAX_SOURCE_BYTES:
        fail("resource_limit", "typed overrides exceed 1 MiB")
    result = run_validated_source(source,language,["--stdin"],output,stdin=payload.decode())
    values = {}
    for line in result.stdout.splitlines():
        address, tag, payload = line.split("\t", 2)
        if program.version >= 3:
            address = bytes.fromhex(address).decode()
        if address in values:
            fail("invalid_result", "duplicate runtime output")
        values[address] = decode(tag, payload)
    if values.keys() != program.defaults.keys() | program.formulas.keys():
        fail("invalid_result", "runtime output addresses differ from program")
    return values


def read_source(path):
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_SOURCE_BYTES+1)
    if len(data) > MAX_SOURCE_BYTES:
        fail("resource_limit", "source exceeds 1 MiB")
    return data.decode()


def typed(value):
    return encode(value)


def verified_export(candidate, expected, program, actual, directory):
    """A writer's exit status is not evidence its formulas/caches match."""
    try:
        payload=bounded_package(candidate)
        pinned=Path(directory)/"verified.xlsx"
        pinned.write_bytes(payload)
        observed=source_model(pinned,program.version)
        if [sheet["name"] for sheet in observed["sheets"]]!=[sheet["name"] for sheet in expected["sheets"]]:
            fail("backend_mismatch", "writer changed worksheet identities/order")
        for wanted,got in zip(expected["sheets"],observed["sheets"]):
            if set(wanted["cells"])!=set(got["cells"]):
                fail("backend_mismatch", "writer changed cell declarations")
            for address,wanted_cell in wanted["cells"].items():
                cell=got["cells"][address]
                key=(sheet_prefix(wanted["name"]) if program.sheets else "")+address
                formula=wanted_cell.get("formula")
                if formula is not None:
                    if cell.get("formula") is None or from_excel(parse_expression(cell["formula"]),wanted["name"],version=program.version)!=from_excel(parse_expression(formula),wanted["name"],version=program.version):
                        fail("backend_mismatch", "writer changed a formula expression")
                    value=cell.get("cached_value")
                else:
                    if cell.get("formula") is not None:
                        fail("backend_mismatch", "writer changed a scalar cell into a formula")
                    value=cell.get("value")
                if typed(value)!=typed(actual[key]):
                    fail("backend_mismatch", "writer result differs from generated execution")
        return payload
    except SourceDiagnostic as error:
        if error.code in {"backend_mismatch","resource_limit"}:
            raise
        raise SourceDiagnostic("backend_mismatch", "writer package is outside the source contract") from error
    except (ValueError,KeyError,zipfile.BadZipFile,ET.ParseError,WorkbookError) as error:
        raise SourceDiagnostic("backend_mismatch", "writer package cannot be verified") from error


def emit(path, language, manifest, inputs, output, rust_binary=None):
    source = read_source(path)
    model = lower(source, language, manifest, inputs)
    with tempfile.TemporaryDirectory(prefix="forge-graph-v2-") as directory:
        pinned=Path(directory)/("snapshot.rs" if language=="rust" else "snapshot.py")
        pinned.write_text(source,encoding="utf-8")
        actual = execute(pinned, language, inputs, Path(directory)/"program")
        report = WorkbookModel(document=model).calculate()
        program = import_source(source,language)
        def result_key(address):
            sheet, ref = split_reference(address,program.sheet,program.sheets)
            return sheet+"!"+ref.render()
        # Compact-range calculation may omit pure literals from report["values"];
        # compare those against the lowered model cell map instead.
        report_values = dict(report["values"])
        for sheet in model.get("sheets", []):
            name = sheet["name"]
            for address, cell in sheet.get("cells", {}).items():
                key = f"{name}!{address}"
                if key in report_values or "formula" in cell:
                    continue
                report_values[key] = cell.get("value")
        if report["diagnostics"] or any(typed(value) != typed(report_values[result_key(address)]) for address,value in actual.items()):
            fail("execution_mismatch", "generated execution and lowered workbook disagree")
        candidate=Path(directory)/"candidate.xlsx"
        if language == "rust":
            if rust_binary is None:
                fail("missing_backend", "Rust export needs the independent compiler_roundtrip adapter")
            ir = Path(directory)/"model.json"
            ir.write_text(json.dumps(model, allow_nan=False))
            subprocess.run([str(rust_binary), "emit-fresh", str(ir), str(candidate)], check=True, capture_output=True, timeout=60)
        else:
            export_xlsx(WorkbookModel(document=model), candidate)
        payload=verified_export(candidate,model,program,actual,directory)
        with Path(output).open("xb") as destination:
            destination.write(payload)
    return actual
