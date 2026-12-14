"""Timing harness, machine metadata, and result shapes for tools.bench."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


@dataclass
class TimedResult:
    """One named measurement with optional correctness and profile notes."""

    name: str
    suite: str
    elapsed_ms: list[float]
    median_ms: float
    spread_ms: float
    unit: str = "ms"
    ok: bool = True
    detail: dict[str, Any] = field(default_factory=dict)
    skipped: bool = False
    skip_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def repo_root() -> Path:
    return ROOT


def git_commit() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine() or "unknown"


def rustc_version() -> str:
    try:
        result = subprocess.run(
            ["rustc", "--version"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unavailable"


def package_version(name: str) -> str | None:
    try:
        from importlib import metadata

        return metadata.version(name)
    except Exception:
        return None


def machine_context() -> dict[str, Any]:
    """Record host/toolchain identity for a result file (no home paths)."""
    return {
        "commit": git_commit(),
        "cpu": cpu_model(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "rustc": rustc_version(),
        "packages": {
            name: package_version(name)
            for name in ("workbook-forge", "openpyxl", "XlsxWriter", "python-calamine", "lxml")
        },
        "note": "Cloud/VM timings are not comparable to Apple silicon (M5) measurements.",
    }


def fingerprint_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprint_file(path: Path) -> str:
    return fingerprint_bytes(path.read_bytes())


def peak_rss_bytes() -> int:
    """Current peak resident set size in bytes (Linux ru_maxrss is KiB)."""
    import resource

    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux: KiB; macOS: bytes. Prefer Linux convention used on the cloud VM.
    if sys.platform == "darwin":
        return int(usage)
    return int(usage) * 1024


def measure(
    fn: Callable[[], Any],
    *,
    warmup: int = 1,
    repeats: int = 5,
) -> tuple[list[float], Any]:
    """Warm up, then time ``fn`` ``repeats`` times. Returns (ms samples, last return)."""
    last: Any = None
    for _ in range(max(0, warmup)):
        last = fn()
    samples: list[float] = []
    for _ in range(max(1, repeats)):
        start = time.perf_counter()
        last = fn()
        samples.append((time.perf_counter() - start) * 1000.0)
    return samples, last


def summarize(
    name: str,
    suite: str,
    samples: list[float],
    *,
    ok: bool = True,
    detail: dict[str, Any] | None = None,
) -> TimedResult:
    median = statistics.median(samples)
    if len(samples) >= 2:
        spread = statistics.pstdev(samples)
    else:
        spread = 0.0
    return TimedResult(
        name=name,
        suite=suite,
        elapsed_ms=[round(s, 4) for s in samples],
        median_ms=round(median, 4),
        spread_ms=round(spread, 4),
        ok=ok,
        detail=detail or {},
    )


def skipped(name: str, suite: str, reason: str) -> TimedResult:
    return TimedResult(
        name=name,
        suite=suite,
        elapsed_ms=[],
        median_ms=0.0,
        spread_ms=0.0,
        ok=True,
        skipped=True,
        skip_reason=reason,
    )


def cargo_target_dir() -> Path:
    env = os.environ.get("CARGO_TARGET_DIR")
    if env:
        return Path(env)
    return ROOT / "rust" / "target"


def ensure_rust_example(name: str) -> Path:
    """Build a locked release example and return its binary path."""
    target = cargo_target_dir()
    binary = target / "release" / "examples" / name
    if binary.is_file():
        return binary
    subprocess.run(
        [
            "cargo",
            "build",
            "--release",
            "--locked",
            "--manifest-path",
            str(ROOT / "rust" / "Cargo.toml"),
            "--example",
            name,
        ],
        cwd=ROOT,
        check=True,
        env={**os.environ, "CARGO_TARGET_DIR": str(target)},
        timeout=600,
    )
    return binary


def write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def write_csv(path: Path, results: list[TimedResult]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["suite,name,median_ms,spread_ms,ok,skipped,skip_reason"]
    for item in results:
        reason = (item.skip_reason or "").replace(",", ";")
        lines.append(
            f"{item.suite},{item.name},{item.median_ms},{item.spread_ms},"
            f"{item.ok},{item.skipped},{reason}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
