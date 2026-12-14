// formula-issues kind: session.diagnostics → Formula issues panel (spec 15).
// Values are observations from the host's calculate pass; this does not calculate.
import type { El } from './dom.ts';
import { FORMULA_ISSUES_FALLBACK, FORMULA_ISSUES_NOTE } from './labels.ts';
import {
  FORMULA_ISSUES_KIND,
  ViewModuleError,
  type FormulaIssueItem,
  type FormulaIssuesModel,
  type ModuleManifest,
  type SessionDiagnostic,
  type ViewContext,
} from './types.ts';

function refuse(code: string, path: string, message: string): never {
  throw new ViewModuleError(code, path, message);
}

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
  if (context.diagnostics === undefined) {
    refuse('missing_context', 'diagnostics', 'formula-issues needs context.diagnostics');
  }
  if (!Array.isArray(context.diagnostics)) {
    refuse('missing_context', 'diagnostics', 'formula-issues needs context.diagnostics');
  }
  const issues = context.diagnostics.map(issueFromDiagnostic);
  return { title: manifest.title, note: FORMULA_ISSUES_NOTE, issues };
}

/**
 * Paint Formula issues. Keeps `#formula-issue-list` / `.issue` / `.issue-list`
 * for Playwright and touch targets; rows stay warn-styled buttons.
 */
export function mountFormulaIssues(
  host: {
    note: { textContent: string | null };
    list: Pick<HTMLElement, 'append' | 'replaceChildren'>;
  },
  model: FormulaIssuesModel,
  el: El,
  onSelect?: (issue: FormulaIssueItem) => void,
): void {
  host.note.textContent = model.note;
  host.list.replaceChildren(
    ...model.issues.map((issue) => {
      const children: (Node | string)[] = [];
      if (issue.location) children.push(el('b', { textContent: issue.location }));
      children.push(issue.message);
      const button = el('button', { type: 'button', className: 'issue vm-issue' }, children);
      if (onSelect) button.onclick = () => onSelect(issue);
      return el('li', {}, [button]);
    }),
  );
}

export { FORMULA_ISSUES_KIND };
