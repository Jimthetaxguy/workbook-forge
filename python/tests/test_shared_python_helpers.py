"""Shared non-evaluator helpers stay one implementation.

These pin the A1 column encoder/decoder and the sparse cell-map footprint used
by conversion and canonical import. Changing either is a visible decision.
"""

from __future__ import annotations

import pytest

from workbook_forge.model import Cell, cell_map_dimensions
from workbook_forge.workbook import _column_name, _letters_to_column
from workbook_forge.xlsx_features import column_number


def test_column_letters_round_trip():
    for column in (1, 26, 27, 702, 16_384):
        letters = _column_name(column)
        assert _letters_to_column(letters) == column
        assert column_number(letters) == column


def test_cell_map_dimensions_empty_and_sparse():
    assert cell_map_dimensions({}) is None
    cells = {
        "B2": Cell("B2", 1, "number"),
        "A10": Cell("A10", 2, "number"),
        "C1": Cell("C1", 3, "number"),
    }
    assert cell_map_dimensions(cells) == (1, 10, 1, 3)


def test_cell_map_dimensions_refuses_past_excel_grid():
    with pytest.raises(ValueError):
        cell_map_dimensions({"XFE1": Cell("XFE1", 1, "number")})
    with pytest.raises(ValueError):
        cell_map_dimensions({"A1048577": Cell("A1048577", 1, "number")})
