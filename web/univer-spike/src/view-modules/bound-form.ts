import {
  BOUND_FORM_KIND,
  BOUND_FORM_NOTE,
  MANIFEST_VERSION,
  ViewModuleError,
  type BoundFormField,
  type BoundFormModel,
  type BoundFormSource,
  type ModuleManifest,
  type ViewContext,
  type WorkbookBindingTarget,
  type WorkbookBindings,
} from './types.ts';
import { BINDING_NAME_PATTERN } from './validate.ts';

const NON_SLUG = /[^a-z0-9]+/g;
const ID_PATTERN = /^[a-z][a-z0-9-]*$/;

function refuse(code: string, path: string, message: string): never {
  throw new ViewModuleError(code, path, message);
}

function slug(value: string): string {
  const next = value.trim().toLowerCase().replace(NON_SLUG, '-').replace(/^-+|-+$/g, '');
  return ID_PATTERN.test(next) ? next : '';
}

function bindingNames(map: Record<string, unknown> | undefined, path: string): string[] {
  const names = Object.keys(map ?? {}).sort();
  for (const name of names) {
    if (!BINDING_NAME_PATTERN.test(name)) {
      refuse('invalid_manifest', `${path}.${name}`, 'binding name must be an identifier');
    }
  }
  return names;
}

/** Deterministic bound-form manifest from declared v1 workbook bindings only. */
export function generateBoundForm(source: BoundFormSource): ModuleManifest {
  const inputs = bindingNames(source.bindings?.inputs as Record<string, unknown> | undefined, 'bindings.inputs');
  const outputs = bindingNames(source.bindings?.outputs as Record<string, unknown> | undefined, 'bindings.outputs');
  const seen = new Set(inputs);
  for (const name of outputs) {
    if (seen.has(name)) {
      refuse('duplicate_slot', `bindings.outputs.${name}`, `binding ${name} is declared as both input and output`);
    }
  }
  const name = typeof source.metadata?.name === 'string' ? source.metadata.name : '';
  const idSlug = slug(name);
  const slotsInputs: ModuleManifest['slots']['inputs'] = {};
  const slotsOutputs: ModuleManifest['slots']['outputs'] = {};
  const bindings: ModuleManifest['bindings'] = {};
  for (const slotName of inputs) {
    slotsInputs[slotName] = { value_type: 'workbook_binding' };
    bindings[slotName] = { source: { kind: 'workbook.bindings.input', name: slotName } };
  }
  for (const slotName of outputs) {
    slotsOutputs[slotName] = { value_type: 'workbook_binding' };
    bindings[slotName] = { source: { kind: 'workbook.bindings.output', name: slotName } };
  }
  return {
    manifest_version: MANIFEST_VERSION,
    id: idSlug ? `${idSlug}-bound-form` : 'bound-form',
    kind: BOUND_FORM_KIND,
    title: name.trim() ? name.trim() : 'Bound form',
    slots: { inputs: slotsInputs, outputs: slotsOutputs },
    bindings,
  };
}

function requireTarget(
  map: Record<string, WorkbookBindingTarget>,
  name: string,
  role: 'input' | 'output',
): WorkbookBindingTarget {
  if (!Object.hasOwn(map, name)) {
    refuse('unknown_binding', `bindings.${name}`, `workbook has no ${role} binding ${name}`);
  }
  const target = map[name];
  if (!target || typeof target.sheet !== 'string' || typeof target.address !== 'string') {
    refuse('unknown_binding', `bindings.${name}`, `workbook has no ${role} binding ${name}`);
  }
  return target;
}

function ownObservation(
  map: Record<string, { value?: unknown; result?: unknown; origin?: string | null }> | undefined,
  name: string,
): { value?: unknown; result?: unknown; origin?: string | null } | undefined {
  // Prefer Object.hasOwn so inherited Object.prototype members
  // (constructor, toString, valueOf) are never treated as session values.
  if (!map || !Object.hasOwn(map, name)) return undefined;
  return map[name];
}

function fieldFromObservation(
  name: string,
  role: 'input' | 'output',
  target: WorkbookBindingTarget,
  observation: { value?: unknown; result?: unknown; origin?: string | null } | undefined,
): BoundFormField {
  const field: BoundFormField = {
    name,
    role,
    sheet: target.sheet,
    address: target.address,
    status: observation ? 'observed' : 'missing',
  };
  if (observation) {
    if (Object.hasOwn(observation, 'origin')) field.origin = observation.origin ?? null;
    field.value = role === 'output' ? observation.result : observation.value;
  }
  return field;
}

/** Layout over declared bindings. Values come from session observations; this does not calculate. */
export function buildBoundFormModel(manifest: ModuleManifest, context: ViewContext): BoundFormModel {
  const declared = context.workbook?.bindings;
  if (!declared) {
    refuse('missing_context', 'bindings', 'bound-form needs context.workbook.bindings');
  }
  const workbook: WorkbookBindings = declared;
  const observations = context.observations ?? {};
  const inputs: BoundFormField[] = [];
  for (const name of Object.keys(manifest.slots.inputs).sort()) {
    const target = requireTarget(workbook.inputs, name, 'input');
    inputs.push(fieldFromObservation(name, 'input', target, ownObservation(observations.inputs, name)));
  }
  const outputs: BoundFormField[] = [];
  for (const name of Object.keys(manifest.slots.outputs).sort()) {
    const target = requireTarget(workbook.outputs, name, 'output');
    outputs.push(fieldFromObservation(name, 'output', target, ownObservation(observations.outputs, name)));
  }
  return { title: manifest.title, note: BOUND_FORM_NOTE, inputs, outputs };
}

type El = <K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props?: Partial<HTMLElementTagNameMap[K]>,
  children?: (Node | string)[],
) => HTMLElementTagNameMap[K];

function displayObservation(value: unknown): string {
  if (value === undefined || value === null) return '';
  if (typeof value === 'object' && value !== null && 'error' in value) {
    const code = (value as { error?: unknown }).error;
    return typeof code === 'string' ? code : '';
  }
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/** Paint a bound form. Reuses panel-note; does not add shared shell classes. */
export function mountBoundForm(
  host: { note: { textContent: string | null }; list: Pick<HTMLElement, 'append'> },
  model: BoundFormModel,
  el: El,
): void {
  host.note.textContent = model.note;
  const paint = (label: string, fields: BoundFormField[]) => {
    const items = el('ul');
    host.list.append(el('section', {}, [el('h3', {}, [label]), items]));
    for (const field of fields) {
      const valueText = field.status === 'observed' ? displayObservation(field.value) : '';
      items.append(
        el('li', {}, [
          el('code', {}, [field.name]),
          el('p', { textContent: `Cell ${field.sheet}!${field.address}` }),
          el('p', {
            textContent: field.status === 'observed' ? `Value ${valueText}` : 'Value missing',
          }),
        ]),
      );
    }
  };
  paint('Inputs', model.inputs);
  paint('Outputs', model.outputs);
}
