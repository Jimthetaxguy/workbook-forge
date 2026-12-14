"""Agent-facing context size measurements on the accounting corpus."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tools.accounting_corpus.generate import generate_fixture
from tools.bench.harness import TimedResult, measure, skipped, summarize

SUITE = "agent-context"


def _load_canonical(document_path: Path):
    from workbook_forge.convert import to_canonical

    doc = json.loads(document_path.read_text(encoding="utf-8"))
    workbook, _conversion = to_canonical(doc)
    return workbook


def _bytes_and_tokens(payload: Any) -> tuple[int, int]:
    if isinstance(payload, str):
        raw = payload.encode("utf-8")
    else:
        raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(
            "utf-8"
        )
    return len(raw), len(raw) // 4


def run(
    *,
    fixture_dir: Path,
    warmup: int = 1,
    repeats: int = 5,
    smoke: bool = False,
    **_kwargs: Any,
) -> list[TimedResult]:
    from workbook_forge.intake import summarize as intake_summarize
    from workbook_forge.views import (
        cell_map,
        describe_model,
        insights,
        markdown_scan,
        value_diff,
    )

    results: list[TimedResult] = []
    presets = ("1k",) if smoke else ("10k", "100k")
    corpus_dir = fixture_dir / "accounting_corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)

    for preset in presets:
        try:
            generate_fixture(
                "trial_balance",
                preset,
                corpus_dir,
                seed=1,
                export_xlsx=False,
            )
        except Exception as error:  # noqa: BLE001 - report as skipped measurement
            results.append(skipped(f"corpus-{preset}", SUITE, f"generate failed: {error}"))
            continue
        document = corpus_dir / f"trial_balance_{preset}.document.json"
        try:
            workbook = _load_canonical(document)
        except Exception as error:  # noqa: BLE001
            results.append(skipped(f"load-{preset}", SUITE, f"load failed: {error}"))
            continue

        samples = {
            "summarize": intake_summarize(workbook),
            "insights": insights(workbook),
            "describe_model": describe_model(workbook),
            "markdown_scan_full": markdown_scan(workbook),
            "cell_map_full": cell_map(workbook),
            "markdown_scan_page40": markdown_scan(workbook, limit=40),
            "cell_map_page40": cell_map(workbook, limit=40),
            "model_to_json": workbook.to_json(),
            "value_diff_self": value_diff(workbook, workbook),
        }
        for name, payload in samples.items():
            size_bytes, tokens = _bytes_and_tokens(payload)

            def _noop(payload=payload):
                return payload

            timed, _ = measure(_noop, warmup=0, repeats=1)
            results.append(
                summarize(
                    f"{preset}.{name}",
                    SUITE,
                    timed,
                    detail={
                        "bytes": size_bytes,
                        "approx_tokens": tokens,
                        "preset": preset,
                        "unit_note": "median_ms is serialization/identity only; bytes/approx_tokens are the agent cost",
                    },
                )
            )
            # Replace elapsed with a synthetic size metric row for compare-friendly tables.
            results[-1].unit = "bytes"
            results[-1].elapsed_ms = [float(size_bytes)]
            results[-1].median_ms = float(size_bytes)
            results[-1].spread_ms = 0.0

        # Wall time for building the paged map (useful vs full dump).
        for label, fn in (
            (f"{preset}.cell_map_full.build_ms", lambda: cell_map(workbook)),
            (f"{preset}.cell_map_page40.build_ms", lambda: cell_map(workbook, limit=40)),
            (f"{preset}.insights.build_ms", lambda: insights(workbook)),
        ):
            samples_ms, _ = measure(fn, warmup=warmup, repeats=repeats)
            results.append(summarize(label, SUITE, samples_ms))

    return results
