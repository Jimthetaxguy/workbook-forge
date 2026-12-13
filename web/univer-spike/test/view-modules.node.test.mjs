// Unit tests for the Formula Lab view-module companion (proposed spec 15).
// The Functions panel model is built from the committed manifest and a catalog
// the test supplies; no engine is consulted.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { mountFunctionReference } from '../src/view-modules/function-reference.ts';
import { renderModule } from '../src/view-modules/render.ts';
import { ViewModuleError } from '../src/view-modules/types.ts';

const manifest = JSON.parse(
  readFileSync(new URL('../../../fixtures/ui-modules/formula-lab-functions.v1.json', import.meta.url), 'utf8'),
);

const CATALOG = {
  inventoried: 521,
  functions: [
    { name: 'SUM', category: 'math-trigonometry', min: 1, max: 255 },
    { name: 'XLOOKUP', category: 'lookup-reference', min: 3, max: 6 },
    { name: 'UNIQUE', category: 'lookup-reference', min: 1, max: 3 },
  ],
};
const LABELS = [
  ['math-trigonometry', 'Math'],
  ['lookup-reference', 'Lookup'],
];
const NOTES = {
  SUM: { args: 'number1, [number2], ...', summary: 'Adds numbers and ranges.' },
  XLOOKUP: {
    args: 'lookup_value, lookup_array, return_array, [if_not_found], [match_mode], [search_mode]',
    summary: 'Looks up a value in a range.',
    limit: 'Exact match only.',
  },
};

const context = { catalog: CATALOG, notes: NOTES, categoryLabels: LABELS };

function el(tag, props = {}, children = []) {
  const node = {
    tagName: tag,
    children: [],
    hidden: false,
    className: '',
    textContent: '',
    id: '',
    append(...nodes) {
      this.children.push(...nodes);
    },
  };
  Object.assign(node, props);
  node.append(...children);
  return node;
}

test('the committed Functions manifest renders the catalog, grouped as today', () => {
  const rendered = renderModule(manifest, context);
  assert.equal(rendered.kind, 'function-reference');
  assert.equal(rendered.model.title, 'Functions');
  assert.match(rendered.model.coverage, /3 of the 521 functions/);
  assert.deepEqual(
    rendered.model.groups.map((group) => [group.id, group.label, group.items.map((item) => item.name)]),
    [
      ['math-trigonometry', 'Math', ['SUM']],
      ['lookup-reference', 'Lookup', ['UNIQUE', 'XLOOKUP']],
    ],
  );
  const xlookup = rendered.model.groups[1].items.find((item) => item.name === 'XLOOKUP');
  assert.equal(xlookup.limit, 'Exact match only.');
  const unique = rendered.model.groups[1].items.find((item) => item.name === 'UNIQUE');
  assert.equal(unique.summary, '1 to 3 arguments');
  assert.equal(unique.args, '');

  const coverage = { textContent: null };
  const list = { children: [], append(...nodes) { this.children.push(...nodes); } };
  const { entries } = mountFunctionReference({ coverage, list }, rendered.model, el);
  assert.equal(coverage.textContent, rendered.model.coverage);
  assert.equal(entries.length, 3);
  assert.equal(list.children.at(-1).id, 'function-empty');
  assert.equal(list.children[0].className, 'fn-group');
  const firstItem = list.children[0].children[1].children[0];
  assert.equal(firstItem.className, 'fn');
  assert.equal(firstItem.children[0].children[0].textContent, 'SUM');
});

test('an unknown kind is refused and does not render', () => {
  const document = { ...manifest, kind: 'bound-form' };
  assert.throws(() => renderModule(document, context), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'unknown_kind');
    assert.equal(error.path, 'kind');
    return true;
  });
});

test('a function-reference bound to a workbook input is refused', () => {
  const document = structuredClone(manifest);
  document.bindings.functions.source = { kind: 'workbook.bindings.input', name: 'unit_price' };
  assert.throws(() => renderModule(document, context), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'incompatible_binding');
    return true;
  });
});

test('missing catalog context is missing_context, not an invented list', () => {
  assert.throws(() => renderModule(manifest, {}), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'missing_context');
    assert.equal(error.path, 'bindings.functions');
    return true;
  });
});

test('an extra property is refused', () => {
  assert.throws(() => renderModule({ ...manifest, engine: 'python' }, context), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'additional_property');
    return true;
  });
});

test('the committed Functions manifest is version 1 and names the catalog source', () => {
  assert.equal(manifest.manifest_version, 1);
  assert.equal(manifest.kind, 'function-reference');
  assert.equal(manifest.bindings.functions.source.kind, 'catalog.functions');
});

test('binding names must match declared slots even for object property names', () => {
  for (const name of ['constructor', 'toString', '__proto__']) {
    const bindings = { ...manifest.bindings, [name]: { source: { kind: 'session.diagnostics' } } };
    assert.throws(() => renderModule({ ...manifest, bindings }, context), {
      code: 'unknown_slot',
      path: `bindings.${name}`,
    });
  }
});
