import {
  ARRAY_PREVIEW_KIND,
  BOUND_FORM_KIND,
  COMPOSITION_PANELS,
  FORMULA_ISSUES_KIND,
  FUNCTION_REFERENCE_KIND,
  MANIFEST_VERSION,
  PANEL_MODULE_KIND,
  refuse,
  VIEW_COMPOSITION_KIND,
  type Binding,
  type BindingSource,
  type CompositionEntry,
  type CompositionPanel,
  type ModuleKind,
  type ModuleManifest,
  type Slot,
  type SlotValueType,
  type SourceKind,
} from './types.ts';

const BASE_MANIFEST_KEYS = new Set(['manifest_version', 'id', 'kind', 'title', 'slots', 'bindings']);
const COMPOSITION_MANIFEST_KEYS = new Set([...BASE_MANIFEST_KEYS, 'layout']);
const SLOT_KEYS = new Set(['value_type', 'required']);
const BINDING_KEYS = new Set(['source']);
const LAYOUT_ENTRY_KEYS = new Set(['module_id', 'panel']);
const SLOT_TYPES = new Set<SlotValueType>([
  'catalog_functions',
  'workbook_binding',
  'diagnostics',
  'array_preview',
  'text',
  'number',
  'boolean',
]);
const KINDS = new Set<ModuleKind>([
  FUNCTION_REFERENCE_KIND,
  BOUND_FORM_KIND,
  FORMULA_ISSUES_KIND,
  ARRAY_PREVIEW_KIND,
  VIEW_COMPOSITION_KIND,
]);
const PANEL_SET = new Set<CompositionPanel>(COMPOSITION_PANELS);
const ID_PATTERN = /^[a-z][a-z0-9-]*$/;
export const BINDING_NAME_PATTERN = /^[A-Za-z][A-Za-z0-9_]*$/;

const SOURCE_FOR_TYPE: Record<SlotValueType, ReadonlySet<SourceKind>> = {
  catalog_functions: new Set(['catalog.functions']),
  workbook_binding: new Set(['workbook.bindings.input', 'workbook.bindings.output']),
  diagnostics: new Set(['session.diagnostics']),
  array_preview: new Set(['session.array_result']),
  text: new Set(),
  number: new Set(),
  boolean: new Set(),
};

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function extraKeys(value: Record<string, unknown>, allowed: Set<string>, path: string) {
  for (const key of Object.keys(value)) {
    if (!allowed.has(key)) refuse('additional_property', path === '' ? key : `${path}.${key}`, `unknown property ${key}`);
  }
}

function parseSource(value: unknown, path: string): BindingSource {
  if (!isPlainObject(value)) refuse('invalid_manifest', path, 'source must be an object');
  const kind = value.kind;
  if (kind === 'catalog.functions') {
    extraKeys(value, new Set(['kind']), path);
    return { kind };
  }
  if (kind === 'workbook.bindings.input' || kind === 'workbook.bindings.output') {
    extraKeys(value, new Set(['kind', 'name']), path);
    if (typeof value.name !== 'string' || !BINDING_NAME_PATTERN.test(value.name)) {
      refuse('invalid_manifest', `${path}.name`, 'binding name must be an identifier');
    }
    return { kind, name: value.name };
  }
  if (kind === 'session.diagnostics' || kind === 'session.array_result') {
    extraKeys(value, new Set(['kind']), path);
    return { kind };
  }
  refuse('invalid_manifest', `${path}.kind`, `unknown source kind ${JSON.stringify(kind)}`);
}

function parseSlot(value: unknown, path: string): Slot {
  if (!isPlainObject(value)) refuse('invalid_manifest', path, 'slot must be an object');
  extraKeys(value, SLOT_KEYS, path);
  if (!SLOT_TYPES.has(value.value_type as SlotValueType)) {
    refuse('invalid_manifest', `${path}.value_type`, `unknown value_type ${JSON.stringify(value.value_type)}`);
  }
  if ('required' in value && typeof value.required !== 'boolean') {
    refuse('invalid_manifest', `${path}.required`, 'required must be a boolean');
  }
  return {
    value_type: value.value_type as SlotValueType,
    ...('required' in value ? { required: value.required as boolean } : {}),
  };
}

function parseBinding(value: unknown, path: string): Binding {
  if (!isPlainObject(value)) refuse('invalid_manifest', path, 'binding must be an object');
  extraKeys(value, BINDING_KEYS, path);
  return { source: parseSource(value.source, `${path}.source`) };
}

function parseSlotMap(value: unknown, path: string): Record<string, Slot> {
  if (!isPlainObject(value)) refuse('invalid_manifest', path, 'must be an object');
  const slots: Record<string, Slot> = Object.create(null);
  for (const [name, slot] of Object.entries(value)) {
    slots[name] = parseSlot(slot, `${path}.${name}`);
  }
  return slots;
}

function slotRequired(slot: Slot): boolean {
  return slot.required !== false;
}

function checkCorrespondence(manifest: ModuleManifest) {
  const slots = { ...manifest.slots.inputs, ...manifest.slots.outputs };
  for (const name of Object.keys(manifest.bindings)) {
    if (!Object.hasOwn(slots, name)) refuse('unknown_slot', `bindings.${name}`, `binding ${name} has no slot`);
  }
  for (const [name, slot] of Object.entries(slots)) {
    const binding = manifest.bindings[name];
    if (!binding) {
      if (slotRequired(slot)) refuse('unbound_slot', `slots.${name}`, `required slot ${name} has no binding`);
      continue;
    }
    const allowed = SOURCE_FOR_TYPE[slot.value_type];
    if (!allowed.has(binding.source.kind)) {
      refuse(
        'incompatible_binding',
        `bindings.${name}`,
        `${slot.value_type} slot cannot bind to ${binding.source.kind}`,
      );
    }
  }
}

function checkFunctionReference(manifest: ModuleManifest) {
  const inputNames = Object.keys(manifest.slots.inputs);
  const outputNames = Object.keys(manifest.slots.outputs);
  if (inputNames.length !== 1 || inputNames[0] !== 'functions' || outputNames.length !== 0) {
    refuse('invalid_manifest', 'slots', 'function-reference requires only input slot functions');
  }
  const slot = manifest.slots.inputs.functions;
  if (slot.value_type !== 'catalog_functions' || slot.required === false) {
    refuse('invalid_manifest', 'slots.inputs.functions', 'functions must be a required catalog_functions slot');
  }
  const source = manifest.bindings.functions?.source;
  if (source?.kind !== 'catalog.functions') {
    refuse('incompatible_binding', 'bindings.functions', 'function-reference must bind functions to catalog.functions');
  }
}

function checkBoundForm(manifest: ModuleManifest) {
  const overlap = Object.keys(manifest.slots.inputs).filter((name) => Object.hasOwn(manifest.slots.outputs, name));
  if (overlap.length > 0) {
    refuse('duplicate_slot', `slots.outputs.${overlap[0]}`, `binding ${overlap[0]} is declared as both input and output`);
  }
  for (const [name, slot] of Object.entries(manifest.slots.inputs)) {
    if (slot.value_type !== 'workbook_binding') {
      refuse('invalid_manifest', `slots.inputs.${name}`, 'bound-form input slots must be workbook_binding');
    }
    const source = manifest.bindings[name]?.source;
    if (source?.kind !== 'workbook.bindings.input' || source.name !== name) {
      refuse(
        'incompatible_binding',
        `bindings.${name}`,
        'bound-form input slots must bind to workbook.bindings.input with the same name',
      );
    }
  }
  for (const [name, slot] of Object.entries(manifest.slots.outputs)) {
    if (slot.value_type !== 'workbook_binding') {
      refuse('invalid_manifest', `slots.outputs.${name}`, 'bound-form output slots must be workbook_binding');
    }
    const source = manifest.bindings[name]?.source;
    if (source?.kind !== 'workbook.bindings.output' || source.name !== name) {
      refuse(
        'incompatible_binding',
        `bindings.${name}`,
        'bound-form output slots must bind to workbook.bindings.output with the same name',
      );
    }
  }
}

function checkFormulaIssues(manifest: ModuleManifest) {
  const inputNames = Object.keys(manifest.slots.inputs);
  const outputNames = Object.keys(manifest.slots.outputs);
  if (inputNames.length !== 1 || inputNames[0] !== 'diagnostics' || outputNames.length !== 0) {
    refuse('invalid_manifest', 'slots', 'formula-issues requires only input slot diagnostics');
  }
  const slot = manifest.slots.inputs.diagnostics;
  if (slot.value_type !== 'diagnostics' || slot.required === false) {
    refuse('invalid_manifest', 'slots.inputs.diagnostics', 'diagnostics must be a required diagnostics slot');
  }
  const source = manifest.bindings.diagnostics?.source;
  if (source?.kind !== 'session.diagnostics') {
    refuse(
      'incompatible_binding',
      'bindings.diagnostics',
      'formula-issues must bind diagnostics to session.diagnostics',
    );
  }
}

function checkArrayPreview(manifest: ModuleManifest) {
  const inputNames = Object.keys(manifest.slots.inputs);
  const outputNames = Object.keys(manifest.slots.outputs);
  if (inputNames.length !== 1 || inputNames[0] !== 'preview' || outputNames.length !== 0) {
    refuse('invalid_manifest', 'slots', 'array-preview requires only input slot preview');
  }
  const slot = manifest.slots.inputs.preview;
  if (slot.value_type !== 'array_preview' || slot.required === false) {
    refuse('invalid_manifest', 'slots.inputs.preview', 'preview must be a required array_preview slot');
  }
  const source = manifest.bindings.preview?.source;
  if (source?.kind !== 'session.array_result') {
    refuse(
      'incompatible_binding',
      'bindings.preview',
      'array-preview must bind preview to session.array_result',
    );
  }
}

function parseLayoutEntry(value: unknown, path: string): CompositionEntry {
  if (!isPlainObject(value)) refuse('invalid_manifest', path, 'layout entry must be an object');
  extraKeys(value, LAYOUT_ENTRY_KEYS, path);
  if (typeof value.module_id !== 'string' || !ID_PATTERN.test(value.module_id)) {
    refuse('invalid_manifest', `${path}.module_id`, 'module_id must be a kebab-case identifier');
  }
  if (typeof value.panel !== 'string' || !PANEL_SET.has(value.panel as CompositionPanel)) {
    refuse('invalid_manifest', `${path}.panel`, `unknown panel ${JSON.stringify(value.panel)}`);
  }
  return { module_id: value.module_id, panel: value.panel as CompositionPanel };
}

function checkViewComposition(manifest: ModuleManifest) {
  if (Object.keys(manifest.slots.inputs).length !== 0 || Object.keys(manifest.slots.outputs).length !== 0) {
    refuse('invalid_manifest', 'slots', 'view-composition must have empty slots');
  }
  if (Object.keys(manifest.bindings).length !== 0) {
    refuse('invalid_manifest', 'bindings', 'view-composition must have empty bindings');
  }
  const layout = manifest.layout;
  if (!Array.isArray(layout) || layout.length === 0) {
    refuse('invalid_manifest', 'layout', 'view-composition requires a non-empty layout');
  }
  const panels = new Set<CompositionPanel>();
  const modules = new Set<string>();
  for (const [index, entry] of layout.entries()) {
    const path = `layout.${index}`;
    if (panels.has(entry.panel)) {
      refuse('duplicate_panel', path, `panel ${entry.panel} appears more than once`);
    }
    if (modules.has(entry.module_id)) {
      refuse('duplicate_module', path, `module ${entry.module_id} appears more than once`);
    }
    panels.add(entry.panel);
    modules.add(entry.module_id);
    // Ensure the closed panel→kind table stays exhaustive for every entry.
    if (!Object.hasOwn(PANEL_MODULE_KIND, entry.panel)) {
      refuse('invalid_manifest', `${path}.panel`, `unknown panel ${entry.panel}`);
    }
  }
}

/**
 * Fail-closed parse of a module manifest. Matches
 * ``schemas/ui-module-manifest.v1.schema.json`` plus Spec 15 correspondence.
 * Twin of Python ``validate_ui_module_manifest``.
 */
export function parseManifest(value: unknown): ModuleManifest {
  if (!isPlainObject(value)) refuse('invalid_manifest', '', 'manifest must be an object');
  if (value.manifest_version !== MANIFEST_VERSION) {
    refuse('invalid_manifest', 'manifest_version', 'manifest_version must be 1');
  }
  if (typeof value.id !== 'string' || !ID_PATTERN.test(value.id)) {
    refuse('invalid_manifest', 'id', 'id must be a kebab-case identifier');
  }
  if (typeof value.kind !== 'string' || !KINDS.has(value.kind as ModuleKind)) {
    refuse('unknown_kind', 'kind', `unknown kind ${JSON.stringify(value.kind)}`);
  }
  const kind = value.kind as ModuleKind;
  const allowedKeys = kind === VIEW_COMPOSITION_KIND ? COMPOSITION_MANIFEST_KEYS : BASE_MANIFEST_KEYS;
  extraKeys(value, allowedKeys, '');
  if (typeof value.title !== 'string' || value.title.length === 0) {
    refuse('invalid_manifest', 'title', 'title must be a non-empty string');
  }
  if (!isPlainObject(value.slots)) refuse('invalid_manifest', 'slots', 'slots must be an object');
  extraKeys(value.slots, new Set(['inputs', 'outputs']), 'slots');
  if (!isPlainObject(value.bindings)) refuse('invalid_manifest', 'bindings', 'bindings must be an object');

  const bindings: Record<string, Binding> = Object.create(null);
  for (const [name, binding] of Object.entries(value.bindings)) {
    bindings[name] = parseBinding(binding, `bindings.${name}`);
  }

  const manifest: ModuleManifest = {
    manifest_version: MANIFEST_VERSION,
    id: value.id,
    kind,
    title: value.title,
    slots: {
      inputs: parseSlotMap(value.slots.inputs, 'slots.inputs'),
      outputs: parseSlotMap(value.slots.outputs, 'slots.outputs'),
    },
    bindings,
  };
  if (kind === VIEW_COMPOSITION_KIND) {
    if (!Array.isArray(value.layout)) {
      refuse('invalid_manifest', 'layout', 'view-composition requires layout');
    }
    manifest.layout = value.layout.map((entry, index) => parseLayoutEntry(entry, `layout.${index}`));
  }
  checkCorrespondence(manifest);
  if (kind === FUNCTION_REFERENCE_KIND) checkFunctionReference(manifest);
  if (kind === BOUND_FORM_KIND) checkBoundForm(manifest);
  if (kind === FORMULA_ISSUES_KIND) checkFormulaIssues(manifest);
  if (kind === ARRAY_PREVIEW_KIND) checkArrayPreview(manifest);
  if (kind === VIEW_COMPOSITION_KIND) checkViewComposition(manifest);
  return manifest;
}

/** Shared name with Python ``validate_ui_module_manifest``. */
export function validateManifest(value: unknown): ModuleManifest {
  return parseManifest(value);
}
