// Resolve a BoundFormSource for Formula Lab without extending the browser
// command API. Bindings come from a companion v1 workbook document (or empty).
import type { BoundFormSource, WorkbookBindings } from './types.ts';

const EMPTY_BINDINGS: WorkbookBindings = { inputs: {}, outputs: {} };

/** Normalize optional companion maps into the view-module bindings shape. */
export function asWorkbookBindings(source: BoundFormSource | null | undefined): WorkbookBindings {
  const inputs = source?.bindings?.inputs ?? {};
  const outputs = source?.bindings?.outputs ?? {};
  const next: WorkbookBindings = { inputs: {}, outputs: {} };
  for (const [name, target] of Object.entries(inputs)) {
    if (target && typeof target === 'object' && 'sheet' in target && 'address' in target) {
      const sheet = (target as { sheet: unknown }).sheet;
      const address = (target as { address: unknown }).address;
      if (typeof sheet === 'string' && typeof address === 'string') {
        next.inputs[name] = { sheet, address };
      }
    }
  }
  for (const [name, target] of Object.entries(outputs)) {
    if (target && typeof target === 'object' && 'sheet' in target && 'address' in target) {
      const sheet = (target as { sheet: unknown }).sheet;
      const address = (target as { address: unknown }).address;
      if (typeof sheet === 'string' && typeof address === 'string') {
        next.outputs[name] = { sheet, address };
      }
    }
  }
  return next;
}

/** Empty companion used for blank / unbound samples (chain, New workbook). */
export function emptyBoundFormSource(name = 'Bound form'): BoundFormSource {
  return {
    metadata: { name },
    bindings: { inputs: { ...EMPTY_BINDINGS.inputs }, outputs: { ...EMPTY_BINDINGS.outputs } },
  };
}

/**
 * Pick a companion for an opened file name. Known operating-scenario exports
 * reuse the committed v1 workbook document's bindings; everything else is empty.
 */
export function companionForWorkbookName(
  fileName: string,
  known: BoundFormSource | null,
): BoundFormSource {
  if (known && /operating-scenario/i.test(fileName)) return known;
  const base = fileName.replace(/\.xlsx$/i, '').trim();
  return emptyBoundFormSource(base || 'Bound form');
}
