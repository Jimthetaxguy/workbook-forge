"""Lookup / criteria microbench over large vectors (evaluate path).

Measures shared pass-level range cache + exact-match index wins for many
exact VLOOKUP / XLOOKUP / SUMIF calls against the same 50k–100k row table.
Expectations come from fixture arithmetic, never from either engine.
"""

from __future__ import annotations

import time

from tools.bench.harness import TimedResult, summarize


def _build_env(rows: int, accounts: int) -> tuple[dict[str, object], dict[str, float], list[tuple[str, float]]]:
    env: dict[str, object] = {}
    sums = {f"A{a}": 0.0 for a in range(accounts)}
    probes: list[tuple[str, float]] = []
    for index in range(1, rows + 1):
        key = f"K{index}"
        amount = float((index % 97) + 1)
        account = f"A{(index - 1) % accounts}"
        env[f"t!A{index}"] = key
        env[f"t!B{index}"] = amount
        env[f"t!C{index}"] = account
        sums[account] += amount
        if index == 1 or index == rows // 2 or index == rows:
            probes.append((key, amount))
    return env, sums, probes


def _run_python(rows: int, accounts: int, *, enabled: bool) -> dict[str, float | bool]:
    from workbook_forge import evaluate_result
    from workbook_forge.lookup_index import LookupCaches

    env, sums, probes = _build_env(rows, accounts)
    caches = LookupCaches(enabled=enabled)
    start = time.perf_counter()
    ok = True
    for key, expected in probes:
        env["s!A1"] = key
        got = evaluate_result(
            f"=VLOOKUP(A1,T!A1:B{rows},2,FALSE)", env, "S", lookup_caches=caches
        )
        ok = ok and got == expected
        got = evaluate_result(
            f"=XLOOKUP(A1,T!A1:A{rows},T!B1:B{rows})", env, "S", lookup_caches=caches
        )
        ok = ok and got == expected
    for account, expected in sums.items():
        env["s!A1"] = account
        got = evaluate_result(
            f"=SUMIF(T!C1:C{rows},A1,T!B1:B{rows})", env, "S", lookup_caches=caches
        )
        ok = ok and isinstance(got, (int, float)) and abs(float(got) - expected) < 1e-6
        count_expected = float(sum(1 for i in range(1, rows + 1) if env[f"t!C{i}"] == account))
        got = evaluate_result(
            f"=COUNTIFS(T!C1:C{rows},A1)", env, "S", lookup_caches=caches
        )
        ok = ok and got == count_expected
    elapsed = (time.perf_counter() - start) * 1000
    return {"ms": elapsed, "ok": ok}


def run(
    *,
    fixture_dir,  # noqa: ARG001 — suite interface parity
    warmup: int,
    repeats: int,
    smoke: bool = False,
) -> list[TimedResult]:
    rows = 200 if smoke else 50_000
    accounts = 5 if smoke else 25
    results: list[TimedResult] = []
    for enabled, label in ((False, "unindexed"), (True, "indexed")):
        for _ in range(max(0, warmup)):
            _run_python(rows, accounts, enabled=enabled)
        samples: list[float] = []
        ok = True
        for _ in range(max(1, repeats)):
            payload = _run_python(rows, accounts, enabled=enabled)
            samples.append(float(payload["ms"]))
            ok = ok and bool(payload["ok"])
        results.append(
            summarize(
                f"lookup-{rows}.{label}.python",
                "lookup",
                samples,
                ok=ok,
                detail={"rows": rows, "accounts": accounts, "indexed": enabled},
            )
        )
    return results
