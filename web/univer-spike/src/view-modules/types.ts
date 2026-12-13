// Companion types for proposed spec 15 (UI module manifests).
// Formula Lab prototype only; not a host API and not the workbook contract.

export const MANIFEST_VERSION = 1;
export const FUNCTION_REFERENCE_KIND = 'function-reference';
export const BOUND_FORM_KIND = 'bound-form';
export const BOUND_FORM_NOTE =
  "This form lists the workbook's declared input and output bindings. Values come from the session; the view does not calculate.";

export type ModuleKind = typeof FUNCTION_REFERENCE_KIND | typeof BOUND_FORM_KIND;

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

export type WorkbookBindingTarget = {
  sheet: string;
  address: string;
};

export type WorkbookBindings = {
  inputs: Record<string, WorkbookBindingTarget>;
  outputs: Record<string, WorkbookBindingTarget>;
};

export type BindingObservation = {
  value?: unknown;
  result?: unknown;
  origin?: string | null;
};

export type ViewContext = {
  catalog?: FunctionCatalog;
  notes?: Record<string, FunctionNote>;
  categoryLabels?: readonly (readonly [string, string])[];
  workbook?: { bindings: WorkbookBindings };
  observations?: {
    inputs?: Record<string, BindingObservation>;
    outputs?: Record<string, BindingObservation>;
  };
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

export type BoundFormFieldStatus = 'observed' | 'missing';

export type BoundFormField = {
  name: string;
  role: 'input' | 'output';
  sheet: string;
  address: string;
  status: BoundFormFieldStatus;
  origin?: string | null;
  value?: unknown;
};

export type BoundFormModel = {
  title: string;
  note: string;
  inputs: BoundFormField[];
  outputs: BoundFormField[];
};

export type RenderedModule =
  | {
      kind: typeof FUNCTION_REFERENCE_KIND;
      manifest: ModuleManifest;
      model: FunctionReferenceModel;
    }
  | {
      kind: typeof BOUND_FORM_KIND;
      manifest: ModuleManifest;
      model: BoundFormModel;
    };

export type FunctionReferenceEntry = {
  item: HTMLElement;
  group: HTMLElement;
  text: string;
};

export type BoundFormSource = {
  metadata?: { name?: string };
  bindings?: {
    inputs?: Record<string, WorkbookBindingTarget | unknown>;
    outputs?: Record<string, WorkbookBindingTarget | unknown>;
  };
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
