#!/usr/bin/env python3
"""Read-only review of locked Rust crates against catalog/dependency-licenses.json.

Compares each package in ``rust/Cargo.lock`` and ``native/Cargo.lock`` to the
reviewed catalog. Prints version or checksum drift, missing reviews, and SPDX
expressions that fail the permissive-only policy. Never edits the catalog.

Usage: ``python tools/review_crate_licenses.py``
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Prefer the checkout that owns this script so a worktree or editable install
# from another tree cannot shadow catalog.spdx_is_permissive.
sys.path.insert(0, str(ROOT / "python"))
from workbook_forge.catalog import PERMISSIVE_LICENSES, spdx_is_permissive  # noqa: E402


def _load_lock(path: Path) -> list[dict]:
    document = tomllib.loads(path.read_text(encoding="utf-8"))
    return list(document.get("package", []))


def _catalog_packages(path: Path) -> dict[tuple[str, str], dict]:
    evidence = json.loads(path.read_text(encoding="utf-8"))["packages"]
    return {(entry["name"], entry["version"]): entry for entry in evidence}


def review(
    *,
    root: Path = ROOT,
    rust_lock: Path | None = None,
    native_lock: Path | None = None,
    catalog: Path | None = None,
) -> list[str]:
    """Return one line per locked third-party crate (``ok:`` or a finding)."""
    rust_lock = rust_lock or root / "rust" / "Cargo.lock"
    native_lock = native_lock or root / "native" / "Cargo.lock"
    catalog = catalog or root / "catalog" / "dependency-licenses.json"
    reviewed = _catalog_packages(catalog)
    findings: list[str] = []
    reported: set[str] = set()
    ok_keys: set[tuple[str, str]] = set()
    for lock_path in (rust_lock, native_lock):
        for package in _load_lock(lock_path):
            if "source" not in package:
                continue
            # Validate every lock entry before deduplicating output. A crate that
            # matches in rust/Cargo.lock can still drift in native/Cargo.lock.
            key = (package["name"], package["version"])
            record = reviewed.get(key)
            if record is None:
                same_name = sorted(
                    version for (name, version) in reviewed if name == package["name"]
                )
                if same_name:
                    line = (
                        f"version drift: {package['name']} locked {package['version']}; "
                        f"catalog has {', '.join(same_name)}"
                    )
                else:
                    line = f"unreviewed: {package['name']} {package['version']}"
            elif record.get("registry_checksum") != package.get("checksum"):
                line = (
                    f"checksum drift: {package['name']} {package['version']} "
                    f"lock={package.get('checksum')} catalog={record.get('registry_checksum')}"
                )
            else:
                license_text = record.get("license", "")
                if not isinstance(license_text, str) or not spdx_is_permissive(license_text):
                    line = (
                        f"non-permissive SPDX: {package['name']} {package['version']}: "
                        f"{license_text!r}"
                    )
                elif key in ok_keys:
                    continue
                else:
                    ok_keys.add(key)
                    line = (
                        f"ok: {package['name']} {package['version']} license={license_text}"
                    )
            if line in reported:
                continue
            reported.add(line)
            findings.append(line)
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--all",
        action="store_true",
        help="print every crate, including those that match the catalog",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="repository root (default: parent of tools/)",
    )
    args = parser.parse_args(argv)
    findings = review(root=args.root)
    problems = [item for item in findings if not item.startswith("ok: ")]
    oks = [item for item in findings if item.startswith("ok: ")]
    for item in findings if args.all else problems:
        print(item)
    print(
        f"reviewed {len(oks)} locked crate(s); "
        f"{len(problems)} finding(s); "
        f"permissive SPDX options={len(PERMISSIVE_LICENSES)}"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
