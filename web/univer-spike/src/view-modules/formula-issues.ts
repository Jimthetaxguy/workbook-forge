// formula-issues kind: session.diagnostics → Formula issues panel (spec 15).
// Values are observations from the host's calculate pass; this does not calculate.
import { setEmptyState, type El } from './dom.ts';
import {
  FORMULA_ISSUES_EMPTY,
  FORMULA_ISSUES_FALLBACK,
  FORMULA_ISSUES_LIST_LABEL,
  FORMULA_ISSUES_NOTE,
} from './labels.ts';
import {
  FORMULA_ISSUES_KIND,
  refuse,
  type FormulaIssueItem,
  type FormulaIssuesModel,
  type ModuleManifest,
  type SessionDiagnostic,
  type ViewContext,
} from './types.ts';

function locationText(diagnostic: SessionDiagnostic): string {
  if (diagnostic.address) {
    return diagnostic.sheet ? `${diagnostic.sheet}!${diagnostic.address}` : diagnostic.address;
  }
  return diagnostic.sheet ?? '';
}

function issueFromDiagnostic(diagnostic: SessionDiagnostic): FormulaIssueItem {
  const message = diagnostic.message || diagnostic.code || FORMULA_ISSUES_FALLBACK;
  const item: FormulaIssueItem = {
    message,
    location: locationText(diagnostic),
  };
  if (typeof diagnostic.sheet === 'string') item.sheet = diagnostic.sheet;
  if (typeof diagnostic.address === 'string') item.address = diagnostic.address;
  if (typeof diagnostic.code === 'string') item.code = diagnostic.code;
  return item;
}

/** Layout over session diagnostics. Does not calculate or invent cells. */
export function buildFormulaIssuesModel(
  manifest: ModuleManifest,
  context: ViewContext,
): FormulaIssuesModel {
  if (!Object.hasOwn(context, 'diagnostics') || !Array.isArray(context.diagnostics)) {
    refuse('missing_context', 'diagnostics', 'formula-issues needs context.diagnostics');
  }
  const issues = context.diagnostics.map(issueFromDiagnostic);
  return { title: manifest.title, note: FORMULA_ISSUES_NOTE, issues };
}

/**
 * Paint Formula issues. Keeps `#formula-issue-list` / `.issue` / `.issue-list`
 * for Playwright and touch targets; rows stay warn-styled buttons.
 * Empty state uses a sibling `#formula-issues-empty` host (role=status).
 */
export function mountFormulaIssues(
  host: {
    note: { textContent: string | null };
    list: Pick<HTMLElement, 'append' | 'replaceChildren' | 'setAttribute'>;
    empty: { hidden: boolean; textContent: string | null };
  },
  model: FormulaIssuesModel,
  el: El,
  onSelect?: (issue: FormulaIssueItem) => void,
): void {
  host.note.textContent = model.note;
  host.list.setAttribute('aria-label', model.title || FORMULA_ISSUES_LIST_LABEL);
  const empty = model.issues.length === 0;
  setEmptyState(host.empty, FORMULA_ISSUES_EMPTY, empty);
  host.list.replaceChildren(
    ...model.issues.map((issue) => {
      const children: (Node | string)[] = [];
      if (issue.location) children.push(el('b', { textContent: issue.location }));
      children.push(issue.message);
      const label = issue.location ? `${issue.location}: ${issue.message}` : issue.message;
      const button = el('button', { type: 'button', className: 'issue vm-issue', ariaLabel: label }, children);
      if (onSelect) button.onclick = () => onSelect(issue);
      return el('li', {}, [button]);
    }),
  );
}

export { FORMULA_ISSUES_KIND };
