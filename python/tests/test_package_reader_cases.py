"""The Python XLSX reader against the shared package cases.

``fixtures/package-reader-cases.v1.json`` holds packages the Python and Rust
readers once read differently: unknown cell types, a leading plus sign on an
index, column and style metadata, and worksheet names. The Rust half,
``rust/tests/package_reader_cases.rs``, builds the same packages from the same
file, so a change to one reader that the other does not share fails a test.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from workbook_forge.python_engine import ToolkitError
from workbook_forge.workbook import Workbook, WorkbookError
from workbook_forge.xlsx import import_xlsx

FIXTURE = json.loads(
    (Path(__file__).resolve().parents[2] / "fixtures/package-reader-cases.v1.json").read_text(encoding="utf-8")
)
CASES = FIXTURE["cases"]


def build(path: Path, case: dict) -> Path:
    fields = {name: case.get(name, default) for name, default in FIXTURE["defaults"].items()}
    with zipfile.ZipFile(path, "w") as archive:
        for name, template in FIXTURE["parts"].items():
            for field, text in fields.items():
                template = template.replace("{" + field + "}", text)
            archive.writestr(name, template.encode("utf-8"))
    return path


def test_case_ids_are_unique_and_every_case_states_its_reason():
    assert len({case["id"] for case in CASES}) == len(CASES)
    for case in CASES:
        assert case["note"].strip(), case["id"]
        assert set(case["expected"]) in ({"cells"}, {"refusal"}), case["id"]


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_python_reader_matches_the_shared_case(tmp_path, case):
    source = build(tmp_path / "case.xlsx", case)
    expected = case["expected"]
    if "refusal" in expected:
        # The reader raises WorkbookError; a worksheet name the reader passes
        # on is refused by the engine as ToolkitError. Both carry the code.
        with pytest.raises((WorkbookError, ToolkitError)) as caught:
            import_xlsx(source)
        assert caught.value.code == expected["refusal"], str(caught.value)
        return
    cells = import_xlsx(source).to_dict()["sheets"][0]["cells"]
    for address, value in expected["cells"].items():
        read = cells.get(address, {}).get("value")
        assert read == value and isinstance(read, bool) == isinstance(value, bool), (address, read)


@pytest.mark.parametrize(
    "case",
    [case for case in CASES if case["id"].startswith("cell-type-")],
    ids=lambda case: case["id"],
)
def test_workbook_get_agrees_on_cell_types(tmp_path, case):
    """``Workbook.get`` is the reader under ``import_xlsx``; it refuses the same types."""
    with Workbook.open(build(tmp_path / "case.xlsx", case)) as book:
        if "refusal" in case["expected"]:
            with pytest.raises(WorkbookError) as caught:
                book.get("Sheet1", "A1")
            assert caught.value.code == case["expected"]["refusal"]
        else:
            assert book.get("Sheet1", "A1").value == case["expected"]["cells"]["A1"]
