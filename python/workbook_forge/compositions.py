"""Composition extract / place / render between grid formulas and primitives.

Spec 12 closed catalog: scalar arithmetic ``+ - * /``, unary ``-``, and the
nine primitive functions ``SUM``, ``AVERAGE``, ``MIN``, ``MAX``, ``COUNT``,
``IF``, ``IFERROR``, ``ROUND``, ``ABS``. Chosen cells become named inputs.
Anything outside the closure is refused with a complete blocker list.
Expected values for tests come from independent arithmetic, never either
engine's output as oracle.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Collection, Mapping
from typing import Any

from . import ErrorValue, _Node
from .expressions import CellReference, _render, parse_expression
from .primitives import (
    MAX_DEPTH,
    MAX_NODES,
    Expression,
    PrimitiveError,
    _NAME,
    _OPERATORS,
    _preflight,
)
from .python_engine import (
    ToolkitError,
    _Graph,
    _address,
    _canonical,
    _coordinates,
    _normalize_model,
    _resolve,
)
from .volatile import VOLATILE_FUNCTIONS

# Closed nine-function catalog (matches primitives._FUNCTIONS).
_ALLOWED_FUNCTIONS = frozenset(
    {"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "IF", "IFERROR", "ROUND", "ABS"}
)
_ARITHMETIC = frozenset({"+", "-", "*", "/"})
_COMPARISONS = frozenset({"=", "<>", "<", "<=", ">", ">="})
_AGGREGATES = frozenset({"SUM", "AVERAGE", "MIN", "MAX", "COUNT"})
_PROFILE_LITERAL_HOSTS = frozenset({"SUM", "AVERAGE", "COUNT"})
# Worksheet formula cells store blank results as 0.0. Inlining a bare chosen
# input under COUNT/AVERAGE therefore drops a counted zero (COUNT/AVERAGE skip
# blank). SUM(None) already matches SUM(0), so it stays allowed.
_BLANK_ZERO_INLINE_HOSTS = frozenset({"AVERAGE", "COUNT"})
_FLATTEN_ROOTS = _ARITHMETIC | frozenset({"ROUND", "ABS", "SUM", "AVERAGE", "MIN", "MAX", "COUNT"})
_ARITY = {
    "SUM": (1, 255),
    "AVERAGE": (1, 255),
    "MIN": (1, 255),
    "MAX": (1, 255),
    "COUNT": (1, 255),
    "IF": (2, 3),
    "IFERROR": (2, 2),
    "ROUND": (2, 2),
    "ABS": (1, 1),
}
_ERRORS = frozenset({"#VALUE!", "#DIV/0!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#CALC!"})
_REFUSE_ERRORS = frozenset({"#NULL!", "#SPILL!"})
# Sheet may contain `!` (Excel allows it when quoted); split on the last `!`.
_CELL_KEY = re.compile(r"^(.+)!([A-Za-z]{1,3}[1-9][0-9]*)$")
# Spec D3: placement bindings must be ordinary A1 cells or rectangles — not
# whole-column / whole-row / 3D / external / array-literal forms.
_CELL_ADDRESS = re.compile(r"^\$?[A-Za-z]{1,3}\$?[1-9][0-9]*$")
_WHOLE_COLUMN = re.compile(r"^\$?[A-Za-z]{1,3}$")
_WHOLE_ROW = re.compile(r"^\$?[1-9][0-9]*$")


def _blocker(code: str, cell: str | None, detail: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code}
    if cell is not None:
        item["cell"] = cell
    if detail is not None:
        item["detail"] = detail
    return item


def _fingerprint_document(snapshot: Mapping[str, Any]) -> str:
    payload = json.dumps(snapshot, sort_keys=True, allow_nan=False, ensure_ascii=False).encode()
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _split_key(key: str) -> tuple[str, str]:
    match = _CELL_KEY.fullmatch(key)
    if match is None:
        raise ToolkitError("invalid_reference", f"expected Sheet!A1, got {key}")
    return match[1], match[2]


def _binding_has_external(text: str) -> bool:
    """True when ``[`` appears outside a string — another workbook or structured ref."""
    index = 0
    while index < len(text):
        character = text[index]
        if character == '"':
            index += 1
            while index < len(text):
                if text[index] == '"':
                    index += 1
                    if index < len(text) and text[index] == '"':
                        index += 1
                        continue
                    break
                index += 1
            continue
        if character == "[":
            return True
        index += 1
    return False


def _split_sheet_address(source: str) -> tuple[str | None, str]:
    """Split ``Sheet!A1`` / ``'Sheet'!A1``; refuse 3D sheet spans (``S:T!A1``)."""
    if "!" not in source:
        return None, source
    sheet_part, address = source.rsplit("!", 1)
    if sheet_part.startswith("'") and sheet_part.endswith("'"):
        sheet = sheet_part[1:-1].replace("''", "'")
    else:
        sheet = sheet_part
    if ":" in sheet:
        raise ToolkitError("invalid_input", "3D references are not allowed")
    return sheet, address


def _refuse_illegal_binding_form(text: str) -> None:
    """Spec D3: refuse 3D, whole-column/row, external, and array-literal bindings."""
    if not isinstance(text, str) or not text.strip():
        raise ToolkitError("invalid_input", "binding address must be text")
    source = text.strip()
    if source.startswith("{"):
        raise ToolkitError("invalid_input", "array literals are not allowed")
    if _binding_has_external(source):
        raise ToolkitError("invalid_input", "external references are not allowed")
    _sheet, address = _split_sheet_address(source)
    if ":" not in address:
        return
    start, end = address.split(":", 1)
    if "!" in start or "!" in end:
        raise ToolkitError("invalid_input", "3D references are not allowed")
    if (
        _WHOLE_COLUMN.fullmatch(start)
        or _WHOLE_COLUMN.fullmatch(end)
        or _WHOLE_ROW.fullmatch(start)
        or _WHOLE_ROW.fullmatch(end)
        or not _CELL_ADDRESS.fullmatch(start)
        or not _CELL_ADDRESS.fullmatch(end)
    ):
        raise ToolkitError(
            "invalid_input",
            "whole-column and whole-row ranges are not allowed",
        )


def _binding_is_range_address(text: str) -> bool:
    """True when the address part of a binding is a rectangle (``A1:B2``)."""
    _sheet, address = _split_sheet_address(text.strip())
    return ":" in address


def _input_shapes(extraction: Mapping[str, Any] | None) -> dict[str, str]:
    """Map input name → ``cell`` or ``range`` from an extraction record."""
    if extraction is None:
        return {}
    shapes: dict[str, str] = {}
    for name, meta in (extraction.get("inputs") or {}).items():
        if not isinstance(meta, Mapping):
            continue
        if "range" in meta:
            shapes[name] = "range"
        elif "cell" in meta:
            shapes[name] = "cell"
    return shapes


def _binding_texts(binding: Any) -> list[str]:
    """Collect A1 strings from a place binding value (scalar, list, or dict)."""
    if isinstance(binding, str):
        return [binding]
    if isinstance(binding, list):
        texts: list[str] = []
        for item in binding:
            texts.extend(_binding_texts(item))
        return texts
    if isinstance(binding, Mapping):
        if "binding" in binding and isinstance(binding["binding"], str):
            return [binding["binding"]]
        if "cell" in binding and isinstance(binding["cell"], str):
            return [binding["cell"]]
        if "range" in binding and isinstance(binding["range"], str):
            return [binding["range"]]
        if "occurrences" in binding:
            return _binding_texts(binding["occurrences"])
    return []


def _check_binding_shapes(
    bindings: Mapping[str, Any],
    extraction: Mapping[str, Any] | None,
) -> None:
    """Refuse Spec D3 form and shape mismatches before any formula text."""
    shapes = _input_shapes(extraction)
    for name, binding in bindings.items():
        texts = _binding_texts(binding)
        if not texts and binding is not None:
            # Non-text bindings (numbers, arrays) are refused as invalid form.
            raise ToolkitError("invalid_input", f"invalid binding for {name}")
        for text in texts:
            _refuse_illegal_binding_form(text)
            shape = shapes.get(name)
            if shape is None and extraction is None:
                # Without an extraction record, treat place inputs as scalar.
                # Range-shaped inputs need the record (or an explicit range key).
                shape = "cell"
            if shape is None:
                continue
            is_range = _binding_is_range_address(text)
            if shape == "cell" and is_range:
                raise ToolkitError(
                    "invalid_input",
                    f"shape mismatch for {name}: scalar input bound to a range",
                )
            if shape == "range" and not is_range:
                raise ToolkitError(
                    "invalid_input",
                    f"shape mismatch for {name}: range input bound to a cell",
                )


def _parse_a1(text: str) -> tuple[str | None, CellReference]:
    """Parse ``Sheet!A1``, ``'Sheet'!$A$1`` or unqualified ``$B$2``."""
    _refuse_illegal_binding_form(text)
    source = text.strip()
    sheet, address = _split_sheet_address(source)
    if ":" in address:
        raise ToolkitError("invalid_input", "expected one cell, not a range")
    try:
        return sheet, CellReference.parse(address, sheet)
    except ValueError as error:
        raise ToolkitError("invalid_input", str(error)) from error


def _parse_target(text: str) -> tuple[str, str] | tuple[str, str, str]:
    """Return ``(sheet, cell)`` or ``(sheet, start, end)`` for a binding target."""
    if not isinstance(text, str) or not text.strip():
        raise ToolkitError("invalid_input", "input target must be text")
    source = text.strip()
    if "!" not in source:
        raise ToolkitError("invalid_input", "input target must be Sheet!A1 or Sheet!A1:B9")
    sheet_part, rest = source.rsplit("!", 1)
    if sheet_part.startswith("'") and sheet_part.endswith("'"):
        sheet = sheet_part[1:-1].replace("''", "'")
    else:
        sheet = sheet_part
    if ":" in rest:
        start, end = rest.split(":", 1)
        CellReference.parse(start, sheet)
        CellReference.parse(end, sheet)
        return sheet, _canonical(start.replace("$", "")), _canonical(end.replace("$", ""))
    CellReference.parse(rest, sheet)
    return sheet, _canonical(rest.replace("$", ""))


def _rect_size(start: str, end: str) -> int:
    """Cell count for a rectangle from its endpoints (no allocation)."""
    r1, c1 = _coordinates(start)
    r2, c2 = _coordinates(end)
    return (abs(r2 - r1) + 1) * (abs(c2 - c1) + 1)


def _rect_cells(sheet: str, start: str, end: str) -> list[str]:
    r1, c1 = _coordinates(start)
    r2, c2 = _coordinates(end)
    first_r, last_r = sorted((r1, r2))
    first_c, last_c = sorted((c1, c2))
    return [
        f"{sheet}!{_address(row, col)}"
        for row in range(first_r, last_r + 1)
        for col in range(first_c, last_c + 1)
    ]


def _resolve_output(model: dict, output: str) -> str:
    if not isinstance(output, str) or not output:
        raise ToolkitError("invalid_input", "output must be a Sheet!A1 or bound output name")
    if output in model.get("outputs", {}):
        binding = model["outputs"][output]
        return _resolve(model, binding["sheet"], binding["address"])
    # Same quoted-sheet / last-`!` split as bindings and place results.
    sheet, address = _split_sheet_address(output)
    if sheet is None:
        raise ToolkitError("invalid_input", f"unknown output {output}")
    return _resolve(model, sheet, address.replace("$", ""))


def _input_maps(
    model: dict, inputs: Mapping[str, str]
) -> tuple[dict[str, str], dict[str, tuple[str, str, str]], dict[str, str]]:
    """Build cell→name, range-key→(name,start,end), and name→display target."""
    if not isinstance(inputs, Mapping):
        raise ToolkitError("invalid_input", "inputs must map parameter names to cells or ranges")
    # Empty inputs are allowed for zero-input compositions (e.g. =1/0).
    cell_to_name: dict[str, str] = {}
    range_to_name: dict[str, tuple[str, str, str]] = {}
    name_targets: dict[str, str] = {}
    for name, target in inputs.items():
        if type(name) is not str or _NAME.fullmatch(name) is None:
            raise ToolkitError("invalid_input", f"invalid input name {name!r}")
        if len(name_targets) >= 256:
            raise ToolkitError("resource_limit", "at most 256 named inputs")
        parsed = _parse_target(target)
        if len(parsed) == 2:
            sheet, address = parsed
            key = _resolve(model, sheet, address)
            if key in cell_to_name:
                raise ToolkitError("invalid_input", f"multiple inputs bind {key}")
            cell_to_name[key] = name
            name_targets[name] = key
        else:
            sheet, start, end = parsed
            # Canonicalize worksheet spelling (case-insensitive) before the
            # range key — cells already resolve that way; mismatched casing
            # would make _range_matches miss the input (Rust resolve_sheet).
            actual_sheet = _resolve(model, sheet, start).rsplit("!", 1)[0]
            count = _rect_size(start, end)
            if count > 255:
                raise ToolkitError("resource_limit", f"input range has {count} cells")
            cells = _rect_cells(actual_sheet, start, end)
            range_key = f"{actual_sheet}!{start}:{end}"
            range_to_name[range_key] = (name, start, end)
            for key in cells:
                if key in cell_to_name:
                    raise ToolkitError("invalid_input", f"multiple inputs bind {key}")
                cell_to_name[key] = name
            name_targets[name] = range_key
    # Prefer workbook binding names when the chosen cell is a bound input.
    for binding_name, binding in model.get("inputs", {}).items():
        key = _resolve(model, binding["sheet"], binding["address"])
        if key in cell_to_name and _NAME.fullmatch(binding_name):
            old = cell_to_name[key]
            if old != binding_name:
                # A multi-cell range input must stay one parameter — renaming
                # individual cells to workbook names drops the range target and
                # KeyErrors on later cells still mapped to the old name.
                target = name_targets.get(old)
                if isinstance(target, str) and ":" in target.split("!", 1)[-1]:
                    continue
                # Refuse silently merging two caller params onto one workbook name.
                if any(
                    name == binding_name and cell != key
                    for cell, name in cell_to_name.items()
                ):
                    raise ToolkitError(
                        "invalid_input",
                        f"input name {binding_name!r} collides with workbook binding",
                    )
                if (
                    binding_name in name_targets
                    and name_targets[binding_name] != name_targets[old]
                ):
                    raise ToolkitError(
                        "invalid_input",
                        f"input name {binding_name!r} collides with workbook binding",
                    )
                cell_to_name[key] = binding_name
                name_targets[binding_name] = name_targets.pop(old)
                # Keep range_to_name name fields consistent when a range was used.
                for range_key, (name, start, end) in list(range_to_name.items()):
                    if name == old:
                        range_to_name[range_key] = (binding_name, start, end)
    return cell_to_name, range_to_name, name_targets


def _input_bounded_closure(
    graph: _Graph, output: str, stop_cells: set[str]
) -> tuple[list[str], list[dict[str, Any]]]:
    """Return dependencies before their consumers, stopping at chosen inputs."""
    blockers: list[dict[str, Any]] = []
    selected: set[str] = set()
    active: set[str] = set()
    ordered: list[str] = []
    pending = [(output, False)]
    while pending:
        current, leaving = pending.pop()
        if leaving:
            active.remove(current)
            ordered.append(current)
            continue
        if current in active:
            return [], [_blocker("invalid_input", current, "dependency_cycle")]
        if current in selected or current in stop_cells:
            continue
        selected.add(current)
        if current in graph.errors:
            error = graph.errors[current]
            blockers.append(_blocker(error.code, current, error.message))
            continue
        if current not in graph.formulas and "formula" not in graph.cells.get(current, {}):
            blockers.append(
                _blocker("invalid_input", current, "unbound_reference")
            )
            continue
        active.add(current)
        pending.append((current, True))
        for dep in graph.expanded_deps(current):
            if dep not in stop_cells:
                pending.append((dep, False))
    return ordered, blockers


def _occurrence(at: str, ref: CellReference, written_sheet: str | None) -> dict[str, Any]:
    return {
        "at": at,
        "anchors": {
            "row_absolute": ref.row_absolute,
            "column_absolute": ref.column_absolute,
        },
        "qualified": written_sheet is not None,
    }


def _range_matches(
    sheet: str, start: str, end: str, range_to_name: dict[str, tuple[str, str, str]]
) -> str | None:
    a, b = _canonical(start.replace("$", "")), _canonical(end.replace("$", ""))
    size_a = _rect_size(a, b)
    # Chosen inputs are capped at 255 cells; a larger formula range cannot match.
    if size_a > 255:
        return None
    for key, (name, rs, re_) in range_to_name.items():
        if not key.startswith(sheet + "!"):
            continue
        if _rect_size(rs, re_) != size_a:
            continue
        cells_a = set(_rect_cells(sheet, a, b))
        cells_b = set(_rect_cells(sheet, rs, re_))
        if cells_a == cells_b:
            return name
    return None


def _is_numeric_provable(node: _Node, input_kinds: Mapping[str, str | None]) -> bool:
    if node.kind == "number":
        return True
    if node.kind == "native_value" and type(node.value) in (int, float):
        return True
    if node.kind == "binary" and node.value in _ARITHMETIC:
        return True
    if node.kind == "unary" and node.value == "-":
        return True
    if node.kind == "call" and node.value in {
        "ROUND",
        "ABS",
        "SUM",
        "AVERAGE",
        "MIN",
        "MAX",
        "COUNT",
    }:
        return True
    if node.kind == "input":
        return input_kinds.get(node.value) == "number"
    return False


def _may_yield_blank(
    node: _Node,
    *,
    input_kinds: Mapping[str, str | None],
    intermediate_names: Mapping[str, str],
    cache: Mapping[str, _Node],
) -> bool:
    """True when a tree can evaluate to blank under the composition profile.

    Worksheet ``IFERROR`` replaces a blank result with ``\"\"``; the primitive
    path keeps blank. Refuse those IFERROR forms rather than change value.
    Arithmetic and numeric calls coerce blank operands, so they do not yield blank.
    """
    if node.kind == "native_value" and node.value is None:
        return True
    if node.kind == "missing":
        return True
    if node.kind == "input":
        name = str(node.value)
        if name in input_kinds:
            return True
        for key, iname in intermediate_names.items():
            if iname == name and key in cache:
                return _may_yield_blank(
                    cache[key],
                    input_kinds=input_kinds,
                    intermediate_names=intermediate_names,
                    cache=cache,
                )
        return True
    if node.kind == "call" and node.value == "IF":
        return any(
            _may_yield_blank(
                child,
                input_kinds=input_kinds,
                intermediate_names=intermediate_names,
                cache=cache,
            )
            for child in node.children[1:]
        )
    if node.kind == "call" and node.value == "IFERROR":
        return any(
            _may_yield_blank(
                child,
                input_kinds=input_kinds,
                intermediate_names=intermediate_names,
                cache=cache,
            )
            for child in node.children
        )
    if node.kind == "binary" and node.value in _ARITHMETIC:
        return False
    if node.kind == "unary" and node.value == "-":
        return False
    if node.kind == "call" and node.value in {
        "ROUND",
        "ABS",
        "SUM",
        "AVERAGE",
        "MIN",
        "MAX",
        "COUNT",
    }:
        return False
    if node.kind in {"number", "native_value"}:
        return False
    if node.kind == "binary" and node.value in _COMPARISONS:
        return False
    return False


def _tree_has_range_input(node: _Node, range_input_names: set[str]) -> bool:
    pending = [node]
    while pending:
        current = pending.pop()
        if current.kind == "input" and str(current.value) in range_input_names:
            return True
        pending.extend(current.children)
    return False


def _tree_produces_array(node: _Node, range_input_names: set[str]) -> bool:
    """True when the tree's value is array-shaped (not a scalar aggregate).

    ``SUM(vals)`` is scalar even though ``vals`` is a range input; ``vals*2``
    is array-shaped and must not be inlined through a scalar cell reference.
    """
    if node.kind == "input":
        return str(node.value) in range_input_names
    if node.kind == "call" and str(node.value).upper() in _AGGREGATES:
        # Aggregates reduce range/array args to a scalar.
        return False
    if node.kind in {"binary", "unary", "call"}:
        return any(_tree_produces_array(child, range_input_names) for child in node.children)
    return False


def _tree_has_bool_or_text_literal(node: _Node) -> bool:
    """True when a tree carries bool/text leaves that change SUM/AVERAGE/COUNT coercion."""
    pending = [node]
    while pending:
        current = pending.pop()
        if current.kind == "native_value" and type(current.value) in (bool, str):
            return True
        if current.kind == "literal" and type(current.value) in (bool, str):
            return True
        pending.extend(current.children)
    return False


def _direct_aggregate_arg_profile_mismatch(node: _Node) -> bool:
    """True when a direct SUM/AVERAGE/COUNT arg is boolean-producing (e.g. 1>0)."""
    return node.kind == "binary" and node.value in _COMPARISONS


def _has_blank_result_passthrough(node: _Node, input_names: Collection[str]) -> bool:
    """True when a blank chosen input can become the formula cell's stored result.

    Worksheet formula cells coerce a blank result to 0.0; a bare input (or an
    IF branch that returns one) keeps ``None`` in the composition evaluator.
    Intermediate member references are not blank inputs.
    """
    if node.kind == "input":
        return str(node.value) in input_names
    if node.kind == "call" and str(node.value).upper() == "IF":
        return any(
            _has_blank_result_passthrough(child, input_names)
            for child in node.children[1:]
        )
    return False


def _assert_placeable_profiles(
    node: _Node, input_kinds: Mapping[str, str | None] | None = None
) -> None:
    """Refuse place/render of trees whose worksheet vs primitive profiles differ."""
    kinds = dict(input_kinds or {})
    pending: list[tuple[_Node, str | None]] = [(node, None)]
    while pending:
        current, under = pending.pop()
        if current.kind == "call":
            name = str(current.value).upper()
            host = name if name in _PROFILE_LITERAL_HOSTS else under
            if name in _PROFILE_LITERAL_HOSTS:
                for child in current.children:
                    if _direct_aggregate_arg_profile_mismatch(child):
                        raise ToolkitError(
                            "unsupported_operation", "profile_difference"
                        )
                    if _tree_has_bool_or_text_literal(child):
                        raise ToolkitError(
                            "unsupported_operation", "profile_difference"
                        )
            for child in current.children:
                pending.append((child, host))
            continue
        if current.kind == "binary":
            op = str(current.value)
            if op in _COMPARISONS:
                left, right = current.children
                if not (
                    _is_numeric_provable(left, kinds)
                    and _is_numeric_provable(right, kinds)
                ):
                    raise ToolkitError(
                        "unsupported_operation", "profile_difference"
                    )
            for child in current.children:
                pending.append((child, under))
            continue
        if current.kind in {"native_value", "literal"}:
            # Blank evaluates as Blank; worksheet has no blank literal (only
            # `=""` empty text). Refuse rather than change the type.
            if current.value is None:
                raise ToolkitError("unsupported_operation", "blank_literal")
            if under in _PROFILE_LITERAL_HOSTS and type(current.value) in (bool, str):
                raise ToolkitError("unsupported_operation", "profile_difference")
            continue
        for child in current.children:
            pending.append((child, under))


def _input_kinds_from_extraction(
    extraction: Mapping[str, Any] | None,
) -> dict[str, str | None]:
    kinds: dict[str, str | None] = {}
    if extraction is None:
        return kinds
    for name, meta in (extraction.get("inputs") or {}).items():
        if not isinstance(meta, Mapping):
            continue
        binding = meta.get("binding")
        if isinstance(binding, Mapping) and "kind" in binding:
            kinds[str(name)] = binding.get("kind")
    return kinds


def _range_cell_anchors(
    address: str,
    start: str,
    end: str,
    start_ref: CellReference,
    end_ref: CellReference,
) -> tuple[bool, bool]:
    """Absolute flags for one cell inside a written range (endpoint inheritance)."""
    row, col = _coordinates(address)
    r1, c1 = _coordinates(start)
    r2, c2 = _coordinates(end)
    row_abs = start_ref.row_absolute if row == r1 else end_ref.row_absolute
    col_abs = start_ref.column_absolute if col == c1 else end_ref.column_absolute
    return row_abs, col_abs


def _scalar_flatten_root(node: _Node) -> bool:
    if node.kind == "binary" and node.value in _ARITHMETIC:
        return True
    if node.kind == "call" and node.value in _FLATTEN_ROOTS:
        return True
    if node.kind == "unary" and node.value == "-":
        return True
    return False


class _Lowering:
    def __init__(
        self,
        *,
        model: dict,
        graph: _Graph,
        cell_to_name: dict[str, str],
        range_to_name: dict[str, tuple[str, str, str]],
        input_kinds: dict[str, str | None],
        form: str,
        intermediate_names: dict[str, str],
    ):
        self.model = model
        self.graph = graph
        self.cell_to_name = cell_to_name
        self.range_to_name = range_to_name
        self.input_kinds = input_kinds
        self.form = form
        self.intermediate_names = intermediate_names
        self.blockers: list[dict[str, Any]] = []
        self.occurrences: dict[str, list[dict[str, Any]]] = {name: [] for name in set(cell_to_name.values())}
        self.range_flattened: list[dict[str, Any]] = []
        self.rewrites: list[dict[str, Any]] = []
        self.range_input_names = {name for name, *_ in range_to_name.values()}
        self._cache: dict[str, _Node] = {}
        self._cache_sizes: dict[str, int] = {}
        self._occurrence_replay: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        self._occ_capture_stack: list[list[tuple[str, dict[str, Any]]]] = []
        self._flatten_replay: dict[str, list[dict[str, Any]]] = {}
        self._flatten_capture_stack: list[list[dict[str, Any]]] = []
        self._inline_counts: dict[str, int] = {}
        self._lowering: set[str] = set()
        self._expanded_nodes = 0
        self._expanded_occs = 0
        self._path: list[str] = []

    def _add(self, code: str, cell: str | None, detail: str | None = None) -> _Node:
        self.blockers.append(_blocker(code, cell, detail))
        return _Node("missing")  # placeholder; discarded on refusal

    def _budget_allows(self, *, add_nodes: int = 0, add_occs: int = 0) -> bool:
        return (
            self._expanded_nodes + add_nodes <= MAX_NODES
            and self._expanded_occs + add_occs <= MAX_NODES
        )

    def _record_occurrence(self, name: str, occ: dict[str, Any]) -> None:
        if not self._budget_allows(add_occs=1):
            self._add("resource_limit", None, f"occurrences>{MAX_NODES}")
            return
        self.occurrences.setdefault(name, []).append(occ)
        self._expanded_occs += 1
        for bucket in self._occ_capture_stack:
            bucket.append((name, copy.deepcopy(occ)))

    def _replay_occurrences(self, key: str) -> bool:
        replay = self._occurrence_replay.get(key, ())
        if not self._budget_allows(add_occs=len(replay)):
            self._add(
                "resource_limit",
                key,
                f"occurrences>{MAX_NODES}",
            )
            return False
        for name, occ in replay:
            copied = copy.deepcopy(occ)
            self.occurrences.setdefault(name, []).append(copied)
            self._expanded_occs += 1
            for bucket in self._occ_capture_stack:
                bucket.append((name, copy.deepcopy(occ)))
        return True

    def _record_flattened(self, entry: dict[str, Any]) -> None:
        """Append a flatten record and capture it for cache-hit replay."""
        self.range_flattened.append(entry)
        for bucket in self._flatten_capture_stack:
            bucket.append(copy.deepcopy(entry))

    def _replay_flattened(self, key: str) -> None:
        for entry in self._flatten_replay.get(key, ()):
            copied = copy.deepcopy(entry)
            self.range_flattened.append(copied)
            for bucket in self._flatten_capture_stack:
                bucket.append(copy.deepcopy(entry))

    def lower_cell(self, key: str) -> _Node:
        if key in self.cell_to_name:
            name = self.cell_to_name[key]
            return _Node("input", name)
        if key in self._cache:
            size = self._cache_sizes.get(key, _count_nodes(self._cache[key]))
            replay_n = len(self._occurrence_replay.get(key, ()))
            if not self._budget_allows(add_nodes=size, add_occs=replay_n):
                return self._add(
                    "resource_limit",
                    key,
                    f"nodes={self._expanded_nodes + size} occurrences={self._expanded_occs + replay_n}",
                )
            self._inline_counts[key] = self._inline_counts.get(key, 1) + 1
            if not self._replay_occurrences(key):
                return _Node("missing")
            self._replay_flattened(key)
            self._expanded_nodes += size
            return self._cache[key]
        if key in self._lowering:
            return self._add("invalid_input", key, "dependency_cycle")
        cell = self.graph.cells.get(key, {})
        if cell.get("blocked_reason") is not None:
            return self._add("unsupported_cell", key, cell["blocked_reason"])
        formula = cell.get("formula")
        if formula is None:
            if key in self.graph.errors:
                error = self.graph.errors[key]
                return self._add(error.code, key, error.message)
            return self._add("invalid_input", key, "unbound_reference")
        try:
            root = parse_expression(formula)
        except (ValueError, TypeError, RecursionError) as error:
            message = str(error)
            code = "parse_error"
            if "limit" in message.lower() or "nesting" in message.lower():
                code = "resource_limit"
            return self._add(code, key, message)
        # Defined names: parser expands them when a scope is supplied; without a
        # scope a bare name that is not a cell becomes IDENT / function / error.
        # A formula that still holds an unresolved defined-name use is refused
        # when analysis left the rendered form absent (graph.named).
        if key in (self.graph.named or ()):
            return self._add("unsupported_operation", key, "defined_name")
        self._lowering.add(key)
        bucket: list[tuple[str, dict[str, Any]]] = []
        flatten_bucket: list[dict[str, Any]] = []
        self._occ_capture_stack.append(bucket)
        self._flatten_capture_stack.append(flatten_bucket)
        try:
            lowered = self.lower_node(root, key, under_aggregate=None)
            size = _count_nodes(lowered)
            # A single formula's tree may not exceed the node cap; do not add
            # its full size into the shared counter — descendants were already
            # charged when first lowered (or will be counted once in the final
            # tree). Only cache-hit duplication charges again below.
            if size > MAX_NODES:
                return self._add("resource_limit", key, f"nodes={size}")
            self._cache[key] = lowered
            self._cache_sizes[key] = size
            self._occurrence_replay[key] = bucket
            self._flatten_replay[key] = flatten_bucket
            self._inline_counts.setdefault(key, 1)
            return lowered
        finally:
            self._flatten_capture_stack.pop()
            self._occ_capture_stack.pop()
            self._lowering.discard(key)

    def lower_node(self, node: _Node, at: str, *, under_aggregate: str | None) -> _Node:
        self._path.append(node.kind)
        try:
            return self._lower_node(node, at, under_aggregate=under_aggregate)
        finally:
            self._path.pop()

    def _lower_node(self, node: _Node, at: str, *, under_aggregate: str | None) -> _Node:
        if node.kind == "number":
            try:
                value = float(node.value)
            except (TypeError, ValueError):
                return self._add("invalid_expression", at, "number")
            if not math.isfinite(value):
                return self._add("invalid_expression", at, "number")
            return _Node("native_value", value)
        if node.kind == "literal":
            value = node.value
            if isinstance(value, ErrorValue):
                if value.code in _REFUSE_ERRORS or value.code not in _ERRORS:
                    return self._add("unsupported_operation", at, value.code)
                return _Node("native_value", value)
            if under_aggregate in _PROFILE_LITERAL_HOSTS and type(value) in (bool, str):
                return self._add("unsupported_operation", at, "profile_difference")
            if type(value) in (bool, str) or value is None:
                return _Node("native_value", value)
            return self._add("invalid_expression", at, "literal")
        if node.kind == "missing":
            return _Node("missing")
        if node.kind == "cell":
            address, sheet = node.value
            ref = CellReference.parse(address, sheet)
            host_sheet = at.rsplit("!", 1)[0]
            resolved_sheet = ref.sheet if ref.sheet is not None else host_sheet
            key = _resolve(self.model, resolved_sheet, _canonical(address.replace("$", "")))
            if key in self.cell_to_name:
                name = self.cell_to_name[key]
                # A scalar A1 must not become a range-shaped input (would place as A1:A2).
                if name in self.range_input_names:
                    return self._add("invalid_input", at, "scalar_into_range_input")
                self._record_occurrence(name, _occurrence(at, ref, ref.sheet))
                return _Node("input", name)
            # Formula cell in the closure: inline or named intermediate.
            if key in self.graph.formulas or "formula" in self.graph.cells.get(key, {}):
                if self.form == "set":
                    name = self.intermediate_names[key]
                    # Record anchors/qualification so place can restore $B$1 vs B1.
                    self._record_occurrence(name, _occurrence(at, ref, ref.sheet))
                    return _Node("input", name)
                tree = self.lower_cell(key)
                # Inlining bool/text under SUM/AVERAGE/COUNT changes ref-origin coercion
                # (SUM(cell→TRUE)=0 on the grid; SUM(TRUE)=1 after inline).
                # Inlining blank passthrough (B1=A1) under COUNT/AVERAGE: the
                # formula cell stores 0.0 on the grid and is counted; the inlined
                # input stays blank and is skipped.
                if under_aggregate in _PROFILE_LITERAL_HOSTS and (
                    _tree_has_bool_or_text_literal(tree)
                    or (under_aggregate in _BLANK_ZERO_INLINE_HOSTS
                        and _has_blank_result_passthrough(tree, self.input_kinds))
                ):
                    return self._add("unsupported_operation", at, "profile_difference")
                # Refuse array-shaped intermediates (e.g. A1:A2*2) inlined via a
                # scalar A1 — worksheet spill projection is unsupported. Scalar
                # aggregates such as SUM(range) are allowed.
                if _tree_produces_array(tree, self.range_input_names):
                    return self._add(
                        "invalid_input", key, "array_producing_intermediate"
                    )
                return tree
            return self._add("invalid_input", key, "unbound_reference")
        if node.kind == "range":
            start, end, sheet = node.value
            host_sheet = at.rsplit("!", 1)[0]
            resolved_sheet = sheet if sheet is not None else host_sheet
            start_ref = CellReference.parse(start, sheet)
            end_ref = CellReference.parse(end, None)
            name = _range_matches(
                _resolve(self.model, resolved_sheet, "A1").rsplit("!", 1)[0],
                start,
                end,
                self.range_to_name,
            )
            if name is not None:
                start_bare = _canonical(start.replace("$", ""))
                end_bare = _canonical(end.replace("$", ""))
                self._record_occurrence(
                    name,
                    {
                        "at": at,
                        # Formula endpoint order (may reverse the binding).
                        "start_address": start_bare,
                        "end_address": end_bare,
                        "anchors": {
                            "start": {
                                "row_absolute": start_ref.row_absolute,
                                "column_absolute": start_ref.column_absolute,
                            },
                            "end": {
                                "row_absolute": end_ref.row_absolute,
                                "column_absolute": end_ref.column_absolute,
                            },
                        },
                        "qualified": sheet is not None,
                    },
                )
                return _Node("input", name)
            # Ranges flatten only by splicing into an aggregate's argument list
            # in ``call`` handling below; a bare range elsewhere is a blocker.
            return self._add("invalid_input", at, "range_requires_input")
        if node.kind == "unary":
            if node.value != "-":
                return self._add("unsupported_operation", at, str(node.value))
            child = self.lower_node(node.children[0], at, under_aggregate=under_aggregate)
            path = "/".join(self._path + ["unary-"])
            self.rewrites.append({"path": path, "from": "unary-", "to": "0-"})
            return _Node("binary", "-", (_Node("native_value", 0.0), child))
        if node.kind == "postfix":
            return self._add("unsupported_operation", at, str(node.value))
        if node.kind == "binary":
            op = str(node.value)
            if op in {"^", "&"}:
                return self._add("unsupported_operation", at, op)
            if op not in _OPERATORS:
                return self._add("unsupported_operation", at, op)
            left = self.lower_node(node.children[0], at, under_aggregate=under_aggregate)
            right = self.lower_node(node.children[1], at, under_aggregate=under_aggregate)
            if op in _COMPARISONS:
                if not (
                    _is_numeric_provable(left, self.input_kinds)
                    and _is_numeric_provable(right, self.input_kinds)
                ):
                    return self._add("unsupported_operation", at, "profile_difference")
            return _Node("binary", op, (left, right))
        if node.kind == "call":
            name = str(node.value).upper()
            if name in VOLATILE_FUNCTIONS:
                self._add("unsupported_operation", at, "volatile")
                if name not in _ALLOWED_FUNCTIONS:
                    self._add("unsupported_operation", at, name)
                return _Node("missing")
            if name not in _ALLOWED_FUNCTIONS:
                return self._add("unsupported_operation", at, name)
            lo, hi = _ARITY[name]
            if not (lo <= len(node.children) <= hi):
                return self._add("invalid_expression", at, f"{name} arity")
            host = name if name in _PROFILE_LITERAL_HOSTS else under_aggregate
            args: list[_Node] = []
            for child in node.children:
                if child.kind == "range" and name in _AGGREGATES:
                    start, end, sheet = child.value
                    host_sheet = at.rsplit("!", 1)[0]
                    resolved_sheet = sheet if sheet is not None else host_sheet
                    range_name = _range_matches(
                        _resolve(self.model, resolved_sheet, "A1").rsplit("!", 1)[0],
                        start,
                        end,
                        self.range_to_name,
                    )
                    if range_name is not None:
                        args.append(self.lower_node(child, at, under_aggregate=host))
                    else:
                        args.extend(
                            self._flatten_range_args(
                                at, resolved_sheet, start, end, name, written_sheet=sheet
                            )
                        )
                else:
                    args.append(self.lower_node(child, at, under_aggregate=host))
            if name in _AGGREGATES and not (lo <= len(args) <= hi):
                return self._add("invalid_expression", at, f"{name} arity after flatten")
            # Comparison expressions yield booleans; the primitive aggregate
            # profile ignores them (SUM(1>0)→0) while the worksheet coerces
            # TRUE→1. Refuse rather than emit a different value.
            if name in _PROFILE_LITERAL_HOSTS:
                for arg in args:
                    if _direct_aggregate_arg_profile_mismatch(arg):
                        return self._add(
                            "unsupported_operation", at, "profile_difference"
                        )
            if name == "IFERROR" and (
                _may_yield_blank(
                    args[0],
                    input_kinds=self.input_kinds,
                    intermediate_names=self.intermediate_names,
                    cache=self._cache,
                )
                or _may_yield_blank(
                    args[1],
                    input_kinds=self.input_kinds,
                    intermediate_names=self.intermediate_names,
                    cache=self._cache,
                )
            ):
                # Worksheet IFERROR turns blank into ""; primitives keep blank.
                return self._add("unsupported_operation", at, "profile_difference")
            return _Node("call", name, tuple(args))
        if node.kind == "array":
            return self._add("unsupported_operation", at, "array_constant")
        if node.kind == "ident":
            return self._add("unsupported_operation", at, "defined_name")
        return self._add("unsupported_operation", at, node.kind)

    def _flatten_range_args(
        self,
        at: str,
        sheet: str,
        start: str,
        end: str,
        aggregate: str,
        *,
        written_sheet: str | None,
    ) -> list[_Node]:
        sheet_name = _resolve(self.model, sheet, "A1").rsplit("!", 1)[0]
        start_bare = _canonical(start.replace("$", ""))
        end_bare = _canonical(end.replace("$", ""))
        count = _rect_size(start_bare, end_bare)
        if count > 255:
            self._add("resource_limit", at, f"flatten count {count}")
            return []
        cells = _rect_cells(sheet_name, start_bare, end_bare)
        try:
            start_ref = CellReference.parse(start, written_sheet)
            end_ref = CellReference.parse(end, None)
        except ValueError:
            start_ref = CellReference.parse(start_bare, written_sheet)
            end_ref = CellReference.parse(end_bare, None)
        args: list[_Node] = []
        for key in cells:
            name = self.cell_to_name.get(key)
            if name is None and self.form == "set" and key in self.intermediate_names:
                name = self.intermediate_names[key]
            # Folded ranges consume one occurrence per cell, including intermediates.
            if name is not None:
                if name in self.range_input_names:
                    self._add("invalid_input", at, "scalar_into_range_input")
                    return []
                # Retain per-cell anchors from the written range so place can
                # restore $ contexts when fold is skipped. Last `!` — sheet
                # names may contain `!` (same as resolve_output / host sheet).
                _sheet, address = key.rsplit("!", 1)
                row_abs, col_abs = _range_cell_anchors(
                    address, start_bare, end_bare, start_ref, end_ref
                )
                cell_ref = CellReference(
                    _coordinates(address)[0],
                    _coordinates(address)[1],
                    written_sheet,
                    row_abs,
                    col_abs,
                )
                self._record_occurrence(
                    name, {**_occurrence(at, cell_ref, written_sheet), "flattened": True}
                )
                args.append(_Node("input", name))
                continue
            cell = self.graph.cells.get(key, {})
            if "formula" not in cell:
                self._add("invalid_input", key, "range_requires_input")
                return []
            tree = self.lower_cell(key)
            if aggregate in _PROFILE_LITERAL_HOSTS and (
                _tree_has_bool_or_text_literal(tree)
                or (aggregate in _BLANK_ZERO_INLINE_HOSTS
                    and _has_blank_result_passthrough(tree, self.input_kinds))
            ):
                self._add("unsupported_operation", at, "profile_difference")
                return []
            if tree.kind not in {"binary", "call", "input", "native_value"}:
                self._add("invalid_input", key, "range_requires_input")
                return []
            if tree.kind in {"binary", "call"} and not _scalar_flatten_root(tree):
                self._add("invalid_input", key, "range_requires_input")
                return []
            if _tree_has_range_input(tree, self.range_input_names):
                self._add("invalid_input", at, "range_requires_input")
                return []
            args.append(tree)
        self._record_flattened(
            {
                "at": at,
                "sheet": sheet_name,
                "start": start_bare,
                "end": end_bare,
                "function": aggregate,
                "cells": cells,
                "qualified": written_sheet is not None,
                "anchors": {
                    "start": {
                        "row_absolute": start_ref.row_absolute,
                        "column_absolute": start_ref.column_absolute,
                    },
                    "end": {
                        "row_absolute": end_ref.row_absolute,
                        "column_absolute": end_ref.column_absolute,
                    },
                },
            }
        )
        return args


def _intermediate_name(key: str, used: set[str]) -> str:
    sheet, address = _split_key(key)
    base = address.lower()
    if base not in used and _NAME.fullmatch(base):
        return base
    sheet_part = re.sub(r"[^A-Za-z0-9_]", "_", sheet).lower()
    if sheet_part[:1].isdigit():
        sheet_part = "_" + sheet_part
    candidate = f"{sheet_part[:48]}_{base}"
    if _NAME.fullmatch(candidate) and candidate not in used:
        return candidate
    index = 2
    while True:
        suffix = f"_{index}"
        name = candidate[:64 - len(suffix)] + suffix
        if name not in used and _NAME.fullmatch(name):
            return name
        index += 1


def _binding_copy(model: dict, key: str) -> dict[str, Any] | None:
    for name, binding in model.get("inputs", {}).items():
        if _resolve(model, binding["sheet"], binding["address"]) == key:
            copied = {
                "kind": binding["kind"],
                "required": binding.get("required", True),
            }
            for field in ("min", "max", "choices"):
                if field in binding:
                    copied[field] = binding[field]
            return copied
    return None


def _node_to_expression(node: _Node) -> Expression:
    from .primitives import MISSING

    if node.kind == "input":
        return Expression.input(str(node.value))
    if node.kind == "native_value":
        return Expression.literal(node.value)
    if node.kind == "missing":
        return Expression.literal(MISSING)
    if node.kind == "call":
        return Expression.call(
            str(node.value), *(_node_to_expression(child) for child in node.children)
        )
    if node.kind == "binary":
        return Expression.binary(
            str(node.value),
            _node_to_expression(node.children[0]),
            _node_to_expression(node.children[1]),
        )
    raise PrimitiveError("invalid_expression", f"cannot build expression from {node.kind}")


def extract(
    snapshot: Mapping[str, Any],
    output: str,
    inputs: Mapping[str, str],
    form: str = "inline",
    *,
    revision: int | None = None,
    fingerprint: str | None = None,
) -> dict[str, Any]:
    """Extract a composition from one output's input-bounded dependency closure.

    Returns ``{"composition": ..., "extraction": ...}`` or
    ``{"blockers": [...]}`` with no partial composition.
    """
    if form not in {"inline", "set"}:
        raise ToolkitError("invalid_input", "form must be 'inline' or 'set'")
    model = _normalize_model(dict(snapshot))
    output_key = _resolve_output(model, output)
    cell_to_name, range_to_name, name_targets = _input_maps(model, inputs)
    stop = set(cell_to_name)
    # Range-shaped inputs: every cell in the rectangle is a stop.
    graph = _Graph.build(model)
    closure, early = _input_bounded_closure(graph, output_key, stop)
    if not closure and early:
        return {"blockers": early}
    # Output itself must be a formula cell (or an error we report).
    if output_key in stop:
        return {
            "blockers": [
                _blocker("invalid_input", output_key, "output cannot be a chosen input")
            ]
        }

    formula_cells = [
        key
        for key in closure
        if key in graph.formulas or "formula" in graph.cells.get(key, {})
    ]
    # Stable intermediate names for set form / flattening references.
    # Reserve the workbook output name first so an auto intermediate cannot
    # collide with it and silently overwrite a set member.
    used_names = set(cell_to_name.values())
    out_name = None
    for name, binding in model.get("outputs", {}).items():
        if _resolve(model, binding["sheet"], binding["address"]) == output_key:
            if _NAME.fullmatch(name):
                out_name = name
                used_names.add(name)
            break
    intermediate_names: dict[str, str] = {}
    for key in sorted(formula_cells):
        if key == output_key:
            continue
        name = _intermediate_name(key, used_names)
        used_names.add(name)
        intermediate_names[key] = name
    if output_key in formula_cells:
        intermediate_names[output_key] = out_name or _intermediate_name(output_key, used_names)

    input_kinds: dict[str, str | None] = {}
    for key, name in cell_to_name.items():
        binding = _binding_copy(model, key)
        input_kinds[name] = binding["kind"] if binding else None
        # Caller may pass kinds via workbook inputs only; rectangle inputs have no kind.

    lowering = _Lowering(
        model=model,
        graph=graph,
        cell_to_name=cell_to_name,
        range_to_name=range_to_name,
        input_kinds=input_kinds,
        form=form,
        intermediate_names=intermediate_names,
    )
    blockers = list(early)

    try:
        if form == "inline":
            root = lowering.lower_cell(output_key)
            blockers.extend(lowering.blockers)
            if blockers:
                return {"blockers": _unique_blockers(blockers)}
            # Blank input as the formula result stores 0.0 on the grid but
            # None in the composition evaluator — refuse the mismatch.
            if _has_blank_result_passthrough(root, input_kinds):
                return {
                    "blockers": [
                        _blocker(
                            "unsupported_operation",
                            output_key,
                            "profile_difference",
                        )
                    ]
                }
            expression = _node_to_expression(root)
            names, _ = _preflight(expression._root)
            # Resource limits on the inlined tree.
            node_count = _count_nodes(expression._root)
            depth = _max_depth(expression._root)
            if node_count > MAX_NODES or depth > MAX_DEPTH:
                return {
                    "blockers": [
                        _blocker(
                            "resource_limit",
                            output_key,
                            f"nodes={node_count} depth={depth}",
                        )
                    ]
                }
            composition: Any = expression.to_dict()
        else:
            members: dict[str, Any] = {}
            # Postorder supplies the IFERROR blank check with completed dependencies.
            # Lower each member once so occurrence records never need a warm-up pass.
            for key in formula_cells:
                # Clear per-cell blocker accumulation carefully: lower each cell's
                # own formula without inlining other formula cells.
                cell_formula = graph.cells[key]["formula"]
                try:
                    parsed = parse_expression(cell_formula)
                except (ValueError, TypeError, RecursionError) as error:
                    blockers.append(_blocker("parse_error", key, str(error)))
                    continue
                if key in (graph.named or ()):
                    blockers.append(_blocker("unsupported_operation", key, "defined_name"))
                    continue
                before = len(lowering.blockers)
                lowered = lowering.lower_node(parsed, key, under_aggregate=None)
                if len(lowering.blockers) > before:
                    continue
                if _has_blank_result_passthrough(lowered, input_kinds):
                    blockers.append(
                        _blocker(
                            "unsupported_operation",
                            key,
                            "profile_difference",
                        )
                    )
                    continue
                # Keep member trees in `_cache` for IFERROR blank resolution when
                # a later member references this intermediate by name.
                lowering._cache[key] = lowered
                envelope = _node_to_expression(lowered).to_dict()
                # Explicit source identity so place can disambiguate members that
                # lower to the same expression tree (e.g. $A$1+1 vs A1+1).
                envelope["source_cell"] = key
                members[intermediate_names[key]] = envelope
            blockers.extend(lowering.blockers)
            if blockers:
                return {"blockers": _unique_blockers(blockers)}
            composition = {"form": "set", "members": members}
    except (PrimitiveError, ToolkitError) as error:
        code = getattr(error, "code", "invalid_expression")
        return {"blockers": [_blocker(code, output_key, str(error))]}

    # Build extraction record.
    output_name = None
    for name, binding in model.get("outputs", {}).items():
        if _resolve(model, binding["sheet"], binding["address"]) == output_key:
            output_name = name
            break
    record_inputs: dict[str, Any] = {}
    for name, target in name_targets.items():
        entry: dict[str, Any] = {
            "occurrences": lowering.occurrences.get(name, []),
        }
        if ":" in target.split("!", 1)[-1]:
            entry["range"] = target
        else:
            entry["cell"] = target
        binding = None
        if ":" not in target.split("!", 1)[-1]:
            binding = _binding_copy(model, target)
        if binding is not None:
            entry["binding"] = binding
        record_inputs[name] = entry

    intermediates = []
    for key, name in sorted(intermediate_names.items(), key=lambda item: item[0]):
        if key == output_key and form == "inline":
            continue
        if key not in formula_cells:
            continue
        entry: dict[str, Any] = {
            "cell": key,
            "name": name,
            "formula": graph.cells[key].get("formula") or graph.formulas.get(key),
            "inlined_count": lowering._inline_counts.get(key, 0 if form == "set" else 1),
        }
        # Set-form members that reference this intermediate need per-occurrence
        # anchors (e.g. $B$1 vs B1) on place.
        if form == "set":
            entry["member_expression"] = composition["members"][name]["expression"]
        occs = lowering.occurrences.get(name) or []
        if occs:
            entry["occurrences"] = occs
        intermediates.append(entry)

    extraction = {
        "schema_version": 1,
        "source": {
            "kind": "toolkit_snapshot",
            "fingerprint": fingerprint or _fingerprint_document(model),
            "revision": 0 if revision is None else revision,
        },
        "output": {"cell": output_key, **({"name": output_name} if output_name else {})},
        "inputs": record_inputs,
        "intermediates": intermediates,
        "range_flattened": lowering.range_flattened,
        "rewrites": lowering.rewrites,
        "form": form,
    }
    return {"composition": composition, "extraction": extraction}


def _unique_blockers(blockers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple] = set()
    out = []
    for item in blockers:
        key = (item.get("code"), item.get("cell"), item.get("detail"))
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _count_nodes(node: _Node) -> int:
    count = 0
    pending = [node]
    while pending:
        current = pending.pop()
        count += 1
        pending.extend(current.children)
    return count


def _max_depth(node: _Node) -> int:
    deepest = 1
    pending = [(node, 1)]
    while pending:
        current, depth = pending.pop()
        deepest = max(deepest, depth)
        pending.extend((child, depth + 1) for child in current.children)
    return deepest


def _binding_to_node(
    name: str,
    binding: Any,
    at_sheet: str,
    occurrence_index: dict[str, int],
) -> _Node:
    if isinstance(binding, list):
        # Lists are handled by ``_expanded_binding_node``; a bare list here is a
        # programming error in the merge path.
        raise ToolkitError("invalid_input", f"use place() occurrence expansion for {name}")
    if isinstance(binding, dict) and "occurrences" in binding:
        return _binding_to_node(name, binding["occurrences"], at_sheet, occurrence_index)
    if isinstance(binding, dict) and ("cell" in binding or "range" in binding):
        text = binding.get("cell") or binding.get("range")
        return _binding_to_node(name, text, at_sheet, occurrence_index)
    if not isinstance(binding, str):
        raise ToolkitError("invalid_input", f"invalid binding for {name}")
    _refuse_illegal_binding_form(binding)
    if ":" in binding.split("!", 1)[-1]:
        sheet, start, end = _parse_range_binding(binding)
        try:
            start_ref = CellReference.parse(start, sheet)
            end_ref = CellReference.parse(end, None)
        except ValueError as error:
            raise ToolkitError("invalid_input", str(error)) from error
        start_addr = start_ref.render(qualified=False)
        end_addr = end_ref.render(qualified=False)
        sheet_name = sheet
        qualified = sheet_name is not None and sheet_name != at_sheet
        # Keep developer-declared sheet even when same-sheet if they wrote it.
        written_sheet = sheet if "!" in binding else None
        return _Node(
            "range",
            (
                start_addr,
                end_addr,
                written_sheet if written_sheet is not None else (sheet_name if qualified else None),
            ),
        )
    sheet, ref = _parse_a1(binding)
    written_sheet = sheet
    # Same-sheet unqualified when the binding string had no sheet.
    sheet_for_node = written_sheet
    if written_sheet is None:
        sheet_for_node = None
    return _Node("cell", (ref.render(qualified=False), sheet_for_node))


def _parse_range_binding(text: str) -> tuple[str | None, str, str]:
    _refuse_illegal_binding_form(text)
    sheet, rest = _split_sheet_address(text.strip())
    if ":" not in rest:
        raise ToolkitError("invalid_input", "expected a range binding")
    start, end = rest.split(":", 1)
    if "!" in start or "!" in end:
        raise ToolkitError("invalid_input", "3D references are not allowed")
    try:
        CellReference.parse(start, sheet)
        CellReference.parse(end, sheet)
    except ValueError as error:
        raise ToolkitError("invalid_input", str(error)) from error
    return sheet, start, end


def _composition_root(composition: Mapping[str, Any] | Expression) -> _Node:
    if isinstance(composition, Expression):
        return composition._root
    if not isinstance(composition, Mapping):
        raise ToolkitError("invalid_expression", "composition must be an expression envelope")
    if composition.get("form") == "set":
        raise ToolkitError("invalid_input", "place a set member, not the whole set")
    # Expression.from_dict already ignores optional source_cell; pass through
    # without rebuilding the envelope (keeps the expression tree shared).
    data = composition if type(composition) is dict else dict(composition)
    return Expression.from_dict(data)._root


def _occurrences_for_member(
    occurrences: list[Any],
    at_cell: str | None,
    *,
    set_form: bool,
) -> list[Any]:
    """Scope occurrences to the placed set member; keep full order for inline."""
    if not set_form or not at_cell or not occurrences:
        return list(occurrences)
    scoped = [
        occ
        for occ in occurrences
        if isinstance(occ, Mapping) and occ.get("at") == at_cell
    ]
    return scoped


def _member_source(
    root: _Node,
    composition: Mapping[str, Any] | Expression,
    extraction: Mapping[str, Any] | None,
    destination: str | None,
) -> str | None:
    """Find the original member before applying a destination or a fill offset.

    Prefer an explicit ``source_cell`` stamped at extract time so members that
    lower to the same expression (``$A$1+1`` vs ``A1+1``) stay distinct.
    """
    if not extraction or extraction.get("form") != "set":
        return destination
    doc = composition.to_dict() if isinstance(composition, Expression) else composition
    explicit = doc.get("source_cell") if isinstance(doc, Mapping) else None
    if isinstance(explicit, str) and explicit:
        return explicit
    expression = json.dumps(doc["expression"], sort_keys=True)
    matches = [
        item["cell"] for item in extraction.get("intermediates", [])
        if json.dumps(item.get("member_expression"), sort_keys=True) == expression
    ]
    # Older records omit the expression. Match their per-cell reference
    # counts once, retaining duplicates such as A1+A1.
    if not matches and not any(
        "member_expression" in item for item in extraction.get("intermediates", [])
    ):
        wanted = Counter(str(node.value) for node in _walk(root) if node.kind == "input")
        observed: dict[str, Counter[str]] = defaultdict(Counter)
        for name, meta in [
            *extraction.get("inputs", {}).items(),
            *((item.get("name"), item) for item in extraction.get("intermediates", [])),
        ]:
            if name:
                for occurrence in meta.get("occurrences", []):
                    observed[occurrence["at"]][name] += 1
        matches = [cell for cell, counts in observed.items() if counts == wanted]
    if not matches or destination in matches:
        return destination
    if len(matches) != 1:
        raise ToolkitError("invalid_input", "ambiguous set member source")
    return matches[0]


def _merge_bindings(
    bindings: Mapping[str, Any],
    extraction: Mapping[str, Any] | None,
    *,
    at_cell: str | None = None,
    at_sheet: str | None = None,
) -> dict[str, Any]:
    """Merge caller bindings with extraction occurrences for round-trip place."""
    merged: dict[str, Any] = dict(bindings)
    if extraction is None:
        return merged
    set_form = extraction.get("form") == "set"
    record_inputs = extraction.get("inputs", {})
    for name, meta in record_inputs.items():
        if name in merged and not isinstance(merged[name], list):
            # Expand a single A1 into per-occurrence forms when the record has them.
            text = merged[name]
            if isinstance(text, dict):
                continue
            occurrences = _occurrences_for_member(
                meta.get("occurrences") or [], at_cell, set_form=set_form
            )
            if not occurrences:
                continue
            expanded = []
            for occ in occurrences:
                expanded.append({"binding": text, "occurrence": occ})
            merged[name] = expanded
        elif name not in merged:
            cell = meta.get("cell") or meta.get("range")
            occurrences = _occurrences_for_member(
                meta.get("occurrences") or [], at_cell, set_form=set_form
            )
            if occurrences and cell:
                merged[name] = [{"binding": cell, "occurrence": occ} for occ in occurrences]
            elif cell:
                merged[name] = cell
    # Set-form intermediates: keep Sheet!A1 when the place sheet differs so a
    # cross-sheet reference does not silently retarget; same-sheet stays bare.
    # Expand recorded occurrences so $B$1 vs B1 survive round-trip place.
    for item in extraction.get("intermediates", []):
        name = item.get("name")
        cell = item.get("cell")
        if not (name and cell) or name in merged:
            continue
        if "!" in cell:
            sheet_part, address = cell.rsplit("!", 1)
            if at_sheet is not None and sheet_part == at_sheet:
                binding_text = address
            else:
                binding_text = cell
        else:
            binding_text = cell
        occurrences = _occurrences_for_member(
            item.get("occurrences") or [], at_cell, set_form=set_form
        )
        if occurrences:
            merged[name] = [
                {"binding": cell, "occurrence": occ} for occ in occurrences
            ]
        else:
            merged[name] = binding_text
    return merged


def _expanded_binding_node(
    name: str,
    binding: Any,
    at_sheet: str,
    occurrence_index: dict[str, int],
) -> _Node:
    if isinstance(binding, list):
        index = occurrence_index.get(name, 0)
        if index >= len(binding):
            # Reuse the last / only form when placing across a range with fewer
            # recorded occurrences than cells (pattern copy).
            if not binding:
                raise ToolkitError("invalid_input", f"unbound input {name}")
            item = binding[min(index, len(binding) - 1)]
        else:
            item = binding[index]
            occurrence_index[name] = index + 1
        if isinstance(item, dict) and "binding" in item and "occurrence" in item:
            return _apply_occurrence(item["binding"], item["occurrence"], at_sheet)
        if isinstance(item, dict) and "at" in item:
            # Bare occurrence without address — invalid unless paired.
            raise ToolkitError("invalid_input", f"incomplete occurrence for {name}")
        return _binding_to_node(name, item, at_sheet, {})
    return _binding_to_node(name, binding, at_sheet, occurrence_index)


def _binding_sheet_for_node(
    sheet: str | None, *, qualified: bool, at_sheet: str
) -> str | None:
    """Qualify when the record was qualified, or the destination is off the place sheet.

    Extraction merge always supplies ``Sheet!A1`` text, so a bare ``!`` in the
    binding string is not enough to force qualification — that would break
    same-sheet round-trips. Cross-sheet destinations must stay qualified even
    when the original occurrence was unqualified.
    """
    if sheet is None:
        return None
    if qualified or sheet != at_sheet:
        return sheet
    return None


def _orient_range_endpoints(
    binding_start: str,
    binding_end: str,
    occ_start: str | None,
    occ_end: str | None,
) -> tuple[str, str]:
    """Map formula endpoint orientation onto the caller's binding rectangle.

    Matched range inputs store the binding in caller order (e.g. ``A1:A2``) while
    the formula may have written the opposite corners (``A$2:A1``). Anchors are
    attached to those written endpoints, so place must restore that orientation
    rather than applying start/end anchors to the binding's start/end order.
    """
    if not isinstance(occ_start, str) or not isinstance(occ_end, str):
        return binding_start, binding_end
    try:
        os_r, os_c = _coordinates(_canonical(occ_start.replace("$", "")))
        oe_r, oe_c = _coordinates(_canonical(occ_end.replace("$", "")))
        bs_r, bs_c = _coordinates(_canonical(binding_start.replace("$", "")))
        be_r, be_c = _coordinates(_canonical(binding_end.replace("$", "")))
    except (TypeError, ValueError):
        return binding_start, binding_end
    o_r1, o_r2 = min(os_r, oe_r), max(os_r, oe_r)
    o_c1, o_c2 = min(os_c, oe_c), max(os_c, oe_c)
    b_r1, b_r2 = min(bs_r, be_r), max(bs_r, be_r)
    b_c1, b_c2 = min(bs_c, be_c), max(bs_c, be_c)
    if (o_r2 - o_r1, o_c2 - o_c1) != (b_r2 - b_r1, b_c2 - b_c1):
        return binding_start, binding_end
    return (
        _address(b_r1 + (os_r - o_r1), b_c1 + (os_c - o_c1)),
        _address(b_r1 + (oe_r - o_r1), b_c1 + (oe_c - o_c1)),
    )


def _apply_occurrence(text: str, occ: Mapping[str, Any], at_sheet: str) -> _Node:
    """Apply recorded anchors / qualification onto a binding address."""
    if not isinstance(text, str):
        raise ToolkitError("invalid_input", "binding address must be text")
    # Spec D3: validate the caller's binding before occurrence may drop the sheet.
    _refuse_illegal_binding_form(text)
    if ":" in text.split("!", 1)[-1]:
        sheet, bind_start, bind_end = _parse_range_binding(text)
        oriented_start, oriented_end = _orient_range_endpoints(
            bind_start,
            bind_end,
            occ.get("start_address") if isinstance(occ.get("start_address"), str) else None,
            occ.get("end_address") if isinstance(occ.get("end_address"), str) else None,
        )
        # Same-orient: keep the caller's binding text so explicit $ survives.
        # Reverse-orient: use remapped bare corners + occurrence anchors.
        if (
            _canonical(oriented_start.replace("$", ""))
            == _canonical(bind_start.replace("$", ""))
            and _canonical(oriented_end.replace("$", ""))
            == _canonical(bind_end.replace("$", ""))
        ):
            start, end = bind_start, bind_end
        else:
            start, end = oriented_start, oriented_end
        anchors = occ.get("anchors", {})
        start_abs = anchors.get("start", {})
        end_abs = anchors.get("end", {})
        try:
            written_start = CellReference.parse(start, sheet)
            written_end = CellReference.parse(end, None)
            start_ref = CellReference.parse(start.replace("$", ""), sheet)
            end_ref = CellReference.parse(end.replace("$", ""), None)
        except ValueError as error:
            raise ToolkitError("invalid_input", str(error)) from error
        # Prefer $ from the caller's binding text when present.
        start_row_abs = (
            written_start.row_absolute
            if "$" in start
            else bool(start_abs.get("row_absolute", False))
        )
        start_col_abs = (
            written_start.column_absolute
            if "$" in start
            else bool(start_abs.get("column_absolute", False))
        )
        end_row_abs = (
            written_end.row_absolute if "$" in end else bool(end_abs.get("row_absolute", False))
        )
        end_col_abs = (
            written_end.column_absolute
            if "$" in end
            else bool(end_abs.get("column_absolute", False))
        )
        start_ref = CellReference(
            start_ref.row, start_ref.column, sheet, start_row_abs, start_col_abs
        )
        end_ref = CellReference(
            end_ref.row, end_ref.column, None, end_row_abs, end_col_abs
        )
        sheet_for_node = _binding_sheet_for_node(
            sheet, qualified=bool(occ.get("qualified")), at_sheet=at_sheet
        )
        return _Node(
            "range",
            (start_ref.render(qualified=False), end_ref.render(qualified=False), sheet_for_node),
        )
    sheet, address = _split_sheet_address(text.strip())
    anchors = occ.get("anchors", {})
    try:
        written = CellReference.parse(address, sheet)
        bare = CellReference.parse(address.replace("$", ""), sheet)
    except ValueError as error:
        raise ToolkitError("invalid_input", str(error)) from error
    if "$" in address:
        row_abs, col_abs = written.row_absolute, written.column_absolute
    else:
        row_abs = bool(anchors.get("row_absolute", bare.row_absolute))
        col_abs = bool(anchors.get("column_absolute", bare.column_absolute))
    ref = CellReference(bare.row, bare.column, sheet, row_abs, col_abs)
    sheet_for_node = _binding_sheet_for_node(
        sheet, qualified=bool(occ.get("qualified")), at_sheet=at_sheet
    )
    return _Node("cell", (ref.render(qualified=False), sheet_for_node))


def _fold_range_endpoint(address: str, anchors: Mapping[str, Any] | None) -> str:
    """Re-apply recorded absolute anchors onto a bare A1 endpoint."""
    try:
        bare = CellReference.parse(address.replace("$", ""), None)
    except ValueError:
        return address
    anchors = anchors or {}
    ref = CellReference(
        bare.row,
        bare.column,
        None,
        bool(anchors.get("row_absolute", False)),
        bool(anchors.get("column_absolute", False)),
    )
    return ref.render(qualified=False)


def _fold_flattened(
    root: _Node,
    extraction: Mapping[str, Any] | None,
    member_cells: Mapping[str, str] | None = None,
    *,
    caller_bindings: Mapping[str, Any] | None = None,
    source: str | None = None,
    at_sheet: str | None = None,
) -> _Node:
    """Fold an aggregate of contiguous set-form intermediates back into a range.

    Operates on the composition tree (input nodes) before cell substitution.
    Skips the fold when the caller rebound any intermediate away from the
    recorded range, so explicit destinations are honored. Applies to every
    Spec D2 flatten host (SUM / AVERAGE / MIN / MAX / COUNT).

    Folded inputs become a ``fold_consume`` wrapper around the restored range so
    substitution advances occurrence cursors at the fold's tree position — not
    before earlier references in the same expression.
    """
    if extraction is None:
        return root
    flattened = extraction.get("range_flattened") or []
    if not flattened:
        return root
    if member_cells is None:
        member_cells = {
            item["name"]: item["cell"]
            for item in extraction.get("intermediates", [])
            if "name" in item
        }
    # Scalar inputs flattened from a range also participate in fold restoration.
    name_to_cell = dict(member_cells)
    for name, meta in (extraction.get("inputs") or {}).items():
        if isinstance(meta, Mapping) and "cell" in meta and name not in name_to_cell:
            name_to_cell[name] = meta["cell"]
    caller_keys = set(caller_bindings or ())
    # Consume matching range occurrences in tree order so identical cell lists
    # with different anchors/qualification each restore their own context.
    remaining = list(flattened)

    def _restored_range_arg(entry: Mapping[str, Any], names: list[str]) -> _Node:
        start = _fold_range_endpoint(
            entry["start"], (entry.get("anchors") or {}).get("start")
        )
        end = _fold_range_endpoint(
            entry["end"], (entry.get("anchors") or {}).get("end")
        )
        range_sheet = entry.get("sheet")
        qualified = bool(entry.get("qualified"))
        if isinstance(range_sheet, str) and (
            qualified or (at_sheet is not None and range_sheet != at_sheet)
        ):
            sheet_for = range_sheet
        else:
            sheet_for = None
        # Defer occurrence advances to substitution (tree order).
        return _Node(
            "fold_consume",
            tuple(names),
            (_Node("range", (start, end, sheet_for)),),
        )

    # Keep positions as well as cell names. SUM(A1,A2,$A$1:$A$2) has two
    # identical windows but only the last one originated as a range.
    marks: dict[str, list[bool]] = {}
    for name, meta in [
        *extraction.get("inputs", {}).items(),
        *((item.get("name"), item) for item in extraction.get("intermediates", [])),
    ]:
        marks[name] = [
            bool(occ.get("flattened")) for occ in reversed(meta.get("occurrences", []))
            if extraction["form"] != "set" or not source or occ["at"] == source
        ]

    def fold(node: _Node) -> _Node:
        if not node.children:
            return node
        children = []
        flags = []
        for child in node.children:
            positions = marks.get(child.value) if child.kind == "input" else None
            flags.append(positions.pop() if positions else False)
            children.append(fold(child))
        children = tuple(children)
        node = _Node(node.kind, node.value, children) if children != node.children else node
        if node.kind != "call" or node.value not in _AGGREGATES:
            return node
        # Restore each recorded flattened range as a contiguous input window,
        # even when the aggregate also has other arguments (literals, extra refs).
        args = list(node.children)
        changed = True
        while changed and remaining:
            changed = False
            for entry_index, entry in enumerate(remaining):
                if entry.get("function") != node.value:
                    continue
                want = entry.get("cells")
                if not isinstance(want, list) or not want:
                    continue
                width = len(want)
                for start_i in range(0, len(args) - width + 1):
                    if not all(flags[start_i : start_i + width]):
                        continue
                    window = args[start_i : start_i + width]
                    if any(child.kind != "input" for child in window):
                        continue
                    names = [str(child.value) for child in window]
                    if any(name in caller_keys for name in names):
                        continue
                    cells = [name_to_cell.get(name) for name in names]
                    if cells != want:
                        continue
                    entry = remaining.pop(entry_index)
                    restored = _restored_range_arg(entry, names)
                    flags[start_i : start_i + width] = [False]
                    args = args[:start_i] + [restored] + args[start_i + width :]
                    changed = True
                    break
                if changed:
                    break
        if args != list(node.children):
            return _Node("call", str(node.value), tuple(args))
        return node

    return fold(root)


def render(
    composition: Mapping[str, Any] | Expression,
    bindings: Mapping[str, Any],
    *,
    sheet: str,
    extraction: Mapping[str, Any] | None = None,
    member_cells: Mapping[str, str] | None = None,
    at_cell: str | None = None,
) -> str:
    """Render one composition into a worksheet formula string for ``sheet``."""
    # Spec D3: form and shape refusals before any formula text.
    _check_binding_shapes(bindings, extraction)
    root = _composition_root(composition)
    source = _member_source(root, composition, extraction, at_cell)
    if extraction and extraction.get("form") == "set" and source:
        extraction = {
            **extraction,
            "range_flattened": [
                item for item in extraction.get("range_flattened", []) if item.get("at") == source
            ],
        }
    merged = _merge_bindings(bindings, extraction, at_cell=source, at_sheet=sheet)
    _check_binding_shapes(merged, extraction)
    # Authored compositions skip extract-time profile checks; refuse here so
    # place cannot emit formulas whose worksheet results diverge.
    _assert_placeable_profiles(root, _input_kinds_from_extraction(extraction))
    # Rebuild via Expression node walk using expanded bindings.
    occurrence_index: dict[str, int] = {}
    rewrites = list((extraction or {}).get("rewrites") or [])

    def sub(node: _Node) -> _Node:
        if node.kind == "input":
            name = str(node.value)
            if name not in merged:
                raise ToolkitError("invalid_input", f"unbound input {name}")
            return _expanded_binding_node(name, merged[name], sheet, occurrence_index)
        if node.kind == "fold_consume":
            # Advance at the fold's position so refs before the fold keep their
            # own occurrence metadata; refs after see the post-fold cursor.
            for name in node.value:
                occurrence_index[name] = occurrence_index.get(name, 0) + 1
            return sub(node.children[0])
        if node.kind == "native_value":
            value = node.value
            if type(value) in (int, float):
                return _Node("number", str(float(value)))
            if isinstance(value, ErrorValue):
                return _Node("literal", value)
            if value is None:
                raise ToolkitError("unsupported_operation", "blank_literal")
            if type(value) in (bool, str):
                return _Node("literal", value)
            raise ToolkitError("unsupported_operation", "array native_value")
        if node.kind == "missing":
            return _Node("missing")
        if node.kind in {"cell", "range", "number", "literal", "unary"}:
            # Already an evaluator node (e.g. after range folding).
            return node
        if node.kind == "call":
            return _Node("call", node.value, tuple(sub(child) for child in node.children))
        if node.kind == "binary":
            left, right = sub(node.children[0]), sub(node.children[1])
            if (
                rewrites
                and node.value == "-"
                and left.kind == "number"
                and float(left.value) == 0.0
            ):
                return _Node("unary", "-", (right,))
            return _Node("binary", node.value, (left, right))
        raise ToolkitError("invalid_expression", node.kind)

    folded = _fold_flattened(
        root,
        extraction,
        member_cells,
        caller_bindings=bindings,
        source=source,
        at_sheet=sheet,
    )
    # Ensure every declared input is bound (after folding removes intermediates).
    declared = {
        child.value
        for child in _walk(folded)
        if child.kind == "input"
    }
    missing = sorted(declared - set(merged))
    if missing:
        raise ToolkitError("invalid_input", f"unbound input {missing[0]}")
    tree = sub(folded)
    return _render(tree)


def _walk(node: _Node):
    pending = [node]
    while pending:
        current = pending.pop()
        yield current
        pending.extend(current.children)


def place(
    composition: Mapping[str, Any] | Expression,
    bindings: Mapping[str, Any],
    result: str,
    *,
    extraction: Mapping[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Place a composition into ``result`` (one cell or a rectangle).

    Returns edit records ``[{sheet, address, formula}]`` and writes nothing.
    """
    if isinstance(composition, Mapping) and composition.get("form") == "set":
        raise ToolkitError(
            "invalid_input",
            "place each set member with place(member, ...)",
        )
    sheet, start, end = _parse_result(result)
    member_cells = None
    if extraction is not None:
        member_cells = {
            item["name"]: item["cell"]
            for item in extraction.get("intermediates", [])
            if "name" in item
        }
    r1, c1 = _coordinates(start)
    r2, c2 = _coordinates(end)
    first_r, last_r = sorted((r1, r2))
    first_c, last_c = sorted((c1, c2))
    edits: list[dict[str, str]] = []
    base_formula = render(
        composition, bindings, sheet=sheet, extraction=extraction, member_cells=member_cells,
        at_cell=f"{sheet}!{_address(first_r, first_c)}",
    )
    for row in range(first_r, last_r + 1):
        for col in range(first_c, last_c + 1):
            dr, dc = row - first_r, col - first_c
            address = _address(row, col)
            formula = base_formula
            if dr or dc:
                # Shift the rendered formula (anchors honored inside copy).
                from .expressions import copy_formula

                formula = copy_formula(formula, dr, dc)
            edits.append(
                {"sheet": sheet, "address": address, "formula": formula}
            )
    return edits


def _parse_result(result: str) -> tuple[str, str, str]:
    if not isinstance(result, str) or "!" not in result:
        raise ToolkitError("invalid_input", "result must be Sheet!A1 or Sheet!A1:B9")
    try:
        sheet, rest = _split_sheet_address(result.strip())
    except ToolkitError:
        raise ToolkitError("invalid_input", "3D result references are not allowed") from None
    if sheet is None:
        raise ToolkitError("invalid_input", "result must be Sheet!A1 or Sheet!A1:B9")
    if ":" in rest:
        start, end = rest.split(":", 1)
    else:
        start = end = rest
    if "!" in start or "!" in end:
        raise ToolkitError("invalid_input", "3D result references are not allowed")
    try:
        CellReference.parse(start.replace("$", ""), sheet)
        CellReference.parse(end.replace("$", ""), sheet)
    except ValueError as error:
        raise ToolkitError("invalid_input", str(error)) from error
    return sheet, _canonical(start.replace("$", "")), _canonical(end.replace("$", ""))


def normalize_formula(formula: str) -> _Node:
    """Parse-render-parse normalisation; callers compare numbers by value."""
    return parse_expression(_render(parse_expression(formula)))


def trees_equal_under_n(left: _Node, right: _Node) -> bool:
    """Parse-tree equality with number nodes compared by value, not token."""
    if left.kind != right.kind:
        return False
    if left.kind == "number":
        return float(left.value) == float(right.value)
    if left.kind in {"literal", "missing", "ident"}:
        return left.value == right.value
    if left.kind == "cell":
        return left.value == right.value
    if left.kind == "range":
        return left.value == right.value
    # Reference intersection and union nodes carry no value; their operands are
    # compared in order.
    if left.kind in {"unary", "postfix", "call", "binary", "intersect", "union"}:
        if left.value != right.value:
            return False
        if len(left.children) != len(right.children):
            return False
        return all(
            trees_equal_under_n(a, b) for a, b in zip(left.children, right.children)
        )
    if left.kind == "array":
        return left.value == right.value and all(
            trees_equal_under_n(a, b) for a, b in zip(left.children, right.children)
        )
    return False


def formulas_equal_under_n(left: str, right: str) -> bool:
    return trees_equal_under_n(normalize_formula(left), normalize_formula(right))


__all__ = [
    "extract",
    "formulas_equal_under_n",
    "normalize_formula",
    "place",
    "render",
    "trees_equal_under_n",
]
