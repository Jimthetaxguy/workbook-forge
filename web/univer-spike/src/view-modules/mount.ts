// Kind-dispatch mount for Formula Lab view modules (proposed spec 15).
// The page paints from renderModule's result; it does not hardcode field lists.
import { mountArrayPreview } from './array-preview.ts';
import { mountBoundForm } from './bound-form.ts';
import type { El } from './dom.ts';
import { mountFormulaIssues } from './formula-issues.ts';
import { mountFunctionReference } from './function-reference.ts';
import { mountViewComposition } from './view-composition.ts';
import {
  ARRAY_PREVIEW_KIND,
  BOUND_FORM_KIND,
  FORMULA_ISSUES_KIND,
  FUNCTION_REFERENCE_KIND,
  VIEW_COMPOSITION_KIND,
  type FormulaIssueItem,
  type FunctionReferenceEntry,
  type RenderedModule,
} from './types.ts';

export type FunctionReferenceHost = {
  coverage: { textContent: string | null };
  list: Pick<HTMLElement, 'append' | 'replaceChildren'>;
};

export type BoundFormHost = {
  note: { textContent: string | null };
  list: Pick<HTMLElement, 'append' | 'replaceChildren' | 'setAttribute'>;
};

export type FormulaIssuesHost = {
  note: { textContent: string | null };
  list: Pick<HTMLElement, 'append' | 'replaceChildren' | 'setAttribute'>;
  empty: { hidden: boolean; textContent: string | null };
};

export type ArrayPreviewHost = {
  note: { textContent: string | null };
  table: Pick<HTMLElement, 'replaceChildren' | 'setAttribute'> & { hidden?: boolean };
  scroll?: { hidden: boolean };
  empty: { hidden: boolean; textContent: string | null };
};

export type ViewCompositionHost = {
  note: { textContent: string | null };
  list: Pick<HTMLElement, 'append' | 'replaceChildren' | 'setAttribute'>;
};

export type MountHosts = {
  [FUNCTION_REFERENCE_KIND]: FunctionReferenceHost;
  [BOUND_FORM_KIND]: BoundFormHost;
  [FORMULA_ISSUES_KIND]: FormulaIssuesHost;
  [ARRAY_PREVIEW_KIND]: ArrayPreviewHost;
  [VIEW_COMPOSITION_KIND]?: ViewCompositionHost;
};

export type MountOptions = {
  onIssueSelect?: (issue: FormulaIssueItem) => void;
};

export type MountResult =
  | { kind: typeof FUNCTION_REFERENCE_KIND; entries: FunctionReferenceEntry[] }
  | { kind: typeof BOUND_FORM_KIND }
  | { kind: typeof FORMULA_ISSUES_KIND; count: number }
  | { kind: typeof ARRAY_PREVIEW_KIND; rows: number; columns: number; chipLabel: string }
  | { kind: typeof VIEW_COMPOSITION_KIND; count: number };

/** Paint a validated render result into the kind's host slots. */
export function mountRenderedModule(
  rendered: RenderedModule,
  hosts: MountHosts,
  el: El,
  options: MountOptions = {},
): MountResult {
  if (rendered.kind === BOUND_FORM_KIND) {
    const host = hosts[BOUND_FORM_KIND];
    host.list.replaceChildren();
    mountBoundForm(host, rendered.model, el);
    return { kind: BOUND_FORM_KIND };
  }
  if (rendered.kind === FORMULA_ISSUES_KIND) {
    const host = hosts[FORMULA_ISSUES_KIND];
    mountFormulaIssues(host, rendered.model, el, options.onIssueSelect);
    return { kind: FORMULA_ISSUES_KIND, count: rendered.model.issues.length };
  }
  if (rendered.kind === ARRAY_PREVIEW_KIND) {
    const host = hosts[ARRAY_PREVIEW_KIND];
    mountArrayPreview(host, rendered.model, el);
    return {
      kind: ARRAY_PREVIEW_KIND,
      rows: rendered.model.rows,
      columns: rendered.model.columns,
      chipLabel: rendered.model.chipLabel,
    };
  }
  if (rendered.kind === VIEW_COMPOSITION_KIND) {
    const host = hosts[VIEW_COMPOSITION_KIND];
    if (!host) {
      throw new Error('view-composition mount host is missing');
    }
    mountViewComposition(host, rendered.model, el);
    return { kind: VIEW_COMPOSITION_KIND, count: rendered.model.entries.length };
  }
  const host = hosts[FUNCTION_REFERENCE_KIND];
  host.list.replaceChildren();
  const { entries } = mountFunctionReference(host, rendered.model, el);
  return { kind: FUNCTION_REFERENCE_KIND, entries };
}
