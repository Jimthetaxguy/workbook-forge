import { buildArrayPreviewModel } from './array-preview.ts';
import { buildBoundFormModel } from './bound-form.ts';
import { buildFormulaIssuesModel } from './formula-issues.ts';
import { buildFunctionReferenceModel } from './function-reference.ts';
import {
  ARRAY_PREVIEW_KIND,
  BOUND_FORM_KIND,
  FORMULA_ISSUES_KIND,
  FUNCTION_REFERENCE_KIND,
  VIEW_COMPOSITION_KIND,
  type RenderedModule,
  type ViewContext,
} from './types.ts';
import { validateManifest } from './validate.ts';
import { buildViewCompositionModel } from './view-composition.ts';

/** Validate a manifest and build the registered kind's model. Does not calculate. */
export function renderModule(manifest: unknown, context: ViewContext): RenderedModule {
  const parsed = validateManifest(manifest);
  if (parsed.kind === BOUND_FORM_KIND) {
    return {
      kind: BOUND_FORM_KIND,
      manifest: parsed,
      model: buildBoundFormModel(parsed, context),
    };
  }
  if (parsed.kind === FORMULA_ISSUES_KIND) {
    return {
      kind: FORMULA_ISSUES_KIND,
      manifest: parsed,
      model: buildFormulaIssuesModel(parsed, context),
    };
  }
  if (parsed.kind === ARRAY_PREVIEW_KIND) {
    return {
      kind: ARRAY_PREVIEW_KIND,
      manifest: parsed,
      model: buildArrayPreviewModel(parsed, context),
    };
  }
  if (parsed.kind === VIEW_COMPOSITION_KIND) {
    return {
      kind: VIEW_COMPOSITION_KIND,
      manifest: parsed,
      model: buildViewCompositionModel(parsed, context),
    };
  }
  return {
    kind: FUNCTION_REFERENCE_KIND,
    manifest: parsed,
    model: buildFunctionReferenceModel(parsed.title, context),
  };
}
