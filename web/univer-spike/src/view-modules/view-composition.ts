// view-composition kind: ordered Formula Lab panel layout (spec 15).
// Formula Lab-internal companion only; not a public host API (G-D).
import { mountEmpty, mountGroup, mountItem, type El } from './dom.ts';
import { VIEW_COMPOSITION_NOTE } from './labels.ts';
import {
  PANEL_MODULE_KIND,
  refuse,
  VIEW_COMPOSITION_KIND,
  type CompositionEntry,
  type CompositionPanel,
  type ModuleManifest,
  type ViewCompositionModel,
  type ViewContext,
} from './types.ts';

export const VIEW_COMPOSITION_EMPTY = 'This composition has no panels.';

/** Resolve layout entries against an optional module registry. */
export function buildViewCompositionModel(
  manifest: ModuleManifest,
  context: ViewContext,
): ViewCompositionModel {
  const layout = manifest.layout;
  if (!Array.isArray(layout)) {
    refuse('invalid_manifest', 'layout', 'view-composition requires layout');
  }
  const modules = context.modules;
  const entries = layout.map((entry: CompositionEntry, index: number) => {
    const path = `layout.${index}`;
    if (!modules) {
      return { module_id: entry.module_id, panel: entry.panel };
    }
    if (!Object.hasOwn(modules, entry.module_id)) {
      refuse('unknown_module', path, `composition names unknown module ${entry.module_id}`);
    }
    const child = modules[entry.module_id];
    const expected = PANEL_MODULE_KIND[entry.panel as CompositionPanel];
    if (child.kind !== expected) {
      refuse(
        'incompatible_module',
        path,
        `panel ${entry.panel} requires kind ${expected}, got ${child.kind}`,
      );
    }
    if (child.kind === VIEW_COMPOSITION_KIND) {
      refuse('incompatible_module', path, 'view-composition cannot nest another composition');
    }
    return {
      module_id: entry.module_id,
      panel: entry.panel,
      moduleKind: child.kind,
      moduleTitle: child.title,
    };
  });
  return { title: manifest.title, note: VIEW_COMPOSITION_NOTE, entries };
}

/** Paint composition as a read-only panel list (tests / debug). Host chrome uses the model. */
export function mountViewComposition(
  host: {
    note: { textContent: string | null };
    list: Pick<HTMLElement, 'append' | 'replaceChildren' | 'setAttribute'>;
  },
  model: ViewCompositionModel,
  el: El,
): void {
  host.note.textContent = model.note;
  host.list.setAttribute('aria-label', model.title);
  host.list.replaceChildren();
  if (model.entries.length === 0) {
    host.list.append(mountEmpty(el, { text: VIEW_COMPOSITION_EMPTY, hidden: false }));
    return;
  }
  const { section, list } = mountGroup(el, 'Panels', model.entries.length);
  for (const entry of model.entries) {
    const title = entry.moduleTitle ?? entry.module_id;
    const kind = entry.moduleKind ? ` · ${entry.moduleKind}` : '';
    list.append(
      mountItem(el, [
        el('code', {}, [el('b', { textContent: entry.panel })]),
        el('p', { className: 'vm-meta' }, [
          el('span', { className: 'vm-label', textContent: 'Module ' }),
          `${title} (${entry.module_id})${kind}`,
        ]),
      ]),
    );
  }
  host.list.append(section);
}

export { VIEW_COMPOSITION_KIND };
