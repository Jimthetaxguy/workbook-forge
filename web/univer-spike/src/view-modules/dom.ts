// Shared DOM helpers for Formula Lab view-module mounts (proposed spec 15).
// Keeps panel list markup, empty states and labeled meta lines consistent.

export type El = <K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props?: Partial<HTMLElementTagNameMap[K]>,
  children?: (Node | string)[],
) => HTMLElementTagNameMap[K];

/** Panel section: sticky heading + list. Emits shared vm-* and legacy fn-group classes. */
export function mountGroup(
  el: El,
  label: string,
  count: number | null,
  className = 'vm-group fn-group',
): { section: HTMLElement; list: HTMLElement } {
  const list = el('ul');
  const headingChildren: (Node | string)[] = [label];
  if (count !== null) headingChildren.push(el('span', { textContent: String(count) }));
  const heading = el('h3', {}, headingChildren);
  const section = el('section', { className }, [heading, list]);
  return { section, list };
}

/** One panel list row. Emits shared vm-item and legacy fn classes. */
export function mountItem(el: El, children: (Node | string)[], className = 'vm-item fn'): HTMLElement {
  return el('li', { className }, children);
}

/** Labeled meta line (Cell / Value). Visible label stays in the tree for screen readers. */
export function mountMetaLine(el: El, label: string, value: string, missing = false): HTMLElement {
  const className = missing ? 'vm-meta vm-missing' : 'vm-meta';
  return el('p', { className }, [
    el('span', { className: 'vm-label', textContent: `${label} ` }),
    value,
  ]);
}

/** Shared empty-state element. Caller sets text and hidden. */
export function mountEmpty(
  el: El,
  options: { id?: string; text?: string; hidden?: boolean } = {},
): HTMLElement {
  const props: Partial<HTMLParagraphElement> = {
    className: 'vm-empty empty',
    hidden: options.hidden ?? false,
  };
  if (options.id) props.id = options.id;
  if (options.text !== undefined) props.textContent = options.text;
  return el('p', props);
}
