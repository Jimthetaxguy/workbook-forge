#!/usr/bin/env python3
"""Read-only review of locked Rust crates against catalog/dependency-licenses.json.

Compares each package in ``rust/Cargo.lock`` and ``native/Cargo.lock`` to the
reviewed catalog. Prints version or checksum drift, missing reviews, license-file
checksum drift (from the local cargo registry cache when present), and SPDX
expressions that fail the permissive-only policy. Never edits the catalog.

When the local cargo registry cache does not contain a crate, license-file
checksums are reported as ``not available`` rather than failing oddly. No
network access is used.

Usage: ``python tools/review_crate_licenses.py``
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tarfile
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


def _default_cargo_home() -> Path:
    configured = os.environ.get("CARGO_HOME")
    if configured:
        return Path(configured)
    return Path.home() / ".cargo"


def _crate_source_dir(cargo_home: Path, name: str, version: str) -> Path | None:
    """Return the extracted crate directory under registry/src, if present."""
    src_root = cargo_home / "registry" / "src"
    if not src_root.is_dir():
        return None
    folder = f"{name}-{version}"
    for index_dir in src_root.iterdir():
        if not index_dir.is_dir():
            continue
        candidate = index_dir / folder
        if candidate.is_dir():
            return candidate
    return None


def _crate_archive(cargo_home: Path, name: str, version: str) -> Path | None:
    """Return the downloaded ``.crate`` archive under registry/cache, if present."""
    cache_root = cargo_home / "registry" / "cache"
    if not cache_root.is_dir():
        return None
    archive_name = f"{name}-{version}.crate"
    for index_dir in cache_root.iterdir():
        if not index_dir.is_dir():
            continue
        candidate = index_dir / archive_name
        if candidate.is_file():
            return candidate
    return None


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _license_file_bytes_from_source(source_dir: Path, relative: str) -> bytes | None:
    path = source_dir / relative
    if not path.is_file():
        return None
    return path.read_bytes()


def _license_file_bytes_from_archive(archive: Path, name: str, version: str, relative: str) -> bytes | None:
    member_name = f"{name}-{version}/{relative}"
    try:
        with tarfile.open(archive, "r:gz") as handle:
            try:
                member = handle.getmember(member_name)
            except KeyError:
                return None
            if not member.isfile():
                return None
            extracted = handle.extractfile(member)
            if extracted is None:
                return None
            return extracted.read()
    except (OSError, tarfile.TarError):
        return None


def _license_file_findings(
    *,
    name: str,
    version: str,
    license_files: list[dict],
    cargo_home: Path,
) -> tuple[str, list[str]]:
    """Return ``(availability, findings)`` for catalog license-file checksums.

    ``availability`` is ``ok``, ``not available``, or ``checked`` when there are
    findings. Missing cache is never treated as a hard failure.
    """
    if not license_files:
        return "ok", []
    source_dir = _crate_source_dir(cargo_home, name, version)
    archive = None if source_dir is not None else _crate_archive(cargo_home, name, version)
    if source_dir is None and archive is None:
        return "not available", []
    findings: list[str] = []
    for entry in license_files:
        relative = entry["file"]
        expected = entry["sha256"]
        if source_dir is not None:
            payload = _license_file_bytes_from_source(source_dir, relative)
        else:
            assert archive is not None
            payload = _license_file_bytes_from_archive(archive, name, version, relative)
        if payload is None:
            findings.append(
                f"license-file missing: {name} {version} file={relative}"
            )
            continue
        actual = _sha256_bytes(payload)
        if actual != expected:
            findings.append(
                f"license-file drift: {name} {version} file={relative} "
                f"expected={expected} actual={actual}"
            )
    if findings:
        return "checked", findings
    return "ok", []


def review(
    *,
    root: Path = ROOT,
    rust_lock: Path | None = None,
    native_lock: Path | None = None,
    catalog: Path | None = None,
    cargo_home: Path | None = None,
) -> list[str]:
    """Return one line per locked third-party crate (``ok:`` or a finding)."""
    rust_lock = rust_lock or root / "rust" / "Cargo.lock"
    native_lock = native_lock or root / "native" / "Cargo.lock"
    catalog = catalog or root / "catalog" / "dependency-licenses.json"
    cargo_home = cargo_home or _default_cargo_home()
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
                lines = [line]
            elif record.get("registry_checksum") != package.get("checksum"):
                lines = [
                    f"checksum drift: {package['name']} {package['version']} "
                    f"lock={package.get('checksum')} catalog={record.get('registry_checksum')}"
                ]
            else:
                license_text = record.get("license", "")
                if not isinstance(license_text, str) or not spdx_is_permissive(license_text):
                    lines = [
                        f"non-permissive SPDX: {package['name']} {package['version']}: "
                        f"{license_text!r}"
                    ]
                else:
                    availability, file_findings = _license_file_findings(
                        name=package["name"],
                        version=package["version"],
                        license_files=list(record.get("license_files") or []),
                        cargo_home=cargo_home,
                    )
                    if file_findings:
                        lines = file_findings
                    elif key in ok_keys:
                        continue
                    else:
                        ok_keys.add(key)
                        lines = [
                            f"ok: {package['name']} {package['version']} "
                            f"license={license_text} license-files={availability}"
                        ]
            for line in lines:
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
    parser.add_argument(
        "--cargo-home",
        type=Path,
        default=None,
        help="cargo home for local registry cache (default: $CARGO_HOME or ~/.cargo)",
    )
    args = parser.parse_args(argv)
    findings = review(root=args.root, cargo_home=args.cargo_home)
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
