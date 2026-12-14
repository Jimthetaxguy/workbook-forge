"""Preservation-aware XLSX boundary for the independent workbook implementations.

The legacy adapter remains the bounded OOXML package reader and patch writer.
Imported bytes form an immutable baseline; export never reloads a mutable input
file and never lets stored formula caches become calculation inputs.

Import, fresh generation and preservation-aware patch stay in this module.
``import_xlsx`` is the orchestrator; ``_import_one_sheet`` and the inspect
metadata helpers feed it. ``_fresh_parts`` is generation, with
``_fresh_worksheet_part`` for each sheet; ``_patch_import`` is the imported
rewrite. The same seams exist in ``rust/src/xlsx/``.
"""

from __future__ import annotations

import copy
import json
import math
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from . import DefinedNames, ErrorValue
from . import xlsx_features as features
from .toolkit import WorkbookModel, _digest
from .workbook import (
    _STORED_NUMBER,
    COMPAT_V3_CALCULATION,
    OUTPUT_EXISTS_MESSAGE,
    CONTENT_TYPES,
    EXCEL_ERROR_CODES,
    NS,
    PKG_REL,
    REL_DOC,
    TABLE_CONTENT_TYPE,
    WORKBOOK_CONTENT_TYPE,
    WORKSHEET_CONTENT_TYPE,
    MAX_CALCULATION_REFERENCE_CELLS,
    MAX_PACKAGE_BYTES,
    MAX_PACKAGE_ENTRIES,
    MAX_XML_PART_BYTES,
    RANGE_RE,
    UnsupportedWorkbook,
    Workbook,
    WorkbookError,
    XML_NS,
    _XML_SERIALIZE_LOCK,
    _cell_address,
    _cell_position,
    _in_range,
    _normal_address,
    _q,
    _reference_bounds,
    _rewrite_ooxml_function_markers,
    _safe_xml,
    _string_part_text,
    _validate_xml_text,
    link_new,
)

STYLES_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"
# The built-in number formats that are the same in every language (ECMA-376
# part 1, 18.8.30). Ids 5 to 8, 23 to 36 and 41 to 44 depend on the locale and
# are left out. rust/src/xlsx/ holds the same table.
_BUILTIN_FORMATS = {
    0: "General",
    1: "0",
    2: "0.00",
    3: "#,##0",
    4: "#,##0.00",
    9: "0%",
    10: "0.00%",
    11: "0.00E+00",
    12: "# ?/?",
    13: "# ??/??",
    14: "mm-dd-yy",
    15: "d-mmm-yy",
    16: "d-mmm",
    17: "mmm-yy",
    18: "h:mm AM/PM",
    19: "h:mm:ss AM/PM",
    20: "h:mm",
    21: "h:mm:ss",
    22: "m/d/yy h:mm",
    37: "#,##0 ;(#,##0)",
    38: "#,##0 ;[Red](#,##0)",
    39: "#,##0.00;(#,##0.00)",
    40: "#,##0.00;[Red](#,##0.00)",
    45: "mm:ss",
    46: "[h]:mm:ss",
    47: "mmss.0",
    48: "##0.0E+0",
    49: "@",
}


@dataclass(frozen=True)
class _Baseline:
    source: Path
    parts: tuple[tuple[str, bytes], ...]
    infos: tuple[zipfile.ZipInfo, ...]
    comment: bytes
    document_json: str
    uses_1904_date_system: bool
    # Sheet name -> merged ranges (column, row, column, row). Non-anchor cells
    # inside those ranges cannot receive an inserted cell.
    merged: tuple[tuple[str, tuple[tuple[int, int, int, int], ...]], ...]
    # The workbook's Compatibility Version; 3 or later blocks formula edits.
    compatibility_version: int = 1


_EXCEL_MAX_ROWS = 1_048_576
_EXCEL_MAX_COLUMNS = 16_384


def _worksheet_merges(root: ET.Element) -> tuple[tuple[int, int, int, int], ...]:
    parent = next((child for child in root if child.tag == _q("mergeCells")), None)
    if parent is None:
        return ()
    ranges = []
    for node in parent:
        if node.tag != _q("mergeCell"):
            continue
        if "ref" not in node.attrib:
            raise UnsupportedWorkbook("missing ref on mergeCell")
        ranges.append(_reference_bounds(node.attrib["ref"]))
    return tuple(ranges)


def _check_insertion(
    sheet: str,
    column: int,
    row: int,
    merged: tuple[tuple[str, tuple[tuple[int, int, int, int], ...]], ...],
) -> None:
    """Refuse an absent-cell insertion outside the grid or on a merged non-anchor."""
    if row > _EXCEL_MAX_ROWS or column > _EXCEL_MAX_COLUMNS:
        raise UnsupportedWorkbook(
            "out_of_bounds: "
            f"{sheet}!{_cell_address(column, row)} is outside this session's grid "
            f"of {_EXCEL_MAX_ROWS} rows x {_EXCEL_MAX_COLUMNS} columns",
            code="out_of_bounds",
        )
    ranges = next((item for name, item in merged if name == sheet), ())
    for start_column, start_row, end_column, end_row in ranges:
        covered = (
            start_column <= column <= end_column
            and start_row <= row <= end_row
            and (column, row) != (start_column, start_row)
        )
        if covered:
            raise UnsupportedWorkbook(
                "unsupported_edit: "
                f"{sheet}!{_cell_address(column, row)} is inside a merged range; "
                "only its top-left cell can hold content",
                code="unsupported_edit",
            )


def _scalar(value: Any) -> Any:
    if isinstance(value, ErrorValue):
        return {"error": value.code}
    if isinstance(value, float) and not math.isfinite(value):
        raise UnsupportedWorkbook("non-finite stored cell values are unsupported")
    return value


def _styles(workbook: Workbook) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    parts = [
        name for name in workbook._parts if workbook._content_type_for(name) == STYLES_CONTENT_TYPE
    ]
    if not parts:
        return [], {"count": 0, "status": "absent"}
    if len(parts) != 1:
        raise UnsupportedWorkbook("multiple style tables are unsupported")
    root = _safe_xml(workbook._parts[parts[0]], parts[0])
    formats = dict(_BUILTIN_FORMATS)
    for item in root.findall("m:numFmts/m:numFmt", NS):
        if "numFmtId" not in item.attrib:
            raise WorkbookError("number format is missing numFmtId", code="package_damaged")
        format_id = _style_id(item.attrib["numFmtId"], "numFmtId")
        if "formatCode" not in item.attrib:
            # Required by the schema; Rust refuses it too.
            raise WorkbookError("number format is missing formatCode", code="package_damaged")
        formats[format_id] = item.attrib["formatCode"]
    fonts = root.findall("m:fonts/m:font", NS)
    fills = root.findall("m:fills/m:fill", NS)
    result = []
    for xf in root.findall("m:cellXfs/m:xf", NS):
        style: dict[str, Any] = {}
        format_id = _style_id(xf.attrib.get("numFmtId", "0"), "numFmtId")
        if format_id in formats:
            style["number_format"] = formats[format_id]
        font_id = _style_id(xf.attrib.get("fontId", "0"), "fontId")
        fill_id = _style_id(xf.attrib.get("fillId", "0"), "fillId")
        if font_id >= len(fonts) or fill_id >= len(fills):
            raise WorkbookError("style references an absent font or fill", code="package_damaged")
        bold = fonts[font_id].find(_q("b"))
        if bold is not None:
            flag = bold.attrib.get("val", "1")
            if flag not in {"0", "1", "false", "true"}:
                raise WorkbookError("invalid Boolean metadata: font b val", code="package_damaged")
            style["bold"] = flag in {"1", "true"}
        color = fonts[font_id].find(_q("color"))
        if color is not None and "rgb" in color.attrib:
            style["font_color"] = color.attrib["rgb"]
        fill = fills[fill_id].find("m:patternFill", NS)
        if fill is not None and fill.attrib.get("patternType") == "solid":
            color = fill.find(_q("fgColor"))
            if color is not None and "rgb" in color.attrib:
                style["fill_color"] = color.attrib["rgb"]
        alignment = xf.find(_q("alignment"))
        if alignment is not None and alignment.attrib.get("horizontal") in {
            "left",
            "center",
            "right",
        }:
            style["horizontal"] = alignment.attrib["horizontal"]
        result.append(style)
    return result, {
        "part": parts[0],
        "count": len(result),
        "status": "preserved; supported fields exposed",
    }


def _style_id(text: str, attribute: str) -> int:
    # ASCII digits within the unsigned 64-bit range, as Rust reads an index.
    if not (text.isascii() and text.isdigit()) or int(text) > 2**64 - 1:
        raise WorkbookError(f"invalid style {attribute}: {text!r}", code="package_damaged")
    return int(text)


def _block_range(
    cells: dict[str, Any], bounds: tuple[int, int, int, int], reason: str, budget: list[int]
) -> None:
    first_row, last_row, first_column, last_column = bounds
    area = (last_row - first_row + 1) * (last_column - first_column + 1)
    if area < 1 or budget[0] + area > MAX_CALCULATION_REFERENCE_CELLS:
        raise UnsupportedWorkbook("unsupported result regions exceed the 100000-cell import limit")
    budget[0] += area
    for row in range(first_row, last_row + 1):
        for column in range(first_column, last_column + 1):
            cell = cells.setdefault(_cell_address(column, row), {"value": None})
            if cell.get("value") is not None:
                cell["cached_value"] = cell["value"]
                cell["value"] = None
            cell["blocked_reason"] = reason


class TextLayout:
    """Where a newly inserted cell inherits the Text (@) number format.

    ``rows`` maps each row with ``customFormat`` to whether its style is Text;
    such a row decides for every new cell in it. Otherwise the first ``<col>``
    range that covers the column and carries a style decides.
    """

    __slots__ = ("rows", "columns")

    def __init__(self, rows: dict[int, bool], columns: list[tuple[int, int, bool]]):
        self.rows = rows
        self.columns = columns

    def is_text(self, column: int, row: int) -> bool:
        if row in self.rows:
            return self.rows[row]
        for first, last, text in self.columns:
            if first <= column <= last:
                return text
        return False

    def public(self) -> dict[str, Any]:
        """``text_columns`` ranges and ``text_rows``/``general_rows`` overrides."""
        return {
            "text_columns": [[first, last] for first, last, text in self.columns if text],
            "text_rows": sorted(row for row, text in self.rows.items() if text),
            "general_rows": sorted(row for row, text in self.rows.items() if not text),
        }


def _text_layout(root: ET.Element, styles: list[dict[str, Any]]) -> TextLayout | None:
    """The sheet's row and column styles that make an inserted cell text, if any."""

    def is_text(raw: str) -> bool:
        try:
            index = int(raw)
        except ValueError:
            return False
        return 0 <= index < len(styles) and styles[index].get("number_format") == "@"

    columns = []
    for col in root.findall("m:cols/m:col", NS):
        if "style" not in col.attrib:
            continue
        # A missing or non-numeric min/max is not a column range. Skip it, as
        # the row loop skips a bad r, instead of failing the import.
        try:
            first, last = int(col.attrib["min"]), int(col.attrib["max"])
        except (KeyError, ValueError):
            continue
        columns.append((first, last, is_text(col.attrib["style"])))
    rows = {}
    for row in root.findall("m:sheetData/m:row", NS):
        if row.attrib.get("customFormat") in {"1", "true"} and "s" in row.attrib and "r" in row.attrib:
            try:
                rows[int(row.attrib["r"])] = is_text(row.attrib["s"])
            except ValueError:
                continue
    if not any(text for *_, text in columns) and not any(rows.values()):
        return None
    return TextLayout(rows, columns)


def _import_metadata_shell(workbook: Workbook, style_metadata: dict[str, Any]) -> dict[str, Any]:
    """Inspect metadata filled as sheets are read. Lists are the starting claims."""
    return {
        "date_system": "1904" if workbook._uses_1904_date_system else "1900",
        "styles": style_metadata,
        "defined_names": [],
        "tables": [],
        "sheets": [],
        "supported": [
            "scalar cells",
            "normal formulas",
            "defined names, read-only and calculated",
            "basic style inspection",
            "column widths",
            "absent-cell value/formula insertion within the session grid bound",
        ],
        "preserved_only": [
            "unmodeled package parts",
            "imported styles and validation",
            "table metadata",
        ],
        "rejected": [
            "macros",
            "insertion into merged non-anchor cells or outside the session grid bound",
            "imported style or validation edits",
            "calculation through blocked cells",
        ],
        "package_parts": list(workbook._parts),
    }


def _record_defined_names_and_tables(
    workbook: Workbook, metadata: dict[str, Any], wb_root: ET.Element
) -> None:
    """Copy defined-name and table XML into inspect metadata (read-only)."""
    for node in wb_root.findall("m:definedNames/m:definedName", NS):
        metadata["defined_names"].append(
            {"attributes": dict(node.attrib), "expression": node.text or ""}
        )
    for part, data in workbook._parts.items():
        if workbook._content_type_for(part) == TABLE_CONTENT_TYPE:
            table = _safe_xml(data, part)
            metadata["tables"].append(
                {
                    "part": part,
                    "attributes": dict(table.attrib),
                    "columns": [
                        dict(column.attrib)
                        for column in table.findall("m:tableColumns/m:tableColumn", NS)
                    ],
                }
            )


def _import_sheet_cells(
    workbook: Workbook, sheet: str, styles: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[tuple[tuple[int, int, int, int], str]]]:
    """Model cells for one sheet, plus grouped-formula ranges to block.

    Shared followers still need a bounded master; a cache alone does not
    establish either their formula or their result footprint.
    """
    cells: dict[str, Any] = {}
    groups: list[tuple[tuple[int, int, int, int], str]] = []
    for address, element in workbook._cells[sheet].items():
        source = workbook.get(sheet, address)
        node = element.find(_q("f"))
        cell: dict[str, Any] = {
            "value": None if node is not None else _scalar(source.value)
        }
        if node is not None:
            cell["formula"] = _rewrite_ooxml_function_markers(
                node.text or "", add_markers=False
            )
            cell["cached_value"] = _scalar(source.value)
            if not node.text or source.formula_kind not in {None, "normal"}:
                cell["blocked_reason"] = f"unsupported formula kind {source.formula_kind!r}"
            if workbook._uses_1904_date_system:
                cell["blocked_reason"] = (
                    "1904 date-system formula calculation is unsupported"
                )
            if workbook._compatibility_version >= 3:
                cell["blocked_reason"] = COMPAT_V3_CALCULATION
            if source.formula_kind in {"shared", "array", "dataTable"}:
                reference = node.attrib.get("ref")
                if reference:
                    match = RANGE_RE.fullmatch(reference)
                    if not match:
                        raise UnsupportedWorkbook(
                            f"invalid grouped result range: {sheet}!{address}"
                        )
                    first_column, first_row = _cell_position(match[1] + match[2])
                    last_column, last_row = _cell_position(
                        (match[3] or match[1]) + (match[4] or match[2])
                    )
                    if first_column > last_column or first_row > last_row:
                        raise UnsupportedWorkbook("reversed grouped result range")
                    groups.append(
                        (
                            (first_row, last_row, first_column, last_column),
                            f"grouped formula region {sheet}!{reference}",
                        )
                    )
                elif source.formula_kind != "shared" or not node.attrib.get("si"):
                    raise UnsupportedWorkbook(
                        "unbounded grouped formula cannot be imported safely"
                    )
        if source.cell_type not in {None, "n", "b", "e", "s", "str", "inlineStr"}:
            cell["blocked_reason"] = f"unsupported stored cell type {source.cell_type!r}"
        if source.style_id is not None:
            if not 0 <= source.style_id < len(styles):
                raise WorkbookError(f"invalid style index: {sheet}!{address}")
            cell["style"] = styles[source.style_id]
        cells[address] = cell
    shared_masters = {
        node.attrib.get("si")
        for element in workbook._cells[sheet].values()
        if (node := element.find(_q("f"))) is not None
        and node.attrib.get("t") == "shared"
        and node.attrib.get("ref")
    }
    for address, element in workbook._cells[sheet].items():
        node = element.find(_q("f"))
        if (
            node is not None
            and node.attrib.get("t") == "shared"
            and not node.attrib.get("ref")
        ):
            index_value = node.attrib.get("si")
            if index_value not in shared_masters:
                raise UnsupportedWorkbook("shared formula follower has no bounded master")
    return cells, groups


def _import_column_widths(root: ET.Element, width_work: int) -> tuple[dict[str, float], int]:
    """Column widths for one sheet. ``width_work`` is the running expansion count."""
    widths: dict[str, float] = {}
    for col in root.findall("m:cols/m:col", NS):
        # A column record without usable bounds was skipped here while
        # Rust refused it; both refuse it now.
        bounds = [col.attrib.get("min"), col.attrib.get("max")]
        if any(text is None or not (text.isascii() and text.isdigit()) for text in bounds):
            raise WorkbookError("invalid column-width range", code="package_damaged")
        first, last = int(bounds[0]), int(bounds[1])
        if not 1 <= first <= last <= 16384:
            raise WorkbookError("invalid column-width range")
        width_work += last - first + 1
        if width_work > MAX_CALCULATION_REFERENCE_CELLS:
            raise UnsupportedWorkbook(
                "column-width expansion exceeds the 100000-cell import work limit"
            )
        if "width" in col.attrib:
            # The same number shape a cell value has: float() alone
            # also reads 1_0, padded text, nan and inf.
            if _STORED_NUMBER.fullmatch(col.attrib["width"]) is None:
                raise WorkbookError("invalid column width", code="package_damaged")
            width = float(col.attrib["width"])
            if not math.isfinite(width):
                raise WorkbookError(
                    "invalid column width: outside the binary64 range",
                    code="package_damaged",
                )
            if not 0 <= width <= 255:
                raise UnsupportedWorkbook("column width outside supported range")
            if width == 0:
                continue  # Hidden zero-width columns stay in the preserved baseline.
            for column in range(first, last + 1):
                widths[_cell_address(column, 1)[:-1]] = width
    return widths, width_work


def _imported_cell_value(
    cells_by_sheet: dict[str, dict[str, Any]], sheet_name: str, address: str
) -> Any:
    """Cached formula result or authored value; None when the cell is absent."""
    cell = cells_by_sheet.get(sheet_name.casefold(), {}).get(address)
    if cell is None:
        return None
    if cell.get("formula") is not None:
        return cell.get("cached_value", cell.get("value"))
    return cell.get("value")


def _attach_imported_companions(
    model: WorkbookModel,
    workbook: Workbook,
    document: dict[str, Any],
    metadata: dict[str, Any],
    merged: list[tuple[str, tuple[tuple[int, int, int, int], ...]]],
    text_layouts: dict[str, TextLayout],
    validations: list[dict[str, Any]],
    pivots: list[dict[str, Any]],
    charts: list[dict[str, Any]],
    sheet_parts: dict[str, str],
) -> None:
    """Attach baseline, inspect metadata, guards, text layout and the envelope.

    Envelope types are imported here to keep the envelope/xlsx load cycle at
    runtime (``PYTHON_UPWARD`` records it).
    """
    from types import MappingProxyType

    from .envelope import (
        Baseline,
        ContainerMetadata,
        PreservationEnvelope,
        SourceIdentity,
        TextPreservation,
    )

    model._feature_guard = features.FeatureGuard(validations, pivots, charts)
    model._text_cells = frozenset(
        (item["name"].casefold(), address)
        for item in document["sheets"]
        for address, cell in item["cells"].items()
        if (cell.get("style") or {}).get("number_format") == "@"
    )
    if text_layouts:
        # Workbook Forge rule for imported workbooks; not checked against
        # Excel. An inserted cell takes its row style when customFormat is
        # set, otherwise its column style; an inherited @ keeps numeric
        # writes as text.
        model._text_layouts = text_layouts
        model._imported_addresses = frozenset(
            (item["name"].casefold(), address)
            for item in document["sheets"]
            if item["name"].casefold() in text_layouts
            for address in item["cells"]
        )
    snapshot_json = json.dumps(model.to_dict(), allow_nan=False)
    infos = tuple(copy.copy(info) for info in workbook._archive.infolist())
    model._source_baseline = _Baseline(
        workbook.source,
        tuple(workbook._parts.items()),
        infos,
        workbook._archive.comment,
        snapshot_json,
        workbook._uses_1904_date_system,
        tuple(merged),
        workbook._compatibility_version,
    )
    model._import_metadata = metadata
    # The same state, named (spec 10 Design 1), read-only below the field.
    # The handle stays in memory for the overwrite refusal and is never
    # described.
    model._envelope = PreservationEnvelope(
        SourceIdentity(
            workbook.source_fingerprint,
            tuple(sorted(workbook._parts)),
            workbook._workbook_part,
            MappingProxyType(dict(sheet_parts)),
            tuple(workbook.sheet_entry_names),
            MappingProxyType(workbook.chartsheets),
            workbook.source,
        ),
        Baseline(
            MappingProxyType(dict(workbook._parts)),
            ContainerMetadata(infos, workbook._archive.comment),
            snapshot_json,
        ),
        tuple(copy.deepcopy(metadata["tables"])),
        MappingProxyType(dict(merged)),
        metadata["date_system"],
        workbook._compatibility_version,
        copy.deepcopy(model._feature_guard),
        TextPreservation(model._text_cells, MappingProxyType(dict(text_layouts))),
        (_EXCEL_MAX_ROWS, _EXCEL_MAX_COLUMNS),
    )


def _import_one_sheet(
    workbook: Workbook,
    sheet: str,
    index: int,
    styles: list[dict[str, Any]],
    names: dict[tuple[str | None, str], str],
    budget: list[int],
    width_work: int,
) -> tuple[dict[str, Any], dict[str, Any], tuple[tuple[int, int, int, int], ...], TextLayout | None, list[dict[str, Any]], int]:
    """Read one worksheet into model cells, merge ranges, text layout and validations."""
    part = workbook._sheet_parts[sheet]
    root = _safe_xml(workbook._parts[part], part)
    cells, groups = _import_sheet_cells(workbook, sheet, styles)
    for bounds, reason in groups:
        _block_range(cells, bounds, reason, budget)
    for (
        first_row,
        last_row,
        first_column,
        last_column,
        owner,
    ) in workbook._table_formula_ranges.get(sheet.casefold(), []):
        _block_range(
            cells,
            (first_row, last_row, first_column, last_column),
            f"table formula result region {owner}",
            budget,
        )
    widths, width_work = _import_column_widths(root, width_work)
    sheet_document = {"id": f"sheet-{index}", "name": sheet, "cells": cells, "column_widths": widths}
    sheet_metadata = {
        "name": sheet,
        "part": part,
        "stored_cells": len(workbook._cells[sheet]),
        "blocked_cells": sum(bool(cell.get("blocked_reason")) for cell in cells.values()),
        "validation": [
            ET.tostring(item, encoding="unicode")
            for item in root.findall("m:dataValidations/m:dataValidation", NS)
        ],
    }
    return (
        sheet_document,
        sheet_metadata,
        _worksheet_merges(root),
        _text_layout(root, styles),
        features.read_validations(sheet, root, names),
        width_work,
    )


def import_xlsx(
    path: str | Path, *, inputs=None, outputs=None, backend: str = "python"
) -> WorkbookModel:
    """Extract an XLSX with explicit optional application input/output bindings.

    Styles, names, tables, validation, and opaque package content are preserved.
    Formula groups and table formula regions remain inspectable but cannot be
    calculated or edited. Excessively large unsupported regions are rejected.
    """
    with Workbook.open(path) as workbook:
        styles, style_metadata = _styles(workbook)
        document: dict[str, Any] = {
            "schema_version": 1,
            "sheets": [],
            "inputs": inputs or {},
            "outputs": outputs or {},
        }
        metadata = _import_metadata_shell(workbook, style_metadata)
        wb_root = _safe_xml(workbook._parts[workbook._workbook_part], workbook._workbook_part)
        names = features.defined_names(wb_root, list(workbook.sheet_entry_names))
        _record_defined_names_and_tables(workbook, metadata, wb_root)
        budget = [0]
        width_work = 0
        merged: list[tuple[str, tuple[tuple[int, int, int, int], ...]]] = []
        text_layouts: dict[str, TextLayout] = {}
        validations: list[dict[str, Any]] = []
        for index, sheet in enumerate(workbook.sheet_names, 1):
            sheet_document, sheet_metadata, merges, layout, sheet_validations, width_work = (
                _import_one_sheet(workbook, sheet, index, styles, names, budget, width_work)
            )
            document["sheets"].append(sheet_document)
            merged.append((sheet, merges))
            if layout is not None:
                text_layouts[sheet.casefold()] = layout
            validations += sheet_validations
            metadata["sheets"].append(sheet_metadata)
        sheet_parts = {name: workbook._sheet_parts[name] for name in workbook.sheet_names}
        pivots = features.read_pivots(workbook._parts, sheet_parts)
        charts = features.read_charts(workbook._parts, sheet_parts, workbook.chartsheets)
        imported_cells = {item["name"].casefold(): item["cells"] for item in document["sheets"]}
        for rule in validations:
            if rule["source"] and "range" in rule["source"] and "values" not in rule["source"]:
                rule["allowed_values"] = features.resolve_list_values(
                    rule,
                    lambda sheet_name, address, cells=imported_cells: _imported_cell_value(
                        cells, sheet_name, address
                    ),
                )
        metadata["data_validations"] = features.public(validations)
        metadata["text_layouts"] = {
            item["name"]: text_layouts[item["name"].casefold()].public()
            for item in document["sheets"] if item["name"].casefold() in text_layouts
        }
        metadata["pivots"] = features.public(pivots)
        metadata["charts"] = features.public(charts)
        metadata["chartsheets"] = workbook.chartsheets
        metadata["supported"] += [
            "typed data-validation inspection; enforced (stop) rules refuse out-of-rule values",
            "pivot table and chart inspection",
        ]
        metadata["preserved_only"] += ["pivot tables and caches", "charts and chartsheets"]
        metadata["rejected"] += [
            "pivot refresh and writes into pivot output ranges",
            "structural changes to sheets a chart reads",
        ]
        defined = DefinedNames.from_ooxml(
            (
                (item["attributes"], item["expression"])
                for item in metadata["defined_names"]
            ),
            list(workbook.sheet_entry_names),
        )
        model = WorkbookModel(
            document=document,
            backend=backend,
            _names=json.dumps(defined.to_json(), ensure_ascii=False),
        )
        _attach_imported_companions(
            model,
            workbook,
            document,
            metadata,
            merged,
            text_layouts,
            validations,
            pivots,
            charts,
            sheet_parts,
        )
        return model


def _xml(root: ET.Element) -> bytes:
    # The patch writer preserves source prefixes and intentionally refuses
    # ElementTree-reserved ns0 names. Serialize fresh parts with stable names
    # under the same lock used by that writer.
    with _XML_SERIALIZE_LOCK:
        ET.register_namespace("", root.tag[1:].split("}", 1)[0])
        ET.register_namespace("r", REL_DOC)
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _style_table(sheets) -> tuple[bytes, dict[str, int]]:
    root = ET.Element(_q("styleSheet"))
    formats = ET.SubElement(root, _q("numFmts"))
    fonts = ET.SubElement(root, _q("fonts"))
    fills = ET.SubElement(root, _q("fills"))
    for pattern in ("none", "gray125"):
        ET.SubElement(ET.SubElement(fills, _q("fill")), _q("patternFill"), {"patternType": pattern})
    borders = ET.SubElement(root, _q("borders"), {"count": "1"})
    border = ET.SubElement(borders, _q("border"))
    for side in ("left", "right", "top", "bottom", "diagonal"):
        ET.SubElement(border, _q(side))
    base = ET.SubElement(root, _q("cellStyleXfs"), {"count": "1"})
    ET.SubElement(base, _q("xf"), {"numFmtId": "0", "fontId": "0", "fillId": "0", "borderId": "0"})
    xfs = ET.SubElement(root, _q("cellXfs"))
    styles = [{}]
    ids = {"{}": 0}
    style_work = 512
    for sheet in sheets:
        for cell in sheet["cells"].values():
            style = {
                key: value for key, value in (cell.get("style") or {}).items() if value is not None
            }
            key = json.dumps(style, sort_keys=True)
            if key not in ids:
                # Bound XML expansion before allocating the complete style tree.
                style_work += len(key.encode("utf-8")) * 6 + 512
                if style_work > MAX_XML_PART_BYTES:
                    raise UnsupportedWorkbook("generated style table exceeds the XML work limit")
                ids[key] = len(styles)
                styles.append(style)
    for index, style in enumerate(styles):
        font = ET.SubElement(fonts, _q("font"))
        ET.SubElement(font, _q("sz"), {"val": "11"})
        ET.SubElement(font, _q("name"), {"val": "Arial"})
        if style.get("bold"):
            ET.SubElement(font, _q("b"))
        if style.get("font_color"):
            ET.SubElement(font, _q("color"), {"rgb": _rgb(style["font_color"])})
        fill_id = "0"
        if style.get("fill_color"):
            fill_id = str(len(fills))
            pattern = ET.SubElement(
                ET.SubElement(fills, _q("fill")), _q("patternFill"), {"patternType": "solid"}
            )
            ET.SubElement(pattern, _q("fgColor"), {"rgb": _rgb(style["fill_color"])})
            ET.SubElement(pattern, _q("bgColor"), {"indexed": "64"})
        format_id = "0"
        if style.get("number_format"):
            _validate_xml_text(style["number_format"], "number format", 255)
            format_id = str(164 + index)
            ET.SubElement(
                formats, _q("numFmt"), {"numFmtId": format_id, "formatCode": style["number_format"]}
            )
        xf = ET.SubElement(
            xfs,
            _q("xf"),
            {
                "numFmtId": format_id,
                "fontId": str(index),
                "fillId": fill_id,
                "borderId": "0",
                "xfId": "0",
                "applyNumberFormat": "1",
                "applyFont": "1",
                "applyFill": "1",
            },
        )
        if style.get("horizontal"):
            xf.set("applyAlignment", "1")
            ET.SubElement(xf, _q("alignment"), {"horizontal": style["horizontal"]})
    for collection in (formats, fonts, fills, xfs):
        collection.set("count", str(len(collection)))
    names = ET.SubElement(root, _q("cellStyles"), {"count": "1"})
    ET.SubElement(names, _q("cellStyle"), {"name": "Normal", "xfId": "0", "builtinId": "0"})
    return _xml(root), ids


def _rgb(value: str) -> str:
    import re

    value = value.lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?", value):
        raise ValueError("style colors must be six-digit RGB or eight-digit ARGB hex")
    return ("FF" + value if len(value) == 6 else value).upper()


def _validation(binding: dict[str, Any]) -> str:
    address = _normal_address(binding["address"])
    kind = binding.get("kind", "number")
    clauses = [
        {"number": "ISNUMBER", "text": "ISTEXT", "boolean": "ISLOGICAL"}[kind] + f"({address})"
    ]
    for field, operator in (("min", ">="), ("max", "<=")):
        if binding.get(field) is not None:
            clauses.append(f"{address}{operator}{binding[field]}")
    if binding.get("choices") is not None:
        choices = []
        for value in binding["choices"]:
            if isinstance(value, str):
                choices.append(f'EXACT({address},"{value.replace(chr(34), chr(34) * 2)}")')
            elif isinstance(value, bool):
                choices.append(f"{address}={'TRUE()' if value else 'FALSE()'}")
            elif isinstance(value, (float, int)):
                choices.append(f"{address}={value}")
            else:
                raise UnsupportedWorkbook("XLSX input choice must be text, numeric, or Boolean")
        if not choices:
            raise UnsupportedWorkbook("XLSX input choice list cannot be empty")
        clauses.append("OR(" + ",".join(choices) + ")")
    formula = "AND(" + ",".join(clauses) + ")"
    if not binding.get("required", True):
        formula = f"OR(ISBLANK({address}),{formula})"
    _validate_xml_text(formula, "input validation", 255)
    return formula


def _write_cell_content(element: ET.Element, cell: dict[str, Any]) -> None:
    formula = cell.get("formula")
    if formula is not None:
        formula = formula.removeprefix("=")
        _validate_xml_text(formula, "formula", 8192)
        ET.SubElement(element, _q("f")).text = _rewrite_ooxml_function_markers(
            formula, add_markers=True
        )
        return
    value = cell.get("value")
    if value is None:
        return
    if isinstance(value, dict):
        if value.get("error") not in EXCEL_ERROR_CODES:
            raise UnsupportedWorkbook("unsupported stored error value")
        element.set("t", "e")
        ET.SubElement(element, _q("v")).text = value["error"]
    elif isinstance(value, bool):
        element.set("t", "b")
        ET.SubElement(element, _q("v")).text = "1" if value else "0"
    elif isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise ValueError("non-finite cell value")
        ET.SubElement(element, _q("v")).text = str(value)
    elif isinstance(value, str):
        element.set("t", "inlineStr")
        text = ET.SubElement(ET.SubElement(element, _q("is")), _q("t"))
        text.set(f"{{{XML_NS}}}space", "preserve")
        text.text = _string_part_text(value, "cell value", 32767)
    else:
        raise UnsupportedWorkbook("unsupported stored cell value")


def _fresh_worksheet_part(
    sheet: dict[str, Any],
    *,
    style_ids: dict[str, int],
    input_bindings: dict[str, Any],
) -> bytes:
    """One worksheet part for a freshly generated package."""
    name = sheet["name"]
    worksheet = ET.Element(_q("worksheet"))
    if sheet.get("column_widths"):
        columns = ET.SubElement(worksheet, _q("cols"))
        for column, width in sorted(
            sheet["column_widths"].items(), key=lambda item: _cell_position(item[0] + "1")[0]
        ):
            column_number, _ = _cell_position(column + "1")
            ET.SubElement(
                columns,
                _q("col"),
                {
                    "min": str(column_number),
                    "max": str(column_number),
                    "width": str(width),
                    "customWidth": "1",
                },
            )
    data = ET.SubElement(worksheet, _q("sheetData"))
    rows: dict[int, ET.Element] = {}
    sheet_work = 512
    for address, cell in sorted(
        sheet["cells"].items(), key=lambda item: _cell_position(item[0])[::-1]
    ):
        address = _normal_address(address)
        _, row_number = _cell_position(address)
        if row_number not in rows:
            rows[row_number] = ET.SubElement(data, _q("row"), {"r": str(row_number)})
        style_key = json.dumps(
            {
                key: value
                for key, value in (cell.get("style") or {}).items()
                if value is not None
            },
            sort_keys=True,
        )
        element = ET.SubElement(
            rows[row_number], _q("c"), {"r": address, "s": str(style_ids[style_key])}
        )
        _write_cell_content(element, cell)
        sheet_work += len(ET.tostring(element, encoding="utf-8")) + 40
        if sheet_work > MAX_XML_PART_BYTES:
            raise UnsupportedWorkbook("generated worksheet exceeds the XML work limit")
    validations = [
        binding
        for binding in input_bindings.values()
        if binding["sheet"].casefold() == name.casefold()
    ]
    if validations:
        validation_nodes = ET.SubElement(
            worksheet, _q("dataValidations"), {"count": str(len(validations))}
        )
        for binding in validations:
            validation = ET.SubElement(
                validation_nodes,
                _q("dataValidation"),
                {
                    "type": "custom",
                    "allowBlank": "0" if binding.get("required", True) else "1",
                    "showErrorMessage": "1",
                    "errorStyle": "stop",
                    "errorTitle": "Invalid input",
                    "error": "Enter a value allowed by this model.",
                    "sqref": _normal_address(binding["address"]),
                },
            )
            ET.SubElement(validation, _q("formula1")).text = _validation(binding)
            sheet_work += len(ET.tostring(validation, encoding="utf-8"))
            if sheet_work > MAX_XML_PART_BYTES:
                raise UnsupportedWorkbook("generated validation exceeds the XML work limit")
    return _xml(worksheet)


def _fresh_parts(document: dict[str, Any]) -> dict[str, bytes]:
    types = ET.Element(f"{{{CONTENT_TYPES}}}Types")
    ET.SubElement(
        types,
        f"{{{CONTENT_TYPES}}}Default",
        {
            "Extension": "rels",
            "ContentType": "application/vnd.openxmlformats-package.relationships+xml",
        },
    )
    ET.SubElement(
        types, f"{{{CONTENT_TYPES}}}Default", {"Extension": "xml", "ContentType": "application/xml"}
    )
    package_rels = ET.Element(f"{{{PKG_REL}}}Relationships")
    ET.SubElement(
        package_rels,
        f"{{{PKG_REL}}}Relationship",
        {"Id": "rId1", "Type": f"{REL_DOC}/officeDocument", "Target": "xl/workbook.xml"},
    )
    root = ET.Element(_q("workbook"))
    ET.SubElement(root, _q("workbookPr"), {"date1904": "0"})
    sheets_node = ET.SubElement(root, _q("sheets"))
    rels = ET.Element(f"{{{PKG_REL}}}Relationships")
    parts: dict[str, bytes] = {}
    style_bytes, style_ids = _style_table(document["sheets"])
    parts["xl/styles.xml"] = style_bytes
    ET.SubElement(
        rels,
        f"{{{PKG_REL}}}Relationship",
        {"Id": "styles", "Type": f"{REL_DOC}/styles", "Target": "styles.xml"},
    )
    for part, content_type in (
        ("xl/workbook.xml", WORKBOOK_CONTENT_TYPE),
        ("xl/styles.xml", STYLES_CONTENT_TYPE),
    ):
        ET.SubElement(
            types,
            f"{{{CONTENT_TYPES}}}Override",
            {"PartName": "/" + part, "ContentType": content_type},
        )
    input_bindings = document.get("inputs", {})
    for index, sheet in enumerate(document["sheets"], 1):
        name = sheet["name"]
        _validate_xml_text(name, "worksheet name", 31)
        ET.SubElement(
            sheets_node,
            _q("sheet"),
            {"name": name, "sheetId": str(index), f"{{{REL_DOC}}}id": f"rId{index}"},
        )
        part = f"xl/worksheets/sheet{index}.xml"
        ET.SubElement(
            rels,
            f"{{{PKG_REL}}}Relationship",
            {
                "Id": f"rId{index}",
                "Type": f"{REL_DOC}/worksheet",
                "Target": f"worksheets/sheet{index}.xml",
            },
        )
        ET.SubElement(
            types,
            f"{{{CONTENT_TYPES}}}Override",
            {"PartName": "/" + part, "ContentType": WORKSHEET_CONTENT_TYPE},
        )
        parts[part] = _fresh_worksheet_part(sheet, style_ids=style_ids, input_bindings=input_bindings)
        if sum(map(len, parts.values())) > MAX_PACKAGE_BYTES:
            raise UnsupportedWorkbook("generated XLSX exceeds package resource limits")
    parts["xl/workbook.xml"] = _xml(root)
    parts["xl/_rels/workbook.xml.rels"] = _xml(rels)
    parts["_rels/.rels"] = _xml(package_rels)
    parts["[Content_Types].xml"] = _xml(types)
    if (
        len(parts) > MAX_PACKAGE_ENTRIES
        or sum(map(len, parts.values())) > MAX_PACKAGE_BYTES
        or any(len(part) > MAX_XML_PART_BYTES for part in parts.values())
    ):
        raise UnsupportedWorkbook("generated XLSX exceeds package resource limits")
    return parts


def _check_preserved_validation(workbook: Workbook, document: dict[str, Any]) -> None:
    """Never imply that new application constraints already exist in Excel.

    This first transformer preserves imported validation rather than replacing
    rules it cannot understand. Only safe outer whitespace/equals differences
    are normalized; strings and the formula's logic retain exact meaning.
    """
    for binding in document.get("inputs", {}).values():
        sheet = next(
            name for name in workbook.sheet_names if name.casefold() == binding["sheet"].casefold()
        )
        part = workbook._sheet_parts[sheet]
        root = _safe_xml(workbook._parts[part], part)
        address = _normal_address(binding["address"])
        covering = [
            node
            for node in root.findall("m:dataValidations/m:dataValidation", NS)
            if any(
                _in_range(address, reference) for reference in node.attrib.get("sqref", "").split()
            )
        ]
        expected_blank = not binding.get("required", True)
        matching = False
        if len(covering) == 1:
            node = covering[0]
            formula = node.find(_q("formula1"))
            matching = (
                node.attrib.get("type") == "custom"
                and node.attrib.get("showErrorMessage", "0") in {"1", "true"}
                and node.attrib.get("errorStyle", "stop") == "stop"
                and (node.attrib.get("allowBlank", "0") in {"1", "true"}) == expected_blank
                and formula is not None
                and (formula.text or "").strip().removeprefix("=") == _validation(binding)
            )
        if not matching:
            raise UnsupportedWorkbook(
                f"input constraints at {sheet}!{address} do not match preserved Excel validation; "
                "imported validation changes are unsupported"
            )


def _check_chart_sheets(guard, original: dict[str, Any], current: dict[str, Any]) -> None:
    """A sheet a chart reads cannot be renamed, removed or reordered."""
    if guard is None:
        return
    before = [sheet["name"] for sheet in original["sheets"]]
    after = [sheet["name"] for sheet in current["sheets"]]
    if before == after:
        return
    charted = {name.casefold() for name in guard.charted_sheets()}
    changed = [name for index, name in enumerate(before) if index >= len(after) or after[index] != name]
    hit = [name for name in changed if name.casefold() in charted]
    if hit:
        raise UnsupportedWorkbook(
            f"chart_reference_protected: renaming, removing or moving sheet {hit[0]!r} "
            "would break the chart series that read it",
            code="chart_reference_protected",
        )


def _check_feature_writes(
    guard, current: dict[str, Any], changes: list[tuple[str, str, dict]], engine=None, names_json=None
) -> None:
    """Pivot output and enforced validation hold at export as they do at edit time."""
    if guard is None or not changes:
        return
    cells = {sheet["name"].casefold(): sheet["cells"] for sheet in current["sheets"]}

    def read(sheet: str, address: str):
        cell = cells.get(sheet.casefold(), {}).get(address)
        if cell is None:
            return None
        return cell.get("value") if cell.get("formula") is None else cell.get("cached_value", cell.get("value"))

    for sheet, address, cell in changes:
        refusal = guard.check(sheet, address, cell.get("value"), cell.get("formula"), read)
        if refusal is not None:
            raise UnsupportedWorkbook(refusal[1], code=refusal[0])
    entries = [(sheet, address, cell["formula"]) for sheet, address, cell in changes
               if cell.get("formula") is not None]
    if entries and engine is not None:
        refusal = guard.check_formula_results(engine, current, entries, read, names_json)
        if refusal is not None:
            raise UnsupportedWorkbook(refusal[1], code=refusal[0])


def _check_1904_formula_changes(original: dict[str, Any], current: dict[str, Any]) -> None:
    """Refuse new or changed formulas on a 1904 workbook (spec 10).

    Live ``apply`` already blocks these. Snapshot and patch export must too:
    a formula at an absent address with no calculated cache used to slip
    through Python's export paths while Rust ``patch`` refused it.
    """
    for before, after in zip(original["sheets"], current["sheets"], strict=True):
        for address, cell in after["cells"].items():
            formula = cell.get("formula")
            if formula is None:
                continue
            if formula != before["cells"].get(address, {}).get("formula"):
                raise UnsupportedWorkbook(
                    "formula edits in imported 1904 date-system workbooks are unsupported"
                )


def _patch_import(
    workbook: Workbook,
    original: dict[str, Any],
    current: dict[str, Any],
    merged: tuple[tuple[str, tuple[tuple[int, int, int, int], ...]], ...] = (),
    guard=None,
    engine=None,
    names_json=None,
) -> None:
    _check_chart_sheets(guard, original, current)
    if original["inputs"] != current["inputs"]:
        raise UnsupportedWorkbook(
            "imported input/validation bindings cannot be changed during export"
        )
    if [(sheet["id"], sheet["name"], sheet["column_widths"]) for sheet in original["sheets"]] != [
        (sheet["id"], sheet["name"], sheet["column_widths"]) for sheet in current["sheets"]
    ]:
        raise UnsupportedWorkbook(
            "imported workbook structural and column-width edits are unsupported"
        )
    _check_preserved_validation(workbook, current)
    if workbook._uses_1904_date_system:
        _check_1904_formula_changes(original, current)
    changes = []
    for before, after in zip(original["sheets"], current["sheets"], strict=True):
        for address, cell in after["cells"].items():
            if _digest(before["cells"].get(address, {})) != _digest(cell):
                changes.append((after["name"], address, cell))
    _check_feature_writes(guard, current, changes, engine, names_json)
    for before, after in zip(original["sheets"], current["sheets"], strict=True):
        for address in before["cells"].keys() | after["cells"].keys():
            old, new = before["cells"].get(address, {}), after["cells"].get(address, {})
            if _digest(old) == _digest(new):
                continue
            if old.get("blocked_reason") or new.get("blocked_reason"):
                raise UnsupportedWorkbook(
                    f"cannot edit preserved-only cell {after['name']}!{address}"
                )
            if address not in before["cells"]:
                # Every path that inserts a cell (agent edit, toolkit edit,
                # snapshot handoff) meets the same guard as the Rust session.
                column, row = _cell_position(address)
                _check_insertion(after["name"], column, row, merged)
            if old.get("style") != new.get("style"):
                raise UnsupportedWorkbook(
                    "imported style changes require a separately audited style transformer"
                )
            # Typed/sign-aware comparison: Python equality conflates false/0
            # and positive/negative zero, so it cannot guard package patches.
            if old.get("formula") == new.get("formula") and _digest(old.get("value")) == _digest(
                new.get("value")
            ):
                continue
            if new.get("formula") is not None:
                workbook.set_formula(after["name"], address, "=" + new["formula"].removeprefix("="))
            elif isinstance(new.get("value"), dict):
                workbook.set_value(after["name"], address, None)
                _write_cell_content(workbook._writable_cell(after["name"], address), new)
            else:
                workbook.set_value(after["name"], address, new.get("value"))


def export_snapshot(imported: WorkbookModel, document: dict[str, Any], output: str | Path) -> Path:
    """Calculate a transferred toolkit IR using an immutable imported package.

    This is an IR handoff, not Rust/Python source generation. Existing export
    checks retain layout/style/validation and blocked-region protections. A
    snapshot cannot drop a source cell. Cells the source did not hold are
    insertions and use the same grid-bound and merge guards as a live edit.
    """
    import json

    if imported._source_baseline is None:
        raise WorkbookError("snapshot export requires an imported package baseline")
    original = json.loads(imported._source_baseline.document_json)
    transferred = WorkbookModel(
        document=document, backend=imported.backend, _names=imported._names
    )
    current = transferred.to_dict()
    _check_chart_sheets(imported._feature_guard, original, current)
    if len(original["sheets"]) != len(current["sheets"]) or any(
        before["name"] != after["name"]
        or any(address not in after["cells"] for address in before["cells"])
        for before, after in zip(original["sheets"], current["sheets"], strict=True)
    ):
        raise UnsupportedWorkbook("transferred snapshot must retain all source cell addresses")
    merged = imported._source_baseline.merged
    for before, after in zip(original["sheets"], current["sheets"], strict=True):
        for address, cell in before["cells"].items():
            if cell.get("blocked_reason") != after["cells"][address].get("blocked_reason"):
                raise UnsupportedWorkbook(
                    "transferred snapshot cannot change preserved-only guards"
                )
        for address, cell in after["cells"].items():
            if address in before["cells"]:
                continue
            if cell.get("blocked_reason") is not None:
                raise UnsupportedWorkbook("transferred snapshot cannot add preserved-only guards")
            column, row = _cell_position(address)
            _check_insertion(after["name"], column, row, merged)
    if imported._source_baseline.uses_1904_date_system:
        _check_1904_formula_changes(original, current)
    if imported._source_baseline.compatibility_version >= 3:
        # A snapshot is an edit batch by another route: the live-edit refusal
        # of new or changed formulas holds here too, before anything is written.
        for before, after in zip(original["sheets"], current["sheets"], strict=True):
            for address, cell in after["cells"].items():
                formula = cell.get("formula")
                if formula is not None and formula != before["cells"].get(address, {}).get("formula"):
                    from .workbook import COMPAT_V3_EDIT

                    raise UnsupportedWorkbook(COMPAT_V3_EDIT, code="compat_version_3")
    transferred._source_baseline = imported._source_baseline
    transferred._feature_guard = imported._feature_guard
    transferred._text_cells = imported._text_cells
    transferred._text_layouts = imported._text_layouts
    transferred._imported_addresses = imported._imported_addresses
    return export_xlsx(transferred, output)


def export_xlsx(
    model: WorkbookModel, output: str | Path, *, report: dict[str, Any] | None = None
) -> Path:
    """Write to a new path, after staging and reopening the complete package.

    Supplied reports must come from this model's ``calculate()`` method and
    match its current snapshot. Unsupported unrelated formulas survive import
    and export when explicit output bindings exclude them from calculation.
    """
    import json

    target = Path(output).resolve()
    if target.suffix.lower() != ".xlsx":
        raise UnsupportedWorkbook("output must use the .xlsx extension")
    baseline = model._source_baseline
    if baseline is not None and target == baseline.source:
        raise WorkbookError("refusing to overwrite the source workbook")
    if target.exists():
        raise FileExistsError(OUTPUT_EXISTS_MESSAGE)
    # The revision is session state: read it with the snapshot, as one read.
    document, revision = model.snapshot_with_revision()
    calculation = model.calculate() if report is None else copy.deepcopy(report)
    if (
        calculation.get("stale")
        or calculation.get("revision") != revision
        or calculation.get("model_digest") != _digest(document)
    ):
        raise WorkbookError("calculation report is stale or belongs to a different model snapshot")
    if report is not None:
        # Caller-owned dictionaries are evidence, not cache authority. A second
        # engine calculation reuses the session cache but verifies every supplied
        # value against the current snapshot before any package is published.
        authoritative = model.calculate()
        if (
            authoritative.get("stale")
            or authoritative.get("revision") != revision
            or authoritative.get("model_digest") != _digest(document)
        ):
            raise WorkbookError("model changed while validating the calculation report")
        fields = ("values", "outputs", "diagnostics")
        if _digest({key: calculation.get(key) for key in fields}) != _digest(
            {key: authoritative.get(key) for key in fields}
        ):
            raise WorkbookError(
                "supplied calculation report differs from authoritative engine results"
            )
        calculation = authoritative
    if calculation.get("diagnostics"):
        raise UnsupportedWorkbook(
            "cannot export calculation diagnostics: "
            + "; ".join(item["message"] for item in calculation["diagnostics"])
        )
    cache_values = {}
    for sheet in document["sheets"]:
        for address, cell in sheet["cells"].items():
            label = f"{sheet['name']}!{address}"
            if cell.get("formula") is not None and label in calculation.get("values", {}):
                value = calculation["values"][label]
                if isinstance(value, dict):
                    if "rows" in value:
                        raise UnsupportedWorkbook("worksheet array spill caches are unsupported")
                    value = ErrorValue(value["error"])
                cache_values[(sheet["name"], address)] = Workbook._normalize_formula_cache(
                    value, sheet["name"], address
                )
    if baseline is not None and baseline.uses_1904_date_system and cache_values:
        raise UnsupportedWorkbook(
            "1904 date-system formula caches cannot be calculated or exported"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".workbook-forge-", dir=target.parent) as folder:
        seed, staged = Path(folder) / "seed.xlsx", Path(folder) / "result.xlsx"
        with zipfile.ZipFile(seed, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            if baseline is None:
                for part, data in _fresh_parts(document).items():
                    archive.writestr(part, data)
            else:
                parts = dict(baseline.parts)
                archive.comment = baseline.comment
                for info in baseline.infos:
                    archive.writestr(info, parts[info.filename])
        with Workbook.open(seed) as workbook:
            if baseline is not None:
                _patch_import(
                    workbook,
                    json.loads(baseline.document_json),
                    document,
                    baseline.merged,
                    getattr(model, "_feature_guard", None),
                    getattr(model, "_engine", None),
                    getattr(model, "_names", None),
                )
            workbook._request_recalculation()
            for (sheet, address), value in cache_values.items():
                workbook._write_formula_cache(sheet, address, value)
            workbook.save_as(staged)
        with Workbook.open(staged):
            pass
        if model.revision != revision:
            raise WorkbookError("model changed during export; retry from its current snapshot")
        link_new(staged, target)
    return target
