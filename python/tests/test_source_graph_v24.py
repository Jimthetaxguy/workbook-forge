"""XLOOKUP approx/wildcard modes lower into source profile 24."""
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
CASE = json.loads((ROOT / "fixtures/xlookup-modes-source-cases.v1.json").read_text())
EXACT = json.loads((ROOT / "fixtures/xlookup-source-cases.v1.json").read_text())


def make_workbook(path, case=CASE):
    model = WorkbookModel(sheets=[case["sheet"]])
    for address, value in case["values"].items():
        model.set_value(case["sheet"], address, value)
    for address, formula in case["formulas"].items():
        if address in case.get("refused", {}):
            continue
        model.set_formula(case["sheet"], address, formula)
    export_xlsx(model, path)
    return model


def assert_formula_values(values, case=CASE):
    for address, expected in case["expected"].items():
        key = g.sheet_prefix(case["sheet"]) + address
        assert g.typed(values[key]) == g.typed(expected), (address, values[key], expected)


@pytest.mark.parametrize(
    "origin,destination",
    [("python", "python"), ("python", "rust"), ("rust", "python"), ("rust", "rust")],
)
def test_xlookup_modes_execute_translate_and_export(tmp_path, compiler_binary, origin, destination):  # noqa: F811
    source = tmp_path / "source.xlsx"
    make_workbook(source)
    code, manifest = g.compile_workbook(source, origin, version=24)
    assert manifest["source_subset_version"] == 24
    program = g.import_source(code, origin)
    next_smaller = program.formulas[g.sheet_prefix(CASE["sheet"]) + "G1"]
    assert next_smaller.kind == "xlookup"
    assert next_smaller.args[4].kind == "neg"
    wildcard = program.formulas[g.sheet_prefix(CASE["sheet"]) + "G4"]
    assert wildcard.args[4].kind == "num" and wildcard.args[4].value == 2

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
        assert reopened["G1"]["cached_value"] == 200
        assert reopened["G2"]["cached_value"] == 300
        assert reopened["G3"]["cached_value"] == "five"
        assert reopened["G4"]["cached_value"] == 1
        assert reopened["G5"]["cached_value"] == 2
        assert reopened["G6"]["cached_value"] == {"error": "#N/A"}


@pytest.mark.parametrize("language", ["python", "rust"])
def test_exact_xlookup_fixture_still_passes_under_v24(tmp_path, language):
    source = tmp_path / "exact.xlsx"
    make_workbook(source, EXACT)
    code, manifest = g.compile_workbook(source, language, version=24)
    assert manifest["source_subset_version"] == 24
    program = tmp_path / ("program.py" if language == "python" else "program.rs")
    program.write_text(code)
    assert_formula_values(g.execute(program, language, {}, tmp_path / "bin"), EXACT)


@pytest.mark.parametrize("language", ["python", "rust"])
@pytest.mark.parametrize(
    "formula,code",
    [
        ('=XLOOKUP("x",A1:A2,B1:B2,,1)', None),
        ('=XLOOKUP("x",A1:A2,B1:B2,,,2)', "unsupported_formula"),
        ('=XLOOKUP("x",A1:A2,B1:B2,,0,0)', "#VALUE!"),
    ],
)
def test_v24_accepts_approx_refuses_binary_and_invalid_search(tmp_path, language, formula, code):
    node = g.from_excel(g.parse_expression(formula), "Calc", version=24)
    program = g.Program(
        "Calc",
        {"'Calc'!A1": g.scalar("x"), "'Calc'!A2": g.scalar("y"), "'Calc'!B1": g.scalar(1), "'Calc'!B2": g.scalar(2)},
        {"'Calc'!D1": node},
        ("Calc",),
        24,
    )
    source = tmp_path / ("program.py" if language == "python" else "program.rs")
    source.write_text(g.generate(program, language))
    if code is None:
        values = g.execute(source, language, {}, tmp_path / "binary")
        assert values["'Calc'!D1"] == 1
        return
    if code == "unsupported_formula":
        with pytest.raises(SourceDiagnostic) as error:
            g.execute(source, language, {}, tmp_path / "binary")
        assert error.value.code == code
        return
    values = g.execute(source, language, {}, tmp_path / "binary")
    assert g.typed(values["'Calc'!D1"]) == g.typed({"error": code})


@pytest.mark.parametrize("language", ["python", "rust"])
@pytest.mark.parametrize("version", [6, 20, 23])
def test_prior_profiles_still_refuse_non_exact_modes(tmp_path, language, version):
    node = g.from_excel(g.parse_expression('=XLOOKUP("x",A1:A2,B1:B2,,1)'), "Calc", version=version)
    program = g.Program(
        "Calc",
        {"'Calc'!A1": g.scalar("x"), "'Calc'!A2": g.scalar("y"), "'Calc'!B1": g.scalar(1), "'Calc'!B2": g.scalar(2)},
        {"'Calc'!D1": node},
        ("Calc",),
        version,
    )
    source = tmp_path / ("program.py" if language == "python" else "program.rs")
    source.write_text(g.generate(program, language))
    with pytest.raises(SourceDiagnostic) as error:
        g.execute(source, language, {}, tmp_path / "binary")
    assert error.value.code == "unsupported_formula"


def test_packaged_compiler_still_accepts_explicit_graph_v24(tmp_path):
    source = tmp_path / "source.xlsx"
    make_workbook(source)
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
    assert (bundle / "program.py").read_text().startswith(g.template("python", 24))


@pytest.mark.parametrize("language", ["python", "rust"])
def test_approx_skips_blank_blank(tmp_path, language):
    # Codex P2: blank lookup vs blank lookup-array cell is not an approximate hit.
    node = g.from_excel(
        g.parse_expression("=XLOOKUP(C1,A1:A2,B1:B2,99,1)"), "Calc", version=24
    )
    program = g.Program(
        "Calc",
        {
            "'Calc'!A1": g.scalar(None),
            "'Calc'!A2": g.scalar(None),
            "'Calc'!B1": g.scalar(10),
            "'Calc'!B2": g.scalar(20),
            "'Calc'!C1": g.scalar(None),
        },
        {"'Calc'!D1": node},
        ("Calc",),
        24,
    )
    source = tmp_path / ("program.py" if language == "python" else "program.rs")
    source.write_text(g.generate(program, language))
    values = g.execute(source, language, {}, tmp_path / "bin")
    assert values["'Calc'!D1"] == 99


@pytest.mark.parametrize("language", ["python", "rust"])
def test_wildcard_budget_shared_across_calls_in_one_formula(tmp_path, language):
    # Codex P2: two heavy wildcard XLOOKUPs in one formula share the 5e6 budget.
    pattern = "z" + ("?" * 98) + "*"
    formula = (
        f'=XLOOKUP("{pattern}",A1:A30,B1:B30,1,2)'
        f'+XLOOKUP("{pattern}",A1:A30,B1:B30,1,2)'
    )
    node = g.from_excel(g.parse_expression(formula), "Calc", version=24)
    defaults = {}
    for index in range(1, 31):
        defaults[f"'Calc'!A{index}"] = g.scalar("a" * 1000)
        defaults[f"'Calc'!B{index}"] = g.scalar(1)
    program = g.Program("Calc", defaults, {"'Calc'!D1": node}, ("Calc",), 24)
    source = tmp_path / ("program.py" if language == "python" else "program.rs")
    source.write_text(g.generate(program, language))
    values = g.execute(source, language, {}, tmp_path / "bin")
    assert g.typed(values["'Calc'!D1"]) == g.typed({"error": "#VALUE!"})
