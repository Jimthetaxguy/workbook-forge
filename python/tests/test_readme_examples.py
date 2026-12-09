"""The README's Python examples and ``workbook-forge`` command lines run as written.

Each example runs in a new empty directory. A block that does not start with an
import continues the block before it. An example that reads ``scenario.xlsx``
without writing it gets one first, as the README tells the reader to make with
``workbook-forge scenario --xlsx scenario.xlsx``.
"""
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "python")}


def _blocks(language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```", README, re.S | re.M)


def _python_examples() -> list[str]:
    examples: list[str] = []
    for block in _blocks("python"):
        first = block.lstrip().splitlines()[0]
        if examples and not first.startswith(("from ", "import ")):
            examples[-1] += block
        else:
            examples.append(block)
    return examples


def _command_lines() -> list[str]:
    return [line for block in _blocks("sh") for line in block.splitlines() if line.startswith("workbook-forge ")]


def _bindings_example() -> str:
    after = README.split("Save this as `bindings.json`", 1)[1]
    return re.search(r"^```json\n(.*?)^```", after, re.S | re.M).group(1)


def _agent_requests() -> bytes:
    block = next(block for block in _blocks("json") if '"operation":"discover"' in block)
    return block.encode("utf-8")


def _scenario(directory: Path) -> None:
    subprocess.run(
        [sys.executable, "-m", "workbook_forge.cli", "scenario", "--xlsx", "scenario.xlsx"],
        cwd=directory, env=ENV, check=True, capture_output=True,
    )


def test_the_readme_has_examples_to_run():
    assert len(_python_examples()) >= 8
    assert len(_command_lines()) >= 8


@pytest.mark.parametrize("code", _python_examples(), ids=lambda code: code.splitlines()[0][:50])
def test_python_example_runs(tmp_path, code):
    if '"scenario.xlsx"' in code and "export_xlsx(" not in code:
        _scenario(tmp_path)
    finished = subprocess.run(
        [sys.executable, "-c", code], cwd=tmp_path, env=ENV, capture_output=True, text=True, timeout=120,
    )
    assert finished.returncode == 0, finished.stderr


@pytest.mark.parametrize("line", _command_lines())
def test_command_line_runs(tmp_path, line):
    arguments = shlex.split(line)[1:]
    (tmp_path / "fixtures").symlink_to(ROOT / "fixtures")
    if "scenario.xlsx" in arguments and "--xlsx" not in arguments:
        _scenario(tmp_path)
    if "bindings.json" in arguments:
        (tmp_path / "bindings.json").write_text(_bindings_example(), encoding="utf-8")
    finished = subprocess.run(
        [sys.executable, "-m", "workbook_forge.cli", *arguments],
        cwd=tmp_path, env=ENV, capture_output=True, timeout=120,
        input=_agent_requests() if arguments[0] == "agent" else b"",
    )
    assert finished.returncode == 0, finished.stderr.decode()
    if arguments[0] == "agent":
        replies = [json.loads(line) for line in finished.stdout.decode().splitlines()]
        assert replies and all(reply["ok"] for reply in replies), replies
