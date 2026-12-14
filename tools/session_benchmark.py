"""Time engine and public SDK calls on the same synthetic grid used for agent reads."""

import json
from statistics import median
from time import perf_counter

from agent_page_benchmark import workbook
from workbook_forge import python_engine
from workbook_forge.toolkit import WorkbookModel


def measure(name, set_price, calculate):
    first = calculate()
    assert first["values"]["S!D1"] == 5
    edits, repeats = [], []
    for price in range(3, 8):
        start = perf_counter()
        set_price(price)
        result = calculate()
        edited = perf_counter()
        unchanged = calculate()
        finished = perf_counter()
        assert not result["diagnostics"]
        assert result["values"]["S!D1"] == 5 * price
        assert result["evaluated_cells"] == ["S!B1", "S!C1", "S!D1"]
        assert unchanged["values"] == result["values"] and not unchanged["evaluated_cells"]
        edits.append((edited - start) * 1000)
        repeats.append((finished - edited) * 1000)
    print(name, json.dumps({"edit_median_ms": median(edits), "repeat_median_ms": median(repeats)}))


if __name__ == "__main__":
    grid = workbook()
    grid["inputs"] = {"price": {"sheet": "S", "address": "A1", "kind": "number"}}
    session = python_engine.Session(json.dumps(grid))
    measure("Session", lambda n: session.set_inputs(json.dumps({"price": n})),
            lambda: json.loads(session.calculate()))
    model = WorkbookModel(document=grid)
    measure("WorkbookModel", lambda n: model.set_inputs({"price": n}), model.calculate)
