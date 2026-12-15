#!/usr/bin/env python3
"""Regenerate measured sections that feed docs/insights.md.

Usage:
  python tools/insights_audit.py           # markdown on stdout
  python tools/insights_audit.py --json    # machine-readable summary
  python tools/insights_audit.py --check   # exit 1 if committed appendix drifts

This tool is read-only over the catalog, fixtures, Python package and Rust
sources. It does not run either formula engine and does not invent expected
Excel results. Pair sizes, catalog-only inventory, missing semantic specs,
evidence-grade counts and public-module doc mentions are reproducible here;
parity probes and Excel-observation gaps stay in docs/insights.md because they
need a dual-engine or Desktop observation.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORMULAS = ROOT / "catalog" / "formulas.json"
INVENTORY = ROOT / "catalog" / "function_inventory.json"
FIXTURES = ROOT / "fixtures" / "formula-cases.jsonl"
APPENDIX = ROOT / "docs" / "insights-audit.generated.md"

# Families deliberately left catalog-only after the statistical/ERF batch.
SKIPPED_FAMILIES: dict[str, tuple[str, ...]] = {
    "BESSEL*": ("BESSELI", "BESSELJ", "BESSELK", "BESSELY"),
    "ARRAYTOTEXT": ("ARRAYTOTEXT",),
    "CHISQ.TEST/T.TEST/F.TEST": ("CHISQ.TEST", "CHITEST", "T.TEST", "TTEST", "F.TEST", "FTEST"),
    "BINOM.DIST.RANGE": ("BINOM.DIST.RANGE",),
}

# Independent twins that should stay in step; line counts detect silent drift.
PAIRED_MODULES: tuple[tuple[str, str], ...] = (
    ("python/workbook_forge/__init__.py", "rust/src/lib.rs"),
    (
        "python/workbook_forge/worksheet_functions.py",
        "rust/src/worksheet_functions.rs",
    ),
    ("python/workbook_forge/model.py", "rust/src/model.rs"),
    ("python/workbook_forge/xlsx.py", "rust/src/xlsx/mod.rs"),
    ("python/workbook_forge/session.py", "rust/src/session.rs"),
    ("python/workbook_forge/agent.py", "rust/src/agent.rs"),
    ("python/workbook_forge/convert.py", "rust/src/convert.rs"),
    ("python/workbook_forge/primitives.py", "rust/src/primitives.rs"),
    ("python/workbook_forge/evidence.py", "rust/src/evidence.rs"),
    ("python/workbook_forge/python_engine.py", "rust/src/toolkit.rs"),
    ("python/workbook_forge/canonical_xlsx.py", "rust/src/xlsx/mod.rs"),
)

# pathlib globs have no brace expansion, so each area lists its patterns.
LARGE_PATH_GLOBS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("python", ("python/workbook_forge/*.py",)),
    ("rust", ("rust/src/*.rs", "rust/src/xlsx/*.rs")),
    ("web", ("web/**/*.ts", "web/**/*.tsx", "web/**/*.js", "web/**/*.md")),
    ("tools", ("tools/**/*.py", "tools/**/*.sh")),
)

# Installed or built output is not source; skip it so the counts do not depend
# on whether npm, cargo or Python has run in this checkout.
_NOT_SOURCE_DIRS = frozenset(
    {"node_modules", "dist", "build", "target", "pkg", "__pycache__", "test-results", "playwright-report"}
)


def _line_count(path: Path) -> int:
    return sum(1 for _ in path.open(encoding="utf-8", errors="replace"))


def _expand_glob(patterns: tuple[str, ...]) -> list[Path]:
    found: set[Path] = set()
    for pattern in patterns:
        for path in ROOT.glob(pattern):
            parts = path.relative_to(ROOT).parts[:-1]
            if any(part in _NOT_SOURCE_DIRS or part.startswith(".") for part in parts):
                continue
            if path.is_file():
                found.add(path)
    return sorted(found)


def module_sizes(limit: int = 25) -> dict[str, list[dict[str, object]]]:
    out: dict[str, list[dict[str, object]]] = {}
    for label, patterns in LARGE_PATH_GLOBS:
        rows = []
        for path in _expand_glob(patterns):
            rows.append(
                {
                    "path": path.relative_to(ROOT).as_posix(),
                    "lines": _line_count(path),
                }
            )
        rows.sort(key=lambda row: (-int(row["lines"]), str(row["path"])))
        out[label] = rows[:limit]
    return out


def paired_module_sizes() -> list[dict[str, object]]:
    rows = []
    for left, right in PAIRED_MODULES:
        lp, rp = ROOT / left, ROOT / right
        left_lines = _line_count(lp) if lp.exists() else None
        right_lines = _line_count(rp) if rp.exists() else None
        ratio = None
        if left_lines and right_lines:
            ratio = round(left_lines / right_lines, 3)
        rows.append(
            {
                "python": left,
                "rust": right,
                "python_lines": left_lines,
                "rust_lines": right_lines,
                "python_over_rust": ratio,
            }
        )
    return rows


def _implemented_names(formulas: dict) -> set[str]:
    names: set[str] = set()
    for entry in formulas["functions"]:
        names.add(entry["name"].upper())
        for alias in entry.get("aliases", []):
            names.add(str(alias).upper())
    return names


def catalog_coverage() -> dict[str, object]:
    formulas = json.loads(FORMULAS.read_text(encoding="utf-8"))
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    implemented = _implemented_names(formulas)
    catalog_only = [
        entry
        for entry in inventory["functions"]
        if entry["name"].upper() not in implemented
    ]
    by_category = Counter(entry["category"] for entry in catalog_only)
    skipped = {
        family: [name for name in names if name.upper() not in implemented]
        for family, names in SKIPPED_FAMILIES.items()
    }
    grades = Counter(entry.get("evidence_grade") for entry in formulas["functions"])
    profile_classes = Counter(
        entry.get("profile_class") for entry in formulas["functions"]
    )
    semantic_keys = {key.upper() for key in formulas.get("semantic_specs", {})}
    missing_specs = sorted(
        entry["name"]
        for entry in formulas["functions"]
        if entry["name"].upper() not in semantic_keys
    )
    return {
        "inventory_count": inventory["function_count"],
        "implemented_count": len(formulas["functions"]),
        "catalog_only_count": len(catalog_only),
        "catalog_only_by_category": dict(by_category.most_common()),
        "skipped_families": skipped,
        "evidence_grades": dict(grades),
        "profile_classes": dict(profile_classes),
        "semantic_spec_count": len(formulas.get("semantic_specs", {})),
        "implemented_without_semantic_spec": missing_specs,
        "catalog_only_names_by_category": {
            category: sorted(
                entry["name"]
                for entry in catalog_only
                if entry["category"] == category
            )
            for category, _ in by_category.most_common()
        },
    }


def fixture_mentions() -> dict[str, object]:
    formulas = json.loads(FORMULAS.read_text(encoding="utf-8"))
    implemented = {entry["name"].upper() for entry in formulas["functions"]}
    counts: dict[str, int] = defaultdict(int)
    case_count = 0
    pattern = re.compile(r"([A-Z][A-Z0-9.]*)\(")
    with FIXTURES.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            case_count += 1
            formula = json.loads(line).get("formula", "")
            for match in pattern.finditer(formula.upper()):
                name = match.group(1)
                if name in implemented:
                    counts[name] += 1
    sparse = sorted(
        (counts[name], name) for name in implemented if counts[name] < 5
    )
    return {
        "fixture_case_count": case_count,
        "sparse_fixture_mentions": [
            {"name": name, "mentions": count} for count, name in sparse
        ],
    }


def public_module_doc_mentions() -> dict[str, object]:
    package = ROOT / "python" / "workbook_forge"
    modules = sorted(
        path.stem
        for path in package.glob("*.py")
        if path.stem != "__init__"
    )
    docs_blob = (ROOT / "README.md").read_text(encoding="utf-8")
    for path in (ROOT / "docs").rglob("*.md"):
        if "history" in path.parts:
            continue
        # Generated measurements and this audit's own appendix must not count
        # as human documentation for the modules they list.
        if path.name.endswith(".generated.md") or path.name == "insights.md":
            continue
        docs_blob += "\n" + path.read_text(encoding="utf-8")
    unmentioned = [
        name
        for name in modules
        if not re.search(rf"\b{re.escape(name)}\b", docs_blob)
        and f"workbook_forge.{name}" not in docs_blob
    ]
    init_text = (package / "__init__.py").read_text(encoding="utf-8")
    all_match = re.search(r"__all__\s*=\s*\[(.*?)\]", init_text, re.S)
    public_names: list[str] = []
    if all_match:
        public_names = re.findall(r"[\"']([A-Za-z_][A-Za-z0-9_]*)[\"']", all_match.group(1))
    undocumented_exports = [
        name for name in public_names if name not in docs_blob and f"`{name}`" not in docs_blob
    ]
    return {
        "python_modules": modules,
        "modules_unmentioned_in_docs": unmentioned,
        "package_all": public_names,
        "all_exports_unmentioned_in_docs": undocumented_exports,
    }


def source_runtime_sizes() -> list[dict[str, object]]:
    rows = []
    for path in sorted((ROOT / "python" / "workbook_forge").glob("source_runtime_v*.py")):
        rows.append({"path": path.relative_to(ROOT).as_posix(), "lines": _line_count(path)})
    return rows


def build() -> dict[str, object]:
    return {
        "generated_by": "tools/insights_audit.py",
        "module_sizes": module_sizes(),
        "paired_modules": paired_module_sizes(),
        "catalog": catalog_coverage(),
        "fixtures": fixture_mentions(),
        "docs": public_module_doc_mentions(),
        "source_runtime_modules": source_runtime_sizes(),
    }


def render_markdown(data: dict[str, object]) -> str:
    catalog = data["catalog"]
    fixtures = data["fixtures"]
    docs = data["docs"]
    lines: list[str] = [
        "<!-- Generated by tools/insights_audit.py; do not edit by hand. -->",
        "",
        "# Insights audit measurements",
        "",
        "Regenerate with `python tools/insights_audit.py` (stdout) or",
        "`python tools/insights_audit.py --write` (this file).",
        "",
        "## Catalog coverage",
        "",
        f"- Inventory functions: **{catalog['inventory_count']}**",
        f"- Implemented (entries in `catalog/formulas.json`): **{catalog['implemented_count']}**",
        f"- Catalog-only: **{catalog['catalog_only_count']}**",
        f"- Semantic specs: **{catalog['semantic_spec_count']}**",
        f"- Shared fixture cases: **{fixtures['fixture_case_count']}**",
        f"- Evidence grades: `{catalog['evidence_grades']}`",
        f"- Profile classes: `{catalog['profile_classes']}`",
        "",
        "### Catalog-only by category",
        "",
        "| Count | Category |",
        "| ---: | --- |",
    ]
    for category, count in catalog["catalog_only_by_category"].items():
        lines.append(f"| {count} | {category} |")

    lines.extend(["", "### Skipped families still catalog-only", ""])
    if catalog["skipped_families"]:
        for family, names in catalog["skipped_families"].items():
            joined = ", ".join(f"`{name}`" for name in names) or "(none)"
            lines.append(f"- **{family}:** {joined}")
    else:
        lines.append("(none)")

    missing = catalog["implemented_without_semantic_spec"]
    lines.extend(
        [
            "",
            f"### Implemented without a semantic_spec ({len(missing)})",
            "",
            ", ".join(f"`{name}`" for name in missing) or "(none)",
            "",
            "## Paired Python / Rust module sizes",
            "",
            "| Python | Lines | Rust | Lines | Py/Rust |",
            "| --- | ---: | --- | ---: | ---: |",
        ]
    )
    for row in data["paired_modules"]:
        lines.append(
            "| `{python}` | {python_lines} | `{rust}` | {rust_lines} | {python_over_rust} |".format(
                **row
            )
        )

    lines.extend(["", "## Largest modules by area", ""])
    for area, rows in data["module_sizes"].items():
        lines.append(f"### {area}")
        lines.append("")
        lines.append("| Lines | Path |")
        lines.append("| ---: | --- |")
        for row in rows[:15]:
            lines.append(f"| {row['lines']} | `{row['path']}` |")
        lines.append("")

    lines.extend(
        [
            "## Source-compiler runtime modules",
            "",
            "| Lines | Path |",
            "| ---: | --- |",
        ]
    )
    for row in data["source_runtime_modules"]:
        lines.append(f"| {row['lines']} | `{row['path']}` |")

    sparse = fixtures["sparse_fixture_mentions"]
    lines.extend(
        [
            "",
            f"## Implemented functions with fewer than 5 fixture mentions ({len(sparse)})",
            "",
            "| Mentions | Function |",
            "| ---: | --- |",
        ]
    )
    for row in sparse:
        lines.append(f"| {row['mentions']} | `{row['name']}` |")

    lines.extend(
        [
            "",
            "## Documentation mention gaps",
            "",
            "Python modules with no mention under `README.md` / `docs/` (excluding `docs/history/`):",
            "",
        ]
    )
    for name in docs["modules_unmentioned_in_docs"]:
        lines.append(f"- `{name}`")
    if not docs["modules_unmentioned_in_docs"]:
        lines.append("- (none)")
    lines.extend(
        [
            "",
            "`workbook_forge.__all__` exports not mentioned in that docs corpus:",
            "",
        ]
    )
    for name in docs["all_exports_unmentioned_in_docs"]:
        lines.append(f"- `{name}`")
    if not docs["all_exports_unmentioned_in_docs"]:
        lines.append("- (none)")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit JSON instead of markdown")
    parser.add_argument(
        "--write",
        action="store_true",
        help=f"write markdown to {APPENDIX.relative_to(ROOT)}",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 1 when the committed generated appendix differs",
    )
    args = parser.parse_args(argv)
    data = build()
    if args.json:
        json.dump(data, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
        return 0
    markdown = render_markdown(data)
    if args.check:
        if not APPENDIX.exists():
            print(f"missing {APPENDIX.relative_to(ROOT)}; run with --write", file=sys.stderr)
            return 1
        if APPENDIX.read_text(encoding="utf-8") != markdown:
            print(
                f"{APPENDIX.relative_to(ROOT)} is stale; run "
                "python tools/insights_audit.py --write",
                file=sys.stderr,
            )
            return 1
        return 0
    if args.write:
        APPENDIX.parent.mkdir(parents=True, exist_ok=True)
        APPENDIX.write_text(markdown, encoding="utf-8")
        print(f"wrote {APPENDIX.relative_to(ROOT)}", file=sys.stderr)
    sys.stdout.write(markdown)
    if not markdown.endswith("\n"):
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
