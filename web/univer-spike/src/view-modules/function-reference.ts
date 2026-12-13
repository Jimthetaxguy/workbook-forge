import { arityText } from '../function-notes.ts';
import type {
  FunctionCatalog,
  FunctionReferenceEntry,
  FunctionReferenceModel,
  ViewContext,
} from './types.ts';
import { ViewModuleError } from './types.ts';

export function coverageText(catalog: FunctionCatalog): string {
  return (
    `Workbook Forge calculates ${catalog.functions.length} of the ${catalog.inventoried} functions in Microsoft's Excel function list. ` +
    'A formula that uses any other function stays blank and is listed under Formula issues.'
  );
}

export function buildFunctionReferenceModel(
  title: string,
  context: ViewContext,
): FunctionReferenceModel {
  const catalog = context.catalog;
  if (!catalog) {
    throw new ViewModuleError(
      'missing_context',
      'bindings.functions',
      'catalog.functions source needs context.catalog',
    );
  }
  const notes = context.notes ?? {};
  const known = new Map(context.categoryLabels ?? []);
  const leftover = [...new Set(catalog.functions.map((fn) => fn.category).filter((category) => !known.has(category)))];
  const categories = [...(context.categoryLabels ?? []).map(([id]) => id), ...leftover];
  const groups = [];
  for (const category of categories) {
    const functions = catalog.functions.filter((fn) => fn.category === category).sort((a, b) => a.name.localeCompare(b.name));
    if (functions.length === 0) continue;
    const label = known.get(category) ?? category;
    groups.push({
      id: category,
      label,
      items: functions.map((fn) => {
        const note = notes[fn.name];
        const args = note?.args ?? '';
        const summary = note?.summary ?? arityText(fn.min, fn.max);
        return {
          name: fn.name,
          args,
          summary,
          ...(note?.limit ? { limit: note.limit } : {}),
          searchText: `${fn.name} ${summary}`.toLowerCase(),
        };
      }),
    });
  }
  return { title, coverage: coverageText(catalog), groups };
}

type El = <K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props?: Partial<HTMLElementTagNameMap[K]>,
  children?: (Node | string)[],
) => HTMLElementTagNameMap[K];

/** Paint the Functions panel body. Ids and classes match index.html / Playwright. */
export function mountFunctionReference(
  host: { coverage: { textContent: string | null }; list: Pick<HTMLElement, 'append'> },
  model: FunctionReferenceModel,
  el: El,
): { entries: FunctionReferenceEntry[] } {
  host.coverage.textContent = model.coverage;
  const entries: FunctionReferenceEntry[] = [];
  for (const group of model.groups) {
    const items = el('ul');
    const heading = el('h3', {}, [group.label, el('span', { textContent: String(group.items.length) })]);
    const section = el('section', { className: 'fn-group' }, [heading, items]);
    for (const fn of group.items) {
      const signature = el('code', {}, [el('b', { textContent: fn.name }), `(${fn.args})`]);
      const item = el('li', { className: 'fn' }, [signature, el('p', { textContent: fn.summary })]);
      if (fn.limit) item.append(el('p', { className: 'limit', textContent: fn.limit }));
      items.append(item);
      entries.push({ item, group: section, text: fn.searchText });
    }
    host.list.append(section);
  }
  host.list.append(el('p', { id: 'function-empty', className: 'empty', hidden: true }));
  return { entries };
}
