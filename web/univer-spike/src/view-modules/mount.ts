// Kind-dispatch mount for Formula Lab view modules (proposed spec 15).
// The page paints from renderModule's result; it does not hardcode field lists.
import { mountBoundForm } from './bound-form.ts';
import type { El } from './dom.ts';
import { mountFunctionReference } from './function-reference.ts';
import {
  BOUND_FORM_KIND,
  FUNCTION_REFERENCE_KIND,
  type FunctionReferenceEntry,
  type RenderedModule,
} from './types.ts';

export type FunctionReferenceHost = {
  coverage: { textContent: string | null };
  list: Pick<HTMLElement, 'append' | 'replaceChildren'>;
};

export type BoundFormHost = {
  note: { textContent: string | null };
  list: Pick<HTMLElement, 'append' | 'replaceChildren'>;
};

export type MountHosts = {
  [FUNCTION_REFERENCE_KIND]: FunctionReferenceHost;
  [BOUND_FORM_KIND]: BoundFormHost;
};

export type MountResult =
  | { kind: typeof FUNCTION_REFERENCE_KIND; entries: FunctionReferenceEntry[] }
  | { kind: typeof BOUND_FORM_KIND };

/** Paint a validated render result into the kind's host slots. */
export function mountRenderedModule(
  rendered: RenderedModule,
  hosts: MountHosts,
  el: El,
): MountResult {
  if (rendered.kind === BOUND_FORM_KIND) {
    const host = hosts[BOUND_FORM_KIND];
    host.list.replaceChildren();
    mountBoundForm(host, rendered.model, el);
    return { kind: BOUND_FORM_KIND };
  }
  const host = hosts[FUNCTION_REFERENCE_KIND];
  host.list.replaceChildren();
  const { entries } = mountFunctionReference(host, rendered.model, el);
  return { kind: FUNCTION_REFERENCE_KIND, entries };
}
