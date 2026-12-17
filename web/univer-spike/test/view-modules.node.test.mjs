// Unit tests for the Formula Lab view-module companion (proposed spec 15).
// Models are built from committed manifests and host context the test supplies;
// no engine is consulted and the renderer does not calculate.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { mountArrayPreview } from '../src/view-modules/array-preview.ts';
import { generateBoundForm, mountBoundForm } from '../src/view-modules/bound-form.ts';
import {
  asWorkbookBindings,
  companionForWorkbookName,
  emptyBoundFormSource,
} from '../src/view-modules/companion.ts';
import { mountFormulaIssues } from '../src/view-modules/formula-issues.ts';
import { mountFunctionReference } from '../src/view-modules/function-reference.ts';
import {
  ARRAY_PREVIEW_EMPTY,
  ARRAY_PREVIEW_SPILL_NOTE,
  BOUND_FORM_EMPTY,
  BOUND_FORM_NOTE,
  BOUND_FORM_VALUE_MISSING,
  FORMULA_ISSUES_EMPTY,
  FORMULA_ISSUES_FALLBACK,
  FORMULA_ISSUES_NOTE,
  VIEW_COMPOSITION_NOTE,
  viewModuleErrorText,
} from '../src/view-modules/labels.ts';
import { mountRenderedModule } from '../src/view-modules/mount.ts';
import { renderModule } from '../src/view-modules/render.ts';
import { observationsFromSession } from '../src/view-modules/session-observations.ts';
import { ViewModuleError } from '../src/view-modules/types.ts';
import { parseManifest, validateManifest } from '../src/view-modules/validate.ts';

const manifest = JSON.parse(
  readFileSync(new URL('../../../fixtures/ui-modules/formula-lab-functions.v1.json', import.meta.url), 'utf8'),
);
const issuesManifest = JSON.parse(
  readFileSync(new URL('../../../fixtures/ui-modules/formula-lab-issues.v1.json', import.meta.url), 'utf8'),
);
const arrayPreviewManifest = JSON.parse(
  readFileSync(new URL('../../../fixtures/ui-modules/formula-lab-array-preview.v1.json', import.meta.url), 'utf8'),
);
const chromeManifest = JSON.parse(
  readFileSync(new URL('../../../fixtures/ui-modules/formula-lab-chrome.v1.json', import.meta.url), 'utf8'),
);
const boundForm = JSON.parse(
  readFileSync(new URL('../../../fixtures/ui-modules/operating-scenario-bound-form.v1.json', import.meta.url), 'utf8'),
);
const refusals = JSON.parse(
  readFileSync(new URL('../../../fixtures/ui-modules/manifest-refusals.v1.json', import.meta.url), 'utf8'),
);
const workbook = JSON.parse(
  readFileSync(new URL('../../../fixtures/operating-scenario.workbook.json', import.meta.url), 'utf8'),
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
  assert.equal(list.children.at(-1).className, 'vm-empty empty');
  assert.equal(list.children[0].className, 'vm-group fn-group');
  const firstItem = list.children[0].children[1].children[0];
  assert.equal(firstItem.className, 'vm-item fn');
  assert.equal(firstItem.children[0].children[0].textContent, 'SUM');
});

test('an unknown kind is refused and does not render', () => {
  const document = { ...manifest, kind: 'provenance-panel' };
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

const boundContext = {
  workbook: { bindings: workbook.bindings },
  observations: {
    inputs: { unit_price: { value: 20, origin: 'authored' } },
    outputs: {
      revenue: { result: 4000, origin: 'calculated' },
      division_error: { result: { error: '#DIV/0!' }, origin: 'calculated' },
    },
  },
};

test('the generator matches the committed operating-scenario bound-form fixture', () => {
  const generated = generateBoundForm(workbook);
  assert.deepEqual(generated, boundForm);
  assert.equal(generated.kind, 'bound-form');
  assert.equal(generated.manifest_version, 1);
  assert.ok(!('schema_version' in generated));
  assert.ok(!('model_version' in generated));
});

test('the generator names only declared workbook bindings, not cell labels', () => {
  const generated = generateBoundForm(workbook);
  assert.deepEqual(Object.keys(generated.slots.inputs), ['fixed_cost', 'unit_cost', 'unit_price']);
  assert.deepEqual(Object.keys(workbook.bindings.inputs).sort(), Object.keys(generated.slots.inputs));
  assert.deepEqual(Object.keys(workbook.bindings.outputs).sort(), Object.keys(generated.slots.outputs));
  const labels = workbook.sheets.flatMap((sheet) =>
    Object.values(sheet.cells)
      .filter((cell) => cell.data_type === 'text')
      .map((cell) => cell.value),
  );
  assert.ok(labels.includes('Unit price'));
  assert.equal(Object.hasOwn(generated.bindings, 'Unit price'), false);
});

test('the committed bound-form renders observations and does not invent missing values', () => {
  const rendered = renderModule(boundForm, boundContext);
  assert.equal(rendered.kind, 'bound-form');
  assert.equal(rendered.model.note, BOUND_FORM_NOTE);
  const price = rendered.model.inputs.find((field) => field.name === 'unit_price');
  assert.deepEqual(price, {
    name: 'unit_price',
    role: 'input',
    sheet: 'Assumptions',
    address: 'B1',
    status: 'observed',
    origin: 'authored',
    value: 20,
  });
  const cost = rendered.model.inputs.find((field) => field.name === 'unit_cost');
  assert.equal(cost.status, 'missing');
  assert.equal('value' in cost, false);
  const revenue = rendered.model.outputs.find((field) => field.name === 'revenue');
  assert.equal(revenue.value, 4000);
  const division = rendered.model.outputs.find((field) => field.name === 'division_error');
  assert.deepEqual(division.value, { error: '#DIV/0!' });

  const note = { textContent: null };
  const list = {
    children: [],
    attrs: {},
    setAttribute(name, value) { this.attrs[name] = value; },
    append(...nodes) { this.children.push(...nodes); },
  };
  mountBoundForm({ note, list }, rendered.model, el);
  assert.equal(note.textContent, BOUND_FORM_NOTE);
  assert.equal(list.attrs['aria-label'], rendered.model.title);
  assert.equal(list.children.length, 2);
  assert.equal(list.children[0].className, 'vm-group fn-group');
  assert.equal(list.children[0].children[0].children[0], 'Inputs');
  assert.equal(list.children[0].children[0].children[1].textContent, '3');
  const firstInput = list.children[0].children[1].children[0];
  assert.equal(firstInput.className, 'vm-item fn');
  assert.equal(firstInput.children[0].children[0].textContent, 'fixed_cost');
  assert.equal(firstInput.children[1].className, 'vm-meta');
  assert.equal(firstInput.children[1].children[0].className, 'vm-label');
  assert.equal(firstInput.children[1].children[0].textContent, 'Cell ');
  assert.equal(firstInput.children[1].children[1], 'Assumptions!B3');
  assert.equal(firstInput.children[2].className, 'vm-meta vm-missing');
  assert.equal(firstInput.children[2].children[0].textContent, 'Value ');
  assert.equal(firstInput.children[2].children[1], BOUND_FORM_VALUE_MISSING);
  const priceItem = list.children[0].children[1].children.find(
    (item) => item.children[0].children[0].textContent === 'unit_price',
  );
  assert.equal(priceItem.children[1].children[1], 'Assumptions!B1');
  assert.equal(priceItem.children[2].className, 'vm-meta');
  assert.equal(priceItem.children[2].children[1], '20');
});

test('a bound-form with no slots mounts the shared empty state', () => {
  const document = {
    manifest_version: 1,
    id: 'empty-bound-form',
    kind: 'bound-form',
    title: 'empty',
    slots: { inputs: {}, outputs: {} },
    bindings: {},
  };
  const rendered = renderModule(document, {
    workbook: { bindings: { inputs: {}, outputs: {} } },
  });
  const note = { textContent: null };
  const list = {
    children: [],
    attrs: {},
    setAttribute(name, value) { this.attrs[name] = value; },
    append(...nodes) { this.children.push(...nodes); },
  };
  mountBoundForm({ note, list }, rendered.model, el);
  assert.equal(list.children.length, 1);
  assert.equal(list.children[0].className, 'vm-empty empty');
  assert.equal(list.children[0].role, 'status');
  assert.equal(list.children[0].textContent, BOUND_FORM_EMPTY);
  assert.equal(list.children[0].hidden, false);
});

test('viewModuleErrorText keeps the typed code and message', () => {
  const error = new ViewModuleError('missing_context', 'bindings', 'bound-form needs context.workbook.bindings');
  assert.equal(viewModuleErrorText(error), 'missing_context: bound-form needs context.workbook.bindings');
});

test('empty observations do not treat Object.prototype names as observed', () => {
  const document = {
    manifest_version: 1,
    id: 'proto-bound-form',
    kind: 'bound-form',
    title: 'proto',
    slots: {
      inputs: {
        constructor: { value_type: 'workbook_binding' },
        toString: { value_type: 'workbook_binding' },
        valueOf: { value_type: 'workbook_binding' },
      },
      outputs: {},
    },
    bindings: {
      constructor: { source: { kind: 'workbook.bindings.input', name: 'constructor' } },
      toString: { source: { kind: 'workbook.bindings.input', name: 'toString' } },
      valueOf: { source: { kind: 'workbook.bindings.input', name: 'valueOf' } },
    },
  };
  const context = {
    workbook: {
      bindings: {
        inputs: {
          constructor: { sheet: 'S', address: 'A1' },
          toString: { sheet: 'S', address: 'A2' },
          valueOf: { sheet: 'S', address: 'A3' },
        },
        outputs: {},
      },
    },
    observations: { inputs: {}, outputs: {} },
  };
  const rendered = renderModule(document, context);
  assert.deepEqual(
    rendered.model.inputs.map((field) => [field.name, field.status]),
    [
      ['constructor', 'missing'],
      ['toString', 'missing'],
      ['valueOf', 'missing'],
    ],
  );
});

test('bound-form field order is sorted even when the manifest keys are not', () => {
  const document = {
    manifest_version: 1,
    id: 'unsorted-bound-form',
    kind: 'bound-form',
    title: 'unsorted',
    slots: {
      inputs: {
        zebra: { value_type: 'workbook_binding' },
        alpha: { value_type: 'workbook_binding' },
      },
      outputs: {
        omega: { value_type: 'workbook_binding' },
        beta: { value_type: 'workbook_binding' },
      },
    },
    bindings: {
      zebra: { source: { kind: 'workbook.bindings.input', name: 'zebra' } },
      alpha: { source: { kind: 'workbook.bindings.input', name: 'alpha' } },
      omega: { source: { kind: 'workbook.bindings.output', name: 'omega' } },
      beta: { source: { kind: 'workbook.bindings.output', name: 'beta' } },
    },
  };
  const rendered = renderModule(document, {
    workbook: {
      bindings: {
        inputs: {
          zebra: { sheet: 'S', address: 'A1' },
          alpha: { sheet: 'S', address: 'A2' },
        },
        outputs: {
          omega: { sheet: 'S', address: 'B1' },
          beta: { sheet: 'S', address: 'B2' },
        },
      },
    },
  });
  assert.deepEqual(
    rendered.model.inputs.map((field) => field.name),
    ['alpha', 'zebra'],
  );
  assert.deepEqual(
    rendered.model.outputs.map((field) => field.name),
    ['beta', 'omega'],
  );
});

test('missing workbook context is missing_context, not an invented form', () => {
  assert.throws(() => renderModule(boundForm, {}), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'missing_context');
    return true;
  });
});

test('a bound-form that names an undeclared binding is refused', () => {
  const document = structuredClone(boundForm);
  document.slots.inputs.ghost = { value_type: 'workbook_binding' };
  document.bindings.ghost = { source: { kind: 'workbook.bindings.input', name: 'ghost' } };
  assert.throws(() => renderModule(document, boundContext), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'unknown_binding');
    assert.equal(error.path, 'bindings.ghost');
    return true;
  });
});

test('a bound-form input bound to a catalog source is refused', () => {
  const document = structuredClone(boundForm);
  document.bindings.unit_price.source = { kind: 'catalog.functions' };
  assert.throws(() => renderModule(document, boundContext), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'incompatible_binding');
    return true;
  });
});

test('the generator refuses a name that is both an input and an output', () => {
  assert.throws(
    () =>
      generateBoundForm({
        bindings: {
          inputs: { shared: { sheet: 'S', address: 'A1' } },
          outputs: { shared: { sheet: 'S', address: 'B1' } },
        },
      }),
    { code: 'duplicate_slot' },
  );
});

test('the generator refuses inputs and outputs that are not objects', () => {
  for (const bad of [null, [], 1]) {
    for (const side of ['inputs', 'outputs']) {
      const bindings = { inputs: {}, outputs: {} };
      bindings[side] = bad;
      assert.throws(
        () => generateBoundForm({ bindings }),
        (error) => {
          assert.equal(error instanceof ViewModuleError, true);
          assert.equal(error.code, 'invalid_manifest');
          assert.equal(error.path, 'bindings');
          assert.equal(error.message, 'inputs and outputs must be objects');
          return true;
        },
        `${side} ${JSON.stringify(bad)}`,
      );
    }
  }
});

function emptyHosts() {
  return {
    'function-reference': { coverage: { textContent: null }, list: { replaceChildren() {}, append() {} } },
    'bound-form': {
      note: { textContent: null },
      list: {
        children: [],
        attrs: {},
        setAttribute(name, value) { this.attrs[name] = value; },
        replaceChildren() { this.children = []; },
        append(...nodes) { this.children.push(...nodes); },
      },
    },
    'formula-issues': {
      note: { textContent: null },
      list: {
        children: [],
        attrs: {},
        setAttribute(name, value) { this.attrs[name] = value; },
        replaceChildren(...nodes) { this.children = nodes; },
        append(...nodes) { this.children.push(...nodes); },
      },
      empty: { hidden: true, textContent: null },
    },
    'array-preview': {
      note: { textContent: null },
      table: {
        children: [],
        hidden: false,
        attrs: {},
        setAttribute(name, value) { this.attrs[name] = value; },
        replaceChildren(...nodes) { this.children = nodes; },
      },
      scroll: { hidden: false },
      empty: { hidden: true, textContent: null },
    },
    'view-composition': {
      note: { textContent: null },
      list: {
        children: [],
        attrs: {},
        setAttribute(name, value) { this.attrs[name] = value; },
        replaceChildren(...nodes) { this.children = nodes; },
        append(...nodes) { this.children.push(...nodes); },
      },
    },
  };
}

test('mountRenderedModule paints bound-form from a generated manifest, not hardcoded fields', () => {
  const manifest = generateBoundForm(workbook);
  const rendered = renderModule(manifest, {
    workbook: { bindings: asWorkbookBindings(workbook) },
    observations: {
      inputs: { unit_price: { value: 20 } },
      outputs: { revenue: { result: 4000 } },
    },
  });
  const hosts = emptyHosts();
  const mounted = mountRenderedModule(rendered, hosts, el);
  const { note, list } = hosts['bound-form'];
  assert.equal(mounted.kind, 'bound-form');
  assert.equal(note.textContent, BOUND_FORM_NOTE);
  assert.equal(list.children[0].children[0].children[0], 'Inputs');
  assert.equal(list.children[0].children[0].children[1].textContent, '3');
  assert.equal(list.children[1].children[0].children[0], 'Outputs');
  assert.equal(list.children[1].children[0].children[1].textContent, '6');
});

test('the committed formula-issues manifest renders session diagnostics without inventing cells', () => {
  const diagnostics = [
    { sheet: 'Sheet1', address: 'E1', code: 'unsupported_argument', message: 'match_mode outside the supported subset' },
    { sheet: 'Sheet1', address: 'F1', message: 'unsupported function BESSELJ' },
    { code: 'orphan' },
  ];
  const rendered = renderModule(issuesManifest, { diagnostics });
  assert.equal(rendered.kind, 'formula-issues');
  assert.equal(rendered.model.title, 'Formula issues');
  assert.equal(rendered.model.note, FORMULA_ISSUES_NOTE);
  assert.equal(rendered.model.issues.length, 3);
  assert.equal(rendered.model.issues[0].location, 'Sheet1!E1');
  assert.equal(rendered.model.issues[0].message, 'match_mode outside the supported subset');
  assert.equal(rendered.model.issues[1].location, 'Sheet1!F1');
  assert.equal(rendered.model.issues[2].location, '');
  assert.equal(rendered.model.issues[2].message, 'orphan');
  assert.equal(rendered.model.issues[2].message !== FORMULA_ISSUES_FALLBACK, true);

  const note = { textContent: null };
  const list = {
    children: [],
    attrs: {},
    setAttribute(name, value) { this.attrs[name] = value; },
    replaceChildren(...nodes) { this.children = nodes; },
    append(...nodes) { this.children.push(...nodes); },
  };
  const empty = { hidden: true, textContent: null };
  const selected = [];
  mountFormulaIssues({ note, list, empty }, rendered.model, el, (issue) => selected.push(issue.location));
  assert.equal(note.textContent, FORMULA_ISSUES_NOTE);
  assert.equal(empty.hidden, true);
  assert.equal(list.attrs['aria-label'], 'Formula issues');
  assert.equal(list.children.length, 3);
  assert.equal(list.children[0].children[0].className, 'issue vm-issue');
  assert.equal(list.children[0].children[0].ariaLabel, 'Sheet1!E1: match_mode outside the supported subset');
  assert.equal(list.children[0].children[0].children[0].textContent, 'Sheet1!E1');
  list.children[0].children[0].onclick();
  assert.deepEqual(selected, ['Sheet1!E1']);
});

test('an empty diagnostics list mounts an empty formula-issues panel', () => {
  const rendered = renderModule(issuesManifest, { diagnostics: [] });
  assert.equal(rendered.kind, 'formula-issues');
  assert.equal(rendered.model.issues.length, 0);
  const hosts = emptyHosts();
  const mounted = mountRenderedModule(rendered, hosts, el);
  assert.equal(mounted.kind, 'formula-issues');
  assert.equal(mounted.count, 0);
  assert.equal(hosts['formula-issues'].note.textContent, FORMULA_ISSUES_NOTE);
  assert.equal(hosts['formula-issues'].list.children.length, 0);
  assert.equal(hosts['formula-issues'].empty.hidden, false);
  assert.equal(hosts['formula-issues'].empty.textContent, FORMULA_ISSUES_EMPTY);
});

test('missing diagnostics context is missing_context, not an invented list', () => {
  assert.throws(() => renderModule(issuesManifest, {}), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'missing_context');
    assert.equal(error.path, 'diagnostics');
    return true;
  });
});

test('a formula-issues manifest bound to the catalog is refused', () => {
  const document = structuredClone(issuesManifest);
  document.bindings.diagnostics.source = { kind: 'catalog.functions' };
  assert.throws(() => renderModule(document, { diagnostics: [] }), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'incompatible_binding');
    return true;
  });
});

test('the committed array-preview manifest renders session observations without inventing cells', () => {
  const rows = [
    [1, 2],
    [null, { error: '#N/A' }],
    [true, 'text'],
  ];
  const rendered = renderModule(arrayPreviewManifest, {
    arrayResult: { address: 'A1', rows },
  });
  assert.equal(rendered.kind, 'array-preview');
  assert.equal(rendered.model.title, 'Array result');
  assert.equal(rendered.model.address, 'A1');
  assert.equal(rendered.model.rows, 3);
  assert.equal(rendered.model.columns, 2);
  assert.equal(rendered.model.clipped, false);
  assert.equal(rendered.model.chipLabel, 'Array result: 3 by 2');
  assert.match(rendered.model.note, /The formula in A1 returns 3 rows by 2 columns/);
  assert.match(rendered.model.note, new RegExp(ARRAY_PREVIEW_SPILL_NOTE.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
  assert.deepEqual(rendered.model.cells, rows);

  const note = { textContent: null };
  const table = {
    children: [],
    hidden: false,
    attrs: {},
    setAttribute(name, value) { this.attrs[name] = value; },
    replaceChildren(...nodes) { this.children = nodes; },
  };
  const scroll = { hidden: false };
  const empty = { hidden: true, textContent: null };
  mountArrayPreview({ note, table, scroll, empty }, rendered.model, el);
  assert.equal(note.textContent, rendered.model.note);
  assert.equal(empty.hidden, true);
  assert.equal(scroll.hidden, false);
  assert.match(table.attrs['aria-label'], /Array result/);
  assert.equal(table.children.length, 3);
  assert.equal(table.children[0].children[0].className, 'num');
  assert.equal(table.children[0].children[0].textContent, '1');
  assert.equal(table.children[1].children[0].className, 'blank');
  assert.equal(table.children[1].children[1].textContent, '#N/A');
  assert.equal(table.children[2].children[0].textContent, 'TRUE');
  assert.equal(table.children[2].children[1].textContent, 'text');
});

test('a null arrayResult observation mounts an empty array-preview panel', () => {
  const rendered = renderModule(arrayPreviewManifest, { arrayResult: null });
  assert.equal(rendered.kind, 'array-preview');
  assert.equal(rendered.model.rows, 0);
  assert.equal(rendered.model.chipLabel, '');
  const hosts = emptyHosts();
  const mounted = mountRenderedModule(rendered, hosts, el);
  assert.equal(mounted.kind, 'array-preview');
  assert.equal(mounted.rows, 0);
  assert.equal(hosts['array-preview'].note.textContent, '');
  assert.equal(hosts['array-preview'].table.children.length, 0);
  assert.equal(hosts['array-preview'].empty.hidden, false);
  assert.equal(hosts['array-preview'].empty.textContent, ARRAY_PREVIEW_EMPTY);
  assert.equal(hosts['array-preview'].scroll.hidden, true);
  assert.equal(hosts['array-preview'].table.hidden, true);
});

test('missing arrayResult context is missing_context, not an invented grid', () => {
  assert.throws(() => renderModule(arrayPreviewManifest, {}), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'missing_context');
    assert.equal(error.path, 'arrayResult');
    return true;
  });
});

test('an array-preview manifest bound to diagnostics is refused', () => {
  const document = structuredClone(arrayPreviewManifest);
  document.bindings.preview.source = { kind: 'session.diagnostics' };
  assert.throws(() => renderModule(document, { arrayResult: null }), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'incompatible_binding');
    return true;
  });
});

test('the committed view-composition layout resolves Formula Lab panels without inventing modules', () => {
  const modules = {
    'formula-lab-functions': parseManifest(manifest),
    'bound-form': parseManifest(boundForm),
    'formula-lab-issues': parseManifest(issuesManifest),
    'formula-lab-array-preview': parseManifest(arrayPreviewManifest),
  };
  const rendered = renderModule(chromeManifest, { modules });
  assert.equal(rendered.kind, 'view-composition');
  assert.equal(rendered.model.title, 'Formula Lab panels');
  assert.equal(rendered.model.note, VIEW_COMPOSITION_NOTE);
  assert.deepEqual(
    rendered.model.entries.map((entry) => [entry.panel, entry.module_id, entry.moduleKind]),
    [
      ['functions', 'formula-lab-functions', 'function-reference'],
      ['bindings', 'bound-form', 'bound-form'],
      ['issues', 'formula-lab-issues', 'formula-issues'],
      ['array', 'formula-lab-array-preview', 'array-preview'],
    ],
  );
  const hosts = emptyHosts();
  const mounted = mountRenderedModule(rendered, hosts, el);
  assert.equal(mounted.kind, 'view-composition');
  assert.equal(mounted.count, 4);
  assert.equal(hosts['view-composition'].note.textContent, VIEW_COMPOSITION_NOTE);
  assert.equal(hosts['view-composition'].list.children.length, 1);
  assert.equal(hosts['view-composition'].list.children[0].children[0].children[0], 'Panels');
});

test('view-composition refuses an unknown module id when a registry is supplied', () => {
  assert.throws(
    () =>
      renderModule(chromeManifest, {
        modules: {
          'formula-lab-functions': parseManifest(manifest),
        },
      }),
    (error) => {
      assert.equal(error instanceof ViewModuleError, true);
      assert.equal(error.code, 'unknown_module');
      return true;
    },
  );
});

test('view-composition refuses a duplicate panel', () => {
  const document = structuredClone(chromeManifest);
  document.layout.push({ module_id: 'extra-functions', panel: 'functions' });
  assert.throws(() => renderModule(document, {}), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'duplicate_panel');
    return true;
  });
});

test('a panel kind cannot carry a layout property', () => {
  const document = structuredClone(manifest);
  document.layout = [{ module_id: 'formula-lab-functions', panel: 'functions' }];
  assert.throws(() => renderModule(document, context), (error) => {
    assert.equal(error instanceof ViewModuleError, true);
    assert.equal(error.code, 'additional_property');
    return true;
  });
});

test('validateManifest matches parseManifest for committed fixtures', () => {
  for (const document of [manifest, issuesManifest, arrayPreviewManifest, chromeManifest, boundForm]) {
    assert.deepEqual(validateManifest(document), parseManifest(document));
  }
});

test('shared manifest refusals match Python validate_ui_module_manifest', () => {
  assert.ok(Array.isArray(refusals.cases));
  assert.ok(refusals.cases.length >= 8);
  for (const caseItem of refusals.cases) {
    assert.throws(
      () => validateManifest(caseItem.document),
      (error) => {
        assert.equal(error instanceof ViewModuleError, true, caseItem.name);
        assert.equal(error.code, caseItem.code, caseItem.name);
        if (caseItem.path !== undefined) {
          assert.equal(error.path, caseItem.path, caseItem.name);
        }
        return true;
      },
    );
  }
});

test('companionForWorkbookName attaches operating-scenario bindings only for matching names', () => {
  const known = { metadata: workbook.metadata, bindings: workbook.bindings };
  const matched = companionForWorkbookName('operating-scenario.exported.xlsx', known);
  assert.equal(matched.bindings.inputs.unit_price.address, 'B1');
  const empty = companionForWorkbookName('univer-spike-chain.xlsx', known);
  assert.deepEqual(empty.bindings, { inputs: {}, outputs: {} });
  assert.equal(emptyBoundFormSource('blank').metadata.name, 'blank');
});

test('observationsFromSession maps snapshot and calculate values without inventing cells', () => {
  const bindings = asWorkbookBindings(workbook);
  const sheets = [
    {
      name: 'Assumptions',
      cells: {
        B1: { value: 20 },
        B3: { value: 500 },
      },
    },
    {
      name: 'Forecast',
      cells: {
        F2: { formula: 'Assumptions!B1*B2' },
        F5: { formula: '1/0' },
      },
    },
  ];
  const values = {
    'Forecast!F2': 4000,
    'Forecast!F5': { error: '#DIV/0!' },
  };
  const observations = observationsFromSession(bindings, sheets, values);
  assert.equal(observations.inputs.unit_price.value, 20);
  assert.equal(Object.hasOwn(observations.inputs, 'unit_cost'), false);
  assert.equal(observations.inputs.fixed_cost.value, 500);
  assert.equal(observations.outputs.revenue.result, 4000);
  assert.deepEqual(observations.outputs.division_error.result, { error: '#DIV/0!' });
  assert.equal(Object.hasOwn(observations.outputs, 'profit'), false);
});
