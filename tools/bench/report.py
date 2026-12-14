"""Machine-readable and self-contained HTML reports for tools.bench."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any


def _phase_rows(results: list[dict[str, Any]]) -> str:
    rows = []
    for item in results:
        detail = item.get("detail") or {}
        phase_name = detail.get("phase")
        phases = detail.get("phases")
        if phase_name:
            mem = ""
            if detail.get("peak_rss_bytes"):
                mem = f" rss={detail['peak_rss_bytes']}"
            if detail.get("tracemalloc_peak_bytes"):
                mem += f" tm={detail['tracemalloc_peak_bytes']}"
            rows.append(
                "<tr><td>{suite}</td><td>{name}</td><td>{phase}</td>"
                "<td>{median}</td><td>{spread}</td><td>{mem}</td></tr>".format(
                    suite=html.escape(str(item.get("suite", ""))),
                    name=html.escape(str(item.get("name", ""))),
                    phase=html.escape(str(phase_name)),
                    median=html.escape(str(item.get("median_ms", ""))),
                    spread=html.escape(str(item.get("spread_ms", ""))),
                    mem=html.escape(mem.strip()),
                )
            )
        elif isinstance(phases, list) and phases:
            for phase in phases:
                mem = ""
                if phase.get("peak_rss_bytes"):
                    mem = f" rss={phase['peak_rss_bytes']}"
                if phase.get("tracemalloc_peak_bytes"):
                    mem += f" tm={phase['tracemalloc_peak_bytes']}"
                rows.append(
                    "<tr><td>{suite}</td><td>{name}</td><td>{phase}</td>"
                    "<td>{median}</td><td></td><td>{mem}</td></tr>".format(
                        suite=html.escape(str(item.get("suite", ""))),
                        name=html.escape(str(item.get("name", ""))),
                        phase=html.escape(str(phase.get("name", ""))),
                        median=html.escape(str(phase.get("elapsed_ms", ""))),
                        mem=html.escape(mem.strip()),
                    )
                )
    if not rows:
        return "<p>No phase breakdown in this run.</p>"
    return (
        "<table><thead><tr><th>Suite</th><th>Measurement</th><th>Phase</th>"
        "<th>Median/ms</th><th>Spread</th><th>Memory</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


def render_html(payload: dict[str, Any], comparison: dict[str, Any] | None = None) -> str:
    context = payload.get("context", {})
    results = payload.get("results", [])
    rows = []
    for item in results:
        status = "skip" if item.get("skipped") else ("ok" if item.get("ok") else "fail")
        rows.append(
            "<tr class='{status}'><td>{suite}</td><td>{name}</td>"
            "<td>{median}</td><td>{spread}</td><td>{unit}</td><td>{status}</td>"
            "<td>{detail}</td></tr>".format(
                status=status,
                suite=html.escape(str(item.get("suite", ""))),
                name=html.escape(str(item.get("name", ""))),
                median=html.escape(str(item.get("median_ms", ""))),
                spread=html.escape(str(item.get("spread_ms", ""))),
                unit=html.escape(str(item.get("unit", "ms"))),
                detail=html.escape(
                    item.get("skip_reason")
                    or json.dumps(item.get("detail") or {}, sort_keys=True)[:240]
                ),
            )
        )
    comparison_block = ""
    if comparison:
        reg = comparison.get("regressions") or []
        noisy = comparison.get("noisy") or []
        comparison_block = (
            "<h2>Comparison</h2>"
            f"<p>Threshold: {html.escape(str(comparison.get('threshold')))} "
            f"| MAD factor: {html.escape(str(comparison.get('mad_factor')))} "
            f"| regressions: {len(reg)} | noisy: {len(noisy)} "
            f"| ok: {comparison.get('ok')}</p>"
            "<ul>"
            + "".join(
                f"<li>{html.escape(r['name'])}: {r['delta_pct']}% "
                f"({r['baseline_median']} → {r['candidate_median']}; "
                f"noise floor {r.get('noise_floor')})</li>"
                for r in reg
            )
            + ("<li>None</li>" if not reg else "")
            + "</ul>"
        )
        if noisy:
            comparison_block += (
                "<h3>Above threshold but within MAD noise</h3><ul>"
                + "".join(
                    f"<li>{html.escape(r['name'])}: {r['delta_pct']}% "
                    f"(abs Δ {r.get('abs_delta')} ≤ floor {r.get('noise_floor')})</li>"
                    for r in noisy
                )
                + "</ul>"
            )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>Workbook Forge benchmark report</title>
<style>
body {{ font-family: ui-sans-serif, system-ui, sans-serif; margin: 2rem; color: #122; }}
table {{ border-collapse: collapse; width: 100%; font-size: 0.92rem; }}
th, td {{ border: 1px solid #ccd; padding: 0.35rem 0.5rem; text-align: left; vertical-align: top; }}
th {{ background: #eef3f8; }}
tr.fail {{ background: #ffe8e5; }}
tr.skip {{ background: #f4f4f4; color: #555; }}
code {{ background: #f2f5f8; padding: 0.1rem 0.25rem; }}
.meta {{ display: grid; grid-template-columns: max-content 1fr; gap: 0.25rem 1rem; margin-bottom: 1.5rem; }}
</style>
</head>
<body>
<h1>Workbook Forge benchmark report</h1>
<div class="meta">
<div>Commit</div><div><code>{html.escape(str(context.get("commit", "")))}</code></div>
<div>CPU</div><div>{html.escape(str(context.get("cpu", "")))}</div>
<div>Python</div><div>{html.escape(str(context.get("python", "")))}</div>
<div>Rustc</div><div>{html.escape(str(context.get("rustc", "")))}</div>
<div>Note</div><div>{html.escape(str(context.get("note", "")))}</div>
</div>
{comparison_block}
<h2>Phase breakdown</h2>
{_phase_rows(results)}
<h2>Results</h2>
<table>
<thead><tr><th>Suite</th><th>Name</th><th>Median</th><th>Spread</th><th>Unit</th><th>Status</th><th>Detail</th></tr></thead>
<tbody>
{''.join(rows)}
</tbody>
</table>
</body>
</html>
"""


def write_html(path: Path, payload: dict[str, Any], comparison: dict[str, Any] | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html(payload, comparison), encoding="utf-8")
    return path
