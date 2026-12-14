#!/usr/bin/env node
/**
 * One-shot WASM open/calc/describe/page probe for tools.bench suite `wasm`.
 * Expected values come from the accounting-corpus sidecar, never from engines.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const pkgUrl = pathToFileURL(path.join(root, 'web/forge-engine/pkg/workbook_forge.js')).href;
const { initSync, openXlsx } = await import(pkgUrl);
const wasmBytes = readFileSync(path.join(root, 'web/forge-engine/pkg/workbook_forge_bg.wasm'));

const xlsxPath = process.env.WF_WASM_XLSX;
const sidecarPath = process.env.WF_WASM_SIDECAR;
if (!xlsxPath || !sidecarPath) {
  console.error('WF_WASM_XLSX and WF_WASM_SIDECAR are required');
  process.exit(2);
}

const t0 = performance.now();
initSync({ module: wasmBytes });
const init_ms = performance.now() - t0;

const bytes = new Uint8Array(readFileSync(xlsxPath));
const t1 = performance.now();
const workbook = openXlsx(bytes);
const open_ms = performance.now() - t1;

const t2 = performance.now();
const calcText = workbook.calculateJson();
const calc_ms = performance.now() - t2;
const calc = JSON.parse(calcText);

const describeText = workbook.describeJson();
const pageText = workbook.snapshotPageJson(0, 40);
let snapshot_bytes = null;
try {
  snapshot_bytes = workbook.snapshotJson().length;
} catch (error) {
  snapshot_bytes = `error:${error}`;
}

const sidecar = JSON.parse(readFileSync(sidecarPath, 'utf8'));
const expected = sidecar.expected || {};
const mismatches = [];
let checked = 0;
for (const [key, want] of Object.entries(expected)) {
  if (checked >= 50) break;
  const got = calc.values?.[key];
  checked += 1;
  if (typeof want === 'number' && typeof got === 'number') {
    // Binary64 trial-balance residuals can be ~1e-8 off exact zero; accept
    // a small absolute band plus relative tolerance (never engine-derived).
    const tol = Math.max(1e-6, 1e-9 * Math.max(1, Math.abs(want)));
    if (Math.abs(got - want) > tol) {
      mismatches.push({ key, want, got });
    }
  } else if (got !== want) {
    mismatches.push({ key, want, got });
  }
}

const heap = typeof process.memoryUsage === 'function' ? process.memoryUsage().heapUsed / (1024 * 1024) : null;

console.log(
  JSON.stringify({
    ok: mismatches.length === 0,
    init_ms,
    open_ms,
    calc_ms,
    describe_bytes: describeText.length,
    page_bytes: pageText.length,
    snapshot_bytes,
    parity_checked: checked,
    parity_mismatches: mismatches.length,
    mismatch_sample: mismatches.slice(0, 5),
    peak_js_heap_mb: heap,
  }),
);

workbook.free();
