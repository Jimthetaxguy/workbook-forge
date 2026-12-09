"""The example scripts explain their arguments and refuse an existing output
with a usage message instead of a traceback, before writing anything."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "python")}
WRITERS = {
    "operating_scenario.py": "scenario.xlsx",
    "agent_scenario.py": "agent-run",
    "ts_client_fixture.py": "fixture",
}


def _run(script: str, *arguments: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "examples" / script), *arguments],
        cwd=cwd, env=ENV, capture_output=True, text=True, timeout=120,
    )


@pytest.mark.parametrize("script", sorted(WRITERS))
def test_help_describes_the_output_argument(tmp_path, script):
    finished = _run(script, "--help", cwd=tmp_path)
    assert finished.returncode == 0, finished.stderr
    assert "new" in finished.stdout.split("positional arguments:", 1)[1]


@pytest.mark.parametrize("script", sorted(WRITERS))
def test_an_existing_output_is_a_usage_error(tmp_path, script):
    taken = tmp_path / WRITERS[script]
    if taken.suffix:
        taken.write_bytes(b"keep")
    else:
        taken.mkdir()
    finished = _run(script, taken.name, cwd=tmp_path)
    assert finished.returncode == 2
    assert "Traceback" not in finished.stderr
    assert f"{taken.name} already exists" in finished.stderr
    assert str(tmp_path) not in finished.stderr
    if taken.suffix:
        assert taken.read_bytes() == b"keep"
    else:
        assert list(taken.iterdir()) == []


def test_operating_scenario_refuses_a_taken_variant_before_writing(tmp_path):
    (tmp_path / "scenario-preserved.xlsx").write_bytes(b"keep")
    finished = _run("operating_scenario.py", "scenario.xlsx", "--with-unsupported", cwd=tmp_path)
    assert finished.returncode == 2
    assert "scenario-preserved.xlsx already exists" in finished.stderr
    assert not (tmp_path / "scenario.xlsx").exists()


def test_operating_scenario_needs_an_xlsx_name(tmp_path):
    finished = _run("operating_scenario.py", "scenario.json", cwd=tmp_path)
    assert finished.returncode == 2
    assert "OUTPUT must end in .xlsx" in finished.stderr


@pytest.mark.parametrize("script", sorted(WRITERS))
def test_a_new_output_still_runs(tmp_path, script):
    finished = _run(script, WRITERS[script], cwd=tmp_path)
    assert finished.returncode == 0, finished.stderr
    assert (tmp_path / WRITERS[script]).exists()
