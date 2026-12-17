"""INT lowers into source profile 11 for independent Rust/Python runtimes."""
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
CASE = json.loads((ROOT / "fixtures/int-source-cases.v1.json").read_text())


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
def test_int_executes_translates_and_exports(tmp_path, compiler_binary, origin, destination):  # noqa: F811
    source = tmp_path / "source.xlsx"
    make_workbook(source)
    code, manifest = g.compile_workbook(source, origin, version=11)
    assert manifest["source_subset_version"] == 11
    assert manifest["semantic_profile"]["functions"][-1] == "INT"
    program = g.import_source(code, origin)
    call = program.formulas[g.sheet_prefix(CASE["sheet"]) + "B1"]
    assert call.kind == "int_value"
    assert len(call.args) == 1 and call.args[0].kind == "num"

    first = tmp_path / ("first.py" if origin == "python" else "first.rs")
    first.write_text(code)
    assert_formula_values(g.execute(first, origin, {}, tmp_path / "first-bin"))
    changed = g.execute(
        first, origin, {g.sheet_prefix(CASE["sheet"]) + "A1": 5.3}, tmp_path / "changed-bin"
    )
    assert changed[g.sheet_prefix(CASE["sheet"]) + "B7"] == 5

    translated = g.translate(code, origin, destination)
    second = tmp_path / ("second.py" if destination == "python" else "second.rs")
    second.write_text(translated)
    assert_formula_values(g.execute(second, destination, {}, tmp_path / "second-bin"))

    if origin == destination:
        output = tmp_path / "output.xlsx"
        g.emit(second, destination, manifest, {}, output, compiler_binary)
        reopened = import_xlsx(output).to_dict()["sheets"][0]["cells"]
        assert reopened["B1"]["cached_value"] == 8
        assert g.parse_expression(reopened["B1"]["formula"]).value.upper() == "INT"
        assert reopened["B2"]["cached_value"] == -9
        assert reopened["B11"]["cached_value"] == {"error": "#VALUE!"}


@pytest.mark.parametrize("language", ["python", "rust"])
def test_int_refuses_ranges_and_wrong_arity(language):
    with pytest.raises(SourceDiagnostic, match="exactly one"):
        g.from_excel(g.parse_expression("=INT(1,2)"), "Calc", version=11)
    node = g.from_excel(g.parse_expression("=INT(A1:A2)"), "Calc", version=11)
    program = g.Program(
        "Calc",
        {"'Calc'!A1": g.scalar(2.7), "'Calc'!A2": g.scalar(8.9)},
        {"'Calc'!B1": node},
        ("Calc",),
        11,
    )
    with pytest.raises(SourceDiagnostic) as error:
        g.generate(program, language)
    assert error.value.code == "unsupported_shape"


@pytest.mark.parametrize("version", [2, 3, 4, 5, 6, 7, 8, 9, 10])
def test_prior_profiles_do_not_claim_int(version):
    with pytest.raises(SourceDiagnostic, match="profile v11"):
        g.from_excel(g.parse_expression("=INT(8.9)"), "Calc", version=version)


def test_packaged_compiler_still_accepts_explicit_graph_v11_for_int(tmp_path):
    source = tmp_path / "source.xlsx"
    make_workbook(source)
    bundle = tmp_path / "bundle"
    subprocess.run(
        [
            sys.executable, "-m", "workbook_forge.source_cli", "compile", str(source), str(bundle),
            "--language", "python", "--profile", "graph-v11",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads((bundle / "manifest.json").read_text())["source_subset_version"] == 11
    assert (bundle / "program.py").read_text().startswith(g.template("python", 11))


@pytest.mark.parametrize("language", ["python", "rust"])
def test_int_floor_stays_binary64(tmp_path, language):
    """INT results must be floats so Python matches Rust beyond 2^53."""
    model = WorkbookModel(sheets=["Calc"])
    model.set_formula("Calc", "B1", "=INT(1e16)+INT(1)-INT(1e16)")
    source = tmp_path / "source.xlsx"
    export_xlsx(model, source)
    code, _manifest = g.compile_workbook(source, language, version=11)
    program = tmp_path / ("prog.py" if language == "python" else "prog.rs")
    program.write_text(code)
    values = g.execute(program, language, {}, tmp_path / "bin")
    # binary64: 1e16 + 1 - 1e16 collapses to 0; Python int floor would yield 1.
    assert values[g.sheet_prefix("Calc") + "B1"] == 0.0
