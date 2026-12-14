"""tools/insights_audit.py stays current and vocabulary-stable."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import insights_audit  # noqa: E402

APPENDIX = ROOT / "docs" / "insights-audit.generated.md"


def test_generated_appendix_is_current() -> None:
    assert APPENDIX.exists(), "missing docs/insights-audit.generated.md"
    assert APPENDIX.read_text(encoding="utf-8") == insights_audit.render_markdown(
        insights_audit.build()
    ), "docs/insights-audit.generated.md is stale: run python tools/insights_audit.py --write"


def test_check_mode_passes_on_committed_appendix() -> None:
    tool = ROOT / "tools" / "insights_audit.py"
    completed = subprocess.run(
        [sys.executable, str(tool), "--check"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr


def test_catalog_counts_match_readme_shape() -> None:
    data = insights_audit.build()
    catalog = data["catalog"]
    assert catalog["inventory_count"] == 521
    assert catalog["implemented_count"] + catalog["catalog_only_count"] == 521
    assert catalog["catalog_only_count"] == 292
    assert set(catalog["evidence_grades"]) <= {
        "profile",
        "dual_engine",
        "expected_value",
        "excel_observed",
    }
    implemented = {
        entry["name"].upper()
        for entry in json.loads(
            (ROOT / "catalog" / "formulas.json").read_text(encoding="utf-8")
        )["functions"]
    }
    for family, names in insights_audit.SKIPPED_FAMILIES.items():
        assert family in catalog["skipped_families"]
        assert catalog["skipped_families"][family] == [
            name for name in names if name.upper() not in implemented
        ]


def test_paired_modules_exist() -> None:
    for row in insights_audit.build()["paired_modules"]:
        assert row["python_lines"] is None or row["python_lines"] > 0
        assert row["rust_lines"] is None or row["rust_lines"] > 0
        assert (ROOT / row["rust"]).exists()
        if row["python_lines"] is not None:
            assert (ROOT / row["python"]).exists()
