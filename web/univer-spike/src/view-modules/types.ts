// Companion types for proposed spec 15 (UI module manifests).
// Formula Lab prototype only; not a host API and not the workbook contract.

export { BOUND_FORM_NOTE } from './labels.ts';

export const MANIFEST_VERSION = 1;
export const FUNCTION_REFERENCE_KIND = 'function-reference';
export const BOUND_FORM_KIND = 'bound-form';
export const FORMULA_ISSUES_KIND = 'formula-issues';
export const ARRAY_PREVIEW_KIND = 'array-preview';
export const VIEW_COMPOSITION_KIND = 'view-composition';

export type ModuleKind =
  | typeof FUNCTION_REFERENCE_KIND
  | typeof BOUND_FORM_KIND
  | typeof FORMULA_ISSUES_KIND
  | typeof ARRAY_PREVIEW_KIND
  | typeof VIEW_COMPOSITION_KIND;

/** Formula Lab chrome panel keys a composition may fill. Closed enum. */
export type CompositionPanel = 'functions' | 'bindings' | 'issues' | 'array';

export type CompositionEntry = {
  module_id: string;
  panel: CompositionPanel;
};

/** Which registered panel kind may mount into each chrome slot. */
export const PANEL_MODULE_KIND: Record<CompositionPanel, Exclude<ModuleKind, typeof VIEW_COMPOSITION_KIND>> = {
  functions: FUNCTION_REFERENCE_KIND,
  bindings: BOUND_FORM_KIND,
  issues: FORMULA_ISSUES_KIND,
  array: ARRAY_PREVIEW_KIND,
};

export const COMPOSITION_PANELS = Object.keys(PANEL_MODULE_KIND) as CompositionPanel[];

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
  /** Only for view-composition: ordered chrome layout. */
  layout?: CompositionEntry[];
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

/** One calculation diagnostic from the session report. Observation only. */
export type SessionDiagnostic = {
  code?: string;
  message?: string;
  sheet?: string;
  address?: string;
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
  /** Session diagnostics for formula-issues. Missing means missing_context. */
  diagnostics?: SessionDiagnostic[];
  /**
   * Session array-result observation for array-preview.
   * Missing key → missing_context; null → no preview for the current selection.
   */
  arrayResult?: SessionArrayResult | null;
  /**
   * Optional registry of module manifests for view-composition correspondence.
   * When present, every layout module_id must resolve and match the panel kind.
   */
  modules?: Record<string, ModuleManifest>;
};

/** One cell in a session array-result observation. */
export type ArrayPreviewCell = number | string | boolean | { error: string } | null;

/** Observed multi-cell formula result. Not worksheet spill placement. */
export type SessionArrayResult = {
  address: string;
  rows: ArrayPreviewCell[][];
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

export type FormulaIssueItem = {
  sheet?: string;
  address?: string;
  code?: string;
  message: string;
  /** Sheet!A1 or sheet-only location shown in the list. */
  location: string;
};

export type FormulaIssuesModel = {
  title: string;
  note: string;
  issues: FormulaIssueItem[];
};

export type ArrayPreviewModel = {
  title: string;
  note: string;
  chipLabel: string;
  address: string;
  rows: number;
  columns: number;
  clipped: boolean;
  /** Display-clipped observation cells; never invented. */
  cells: ArrayPreviewCell[][];
};

export type ViewCompositionEntryModel = CompositionEntry & {
  moduleKind?: ModuleKind;
  moduleTitle?: string;
};

export type ViewCompositionModel = {
  title: string;
  note: string;
  entries: ViewCompositionEntryModel[];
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
    }
  | {
      kind: typeof FORMULA_ISSUES_KIND;
      manifest: ModuleManifest;
      model: FormulaIssuesModel;
    }
  | {
      kind: typeof ARRAY_PREVIEW_KIND;
      manifest: ModuleManifest;
      model: ArrayPreviewModel;
    }
  | {
      kind: typeof VIEW_COMPOSITION_KIND;
      manifest: ModuleManifest;
      model: ViewCompositionModel;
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

/** Shared fail-closed throw for parse, correspondence, and kind builders. */
export function refuse(code: string, path: string, message: string): never {
  throw new ViewModuleError(code, path, message);
}
