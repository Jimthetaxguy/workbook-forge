"""Intake reads the workbook file once, so its model and its not-carried list
describe the same bytes even when the file is replaced between the two reads.

The workbooks are written here as XML, so every expected value below is one
this file put into the workbook, not one the reader produced.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from test_intake import INPUTS, _write
from workbook_forge import intake
from workbook_forge.intake import intake_workbook_model

HIDDEN = [{"where": "workbook", "what": "sheet state hidden", "count": 1, "sheet": "Inputs"}]


def _pair(tmp_path: Path) -> tuple[Path, Path, Path]:
    visible = _write(tmp_path / "visible.xlsx", {"Inputs": INPUTS})
    hidden = _write(tmp_path / "hidden.xlsx", {"Inputs": INPUTS}, states={"Inputs": "hidden"})
    target = tmp_path / "target.xlsx"
    shutil.copy(visible, target)
    return visible, hidden, target


def test_each_workbook_alone_reports_its_own_sheet_state(tmp_path):
    visible, hidden, _ = _pair(tmp_path)
    assert intake_workbook_model(visible).metadata["intake"]["not_carried"] == []
    assert intake_workbook_model(hidden).metadata["intake"]["not_carried"] == HIDDEN


def test_replacing_the_file_between_the_two_reads_does_not_mix_workbooks(tmp_path, monkeypatch):
    _, hidden, target = _pair(tmp_path)
    original = intake.import_canonical

    def replace_after_model_read(path):
        workbook = original(path)
        shutil.copy(hidden, target)
        return workbook

    monkeypatch.setattr(intake, "import_canonical", replace_after_model_read)
    model = intake_workbook_model(target)
    # The model came from the visible workbook, so the list must too.
    assert model.metadata["intake"]["not_carried"] == []


def test_replacing_the_file_the_other_way_keeps_the_hidden_state(tmp_path, monkeypatch):
    visible, hidden, target = _pair(tmp_path)
    shutil.copy(hidden, target)
    original = intake.import_canonical

    def replace_after_model_read(path):
        workbook = original(path)
        shutil.copy(visible, target)
        return workbook

    monkeypatch.setattr(intake, "import_canonical", replace_after_model_read)
    model = intake_workbook_model(target)
    assert model.metadata["intake"]["not_carried"] == HIDDEN


def test_source_path_still_names_the_caller_file(tmp_path):
    visible, _, _ = _pair(tmp_path)
    assert intake_workbook_model(visible).source_path == str(visible.resolve())


def test_the_snapshot_directory_is_removed(tmp_path, monkeypatch):
    visible, _, _ = _pair(tmp_path)
    seen: list[Path] = []
    original = intake.import_canonical

    def record(path):
        seen.append(Path(path))
        return original(path)

    monkeypatch.setattr(intake, "import_canonical", record)
    intake_workbook_model(visible)
    assert len(seen) == 1
    assert not seen[0].exists()
    assert not seen[0].parent.exists()


def test_a_damaged_package_is_still_reported_as_damaged(tmp_path):
    damaged = tmp_path / "damaged.xlsx"
    damaged.write_bytes(b"not a zip package")
    from workbook_forge.workbook import WorkbookError

    with pytest.raises(WorkbookError) as caught:
        intake_workbook_model(damaged)
    assert str(caught.value) == "cannot open workbook: ZIP end record is missing"
