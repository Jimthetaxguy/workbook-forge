"""A refusal from either engine carries its code as ``error.code``.

The Python engine raises ``ToolkitError``; the native bridge raised a bare
``ValueError`` whose code was only the prefix of its text, so a caller reading
``error.code`` got an answer from one engine and an ``AttributeError`` from
the other.
"""

from __future__ import annotations

import importlib
import importlib.util
import json

import pytest

ENGINE_MODULES = {"python": "workbook_forge.python_engine", "rust": "workbook_forge._native"}


@pytest.fixture(params=["python", "rust"])
def engine(request):
    module_name = ENGINE_MODULES[request.param]
    if request.param == "rust" and importlib.util.find_spec(module_name) is None:
        pytest.skip("optional Rust extension is not installed")
    return importlib.import_module(module_name)


def _model(name: str = "Data", cells: dict | None = None) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "sheets": [{"id": "data", "name": name, "cells": cells or {"A1": {"value": 1}}}],
            "inputs": {},
            "outputs": {},
        }
    )


@pytest.mark.parametrize("name", ["", "A" * 32, "a[b", "a:b", "a/b", "'a", "a'", "a\tb", "\U0001F600" * 16])
def test_a_worksheet_name_excel_refuses_is_invalid_sheet(engine, name):
    with pytest.raises(ValueError) as caught:
        engine.Session(_model(name))
    assert caught.value.code == "invalid_sheet"
    assert str(caught.value).startswith("invalid_sheet: ")
    assert not caught.value.message.startswith("invalid_sheet")


@pytest.mark.parametrize("name", ["A" * 31, "\U0001F600" * 15 + "a", "Sheet 1"])
def test_a_worksheet_name_at_the_limit_loads(engine, name):
    assert engine.Session(_model(name)).revision == 0


def test_an_edit_refusal_carries_its_code(engine):
    session = engine.Session(_model())
    with pytest.raises(ValueError) as caught:
        session.apply(json.dumps([{"sheet": "Missing", "address": "A1", "value": 2}]), None)
    assert isinstance(caught.value.code, str) and caught.value.code
    assert str(caught.value) == f"{caught.value.code}: {caught.value.message}"
