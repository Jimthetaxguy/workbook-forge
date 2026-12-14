// Map declared bindings onto session snapshot / calculation values.
// Read-only observations for bound-form; never calculates or invents cells.
import type {
  BindingObservation,
  WorkbookBindingTarget,
  WorkbookBindings,
} from './types.ts';

type SnapshotSheet = {
  name: string;
  cells: Record<string, { value?: unknown; formula?: string }>;
};

function cellKey(target: WorkbookBindingTarget): string {
  return `${target.sheet}!${target.address}`;
}

function sheetCell(
  sheets: SnapshotSheet[],
  target: WorkbookBindingTarget,
): { value?: unknown; formula?: string } | undefined {
  const sheet = sheets.find((entry) => entry.name === target.sheet);
  if (!sheet || !Object.hasOwn(sheet.cells, target.address)) return undefined;
  return sheet.cells[target.address];
}

function inputObservation(
  target: WorkbookBindingTarget,
  sheets: SnapshotSheet[],
  values: Record<string, unknown>,
): BindingObservation | undefined {
  const key = cellKey(target);
  const cell = sheetCell(sheets, target);
  const calculated = Object.hasOwn(values, key) ? values[key] : undefined;
  if (!cell && calculated === undefined) return undefined;
  if (cell?.formula !== undefined) {
    return { value: calculated !== undefined ? calculated : null };
  }
  if (cell && Object.hasOwn(cell, 'value')) return { value: cell.value };
  if (calculated !== undefined) return { value: calculated };
  return undefined;
}

function outputObservation(
  target: WorkbookBindingTarget,
  sheets: SnapshotSheet[],
  values: Record<string, unknown>,
): BindingObservation | undefined {
  const key = cellKey(target);
  if (Object.hasOwn(values, key)) return { result: values[key] };
  const cell = sheetCell(sheets, target);
  if (!cell) return undefined;
  if (cell.formula !== undefined) return { result: null };
  if (Object.hasOwn(cell, 'value')) return { result: cell.value };
  return undefined;
}

/** Build bound-form observations from a session snapshot and calculate map. */
export function observationsFromSession(
  bindings: WorkbookBindings,
  sheets: SnapshotSheet[],
  values: Record<string, unknown>,
): {
  inputs: Record<string, BindingObservation>;
  outputs: Record<string, BindingObservation>;
} {
  const inputs: Record<string, BindingObservation> = Object.create(null);
  const outputs: Record<string, BindingObservation> = Object.create(null);
  for (const [name, target] of Object.entries(bindings.inputs)) {
    const observation = inputObservation(target, sheets, values);
    if (observation) inputs[name] = observation;
  }
  for (const [name, target] of Object.entries(bindings.outputs)) {
    const observation = outputObservation(target, sheets, values);
    if (observation) outputs[name] = observation;
  }
  return { inputs, outputs };
}
