"""Regression checks for session snapshots and incremental Python calculation."""

from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event

import pytest

from workbook_forge import python_engine as engine


def session(*, formula="=A1*2", bound=True):
    cells = {
        "A1": {"value": 1}, "B1": {"formula": formula},
        "A2": {"value": 10}, "B2": {"formula": "=A2+1"},
    }
    return engine.Session(json.dumps({
        "schema_version": 1,
        "sheets": [{"id": "s", "name": "S", "cells": cells}],
        "inputs": {"x": {"sheet": "S", "address": "A1", "kind": "number", "min": 0}},
        "outputs": {"out": {"sheet": "S", "address": "B1"}} if bound else {},
    }))


def test_literal_edits_reuse_the_plan_without_crossing_fork_or_transaction_boundaries(monkeypatch):
    live = session()
    assert json.loads(live.calculate())["outputs"] == {"out": 2}
    fork = live.fork()

    def unexpected_build(*args, **kwargs):
        pytest.fail("an existing literal edit reparsed the workbook")

    monkeypatch.setattr(engine._Graph, "build", unexpected_build)
    before = live.snapshot()
    with pytest.raises(engine.ToolkitError, match="invalid_input"):
        live.apply('[{"sheet":"S","address":"A2","value":50},{"sheet":"S","address":"A1","value":-1}]')
    assert live.snapshot() == before and live.revision == 0
    live.set_inputs('{"x":3}', 0)
    fork.set_inputs('{"x":4}', 0)
    assert json.loads(fork.calculate())["outputs"] == {"out": 8}
    assert json.loads(live.calculate())["outputs"] == {"out": 6}
    live.apply('[{"sheet":"S","address":"A2","value":100}]')
    repeated = json.loads(live.calculate())
    assert repeated["evaluated_cells"] == []
    assert repeated["values"] == {"S!A1": 3, "S!B1": 6}


def test_structural_edit_and_literal_before_publication_refresh_output_closure():
    live = session()
    live.calculate()
    live.apply('[{"sheet":"S","address":"B1","formula":"=B2*3"}]')
    live.apply('[{"sheet":"S","address":"A2","value":7}]')
    report = json.loads(live.calculate())
    assert report["values"] == {"S!A2": 7, "S!B2": 8, "S!B1": 24}
    assert report["evaluated_cells"] == ["S!B1", "S!B2"]
    live.apply('[{"sheet":"S","address":"A2","value":11}]')
    assert json.loads(live.calculate())["outputs"] == {"out": 36}


def test_scalar_to_array_falls_back_to_the_same_partial_result_and_budget(monkeypatch):
    monkeypatch.setattr(engine, "MAX_RESULT_CELLS", 5)
    live = session(formula="=IF(A1=1,42,SEQUENCE(A1))", bound=False)
    assert json.loads(live.calculate())["values"]["S!B1"] == 42
    live.set_inputs('{"x":4}')
    refused = json.loads(live.calculate_report())
    assert refused["diagnostics"][0]["code"] == "resource_limit"
    # The ordinary pass reuses B2 before reserving space for B1's four rows.
    assert refused["values"] == {"S!A1": 4, "S!A2": 10, "S!B2": 11}
    live.set_inputs('{"x":2}')
    recovered = json.loads(live.calculate_report())
    assert recovered["base_revision"] == 0
    assert recovered["values"]["S!B1"] == {"rows": [[1], [2]]}


def test_in_flight_scalar_pass_keeps_its_old_model_and_cannot_publish(monkeypatch):
    live = session()
    live.calculate()
    live.set_inputs('{"x":5}')
    original = engine._evaluate_node
    started, resume = Event(), Event()

    def paused(*args):
        started.set()
        assert resume.wait(5)
        return original(*args)

    monkeypatch.setattr(engine, "_evaluate_node", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(live.calculate_report)
        assert started.wait(5)
        live.set_inputs('{"x":7}')
        resume.set()
        old = json.loads(pending.result())
    assert old["stale"] and old["values"]["S!B1"] == 10
    current = json.loads(live.calculate_report())
    assert current["base_revision"] == 0 and current["values"]["S!B1"] == 14
