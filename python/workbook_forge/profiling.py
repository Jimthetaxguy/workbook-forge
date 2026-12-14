"""Opt-in phase timing and memory probes for development benchmarks.

Default path is near zero-cost: a single module-level flag check. Callers must
not put ``phase()`` inside cell/hot loops when disabled would still execute the
call; use ``enabled()`` once at a boundary, or the ``phase`` context manager only
outside tight loops. See ``docs/benchmarking.md``.
"""

from __future__ import annotations

import resource
import sys
import time
import tracemalloc
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, ContextManager

# Fast reject for the production / unprofiled path (one LOAD_GLOBAL + branch).
_ENABLED = False

_SESSION: ContextVar[_PhaseSession | None] = ContextVar("workbook_forge_phase_session", default=None)
_NULL: ContextManager[None] = nullcontext()

# Stable phase names for the bench JSON schema (workbook-forge.bench.v1 phases).
IMPORT_ZIP_OPEN = "import.zip_open"
IMPORT_XML_PARSE = "import.xml_parse"
IMPORT_SHARED_STRINGS = "import.shared_strings"
IMPORT_STYLES = "import.styles"
IMPORT_CELLS = "import.cells"
IMPORT_FORMULAS = "import.formulas"
CALC = "calc"
EXPORT_SERIALIZE = "export.serialize"
EXPORT_ZIP_WRITE = "export.zip_write"
EXPORT_DIGEST = "export.digest"

KNOWN_PHASES = (
    IMPORT_ZIP_OPEN,
    IMPORT_XML_PARSE,
    IMPORT_SHARED_STRINGS,
    IMPORT_STYLES,
    IMPORT_CELLS,
    IMPORT_FORMULAS,
    CALC,
    EXPORT_SERIALIZE,
    EXPORT_ZIP_WRITE,
    EXPORT_DIGEST,
)


def enabled() -> bool:
    """True while a ``record()`` session is active on this context."""
    return _ENABLED


def phase(name: str) -> ContextManager[None]:
    """Time (and optionally memory-sample) ``name`` when profiling is on."""
    if not _ENABLED:
        return _NULL
    session = _SESSION.get()
    if session is None:
        return _NULL
    return session.phase(name)


def add_ms(name: str, elapsed_ms: float) -> None:
    """Accumulate exclusive milliseconds into ``name`` when profiling is on."""
    if not _ENABLED:
        return
    session = _SESSION.get()
    if session is not None:
        session.add_ms(name, elapsed_ms)


@dataclass
class PhaseStats:
    """One named phase accumulated inside a ``record()`` session."""

    name: str
    elapsed_ms: float = 0.0
    peak_rss_bytes: int = 0
    tracemalloc_peak_bytes: int = 0


@dataclass
class _PhaseSession:
    memory: bool = False
    phases: dict[str, PhaseStats] = field(default_factory=dict)
    _tracemalloc_started: bool = False

    def _bucket(self, name: str) -> PhaseStats:
        bucket = self.phases.get(name)
        if bucket is None:
            bucket = PhaseStats(name=name)
            self.phases[name] = bucket
        return bucket

    def add_ms(self, name: str, elapsed_ms: float) -> None:
        self._bucket(name).elapsed_ms += elapsed_ms

    def _sample_memory(self, bucket: PhaseStats) -> None:
        if not self.memory:
            return
        bucket.peak_rss_bytes = max(bucket.peak_rss_bytes, peak_rss_bytes())
        if tracemalloc.is_tracing():
            _, peak = tracemalloc.get_traced_memory()
            bucket.tracemalloc_peak_bytes = max(bucket.tracemalloc_peak_bytes, int(peak))

    @contextmanager
    def phase(self, name: str) -> Iterator[None]:
        bucket = self._bucket(name)
        if self.memory and not tracemalloc.is_tracing():
            tracemalloc.start()
            self._tracemalloc_started = True
        start = time.perf_counter()
        try:
            yield
        finally:
            bucket.elapsed_ms += (time.perf_counter() - start) * 1000.0
            self._sample_memory(bucket)

    def snapshot(self) -> list[dict[str, Any]]:
        rows = []
        for name in KNOWN_PHASES:
            bucket = self.phases.get(name)
            if bucket is None:
                continue
            row: dict[str, Any] = {
                "name": bucket.name,
                "elapsed_ms": round(bucket.elapsed_ms, 4),
            }
            if self.memory:
                row["peak_rss_bytes"] = bucket.peak_rss_bytes
                row["tracemalloc_peak_bytes"] = bucket.tracemalloc_peak_bytes
            rows.append(row)
        for name, bucket in self.phases.items():
            if name in KNOWN_PHASES:
                continue
            row = {"name": bucket.name, "elapsed_ms": round(bucket.elapsed_ms, 4)}
            if self.memory:
                row["peak_rss_bytes"] = bucket.peak_rss_bytes
                row["tracemalloc_peak_bytes"] = bucket.tracemalloc_peak_bytes
            rows.append(row)
        return rows


def peak_rss_bytes() -> int:
    """Current peak resident set size in bytes (Linux ``ru_maxrss`` is KiB)."""
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return int(usage)
    return int(usage) * 1024


@contextmanager
def record(*, memory: bool = False) -> Iterator[list[dict[str, Any]]]:
    """Collect phase rows for the enclosed work; empty list when unused.

    Yields a list that is filled on exit with the stable phase snapshot.
    """
    global _ENABLED
    session = _PhaseSession(memory=memory)
    token = _SESSION.set(session)
    previous = _ENABLED
    _ENABLED = True
    if memory:
        tracemalloc.start()
        session._tracemalloc_started = True
    out: list[dict[str, Any]] = []
    try:
        yield out
    finally:
        out[:] = session.snapshot()
        _ENABLED = previous
        _SESSION.reset(token)
        if session._tracemalloc_started and tracemalloc.is_tracing():
            tracemalloc.stop()
