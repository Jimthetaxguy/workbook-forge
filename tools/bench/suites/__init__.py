"""Benchmark suite runners."""

from __future__ import annotations

from tools.bench.suites import (
    agent_context,
    calc,
    journey,
    lookup,
    memory,
    phases,
    scale,
    wasm_runtime,
    xml_parse,
    xlsx_read,
    xlsx_write,
)

SUITE_RUNNERS = {
    "xml": xml_parse.run,
    "xlsx-read": xlsx_read.run,
    "xlsx-write": xlsx_write.run,
    "calc": calc.run,
    "lookup": lookup.run,
    "journey": journey.run,
    "memory": memory.run,
    "phases": phases.run,
    "agent-context": agent_context.run,
    "wasm": wasm_runtime.run,
    "scale": scale.run,
}

__all__ = ["SUITE_RUNNERS"]
