"""Each documented limit, tested at the limit and one step past it.

Deliberately changing any of these comparisons by one used to leave every test
passing. The last worksheet cell is XFD1048576: column 16384, row 1048576.
"""
from __future__ import annotations

import copy
import importlib
import importlib.util
import json
from pathlib import Path
import zipfile

import pytest

from workbook_forge import (
    ARRAY_VALUE_ELEMENTS,
    ARRAY_VALUE_JSON_BYTES,
    ArrayValue,
    ErrorValue,
    evaluate_result,
    python_engine,
    workbook,
)
from workbook_forge.primitives import MAX_JSON_BYTES
from workbook_forge import model
from workbook_forge.intake import intake_workbook_model
from workbook_forge.model import ModelError, calculate, hydrate
from workbook_forge.python_engine import MAX_WORKBOOK_CELLS, ToolkitError
from workbook_forge.workbook import UnsupportedWorkbook, Workbook, WorkbookError

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((ROOT / "fixtures" / "operating-scenario.workbook.json").read_text(encoding="utf-8"))
LIMIT_BOUNDARIES = json.loads(
    (ROOT / "fixtures" / "limit-boundaries.v1.json").read_text(encoding="utf-8")
)
LAST_ROW = 1_048_576
LAST_COLUMN = 16_384
UINT64_MAX = (1 << 64) - 1
# Stated in docs/behavior-profiles.md and CONTEXT.md. Written out here, not
# imported, so that changing the number in the code fails a test.
RANGE_CELL_LIMIT = 100_000
PACKAGE_BYTE_LIMIT = 128 * 1024 * 1024
# Excel's documented cell text limit (UTF-16 code units).
TEXT_UNIT_LIMIT = 32_767
ARRAY_ELEMENT_LIMIT = 100_000
WORKBOOK_CELL_LIMIT = 1_000_000
ARRAY_JSON_BYTE_LIMIT = 1_048_576
assert LIMIT_BOUNDARIES["cell_text_utf16"]["limit"] == TEXT_UNIT_LIMIT
assert LIMIT_BOUNDARIES["array_value_elements"]["limit"] == ARRAY_ELEMENT_LIMIT
assert LIMIT_BOUNDARIES["workbook_populated_cells"]["limit"] == WORKBOOK_CELL_LIMIT
assert LIMIT_BOUNDARIES["array_value_json_bytes"]["limit"] == ARRAY_JSON_BYTE_LIMIT
assert ARRAY_VALUE_ELEMENTS == ARRAY_ELEMENT_LIMIT
assert ARRAY_VALUE_JSON_BYTES == ARRAY_JSON_BYTE_LIMIT == MAX_JSON_BYTES
assert MAX_WORKBOOK_CELLS == WORKBOOK_CELL_LIMIT

INSIDE = ["A1", "XFD1", "A1048576", "XFD1048576"]
OUTSIDE = ["XFE1", "A1048577", "XFE1048577"]


def _document(change) -> str:
    document = copy.deepcopy(FIXTURE)
    change(document)
    return json.dumps(document)


def _cell(sheet: dict, address: str) -> dict:
    cells = sheet["cells"]
    if isinstance(cells, dict):
        return cells[address]
    return next(cell for cell in cells if cell["address"] == address)


# Canonical model


@pytest.mark.parametrize("address", INSIDE)
def test_model_accepts_a_binding_inside_the_sheet(address):
    document = _document(lambda data: data["bindings"]["outputs"].update(edge={"sheet": "Forecast", "address": address}))
    assert hydrate(document).bindings.outputs["edge"].address == address


@pytest.mark.parametrize("address", OUTSIDE)
def test_model_refuses_a_binding_outside_the_sheet(address):
    document = _document(lambda data: data["bindings"]["outputs"].update(edge={"sheet": "Forecast", "address": address}))
    with pytest.raises(ModelError, match="not a canonical A1 reference"):
        hydrate(document)


@pytest.mark.parametrize(
    "dimensions",
    [[1, LAST_ROW, 1, 3], [1, 3, 1, LAST_COLUMN], [1, LAST_ROW, 1, LAST_COLUMN], [1, 1, 1, 1]],
)
def test_model_accepts_dimensions_up_to_the_last_cell(dimensions):
    document = _document(lambda data: data["sheets"][0].update(dimensions=dimensions))
    assert hydrate(document).sheets[0].dimensions == tuple(dimensions)


@pytest.mark.parametrize(
    "dimensions",
    [
        [1, LAST_ROW + 1, 1, 3],
        [1, 3, 1, LAST_COLUMN + 1],
        [3, 1, 1, 3],
        [1, 3, 3, 1],
    ],
    ids=["row-past-last", "column-past-last", "rows-reversed", "columns-reversed"],
)
def test_model_refuses_dimensions_outside_the_sheet_or_reversed(dimensions):
    document = _document(lambda data: data["sheets"][0].update(dimensions=dimensions))
    with pytest.raises(ModelError, match="dimensions"):
        hydrate(document)


def _range_diagnostics(cell_count: int) -> list[tuple[str, str]]:
    def change(data):
        _cell(data["sheets"][1], "F2")["formula"]["expression"] = f"=SUM(Assumptions!A1:A{cell_count})"

    result = calculate(hydrate(_document(change)))
    return [(item.code, item.address) for item in result.diagnostics if item.address == "F2"]


def test_model_calculates_a_range_of_exactly_the_limit():
    assert _range_diagnostics(RANGE_CELL_LIMIT) == []


def test_model_refuses_a_range_one_cell_over_the_limit():
    assert _range_diagnostics(RANGE_CELL_LIMIT + 1) == [("resource_limit", "F2")]


def test_limits_have_their_documented_values():
    assert (model.MAX_ROW, model.MAX_COLUMN) == (LAST_ROW, LAST_COLUMN)
    assert model.MAX_RANGE_CELLS == RANGE_CELL_LIMIT
    assert workbook.MAX_PACKAGE_BYTES == PACKAGE_BYTE_LIMIT
    assert model.MAX_TEXT_LENGTH_UNITS == TEXT_UNIT_LIMIT
    assert model.CELL_TEXT_UTF16 == TEXT_UNIT_LIMIT
    assert ARRAY_VALUE_ELEMENTS == ARRAY_ELEMENT_LIMIT


def _at_limit_text() -> str:
    recipe = LIMIT_BOUNDARIES["cell_text_utf16"]["at_limit"]
    body = "x" * recipe["ascii_pad_units"] + recipe["astral"]
    assert model._utf16_text_units(body) == recipe["total_utf16_units"]
    return body


def _over_limit_text() -> str:
    recipe = LIMIT_BOUNDARIES["cell_text_utf16"]["over_limit"]
    body = "x" * recipe["ascii_pad_units"]
    assert model._utf16_text_units(body) == recipe["total_utf16_units"]
    return body


def test_text_cell_at_32767_utf16_units_loads():
    # Include one astral character so the limit is counted in UTF-16 units,
    # not Python characters (\U0001F680 is two units).
    body = _at_limit_text()

    def change(data):
        _cell(data["sheets"][1], "A2")["value"] = body
        _cell(data["sheets"][1], "A2")["data_type"] = "text"

    book = hydrate(_document(change))
    assert book.sheets[1].cells["A2"].value == body


def test_text_cell_at_32768_utf16_units_refused_resource_limit_with_location():
    body = _over_limit_text()

    def change(data):
        _cell(data["sheets"][1], "A2")["value"] = body
        _cell(data["sheets"][1], "A2")["data_type"] = "text"

    with pytest.raises(ModelError) as caught:
        hydrate(_document(change))
    assert caught.value.code == "resource_limit"
    message = caught.value.message
    assert "Forecast!A2" in message
    for fragment in LIMIT_BOUNDARIES["cell_text_utf16"]["message_contains"]:
        assert fragment in message
    assert f"observed {TEXT_UNIT_LIMIT + 1}" in message


def _xlsx_with_shared_string(path: Path, text: str) -> None:
    """Minimal workbook whose SST holds ``text`` referenced from Sheet1!A1."""
    escaped = (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    sst = (
        '<?xml version="1.0"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'count="1" uniqueCount="1">'
        f"<si><t>{escaped}</t></si></sst>"
    ).encode("utf-8")
    _package(
        path,
        {
            "[Content_Types].xml": (
                b'<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                b'<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                b'<Default Extension="xml" ContentType="application/xml"/>'
                b'<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                b'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                b'<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
                b"</Types>"
            ),
            "xl/_rels/workbook.xml.rels": (
                b'<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
                b'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
                b"</Relationships>"
            ),
            "xl/worksheets/sheet1.xml": (
                b'<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                b'<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData></worksheet>'
            ),
            "xl/sharedStrings.xml": sst,
        },
    )


def test_intake_shared_string_over_limit_refused(tmp_path):
    path = tmp_path / "oversize-sst.xlsx"
    _xlsx_with_shared_string(path, _over_limit_text())
    with pytest.raises(WorkbookError) as caught:
        intake_workbook_model(path)
    assert caught.value.code == "resource_limit"
    message = str(caught.value)
    for fragment in LIMIT_BOUNDARIES["cell_text_utf16"]["message_contains"]:
        assert fragment in message
    assert f"observed {TEXT_UNIT_LIMIT + 1}" in message


def test_intake_shared_string_at_limit_loads(tmp_path):
    path = tmp_path / "at-limit-sst.xlsx"
    body = _at_limit_text()
    _xlsx_with_shared_string(path, body)
    book = intake_workbook_model(path)
    assert book.sheets[0].cells["A1"].value == body


def test_array_result_over_element_cap_refused_before_materialising(monkeypatch):
    recipe = LIMIT_BOUNDARIES["array_value_elements"]["over_limit"]
    rows = recipe["rows"]
    columns = recipe["columns"]
    observed = recipe["observed"]
    constructed: list[tuple[int, int]] = []
    real_post_init = ArrayValue.__post_init__

    def tracking_post_init(self):
        constructed.append(self.shape)
        return real_post_init(self)

    monkeypatch.setattr(ArrayValue, "__post_init__", tracking_post_init)
    result = evaluate_result(f"=SEQUENCE({rows},{columns})")
    assert isinstance(result, ErrorValue)
    assert result.code == "resource_limit"
    for fragment in LIMIT_BOUNDARIES["array_value_elements"]["message_contains"]:
        assert fragment in result.message
    assert f"observed {observed}" in result.message
    assert constructed == []


def test_array_result_over_element_cap_is_resource_limit_with_location():
    recipe = LIMIT_BOUNDARIES["array_value_elements"]["over_limit"]
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "Data",
                "name": "Data",
                "cells": {
                    "A1": {"formula": f"=SEQUENCE({recipe['rows']},{recipe['columns']})"},
                },
            }
        ],
        "inputs": {},
        "outputs": {"out": {"sheet": "Data", "address": "A1"}},
    }
    report = json.loads(python_engine.calculate(json.dumps(document)))
    matches = [
        item
        for item in report["diagnostics"]
        if item.get("code") == "resource_limit"
        and item.get("address") == "A1"
        and item.get("sheet") == "Data"
    ]
    assert matches, report["diagnostics"]
    message = matches[0]["message"]
    for fragment in LIMIT_BOUNDARIES["array_value_elements"]["message_contains"]:
        assert fragment in message
    assert f"observed {recipe['observed']}" in message


def test_mmult_over_element_cap_is_resource_limit(monkeypatch):
    """Inputs stay under the element cap; the MMULT result shape alone must refuse.

    Production MMULT also caps each input dimension at 64, which keeps every
    legal result under 100k elements. Raise that matrix-dim profile for this
    pin so the Spec 03 result-shape gate is reachable (same fixture as Rust).
    """
    from workbook_forge import worksheet_functions

    recipe = LIMIT_BOUNDARIES["array_value_elements"]["mmult_over_limit"]
    assert recipe["rows"] * recipe["columns"] == recipe["observed"]
    assert recipe["observed"] > ARRAY_ELEMENT_LIMIT
    monkeypatch.setattr(worksheet_functions, "_MATRIX_MAX_DIM", max(recipe["rows"], recipe["columns"]))
    result = evaluate_result(recipe["formula"])
    assert isinstance(result, ErrorValue)
    assert result.code == "resource_limit"
    for fragment in LIMIT_BOUNDARIES["array_value_elements"]["message_contains"]:
        assert fragment in result.message
    assert f"observed {recipe['observed']}" in result.message


def test_sequence_product_observed_is_rows_times_columns():
    recipe = LIMIT_BOUNDARIES["array_value_elements"]["product_over_limit"]
    assert recipe["rows"] * recipe["columns"] == recipe["observed"]
    result = evaluate_result(recipe["formula"])
    assert isinstance(result, ErrorValue)
    assert result.code == "resource_limit"
    assert f"observed {recipe['observed']}" in result.message
    assert "(limit 100000)" in result.message


def test_filter_oversize_is_resource_limit_not_swallowed_by_iferror(monkeypatch):
    """FILTER must raise Spec 03 refusal, not catchable #NUM! for IFERROR."""
    from workbook_forge import _array_elements_message

    def boom(self):
        raise ValueError(_array_elements_message(ARRAY_ELEMENT_LIMIT + 1))

    monkeypatch.setattr(ArrayValue, "__post_init__", boom)
    result = evaluate_result("=FILTER({1;2;3},{TRUE;TRUE;TRUE})")
    assert isinstance(result, ErrorValue)
    assert result.code == "resource_limit"
    assert f"observed {ARRAY_ELEMENT_LIMIT + 1}" in result.message
    wrapped = evaluate_result('=IFERROR(FILTER({1;2;3},{TRUE;TRUE;TRUE}),"x")')
    assert isinstance(wrapped, ErrorValue)
    assert wrapped.code == "resource_limit"
    assert wrapped.message.startswith("array_value_elements exceeded:")


def test_binary_with_oversize_array_preserves_resource_limit_past_iferror():
    """`#N/A+SEQUENCE(over)` must refuse; IFERROR must not catch resource_limit."""
    result = evaluate_result("=IFERROR(#N/A+SEQUENCE(100001),42)")
    assert isinstance(result, ErrorValue)
    assert result.code == "resource_limit"
    assert "observed 100001" in result.message
    assert "(limit 100000)" in result.message


def test_isref_oversize_array_preserves_resource_limit():
    result = evaluate_result("=ISREF(SEQUENCE(100001))")
    assert isinstance(result, ErrorValue)
    assert result.code == "resource_limit"
    assert "observed 100001" in result.message


def test_sheets_oversize_array_preserves_resource_limit_past_iferror():
    result = evaluate_result("=IFERROR(SHEETS(SEQUENCE(100001)),42)")
    assert isinstance(result, ErrorValue)
    assert result.code == "resource_limit"
    assert "observed 100001" in result.message


class _SizedCells(dict):
    """Synthetic cell map: reports ``size`` for the populated-cell budget without allocating."""

    def __init__(self, size: int, seed: dict | None = None):
        super().__init__(seed or {"A1": {"value": 1}})
        self._size = size

    def __len__(self) -> int:
        return self._size


def test_workbook_populated_cells_at_limit_loads():
    recipe = LIMIT_BOUNDARIES["workbook_populated_cells"]["at_limit"]
    observed = recipe["observed"]
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "data",
                "name": "Data",
                "cells": _SizedCells(observed),
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    # Synthetic ``__len__`` reports the budget; seed holds one real cell so
    # validate can finish without allocating a million entries.
    model = python_engine._normalize_model(document)
    assert model["sheets"][0]["cells"]["A1"]["value"] == 1


def test_workbook_populated_cells_over_limit_is_resource_limit():
    recipe = LIMIT_BOUNDARIES["workbook_populated_cells"]["over_limit"]
    observed = recipe["observed"]
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "data",
                "name": "Data",
                "cells": _SizedCells(observed),
            }
        ],
        "inputs": {},
        "outputs": {},
    }
    with pytest.raises(ToolkitError) as caught:
        python_engine._normalize_model(document)
    assert caught.value.code == "resource_limit"
    message = caught.value.message
    for fragment in LIMIT_BOUNDARIES["workbook_populated_cells"]["message_contains"]:
        assert fragment in message
    assert f"observed {observed}" in message
    assert "!" not in message.split("exceeded")[0]  # workbook-wide: no sheet!address


def _canonical_populated_document(*sheet_sizes: int) -> dict:
    """Parsed canonical workbook whose cell maps report synthetic lengths.

    ``hydrate`` builds the workbook through ``_workbook`` after JSON parsing.
    ``_SizedCells`` reports the populated-cell budget without allocating it,
    the same stand-in the toolkit normalize tests use.
    """
    sheets = []
    for index, size in enumerate(sheet_sizes, start=1):
        sheets.append(
            {
                "name": f"Sheet{index}",
                "cells": _SizedCells(
                    size,
                    {
                        "A1": {
                            "address": "A1",
                            "value": index,
                            "data_type": "number",
                        }
                    },
                ),
            }
        )
    return {
        "schema_version": 1,
        "model_version": 1,
        "metadata": {},
        "sheets": sheets,
    }


def test_canonical_hydrate_populated_cells_at_limit_loads():
    observed = LIMIT_BOUNDARIES["workbook_populated_cells"]["at_limit"]["observed"]
    book = model._workbook(_canonical_populated_document(observed))
    assert book.sheets[0].cells["A1"].value == 1


def test_canonical_hydrate_populated_cells_over_limit_is_resource_limit():
    observed = LIMIT_BOUNDARIES["workbook_populated_cells"]["over_limit"]["observed"]
    with pytest.raises(ModelError) as caught:
        model._workbook(_canonical_populated_document(observed))
    assert caught.value.code == "resource_limit"
    message = caught.value.message
    for fragment in LIMIT_BOUNDARIES["workbook_populated_cells"]["message_contains"]:
        assert fragment in message
    assert f"observed {observed}" in message
    assert "!" not in message.split("exceeded")[0]  # workbook-wide: no sheet!address


def test_canonical_hydrate_populated_cells_sum_to_limit_loads():
    limit = LIMIT_BOUNDARIES["workbook_populated_cells"]["limit"]
    book = model._workbook(_canonical_populated_document(limit - 1, 1))
    assert book.sheets[0].cells["A1"].value == 1
    assert book.sheets[1].cells["A1"].value == 2


def test_canonical_hydrate_populated_cells_sum_across_sheets_is_resource_limit():
    limit = LIMIT_BOUNDARIES["workbook_populated_cells"]["limit"]
    observed = limit + 1
    with pytest.raises(ModelError) as caught:
        model._workbook(_canonical_populated_document(limit - 1, 2))
    assert caught.value.code == "resource_limit"
    message = caught.value.message
    for fragment in LIMIT_BOUNDARIES["workbook_populated_cells"]["message_contains"]:
        assert fragment in message
    assert f"observed {observed}" in message
    assert "!" not in message.split("exceeded")[0]


def test_intake_workbook_populated_cells_over_limit_is_resource_limit(tmp_path, monkeypatch):
    """Intake refuses past the cap via the Spec 03 helper (synthetic counter; no 1M-cell xlsx)."""
    path = tmp_path / "tiny.xlsx"
    _package(path)
    over = LIMIT_BOUNDARIES["workbook_populated_cells"]["over_limit"]["observed"]
    real = workbook._refuse_workbook_populated_cells
    seen: list[int] = []

    def fake_refuse(observed: int) -> None:
        seen.append(observed)
        # First real cell bump → documented over-limit observed count.
        real(over if observed else observed)

    monkeypatch.setattr(workbook, "_refuse_workbook_populated_cells", fake_refuse)
    with pytest.raises(WorkbookError) as caught:
        Workbook.open(path)
    assert caught.value.code == "resource_limit"
    message = str(caught.value)
    for fragment in LIMIT_BOUNDARIES["workbook_populated_cells"]["message_contains"]:
        assert fragment in message
    assert f"observed {over}" in message
    assert seen  # intake counted at least one cell before refusing


def _array_json_wire(pad_units: int, pad_char: str = "a") -> dict:
    """Build ``{"rows":[[pad]]}``; expected size from independent compact-JSON arithmetic."""
    return {"rows": [[pad_char * pad_units]]}


def _independent_array_json_bytes(wire: dict) -> int:
    encoding = LIMIT_BOUNDARIES["array_value_json_bytes"]["encoding"]
    separators = tuple(encoding["separators"])
    return len(
        json.dumps(
            wire,
            ensure_ascii=encoding["ensure_ascii"],
            allow_nan=encoding["allow_nan"],
            separators=separators,
        ).encode("utf-8")
    )


def test_array_value_json_bytes_at_1048576_admits():
    recipe = LIMIT_BOUNDARIES["array_value_json_bytes"]["at_limit"]
    # Independent arithmetic: empty-text wrapper overhead + pad → exactly 1 MiB.
    overhead = _independent_array_json_bytes(_array_json_wire(0, recipe["pad_char"]))
    assert overhead == recipe["wrapper_overhead_bytes"]
    pad = ARRAY_JSON_BYTE_LIMIT - overhead
    assert pad == recipe["pad_units"]
    wire = _array_json_wire(pad, recipe["pad_char"])
    observed = _independent_array_json_bytes(wire)
    assert observed == recipe["observed"] == ARRAY_JSON_BYTE_LIMIT
    assert python_engine.admit_array_wire(wire) is wire


def test_array_value_json_bytes_over_1048576_refused_resource_limit(monkeypatch):
    recipe = LIMIT_BOUNDARIES["array_value_json_bytes"]["over_limit"]
    overhead = _independent_array_json_bytes(_array_json_wire(0, recipe["pad_char"]))
    pad = ARRAY_JSON_BYTE_LIMIT - overhead + 1
    assert pad == recipe["pad_units"]
    wire = _array_json_wire(pad, recipe["pad_char"])
    observed = _independent_array_json_bytes(wire)
    assert observed == recipe["observed"] == ARRAY_JSON_BYTE_LIMIT + 1
    with pytest.raises(ToolkitError) as caught:
        python_engine.admit_array_wire(wire)
    assert caught.value.code == "resource_limit"
    message = caught.value.message
    for fragment in LIMIT_BOUNDARIES["array_value_json_bytes"]["message_contains"]:
        assert fragment in message
    assert f"observed {observed}" in message

    # Cell-tied calculate path: sheet + address on the diagnostic.
    oversize = ArrayValue(((recipe["pad_char"] * pad,),))

    def fake_evaluate(*_args, **_kwargs):
        return oversize

    monkeypatch.setattr(python_engine, "evaluate_result", fake_evaluate)
    document = {
        "schema_version": 1,
        "sheets": [
            {
                "id": "Data",
                "name": "Data",
                "cells": {"A1": {"formula": "=SEQUENCE(1,1)"}},
            }
        ],
        "inputs": {},
        "outputs": {"out": {"sheet": "Data", "address": "A1"}},
    }
    report = json.loads(python_engine.calculate(json.dumps(document)))
    matches = [
        item
        for item in report["diagnostics"]
        if item.get("code") == "resource_limit"
        and item.get("address") == "A1"
        and item.get("sheet") == "Data"
    ]
    assert matches, report["diagnostics"]
    for fragment in LIMIT_BOUNDARIES["array_value_json_bytes"]["message_contains"]:
        assert fragment in matches[0]["message"]
    assert f"observed {observed}" in matches[0]["message"]


def test_array_value_json_bytes_early_exits_without_full_encode():
    """Text-heavy under-element-cap arrays must refuse before encoding the whole payload.

    Reuses one pad string across many rows so construction is cheap; a full
    compact encode would be hundreds of MiB. Early-exit must keep refusal bounded.
    """
    import time

    from workbook_forge.primitives import PrimitiveError, _check_json_size

    pad = "a" * 32_767
    # 40 rows × 32767 ASCII ≫ 1 MiB JSON; element count stays under 100_000.
    wire = {"rows": [[pad] for _ in range(40)]}
    started = time.perf_counter()
    with pytest.raises(ToolkitError) as caught:
        python_engine.admit_array_wire(wire)
    elapsed = time.perf_counter() - started
    assert caught.value.code == "resource_limit"
    assert "array_value_json_bytes exceeded: observed" in caught.value.message
    assert "(limit 1048576)" in caught.value.message
    assert elapsed < 2.0, f"admit must early-exit; took {elapsed:.2f}s"

    # Primitives interchange path: same early-exit for encoded array matrices.
    encoded = {"array": [[pad] for _ in range(40)]}
    started = time.perf_counter()
    with pytest.raises(PrimitiveError) as primitive:
        _check_json_size(encoded)
    elapsed = time.perf_counter() - started
    assert primitive.value.code == "resource_limit"
    assert "array_value_json_bytes exceeded: observed" in primitive.value.message
    assert elapsed < 2.0, f"primitives check must early-exit; took {elapsed:.2f}s"


# Workbook package reader


def _package(path: Path, extra: dict[str, bytes] | None = None) -> int:
    """Write a small workbook. Return the total size of its parts."""
    parts = {
        "[Content_Types].xml": b'<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="bin" ContentType="application/octet-stream"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        "_rels/.rels": b'<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": b'<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": b'<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": b'<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1"><v>1</v></c></row></sheetData></worksheet>',
    }
    parts.update(extra or {})
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return sum(len(data) for data in parts.values())


@pytest.mark.parametrize("address", INSIDE)
def test_workbook_accepts_an_edit_inside_the_sheet(tmp_path, address):
    _package(tmp_path / "book.xlsx")
    with Workbook.open(tmp_path / "book.xlsx") as book:
        book.set_value("Sheet1", address, 5)
        assert book.get("Sheet1", address).value == 5


@pytest.mark.parametrize("address", OUTSIDE)
def test_workbook_refuses_an_edit_outside_the_sheet(tmp_path, address):
    _package(tmp_path / "book.xlsx")
    with Workbook.open(tmp_path / "book.xlsx") as book:
        with pytest.raises(ValueError, match="outside Excel worksheet bounds"):
            book.set_value("Sheet1", address, 5)


def test_package_limit_counts_all_parts_together(tmp_path, monkeypatch):
    """Two parts that each fit must still be refused when their total does not."""
    filler = b"x" * 4096
    total = _package(tmp_path / "book.xlsx", {"custom/a.bin": filler, "custom/b.bin": filler})

    monkeypatch.setattr(workbook, "MAX_PACKAGE_BYTES", total)
    with Workbook.open(tmp_path / "book.xlsx") as book:
        assert book.sheet_names == ("Sheet1",)

    monkeypatch.setattr(workbook, "MAX_PACKAGE_BYTES", total - 1)
    assert total - 1 > len(filler)
    with pytest.raises(UnsupportedWorkbook, match="size limit"):
        Workbook.open(tmp_path / "book.xlsx")


# Calculation engines


ENGINES = {"python": "workbook_forge.python_engine", "rust": "workbook_forge._native"}


@pytest.fixture(params=sorted(ENGINES))
def engine(request):
    name = ENGINES[request.param]
    if request.param == "rust" and importlib.util.find_spec(name) is None:
        pytest.skip("optional Rust extension is not installed")
    return importlib.import_module(name)


def _model(cells: dict | None = None) -> str:
    return json.dumps({
        "schema_version": 1,
        "sheets": [{"id": "data", "name": "Data", "cells": cells or {"A1": {"value": 1}}}],
        "inputs": {},
        "outputs": {},
    })


EDIT = json.dumps([{"sheet": "Data", "address": "A1", "value": 2}])


def test_revision_counter_reaches_its_last_value(engine):
    session = engine.Session(_model(), revision=UINT64_MAX - 1)
    assert session.apply(EDIT, UINT64_MAX - 1) == UINT64_MAX


def test_revision_counter_stops_at_its_last_value(engine):
    session = engine.Session(_model(), revision=UINT64_MAX)
    with pytest.raises(ValueError, match="resource_limit"):
        session.apply(EDIT, UINT64_MAX)
    assert session.revision == UINT64_MAX
    assert "revision" not in json.loads(session.snapshot())


@pytest.mark.parametrize("address", INSIDE)
def test_engine_accepts_a_cell_inside_the_sheet(engine, address):
    session = engine.Session(_model(cells={address: {"value": 1}}))
    assert address in json.loads(session.snapshot())["sheets"][0]["cells"]


@pytest.mark.parametrize("address", OUTSIDE)
def test_engine_refuses_a_cell_outside_the_sheet(engine, address):
    with pytest.raises(ValueError):
        engine.Session(_model(cells={address: {"value": 1}}))


def test_python_engine_is_the_module_under_test():
    # The engine fixture must not silently fall back to one implementation.
    assert importlib.import_module(ENGINES["python"]) is python_engine
