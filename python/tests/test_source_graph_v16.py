"""TRUNC lowers into source profile 16 for independent Rust/Python runtimes."""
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
CASE = json.loads((ROOT / "fixtures/trunc-source-cases.v1.json").read_text())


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
def test_trunc_executes_translates_and_exports(tmp_path, compiler_binary, origin, destination):  # noqa: F811
    source = tmp_path / "source.xlsx"
    make_workbook(source)
    code, manifest = g.compile_workbook(source, origin, version=16)
    assert manifest["source_subset_version"] == 16
    assert manifest["semantic_profile"]["functions"][-1] == "TRUNC"
    program = g.import_source(code, origin)
    call = program.formulas[g.sheet_prefix(CASE["sheet"]) + "B1"]
    assert call.kind == "trunc_value"
    assert len(call.args) == 2 and call.args[0].kind == "num" and call.args[1].kind == "missing"
    digits = program.formulas[g.sheet_prefix(CASE["sheet"]) + "B7"]
    assert digits.kind == "trunc_value" and digits.args[1].kind == "num"

    first = tmp_path / ("first.py" if origin == "python" else "first.rs")
    first.write_text(code)
    assert_formula_values(g.execute(first, origin, {}, tmp_path / "first-bin"))
    changed = g.execute(
        first, origin, {g.sheet_prefix(CASE["sheet"]) + "A1": 5.3}, tmp_path / "changed-bin"
    )
    assert changed[g.sheet_prefix(CASE["sheet"]) + "B11"] == 5

    translated = g.translate(code, origin, destination)
    second = tmp_path / ("second.py" if destination == "python" else "second.rs")
    second.write_text(translated)
    assert_formula_values(g.execute(second, destination, {}, tmp_path / "second-bin"))

    if origin == destination:
        output = tmp_path / "output.xlsx"
        g.emit(second, destination, manifest, {}, output, compiler_binary)
        reopened = import_xlsx(output).to_dict()["sheets"][0]["cells"]
        assert reopened["B1"]["cached_value"] == 8
        assert g.parse_expression(reopened["B1"]["formula"]).value.upper() == "TRUNC"
        assert reopened["B2"]["cached_value"] == -8
        assert reopened["B7"]["cached_value"] == 8
        assert reopened["B8"]["cached_value"] == 19.99
        assert reopened["B9"]["cached_value"] == 0.29
        assert reopened["B10"]["cached_value"] == 10
        assert reopened["B15"]["cached_value"] == {"error": "#VALUE!"}


@pytest.mark.parametrize("language", ["python", "rust"])
def test_trunc_refuses_ranges_and_wrong_arity(language):
    with pytest.raises(SourceDiagnostic, match="one or two"):
        g.from_excel(g.parse_expression("=TRUNC(1,2,3)"), "Calc", version=16)
    node = g.from_excel(g.parse_expression("=TRUNC(A1:A2)"), "Calc", version=16)
    program = g.Program(
        "Calc",
        {"'Calc'!A1": g.scalar(2.9), "'Calc'!A2": g.scalar(8.9)},
        {"'Calc'!B1": node},
        ("Calc",),
        16,
    )
    with pytest.raises(SourceDiagnostic) as error:
        g.generate(program, language)
    assert error.value.code == "unsupported_shape"


@pytest.mark.parametrize("version", [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15])
def test_prior_profiles_do_not_claim_trunc(version):
    with pytest.raises(SourceDiagnostic, match="profile v16"):
        g.from_excel(g.parse_expression("=TRUNC(8.9)"), "Calc", version=version)


def test_packaged_compiler_still_accepts_explicit_graph_v16_for_trunc(tmp_path):
    source = tmp_path / "source.xlsx"
    make_workbook(source)
    bundle = tmp_path / "bundle"
    subprocess.run(
        [
            sys.executable, "-m", "workbook_forge.source_cli", "compile", str(source), str(bundle),
            "--language", "python", "--profile", "graph-v16",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads((bundle / "manifest.json").read_text())["source_subset_version"] == 16
    assert (bundle / "program.py").read_text().startswith(g.template("python", 16))


@pytest.mark.parametrize("language", ["python", "rust"])
def test_trunc_stays_binary64(tmp_path, language):
    """TRUNC results must be floats so Python matches Rust beyond 2^53."""
    model = WorkbookModel(sheets=["Calc"])
    model.set_formula("Calc", "B1", "=TRUNC(1e16)+TRUNC(1)-TRUNC(1e16)")
    source = tmp_path / "source.xlsx"
    export_xlsx(model, source)
    code, _manifest = g.compile_workbook(source, language, version=16)
    program = tmp_path / ("prog.py" if language == "python" else "prog.rs")
    program.write_text(code)
    values = g.execute(program, language, {}, tmp_path / "bin")
    # binary64: 1e16 + 1 - 1e16 collapses to 0; Python int trunc would yield 1.
    assert values[g.sheet_prefix("Calc") + "B1"] == 0.0


@pytest.mark.parametrize("language", ["python", "rust"])
def test_trunc_boundary_and_scale_overflow(tmp_path, language):
    """Nonzero precision uses the Forge boundary rule; scale overflow stays typed."""
    model = WorkbookModel(sheets=["Calc"])
    model.set_formula("Calc", "B1", "=TRUNC(19.99,2)")
    model.set_formula("Calc", "B2", "=TRUNC(0.29,2)")
    model.set_formula("Calc", "B3", "=TRUNC(10,308)")
    model.set_formula("Calc", "B4", "=IFERROR(TRUNC(1E308,1),42)")
    source = tmp_path / "source.xlsx"
    export_xlsx(model, source)
    code, _manifest = g.compile_workbook(source, language, version=16)
    program = tmp_path / ("prog.py" if language == "python" else "prog.rs")
    program.write_text(code)
    values = g.execute(program, language, {}, tmp_path / "bin")
    prefix = g.sheet_prefix("Calc")
    assert values[prefix + "B1"] == 19.99
    assert values[prefix + "B2"] == 0.29
    assert values[prefix + "B3"] == 10.0
    assert values[prefix + "B4"] == 1e308
