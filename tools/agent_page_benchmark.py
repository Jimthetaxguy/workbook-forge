"""Measure the first and subsequent 40-cell pages through both JSON-lines adapters."""

import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter

ROWS = 2500
PAGE = 40
PAGES = 11


def workbook():
    cells = {}
    for row in range(1, ROWS + 1):
        cells[f"A{row}"] = {"value": row}
        cells[f"B{row}"] = {"formula": f"=A{row}*2"}
        cells[f"C{row}"] = {"formula": f"=B{row}+A{row}"}
        cells[f"D{row}"] = {"formula": f"=SUM(B{row}:C{row})"}
    return {"schema_version": 1, "sheets": [{"id": "s", "name": "S", "cells": cells}]}


def measure(command, source):
    with subprocess.Popen(
        [*command, str(source), "--output-dir", str(source.parent)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        env=dict(os.environ, PYTHONPATH=str(Path("python").resolve())),
    ) as process:
        def send(operation, **arguments):
            line = json.dumps({"operation": operation, "arguments": arguments})
            start = perf_counter()
            print(line, file=process.stdin, flush=True)
            response = json.loads(process.stdout.readline())
            elapsed = (perf_counter() - start) * 1000
            assert response["ok"], response
            return response["result"], elapsed

        send("discover")  # Exclude process startup and model loading.
        samples = []
        for page in range(PAGES):
            offset = page * PAGE
            result, elapsed = send("read", sheet="S", limit=PAGE, offset=offset, expected_revision=0)
            assert result["total_cells"] == ROWS * 4
            assert result["next_offset"] == offset + PAGE
            assert [c["address"] for c in result["cells"]] == [
                f"{'ABCD'[i % 4]}{i // 4 + 1}" for i in range(offset, offset + PAGE)
            ]
            assert result["cells"][1]["dependencies"] == [f"S!A{offset // 4 + 1}"]
            samples.append(elapsed)
        send("edit", expected_revision=0, edits=[{"sheet": "S", "address": "B1", "value": 42}])
        after, rebuild = send("read", sheet="S", expected_revision=1)
        assert after["cells"][1]["dependencies"] == []
        assert after["cells"][1]["content"]["value"] == 42
        process.stdin.close()
        if process.wait(timeout=10):
            raise RuntimeError(f"{command} exited unsuccessfully")
        return {"first_ms": samples[0], "next_median_ms": median(samples[1:]), "after_edit_ms": rebuild}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "grid.json"
        source.write_text(json.dumps(workbook()), encoding="utf-8")
        for name, command in [
            ("python", [sys.executable, "-m", "workbook_forge.cli", "agent"]),
            ("rust", ["rust/target/release/examples/agent_workbook"]),
        ]:
            print(name, json.dumps(measure(command, source)), flush=True)
