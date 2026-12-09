"""A formula calling a name the function inventory does not list says so.

The toolkit and canonical diagnostics for such a call keep their code and
first words and add that the name is not in the catalog and, when one is
close, the inventory name it most likely meant. A function the inventory
lists but the engine does not calculate keeps its message. Each expected
suggestion follows from the spelling alone: one letter added, dropped or
replaced from a single Microsoft function name.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from workbook_forge.catalog import closest_function, list_functions, unknown_function_hint
from workbook_forge.model import calculate, hydrate
from workbook_forge.toolkit import WorkbookModel
from workbook_forge.workbook import UnsupportedWorkbook, Workbook
from workbook_forge.xlsx import export_xlsx

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("name", "hint"),
    [
        ("SUMM", " (not in the function catalog; did you mean SUM?)"),
        ("VLOKUP", " (not in the function catalog; did you mean VLOOKUP?)"),
        ("xlookp", " (not in the function catalog; did you mean XLOOKUP?)"),
        ("QQQQZZ", " (not in the function catalog)"),
        ("CELL", ""),
        ("sum", ""),
    ],
)
def test_the_hint_follows_the_inventory(name, hint):
    assert unknown_function_hint(name) == hint


def test_a_listed_name_is_its_own_closest():
    assert closest_function("vlookup") == "VLOOKUP"


def test_no_suggested_name_moves_the_export_refusal_code():
    # Export joins diagnostics into this refusal and reads its code from the text.
    prefix = "cannot export calculation diagnostics: unsupported function ZZ (not in the function catalog; did you mean"
    moved = [
        item["name"] for item in list_functions()
        if UnsupportedWorkbook(f"{prefix} {item['name']}?)").code != "calculation_diagnostics"
    ]
    assert moved == []


def _toolkit_message(formula: str) -> dict:
    model = WorkbookModel(["Data"], outputs={"o": {"sheet": "Data", "address": "A1"}})
    model.set_formula("Data", "A1", formula)
    [diagnostic] = model.calculate()["diagnostics"]
    return diagnostic


def test_toolkit_diagnostic_suggests_the_function():
    assert _toolkit_message("=SUMM(1,2)") == {
        "code": "unsupported_formula",
        "message": "unsupported function SUMM (not in the function catalog; did you mean SUM?)",
        "sheet": "Data",
        "address": "A1",
    }


def test_toolkit_diagnostic_for_a_listed_but_uncalculated_function_is_unchanged():
    assert _toolkit_message('=CELL("row")')["message"] == "unsupported function CELL"


def test_toolkit_export_refusal_keeps_its_code(tmp_path):
    model = WorkbookModel(["Data"], outputs={"o": {"sheet": "Data", "address": "A1"}})
    model.set_formula("Data", "A1", "=VLOKUP(1,B1:C2,2)")
    with pytest.raises(UnsupportedWorkbook) as raised:
        export_xlsx(model, tmp_path / "out.xlsx")
    assert raised.value.code == "calculation_diagnostics"
    assert str(raised.value) == (
        "cannot export calculation diagnostics: unsupported function VLOKUP (not in the function catalog; did you mean VLOOKUP?)"
    )


def test_canonical_diagnostic_suggests_the_function_and_keeps_the_bare_name():
    document = json.loads((ROOT / "fixtures/operating-scenario.workbook.json").read_text(encoding="utf-8"))
    document["sheets"][1]["cells"]["Z1"] = {
        "address": "Z1", "value": None, "data_type": "blank",
        "formula": {"expression": "=AVERAG(B2:B3)", "dependencies": [], "result": None},
    }
    [diagnostic] = [item for item in calculate(hydrate(json.dumps(document))).diagnostics if item.address == "Z1"]
    assert (diagnostic.code, diagnostic.message, diagnostic.function) == (
        "unsupported_formula",
        "unsupported function AVERAG (not in the function catalog; did you mean AVERAGE?)",
        "AVERAG",
    )


def test_legacy_workbook_refusal_suggests_and_keeps_its_code(tmp_path):
    model = WorkbookModel(["Data"], outputs={"kept": {"sheet": "Data", "address": "B1"}})
    model.set_value("Data", "B1", 1)
    model.set_formula("Data", "A1", "=SUMM(1,2)")
    path = export_xlsx(model, tmp_path / "source.xlsx")
    with Workbook.open(path) as workbook:
        with pytest.raises(UnsupportedWorkbook) as raised:
            workbook.calculate_cells_to(tmp_path / "out.xlsx", ["Data!A1"])
    assert raised.value.code == UnsupportedWorkbook("function SUMM is not in the Workbook Forge catalog at Data!A1").code
    assert str(raised.value) == "function SUMM is not in the Workbook Forge catalog at Data!A1 (did you mean SUM?)"
