// Shared panel copy for Formula Lab view modules. Keep FLOWS.md terminology:
// Functions, Formula issues, Inputs/Outputs; Workbook Forge for product claims.

export const BOUND_FORM_NOTE =
  "This form lists the workbook's declared input and output bindings. Values come from the session; the view does not calculate.";

export const BOUND_FORM_INPUTS_LABEL = 'Inputs';
export const BOUND_FORM_OUTPUTS_LABEL = 'Outputs';
export const BOUND_FORM_CELL_LABEL = 'Cell';
export const BOUND_FORM_VALUE_LABEL = 'Value';
export const BOUND_FORM_VALUE_MISSING = 'Missing';
export const BOUND_FORM_EMPTY =
  'This workbook has no declared input or output bindings.';

export const FORMULA_ISSUES_NOTE =
  'Workbook Forge leaves these cells blank while it cannot calculate their formulas. The list shows why.';

export const FORMULA_ISSUES_FALLBACK =
  'formula could not be calculated';

/** Spill is unsupported; values are session observations only. */
export const ARRAY_PREVIEW_SPILL_NOTE =
  'Workbook Forge does not place array results into neighboring cells yet, so the cell stays blank and the values are shown here.';

/**
 * Format a ViewModuleError for a panel notice. Formula Lab uses this when a
 * view-module mount fails (`main.ts`). Does not invent engine text.
 */
export function viewModuleErrorText(error: { code: string; message: string }): string {
  return `${error.code}: ${error.message}`;
}
