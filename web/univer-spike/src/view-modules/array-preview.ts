// array-preview kind: session.array_result → Array result panel (spec 15).
// Values are observations from the session; this does not calculate or spill.
import { formatObservationValue, setEmptyState, type El } from './dom.ts';
import { ARRAY_PREVIEW_EMPTY, ARRAY_PREVIEW_SPILL_NOTE, ARRAY_PREVIEW_TABLE_LABEL } from './labels.ts';
import {
  ARRAY_PREVIEW_KIND,
  refuse,
  type ArrayPreviewCell,
  type ArrayPreviewModel,
  type ModuleManifest,
  type SessionArrayResult,
  type ViewContext,
} from './types.ts';

/** Display clip only; does not invent cells beyond the observation. */
export const ARRAY_PREVIEW_MAX = { rows: 200, columns: 50 } as const;

function rowCount(rows: ArrayPreviewCell[][]): number {
  return rows.length;
}

function columnCount(rows: ArrayPreviewCell[][]): number {
  let max = 0;
  for (const row of rows) {
    if (row.length > max) max = row.length;
  }
  return max;
}

function clipRows(rows: ArrayPreviewCell[][], maxRows: number, maxColumns: number): ArrayPreviewCell[][] {
  return rows.slice(0, maxRows).map((row) => row.slice(0, maxColumns));
}

function buildNote(address: string, rows: number, columns: number, clipped: boolean): string {
  const rowWord = rows === 1 ? 'row' : 'rows';
  const colWord = columns === 1 ? 'column' : 'columns';
  let note =
    `The formula in ${address} returns ${rows} ${rowWord} by ${columns} ${colWord}. ` + ARRAY_PREVIEW_SPILL_NOTE;
  if (clipped) {
    note += ` Showing the first ${Math.min(rows, ARRAY_PREVIEW_MAX.rows)} rows and ${Math.min(columns, ARRAY_PREVIEW_MAX.columns)} columns.`;
  }
  return note;
}

function normalizeObservation(value: SessionArrayResult): SessionArrayResult {
  if (typeof value.address !== 'string' || value.address.length === 0) {
    refuse('missing_context', 'arrayResult.address', 'array-preview needs a cell address');
  }
  if (!Array.isArray(value.rows)) {
    refuse('missing_context', 'arrayResult.rows', 'array-preview needs observation rows');
  }
  return value;
}

/** Layout over a session array-result observation. Does not calculate or spill. */
export function buildArrayPreviewModel(manifest: ModuleManifest, context: ViewContext): ArrayPreviewModel {
  if (!Object.hasOwn(context, 'arrayResult')) {
    refuse('missing_context', 'arrayResult', 'array-preview needs context.arrayResult');
  }
  const observation = context.arrayResult;
  if (observation === null) {
    return {
      title: manifest.title,
      note: '',
      chipLabel: '',
      address: '',
      rows: 0,
      columns: 0,
      clipped: false,
      cells: [],
    };
  }
  if (!observation || typeof observation !== 'object') {
    refuse('missing_context', 'arrayResult', 'array-preview needs context.arrayResult');
  }
  const source = normalizeObservation(observation);
  const rows = rowCount(source.rows);
  const columns = columnCount(source.rows);
  const clipped = rows > ARRAY_PREVIEW_MAX.rows || columns > ARRAY_PREVIEW_MAX.columns;
  return {
    title: manifest.title,
    note: buildNote(source.address, rows, columns, clipped),
    chipLabel: `Array result: ${rows} by ${columns}`,
    address: source.address,
    rows,
    columns,
    clipped,
    cells: clipRows(source.rows, ARRAY_PREVIEW_MAX.rows, ARRAY_PREVIEW_MAX.columns),
  };
}

function cellNode(el: El, value: ArrayPreviewCell): HTMLTableCellElement {
  if (value === null) return el('td', { className: 'blank' });
  if (typeof value === 'number') return el('td', { className: 'num', textContent: String(value) });
  const text = formatObservationValue(value);
  return el('td', { textContent: text });
}

/**
 * Paint Array result. Keeps `#array-note` / `#array-table` / `.array-table`
 * for Playwright; also emits `vm-array-table`. Empty uses `#array-result-empty`.
 */
export function mountArrayPreview(
  host: {
    note: { textContent: string | null };
    table: Pick<HTMLElement, 'replaceChildren' | 'setAttribute'> & { hidden?: boolean };
    scroll?: { hidden: boolean };
    empty: { hidden: boolean; textContent: string | null };
  },
  model: ArrayPreviewModel,
  el: El,
): void {
  host.note.textContent = model.note;
  const empty = model.rows === 0 || model.cells.length === 0;
  setEmptyState(host.empty, ARRAY_PREVIEW_EMPTY, empty);
  if (host.scroll) host.scroll.hidden = empty;
  host.table.hidden = empty;
  const label =
    empty || !model.address
      ? model.title || ARRAY_PREVIEW_TABLE_LABEL
      : `${model.title || ARRAY_PREVIEW_TABLE_LABEL}: ${model.address}, ${model.rows} by ${model.columns}`;
  host.table.setAttribute('aria-label', label);
  host.table.replaceChildren(
    ...model.cells.map((row) =>
      el(
        'tr',
        {},
        Array.from({ length: Math.min(model.columns, ARRAY_PREVIEW_MAX.columns) }, (_, c) =>
          cellNode(el, row[c] ?? null),
        ),
      ),
    ),
  );
}

export { ARRAY_PREVIEW_KIND };
