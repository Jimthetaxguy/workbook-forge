"""What a person at a terminal sees from ``workbook-forge``: help, version, and
failures that say which argument was wrong without naming a machine path."""
import argparse
import io
import json
from importlib.metadata import version

import pytest

from workbook_forge import cli
from workbook_forge.toolkit import operating_scenario
from workbook_forge.xlsx import export_xlsx

TOKEN = "private-home-4b81d2"


@pytest.fixture
def private_dir(tmp_path):
    folder = tmp_path / TOKEN
    folder.mkdir()
    return folder


@pytest.fixture
def scenario(private_dir):
    return export_xlsx(operating_scenario(), private_dir / "scenario.xlsx")


def _failure(capsys, *argv):
    assert cli.main([str(item) for item in argv]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert TOKEN not in captured.err
    return json.loads(captured.err)


def test_no_command_prints_the_full_help_with_examples(capsys):
    assert cli.main([]) == 2
    help_text = capsys.readouterr().err
    assert help_text.startswith("usage: workbook-forge ")
    assert "examples:" in help_text
    assert "workbook-forge intake scenario.xlsx --summary" in help_text


def test_version_names_the_installed_distribution(capsys):
    with pytest.raises(SystemExit) as finished:
        cli.main(["--version"])
    assert finished.value.code == 0
    assert capsys.readouterr().out.strip() == f"workbook-forge {version('workbook_forge')}"


def test_every_command_and_argument_has_help():
    parser = cli.build_parser()
    commands = next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))
    described = {choice.dest for choice in commands._choices_actions if choice.help}
    assert described == set(commands.choices)
    for name, command in commands.choices.items():
        for action in command._actions:
            assert action.help, (name, action.dest)


def test_extract_help_lists_the_pattern_ids(capsys):
    with pytest.raises(SystemExit):
        cli.main(["extract", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "IDs: cell, formula, defined_name" in text


def test_a_missing_source_is_named_as_the_source(capsys, private_dir):
    for command in ("intake", "calculate", "run"):
        payload = _failure(capsys, command, private_dir / "absent.json")
        assert payload == {"error": "cannot read source: No such file or directory"}, command


def test_a_missing_bindings_file_is_named_as_the_bindings_file(capsys, scenario, private_dir):
    for command in ("calculate", "run"):
        payload = _failure(capsys, command, scenario, "--bindings", private_dir / "absent.json")
        assert payload == {"error": "cannot read --bindings file: No such file or directory"}, command


def test_malformed_json_names_the_argument_it_came_from(capsys, scenario, private_dir):
    bindings = private_dir / "bindings.json"
    bindings.write_text('{"inputs":', encoding="utf-8")
    payload = _failure(capsys, "calculate", scenario, "--bindings", bindings)
    assert payload["error"].startswith("--bindings file is not valid JSON: ")
    assert "line 1 column 11" in payload["error"]
    payload = _failure(capsys, "scenario", "--inputs", "{unit_price: 25}")
    assert payload["error"].startswith("--inputs is not valid JSON: ")
    payload = _failure(capsys, "scenario", "--inputs", "[25]")
    assert payload == {"error": "--inputs must be a JSON object"}


def test_an_existing_output_is_named_by_its_option(capsys, scenario, private_dir):
    taken = private_dir / "taken.xlsx"
    taken.write_text("keep", encoding="utf-8")
    for command in (["calculate", scenario], ["scenario"]):
        for option in ("--xlsx", "--model"):
            payload = _failure(capsys, *command, option, taken)
            assert payload == {"error": f"cannot write {option} file: output path already exists"}
    assert taken.read_text(encoding="utf-8") == "keep"


def test_an_unknown_pattern_lists_the_known_ones(capsys, scenario):
    payload = _failure(capsys, "extract", scenario, "--pattern", "formulas", "--pattern", "cell")
    assert payload["error"].startswith("unknown pattern ID 'formulas' (did you mean formula?); known IDs: cell, formula, ")


def test_existing_codes_are_kept(capsys, private_dir):
    damaged = private_dir / "damaged.xlsx"
    damaged.write_bytes(b"not a zip")
    payload = _failure(capsys, "intake", damaged)
    assert payload["code"] == "package_damaged"


class _Terminal(io.StringIO):
    def __init__(self, data: bytes):
        super().__init__()
        self.buffer = io.BytesIO(data)

    def isatty(self):
        return True


def test_agent_at_a_terminal_says_what_it_is_waiting_for(capsys, monkeypatch, private_dir):
    monkeypatch.setattr("sys.stdin", _Terminal(b'{"id":"1","operation":"discover","arguments":{}}\n'))
    assert cli.main(["agent", "--scenario", "--output-dir", str(private_dir / "exports")]) == 0
    captured = capsys.readouterr()
    assert "reading one JSON request per line" in captured.err
    assert json.loads(captured.out)["ok"] is True


def test_agent_on_a_pipe_writes_nothing_to_stderr(capsys, monkeypatch, private_dir):
    class Pipe(_Terminal):
        def isatty(self):
            return False

    monkeypatch.setattr("sys.stdin", Pipe(b""))
    assert cli.main(["agent", "--scenario", "--output-dir", str(private_dir / "exports")]) == 0
    assert capsys.readouterr().err == ""
