"""PI lowers into source profile 17 for independent Rust/Python runtimes."""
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
CASE = json.loads((ROOT / "fixtures/pi-source-cases.v1.json").read_text())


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
def test_pi_executes_translates_and_exports(tmp_path, compiler_binary, origin, destination):  # noqa: F811
    source = tmp_path / "source.xlsx"
    make_workbook(source)
    code, manifest = g.compile_workbook(source, origin, version=17)
    assert manifest["source_subset_version"] == 17
    assert manifest["semantic_profile"]["functions"][-1] == "PI"
    program = g.import_source(code, origin)
    call = program.formulas[g.sheet_prefix(CASE["sheet"]) + "B1"]
    assert call.kind == "pi_value"
    assert call.args == ()
    nested = program.formulas[g.sheet_prefix(CASE["sheet"]) + "B2"]
    assert nested.kind == "degrees_value"
    assert nested.args[0].kind == "pi_value"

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
        assert reopened["B1"]["cached_value"] == 3.141592653589793
        assert g.parse_expression(reopened["B1"]["formula"]).value.upper() == "PI"
        assert reopened["B2"]["cached_value"] == 180
        assert g.parse_expression(reopened["B2"]["formula"]).value.upper() == "DEGREES"


@pytest.mark.parametrize("language", ["python", "rust"])
def test_pi_refuses_wrong_arity(language):
    with pytest.raises(SourceDiagnostic, match="no arguments"):
        g.from_excel(g.parse_expression("=PI(0)"), "Calc", version=17)
    with pytest.raises(SourceDiagnostic, match="no arguments"):
        g.from_excel(g.parse_expression("=PI(1)"), "Calc", version=17)
    with pytest.raises(SourceDiagnostic, match="no arguments"):
        g.from_excel(g.parse_expression("=PI(A1:A2)"), "Calc", version=17)


@pytest.mark.parametrize("version", [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16])
def test_prior_profiles_do_not_claim_pi(version):
    with pytest.raises(SourceDiagnostic, match="profile v17"):
        g.from_excel(g.parse_expression("=PI()"), "Calc", version=version)


def test_packaged_compiler_still_accepts_explicit_graph_v17_for_pi(tmp_path):
    source = tmp_path / "source.xlsx"
    make_workbook(source)
    bundle = tmp_path / "bundle"
    subprocess.run(
        [
            sys.executable, "-m", "workbook_forge.source_cli", "compile", str(source), str(bundle),
            "--language", "python", "--profile", "graph-v17",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads((bundle / "manifest.json").read_text())["source_subset_version"] == 17
    assert (bundle / "program.py").read_text().startswith(g.template("python", 17))
