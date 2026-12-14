"""Receipt load / validate / fingerprint helpers."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import jsonschema

ROOT = Path(__file__).resolve().parents[2]
RECEIPT_SCHEMA = ROOT / "schemas" / "excel-desktop-receipt.v1.schema.json"
MANIFEST_SCHEMA = ROOT / "schemas" / "excel-desktop-manifest.v1.schema.json"

_FORBIDDEN_KEYS = frozenset(
    {
        "username",
        "user",
        "user_name",
        "home",
        "homedir",
        "home_path",
        "machine",
        "hostname",
        "computer",
        "computer_name",
        "licence",
        "license",
        "license_key",
        "product_key",
        "serial",
        "absolute_path",
        "abspath",
        "full_path",
        "local_path",
    }
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_schema(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_receipt(receipt: dict[str, Any]) -> list[str]:
    """Return schema + sanitation issues (empty means ok)."""
    errors: list[str] = []
    schema = _load_schema(RECEIPT_SCHEMA)
    validator = jsonschema.Draft202012Validator(schema)
    for error in sorted(validator.iter_errors(receipt), key=lambda item: list(item.path)):
        errors.append(f"{list(error.path)}: {error.message}")
    errors.extend(_sanitation_issues(receipt))
    return errors


def validate_manifest(manifest: dict[str, Any]) -> list[str]:
    schema = _load_schema(MANIFEST_SCHEMA)
    validator = jsonschema.Draft202012Validator(schema)
    return [
        f"{list(error.path)}: {error.message}"
        for error in sorted(validator.iter_errors(manifest), key=lambda item: list(item.path))
    ]


def _sanitation_issues(node: Any, path: str = "$") -> list[str]:
    issues: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            lowered = str(key).casefold()
            if lowered in _FORBIDDEN_KEYS or any(
                token in lowered for token in ("username", "hostname", "licence", "license_key")
            ):
                issues.append(f"{path}.{key}: forbidden machine/licence field")
            issues.extend(_sanitation_issues(value, f"{path}.{key}"))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            issues.extend(_sanitation_issues(value, f"{path}[{index}]"))
    elif isinstance(node, str):
        folded = node.replace("\\", "/").casefold()
        if "/users/" in folded or "/home/" in folded or "c:/users/" in folded:
            issues.append(f"{path}: machine-local path fragment")
        if folded.startswith(("file://", "~/", "~\\")):
            issues.append(f"{path}: machine-local path fragment")
    return issues


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path
