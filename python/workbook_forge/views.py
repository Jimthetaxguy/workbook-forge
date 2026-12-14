"""Readable and structural views of one canonical workbook revision.

The Markdown scan is a navigation aid. The cell map is the coordinate record.
Neither view is a calculation, and neither includes a filesystem path.

Full dumps (no ``limit``) keep the historical contract, including every
``not_carried`` line. Pass ``limit`` (1..``MAX_PAGE_LIMIT``) and optional
``offset`` for agent-sized pages, with ``paging`` metadata for continuation;
paged Markdown also caps ``not_carried`` at ``MAX_NOT_CARRIED_LINES``.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .model import Workbook, require_fingerprint

_COORDINATE_HEADING = "## Coordinates"
_ADDRESS = re.compile(r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")

# Agent-facing defaults for optional paging (full dump when limit is omitted).
DEFAULT_PAGE_LIMIT = 40
MAX_PAGE_LIMIT = 100
DEFAULT_INSIGHT_SAMPLES = 20
MAX_INSIGHT_SAMPLES = 100
DEFAULT_DIFF_LIMIT = 100
MAX_DIFF_LIMIT = 500
MAX_NOT_CARRIED_LINES = 100


def cell_map(
    workbook: Workbook,
    *,
    source_fingerprint: str | None = None,
    offset: int = 0,
    limit: int | None = None,
) -> dict[str, Any]:
    """Coordinate-preserving map of the cells the model actually holds.

    Without ``limit``, every stored cell is included (historical contract).
    With ``limit``, only one page is returned and ``paging`` names the rest.
    """
    fingerprint = None if source_fingerprint is None else require_fingerprint(source_fingerprint)
    ordered = _ordered_cells(workbook)
    page, paging = _page_slice(ordered, offset=offset, limit=limit)
    by_sheet: dict[str, list[dict[str, Any]]] = {}
    for sheet_name, address, cell in page:
        item: dict[str, Any] = {
            "address": address,
            "data_type": cell.data_type,
            "value": _json_value(cell.value),
        }
        if cell.formula is not None:
            item["formula"] = cell.formula.expression
        if cell.provenance is not None:
            item["origin"] = cell.provenance.origin
            source = _package_source(cell.provenance.source)
            if source is not None:
                item["source"] = source
        by_sheet.setdefault(sheet_name, []).append(item)
    sheets = []
    for sheet in workbook.sheets:
        cells = by_sheet.get(sheet.name, [])
        if paging is not None and not cells and sheet.cells:
            # Omit sheets with no cells on this page so agents are not flooded
            # with empty sheet shells; empty workbooks still list every sheet.
            continue
        if paging is None or cells or not sheet.cells:
            entry: dict[str, Any] = {"name": sheet.name, "cells": cells}
            if sheet.dimensions is not None:
                entry["dimensions"] = list(sheet.dimensions)
            sheets.append(entry)
    if paging is not None and not sheets:
        # Page past the end, or an empty workbook: keep sheet names for orientation.
        for sheet in workbook.sheets:
            entry = {"name": sheet.name, "cells": []}
            if sheet.dimensions is not None:
                entry["dimensions"] = list(sheet.dimensions)
            sheets.append(entry)
    mapped: dict[str, Any] = {
        "schema_version": workbook.schema_version,
        "model_version": workbook.model_version,
        "sheets": sheets,
    }
    if fingerprint is not None:
        mapped["source_fingerprint"] = fingerprint
    if paging is not None:
        mapped["paging"] = paging
    return mapped


def markdown_scan(
    workbook: Workbook,
    *,
    source_fingerprint: str | None = None,
    offset: int = 0,
    limit: int | None = None,
) -> str:
    """Readable scan. Every stored cell is listed again under Coordinates.

    Without ``limit``, the full scan is returned. With ``limit``, only one
    page of cells appears in both the sheet sections and Coordinates, and a
    ``paging`` bullet names ``offset``, ``limit``, ``total_cells``, and
    ``next_offset``.
    """
    fingerprint = None if source_fingerprint is None else require_fingerprint(source_fingerprint)
    ordered = _ordered_cells(workbook)
    page, paging = _page_slice(ordered, offset=offset, limit=limit)
    lines = ["# Workbook scan", ""]
    lines.append(f"- schema_version: {workbook.schema_version}")
    lines.append(f"- model_version: {workbook.model_version}")
    if fingerprint is not None:
        lines.append(f"- source_fingerprint: {fingerprint}")
    cell_count = len(ordered)
    formula_count = sum(1 for _, _, cell in ordered if cell.formula is not None)
    lines.append(f"- sheets: {len(workbook.sheets)}")
    lines.append(f"- cells: {cell_count}")
    lines.append(f"- formulas: {formula_count}")
    if paging is not None:
        next_offset = paging["next_offset"]
        lines.append(
            "- paging: "
            f"offset={paging['offset']} limit={paging['limit']} "
            f"total_cells={paging['total_cells']} "
            f"next_offset={next_offset if next_offset is not None else 'null'} "
            f"truncated={str(paging['truncated']).lower()}"
        )
    lines.append("")
    page_by_sheet: dict[str, list[tuple[str, Any]]] = {}
    for sheet_name, address, cell in page:
        page_by_sheet.setdefault(sheet_name, []).append((address, cell))
    for sheet in workbook.sheets:
        sheet_page = page_by_sheet.get(sheet.name, [])
        if paging is not None and not sheet_page and sheet.cells:
            continue
        lines.append(f"## {_single_line(sheet.name)}")
        lines.append("")
        if not sheet.cells:
            lines.append("(no stored cells)")
            lines.append("")
            continue
        if not sheet_page:
            lines.append("(no cells on this page)")
            lines.append("")
            continue
        for address, cell in sheet_page:
            details = [cell.data_type, json.dumps(_json_value(cell.value), ensure_ascii=False, allow_nan=False)]
            if cell.provenance is not None:
                details.append(f"origin {cell.provenance.origin}")
            if cell.formula is not None:
                details.append(
                    "formula "
                    + json.dumps(cell.formula.expression, ensure_ascii=False, allow_nan=False)
                )
            lines.append(f"- `{_single_line(sheet.name)}!{address}` " + " ".join(details))
        lines.append("")
    not_carried = _not_carried(workbook)
    if not_carried:
        lines.append("## Not carried")
        lines.append("")
        # Full dump (limit omitted): every entry, matching the historical contract.
        # Paged scans only: bound the list so agent context stays small.
        if paging is None:
            shown = not_carried
        else:
            shown = not_carried[:MAX_NOT_CARRIED_LINES]
        for item in shown:
            lines.append(f"- {item}")
        if paging is not None and len(not_carried) > MAX_NOT_CARRIED_LINES:
            lines.append(
                f"- … truncated {len(not_carried) - MAX_NOT_CARRIED_LINES} more not_carried entries"
            )
        lines.append("")
    lines.append(_COORDINATE_HEADING)
    lines.append("")
    for sheet_name, address, _cell in page:
        lines.append(f"{sheet_name}!{address}")
    lines.append("")
    return "\n".join(lines)


def paired_views(
    workbook: Workbook,
    *,
    source_fingerprint: str | None = None,
    offset: int = 0,
    limit: int | None = None,
) -> dict[str, Any]:
    """Return both views and the checks that keep them on the same cells.

    Formula references are compared at their corners. A range is not expanded
    into every address it covers. ``markdown`` / ``cell_map`` honour the same
    optional page window. With ``limit``, missing/unknown coordinate checks
    cover only that page; ``referenced_but_not_stored`` still uses the full
    workbook.
    """
    mapped = cell_map(
        workbook, source_fingerprint=source_fingerprint, offset=offset, limit=limit
    )
    scan = markdown_scan(
        workbook, source_fingerprint=source_fingerprint, offset=offset, limit=limit
    )
    stored = {
        f"{sheet.name}!{address}"
        for sheet in workbook.sheets
        for address in sheet.cells
    }
    listed = _coordinate_lines(scan)
    if limit is None:
        missing = sorted(item for item in stored if item not in listed)
        unknown = sorted(item for item in listed if item not in stored)
    else:
        # A page omits cells on purpose; only flag coordinates that appear in
        # the scan but are not stored, or page cells missing from the scan.
        page_keys = {
            f"{sheet_name}!{address}"
            for sheet_name, address, _ in _page_slice(
                _ordered_cells(workbook), offset=offset, limit=limit
            )[0]
        }
        missing = sorted(item for item in page_keys if item not in listed)
        unknown = sorted(item for item in listed if item not in stored)
    referenced = sorted(_formula_corners(workbook) - stored)
    paired: dict[str, Any] = {
        "schema_version": workbook.schema_version,
        "model_version": workbook.model_version,
        "markdown": scan,
        "cell_map": mapped,
        "checks": {
            "missing_from_scan": missing,
            "coordinates_not_in_map": unknown,
            "referenced_but_not_stored": referenced,
        },
    }
    if "source_fingerprint" in mapped:
        paired["source_fingerprint"] = mapped["source_fingerprint"]
    if "paging" in mapped:
        paired["paging"] = mapped["paging"]
    return paired


def insights(
    workbook: Workbook,
    *,
    source_fingerprint: str | None = None,
    sample_limit: int = DEFAULT_INSIGHT_SAMPLES,
) -> dict[str, Any]:
    """Compact agent overview: counts, per-sheet density, and sample addresses.

    Never dumps every cell. ``sample_limit`` caps formula and value samples
    (1..``MAX_INSIGHT_SAMPLES``).
    """
    if type(sample_limit) is not int or not 1 <= sample_limit <= MAX_INSIGHT_SAMPLES:
        raise ValueError(f"sample_limit must be an integer between 1 and {MAX_INSIGHT_SAMPLES}")
    fingerprint = None if source_fingerprint is None else require_fingerprint(source_fingerprint)
    ordered = _ordered_cells(workbook)
    formula_samples: list[str] = []
    value_samples: list[str] = []
    sheets = []
    for sheet in workbook.sheets:
        formulas = sum(1 for cell in sheet.cells.values() if cell.formula is not None)
        sheets.append(
            {
                "name": sheet.name,
                "cells": len(sheet.cells),
                "formulas": formulas,
                "dimensions": list(sheet.dimensions) if sheet.dimensions else None,
            }
        )
    for sheet_name, address, cell in ordered:
        key = f"{sheet_name}!{address}"
        if cell.formula is not None and len(formula_samples) < sample_limit:
            formula_samples.append(key)
        elif cell.formula is None and len(value_samples) < sample_limit:
            value_samples.append(key)
        if len(formula_samples) >= sample_limit and len(value_samples) >= sample_limit:
            break
    not_carried = workbook.metadata.get("intake", {}).get("not_carried", []) if isinstance(
        workbook.metadata, dict
    ) else []
    if not isinstance(not_carried, list):
        not_carried = []
    result: dict[str, Any] = {
        "schema_version": workbook.schema_version,
        "model_version": workbook.model_version,
        "sheets": sheets,
        "cell_count": len(ordered),
        "formula_count": sum(sheet["formulas"] for sheet in sheets),
        "formula_samples": formula_samples,
        "value_samples": value_samples,
        "samples_truncated": (
            sum(1 for _, _, cell in ordered if cell.formula is not None) > len(formula_samples)
            or sum(1 for _, _, cell in ordered if cell.formula is None) > len(value_samples)
        ),
        "not_carried_count": len(not_carried),
        "not_carried": not_carried[:MAX_NOT_CARRIED_LINES],
        "not_carried_truncated": len(not_carried) > MAX_NOT_CARRIED_LINES,
    }
    if fingerprint is not None:
        result["source_fingerprint"] = fingerprint
    return result


def value_diff(
    before: Workbook,
    after: Workbook,
    *,
    offset: int = 0,
    limit: int = DEFAULT_DIFF_LIMIT,
) -> dict[str, Any]:
    """Bounded list of cells whose stored value or formula text changed.

    Compares authored cell content only (not calculated results). Order is
    sheet order, then address sort. ``limit`` defaults to ``DEFAULT_DIFF_LIMIT``
    and is capped at ``MAX_DIFF_LIMIT``.
    """
    if type(offset) is not int or offset < 0:
        raise ValueError("offset must be a non-negative integer")
    if type(limit) is not int or not 1 <= limit <= MAX_DIFF_LIMIT:
        raise ValueError(f"limit must be an integer between 1 and {MAX_DIFF_LIMIT}")
    before_index = {
        (sheet.name, address): cell
        for sheet in before.sheets
        for address, cell in sheet.cells.items()
    }
    after_index = {
        (sheet.name, address): cell
        for sheet in after.sheets
        for address, cell in sheet.cells.items()
    }
    keys = sorted(set(before_index) | set(after_index))
    changes: list[dict[str, Any]] = []
    for sheet_name, address in keys:
        left = before_index.get((sheet_name, address))
        right = after_index.get((sheet_name, address))
        left_payload = _cell_payload(left)
        right_payload = _cell_payload(right)
        if left_payload == right_payload:
            continue
        changes.append(
            {
                "sheet": sheet_name,
                "address": address,
                "before": left_payload,
                "after": right_payload,
            }
        )
    total = len(changes)
    page = changes[offset : offset + limit]
    more = offset + len(page) < total
    return {
        "changes": page,
        "offset": offset,
        "limit": limit,
        "total_changes": total,
        "next_offset": offset + len(page) if more else None,
        "truncated": more,
    }


def describe_model(workbook: Workbook, *, source_fingerprint: str | None = None) -> dict[str, Any]:
    """Sheet inventory without cell contents (agent ``describe``-shaped)."""
    fingerprint = None if source_fingerprint is None else require_fingerprint(source_fingerprint)
    result: dict[str, Any] = {
        "schema_version": workbook.schema_version,
        "model_version": workbook.model_version,
        "sheets": [
            {
                "name": sheet.name,
                "populated_cells": len(sheet.cells),
                "formulas": sum(1 for cell in sheet.cells.values() if cell.formula is not None),
                "dimensions": list(sheet.dimensions) if sheet.dimensions else None,
            }
            for sheet in workbook.sheets
        ],
        "cell_count": sum(len(sheet.cells) for sheet in workbook.sheets),
        "formula_count": sum(
            1 for sheet in workbook.sheets for cell in sheet.cells.values() if cell.formula is not None
        ),
    }
    if fingerprint is not None:
        result["source_fingerprint"] = fingerprint
    return result


def _ordered_cells(workbook: Workbook) -> list[tuple[str, str, Any]]:
    """Sheet order, then lexicographic address — same order as the full dumps."""
    ordered: list[tuple[str, str, Any]] = []
    for sheet in workbook.sheets:
        for address in sorted(sheet.cells):
            ordered.append((sheet.name, address, sheet.cells[address]))
    return ordered


def _page_slice(
    ordered: list[tuple[str, str, Any]],
    *,
    offset: int,
    limit: int | None,
) -> tuple[list[tuple[str, str, Any]], dict[str, Any] | None]:
    if limit is None:
        if offset != 0:
            raise ValueError("offset requires limit")
        return ordered, None
    if type(offset) is not int or offset < 0:
        raise ValueError("offset must be a non-negative integer")
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE_LIMIT:
        raise ValueError(f"limit must be an integer between 1 and {MAX_PAGE_LIMIT}")
    page = ordered[offset : offset + limit]
    more = offset + len(page) < len(ordered)
    paging = {
        "offset": offset,
        "limit": limit,
        "total_cells": len(ordered),
        "next_offset": offset + len(page) if more else None,
        "truncated": more,
    }
    return page, paging


def _cell_payload(cell: Any) -> dict[str, Any] | None:
    if cell is None:
        return None
    payload: dict[str, Any] = {
        "data_type": cell.data_type,
        "value": _json_value(cell.value),
    }
    if cell.formula is not None:
        payload["formula"] = cell.formula.expression
    return payload


def _json_value(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    return value


def _package_source(source: str | None) -> str | None:
    from .model import is_filesystem_path

    if source is None or is_filesystem_path(source):
        return None
    return source


def _single_line(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ")


def _not_carried(workbook: Workbook) -> list[str]:
    intake = workbook.metadata.get("intake") if isinstance(workbook.metadata, dict) else None
    items = intake.get("not_carried") if isinstance(intake, dict) else None
    if not isinstance(items, list):
        return []
    lines = []
    for item in items:
        if not isinstance(item, dict):
            continue
        where = item.get("where", "")
        sheet = item.get("sheet")
        what = item.get("what", "")
        count = item.get("count", "")
        place = f"{where} {sheet}" if isinstance(sheet, str) else str(where)
        lines.append(f"{place}: {what} ({count})")
    return lines


def _coordinate_lines(scan: str) -> set[str]:
    if _COORDINATE_HEADING not in scan:
        return set()
    section = scan.split(_COORDINATE_HEADING, 1)[1]
    return {line.strip() for line in section.splitlines() if line.strip()}


def _formula_corners(workbook: Workbook) -> set[str]:
    from workbook_forge import analyze_formula

    found: set[str] = set()
    for sheet in workbook.sheets:
        for cell in sheet.cells.values():
            if cell.formula is None:
                continue
            try:
                analysis = analyze_formula(cell.formula.expression)
            except (TypeError, ValueError, RecursionError):
                continue
            for reference in analysis.references:
                target = _resolve_sheet(workbook, reference.sheet, sheet.name)
                for address in (reference.start, reference.end):
                    if address and _ADDRESS.fullmatch(address):
                        found.add(f"{target}!{address}")
    return found


def _resolve_sheet(workbook: Workbook, raw: str | None, current: str) -> str:
    wanted = current if raw is None else raw
    for sheet in workbook.sheets:
        if sheet.name.casefold() == wanted.casefold():
            return sheet.name
    return wanted
