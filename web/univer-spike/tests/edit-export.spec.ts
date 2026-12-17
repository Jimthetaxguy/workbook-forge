// Acceptance: edit / export / open / shell chrome flows (FLOWS.md).
// Calculator and source of truth: Forge (WASM in a Web Worker); Univer is a view.
//
// Fixture: fixtures/univer-spike-chain.xlsx, A1 = 10 and five dependent
// formulas that already exist in the XLSX. Expected values are independent
// arithmetic, never engine output:
//   A1=10: B1=A1*2=20, C1=B1+5=25, D1=C1*3=75, E1=D1-B1=55, F1=SUM(A1:E1)=185
//   A1=20: 40, 45, 135, 95, 335
//   C1=B1+100 (A1=20): C1=140, D1=420, E1=380, F1=20+40+140+420+380=1000
import { readFileSync } from 'node:fs';
import { expect, test, type Download, type Page } from '@playwright/test';
import {
  ADDRESSES,
  AFTER_FORMULA,
  AFTER_INPUT,
  FORMULAS,
  INITIAL,
  ROW1_CENTRE,
  boot,
  cellCentre,
  cellsOf,
  clickCell,
  copyCells,
  expectDisplayed,
  expectUniverNeverCalculated,
  focusGrid,
  forge,
  formulaBarFor,
  gridOrigin,
  selectCells,
  settle,
  typeInto,
  view,
} from './acceptance-helpers';

for (const mode of ['not-execute', 'load-only']) {
  test.describe(`${mode}: Forge is the only calculator`, () => {
    test('switching workbooks clears the previous projection before recovery', async ({ page }) => {
      const errors = await boot(page, mode);
      await page.locator('#file').setInputFiles('tests/fixtures/sales-bang-boolean.xlsx');
      await expect.poll(() => page.evaluate(() =>
        (window as any).__spike.then((s: any) => s.adapter.cell('Sales!2026', 'A1').raw),
      )).toBe(7);

      // XFE10 is past Excel's last column, so Forge refuses the insertion
      // and the adapter recovers by reprojecting the new workbook only.
      const afterRejectedEdit = await page.evaluate(async () => {
        const s = await (window as any).__spike;
        await s.adapter.edit([{ sheet: 'Sales!2026', address: 'XFE10', value: 7 }], 'new workbook recovery');
        const snapshot = await s.client.snapshot();
        return {
          visibleOldCells: ['B1', 'C1', 'D1', 'E1', 'F1'].map((address) => s.adapter.cell('Sheet1', address).raw),
          newSheetValue: s.adapter.cell('Sales!2026', 'A1').raw,
          boolean: s.adapter.cell('Sales!2026', 'B1'),
          forgeCells: Object.keys(snapshot.value.sheets[0].cells),
          divergence: s.adapter.divergence(),
          notice: s.adapter.notices.at(-1),
        };
      });
      expect(afterRejectedEdit.forgeCells).toEqual(['A1', 'B1']);
      expect(afterRejectedEdit.newSheetValue).toBe(7);
      expect(afterRejectedEdit.boolean.raw).toBe(true);
      expect(afterRejectedEdit.visibleOldCells).toEqual([null, null, null, null, null]);
      expect(afterRejectedEdit.divergence).toEqual([]);
      expect(afterRejectedEdit.notice).toContain('out_of_bounds');
      expect(errors).toEqual([]);
    });

    test('an invalid replacement file leaves the current workbook visible', async ({ page }) => {
      const errors = await boot(page, mode);
      const before = await view(page);
      await page.locator('#file').setInputFiles({
        name: 'invalid.xlsx',
        mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        buffer: Buffer.from('not an xlsx package'),
      });
      await expect(page.locator('#notices')).toContainText('Could not open invalid.xlsx');
      await expect(page.locator('#notices')).toContainText('open_failed');
      const after = await view(page);
      expect(after.revision).toBe(before.revision);
      expectDisplayed(after, INITIAL);
      expect(after.divergence).toEqual([]);
      expect(errors).toEqual([]);
    });

    test('value edit, formula edit, undo/redo, export round trip', async ({ page }) => {
      const errors = await boot(page, mode);

      // Load: Forge values projected next to the XLSX formulas.
      let v = await view(page);
      expect(v.revision).toBe('0');
      expectDisplayed(v, INITIAL);
      for (const [address, formula] of Object.entries(FORMULAS)) expect(v.cells[address].formula).toBe(`=${formula}`);
      await expect.poll(() => formulaBarFor(page, 'C1')).toBe('=B1+5');

      // Value edit through the cell editor.
      await typeInto(page, 'A1', '20');
      v = await view(page);
      expect(v.revision).toBe('1');
      expectDisplayed(v, AFTER_INPUT);
      expect(v.audit.routed).toContain('sheet.command.set-range-values');

      // Formula edit through the cell editor.
      await typeInto(page, 'C1', '=B1+100');
      v = await view(page);
      expect(v.revision).toBe('2');
      expectDisplayed(v, AFTER_FORMULA);
      expect(v.cells.C1.formula).toBe('=B1+100');
      await expect.poll(() => formulaBarFor(page, 'C1')).toBe('=B1+100');
      let f = await forge(page);
      expect(f.snapshot.revision).toBe('2');
      expect(f.snapshot.sheets[0].cells.C1.formula).toBe('B1+100');
      expect(f.calc.values['Sheet1!F1']).toBe(1000);

      // Undo: Univer's undo command is routed to Forge as an undo intent
      // (revision 2 -> 3).
      await page.keyboard.press(process.platform === 'darwin' ? 'Meta+z' : 'Control+z');
      await settle(page);
      v = await view(page);
      expect(v.audit.routed).toContain('univer.command.undo');
      expect(v.revision).toBe('3');
      expectDisplayed(v, AFTER_INPUT);
      expect(v.cells.C1.formula).toBe('=B1+5');
      f = await forge(page);
      expect(f.snapshot.revision).toBe('3');
      expect(f.snapshot.sheets[0].cells.C1.formula).toBe('B1+5');
      expect(f.calc.values['Sheet1!F1']).toBe(335);

      // Redo through the adapter's Forge history (3 -> 4).
      await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.redo().then(() => undefined)));
      v = await view(page);
      expect(v.revision).toBe('4');
      expectDisplayed(v, AFTER_FORMULA);

      // Edits, undo and redo went through command envelopes, not applyEdits.
      const commands: string[] = await page.evaluate(() =>
        (window as any).__spike.then((s: any) => s.client.log.map((entry: any) => entry.command)),
      );
      expect(commands.filter((c) => c === 'applyAndCalculate').length).toBeGreaterThanOrEqual(4);
      expect(commands).not.toContain('applyEdits');

      // A stale revision is refused by Forge with structured revision data.
      const stale = await page.evaluate(() =>
        (window as any).__spike.then((s: any) => s.client.applyEdits([{ sheet: 'Sheet1', address: 'A1', value: 1 }], '3')),
      );
      expect(stale.ok).toBe(false);
      expect(stale.error).toMatchObject({ code: 'revision_conflict', expected_revision: '3', current_revision: '4' });

      // Export from Forge, reopen in a fresh worker, check values and formulas.
      const reopened = await page.evaluate(async () => {
        const s = await (window as any).__spike;
        const bytes: Uint8Array = await s.adapter.exportXlsx();
        const { client, worker } = s.startForgeWorker();
        const opened = await client.open(bytes);
        const [snapshot, calc] = await Promise.all([client.snapshot(), client.calculate()]);
        worker.terminate();
        return { size: bytes.length, opened, snapshot: snapshot.value, values: calc.value.values };
      });
      expect(reopened.size).toBeGreaterThan(0);
      expect(reopened.opened).toEqual({ ok: true, value: { revision: '0', sheets: ['Sheet1'] } });
      const cells = reopened.snapshot.sheets[0].cells;
      expect(cells.A1.value).toBe(20);
      expect(cells.C1.formula).toBe('B1+100');
      for (const [address, formula] of Object.entries({ ...FORMULAS, C1: 'B1+100' })) expect(cells[address].formula).toBe(formula);
      ADDRESSES.forEach((address, i) => expect(reopened.values[`Sheet1!${address}`]).toBe(AFTER_FORMULA[i]));

      v = await view(page);
      expectUniverNeverCalculated(v);
      expect(errors).toEqual([]);
    });

    test('structural and out-of-scope mutations are blocked with a visible notice', async ({ page }) => {
      await boot(page, mode);
      const before = await view(page);
      // The notice says what is unavailable in plain words; the command id
      // goes to the audit (and the Developer strip), not to the reader.
      for (const [id, sentence] of [
        ['sheet.command.insert-row-before', 'Inserting rows and columns is not available yet.'],
        ['sheet.command.insert-col-before', 'Inserting rows and columns is not available yet.'],
        ['sheet.command.remove-row-confirm', 'Deleting rows and columns is not available yet.'],
        ['sheet.command.insert-sheet', 'Adding, removing and renaming sheets is not available yet.'],
        // Fill, paste and clear reach Forge through the fill handle, Ctrl+D,
        // Ctrl+R, Ctrl+V and Delete (see "everyday editing" below). Every
        // other way in is still refused.
        ['sheet.command.auto-fill', 'Fill options are not available yet.'],
        ['univer.command.paste', 'Paste with Ctrl+V (Cmd+V on a Mac). Pasting from the menu and Paste Special are not available yet.'],
        ['univer.command.cut', 'Cut is not available yet. Copy and paste, then clear the original with Delete.'],
        ['sheet.command.clear-selection-format', 'Clearing formats is not available yet. Delete clears the contents.'],
        ['sheet.command.clear-selection-all', 'Clearing formats is not available yet. Delete clears the contents.'],
        ['sheet.command.delete-range-move-left', 'That way of clearing cells is not available yet. Select the cells and press Delete.'],
      ]) {
        const result = await page.evaluate(
          (commandId) => (window as any).__spike.then((s: any) => s.host.univerAPI.executeCommand(commandId)),
          id,
        );
        expect(result, id).toBe(false);
        await expect(page.locator('#notices'), id).toHaveText(sentence);
        await expect(page.locator('#notice'), id).toBeVisible();
        expect(await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.audit.blocked.at(-1))), id).toBe(id);
      }
      const after = await view(page);
      expect(after.audit.blocked).toEqual(expect.arrayContaining(['sheet.command.insert-row-before', 'sheet.command.auto-fill', 'univer.command.paste']));
      expect(after.revision).toBe(before.revision);
      const shape = await page.evaluate(() =>
        (window as any).__spike.then((s: any) => {
          const wb = s.host.univerAPI.getActiveWorkbook();
          return { sheets: wb.getSheets().length, rows: wb.getActiveSheet().getMaxRows(), cols: wb.getActiveSheet().getMaxColumns() };
        }),
      );
      // The view shows at least 200 rows and 26 columns of an opened workbook.
      expect(shape).toEqual({ sheets: 1, rows: 200, cols: 26 });
      expectDisplayed(after, INITIAL);
      expectUniverNeverCalculated(after);
    });

    // Usable-demo acceptance step 3: enter data into an initially absent cell
    // of an imported workbook. univer-spike-chain.xlsx holds only row 1, so
    // H1 and A2 are absent. Independent arithmetic: H1 = SUM(A1:A3) over
    // A1 = 10 and two blanks is 10; typing A2 = 5 makes it 15.
    test('typing into an absent cell inside a SUM range repaints, undoes to absence, exports and reopens', async ({ page }) => {
      const errors = await boot(page, mode);
      const read = () =>
        page.evaluate(async () => {
          const s = await (window as any).__spike;
          const snapshot = await s.client.snapshot();
          return {
            revision: s.adapter.revision as string,
            h1: s.adapter.cell('Sheet1', 'H1'),
            a2: s.adapter.cell('Sheet1', 'A2'),
            forgeCells: Object.keys(snapshot.value.sheets[0].cells),
            divergence: s.adapter.divergence() as string[],
            notices: s.adapter.notices as string[],
          };
        });
      const reopen = () =>
        page.evaluate(async () => {
          const s = await (window as any).__spike;
          const bytes: Uint8Array = await s.adapter.exportXlsx();
          const { client, worker } = s.startForgeWorker();
          const opened = await client.open(bytes);
          const [snapshot, calc] = await Promise.all([client.snapshot(), client.calculate()]);
          worker.terminate();
          return { opened, cells: snapshot.value.sheets[0].cells, values: calc.value.values };
        });

      // A formula typed into absent H1 over a range that is mostly blank.
      await typeInto(page, 'H1', '=SUM(A1:A3)');
      let v = await read();
      expect(v.notices.filter((n) => n.startsWith('Change not applied'))).toEqual([]);
      expect(v.revision).toBe('1');
      expect(v.h1.displayed).toBe(10);
      expect(v.h1.formula).toBe('=SUM(A1:A3)');

      // Typing into absent A2, inside the SUM range, repaints the total.
      await typeInto(page, 'A2', '5');
      v = await read();
      expect(v.revision).toBe('2');
      expect(v.a2.displayed).toBe(5);
      expect(v.h1.displayed).toBe(15);
      expect(v.forgeCells).toContain('A2');
      expect(v.divergence).toEqual([]);

      // Undo (Univer's shortcut, routed to Forge) makes A2 absent again.
      await page.keyboard.press(process.platform === 'darwin' ? 'Meta+z' : 'Control+z');
      await settle(page);
      v = await read();
      expect(v.revision).toBe('3');
      expect(v.a2.raw).toBeNull();
      expect(v.h1.displayed).toBe(10);
      expect(v.forgeCells).not.toContain('A2');
      expect(v.divergence).toEqual([]);

      // Export after the undo and reopen: H1 kept, A2 still absent.
      let reopened = await reopen();
      expect(reopened.opened.ok).toBe(true);
      expect(reopened.cells.H1.formula).toBe('SUM(A1:A3)');
      expect('A2' in reopened.cells).toBe(false);
      expect(reopened.values['Sheet1!H1']).toBe(10);

      // Redo, export again: the inserted value and the total survive.
      await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.redo().then(() => undefined)));
      v = await read();
      expect(v.revision).toBe('4');
      expect(v.a2.displayed).toBe(5);
      expect(v.h1.displayed).toBe(15);
      reopened = await reopen();
      expect(reopened.cells.A2.value).toBe(5);
      expect(reopened.values['Sheet1!H1']).toBe(15);
      expect(reopened.values['Sheet1!F1']).toBe(185);

      expectUniverNeverCalculated(await view(page));
      expect(errors).toEqual([]);
    });
  });
}

test('blank workbook authors new cells, evaluates formulas and exports locally', async ({ page }) => {
  const errors: string[] = [];
  const requests: { url: string; method: string; postData: string | null }[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('request', (request) => {
    requests.push({ url: request.url(), method: request.method(), postData: request.postData() });
  });
  await boot(page, 'not-execute');
  await page.locator('#new').click();
  await expect.poll(() => page.evaluate(() =>
    (window as any).__spike.then(async (s: any) => {
      await s.adapter.idle();
      const snapshot = await s.client.snapshot();
      return { sheets: snapshot.value.sheets.map((sheet: any) => sheet.name), cells: Object.keys(snapshot.value.sheets[0].cells) };
    }),
  )).toEqual({ sheets: ['Sheet1'], cells: [] });
  await page.waitForFunction(
    () => (window as any).__spike.then((s: any) => s.adapter.docUnitIds().length === 2),
    null,
    { timeout: 15_000 },
  );
  await page.waitForTimeout(400);
  await typeInto(page, 'A1', '2');
  await typeInto(page, 'A2', '3');
  // Type the range rather than drag-selecting it: a mouse drag lands on
  // pixel coordinates and intermittently missed A1:A2, which dropped the
  // A3 edit and left the revision short of 17.
  await typeInto(page, 'A3', '=SUM(A1:A2)');
  await typeInto(page, 'A4', '=A1+A2');
  await typeInto(page, 'B1', '=IF(A3=5,"pass","fail")');
  await typeInto(page, 'C1', 'apple');
  await typeInto(page, 'D1', '10');
  await typeInto(page, 'C2', 'pear');
  await typeInto(page, 'D2', '20');
  await typeInto(page, 'C3', 'pear');
  await typeInto(page, 'D3', '30');
  await typeInto(page, 'D4', '40');
  await typeInto(page, 'E1', '=XLOOKUP("pear",C1:C2,D1:D2)');
  await typeInto(page, 'F1', '=INDEX(D1:D2,MATCH("pear",C1:C2,0))');
  await typeInto(page, 'G1', '=XLOOKUP("plum",C1:C3,D1:D3,"not found")');
  await typeInto(page, 'H1', '=XLOOKUP("pear",C1:C3,D1:D3,,,-1)');
  await typeInto(page, 'I1', '=XLOOKUP(,C1:C4,D1:D4,"blank key missing")');

  const state = await page.evaluate(async () => {
    const s = await (window as any).__spike;
    const [snapshot, calculation] = await Promise.all([s.client.snapshot(), s.client.calculate()]);
    return { snapshot: snapshot.value, calculation: calculation.value, divergence: s.adapter.divergence() };
  });
  expect(state.snapshot.revision).toBe('17');
  expect(state.snapshot.sheets[0].cells.A1.value).toBe(2);
  expect(state.snapshot.sheets[0].cells.A3.formula).toBe('SUM(A1:A2)');
  expect(state.snapshot.sheets[0].cells.A4.formula).toBe('A1+A2');
  expect(state.snapshot.sheets[0].cells.B1.formula).toBe('IF(A3=5,"pass","fail")');
  expect(state.snapshot.sheets[0].cells.E1.formula).toBe('XLOOKUP("pear",C1:C2,D1:D2)');
  expect(state.snapshot.sheets[0].cells.F1.formula).toBe('INDEX(D1:D2,MATCH("pear",C1:C2,0))');
  expect(state.snapshot.sheets[0].cells.G1.formula).toBe('XLOOKUP("plum",C1:C3,D1:D3,"not found")');
  expect(state.snapshot.sheets[0].cells.H1.formula).toBe('XLOOKUP("pear",C1:C3,D1:D3,,,-1)');
  expect(state.snapshot.sheets[0].cells.I1.formula).toBe('XLOOKUP(,C1:C4,D1:D4,"blank key missing")');
  expect(state.calculation.values['Sheet1!A3']).toBe(5);
  expect(state.calculation.values['Sheet1!A4']).toBe(5);
  expect(state.calculation.values['Sheet1!B1']).toBe('pass');
  expect(state.calculation.values['Sheet1!E1']).toBe(20);
  expect(state.calculation.values['Sheet1!F1']).toBe(20);
  expect(state.calculation.values['Sheet1!G1']).toBe('not found');
  expect(state.calculation.values['Sheet1!H1']).toBe(30);
  expect(state.calculation.values['Sheet1!I1']).toBe(40);
  expect(state.divergence).toEqual([]);

  const roundTrip = await page.evaluate(async () => {
    const s = await (window as any).__spike;
    const bytes: Uint8Array = await s.adapter.exportXlsx();
    const reopened = s.startForgeWorker();
    const opened = await reopened.client.open(bytes);
    const [snapshot, calculation] = await Promise.all([reopened.client.snapshot(), reopened.client.calculate()]);
    reopened.worker.terminate();
    return { opened, snapshot: snapshot.value, calculation: calculation.value };
  });
  expect(roundTrip.opened).toEqual({ ok: true, value: { revision: '0', sheets: ['Sheet1'] } });
  expect(roundTrip.snapshot.sheets[0].cells.A3.formula).toBe('SUM(A1:A2)');
  expect(roundTrip.snapshot.sheets[0].cells.A4.formula).toBe('A1+A2');
  expect(roundTrip.snapshot.sheets[0].cells.E1.formula).toBe('XLOOKUP("pear",C1:C2,D1:D2)');
  expect(roundTrip.snapshot.sheets[0].cells.F1.formula).toBe('INDEX(D1:D2,MATCH("pear",C1:C2,0))');
  expect(roundTrip.snapshot.sheets[0].cells.G1.formula).toBe('XLOOKUP("plum",C1:C3,D1:D3,"not found")');
  expect(roundTrip.snapshot.sheets[0].cells.H1.formula).toBe('XLOOKUP("pear",C1:C3,D1:D3,,,-1)');
  expect(roundTrip.snapshot.sheets[0].cells.I1.formula).toBe('XLOOKUP(,C1:C4,D1:D4,"blank key missing")');
  expect(roundTrip.calculation.values['Sheet1!A3']).toBe(5);
  expect(roundTrip.calculation.values['Sheet1!A4']).toBe(5);
  expect(roundTrip.calculation.values['Sheet1!B1']).toBe('pass');
  expect(roundTrip.calculation.values['Sheet1!E1']).toBe(20);
  expect(roundTrip.calculation.values['Sheet1!F1']).toBe(20);
  expect(roundTrip.calculation.values['Sheet1!G1']).toBe('not found');
  expect(roundTrip.calculation.values['Sheet1!H1']).toBe(30);
  expect(roundTrip.calculation.values['Sheet1!I1']).toBe(40);
  expect(requests.every((request) => request.method === 'GET' && request.postData === null)).toBe(true);
  // Every request is for the page's own files: no fonts, scripts or calls to another site.
  const origin = new URL(page.url()).origin;
  expect(requests.map((request) => request.url).filter((url) => !url.startsWith(`${origin}/`) && !/^(data|blob):/.test(url))).toEqual([]);
  expect(errors).toEqual([]);
});

test('control: stock formula plugins calculate, and the spy sees it', async ({ page }) => {
  await boot(page, 'univer-default');
  await page.waitForTimeout(1000);
  const v = await view(page);
  // Univer's own engine ran on load (stock WHEN_EMPTY mode), which the audit
  // must catch. Its results happen to equal Forge's for this fixture, so a
  // value diff alone would not have noticed: the mutation/facade spy is what
  // makes silent recalculation visible.
  expect(v.audit.calcRequests.length).toBeGreaterThan(0);
  expect(v.audit.calcOutputs.length + v.audit.facadeEvents.length).toBeGreaterThan(0);
});

for (const mode of ['engine-only', 'no-formula-plugins']) {
  test(`${mode}: no formula plugins means no cell editor or formula bar`, async ({ page }) => {
    await boot(page, mode);
    const docs = await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.docUnitIds()));
    expect(docs).toEqual([]);
    await typeInto(page, 'A1', '20');
    const v = await view(page);
    // The keystrokes never reach an editor, so nothing is routed or changed.
    expect(v.audit.routed).toEqual([]);
    expect(v.revision).toBe('0');
    expectDisplayed(v, INITIAL);
    expectUniverNeverCalculated(v);
  });
}


// Event log v1 and log-based undo (realtime design section 4, PR 2).
// Fixture fixtures/realtime-chain.xlsx: A1 = 10, B1 = 0 (literal placeholder),
// C1 = B1+5, D1 = C1*3, E1 = D1-B1, F1 = SUM(A1:E1). Independent arithmetic:
//   start:             10, 0, 5, 15, 15, 45
//   B1 = A1*2:         10, 20, 25, 75, 55, 185
//   A1 = 20:           20, 40, 45, 135, 95, 335
// B1 starts as a literal so typing =A1*2 is a real change: Univer's editor
// skips the set-range-values command when the committed cell equals the raw one.
const REALTIME_FIXTURE = '../../fixtures/realtime-chain.xlsx';
const RT_START = [10, 0, 5, 15, 15, 45];
const RT_FORMULA = [10, 20, 25, 75, 55, 185];
const RT_INPUT = [20, 40, 45, 135, 95, 335];
// 100 ms unless SPIKE_REPAINT_GATE_MS names another positive budget, for a
// host known to be slower (the default is what the acceptance results claim).
const REPAINT_GATE_MS = (() => {
  const raw = process.env.SPIKE_REPAINT_GATE_MS;
  if (raw === undefined || raw === '') return 100;
  const ms = Number(raw);
  if (!Number.isFinite(ms) || ms <= 0) throw new Error(`SPIKE_REPAINT_GATE_MS must be a positive number; received ${raw}`);
  return ms;
})();
// Repaint latency is gated on the median of REPAINT_SAMPLES committed edits,
// after REPAINT_WARMUPS unmeasured ones. One sample is at the mercy of a GC
// pause or a busy CI host; a median of warmed samples still fails when the
// typical commit-to-paint path is slower than the gate, which is the thing
// the gate exists to catch. No single sample may exceed REPAINT_CEILING_MS.
const REPAINT_WARMUPS = 1;
const REPAINT_SAMPLES = 5;
const REPAINT_CEILING_MS = 1000;
// __b1At is written inside requestAnimationFrame, after settle()'s 250 ms pad
// and adapter.idle(). Poll past the per-sample ceiling so a slow paint is
// recorded and that ceiling can reject it. This wait is not a gate threshold.
const REPAINT_SEEN_TIMEOUT_MS = REPAINT_CEILING_MS + 4_000;

async function waitForB1Paint(page: Page, shown: string) {
  await expect.poll(
    () => page.evaluate(() => (window as any).__b1At as number | null),
    { timeout: REPAINT_SEEN_TIMEOUT_MS, message: `B1 never showed ${shown}` },
  ).not.toBeNull();
}

test('event log: typed edits are logged human intents with exact deltas, Ctrl+Z is an undo intent, and the log replays', async ({ page }) => {
  const errors = await boot(page, 'not-execute');
  await page.locator('#file').setInputFiles(REALTIME_FIXTURE);
  await expect.poll(() => page.evaluate(() =>
    (window as any).__spike.then((s: any) => [s.adapter.cell('Sheet1', 'B1').raw, s.adapter.cell('Sheet1', 'C1').raw]),
  )).toEqual([0, 5]);
  let v = await view(page);
  expect(v.revision).toBe('0');
  expectDisplayed(v, RT_START);
  // Stream log events into the page, as a log panel would.
  await page.evaluate(() => (window as any).__spike.then(async (s: any) => {
    (window as any).__events = [];
    s.client.onEvent((event: unknown) => (window as any).__events.push(event));
    await s.client.subscribe({ events: true });
  }));
  await clickCell(page, 'H5');
  await page.waitForTimeout(400);

  // 1. =A1*2 into B1 through the real cell editor.
  await typeInto(page, 'B1', '=A1*2');
  v = await view(page);
  expect(v.revision).toBe('1');
  expectDisplayed(v, RT_FORMULA);
  expect(v.cells.B1.formula).toBe('=A1*2');

  // 2. 20 into A1; B1 must repaint 40 within the gate of the commit. A frame
  // watcher in the page records when Univer first shows B1 = 40.
  await clickCell(page, 'A1');
  await page.waitForTimeout(150);
  await page.keyboard.type('20', { delay: 15 });
  await page.evaluate(() => (window as any).__spike.then((s: any) => {
    const w = window as any;
    w.__b1At = null;
    const tick = () => {
      if (s.adapter.cell('Sheet1', 'B1').displayed === 40) w.__b1At = performance.now();
      else requestAnimationFrame(tick);
    };
    tick();
  }));
  await page.keyboard.press('Enter');
  await settle(page);
  await waitForB1Paint(page, '40');
  const timing = await page.evaluate(() => (window as any).__spike.then((s: any) => ({
    commitAt: s.adapter.lastCommitAt as number,
    paintAt: s.adapter.lastPaintAt as number,
    seenAt: (window as any).__b1At as number | null,
  })));
  expect(timing.seenAt, 'B1 never showed 40').not.toBeNull();
  const repaintMs = (timing.seenAt as number) - timing.commitAt;
  test.info().annotations.push({ type: 'b1-repaint-ms', description: repaintMs.toFixed(1) });
  test.info().annotations.push({ type: 'forge-response-paint-ms', description: (timing.paintAt - timing.commitAt).toFixed(1) });
  console.log(`event-log: B1 repainted 40 ${repaintMs.toFixed(1)} ms after the A1 commit (Forge response painted at ${(timing.paintAt - timing.commitAt).toFixed(1)} ms)`);
  // The latency gate itself lives in the dedicated repaint test below, which
  // samples several warmed commits; this single first commit after load is
  // recorded for the log but carries cold-start cost on a loaded machine.
  expect(repaintMs).toBeGreaterThanOrEqual(0);
  v = await view(page);
  expect(v.revision).toBe('2');
  expectDisplayed(v, RT_INPUT);

  // 3. Exactly two human intents at revisions 1 and 2, and their calc deltas.
  const readLog = () => page.evaluate(() => (window as any).__spike.then((s: any) => s.client.readLog(0).then((r: any) => r.value.events)));
  let log = await readLog();
  expect(log[0]).toMatchObject({ kind: 'session', op: 'opened', seq: 0, revision: '0', baseline: { kind: 'xlsx', name: 'realtime-chain.xlsx' } });
  let intents = log.filter((e: any) => e.kind === 'intent');
  expect(intents).toHaveLength(2);
  expect(intents.map((e: any) => [e.actor.type, e.status, e.revision])).toEqual([['human', 'applied', '1'], ['human', 'applied', '2']]);
  expect(intents[0].command).toMatchObject({ name: 'edits', source: 'editor', univer: 'sheet.command.set-range-values' });
  expect(intents[0].inputs).toEqual([{ sheet: 'Sheet1', address: 'B1', before: { value: 0 }, after: { formula: 'A1*2' } }]);
  expect(intents[1].inputs).toEqual([{ sheet: 'Sheet1', address: 'A1', before: { value: 10 }, after: { value: 20 } }]);
  const calcs = log.filter((e: any) => e.kind === 'calc');
  expect(calcs.map((e: any) => e.caused_by)).toEqual([[intents[0].id], [intents[1].id]]);
  expect(calcs.map((e: any) => e.revision)).toEqual(['1', '2']);
  expect(calcs.map((e: any) => e.deltas)).toEqual([
    [['Sheet1!B1', 0, 20], ['Sheet1!C1', 5, 25], ['Sheet1!D1', 15, 75], ['Sheet1!E1', 15, 55], ['Sheet1!F1', 45, 185]],
    [['Sheet1!B1', 20, 40], ['Sheet1!C1', 25, 45], ['Sheet1!D1', 75, 135], ['Sheet1!E1', 55, 95], ['Sheet1!F1', 185, 335]],
  ]);

  // 4. Ctrl+Z: a third intent, undo of the A1 event, revision 3, B1 back to 20.
  await page.keyboard.press(process.platform === 'darwin' ? 'Meta+z' : 'Control+z');
  await settle(page);
  v = await view(page);
  expect(v.audit.routed).toContain('univer.command.undo');
  expect(v.revision).toBe('3');
  expect(v.cells.B1.displayed).toBe(20);
  expectDisplayed(v, RT_FORMULA);
  log = await readLog();
  intents = log.filter((e: any) => e.kind === 'intent');
  expect(intents).toHaveLength(3);
  expect(intents[2]).toMatchObject({
    actor: { type: 'human' },
    status: 'applied',
    revision: '3',
    command: { name: 'undo', target: intents[1].id },
    inputs: [{ sheet: 'Sheet1', address: 'A1', before: { value: 20 }, after: { value: 10 } }],
  });
  expect(log.at(-1)).toMatchObject({ kind: 'calc', caused_by: [intents[2].id], revision: '3' });
  // subscribe {events:true} streamed the same events, in order.
  const streamed = await page.evaluate(() => (window as any).__events);
  expect(streamed).toEqual(log);

  // 5. Export with the log and replay it in a fresh worker onto the fixture.
  const fixtureBytes = [...readFileSync(REALTIME_FIXTURE)];
  const replayed = await page.evaluate(async (bytes) => {
    const s = await (window as any).__spike;
    const exported = await s.client.export({ includeLog: true });
    const { client, worker } = s.startForgeWorker();
    const result = await client.replay(new Uint8Array(bytes), exported.value.log);
    worker.terminate();
    return { logName: exported.value.logName, last: JSON.parse(exported.value.log.trim().split('\n').at(-1)), result };
  }, fixtureBytes);
  expect(replayed.logName).toBe('realtime-chain.forge-log.ndjson');
  expect(replayed.last).toMatchObject({ kind: 'session', op: 'exported', revision: '3' });
  expect(replayed.result.ok, JSON.stringify(replayed.result.error)).toBe(true);
  expect(replayed.result.value.revision).toBe('3');
  expect(replayed.result.value.calcEvents.map((c: any) => c.deltas)).toEqual(log.filter((e: any) => e.kind === 'calc').map((e: any) => e.deltas));
  ADDRESSES.forEach((address, i) => expect(replayed.result.value.values[`Sheet1!${address}`]).toBe(RT_FORMULA[i]));

  expectUniverNeverCalculated(v);
  expect(errors).toEqual([]);
});

test('repaint latency: a typed input commit repaints its dependent within the gate (median of warmed samples)', async ({ page }) => {
  const errors = await boot(page, 'not-execute');
  await page.locator('#file').setInputFiles(REALTIME_FIXTURE);
  await expect.poll(() => page.evaluate(() =>
    (window as any).__spike.then((s: any) => s.adapter.cell('Sheet1', 'B1').raw),
  )).toBe(0);
  await clickCell(page, 'H5');
  await page.waitForTimeout(400);
  await typeInto(page, 'B1', '=A1*2');
  expect((await view(page)).cells.B1.formula).toBe('=A1*2');

  const samples: number[] = [];
  for (let i = 0; i < REPAINT_WARMUPS + REPAINT_SAMPLES; i++) {
    const input = 21 + i;
    await clickCell(page, 'A1');
    await page.waitForTimeout(150);
    await page.keyboard.type(String(input), { delay: 15 });
    await page.evaluate((want) => (window as any).__spike.then((s: any) => {
      const w = window as any;
      w.__b1At = null;
      const tick = () => {
        if (s.adapter.cell('Sheet1', 'B1').displayed === want) w.__b1At = performance.now();
        else requestAnimationFrame(tick);
      };
      tick();
    }), input * 2);
    await page.keyboard.press('Enter');
    await settle(page);
    await waitForB1Paint(page, String(input * 2));
    const timing = await page.evaluate(() => (window as any).__spike.then((s: any) => ({
      commitAt: s.adapter.lastCommitAt as number,
      seenAt: (window as any).__b1At as number | null,
    })));
    expect(timing.seenAt, `B1 never showed ${input * 2}`).not.toBeNull();
    const ms = (timing.seenAt as number) - timing.commitAt;
    expect(ms).toBeGreaterThanOrEqual(0);
    if (i >= REPAINT_WARMUPS) samples.push(ms);
  }
  const sorted = [...samples].sort((a, b) => a - b);
  const median = sorted[Math.floor(sorted.length / 2)];
  test.info().annotations.push({ type: 'b1-repaint-ms-samples', description: samples.map((m) => m.toFixed(1)).join(',') });
  test.info().annotations.push({ type: 'b1-repaint-ms-median', description: median.toFixed(1) });
  console.log(`repaint: B1 samples ${samples.map((m) => m.toFixed(1)).join(', ')} ms, median ${median.toFixed(1)} ms (gate ${REPAINT_GATE_MS})`);
  expect(median).toBeLessThan(REPAINT_GATE_MS);
  expect(sorted.at(-1) as number).toBeLessThan(REPAINT_CEILING_MS);
  expect((await view(page)).cells.B1.displayed).toBe((21 + REPAINT_WARMUPS + REPAINT_SAMPLES - 1) * 2);
});

test('text columns: a cell typed where none existed inherits its Text (@) row or column format', async ({ page }) => {
  const errors = await boot(page, 'not-execute');
  await page.locator('#file').setInputFiles('../../fixtures/corpus/hb_text_columns.xlsx');
  await expect.poll(() => page.evaluate(() =>
    (window as any).__spike.then((s: any) => s.adapter.cell('Codes', 'A2').raw),
  )).toBe('00017');
  const layout = await page.evaluate(() => (window as any).__spike.then(async (s: any) =>
    (await s.client.snapshot()).value.sheets[0].textFormat));
  expect(layout).toEqual({ columns: [[1, 1]], rows: [5], generalRows: [6] });
  // Column A is Text: new cells there keep what was typed as text.
  await typeInto(page, 'A4', '00123');
  // Row 5 is Text across every column; row 6's own number format wins over column A.
  await typeInto(page, 'E5', '42');
  await typeInto(page, 'A6', '8');
  // Column B has no style; A3 existed with its own General format.
  await typeInto(page, 'B4', '5');
  await typeInto(page, 'A3', '7');
  const cells = await page.evaluate(() => (window as any).__spike.then(async (s: any) =>
    (await s.client.snapshot()).value.sheets[0].cells));
  expect(cells.A4).toMatchObject({ value: '00123' });
  expect(cells.E5).toMatchObject({ value: '42' });
  expect(cells.A6).toMatchObject({ value: 8 });
  expect(cells.B4).toMatchObject({ value: 5 });
  expect(cells.A3).toMatchObject({ value: 7 });
  const notices = await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.notices as string[]));
  expect(notices.filter((n: string) => n.startsWith('Change not applied'))).toEqual([]);
  expect(errors).toEqual([]);
});

// The default URL is the user view: plain labels, no engine names, no raw
// revision, no mode selector. `?dev=1` (or any non-default `?mode=`) adds the
// Developer panel with those controls.
test('status: Opening workbook… until the sample is ready', async ({ page }) => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  expect(html, 'the markup shows Opening workbook… before script runs').toMatch(
    /id="calc-state"[^>]*data-state="busy"[^>]*>Opening workbook…/,
  );
  expect(html).toContain('aria-busy="true"');
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  const calc = page.locator('#calc-state');
  const opening = (await calc.textContent()) === 'Opening workbook…';
  if (opening) {
    await expect(calc).toHaveAttribute('data-state', 'busy');
    await expect(page.locator('#status')).toHaveAttribute('aria-busy', 'true');
    await expect(page.locator('#status')).not.toHaveAttribute('data-ready');
  }
  await page.evaluate(() => (window as any).__spike.then(() => undefined));
  await expect(page.locator('#status')).toHaveText('univer-spike-chain.xlsx · All changes calculated · Version 0');
  await expect(page.locator('#status')).toHaveAttribute('data-ready', '');
  await expect(page.locator('#status')).toHaveAttribute('aria-busy', 'false');
  await expect(page.locator('#calc-state')).toHaveAttribute('data-state', 'ready');
});

test('toolbar: the default view hides developer controls and ?dev=1 shows them', async ({ page }) => {
  const userView = async () => {
    const bar = (await page.locator('#bar').innerText()) + '\n' + (await page.locator('#privacy').innerText());
    return {
      bar,
      modeVisible: await page.locator('#mode').isVisible(),
      developerVisible: await page.locator('#developer').isVisible(),
      issuesVisible: (await page.locator('#formula-issues').isVisible()) || (await page.locator('#issues-toggle').isVisible()),
      xlookupNoteVisible: await page.locator('#formula-support').isVisible(),
      title: await page.title(),
    };
  };
  await page.goto('/');
  await page.evaluate(() => (window as any).__spike.then(() => undefined));
  await expect(page.locator('#status')).toHaveText('univer-spike-chain.xlsx · All changes calculated · Version 0');
  const plain = await userView();
  expect(plain.modeVisible, 'mode selector').toBe(false);
  expect(plain.developerVisible, 'Developer panel').toBe(false);
  expect(plain.xlookupNoteVisible, 'XLOOKUP subset note').toBe(false);
  expect(plain.issuesVisible, 'Formula issues with no issues').toBe(false);
  expect(plain.bar).not.toContain('(Forge)');
  expect(plain.bar).not.toMatch(/\br\d+\b/);
  expect(plain.bar).not.toContain('not-execute');
  expect(plain.title).toBe('univer-spike-chain.xlsx · Workbook Forge');
  for (const label of ['Workbook Forge', 'New workbook', 'Open .xlsx', 'Download .xlsx', 'Undo', 'Redo', 'Your workbook stays on this device. Use Download to save a copy.']) {
    expect(plain.bar).toContain(label);
  }
  expect(plain.bar).not.toContain('Open .xlsx…');
  await expect(page.locator('#undo')).toHaveAttribute('title', 'Undo (Ctrl+Z or Cmd+Z)');
  await expect(page.locator('#undo')).toHaveAttribute('aria-keyshortcuts', 'Control+Z Meta+Z');
  await expect(page.locator('#redo')).toHaveAttribute('title', 'Redo (Ctrl+Y or Cmd+Y)');
  await expect(page.locator('#redo')).toHaveAttribute('aria-keyshortcuts', 'Control+Y Meta+Y');
  await expect(page.locator('#export')).toHaveAttribute('title', 'Save a copy to this device (Ctrl+S or Cmd+S)');
  await expect(page.locator('#file')).toHaveAttribute('aria-keyshortcuts', 'Control+O Meta+O');
  await expect(page.locator('label.file')).toHaveAttribute('title', 'Open an .xlsx file from this device, or drop one on the page (Ctrl+O or Cmd+O)');
  await expect(page.locator('#functions-toggle')).toHaveAttribute('title', 'Functions Workbook Forge calculates');
  const themeLabel = await page.locator('#theme-toggle').getAttribute('aria-label');
  expect(themeLabel).toMatch(/^Switch to (light|dark) theme$/);
  await expect(page.locator('#theme-toggle')).toHaveAttribute('title', themeLabel ?? '');
  expect(await page.evaluate(() => (window as any).__spike.then((s: any) => s.mode))).toBe('not-execute');

  // ?mode=not-execute is the same user view.
  await page.goto('/?mode=not-execute');
  await page.evaluate(() => (window as any).__spike.then(() => undefined));
  expect(await page.locator('#developer').isVisible()).toBe(false);

  for (const url of ['/?dev=1', '/?mode=load-only']) {
    await page.goto(url);
    await page.evaluate(() => (window as any).__spike.then(() => undefined));
    await expect(page.locator('#developer')).toBeVisible();
    expect(await page.locator('#mode').isVisible(), `${url}: mode selector before opening`).toBe(false);
    await page.locator('#developer > summary').click();
    await expect(page.locator('#mode')).toBeVisible();
    const expectedMode = url.includes('load-only') ? 'load-only' : 'not-execute';
    await expect(page.locator('#mode')).toHaveValue(expectedMode);
    await expect(page.locator('#dev-revision')).toHaveText(`Forge r0 · mode ${expectedMode}`);
    await expect(page.locator('#dev-source')).toContainText('univer-spike-chain.xlsx');
    await expect(page.locator('#formula-support')).toContainText('XLOOKUP subset');
    // The user-facing labels stay plain in dev mode too.
    expect(await page.locator('#bar').innerText()).not.toContain('(Forge)');
  }
});

// Nothing is stored, so a change that has not been downloaded exists only in
// this tab. The status line and the tab title say so, and leaving the page
// asks first. Downloading, New and Open start from a kept copy again.
test('unsaved changes: the status line marks them, leaving the page asks first, and Download clears the mark', async ({ page }) => {
  await boot(page, 'not-execute');
  const status = page.locator('#status');
  const leaving = () =>
    page.evaluate(() => {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    });
  await expect(status).toHaveText('univer-spike-chain.xlsx · All changes calculated · Version 0');
  expect(await leaving(), 'leaving with nothing changed').toBe(false);

  await typeInto(page, 'A1', '20');
  await expect(status).toHaveText('univer-spike-chain.xlsx · All changes calculated · Version 1 · Not downloaded');
  expect(await page.title()).toBe('• univer-spike-chain.xlsx · Workbook Forge');
  expect(await leaving(), 'leaving with a change not downloaded').toBe(true);

  const [download] = await Promise.all([page.waitForEvent('download'), page.locator('#export').click()]);
  expect(download.suggestedFilename()).toBe('univer-spike-chain.xlsx');
  await expect(status).toHaveText('univer-spike-chain.xlsx · All changes calculated · Version 1');
  expect(await page.title()).toBe('univer-spike-chain.xlsx · Workbook Forge');
  expect(await leaving(), 'leaving after Download').toBe(false);

  // Undo is a new version, so it is a change to download too.
  await page.locator('#undo').click();
  await settle(page);
  await expect(status).toHaveText('univer-spike-chain.xlsx · All changes calculated · Version 2 · Not downloaded');

  await page.locator('#new').click();
  await page.locator('#replace-discard').click();
  await expect(status).toHaveText('New workbook · All changes calculated · Version 0');
  expect(await leaving(), 'leaving a new blank workbook').toBe(false);

  // A real close runs the browser's own leave-page prompt.
  await page.waitForFunction(() => (window as any).__spike.then((s: any) => s.adapter.docUnitIds().length === 2), null, { timeout: 15_000 });
  await page.waitForTimeout(400);
  await typeInto(page, 'A1', '5');
  await expect(status).toHaveText('New workbook · All changes calculated · Version 1 · Not downloaded');
  const prompt = new Promise<string>((resolve) => page.once('dialog', (dialog) => {
    resolve(dialog.type());
    void dialog.accept();
  }));
  await page.close({ runBeforeUnload: true });
  expect(await prompt).toBe('beforeunload');
});

// New workbook, Open and a drop would throw away the only copy of a version
// that has not been downloaded, so they ask first in a modal dialog.
test('replacing a workbook with a change not downloaded asks first: Cancel and Escape keep it, Discard replaces it, Download first saves and then replaces', async ({ page }) => {
  const errors = await boot(page, 'not-execute');
  const status = page.locator('#status');
  const dialog = page.getByRole('dialog', { name: 'Changes not downloaded' });
  const a1 = () => page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.cell('Sheet1', 'A1').raw));
  const STYLES = '../../fixtures/corpus/op_styles_number_formats.xlsx';

  // Nothing changed: New replaces at once.
  await page.locator('#new').click();
  await expect(status).toHaveText('New workbook · All changes calculated · Version 0');
  await expect(dialog).toBeHidden();
  await page.waitForFunction(() => (window as any).__spike.then((s: any) => s.adapter.docUnitIds().length === 2), null, { timeout: 15_000 });
  await page.waitForTimeout(400);
  await typeInto(page, 'A1', '5');
  const changed = 'New workbook · All changes calculated · Version 1 · Not downloaded';
  await expect(status).toHaveText(changed);

  // New asks. The focus starts on Download first; the keyboard stays in the
  // dialog, so typed characters do not reach the grid. Escape keeps the workbook.
  await page.locator('#new').click();
  await expect(dialog).toBeVisible();
  await expect(dialog).toHaveAttribute('open', '');
  await expect(page.locator('#replace-text')).toHaveText(
    'Version 1 of New workbook has not been downloaded, and this page stores nothing. Starting a new workbook replaces it. Download a copy first, or discard the changes?',
  );
  await expect(page.locator('#replace-download')).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(page.locator('#replace-discard')).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(page.locator('#replace-cancel')).toBeFocused();
  await page.keyboard.type('9');
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(page.locator('#new')).toBeFocused();
  await settle(page);
  await expect(status).toHaveText(changed);
  expect(await a1()).toBe(5);

  // Open asks too, naming the file; Cancel keeps the workbook and the same
  // file can be chosen again.
  await page.locator('#file').setInputFiles(STYLES);
  await expect(dialog).toBeVisible();
  await expect(page.locator('#replace-text')).toContainText('Opening op_styles_number_formats.xlsx replaces it.');
  await page.locator('#replace-cancel').click();
  await expect(dialog).toBeHidden();
  await expect(status).toHaveText(changed);
  expect(await a1()).toBe(5);

  // Cancel and then New in one go: the dialog's close event from the Cancel
  // arrives after the next question is open, and must not answer it.
  await page.locator('#file').setInputFiles(STYLES);
  await expect(dialog).toBeVisible();
  await page.evaluate(() => {
    document.getElementById('replace-cancel')!.click();
    document.getElementById('new')!.click();
  });
  await expect(page.locator('#replace-text')).toContainText('Starting a new workbook replaces it.');
  await page.waitForTimeout(300);
  await expect(dialog).toBeVisible();
  await page.locator('#replace-discard').click();
  await expect(status).toHaveText('New workbook · All changes calculated · Version 0');
  await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.edit([{ sheet: 'Sheet1', address: 'A1', value: 5 }], 'confirm')));
  await expect(status).toHaveText(changed);

  // Discard changes opens the file.
  await page.locator('#file').setInputFiles(STYLES);
  await expect(dialog).toBeVisible();
  await page.locator('#replace-discard').click();
  await expect(status, errors.join('\n')).toHaveText('op_styles_number_formats.xlsx · All changes calculated · Version 0');

  // A drop asks as well. Download first saves the current version under its
  // own name, then opens the dropped file.
  await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.edit([{ sheet: 'Formats', address: 'C1', value: 7 }], 'confirm')));
  await expect(status).toHaveText('op_styles_number_formats.xlsx · All changes calculated · Version 1 · Not downloaded');
  const transfer = await page.evaluateHandle((base64) => {
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    const data = new DataTransfer();
    data.items.add(new File([bytes], 'univer-spike-chain.xlsx'));
    return data;
  }, readFileSync('../../fixtures/univer-spike-chain.xlsx').toString('base64'));
  await page.dispatchEvent('#app', 'drop', { dataTransfer: transfer });
  await expect(page.locator('#replace-text')).toContainText('Version 1 of op_styles_number_formats.xlsx has not been downloaded');
  const [download] = await Promise.all([page.waitForEvent('download'), page.locator('#replace-download').click()]);
  expect(download.suggestedFilename()).toBe('op_styles_number_formats.xlsx');
  // The saved copy is the version with the typed 7, read back in a fresh worker.
  const saved = readFileSync(await download.path()).toString('base64');
  const reopened = await page.evaluate(async (base64) => {
    const s = await (window as any).__spike;
    const { client, worker } = s.startForgeWorker();
    await client.open(Uint8Array.from(atob(base64), (c) => c.charCodeAt(0)));
    const snapshot = await client.snapshot();
    worker.terminate();
    return snapshot.value.sheets[0].cells.C1?.value;
  }, saved);
  expect(reopened).toBe(7);
  await expect(status).toHaveText('univer-spike-chain.xlsx · All changes calculated · Version 0');
  expect(await a1()).toBe(10);
});

// Undo and Redo are offered only when Forge has a step to take back or
// forward. Fixture: A1 = 10 and B1 = A1*2, so B1 is 20, and 40 with A1 = 20.
test('undo and redo: the buttons are disabled with nothing to take back or forward, follow each step, and a mouse click leaves the keyboard on the grid', async ({ page }) => {
  await boot(page, 'not-execute');
  const undo = page.locator('#undo');
  const redo = page.locator('#redo');
  const focused = () => page.evaluate(() => document.activeElement?.id ?? '');
  const held = () =>
    page.evaluate(() => (window as any).__spike.then((s: any) => ['A1', 'A2', 'B1'].map((address) => s.adapter.cell('Sheet1', address).raw)));

  await expect(undo).toBeDisabled();
  await expect(redo).toBeDisabled();
  await typeInto(page, 'A1', '20');
  await expect(undo).toBeEnabled();
  await expect(redo).toBeDisabled();
  await typeInto(page, 'A2', '5');
  expect(await held()).toEqual([20, 5, 40]);

  // A mouse click on Undo takes back A2 and returns the keyboard to the grid,
  // so Ctrl+Z there takes back A1. Then nothing is left to undo.
  await undo.click();
  await settle(page);
  await expect(redo).toBeEnabled();
  expect(await focused()).toBe('__editor___INTERNAL_EDITOR__DOCS_NORMAL');
  await page.keyboard.press(process.platform === 'darwin' ? 'Meta+z' : 'Control+z');
  await settle(page);
  expect(await held()).toEqual([10, null, 20]);
  await expect(undo).toBeDisabled();
  await expect(redo).toBeEnabled();

  // From the keyboard the focus stays on Redo, and when the last step is
  // redone and Redo is disabled, the focus moves to Undo instead of being lost.
  await redo.focus();
  await page.keyboard.press('Enter');
  await settle(page);
  await expect(redo).toBeFocused();
  await page.keyboard.press('Enter');
  await settle(page);
  expect(await held()).toEqual([20, 5, 40]);
  await expect(redo).toBeDisabled();
  await expect(undo).toBeFocused();

  // A new edit after an undo clears what could be redone.
  await page.keyboard.press('Enter');
  await settle(page);
  await expect(redo).toBeEnabled();
  await typeInto(page, 'A3', '1');
  await expect(redo).toBeDisabled();
  await expect(undo).toBeEnabled();

  // A fresh workbook has nothing to undo, and Ctrl+Z still says so.
  await Promise.all([page.waitForEvent('download'), page.locator('#export').click()]);
  await page.locator('#new').click();
  await expect(page.locator('#status')).toHaveText('New workbook · All changes calculated · Version 0');
  await expect(undo).toBeDisabled();
  await expect(redo).toBeDisabled();
  await page.waitForFunction(() => (window as any).__spike.then((s: any) => s.adapter.docUnitIds().length === 2), null, { timeout: 15_000 });
  await focusGrid(page);
  await page.keyboard.press(process.platform === 'darwin' ? 'Meta+z' : 'Control+z');
  await expect(page.locator('#notices')).toHaveText('Nothing to undo.');
});

// Formula issues lists Forge's calculation diagnostics, e.g. an XLOOKUP
// wildcard match with binary search_mode or a function Forge does not implement. The
// app bar button shows only while there are some; its panel lists each one,
// and clicking one selects the cell.
// Excel saves with Ctrl+S and opens with Ctrl+O. In a browser those keys save
// this page or open a file in its place, so Formula Lab takes them.
test('keyboard save and open: Ctrl+S downloads and Ctrl+O opens instead of the browser, and a value still being typed is kept first', async ({ page }) => {
  const errors = await boot(page, 'not-execute');
  const status = page.locator('#status');
  const dialog = page.getByRole('dialog', { name: 'Changes not downloaded' });
  const STYLES = '../../fixtures/corpus/op_styles_number_formats.xlsx';
  const editing = () => page.evaluate(() => (window as any).__spike.then((s: any) => s.host.univerAPI.getActiveWorkbook().isCellEditing()));
  const selected = () =>
    page.evaluate(() => (window as any).__spike.then((s: any) => s.host.univerAPI.getActiveWorkbook().getActiveSheet().getSelection().getActiveRange().getA1Notation()));
  const startTyping = async (address: string, text: string) => {
    await clickCell(page, address);
    await page.waitForTimeout(150);
    await page.keyboard.type(text, { delay: 15 });
    expect(await editing()).toBe(true);
  };
  /** A1 in the downloaded copy, read back in a fresh worker. */
  const savedA1 = async (download: Download) => {
    const saved = readFileSync(await download.path()).toString('base64');
    return page.evaluate(async (base64) => {
      const s = await (window as any).__spike;
      const { client, worker } = s.startForgeWorker();
      await client.open(Uint8Array.from(atob(base64), (c) => c.charCodeAt(0)));
      const snapshot = await client.snapshot();
      worker.terminate();
      return snapshot.value.sheets[0].cells.A1?.value;
    }, saved);
  };

  // Ctrl+S while 20 is still being typed into A1: the value is committed, as
  // Enter would, and is in the copy. The browser does not save the page.
  await startTyping('A1', '20');
  await page.evaluate(() => {
    const probe = (event: KeyboardEvent) => {
      if (event.key !== 's') return;
      window.removeEventListener('keydown', probe, true);
      setTimeout(() => ((window as any).__ctrlSPrevented = event.defaultPrevented));
    };
    window.addEventListener('keydown', probe, true);
  });
  const [first] = await Promise.all([page.waitForEvent('download'), page.keyboard.press('Control+s')]);
  await expect.poll(() => page.evaluate(() => (window as any).__ctrlSPrevented)).toBe(true);
  expect(first.suggestedFilename()).toBe('univer-spike-chain.xlsx');
  expect(await savedA1(first)).toBe(20);
  expect(await editing()).toBe(false);
  expect(await selected()).toBe('A2');
  await expect(status).toHaveText('univer-spike-chain.xlsx · All changes calculated · Version 1');
  expect((await view(page)).cells.B1.displayed).toBe(40);

  // Clicking Download while typing keeps the value too.
  await startTyping('A1', '30');
  const [second] = await Promise.all([page.waitForEvent('download'), page.locator('#export').click()]);
  expect(await savedA1(second)).toBe(30);
  await expect(status).toHaveText('univer-spike-chain.xlsx · All changes calculated · Version 2');

  // Ctrl+O opens the file picker. The value being typed is committed before
  // the workbook is replaced, so Open asks first.
  await startTyping('A1', '40');
  const [chooser] = await Promise.all([page.waitForEvent('filechooser'), page.keyboard.press('Control+o')]);
  await chooser.setFiles(STYLES);
  await expect(dialog).toBeVisible();
  await expect(page.locator('#replace-text')).toContainText('Version 3 of univer-spike-chain.xlsx has not been downloaded');
  // While the dialog is open the keys do nothing.
  let reacted = 0;
  page.on('download', () => (reacted += 1));
  page.on('filechooser', () => (reacted += 1));
  await page.keyboard.press('Control+s');
  await page.keyboard.press('Control+o');
  await page.waitForTimeout(500);
  expect(reacted).toBe(0);
  await expect(page.locator('#replace-download')).toBeFocused();
  await page.locator('#replace-discard').click();
  await expect(status, errors.join('\n')).toHaveText('op_styles_number_formats.xlsx · All changes calculated · Version 0');
});

test('formula issues: refused formulas are counted and listed, clicking one selects its cell, and the button hides when fixed', async ({ page }) => {
  await boot(page, 'not-execute');
  await page.locator('#new').click();
  await page.waitForFunction(
    () => (window as any).__spike.then((s: any) => s.adapter.docUnitIds().length === 2),
    null,
    { timeout: 15_000 },
  );
  await page.waitForTimeout(400);
  await expect(page.locator('#status')).toHaveText('New workbook · All changes calculated · Version 0');
  await expect(page.locator('#issues-toggle')).toBeHidden();
  await expect(page.locator('#formula-issues')).toBeHidden();
  await typeInto(page, 'C1', 'pear');
  await typeInto(page, 'D1', '3');
  await typeInto(page, 'E1', '=XLOOKUP("p*",C1:C2,D1:D2,,2,2)');
  await expect(page.locator('#issues-toggle')).toBeVisible();
  await expect(page.locator('#formula-issue-count')).toHaveText('1');
  await page.locator('#issues-toggle').click();
  await expect(page.locator('#formula-issues')).toBeVisible();
  await expect(page.locator('#panel-title')).toHaveText('Formula issues');
  await expect(page.locator('#issues-toggle')).toHaveAttribute('aria-label', '1 formula could not be calculated');
  await expect(page.locator('#panel-close')).toHaveAttribute('aria-label', 'Close Formula issues');
  await expect(page.locator('#formula-issue-list')).toContainText('Sheet1!E1');
  await expect(page.locator('#formula-issue-list')).toContainText('XLOOKUP binary search_mode supports exact match_mode only');

  // A function outside the catalog (BESSELJ is an Excel function Forge does
  // not implement) is refused the same way, and its cell stays blank.
  await typeInto(page, 'F1', '=BESSELJ(D1,1)');
  await expect(page.locator('#formula-issue-count')).toHaveText('2');
  await expect(page.locator('#issues-toggle')).toHaveAttribute('aria-label', '2 formulas could not be calculated');
  await expect(page.locator('#formula-issue-list')).toContainText('Sheet1!F1');
  await expect(page.locator('#formula-issue-list')).toContainText('unsupported function BESSELJ');
  expect(await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.cell('Sheet1', 'F1')))).toEqual({
    raw: null,
    displayed: null,
    formula: '=BESSELJ(D1,1)',
  });

  // Clicking an issue moves the selection to its cell.
  await clickCell(page, 'A1');
  await page.locator('#formula-issue-list .issue', { hasText: 'Sheet1!E1' }).click();
  await expect.poll(() => page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.formulaBarText()))).toBe('=XLOOKUP("p*",C1:C2,D1:D2,,2,2)');

  // The panel narrows the grid, so cells are found again from the canvas.
  await typeInto(page, 'E1', '=XLOOKUP("pear",C1:C2,D1:D2)');
  await expect(page.locator('#formula-issue-count')).toHaveText('1');
  await typeInto(page, 'F1', '=D1*2');
  await expect(page.locator('#issues-toggle')).toBeHidden();
  await expect(page.locator('#formula-issues')).toBeHidden();
  await expect(page.locator('#panel')).toBeHidden();
  // Independent arithmetic: D1 = 3, so the lookup is 3 and F1 = 3 * 2 = 6.
  expect(await page.evaluate(() => (window as any).__spike.then((s: any) => [s.adapter.cell('Sheet1', 'E1').raw, s.adapter.cell('Sheet1', 'F1').raw]))).toEqual([3, 6]);
  await expect(page.locator('#status')).toHaveText(/^New workbook · All changes calculated · Version \d+ · Not downloaded$/);
});

// A workbook's look comes through: number formats, bold, colors, alignment
// and column widths. Expected values are read from the fixture's XML
// (fixtures/corpus/op_styles_number_formats.xlsx), not from either engine:
//   <col min=1 width=18>, <col min=2 width=22>
//   A1 s=1: bold, font color FF1F4E79
//   B1 s=2: 45351 as yyyy-mm-dd (45292 is 2024-01-01, plus 59 days), fill FFFFF2CC, right
//   B4 s=5: 0.1275 as 0.00%;  B5: 1234.5 as "$"#,##0.00
//   B6: -42.75 as #,##0.00;[Red]-#,##0.00;  B10: 9876543.21 as #,##0, (thousands)
//   B8: 0.375 as # ?/?;  B11: 1.75 days as [h]:mm
test('display: an opened workbook keeps its number formats, cell styles and column widths, and exports the same values', async ({ page }) => {
  const errors = await boot(page, 'not-execute');
  await page.locator('#file').setInputFiles('../../fixtures/corpus/op_styles_number_formats.xlsx');
  await expect(page.locator('#status')).toHaveText('op_styles_number_formats.xlsx · All changes calculated · Version 0');
  await expect(page).toHaveTitle('op_styles_number_formats.xlsx · Workbook Forge');
  const seen = await page.evaluate(() =>
    (window as any).__spike.then((s: any) => {
      const sheet = s.host.univerAPI.getActiveWorkbook().getActiveSheet();
      const shown = (address: string) => sheet.getRange(address).getDisplayValue();
      return {
        sheet: sheet.getSheetName(),
        widths: [sheet.getColumnWidth(0), sheet.getColumnWidth(1), sheet.getColumnWidth(2)],
        a1: sheet.getRange('A1').getCellStyleData(),
        b1: sheet.getRange('B1').getCellStyleData(),
        shown: ['B1', 'B4', 'B5', 'B6', 'B8', 'B10', 'B11'].map(shown),
        forge: ['B1', 'B4', 'B6'].map((address) => s.adapter.cell('Formats', address).raw),
        divergence: s.adapter.divergence(),
        notices: s.adapter.notices,
      };
    }),
  );
  expect(seen.sheet).toBe('Formats');
  // Excel column widths are in characters; the view draws 7px per character.
  // Column C has no width in the file and keeps the default 88px.
  expect(seen.widths).toEqual([18 * 7, 22 * 7, 88]);
  expect(seen.a1).toEqual({ bl: 1, cl: { rgb: '#1F4E79' } });
  expect(seen.b1).toEqual({ n: { pattern: 'yyyy-mm-dd' }, bg: { rgb: '#FFF2CC' }, ht: 3 });
  // '# ?/?' pads the absent whole-number part with the space from the code.
  expect(seen.shown).toEqual(['2024-02-29', '12.75%', '$1,234.50', '-42.75', ' 3/8', '9,877', '42:00']);
  // The format changes what is drawn, never the value Forge holds.
  expect(seen.forge).toEqual([45351, 0.1275, -42.75]);
  expect(seen.divergence).toEqual([]);
  expect(seen.notices).toEqual([]);
  expect(errors).toEqual([]);
});

// Dates in a workbook that uses the 1904 date system. Microsoft, "Date systems
// in Excel" (support.microsoft.com, article
// e7fe7167-48a9-4b96-bb53-5612a800b487): "In the 1904 date system, dates are
// calculated by using January 1, 1904, as a starting point. When you enter a
// date, it is converted into a serial number that represents the number of
// days elapsed since January 1, 1904. For example, if you enter July 5, 2011,
// Excel converts the date to the serial number 39267." and "The difference
// between the two date systems is 1,462 days."
//
// Both fixtures carry <workbookPr date1904="1"> and format A1 as yyyy-mm-dd.
// Worked by hand: 1904 to 2020 is 117 years holding 30 leap days (1904, 1908,
// ... 2020), 117 * 365 + 30 = 42,735 days, so serial 42735 is 2021-01-01.
//   op_1904_dates.xlsx Log!A1 = 42886: 42886 - 42735 = 151 = 31 + 28 + 31 +
//     30 + 31 (January to May 2021), so 2021-06-01. Read with the 1900 system
//     it is 1,462 days (four years and a day) earlier: 2017-05-31.
//   xw_1904_dates.xlsx Calendar!A1 = 43236: 2021 has 365 days, so serial
//     43100 is 2022-01-01; 43236 - 43100 = 136 = 31 + 28 + 31 + 30 + 16, so
//     2022-05-17.
//   39267 is Microsoft's own example above: 2011-07-05.
// The fixtures' formula (C1 = A1+B1) is not calculated: Forge does not
// calculate formulas in a 1904 workbook, so the cell stays empty and Formula
// issues lists it.
test('display: a workbook that uses the 1904 date system shows its dates counted from January 1, 1904, and a 1900 workbook opened after it is unchanged', async ({ page }) => {
  const errors = await boot(page, 'not-execute');
  const dates = (sheetName: string) =>
    page.evaluate((sheetName) =>
      (window as any).__spike.then((s: any) => {
        const sheet = s.host.univerAPI.getActiveWorkbook().getActiveSheet();
        return {
          sheet: sheet.getSheetName(),
          shown: ['A1', 'B1', 'C1'].map((address) => sheet.getRange(address).getDisplayValue()),
          forge: ['A1', 'B1', 'C1'].map((address) => s.adapter.cell(sheetName, address).raw),
          divergence: s.adapter.divergence(),
        };
      }), sheetName);

  await page.locator('#file').setInputFiles('../../fixtures/corpus/op_1904_dates.xlsx');
  await expect(page.locator('#status')).toHaveText('op_1904_dates.xlsx · All changes calculated · Version 0');
  // The date is drawn from the same stored number: nothing is converted.
  expect(await dates('Log')).toEqual({ sheet: 'Log', shown: ['2021-06-01', '3', ''], forge: [42886, 3, null], divergence: [] });
  await expect(page.locator('#formula-issue-count')).toHaveText('1');
  await expect(page.locator('#formula-issue-list')).toHaveText('Log!C11904 date-system formula calculation is unsupported');

  // A new number in the date cell is read the same way.
  await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.edit([{ sheet: 'Log', address: 'A1', value: 39267 }], '1904 serial')));
  await expect(page.locator('#status')).toHaveText('op_1904_dates.xlsx · All changes calculated · Version 1 · Not downloaded');
  expect(await dates('Log')).toEqual({ sheet: 'Log', shown: ['2011-07-05', '3', ''], forge: [39267, 3, null], divergence: [] });

  await page.locator('#file').setInputFiles('../../fixtures/corpus/xw_1904_dates.xlsx');
  await page.locator('#replace-discard').click();
  await expect(page.locator('#status')).toHaveText('xw_1904_dates.xlsx · All changes calculated · Version 0');
  expect(await dates('Calendar')).toEqual({ sheet: 'Calendar', shown: ['2022-05-17', '10', ''], forge: [43236, 10, null], divergence: [] });

  // The date system belongs to the workbook, not the page: a 1900 workbook
  // opened next reads 45351 as 2024-02-29 (see the display test above).
  await page.locator('#file').setInputFiles('../../fixtures/corpus/op_styles_number_formats.xlsx');
  await expect(page.locator('#status')).toHaveText('op_styles_number_formats.xlsx · All changes calculated · Version 0');
  const after = await page.evaluate(() =>
    (window as any).__spike.then((s: any) => {
      const sheet = s.host.univerAPI.getActiveWorkbook().getActiveSheet();
      return { shown: sheet.getRange('B1').getDisplayValue(), forge: s.adapter.cell('Formats', 'B1').raw };
    }),
  );
  expect(after).toEqual({ shown: '2024-02-29', forge: 45351 });
  expectUniverNeverCalculated(await view(page));
  expect(errors).toEqual([]);
});

// The status bar totals the selection from Forge's values. Fixture row 1 is
// 10, 20, 25, 75, 55, 185: A1:C1 sums to 55 over 3 cells (average 55/3 =
// 18.3333333333 at twelve significant digits); one cell shows no totals.
test('status bar: a selection shows Average, Count and Sum, and follows edits and a new workbook', async ({ page }) => {
  await boot(page, 'not-execute');
  const stats = page.locator('#selection-stats');
  await clickCell(page, 'A1');
  await expect(stats).toHaveText('');
  await page.keyboard.down('Shift');
  await clickCell(page, 'C1');
  await page.keyboard.up('Shift');
  await expect(stats).toHaveText('Average 18.3333333333Count 3Sum 55');
  // A1 = 20 makes B1 = 40 and C1 = 45: sum 105, average 35.
  await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.edit([{ sheet: 'Sheet1', address: 'A1', value: 20 }], 'totals')));
  await expect(stats).toHaveText('Average 35Count 3Sum 105');
  await page.locator('#new').click();
  await page.locator('#replace-discard').click();
  await expect(page.locator('#status')).toHaveText('New workbook · All changes calculated · Version 0');
  await expect(stats).toHaveText('');
});

// The Bindings panel mounts a generated bound-form. The built-in sample has
// no declared bindings (empty state). Opening the operating-scenario export
// attaches that companion and shows observed input/output values.
test('bindings: the panel lists declared inputs and outputs from the generated manifest', async ({ page }) => {
  await boot(page, 'not-execute');
  await expect(page.locator('#panel')).toBeHidden();
  await page.locator('#bindings-toggle').click();
  await expect(page.locator('#bound-form')).toBeVisible();
  await expect(page.locator('#bindings-toggle')).toHaveAttribute('aria-expanded', 'true');
  await expect(page.locator('#panel-title')).toHaveText('univer-spike-chain');
  await expect(page.locator('#bound-form-note')).toContainText('does not calculate');
  await expect(page.locator('#bound-form-list .vm-empty')).toHaveText(
    'This workbook has no declared input or output bindings.',
  );
  await page.locator('#panel-close').click();
  await expect(page.locator('#panel')).toBeHidden();

  const bytes = readFileSync('../../receipts/canonical-operating-scenario/operating-scenario.exported.xlsx');
  await page.evaluate(async (b64) => {
    const binary = atob(b64);
    const data = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) data[i] = binary.charCodeAt(i);
    const file = new File([data], 'operating-scenario.exported.xlsx', {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    });
    const input = document.getElementById('file') as HTMLInputElement;
    const transfer = new DataTransfer();
    transfer.items.add(file);
    input.files = transfer.files;
    input.dispatchEvent(new Event('change', { bubbles: true }));
    await (window as any).__spike.then((s: any) => s.adapter.idle());
  }, bytes.toString('base64'));

  await expect(page.locator('#status')).toContainText('operating-scenario.exported.xlsx');
  await expect
    .poll(() => page.locator('#bound-form-list .vm-item code b').count())
    .toBeGreaterThan(0);
  await page.locator('#bindings-toggle').click();
  await expect(page.locator('#bound-form')).toBeVisible();
  await expect(page.locator('#panel-title')).toHaveText('operating-scenario');
  await expect(page.locator('#bound-form-list .vm-group').first()).toContainText('Inputs');
  await expect(page.locator('#bound-form-list .vm-group').nth(1)).toContainText('Outputs');
  const names = await page.locator('#bound-form-list .vm-item code b').allTextContents();
  expect(names).toEqual(expect.arrayContaining(['fixed_cost', 'unit_cost', 'unit_price', 'revenue']));
  const unitPrice = page.locator('#bound-form-list .vm-item').filter({ hasText: 'unit_price' });
  await expect(unitPrice).toContainText('Assumptions!B1');
  await expect(unitPrice).toContainText('20');
  await page.locator('#panel-close').click();
});

// The Functions panel lists exactly the catalog's implemented functions, and
// the in-cell suggestions offer the same set in the same words.
test('functions: the panel lists the catalog, search narrows it, and suggestions offer only what Forge calculates', async ({ page }) => {
  const catalog = JSON.parse(readFileSync('../../catalog/formulas.json', 'utf8')) as { functions: { name: string }[] };
  const inventory = JSON.parse(readFileSync('../../catalog/function_inventory.json', 'utf8')) as { functions: unknown[] };
  const total = catalog.functions.length;
  await boot(page, 'not-execute');
  await expect(page.locator('#panel')).toBeHidden();
  await page.locator('#functions-toggle').click();
  await expect(page.locator('#functions')).toBeVisible();
  await expect(page.locator('#functions-toggle')).toHaveAttribute('aria-expanded', 'true');
  await expect(page.locator('#function-coverage')).toContainText(`${total} of the ${inventory.functions.length} functions`);
  await expect(page.locator('#function-count')).toHaveText(`${total} functions`);
  const listed = await page.locator('#function-list .fn code b').allTextContents();
  expect([...listed].sort()).toEqual(catalog.functions.map((f) => f.name).sort());

  await page.locator('#function-search').fill('xlookup');
  await expect(page.locator('#function-count')).toHaveText(`1 of ${total} functions`);
  await expect(page.locator('#function-list .fn:visible')).toHaveCount(1);
  await expect(page.locator('#function-list .fn:visible')).toContainText('XLOOKUP(lookup_value, lookup_array, return_array, [if_not_found], [match_mode], [search_mode])');
  await expect(page.locator('#function-list .fn:visible')).toContainText('Binary search (±2) requires an exact match on sorted inputs');
  await page.locator('#function-search').fill('no such function');
  await expect(page.locator('#function-count')).toHaveText(`0 of ${total} functions`);
  await expect(page.locator('#function-empty')).toBeVisible();
  await expect(page.locator('#function-empty')).toHaveText(
    'No function Workbook Forge calculates matches "no such function".',
  );
  await page.locator('#panel-close').click();
  await expect(page.locator('#panel')).toBeHidden();
  await expect(page.locator('#functions-toggle')).toHaveAttribute('aria-expanded', 'false');

  // Typing a formula: XLOOKUP is offered with Forge's summary. The CUBE
  // functions, which Univer knows and Forge does not implement, are not
  // offered at all.
  expect(catalog.functions.filter((f) => f.name.startsWith('CUBE'))).toEqual([]);
  const suggestions = page.locator('[data-u-comp="sheets-formula-editor"]');
  await clickCell(page, 'C3');
  await page.keyboard.type('=xl', { delay: 30 });
  await expect(suggestions).toContainText('XLOOKUP');
  await expect(suggestions).toContainText('Finds a value in one range and returns the matching item from another.');
  await page.keyboard.type('ookup(10,a1:c1,a1:c1)', { delay: 15 });
  // Univer refreshes the list 300 ms after the last keystroke, and while it
  // is open Enter picks a suggestion instead of committing. Past the opening
  // bracket the list closes on its own.
  await expect(suggestions).toHaveCount(0);
  await page.keyboard.press('Enter');
  // Independent: 10 is A1, so the lookup returns A1 = 10.
  await expect.poll(() => page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.cell('Sheet1', 'C3').raw))).toBe(10);
  await clickCell(page, 'C4');
  await page.keyboard.type('=cube', { delay: 30 });
  await page.waitForTimeout(500);
  await expect(suggestions).toHaveCount(0);
  await page.keyboard.press('Escape');
});

// Keyboard and screen-reader use of the frame around the grid. The panel
// closes with Escape and gives the focus back to the button that opened it;
// errors interrupt a screen reader and information waits; the status line,
// refreshed four times a second, is only written when its words change.
test('keyboard and screen reader: Escape closes the panel and returns focus, errors are assertive, the status line is quiet', async ({ page }) => {
  await boot(page, 'not-execute');
  const focused = () => page.evaluate(() => document.activeElement?.id ?? '');

  await page.locator('#functions-toggle').click();
  await expect(page.locator('#functions')).toBeVisible();
  await expect(page.locator('#panel-close')).toHaveAttribute('aria-label', 'Close Functions');
  expect(await focused(), 'the search box takes the focus').toBe('function-search');
  await page.keyboard.press('Escape');
  await expect(page.locator('#panel')).toBeHidden();
  await expect(page.locator('#functions-toggle')).toHaveAttribute('aria-expanded', 'false');
  expect(await focused(), 'focus goes back to the Functions button').toBe('functions-toggle');

  // The close button also returns the focus rather than leaving it on a hidden element.
  await page.locator('#functions-toggle').click();
  await page.locator('#panel-close').focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('#panel')).toBeHidden();
  expect(await focused()).toBe('functions-toggle');

  // Formula issues: the first entry takes the focus, and Escape returns it.
  await typeInto(page, 'H2', '=BESSELJ(A1,1)');
  await expect(page.locator('#issues-toggle')).toBeVisible();
  await page.locator('#issues-toggle').click();
  await expect(page.locator('#formula-issues')).toBeVisible();
  expect(await page.evaluate(() => document.activeElement?.closest('#formula-issue-list') !== null), 'the first issue has the focus').toBe(true);
  await page.keyboard.press('Escape');
  await expect(page.locator('#panel')).toBeHidden();
  expect(await focused()).toBe('issues-toggle');

  // An error notice interrupts; it also reads without a leading "Error: ".
  await page.locator('#file').setInputFiles({
    name: 'invalid.xlsx',
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    buffer: Buffer.from('not an xlsx package'),
  });
  await page.locator('#replace-discard').click();
  await expect(page.locator('#notices')).toContainText('Could not open invalid.xlsx: open_failed');
  await expect(page.locator('#notices')).not.toContainText('Error:');
  await expect(page.locator('#notices')).toHaveAttribute('aria-live', 'assertive');
  await page.locator('#notice-close').click();
  await typeInto(page, 'H3', '=SEQUENCE(2)');
  await expect(page.locator('#notice')).toHaveAttribute('data-kind', 'info');
  await expect(page.locator('#notices')).toHaveAttribute('aria-live', 'polite');

  // Nothing changes for a second: the status line is not touched at all.
  const writes = await page.evaluate(
    () =>
      new Promise<number>((resolve) => {
        let count = 0;
        const observer = new MutationObserver((records) => (count += records.length));
        observer.observe(document.getElementById('status')!, { childList: true, characterData: true, subtree: true });
        setTimeout(() => {
          observer.disconnect();
          resolve(count);
        }, 1000);
      }),
  );
  expect(writes, 'status line mutations while idle').toBe(0);
});

// Tab moves the selection inside the grid, as in Excel, so the keyboard
// reaches the rest of the page with Ctrl+F6 and Ctrl+Shift+F6, the keys
// Microsoft documents for Excel for the web ("Cycle between landmark regions",
// support.microsoft.com, Keyboard shortcuts in Excel, Web tab).
test('keyboard regions: Ctrl+F6 and Ctrl+Shift+F6 move between the app bar, the grid, the side panel and a message, and Escape in the app bar returns to the grid', async ({ page }) => {
  await boot(page, 'not-execute');
  const GRID = '__editor___INTERNAL_EDITOR__DOCS_NORMAL';
  const focus = () =>
    page.evaluate(() => {
      const node = document.activeElement as HTMLElement | null;
      const region = node?.closest('#bar, #app, #panel, #statusbar, #notice')?.id ?? 'none';
      return { id: node?.id ?? '', region };
    });
  const selected = () =>
    page.evaluate(() => (window as any).__spike.then((s: any) => s.host.univerAPI.getActiveWorkbook().getActiveSheet().getSelection().getActiveRange().getA1Notation()));

  // Tab stays in the grid: it moves the selection from H5 to I5.
  await page.keyboard.press('Tab');
  expect(await focus()).toEqual({ id: GRID, region: 'app' });
  expect(await selected()).toBe('I5');

  // Forward from the grid: nothing else is open, so the app bar is next, on
  // its first control that can be used. Tab moves along it.
  await page.keyboard.press('Control+F6');
  const first = await page.evaluate(() => [...document.querySelectorAll<HTMLButtonElement>('#bar button')].find((b) => !b.disabled && b.getClientRects().length > 0)?.id);
  expect(await focus()).toEqual({ id: first, region: 'bar' });
  await page.locator('#new').focus();
  await page.keyboard.press('Tab');
  await expect(page.locator('#file')).toBeFocused();
  // Forward again is the grid, where the arrow keys move the selection.
  await page.keyboard.press('Control+F6');
  expect(await focus()).toEqual({ id: GRID, region: 'app' });
  await page.keyboard.press('ArrowDown');
  expect(await selected()).toBe('I6');
  // Backward from the grid is the app bar; Escape there is the grid again.
  await page.keyboard.press('Control+Shift+F6');
  expect((await focus()).region).toBe('bar');
  await page.keyboard.press('Escape');
  expect(await focus()).toEqual({ id: GRID, region: 'app' });
  // F6 alone does the same where the browser passes it on.
  await page.keyboard.press('F6');
  expect((await focus()).region).toBe('bar');
  await page.keyboard.press('Shift+F6');
  expect(await focus()).toEqual({ id: GRID, region: 'app' });

  // With the Functions panel open it is the region after the grid, entered
  // on its search box. From the panel, forward passes the status bar (nothing
  // to use there now) and wraps to the app bar.
  await page.locator('#functions-toggle').press('Enter');
  await expect(page.locator('#function-search')).toBeFocused();
  await page.keyboard.press('Control+F6');
  expect(await focus()).toEqual({ id: first, region: 'bar' });
  await page.keyboard.press('Control+F6');
  expect(await focus()).toEqual({ id: GRID, region: 'app' });
  await page.keyboard.press('Control+F6');
  expect(await focus()).toEqual({ id: 'function-search', region: 'panel' });
  await page.keyboard.press('Escape');
  await expect(page.locator('#panel')).toBeHidden();

  // An error message is a region too: its Dismiss button takes the focus,
  // Enter dismisses it, and the keyboard is back on the grid.
  await page.locator('#file').setInputFiles({
    name: 'invalid.xlsx',
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    buffer: Buffer.from('not an xlsx package'),
  });
  await expect(page.locator('#notice')).toBeVisible();
  await page.locator('#export').focus();
  await page.keyboard.press('Escape');
  expect(await focus()).toEqual({ id: GRID, region: 'app' });
  await page.keyboard.press('Control+F6');
  expect(await focus()).toEqual({ id: 'notice-close', region: 'notice' });
  await page.keyboard.press('Enter');
  await expect(page.locator('#notice')).toBeHidden();
  expect(await focus()).toEqual({ id: GRID, region: 'app' });
  await page.keyboard.press('ArrowRight');
  expect(await selected()).toBe('J6');
});

// A formula that returns several cells is not spilled into the grid. The cell
// stays blank, a notice says so, and selecting it previews the values.
// SEQUENCE(3,2) is 1..6 filled row by row (Microsoft's SEQUENCE definition).
test('array result: the cell stays blank and selecting it previews the values', async ({ page }) => {
  await boot(page, 'not-execute');
  await page.locator('#new').click();
  await page.waitForFunction(
    () => (window as any).__spike.then((s: any) => s.adapter.docUnitIds().length === 2),
    null,
    { timeout: 15_000 },
  );
  await page.waitForTimeout(400);
  await typeInto(page, 'B2', '=SEQUENCE(3,2)');
  await expect(page.locator('#notices')).toHaveText('Sheet1!B2 returns 3 by 2 values. The grid shows one value per cell, so the cell stays blank. Select it to preview the result.');
  await expect(page.locator('#notice')).toHaveAttribute('data-kind', 'info');
  // Enter moved the selection to B3, which has no array.
  await expect(page.locator('#array-chip')).toBeHidden();
  await clickCell(page, 'B2');
  await expect(page.locator('#array-chip')).toHaveText('Array result: 3 by 2');
  await expect(page.locator('#array-result')).toBeVisible();
  await expect(page.locator('#panel-title')).toHaveText('Array result');
  expect(await page.locator('#array-table tr').evaluateAll((rows) => rows.map((row) => [...row.children].map((cell) => cell.textContent)))).toEqual([
    ['1', '2'],
    ['3', '4'],
    ['5', '6'],
  ]);
  const grid = await page.evaluate(() =>
    (window as any).__spike.then((s: any) => ['B2', 'C2', 'B3', 'C3', 'B4', 'C4'].map((address) => s.adapter.cell('Sheet1', address).displayed)),
  );
  expect(grid, 'nothing is placed into the grid').toEqual([null, null, null, null, null, null]);
  // Moving off the cell closes the preview.
  await clickCell(page, 'A1');
  await expect(page.locator('#array-chip')).toBeHidden();
  await expect(page.locator('#panel')).toBeHidden();
});

// The theme follows the device and can be switched for the visit. Nothing is
// written to browser storage: the page keeps no state between visits.
test('theme: the toggle switches the frame and the grid together and stores nothing', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await boot(page, 'not-execute');
  const theme = () => page.evaluate(() => ({ frame: document.documentElement.dataset.theme, grid: document.documentElement.classList.contains('univer-dark') }));
  expect(await theme()).toEqual({ frame: 'dark', grid: true });
  await expect(page.locator('#theme-toggle')).toHaveAttribute('aria-label', 'Switch to light theme');
  await expect(page.locator('#theme-toggle')).toHaveAttribute('title', 'Switch to light theme');
  await page.locator('#theme-toggle').click();
  expect(await theme()).toEqual({ frame: 'light', grid: false });
  await page.locator('#theme-toggle').click();
  expect(await theme()).toEqual({ frame: 'dark', grid: true });
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie])).toEqual([0, 0, '']);
  // Univer's interface package opens an IndexedDB database of its own when the
  // page loads. Nothing in this shell writes to it, so every store in every
  // database must be empty: no workbook data and no preference.
  const stored = await page.evaluate(async () => {
    const counts: Record<string, number> = {};
    for (const { name } of await indexedDB.databases()) {
      if (!name) continue;
      const db = await new Promise<IDBDatabase>((resolve, reject) => {
        const request = indexedDB.open(name);
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      for (const store of Array.from(db.objectStoreNames)) {
        counts[`${name}/${store}`] = await new Promise<number>((resolve, reject) => {
          const request = db.transaction(store, 'readonly').objectStore(store).count();
          request.onsuccess = () => resolve(request.result);
          request.onerror = () => reject(request.error);
        });
      }
      db.close();
    }
    return counts;
  });
  expect(Object.values(stored).every((count) => count === 0), JSON.stringify(stored)).toBe(true);
});

// each side, measured here with the font the text was drawn in.
test.describe('general numbers', () => {
  // The test reads the clipboard itself, to see what a copy carries.
  test.use({ permissions: ['clipboard-read', 'clipboard-write'] });

  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => {
      const drawn: { text: string; font: string }[] = [];
      (window as any).__drawnText = drawn;
      const original = CanvasRenderingContext2D.prototype.fillText;
      CanvasRenderingContext2D.prototype.fillText = function (this: CanvasRenderingContext2D, ...args: Parameters<typeof original>) {
        drawn.push({ text: String(args[0]), font: this.font });
        return original.apply(this, args);
      };
    });
  });

  /** Every text the page draws on a canvas when it repaints the whole grid. */
  async function drawnTexts(page: Page) {
    await page.evaluate(() => {
      (window as any).__drawnText.length = 0;
    });
    // A change of window height makes the grid draw every cell again.
    const size = page.viewportSize()!;
    await page.setViewportSize({ width: size.width, height: size.height === 800 ? 812 : 800 });
    await page.waitForTimeout(700);
    return page.evaluate(() => (window as any).__drawnText as { text: string; font: string }[]);
  }

  /**
   * The text the rule expects: the first of `candidates` (they are listed
   * longest first) that fits a column `columnWidth` px wide when drawn in `font`.
   */
  function longestFitting(page: Page, font: string, candidates: string[], columnWidth: number) {
    return page.evaluate(
      ({ candidates, font, room }) => {
        const context = document.createElement('canvas').getContext('2d')!;
        context.font = font;
        const width = (text: string) => context.measureText(text).width;
        return candidates.find((text) => width(text) + width('0') <= room) ?? null;
      },
      { candidates, font, room: columnWidth - 2 - 2 },
    );
  }

  /** The one text among `candidates` that was drawn, and the text the rule expects in its place. */
  async function drawing(page: Page, drawn: { text: string; font: string }[], candidates: string[], columnWidth: number) {
    const seen = drawn.filter(({ text }) => candidates.includes(text));
    const texts = [...new Set(seen.map(({ text }) => text))];
    if (texts.length !== 1) return { drawn: texts, expected: null };
    return { drawn: texts[0], expected: await longestFitting(page, seen[0].font, candidates, columnWidth) };
  }

  // Rounded by hand, one decimal fewer on each step. Each list starts at
  // eleven characters, not counting a minus sign: the most a General number
  // is drawn in at any width.
  //   0.08663094803653162: 0.086630948|0 down, 0.08663094|8 up, 0.0866309|4 down, 0.086630|9 up, 0.08663|0 down, ...
  const SMALL = ['0.086630948', '0.08663095', '0.0866309', '0.086631', '0.08663', '0.0866', '0.087', '0.09', '0.1', '0'];
  //   -2683.3114976001525: .311497|6 up, .31149|7 up to .3115 (closing zero not drawn), .311|4 down, ...
  const NEGATIVE = ['-2683.311498', '-2683.3115', '-2683.311', '-2683.31', '-2683.3', '-2683'];
  //   2683.3114976 has twelve characters, one more than a General number is drawn in.
  const TWELVE_CHARS = ['2683.311498', '2683.3115', '2683.311', '2683.31', '2683.3', '2683'];
  //   123456789012 is 1.23456789012 times ten to the 11th: 1.23456|7 up, 1.2345|6 up, 1.234|5 up, 1.23|4 down, ...
  const TWELVE_DIGITS = ['1.23457E+11', '1.2346E+11', '1.235E+11', '1.23E+11', '1.2E+11', '1E+11'];
  //   Ten times that, from a formula: the same digits, ten to the 12th.
  const THIRTEEN_DIGITS = ['1.23457E+12', '1.2346E+12', '1.235E+12', '1.23E+12', '1.2E+12', '1E+12'];
  const SCIENTIFIC = /E[+-]\d/;

  test('a number too long for its column is drawn with rounded decimals, and in scientific notation only from 12 digits', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    await page.locator('#new').click();
    await expect(page.locator('#status')).toHaveText('New workbook · All changes calculated · Version 0');
    await page.waitForTimeout(400);
    // The grid draws General numbers by Forge's rule. This is false when a
    // Univer upgrade has moved the drawing step that rule replaces.
    expect(await page.evaluate(() => (window as any).__spike.then((s: any) => s.host.generalNumberDisplay))).toBe(true);

    await typeInto(page, 'A1', '0.08663094803653162');
    await typeInto(page, 'A2', '-2683.3114976001525');
    await typeInto(page, 'A3', '123456789012');
    await typeInto(page, 'A4', '=A3*10');
    await typeInto(page, 'A5', '2683.3114976');
    await typeInto(page, 'A6', '25.76');

    const drawn = await drawnTexts(page);
    const small = await drawing(page, drawn, SMALL, 88);
    const negative = await drawing(page, drawn, NEGATIVE, 88);
    const twelveChars = await drawing(page, drawn, TWELVE_CHARS, 88);
    const twelveDigits = await drawing(page, drawn, TWELVE_DIGITS, 88);
    const thirteenDigits = await drawing(page, drawn, THIRTEEN_DIGITS, 88);
    expect(small.drawn).toBe(small.expected);
    expect(negative.drawn).toBe(negative.expected);
    expect(twelveChars.drawn).toBe(twelveChars.expected);
    expect(twelveDigits.drawn).toBe(twelveDigits.expected);
    expect(thirteenDigits.drawn).toBe(thirteenDigits.expected);
    // An 88px column has no room for eleven characters of any of the three,
    // and room for more than their whole-number part: each is drawn as a
    // shorter decimal.
    for (const [shown, typed] of [[small, SMALL], [negative, NEGATIVE], [twelveChars, TWELVE_CHARS]] as const) {
      expect(typed.slice(1, -1), String(shown.drawn)).toContain(shown.drawn);
    }
    // A number that fits is drawn as typed.
    const texts = drawn.map(({ text }) => text);
    expect(texts).toContain('25.76');
    // Scientific notation is drawn for the two numbers of 12 and 13 digits and for nothing else.
    expect([...new Set(texts.filter((text) => SCIENTIFIC.test(text)))].sort()).toEqual([twelveDigits.expected, thirteenDigits.expected].sort());

    // Only the drawing is rounded. Univer's model and Forge hold every digit.
    const held = await page.evaluate(async () => {
      const s = await (window as any).__spike;
      const snapshot = await s.client.snapshot();
      const calc = await s.client.calculate();
      const cells = snapshot.value.sheets[0].cells;
      return {
        univer: ['A1', 'A2', 'A3', 'A4', 'A5'].map((address) => s.adapter.cell('Sheet1', address).raw),
        forge: [cells.A1.value, cells.A2.value, cells.A3.value, calc.value.values['Sheet1!A4'], cells.A5.value],
        // Univer shows a General number with floating-point noise trimmed (at
        // most 15 significant digits) and divergence() reports that as a
        // "displayed" difference for A1 and A2. That is how the view was
        // before this rule and it is not the drawing: see the spec's known
        // limits. Nothing else may differ.
        divergence: (s.adapter.divergence() as string[]).filter((message) => !/^Sheet1!A[12] displayed /.test(message)),
        foreignWrites: s.adapter.audit.foreignWrites,
      };
    });
    const FULL = [0.08663094803653162, -2683.3114976001525, 123456789012, 1234567890120, 2683.3114976];
    expect(held.univer).toEqual(FULL);
    expect(held.forge).toEqual(FULL);
    expect(held.divergence).toEqual([]);
    expect(held.foreignWrites).toEqual([]);

    // The formula bar shows the number, not its drawing: every digit of a
    // number of up to 12 significant digits, and at least 12 of a longer one
    // (0.0866309480365|3 and -2683.31149760|0, rounded by hand).
    expect(await formulaBarFor(page, 'A5')).toBe('2683.3114976');
    expect(await formulaBarFor(page, 'A3')).toBe('123456789012');
    expect(Number(await formulaBarFor(page, 'A1')).toPrecision(12)).toBe('0.0866309480365');
    expect(Number(await formulaBarFor(page, 'A2')).toPrecision(12)).toBe('-2683.31149760');

    // A copy carries the number too. The text for other programs is what the
    // formula bar shows; a paste on this page is Forge's own copy, digit for digit.
    await copyCells(page, 'A5');
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('2683.3114976');
    await copyCells(page, 'A1', 'A2');
    await selectCells(page, 'C1');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    expect(await cellsOf(page, ['C1', 'C2'])).toEqual({ C1: [null, 0.08663094803653162], C2: [null, -2683.3114976001525] });

    // And so does the exported file.
    const reopened = await page.evaluate(async () => {
      const s = await (window as any).__spike;
      const bytes: Uint8Array = await s.adapter.exportXlsx();
      const { client, worker } = s.startForgeWorker();
      await client.open(bytes);
      const [snapshot, calc] = await Promise.all([client.snapshot(), client.calculate()]);
      worker.terminate();
      const cells = snapshot.value.sheets[0].cells;
      return [cells.A1.value, cells.A2.value, cells.A3.value, calc.value.values['Sheet1!A4'], cells.A5.value, cells.C1.value, cells.C2.value];
    });
    expect(reopened).toEqual([...FULL, 0.08663094803653162, -2683.3114976001525]);
    expect(errors).toEqual([]);
  });

  // The Office Open XML standard's notes on General, as Microsoft prints them:
  // "The application shall attempt to display the full number up to 11 digits
  // (inc. decimal point)" and "max overall length for cell display is 11, not
  // including negative sign, but includes leading zeros and decimal
  // separator." So a column with room to spare still draws eleven characters
  // of a longer number, and the formula bar is where the rest is read.
  test('a wide column draws a long number in at most 11 characters, and cells with a number format are drawn as before', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    // fixtures/corpus/op_styles_number_formats.xlsx: column A is 18 characters
    // (126px), column B 22 (154px) and column C the default 88px, after a 46px
    // row header. Rows 1 to 11 of column B carry number formats; row 13 is empty.
    await page.locator('#file').setInputFiles('../../fixtures/corpus/op_styles_number_formats.xlsx');
    await expect(page.locator('#status')).toHaveText('op_styles_number_formats.xlsx · All changes calculated · Version 0');
    await page.waitForTimeout(400);
    const origin = await gridOrigin(page);
    const typeAt = async (x: number, row: number, text: string) => {
      await page.mouse.click(origin.x + x, origin.y + ROW1_CENTRE + (row - 1) * 24);
      await page.waitForTimeout(150);
      await page.keyboard.type(text, { delay: 15 });
      await page.keyboard.press('Enter');
      await settle(page);
    };
    const B = 46 + 126 + 77;
    const C = 46 + 126 + 154 + 44;
    await typeAt(B, 13, '2683.3114976');
    await typeAt(C, 13, '2683.3114976');
    // More numbers in the 154px column, each with the text eleven characters
    // of it make, cut and rounded by hand.
    const WIDE: [string, number | string, string][] = [
      ['B14', 0.08663094803653162, '0.086630948'], // 0. and nine decimals: .086630948|0 down
      ['B15', -2683.3114976001525, '-2683.311498'], // the minus sign is not counted: .311497|6 up
      ['B16', 0.0000123456789, '1.23457E-05'], // 0.000012346 has five of its digits, 1.23456|789 up has six
      ['B17', '=PI()', '3.141592654'], // 3.141592653|58979 up
      ['B18', 12345678901, '12345678901'], // eleven digits, in full
      ['B19', 123456789012, '1.23457E+11'], // twelve digits: 1.23456|789012 up
      ['B20', 1.23456789049999, '1.23456789'], // 1.234567890|49999 down, closing zero not drawn
      ['B21', 1234567.891, '1234567.891'], // eleven characters, as typed
    ];
    const held = await page.evaluate(async (cells) => {
      const s = await (window as any).__spike;
      await s.adapter.edit(
        cells.map(([address, entry]) => (typeof entry === 'string' ? { sheet: 'Formats', address, formula: entry } : { sheet: 'Formats', address, value: entry })),
        'general numbers',
      );
      await s.adapter.idle();
      return ['B13', 'C13', ...cells.map(([address]) => address)].map((address) => s.adapter.cell('Formats', address).raw);
    }, WIDE.map(([address, entry]) => [address, entry] as const));
    // Pi to the last digit of a double, from any table of its digits: 3.14159265358979|3.
    expect(held).toEqual([2683.3114976, 2683.3114976, ...WIDE.map(([, entry]) => (entry === '=PI()' ? 3.141592653589793 : entry))]);

    const drawn = await drawnTexts(page);
    const texts = drawn.map(({ text }) => text);
    const general = drawn.filter(({ text }) => TWELVE_CHARS.includes(text));
    const font = general[0]?.font ?? '';
    // The same number in two columns: eleven characters of it where there is
    // room, fewer in the default column, and nowhere all twelve.
    const wide = await longestFitting(page, font, TWELVE_CHARS, 154);
    const narrow = await longestFitting(page, font, TWELVE_CHARS, 88);
    expect(wide).toBe('2683.311498');
    expect(narrow).not.toBe(wide);
    expect([...new Set(general.map(({ text }) => text))].sort()).toEqual([wide, narrow].sort());
    for (const [address, , expected] of WIDE) {
      // The column has room for the text, so the eleven characters are the limit, not the width.
      expect(await longestFitting(page, font, [expected], 154), address).toBe(expected);
      expect(texts, `${address} ${expected}`).toContain(expected);
    }
    // No number is drawn in more than eleven characters besides a minus sign:
    // not as typed, not as the formula bar shows it, and not rounded twice.
    const tooLong = texts.filter((text) => /^-?[\d.]+(E[+-]\d+)?$/.test(text) && text.replace(/^-/, '').length > 11);
    expect(tooLong).toEqual([]);
    for (const wrong of ['1.234567891', '0.000012346', '123456789012', '3.141592653', '2683.311497']) {
      expect(texts, wrong).not.toContain(wrong);
    }
    // Scientific notation is drawn for the small number, the twelve digits and the formatted B7 only.
    expect([...new Set(texts.filter((text) => SCIENTIFIC.test(text)))].sort()).toEqual(['1.23457E+11', '1.23457E-05', '6.02E+23'].sort());

    // Cells with a number format of their own are not General and keep the
    // text their format gives (worked from the fixture's XML in the display
    // test above; B7 is 6.022E+23 in the built-in format 0.00E+00).
    for (const formatted of ['2024-02-29', '12.75%', '$1,234.50', '-42.75', '6.02E+23', ' 3/8', '9,877', '42:00']) {
      expect(texts, formatted).toContain(formatted);
    }
    // divergence() reports Univer's trimmed showing of a number of more than
    // 12 significant digits as a "displayed" difference (see the test above
    // and the spec's known limits). Nothing else may differ.
    const divergence: string[] = await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.divergence()));
    expect(divergence.filter((message) => !/^Formats!B(14|15|17|20) displayed /.test(message))).toEqual([]);
    expect(errors).toEqual([]);
  });

  // Microsoft, "Available number formats in Excel" (Excel for the web):
  // "If the cell isn't wide enough to show the entire number, this format
  // rounds the number. For example, 25.76 shows as 26." The Office Open XML
  // standard's notes on General: "If the number cannot be displayed using any
  // of these formats in the available width, the application shall show "#"
  // across the width of the cell."
  //
  // The view cannot resize a column yet, so column B is narrowed the way an
  // opened file's width is applied: Univer's own column-width change, which
  // touches no cell. At 34px there is 30px of room: 26 with its clearance is
  // about 24px in 11pt Arial, 25.8 about 37px, and 1E+05 about 51px.
  test('a narrow column draws 25.76 as 26, and number signs for a number with no room', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    await page.locator('#new').click();
    await expect(page.locator('#status')).toHaveText('New workbook · All changes calculated · Version 0');
    await page.waitForTimeout(400);
    const state = await page.evaluate(async () => {
      const s = await (window as any).__spike;
      const workbook = s.host.univerAPI.getActiveWorkbook();
      const sheet = workbook.getActiveSheet();
      const narrowed = await s.host.univerAPI.executeCommand('sheet.mutation.set-worksheet-col-width', {
        unitId: workbook.getId(),
        subUnitId: sheet.getSheetId(),
        ranges: [{ startRow: 0, endRow: 0, startColumn: 1, endColumn: 1 }],
        colWidth: 34,
      });
      await s.adapter.edit(
        [
          { sheet: 'Sheet1', address: 'A1', value: 25.76 },
          { sheet: 'Sheet1', address: 'A2', value: 123456 },
          { sheet: 'Sheet1', address: 'B1', value: 25.76 },
          { sheet: 'Sheet1', address: 'B2', value: 123456 },
          { sheet: 'Sheet1', address: 'B3', value: 0.0866 },
        ],
        'general numbers',
      );
      await s.adapter.idle();
      return { narrowed, widths: [sheet.getColumnWidth(0), sheet.getColumnWidth(1)] };
    });
    expect(state).toEqual({ narrowed: true, widths: [88, 34] });

    const drawn = await drawnTexts(page);
    // Row numbers are drawn too; cells are told apart by their font, taken from A1, which fits as typed.
    const font = drawn.find(({ text }) => text === '25.76')?.font ?? '';
    const cells = [...new Set(drawn.filter((entry) => entry.font === font).map(({ text }) => text))];
    const signs = await page.evaluate((cellFont) => {
      const context = document.createElement('canvas').getContext('2d')!;
      context.font = cellFont;
      return '#'.repeat(Math.max(1, Math.floor((34 - 2 - 2) / context.measureText('#').width)));
    }, font);
    // 0.0866 rounds to 0.087, 0.09 and 0.1, and to 0 when not even 0.1 fits.
    const small = await longestFitting(page, font, ['0.0866', '0.087', '0.09', '0.1', '0'], 34);
    expect(await longestFitting(page, font, ['25.76', '25.8', '26'], 34)).toBe('26');
    expect(signs).toMatch(/^#{2,}$/);
    expect(small).not.toBeNull();
    expect(cells.sort()).toEqual(['25.76', '123456', '26', signs, small].sort());

    const after = await page.evaluate(async () => {
      const s = await (window as any).__spike;
      return {
        held: ['A1', 'A2', 'B1', 'B2', 'B3'].map((address) => s.adapter.cell('Sheet1', address).raw),
        divergence: s.adapter.divergence(),
        foreignWrites: s.adapter.audit.foreignWrites,
        notices: s.adapter.notices,
      };
    });
    expect(after).toEqual({ held: [25.76, 123456, 25.76, 123456, 0.0866], divergence: [], foreignWrites: [], notices: [] });
    expect(errors).toEqual([]);
  });
});

test('editing a cell in place keeps the entry: double click or F2, then add characters', async ({ page }) => {
  const errors = await boot(page, 'not-execute');
  const a1 = await cellCentre(page, 'A1');
  await page.waitForTimeout(550);
  await page.mouse.dblclick(a1.x, a1.y);
  await page.waitForTimeout(300);
  await page.keyboard.type('5', { delay: 15 });
  await page.keyboard.press('Enter');
  await settle(page);
  // A1 "10" then "5" is 105: B1=210, C1=215, D1=645, E1=435, F1=105+210+215+645+435=1610.
  let v = await view(page);
  expect(v.revision).toBe('1');
  expectDisplayed(v, [105, 210, 215, 645, 435, 1610]);

  // Text, with F2.
  await typeInto(page, 'A3', 'north');
  await selectCells(page, 'A3');
  await page.keyboard.press('F2');
  await page.waitForTimeout(200);
  await page.keyboard.type(' east', { delay: 15 });
  await page.keyboard.press('Enter');
  await settle(page);
  expect(await cellsOf(page, ['A3'])).toEqual({ A3: [null, 'north east'] });
  expect((await view(page)).revision).toBe('3');

  // A formula, with F2: B1 "=A1*2" then "+1" is 105*2+1=211.
  await selectCells(page, 'B1');
  await page.keyboard.press('F2');
  await page.waitForTimeout(200);
  await page.keyboard.type('+1', { delay: 15 });
  await page.keyboard.press('Enter');
  await settle(page);
  expect(await cellsOf(page, ['B1'])).toEqual({ B1: ['=A1*2+1', 211] });

  // Removing everything in place still empties the cell.
  await selectCells(page, 'A3');
  await page.keyboard.press('F2');
  await page.waitForTimeout(200);
  await page.keyboard.press('ControlOrMeta+a');
  await page.keyboard.press('Backspace');
  await page.keyboard.press('Enter');
  await settle(page);
  expect(await cellsOf(page, ['A3'])).toEqual({ A3: [null, null] });

  // Text entered with a leading apostrophe stays text when it is edited in
  // place: 007 and an 8 is the text 0078, not the number 78.
  await typeInto(page, 'A4', "'007");
  expect(await cellsOf(page, ['A4'])).toEqual({ A4: [null, '007'] });
  await selectCells(page, 'A4');
  await page.keyboard.press('F2');
  await page.waitForTimeout(200);
  await page.keyboard.type('8', { delay: 15 });
  await page.keyboard.press('Enter');
  await settle(page);
  expect(await cellsOf(page, ['A4'])).toEqual({ A4: [null, '0078'] });

  // Two lines typed with Alt+Enter arrive the same way and are kept, with a
  // line feed between them.
  await selectCells(page, 'A5');
  await page.keyboard.type('a', { delay: 15 });
  await page.keyboard.press('Alt+Enter');
  await page.keyboard.type('b', { delay: 15 });
  await page.keyboard.press('Enter');
  await settle(page);
  expect(await cellsOf(page, ['A5'])).toEqual({ A5: [null, 'a\nb'] });
  v = await view(page);
  expect(v.revision).toBe('8');
  expect(v.divergence).toEqual([]);
  expectUniverNeverCalculated(v);
  expect(errors).toEqual([]);
});

// A file dragged onto the page opens like Open .xlsx. The drop is built in
// the page from real fixture bytes; the browser's own drag source is not used.
test('drop to open: a dragged .xlsx opens, the overlay shows only while dragging, and other drops are refused', async ({ page }) => {
  await boot(page, 'not-execute');
  const status = page.locator('#status');
  const overlay = page.locator('#drop-target');
  const drag = (files: { name: string; base64: string }[]) =>
    page.evaluateHandle((items) => {
      const transfer = new DataTransfer();
      for (const { name, base64 } of items) {
        const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
        transfer.items.add(new File([bytes], name, { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
      }
      return transfer;
    }, files);
  const workbook = { name: 'op_styles_number_formats.xlsx', base64: readFileSync('../../fixtures/corpus/op_styles_number_formats.xlsx').toString('base64') };

  await expect(overlay).toBeHidden();
  const transfer = await drag([workbook]);
  await page.dispatchEvent('#app', 'dragenter', { dataTransfer: transfer });
  await expect(overlay).toBeVisible();
  await expect(overlay).toHaveText('Drop an .xlsx file to open it on this device');
  await expect(overlay).toHaveAttribute('role', 'status');
  expect(await overlay.locator('svg path').getAttribute('d')).toBe(
    'M2 12.5v-8A1.5 1.5 0 0 1 3.5 3h2.6l1.5 1.8h4.9A1.5 1.5 0 0 1 14 6.3v6.2a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 2 12.5Z',
  );
  await page.dispatchEvent('#app', 'dragleave', { dataTransfer: transfer });
  await expect(overlay).toBeHidden();

  await page.dispatchEvent('#app', 'dragenter', { dataTransfer: transfer });
  await page.dispatchEvent('#app', 'drop', { dataTransfer: transfer });
  await expect(overlay).toBeHidden();
  await expect(status).toHaveText('op_styles_number_formats.xlsx · All changes calculated · Version 0');
  expect(await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.cell('Formats', 'B1').raw))).toBe(45351);

  // Not an .xlsx: refused with a reason, and the open workbook stays.
  const csv = await drag([{ name: 'numbers.csv', base64: Buffer.from('1,2\n').toString('base64') }]);
  await page.dispatchEvent('#app', 'drop', { dataTransfer: csv });
  await expect(page.locator('#notices')).toHaveText('Could not open numbers.csv: only .xlsx workbooks can be opened here.');
  await expect(status).toHaveText('op_styles_number_formats.xlsx · All changes calculated · Version 0');
  await page.locator('#notice-close').click();

  // Two files: nothing is opened, rather than guessing which one was meant.
  const two = await drag([workbook, { ...workbook, name: 'second.xlsx' }]);
  await page.dispatchEvent('#app', 'drop', { dataTransfer: two });
  await expect(page.locator('#notices')).toHaveText('Drop one workbook at a time. 2 files were dropped; nothing was opened.');
  await expect(status).toHaveText('op_styles_number_formats.xlsx · All changes calculated · Version 0');
});

test('keyboard: opening Functions at a phone width moves focus to the search box', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 700 });
  await page.goto('/?mode=not-execute');
  await page.evaluate(() => (window as any).__spike.then(() => undefined));
  await page.locator('#functions-toggle').focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('#functions')).toBeVisible();
  await expect(page.locator('#function-search')).toBeFocused();
  // A click at the same width still leaves the focus on the button.
  await page.keyboard.press('Escape');
  await expect(page.locator('#panel')).toBeHidden();
  await expect(page.locator('#functions-toggle')).toBeFocused();
  await page.locator('#functions-toggle').click();
  await expect(page.locator('#functions')).toBeVisible();
  await expect(page.locator('#function-search')).not.toBeFocused();
  await expect(page.locator('#functions-toggle')).toBeFocused();
});

