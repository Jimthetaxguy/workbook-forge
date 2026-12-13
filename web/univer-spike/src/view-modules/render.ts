import { buildBoundFormModel } from './bound-form.ts';
import { buildFunctionReferenceModel } from './function-reference.ts';
import { BOUND_FORM_KIND, FUNCTION_REFERENCE_KIND, type RenderedModule, type ViewContext } from './types.ts';
import { parseManifest } from './validate.ts';

/** Validate a manifest and build the registered kind's model. Does not calculate. */
export function renderModule(manifest: unknown, context: ViewContext): RenderedModule {
  const parsed = parseManifest(manifest);
  if (parsed.kind === BOUND_FORM_KIND) {
    return {
      kind: BOUND_FORM_KIND,
      manifest: parsed,
      model: buildBoundFormModel(parsed, context),
    };
  }
  return {
    kind: FUNCTION_REFERENCE_KIND,
    manifest: parsed,
    model: buildFunctionReferenceModel(parsed.title, context),
  };
}
