"""Project policy checks: catalog schemas and the third-party license rule.

The license rule (README, "License and source policy") allows only permissive
open-source licenses with no copyleft terms. It applies to runtime and
development dependencies alike, including transitive ones.
"""

import json
import re
import tomllib
from importlib import metadata
from pathlib import Path

import jsonschema
import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from workbook_forge.catalog import spdx_is_permissive

ROOT = Path(__file__).parents[2]

# Trove license classifiers that map to a permissive SPDX identifier.
PERMISSIVE_CLASSIFIERS = {
    "Apache Software License": "Apache-2.0",
    "BSD License": "BSD-3-Clause",
    "Boost Software License 1.0 (BSL-1.0)": "BSL-1.0",
    "ISC License (ISCL)": "ISC",
    "MIT License": "MIT",
    "MIT No Attribution License (MIT-0)": "MIT-0",
    "Python Software Foundation License": "PSF-2.0",
    "The Unlicense (Unlicense)": "Unlicense",
    "zlib/libpng License": "Zlib",
}
COPYLEFT_TEXT = re.compile(r"GPL|General Public|Mozilla|\bMPL\b|\bEPL\b|Eclipse Public|EUPL|CDDL|SSPL|BUSL")
PERMISSIVE_TEXT = re.compile(r"\b(MIT|BSD|Apache|ISC|PSF|Python Software Foundation|Unlicense|Zlib)\b")

# Registry packages are reviewed by exact version and content checksum, including
# the Python bridge's transitive dependencies. Evidence lives with the catalog.
RUST_LICENSE_REVIEW = ROOT / "catalog" / "dependency-licenses.json"


@pytest.mark.parametrize(
    ("data_name", "schema_name"),
    [
        ("formulas.json", "formula-support.schema.json"),
        ("function_inventory.json", "function-inventory.schema.json"),
        ("open_source_patterns.json", "open-source-patterns.schema.json"),
    ],
)
def test_catalogs_validate_against_their_schemas(data_name, schema_name):
    schema = json.loads((ROOT / "catalog" / schema_name).read_text(encoding="utf-8"))
    data = json.loads((ROOT / "catalog" / data_name).read_text(encoding="utf-8"))
    validator_class = jsonschema.validators.validator_for(schema)
    validator_class.check_schema(schema)
    validator = validator_class(schema, format_checker=jsonschema.FormatChecker())
    errors = sorted(validator.iter_errors(data), key=lambda error: list(error.absolute_path))
    assert not errors, "\n".join(f"{list(e.absolute_path)}: {e.message}" for e in errors[:10])


_spdx_is_permissive = spdx_is_permissive


def _license_verdict(distribution: metadata.Distribution) -> tuple[str, bool]:
    fields = distribution.metadata
    expression = fields.get("License-Expression")
    if expression:
        return expression, _spdx_is_permissive(expression)
    classifiers = [
        classifier.split(" :: ")[-1]
        for classifier in fields.get_all("Classifier") or []
        if classifier.startswith("License ::")
    ]
    permissive = [PERMISSIVE_CLASSIFIERS[name] for name in classifiers if name in PERMISSIVE_CLASSIFIERS]
    if permissive:
        return " OR ".join(permissive), True
    text = fields.get("License") or ""
    if text and PERMISSIVE_TEXT.search(text) and not COPYLEFT_TEXT.search(text):
        return text.splitlines()[0][:60], True
    return ("; ".join(classifiers) or text[:60] or "no license metadata"), False


def test_python_dependencies_use_permissive_licenses():
    configuration = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = configuration["project"]
    declared = [*project.get("dependencies", []), *project.get("optional-dependencies", {}).get("test", []), *configuration["build-system"]["requires"]]
    assert declared, "pyproject.toml should declare the test dependencies the suite needs"
    pending = [Requirement(requirement) for requirement in declared]
    checked: dict[str, str] = {}
    problems = []
    while pending:
        requirement = pending.pop()
        name = canonicalize_name(requirement.name)
        if name in checked:
            continue
        try:
            distribution = metadata.distribution(requirement.name)
        except metadata.PackageNotFoundError:
            problems.append(f"{requirement.name} is required but not installed, so its license cannot be checked")
            continue
        license_text, permissive = _license_verdict(distribution)
        checked[name] = license_text
        if not permissive:
            problems.append(f"{name} {distribution.version}: {license_text!r} is not a permissive, copyleft-free license")
        extras = requirement.extras or {""}
        for raw in distribution.requires or []:
            child = Requirement(raw)
            if child.marker is None or any(child.marker.evaluate({"extra": extra}) for extra in extras):
                pending.append(child)
    assert not problems, "\n".join(problems)


def test_rust_crate_has_no_unreviewed_third_party_dependencies():
    evidence = json.loads(RUST_LICENSE_REVIEW.read_text())["packages"]
    reviewed = {(entry["name"], entry["version"]): entry for entry in evidence}
    assert len(reviewed) == len(evidence), "duplicate dependency review records"
    problems = []
    for manifest in ("rust", "native"):
        lock = tomllib.loads((ROOT / manifest / "Cargo.lock").read_text())
        for package in lock["package"]:
            if "source" not in package:
                assert package["name"] in {"workbook_forge", "workbook_forge_python"}
                continue
            record = reviewed.get((package["name"], package["version"]))
            if record is None:
                problems.append(f"unreviewed: {package['name']} {package['version']}")
                continue
            assert package["source"] == "registry+https://github.com/rust-lang/crates.io-index"
            assert record["registry_checksum"] == package["checksum"]
            assert _spdx_is_permissive(record["license"]), record
            assert record["license_files"], record
    assert not problems, "\n".join(problems)


# The Univer spike lockfile is not part of the Rust review catalog above.
# web/univer-spike/scripts/check-licenses.mjs reads it, and the gate does not
# run that script. Link packages are the local workspace and are skipped.
NPM_LOCKFILE = ROOT / "web" / "univer-spike" / "package-lock.json"


def test_npm_lockfile_uses_permissive_licenses():
    lock = json.loads(NPM_LOCKFILE.read_text(encoding="utf-8"))
    problems = []
    checked = 0
    for path, entry in lock["packages"].items():
        if not path.startswith("node_modules/") or entry.get("link"):
            continue
        checked += 1
        name = path[path.rfind("node_modules/") + len("node_modules/") :]
        license_text = entry.get("license")
        if isinstance(license_text, str) and license_text.strip() and _spdx_is_permissive(license_text):
            continue
        version = entry.get("version", "unknown")
        problems.append(f"{name}@{version}: {license_text!r} is not a permissive, copyleft-free license")
    assert checked, "web/univer-spike/package-lock.json lists no npm packages to review"
    assert not problems, "\n".join(problems)


# CONTEXT.md, "Working conventions": tracked files use repository-relative
# paths and synthetic data, never home-directory paths or personal contact
# details. The check reads the tracked file list from git so untracked scratch
# files do not trip it.
PORTABILITY_PATTERNS = {
    "home-directory path": re.compile(r"(?<![\w/])(/Users/|/home/)[A-Za-z0-9._-]+/"),
    "personal email address": re.compile(r"\b[\w.+-]+@(gmail|outlook|hotmail|yahoo|icloud|proton|pm)\.[a-z]+\b", re.I),
}
# Synthetic inputs a test feeds to the review tools, which must reject such paths.
PORTABILITY_ALLOWED = {"python/tests/test_review_tools.py"}
BINARY_SUFFIXES = {".xlsx", ".so", ".png"}


def test_tracked_files_are_portable():
    import subprocess

    listing = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True,
    ).stdout.decode("utf-8")
    offences = []
    for name in filter(None, listing.split("\0")):
        path = ROOT / name
        if name in PORTABILITY_ALLOWED or path.suffix in BINARY_SUFFIXES or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for line_number, line in enumerate(text.splitlines(), start=1):
            for label, pattern in PORTABILITY_PATTERNS.items():
                if pattern.search(line):
                    offences.append(f"{name}:{line_number}: {label}: {line.strip()[:80]}")
    assert not offences, "\n".join(offences)


def test_every_rust_source_runtime_ships_as_package_data():
    # template() reads source_runtime_v2.rs plus v3..v6 *.udiff layers next to
    # the module, so an installed wheel needs every one of them as package data.
    configuration = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = set(configuration["tool"]["setuptools"]["package-data"]["workbook_forge"])
    package = ROOT / "python" / "workbook_forge"
    required = {"source_runtime_v2.rs"} | {
        path.name for path in package.glob("source_runtime_v*.udiff")
    }
    assert "source_runtime_v2.rs" in required
    assert any(name.endswith(".rs.udiff") for name in required), "Rust profile diffs missing"
    assert required <= declared, f"missing from package-data: {sorted(required - declared)}"


def test_ruff_pin_in_lock_matches_pyproject_dev_extra():
    """Gate ruff pin in pyproject.toml must match requirements-dev.lock (spec 04)."""
    configuration = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = configuration["project"]["optional-dependencies"]["test"]
    ruff_pins = [
        Requirement(item)
        for item in extras
        if canonicalize_name(Requirement(item).name) == "ruff"
    ]
    assert len(ruff_pins) == 1, f"expected one ruff pin in test extra, got {ruff_pins!r}"
    pinned = {str(spec) for spec in ruff_pins[0].specifier}
    assert len(pinned) == 1 and next(iter(pinned)).startswith("=="), (
        f"ruff test extra must be an exact pin, got {ruff_pins[0]!r}"
    )
    expected = next(iter(pinned)).removeprefix("==")

    lock_versions = []
    for line in (ROOT / "requirements-dev.lock").read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("ruff=="):
            lock_versions.append(stripped.split("\\", 1)[0].strip().removeprefix("ruff=="))
    assert lock_versions == [expected], (
        f"requirements-dev.lock ruff pin {lock_versions!r} must match "
        f"pyproject.toml test extra {expected!r}"
    )


def test_cargo_manifests_set_only_one_license_field():
    """Cargo warns when both license and license-file are set (proposed spec 04)."""
    for relative in ("rust/Cargo.toml", "native/Cargo.toml"):
        path = ROOT / relative
        manifest = tomllib.loads(path.read_text(encoding="utf-8"))
        package = manifest["package"]
        has_license = "license" in package
        has_license_file = "license-file" in package
        assert has_license ^ has_license_file, (
            f"{relative} must set exactly one of license / license-file; "
            f"got license={has_license} license-file={has_license_file}"
        )
        if has_license:
            assert package["license"] == "MIT"


def _load_review_crate_licenses():
    import importlib.util

    path = ROOT / "tools" / "review_crate_licenses.py"
    spec = importlib.util.spec_from_file_location("review_crate_licenses", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _write_minimal_lock(path: Path, *, name: str, version: str, checksum: str) -> None:
    path.write_text(
        "\n".join(
            [
                "# This file is automatically @generated by Cargo.",
                "version = 3",
                "",
                "[[package]]",
                f'name = "{name}"',
                f'version = "{version}"',
                'source = "registry+https://github.com/rust-lang/crates.io-index"',
                f'checksum = "{checksum}"',
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_crate_license_review_reports_clean_tree(tmp_path):
    module = _load_review_crate_licenses()
    # Force an empty cargo home so a missing local registry never fails oddly.
    cargo_home = tmp_path / "cargo-home"
    cargo_home.mkdir()
    findings = module.review(root=ROOT, cargo_home=cargo_home)
    problems = [item for item in findings if not item.startswith("ok: ")]
    assert not problems, "\n".join(problems)
    assert findings
    assert all("license-files=not available" in item for item in findings)


def test_crate_license_review_reports_unreviewed_version(tmp_path):
    import shutil

    module = _load_review_crate_licenses()
    rust_lock = tmp_path / "rust-Cargo.lock"
    native_lock = tmp_path / "native-Cargo.lock"
    shutil.copy(ROOT / "rust" / "Cargo.lock", rust_lock)
    shutil.copy(ROOT / "native" / "Cargo.lock", native_lock)
    text = rust_lock.read_text(encoding="utf-8")
    assert 'name = "async-trait"\nversion = "0.1.92"' in text
    rust_lock.write_text(
        text.replace(
            'name = "async-trait"\nversion = "0.1.92"',
            'name = "async-trait"\nversion = "0.1.99"',
            1,
        ),
        encoding="utf-8",
    )
    findings = module.review(
        root=ROOT, rust_lock=rust_lock, native_lock=native_lock, catalog=RUST_LICENSE_REVIEW
    )
    assert any(
        "version drift: async-trait locked 0.1.99" in item for item in findings
    ), findings


def test_crate_license_review_flags_copyleft_spdx(tmp_path):
    import copy

    module = _load_review_crate_licenses()
    catalog = json.loads(RUST_LICENSE_REVIEW.read_text(encoding="utf-8"))
    poisoned = copy.deepcopy(catalog)
    poisoned["packages"][0]["license"] = "GPL-3.0-only"
    catalog_path = tmp_path / "dependency-licenses.json"
    catalog_path.write_text(json.dumps(poisoned), encoding="utf-8")
    findings = module.review(
        root=ROOT,
        rust_lock=ROOT / "rust" / "Cargo.lock",
        native_lock=ROOT / "native" / "Cargo.lock",
        catalog=catalog_path,
        cargo_home=tmp_path / "empty-cargo",
    )
    name = poisoned["packages"][0]["name"]
    version = poisoned["packages"][0]["version"]
    assert any(
        item.startswith(f"non-permissive SPDX: {name} {version}") for item in findings
    ), findings


def test_crate_license_review_checks_checksum_in_each_lockfile(tmp_path):
    import shutil

    module = _load_review_crate_licenses()
    rust_lock = tmp_path / "rust-Cargo.lock"
    native_lock = tmp_path / "native-Cargo.lock"
    shutil.copy(ROOT / "rust" / "Cargo.lock", rust_lock)
    shutil.copy(ROOT / "native" / "Cargo.lock", native_lock)
    good = "72f5acc6cb2ba439de613abc23857ec3d78374d8ed5ac84e9d11336e87da8649"
    bad = "0000000000000000000000000000000000000000000000000000000000000000"
    native_text = native_lock.read_text(encoding="utf-8")
    assert f'name = "bumpalo"\nversion = "3.20.3"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\nchecksum = "{good}"' in native_text
    native_lock.write_text(
        native_text.replace(
            f'name = "bumpalo"\nversion = "3.20.3"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\nchecksum = "{good}"',
            f'name = "bumpalo"\nversion = "3.20.3"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\nchecksum = "{bad}"',
            1,
        ),
        encoding="utf-8",
    )
    findings = module.review(
        root=ROOT, rust_lock=rust_lock, native_lock=native_lock, catalog=RUST_LICENSE_REVIEW
    )
    assert any(
        item.startswith("checksum drift: bumpalo 3.20.3") and bad in item
        for item in findings
    ), findings


def test_crate_license_review_reports_license_file_not_available(tmp_path):
    import hashlib

    module = _load_review_crate_licenses()
    body = b"MIT license text\n"
    digest = hashlib.sha256(body).hexdigest()
    checksum = "aa" * 32
    catalog_path = tmp_path / "dependency-licenses.json"
    catalog_path.write_text(
        json.dumps(
            {
                "packages": [
                    {
                        "name": "demo-crate",
                        "version": "1.0.0",
                        "license": "MIT",
                        "registry_checksum": checksum,
                        "license_files": [{"file": "LICENSE", "sha256": digest}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    rust_lock = tmp_path / "rust-Cargo.lock"
    native_lock = tmp_path / "native-Cargo.lock"
    _write_minimal_lock(rust_lock, name="demo-crate", version="1.0.0", checksum=checksum)
    _write_minimal_lock(native_lock, name="demo-crate", version="1.0.0", checksum=checksum)
    cargo_home = tmp_path / "cargo-home"
    cargo_home.mkdir()
    findings = module.review(
        root=ROOT,
        rust_lock=rust_lock,
        native_lock=native_lock,
        catalog=catalog_path,
        cargo_home=cargo_home,
    )
    assert findings == [
        "ok: demo-crate 1.0.0 license=MIT license-files=not available"
    ]


def test_crate_license_review_flags_license_file_drift(tmp_path):
    import hashlib

    module = _load_review_crate_licenses()
    expected_body = b"expected license\n"
    expected = hashlib.sha256(expected_body).hexdigest()
    checksum = "bb" * 32
    catalog_path = tmp_path / "dependency-licenses.json"
    catalog_path.write_text(
        json.dumps(
            {
                "packages": [
                    {
                        "name": "demo-crate",
                        "version": "1.0.0",
                        "license": "MIT",
                        "registry_checksum": checksum,
                        "license_files": [{"file": "LICENSE", "sha256": expected}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    rust_lock = tmp_path / "rust-Cargo.lock"
    native_lock = tmp_path / "native-Cargo.lock"
    _write_minimal_lock(rust_lock, name="demo-crate", version="1.0.0", checksum=checksum)
    _write_minimal_lock(native_lock, name="demo-crate", version="1.0.0", checksum=checksum)
    source = (
        tmp_path / "cargo-home" / "registry" / "src" / "index.crates.io-test" / "demo-crate-1.0.0"
    )
    source.mkdir(parents=True)
    actual_body = b"changed license\n"
    (source / "LICENSE").write_bytes(actual_body)
    findings = module.review(
        root=ROOT,
        rust_lock=rust_lock,
        native_lock=native_lock,
        catalog=catalog_path,
        cargo_home=tmp_path / "cargo-home",
    )
    actual = hashlib.sha256(actual_body).hexdigest()
    assert findings == [
        f"license-file drift: demo-crate 1.0.0 file=LICENSE expected={expected} actual={actual}"
    ]


def test_crate_license_review_matches_license_file_from_crate_archive(tmp_path):
    import hashlib
    import tarfile

    module = _load_review_crate_licenses()
    body = b"archive license\n"
    digest = hashlib.sha256(body).hexdigest()
    checksum = "cc" * 32
    catalog_path = tmp_path / "dependency-licenses.json"
    catalog_path.write_text(
        json.dumps(
            {
                "packages": [
                    {
                        "name": "demo-crate",
                        "version": "1.0.0",
                        "license": "MIT",
                        "registry_checksum": checksum,
                        "license_files": [{"file": "LICENSE", "sha256": digest}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    rust_lock = tmp_path / "rust-Cargo.lock"
    native_lock = tmp_path / "native-Cargo.lock"
    _write_minimal_lock(rust_lock, name="demo-crate", version="1.0.0", checksum=checksum)
    _write_minimal_lock(native_lock, name="demo-crate", version="1.0.0", checksum=checksum)
    cache_dir = tmp_path / "cargo-home" / "registry" / "cache" / "index.crates.io-test"
    cache_dir.mkdir(parents=True)
    archive = cache_dir / "demo-crate-1.0.0.crate"
    with tarfile.open(archive, "w:gz") as handle:
        info = tarfile.TarInfo(name="demo-crate-1.0.0/LICENSE")
        info.size = len(body)
        import io

        handle.addfile(info, io.BytesIO(body))
    findings = module.review(
        root=ROOT,
        rust_lock=rust_lock,
        native_lock=native_lock,
        catalog=catalog_path,
        cargo_home=tmp_path / "cargo-home",
    )
    assert findings == ["ok: demo-crate 1.0.0 license=MIT license-files=ok"]


def test_crate_license_review_cli_lists_findings(tmp_path, capsys):
    import hashlib

    module = _load_review_crate_licenses()
    expected_body = b"expected\n"
    expected = hashlib.sha256(expected_body).hexdigest()
    checksum = "dd" * 32
    workspace = tmp_path / "workspace"
    (workspace / "rust").mkdir(parents=True)
    (workspace / "native").mkdir()
    (workspace / "catalog").mkdir()
    catalog = {
        "packages": [
            {
                "name": "demo-crate",
                "version": "1.0.0",
                "license": "MIT",
                "registry_checksum": checksum,
                "license_files": [{"file": "LICENSE", "sha256": expected}],
            }
        ]
    }
    (workspace / "catalog" / "dependency-licenses.json").write_text(
        json.dumps(catalog), encoding="utf-8"
    )
    _write_minimal_lock(
        workspace / "rust" / "Cargo.lock",
        name="demo-crate",
        version="1.0.0",
        checksum=checksum,
    )
    _write_minimal_lock(
        workspace / "native" / "Cargo.lock",
        name="demo-crate",
        version="1.0.0",
        checksum=checksum,
    )
    source = (
        tmp_path / "cargo-home" / "registry" / "src" / "index.crates.io-test" / "demo-crate-1.0.0"
    )
    source.mkdir(parents=True)
    (source / "LICENSE").write_bytes(b"wrong\n")
    code = module.main(
        ["--root", str(workspace), "--cargo-home", str(tmp_path / "cargo-home")]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert "license-file drift: demo-crate 1.0.0" in captured.out
