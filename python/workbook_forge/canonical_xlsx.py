"""Export and reimport the canonical workbook model as OOXML.

The serialized workbook model remains the source of truth. The dict passed to
the package writer is an OOXML buffer for this call, not a second model.

v1 does not place worksheet spill cells. Array results and stored array/spill
formulas fail closed with ``array_spill_refused``. That refusal is not a
passing spill test.
"""

from __future__ import annotations

import tempfile
import unicodedata
import zipfile
from pathlib import Path
from typing import Any, Iterable, Mapping

from xml.etree import ElementTree as ET

from workbook_forge import DefinedNames, ErrorValue, analyze_formula
from workbook_forge.evidence import EvidenceRefusal, FunctionEvidence, gate_refusals
from workbook_forge.model import (
    SCHEMA_VERSION,
    MODEL_VERSION,
    Cell,
    Formula,
    Provenance,
    Sheet,
    Workbook,
    calculate,
    cell_map_dimensions,
    workbook_defined_names,
)
from workbook_forge.workbook import (
    Workbook as Package,
    OUTPUT_EXISTS_MESSAGE,
    _STORED_NUMBER,
    _cell_position,
    _q,
    link_new,
    require_safe_zip_member_name,
)
from workbook_forge.xlsx import _fresh_parts, _styles, _xml

_GENERAL_FORMATS = frozenset({None, "General"})


class CanonicalPackageError(Exception):
    """The canonical workbook cannot be exported or imported under the v1 boundary."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


class EvidenceGateRefused(CanonicalPackageError):
    """Strict export refused cells whose functions lack current Excel evidence.

    ``code`` is ``evidence_insufficient``. ``refusals`` lists one
    :class:`workbook_forge.evidence.EvidenceRefusal` per cell and function.
    """

    def __init__(self, refusals: Iterable[EvidenceRefusal]):
        self.refusals = tuple(refusals)
        cells = sorted({f"{item.sheet}!{item.address}" for item in self.refusals})
        functions = sorted({item.function for item in self.refusals})
        listed = ", ".join(cells[:10]) + (" ..." if len(cells) > 10 else "")
        super().__init__(
            "evidence_insufficient",
            f"strict export refuses {len(cells)} cell(s) that depend on semantic, unclassified or "
            f"uncatalogued profile rules without a current Excel observation ({', '.join(functions)}): {listed}",
        )


def export_canonical(
    workbook: Workbook,
    output: str | Path,
    *,
    strict_evidence: bool = False,
    evidence: Mapping[str, FunctionEvidence] | None = None,
    evidence_root: str | Path | None = None,
) -> Path:
    """Write ``workbook`` to a new ``.xlsx`` file.

    Calculated scalar results are stored as Excel caches. Diagnostics stay
    formula text without a cache. An array result refuses the whole package
    before any file is published.

    ``strict_evidence=True`` opts in to the evidence gate: a formula cell that
    calls a function whose ``profile_class`` is ``semantic`` or
    ``unclassified`` (or that has no catalog entry) and that has no current
    ``excel_observed`` receipt is refused with :class:`EvidenceGateRefused`
    (``evidence_insufficient``) before any file is written. ``cosmetic``
    functions pass without an Excel observation. A reviewed subset is
    classified (``semantic`` and a few ``cosmetic``); most catalog functions
    remain ``unclassified`` and are still refused like ``semantic``. The
    default (``False``) keeps the existing behaviour. ``evidence`` and
    ``evidence_root`` override the checked-in catalog and repository root.
    """
    workbook.require_supported_versions()
    for sheet in workbook.sheets:
        _require_excel_sheet_name(sheet.name)
    if strict_evidence:
        _require_excel_evidence(workbook, evidence, evidence_root)
    calculated = calculate(workbook)
    spills = _spill_sites(calculated)
    if spills:
        listed = "; ".join(spills)
        raise CanonicalPackageError(
            "array_spill_refused",
            "v1 export refuses worksheet array-spill placement at "
            f"{listed}; spill cells are not written",
        )
    target = Path(output).resolve()
    if target.suffix.lower() != ".xlsx":
        raise CanonicalPackageError("invalid_output", "output must use the .xlsx extension")
    if target.exists():
        raise FileExistsError(OUTPUT_EXISTS_MESSAGE)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        parts = _fresh_parts(_ooxml_buffer(workbook))
    except ValueError as error:
        raise CanonicalPackageError("invalid_value", str(error)) from None
    _write_defined_names(parts, workbook)
    caches = _scalar_caches(calculated)
    with tempfile.TemporaryDirectory(prefix=".workbook-forge-", dir=target.parent) as folder:
        seed, staged = Path(folder) / "seed.xlsx", Path(folder) / "result.xlsx"
        with zipfile.ZipFile(seed, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for part, data in parts.items():
                require_safe_zip_member_name(part)
                archive.writestr(part, data)
        with Package.open(seed) as package:
            for (sheet, address), value in caches.items():
                package._write_formula_cache(sheet, address, value)
            package._request_recalculation()
            calc = package._changed_workbook.find(_q("calcPr"))
            if calc is not None:
                calc.set("fullPrecision", "1")
            package.save_as(staged)
        link_new(staged, target)
    return target


def import_canonical(path: str | Path) -> Workbook:
    """Read an ``.xlsx`` package into a canonical workbook.

    Formula caches land on ``Cell.value``. ``Formula.result`` stays empty until
    ``calculate``. Bindings are not stored in the package. Array and spill
    formulas raise ``array_spill_refused`` and return no workbook.
    """
    stored = read_package(path)
    spills = [item for item in stored["cells"] if item["spill"]]
    if spills:
        listed = "; ".join(
            f"{item['sheet']}!{item['address']} ({item['spill']})" for item in spills
        )
        raise CanonicalPackageError(
            "array_spill_refused",
            "v1 import refuses worksheet array-spill placement at "
            f"{listed}; the spill region is not read into the model",
        )
    grouped = [item for item in stored["cells"] if item["group"]]
    if grouped:
        listed = "; ".join(
            f"{item['sheet']}!{item['address']} ({item['group']})" for item in grouped
        )
        raise CanonicalPackageError(
            "unsupported_formula_group",
            f"v1 canonical import refuses grouped formulas at {listed}",
        )
    untexted = [item for item in stored["cells"] if item["formula_without_text"]]
    if untexted:
        listed = "; ".join(f"{item['sheet']}!{item['address']}" for item in untexted)
        raise CanonicalPackageError(
            "unsupported_formula",
            f"formula cells with no formula text at {listed}; their stored values are not read as literals",
        )
    if stored.get("compatibility_version", 1) >= 3:
        # The fresh package would drop the setting, and the engines do not
        # calculate with Compatibility Version 3 semantics.
        raise CanonicalPackageError(
            "compat_version_3",
            "the workbook is set to Compatibility Version 3, which is outside the v1 "
            "canonical import and export profile",
        )
    if stored["date_system"] != "1900":
        raise CanonicalPackageError(
            "unsupported_package",
            f"date system {stored['date_system']} is outside the v1 canonical export profile",
        )
    sheets: list[Sheet] = []
    for name in stored["sheet_names"]:
        cells: dict[str, Cell] = {}
        for item in stored["cells"]:
            if item["sheet"] != name:
                continue
            formula = None
            if item["formula"] is not None:
                formula = Formula(item["formula"], (), None)
            cells[item["address"]] = Cell(
                item["address"],
                item["value"],
                item["data_type"],
                item["number_format"],
                formula,
                Provenance("imported", item["part"]),
            )
        sheets.append(Sheet(name, cells, cell_map_dimensions(cells)))
    return Workbook(
        SCHEMA_VERSION,
        MODEL_VERSION,
        {"defined_names": stored["defined_names"]},
        tuple(sheets),
        stored["source"],
        Provenance("imported", stored["workbook_part"]),
        None,
        (),
    )


def read_package(path: str | Path) -> dict[str, Any]:
    """Read stored cells, formula text, and spill markers. Does not calculate."""
    source = Path(path).resolve()
    cells: list[dict[str, Any]] = []
    with Package.open(source) as package:
        date_system = "1904" if package._uses_1904_date_system else "1900"
        compatibility_version = package._compatibility_version
        styles, _metadata = _styles(package)
        for sheet in package.sheet_names:
            for address, element in package._cells[sheet].items():
                _refuse_a_cell_that_would_be_misread(element, sheet, address)
                stored = package.get(sheet, address)
                attrs = dict(stored.formula_attributes)
                kind = stored.formula_kind
                spill = _spill_marker(kind, attrs, element.attrib)
                group = _group_marker(kind)
                formula = None
                value = None
                data_type = "blank"
                if stored.formula is not None:
                    formula = stored.formula if stored.formula.startswith("=") else f"={stored.formula}"
                if stored.formula is None or stored.value is not None:
                    value, data_type = _stored_value(stored.value)
                number_format = None
                if stored.style_id is not None:
                    if not 0 <= stored.style_id < len(styles):
                        raise CanonicalPackageError("package_damaged", f"invalid style index: {sheet}!{address}")
                    number_format = styles[stored.style_id].get("number_format")
                if number_format in _GENERAL_FORMATS:
                    number_format = None
                cells.append(
                    {
                        "sheet": sheet,
                        "address": address,
                        "formula": formula,
                        "value": value,
                        "data_type": data_type,
                        "number_format": number_format,
                        "spill": spill,
                        "group": group,
                        "formula_without_text": stored.formula is None and element.find(_q("f")) is not None,
                    }
                )
        sheet_names = list(package.sheet_names)
        for name in sheet_names:
            _require_excel_sheet_name(name)
        sheet_parts = dict(package._sheet_parts)
        workbook_part = package._workbook_part
        defined_names = _read_defined_names(package, sheet_names)
    for item in cells:
        item["part"] = sheet_parts[item["sheet"]]
    return {
        "source": str(source),
        "workbook_part": workbook_part,
        "date_system": date_system,
        "compatibility_version": compatibility_version,
        "sheet_names": sheet_names,
        "cells": cells,
        "defined_names": defined_names,
    }


def _require_excel_sheet_name(name: str) -> None:
    """Refuse a worksheet name Excel does not accept, as the toolkit and Rust do."""
    problem = None
    if not name:
        problem = "is empty"
    elif sum(2 if ord(char) > 0xFFFF else 1 for char in name) > 31:
        problem = "is longer than 31 characters"
    elif any(char in "[]:*?/\\" or unicodedata.category(char) == "Cc" for char in name):
        problem = "contains a character Excel does not allow ([ ] : * ? / \\ or a control character)"
    elif name.startswith("'") or name.endswith("'"):
        problem = "begins or ends with an apostrophe"
    if problem is not None:
        raise CanonicalPackageError("invalid_sheet", f"worksheet name {name!r} {problem}")


def _read_defined_names(package: Package, sheet_names: list[str]) -> list[dict[str, Any]]:
    """The workbook's ``definedName`` elements for ``metadata["defined_names"]``.

    Each keeps its attributes and text for export, plus the scope sheet by
    name (``localSheetId`` counts chartsheets too, and the fresh package
    renumbers). A name scoped to a sheet the model does not carry is left out
    and stays listed as not carried by intake."""
    root = package._parts[package._workbook_part]
    from workbook_forge.workbook import _safe_xml

    book = _safe_xml(root, package._workbook_part)
    entries = list(package.sheet_entry_names)
    names: list[dict[str, Any]] = []
    for node in book.findall(f"{_q('definedNames')}/{_q('definedName')}"):
        attributes = dict(node.attrib)
        table = DefinedNames.from_ooxml([(attributes, node.text or "")], entries)
        if not table.entries or (
            table.entries[0].sheet is not None and table.entries[0].sheet not in sheet_names
        ):
            continue
        entry = table.entries[0]
        names.append(
            {
                "name": entry.name,
                "sheet": entry.sheet,
                "formula": entry.formula,
                "hidden": entry.hidden,
                "attributes": attributes,
            }
        )
    return names


def _write_defined_names(parts: dict[str, bytes], workbook: Workbook) -> None:
    """Write ``metadata["defined_names"]`` back as ``definedNames``: the same
    attributes and text, ``localSheetId`` renumbered to the fresh sheet order."""
    names = workbook_defined_names(workbook)
    if not names or not names.entries:
        return
    order = [sheet.name for sheet in workbook.sheets]
    root = ET.fromstring(parts["xl/workbook.xml"])
    group = ET.Element(_q("definedNames"))
    for item, entry in zip(workbook.metadata["defined_names"], names.entries, strict=True):
        attributes = dict(item.get("attributes") or {"name": entry.name})
        if entry.sheet is not None:
            if entry.sheet not in order:
                raise CanonicalPackageError(
                    "unsupported_package",
                    f"defined name {entry.name} is scoped to sheet {entry.sheet}, which the workbook no longer has",
                )
            attributes["localSheetId"] = str(order.index(entry.sheet))
        else:
            attributes.pop("localSheetId", None)
        node = ET.SubElement(group, _q("definedName"), attributes)
        node.text = entry.formula
    sheets = root.find(_q("sheets"))
    index = list(root).index(sheets) + 1 if sheets is not None else len(root)
    root.insert(index, group)
    parts["xl/workbook.xml"] = _xml(root)


def compare_structure(source: Workbook, imported: Workbook) -> dict[str, Any]:
    """Compare sheets, addresses, formula text, number formats, and literals.

    Formula caches, dependencies, diagnostics, and provenance are not structure.
    Formula text that differs is returned as ``formula_rewrites``, not folded
    into a generic mismatch.
    """
    mismatches: list[dict[str, Any]] = []
    rewrites: list[dict[str, Any]] = []
    source_names = [sheet.name for sheet in source.sheets]
    imported_names = [sheet.name for sheet in imported.sheets]
    if source_names != imported_names:
        mismatches.append(
            {"kind": "sheets", "source": source_names, "imported": imported_names}
        )
    for name in source_names:
        if name not in imported_names:
            continue
        left = source.sheet(name)
        right = imported.sheet(name)
        assert left is not None and right is not None
        if left.dimensions != right.dimensions:
            mismatches.append(
                {
                    "kind": "dimensions",
                    "sheet": name,
                    "source": None if left.dimensions is None else list(left.dimensions),
                    "imported": None if right.dimensions is None else list(right.dimensions),
                }
            )
        left_addresses = set(left.cells)
        right_addresses = set(right.cells)
        if left_addresses != right_addresses:
            mismatches.append(
                {
                    "kind": "addresses",
                    "sheet": name,
                    "missing": sorted(left_addresses - right_addresses),
                    "added": sorted(right_addresses - left_addresses),
                }
            )
        for address in sorted(left_addresses & right_addresses):
            before = left.cells[address]
            after = right.cells[address]
            if before.number_format != after.number_format:
                mismatches.append(
                    {
                        "kind": "number_format",
                        "sheet": name,
                        "address": address,
                        "source": before.number_format,
                        "imported": after.number_format,
                    }
                )
            before_formula = None if before.formula is None else before.formula.expression
            after_formula = None if after.formula is None else after.formula.expression
            if _formula_key(before_formula) != _formula_key(after_formula):
                rewrites.append(
                    {
                        "sheet": name,
                        "address": address,
                        "exported": before_formula,
                        "reimported": after_formula,
                    }
                )
            elif before.formula is None and (
                before.data_type != after.data_type or before.value != after.value
            ):
                mismatches.append(
                    {
                        "kind": "literal",
                        "sheet": name,
                        "address": address,
                        "source": {"data_type": before.data_type, "value": before.value},
                        "imported": {"data_type": after.data_type, "value": after.value},
                    }
                )
    return {
        "match": not mismatches and not rewrites,
        "mismatches": mismatches,
        "formula_rewrites": rewrites,
    }


_COMPATIBILITY_PREFIXES = ("_XLFN._XLWS.", "_XLFN.", "_XLWS.", "_XLUDF.")


def _function_name(name: str) -> str:
    upper = name.upper()
    for prefix in _COMPATIBILITY_PREFIXES:
        if upper.startswith(prefix):
            return upper[len(prefix):]
    return upper


def _require_excel_evidence(
    workbook: Workbook,
    evidence: Mapping[str, FunctionEvidence] | None,
    evidence_root: str | Path | None,
) -> None:
    from workbook_forge import catalog

    graded = catalog.evidence_by_function() if evidence is None else {
        name.upper(): item for name, item in evidence.items()
    }
    root = Path(evidence_root) if evidence_root is not None else catalog.evidence_root()
    formula_cells: list[tuple[str, str, tuple[str, ...]]] = []
    arity_refusals: list[EvidenceRefusal] = []
    defined = workbook_defined_names(workbook)
    for sheet in workbook.sheets:
        for address, cell in sheet.cells.items():
            if cell.formula is None:
                continue
            try:
                names = analyze_formula(
                    cell.formula.expression,
                    names=defined,
                    sheet_name=sheet.name,
                ).functions
            except (TypeError, ValueError, RecursionError):
                # Forge cannot parse it, so it calculates nothing and the
                # export writes the formula text without a cache: no Forge
                # profile rule stands behind any value in that cell.
                continue
            formula_cells.append((sheet.name, address, tuple(_function_name(name) for name in names)))
            for name in _calls_outside_arity(cell.formula.expression, defined, sheet.name):
                item = graded.get(name)
                if item is not None and item.profile_class == "cosmetic":
                    arity_refusals.append(EvidenceRefusal(
                        sheet.name, address, name, item.evidence_grade, item.profile_class, "arity_profile",
                    ))
    refusals = gate_refusals(formula_cells, graded, root) + arity_refusals
    if refusals:
        raise EvidenceGateRefused(refusals)


def _calls_outside_arity(formula: str, names: DefinedNames | None, sheet_name: str) -> list[str]:
    """Name each call whose argument count is outside its catalog arity.

    Forge calculates such a call as ``#VALUE!``, a Workbook Forge arity
    profile (Excel rejects the formula), so a ``cosmetic`` class must not
    exempt it from the strict gate: ``PI(1)`` is gated, ``PI()`` is not.
    """
    from workbook_forge import _canonical_function_name, _Parser, catalog

    source = formula.strip()
    if source.startswith("="):
        source = source[1:]
    try:
        root = _Parser(source, None if names is None else names.scope(sheet_name)).parse()
    except Exception:  # noqa: BLE001 - analyze_formula already accepted it
        return []
    outside: list[str] = []
    pending = [root]
    while pending:
        node = pending.pop()
        if node.kind == "call":
            name = _function_name(_canonical_function_name(str(node.value)))
            try:
                entry = catalog.lookup_function(name)
            except Exception:  # noqa: BLE001 - uncatalogued: gate_refusals reports it
                entry = None
            arity = ((entry or {}).get("implementation") or {}).get("arity") or {}
            count = len(node.children)
            low, high = arity.get("min"), arity.get("max")
            if (low is not None and count < low) or (high is not None and count > high):
                outside.append(name)
        pending.extend(node.children)
    return outside


def _spill_sites(workbook: Workbook) -> list[str]:
    sites: list[str] = []
    for item in workbook.diagnostics:
        if item.message != "array results are unsupported":
            continue
        where = f"{item.sheet}!{item.address}"
        expression = ""
        function = item.function
        sheet = workbook.sheet(item.sheet or "")
        cell = None if sheet is None or item.address is None else sheet.cells.get(item.address)
        if cell is not None and cell.formula is not None:
            expression = cell.formula.expression
            if function is None:
                try:
                    names = analyze_formula(expression).functions
                except (TypeError, ValueError, RecursionError):
                    names = ()
                function = names[0] if names else None
        detail = expression or "array result"
        if function:
            detail = f"{function} {detail}"
        sites.append(f"{where} ({detail})")
    return sites


def _ooxml_buffer(workbook: Workbook) -> dict[str, Any]:
    sheets = []
    for sheet in workbook.sheets:
        cells: dict[str, Any] = {}
        for address, cell in sheet.cells.items():
            payload: dict[str, Any] = {}
            if cell.formula is not None:
                payload["formula"] = cell.formula.expression
            else:
                payload["value"] = cell.value
            if cell.number_format:
                payload["style"] = {"number_format": cell.number_format}
            cells[address] = payload
        sheets.append({"name": sheet.name, "cells": cells})
    return {"sheets": sheets}


def _scalar_caches(workbook: Workbook) -> dict[tuple[str, str], Any]:
    caches: dict[tuple[str, str], Any] = {}
    for sheet in workbook.sheets:
        for address, cell in sheet.cells.items():
            if cell.formula is None or cell.formula.result is None:
                continue
            result = cell.formula.result
            if isinstance(result, dict) and "error" in result:
                value: Any = ErrorValue(result["error"])
            else:
                value = result
            caches[(sheet.name, address)] = Package._normalize_formula_cache(
                value, sheet.name, address
            )
    return caches


_CELL_TYPES = frozenset({None, "n", "s", "str", "inlineStr", "b", "e"})


def _refuse_a_cell_that_would_be_misread(element: Any, sheet: str, address: str) -> None:
    kind = element.attrib.get("t")
    if kind not in _CELL_TYPES:
        what = "a date written as text" if kind == "d" else f"type {kind!r}"
        raise CanonicalPackageError(
            "unsupported_cell", f"{sheet}!{address} holds {what}, which would be read as plain text"
        )
    stored = element.find(_q("v"))
    if kind in (None, "n") and stored is not None and stored.text is not None:
        if _STORED_NUMBER.fullmatch(stored.text) is None:
            raise CanonicalPackageError(
                "unsupported_cell", f"{sheet}!{address} holds a number that is not written as a number"
            )


def _spill_marker(kind: str | None, attributes: dict[str, str], cell_attributes: dict[str, str]) -> str | None:
    folded = (kind or attributes.get("t") or "").casefold()
    ref = attributes.get("ref")
    if folded in {"shared", "datatable"}:
        # Their ref is the filled range. `_group_marker` reports them.
        return None
    if folded == "array":
        return f't="array"{f" ref={ref!r}" if ref else ""}'
    if ref and _multi_cell_ref(ref):
        return f"ref={ref!r}"
    if "cm" in cell_attributes:
        return "cell metadata cm"
    return None


def _group_marker(kind: str | None) -> str | None:
    folded = (kind or "").casefold()
    if folded in {"shared", "datatable"}:
        return folded
    return None


def _multi_cell_ref(reference: str) -> bool:
    parts = reference.split(":")
    if len(parts) != 2:
        return False
    try:
        start = _cell_position(parts[0].replace("$", ""))
        end = _cell_position(parts[1].replace("$", ""))
    except ValueError:
        return True
    return start != end


def _stored_value(value: Any) -> tuple[Any, str]:
    if value is None:
        return None, "blank"
    if isinstance(value, ErrorValue):
        return {"error": value.code, "message": None}, "error"
    if isinstance(value, bool):
        return value, "boolean"
    if isinstance(value, int):
        return value, "number"
    if isinstance(value, float):
        if value.is_integer() and abs(value) <= 2**53:
            return int(value), "number"
        return value, "number"
    if isinstance(value, str):
        return value, "text"
    raise CanonicalPackageError(
        "unsupported_package",
        f"stored cell value type {type(value).__name__} is outside the v1 canonical profile",
    )


def _formula_key(expression: str | None) -> str | None:
    if expression is None:
        return None
    text = expression.strip()
    if not text.startswith("="):
        text = "=" + text
    return text
