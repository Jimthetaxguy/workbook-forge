// Companion types for proposed spec 15 (UI module manifests).
// Formula Lab prototype only; not a host API and not the workbook contract.

export const MANIFEST_VERSION = 1;
export const FUNCTION_REFERENCE_KIND = 'function-reference';

export type ModuleKind = typeof FUNCTION_REFERENCE_KIND;

export type SlotValueType =
  | 'catalog_functions'
  | 'workbook_binding'
  | 'diagnostics'
  | 'array_preview'
  | 'text'
  | 'number'
  | 'boolean';

export type SourceKind =
  | 'catalog.functions'
  | 'workbook.bindings.input'
  | 'workbook.bindings.output'
  | 'session.diagnostics'
  | 'session.array_result';

export type BindingSource =
  | { kind: 'catalog.functions' }
  | { kind: 'workbook.bindings.input'; name: string }
  | { kind: 'workbook.bindings.output'; name: string }
  | { kind: 'session.diagnostics' }
  | { kind: 'session.array_result' };

export type Slot = {
  value_type: SlotValueType;
  required?: boolean;
};

export type Binding = {
  source: BindingSource;
};

export type ModuleManifest = {
  manifest_version: typeof MANIFEST_VERSION;
  id: string;
  kind: ModuleKind;
  title: string;
  slots: {
    inputs: Record<string, Slot>;
    outputs: Record<string, Slot>;
  };
  bindings: Record<string, Binding>;
};

export type CatalogFunction = {
  name: string;
  category: string;
  min: number;
  max: number | null;
};

export type FunctionCatalog = {
  inventoried: number;
  functions: CatalogFunction[];
};

export type FunctionNote = {
  args: string;
  summary: string;
  limit?: string;
};

export type ViewContext = {
  catalog?: FunctionCatalog;
  notes?: Record<string, FunctionNote>;
  categoryLabels?: readonly (readonly [string, string])[];
};

export type FunctionReferenceItem = {
  name: string;
  args: string;
  summary: string;
  limit?: string;
  searchText: string;
};

export type FunctionReferenceGroup = {
  id: string;
  label: string;
  items: FunctionReferenceItem[];
};

export type FunctionReferenceModel = {
  title: string;
  coverage: string;
  groups: FunctionReferenceGroup[];
};

export type RenderedModule = {
  kind: typeof FUNCTION_REFERENCE_KIND;
  manifest: ModuleManifest;
  model: FunctionReferenceModel;
};

export type FunctionReferenceEntry = {
  item: { hidden: boolean };
  group: { hidden: boolean };
  text: string;
};

export class ViewModuleError extends Error {
  readonly code: string;
  readonly path: string;

  constructor(code: string, path: string, message: string) {
    super(message);
    this.name = 'ViewModuleError';
    this.code = code;
    this.path = path;
  }
}
