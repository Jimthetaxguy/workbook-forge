"""ISNA lowers into source profile 25 for independent Rust/Python runtimes."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from workbook_forge import source_graph as g
from workbook_forge.source_contract import SourceDiagnostic
from workbook_forge.toolkit import WorkbookModel
from workbook_forge.xlsx import export_xlsx, import_xlsx
from test_compiler_benchmark import compiler_binary  # noqa: F401,F811

ROOT = Path(__file__).resolve().parents[2]
CASE = json.loads((ROOT / "fixtures/isna-source-cases.v1.json").read_text())


def make_workbook(path):
    model = WorkbookModel(sheets=[CASE["sheet"]])
    for address, value in CASE["values"].items():
        model.set_value(CASE["sheet"], address, value)
    for address, formula in CASE["formulas"].items():
        model.set_formula(CASE["sheet"], address, formula)
    export_xlsx(model, path)
    return model


def assert_formula_values(values):
    for address, expected in CASE["expected"].items():
        key = g.sheet_prefix(CASE["sheet"]) + address
        assert g.typed(values[key]) == g.typed(expected), (address, values[key], expected)


@pytest.mark.parametrize(
    "origin,destination",
    [("python", "python"), ("python", "rust"), ("rust", "python"), ("rust", "rust")],
)
def test_isna_executes_translates_and_exports(tmp_path, compiler_binary, origin, destination):  # noqa: F811
    source = tmp_path / "source.xlsx"
    make_workbook(source)
    code, manifest = g.compile_workbook(source, origin, version=25)
    assert manifest["source_subset_version"] == 25
    assert manifest["semantic_profile"]["functions"][-1] == "ISNA"
    program = g.import_source(code, origin)
    na_cell = program.formulas[g.sheet_prefix(CASE["sheet"]) + "B1"]
    assert na_cell.kind == "isna_value"
    assert na_cell.args[0].kind == "reference"
    ref_error = program.formulas[g.sheet_prefix(CASE["sheet"]) + "B2"]
    assert ref_error.kind == "isna_value"
    literal_na = program.formulas[g.sheet_prefix(CASE["sheet"]) + "B3"]
    assert literal_na.kind == "isna_value"
    assert literal_na.args[0].kind == "error" and literal_na.args[0].value == "#N/A"

    first = tmp_path / ("first.py" if origin == "python" else "first.rs")
    first.write_text(code)
    assert_formula_values(g.execute(first, origin, {}, tmp_path / "first-bin"))

    translated = g.translate(code, origin, destination)
    second = tmp_path / ("second.py" if destination == "python" else "second.rs")
    second.write_text(translated)
    assert_formula_values(g.execute(second, destination, {}, tmp_path / "second-bin"))

    if origin == destination:
        output = tmp_path / "output.xlsx"
        g.emit(second, destination, manifest, {}, output, compiler_binary)
        reopened = import_xlsx(output).to_dict()["sheets"][0]["cells"]
        assert reopened["B1"]["cached_value"] is True
        assert g.parse_expression(reopened["B1"]["formula"]).value.upper() == "ISNA"
        assert reopened["B2"]["cached_value"] is False
        assert reopened["B4"]["cached_value"] is False


@pytest.mark.parametrize("language", ["python", "rust"])
def test_isna_refuses_ranges_and_wrong_arity(language):
    with pytest.raises(SourceDiagnostic, match="exactly one"):
        g.from_excel(g.parse_expression("=ISNA(1,2)"), "Calc", version=25)
    node = g.from_excel(g.parse_expression("=ISNA(A1:A2)"), "Calc", version=25)
    program = g.Program(
        "Calc",
        {"'Calc'!A1": g.scalar(1), "'Calc'!A2": g.scalar(2)},
        {"'Calc'!B1": node},
        ("Calc",),
        25,
    )
    with pytest.raises(SourceDiagnostic) as error:
        g.generate(program, language)
    assert error.value.code == "unsupported_shape"


@pytest.mark.parametrize("version", [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24])
def test_prior_profiles_do_not_claim_isna(version):
    with pytest.raises(SourceDiagnostic, match="profile v25"):
        g.from_excel(g.parse_expression("=ISNA(#N/A)"), "Calc", version=version)


def test_packaged_compiler_still_accepts_explicit_graph_v24_for_xlookup_modes(tmp_path):
    modes = json.loads((ROOT / "fixtures/xlookup-modes-source-cases.v1.json").read_text())
    model = WorkbookModel(sheets=[modes["sheet"]])
    for address, value in modes["values"].items():
        model.set_value(modes["sheet"], address, value)
    for address, formula in modes["formulas"].items():
        if address in modes.get("refused", {}):
            continue
        model.set_formula(modes["sheet"], address, formula)
    source = tmp_path / "source.xlsx"
    export_xlsx(model, source)
    bundle = tmp_path / "bundle"
    subprocess.run(
        [
            sys.executable, "-m", "workbook_forge.source_cli", "compile", str(source), str(bundle),
            "--language", "python", "--profile", "graph-v24",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads((bundle / "manifest.json").read_text())["source_subset_version"] == 24


def test_packaged_compiler_still_accepts_explicit_graph_v25(tmp_path):
    source = tmp_path / "source.xlsx"
    make_workbook(source)
    bundle = tmp_path / "bundle"
    subprocess.run(
        [
            sys.executable, "-m", "workbook_forge.source_cli", "compile", str(source), str(bundle),
            "--language", "python", "--profile", "graph-v25",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads((bundle / "manifest.json").read_text())["source_subset_version"] == 25
    assert (bundle / "program.py").read_text().startswith(g.template("python", 25))