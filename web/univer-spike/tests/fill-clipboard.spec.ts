// Acceptance: clear / paste / fill flows (FLOWS.md "everyday editing").
import { expect, test } from '@playwright/test';
import {
  BLANK,
  INITIAL,
  ROW1_CENTRE,
  boot,
  cellCentre,
  cellsOf,
  clickCell,
  copyCells,
  dragFillHandle,
  editState,
  expectDisplayed,
  expectUniverNeverCalculated,
  fillHandle,
  forge,
  gridOrigin,
  pasteText,
  selectCells,
  settle,
  typeInto,
  view,
} from './acceptance-helpers';

// ---- everyday editing: clear, paste and fill ----------------------------
//
// Each action is one Forge edit, so one step of undo. Expected values are
// hand arithmetic on the chain fixture (A1=10, B1=A1*2=20, C1=B1+5=25,
// D1=C1*3=75, E1=D1-B1=55, F1=SUM(A1:E1)=185) or Microsoft's own examples:
//   "Switch between relative, absolute, and mixed references"
//   https://support.microsoft.com/en-us/office/switch-between-relative-absolute-and-mixed-references-dfec08cd-ae65-4f56-839e-5f0d8d0baca9
//   "Fill data automatically in worksheet cells"
//   https://support.microsoft.com/en-us/office/fill-data-automatically-in-worksheet-cells-74e31bdd-d993-45da-aa82-35a236c5b5db
//   "Enter a series of numbers, dates, or other items"
//   https://support.microsoft.com/en-us/office/enter-a-series-of-numbers-dates-or-other-items-41e0bbf2-7198-4d78-8545-fdd4709976b4
//   "Fill a formula down into adjacent cells"
//   https://support.microsoft.com/en-us/office/fill-a-formula-down-into-adjacent-cells-041edfe2-05bc-40e6-b933-ef48c3f308c6

test.describe('everyday editing: clear, paste and fill', () => {
  // The page writes to the clipboard when it copies. It is never allowed to
  // read it: a paste arrives in the browser's own paste event.
  test.use({ permissions: ['clipboard-write'] });

  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => {
      (window as any).__clipboardReads = 0;
      for (const name of ['read', 'readText'] as const) {
        const original = (Clipboard.prototype as any)[name];
        (Clipboard.prototype as any)[name] = function (...args: unknown[]) {
          (window as any).__clipboardReads += 1;
          return original.apply(this, args);
        };
      }
    });
  });

  test.afterEach(async ({ page }) => {
    const state = await editState(page);
    expect(state.divergence, 'Univer shows what Forge holds').toEqual([]);
    expect(state.foreignWrites, 'cell writes not from the projection').toEqual([]);
    expect(await page.evaluate(() => (window as any).__clipboardReads), 'clipboard reads asked for').toBe(0);
    expectUniverNeverCalculated(await view(page));
  });

  test('Delete clears the selected cells as one step and Ctrl+Z brings them back', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    await selectCells(page, 'B1', 'C1');
    await page.keyboard.press('Delete');
    await settle(page);
    // B1 and C1 are empty, so D1 = 0*3 = 0, E1 = 0-0 = 0, F1 = 10+0+0+0+0 = 10.
    expect(await cellsOf(page, ['A1', 'B1', 'C1', 'D1', 'E1', 'F1'])).toEqual({
      A1: [null, 10], B1: BLANK, C1: BLANK, D1: ['=C1*3', 0], E1: ['=D1-B1', 0], F1: ['=SUM(A1:E1)', 10],
    });
    expect((await editState(page)).revision).toBe(1);
    const snapshot = (await forge(page)).snapshot.sheets[0].cells;
    expect(snapshot.B1?.formula ?? null).toBeNull();
    expect(snapshot.C1?.formula ?? null).toBeNull();

    await page.keyboard.press('ControlOrMeta+z');
    await settle(page);
    const v = await view(page);
    expectDisplayed(v, INITIAL);
    expect(await cellsOf(page, ['B1', 'C1'])).toEqual({ B1: ['=A1*2', 20], C1: ['=B1+5', 25] });
    expect((await editState(page)).revision).toBe(2);

    // Nothing is held in H5:H6, so there is nothing to clear and nothing to undo.
    await selectCells(page, 'H5', 'H6');
    await page.keyboard.press('Delete');
    await settle(page);
    const after = await editState(page);
    expect(after.revision).toBe(2);
    expect(after.blocked).toEqual([]);
    expect(errors).toEqual([]);
  });

  test('text pasted from another program lands as if typed, as one step', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    // Three rows by two columns; the last cell is empty.
    await pasteText(page, 'A2', '5\t=A2*2\n7\t=A3*2\nhello\t');
    expect(await cellsOf(page, ['A2', 'B2', 'A3', 'B3', 'A4', 'B4'])).toEqual({
      A2: [null, 5], B2: ['=A2*2', 10], A3: [null, 7], B3: ['=A3*2', 14], A4: [null, 'hello'], B4: BLANK,
    });
    let state = await editState(page);
    expect(state.revision).toBe(1);
    expect(state.selection).toBe('A2:B4');
    expectDisplayed(await view(page), INITIAL);

    // A quoted cell keeps its line break and stays one cell.
    await pasteText(page, 'A6', '"two\nlines"\t3');
    expect(await cellsOf(page, ['A6', 'B6', 'A7'])).toEqual({ A6: [null, 'two\nlines'], B6: [null, 3], A7: BLANK });
    expect((await editState(page)).revision).toBe(2);

    await page.keyboard.press('ControlOrMeta+z');
    await settle(page);
    await page.keyboard.press('ControlOrMeta+z');
    await settle(page);
    expect(await cellsOf(page, ['A2', 'B2', 'A3', 'B3', 'A4', 'A6', 'B6'])).toEqual({
      A2: BLANK, B2: BLANK, A3: BLANK, B3: BLANK, A4: BLANK, A6: BLANK, B6: BLANK,
    });
    state = await editState(page);
    expect(state.revision).toBe(4);
    expect(state.blocked).toEqual([]);
    expect(errors).toEqual([]);
  });

  test('uneven text pastes its short rows as empty cells, and uneven text over the limit is refused with the usual message', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    // B3 and C3 hold values first, so the cells the short row does not reach are seen to be written as empty.
    await pasteText(page, 'B3', '1\t2');
    expect(await cellsOf(page, ['B3', 'C3'])).toEqual({ B3: [null, 1], C3: [null, 2] });
    // Three cells, then one: 2 rows by 3 columns.
    await pasteText(page, 'A2', 'a\tb\tc\nd');
    expect(await cellsOf(page, ['A2', 'B2', 'C2', 'A3', 'B3', 'C3'])).toEqual({
      A2: [null, 'a'], B2: [null, 'b'], C2: [null, 'c'], A3: [null, 'd'], B3: BLANK, C3: BLANK,
    });
    let state = await editState(page);
    expect(state.revision).toBe(2);
    expect(state.selection).toBe('A2:C3');

    // One row of 16,000 cells, which fits the sheet's 16,384 columns from
    // column A, then 20,000 rows of one cell. The text holds 36,000 cells in
    // 56,000 characters; its rectangle is 20,001 by 16,000 = 320,016,000.
    const text = `${'\t'.repeat(15_999)}\n${'x\n'.repeat(20_000)}`;
    expect(text.length).toBe(56_000);
    await pasteText(page, 'A5', text);
    state = await editState(page);
    expect(state.notice).toBe('Change not applied. That is more than 20,000 cells at once.');
    expect(state.blocked.at(-1)).toBe('sheet.command.paste-by-short-key');
    expect(state.revision).toBe(2);
    expect(await cellsOf(page, ['A5', 'A6'])).toEqual({ A5: BLANK, A6: BLANK });
    expect(errors).toEqual([]);
  });

  test('a copied formula moves its relative references and keeps its absolute ones', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    // Microsoft's table: copied two cells down and two cells to the right,
    // $A$1 stays $A$1, A$1 becomes C$1, $A1 becomes $A3 and A1 becomes C3.
    await typeInto(page, 'D3', '=$A$1+A$1+$A1+A1');
    expect(await cellsOf(page, ['D3'])).toEqual({ D3: ['=$A$1+A$1+$A1+A1', 40] }); // 10+10+10+10
    await copyCells(page, 'D3');
    await selectCells(page, 'F5');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    // $A$1=10, C$1=25, $A3 and C3 are empty: 10+25+0+0 = 35.
    expect(await cellsOf(page, ['F5'])).toEqual({ F5: ['=$A$1+C$1+$A3+C3', 35] });
    expect((await editState(page)).revision).toBe(2);

    // Microsoft's example: =B4*C4 copied from D4 to D5 becomes =B5*C5, and
    // =$B$4*$C$4 copied the same way stays exactly the same.
    await typeInto(page, 'B4', '3');
    await typeInto(page, 'C4', '4');
    await typeInto(page, 'D4', '=B4*C4');
    await typeInto(page, 'E4', '=$B$4*$C$4');
    await copyCells(page, 'D4', 'E4');
    await selectCells(page, 'D5');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    expect(await cellsOf(page, ['D4', 'E4', 'D5', 'E5'])).toEqual({
      D4: ['=B4*C4', 12], E4: ['=$B$4*$C$4', 12], D5: ['=B5*C5', 0], E5: ['=$B$4*$C$4', 12],
    });
    let state = await editState(page);
    expect(state.revision).toBe(7);
    expect(state.selection).toBe('D5:E5');

    // A copy is what the cells held when they were copied.
    await copyCells(page, 'B1');
    await typeInto(page, 'B1', '99');
    await selectCells(page, 'B8');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    expect(await cellsOf(page, ['B1', 'B8'])).toEqual({ B1: [null, 99], B8: ['=A8*2', 0] });

    // One step of undo takes the whole paste back.
    await page.keyboard.press('ControlOrMeta+z');
    await settle(page);
    expect(await cellsOf(page, ['B8'])).toEqual({ B8: BLANK });
    state = await editState(page);
    expect(state.revision).toBe(10);
    expect(state.blocked).toEqual([]);
    expect(errors).toEqual([]);
  });

  test('Ctrl+R and Ctrl+D copy across and down, and the browser does not see the keys', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    await page.evaluate(() => {
      (window as any).__shortcuts = [];
      window.addEventListener('keydown', (event) => {
        if ((event.ctrlKey || event.metaKey) && /^[dr]$/i.test(event.key)) (window as any).__shortcuts.push([event.key.toLowerCase(), event.defaultPrevented]);
      });
    });
    await selectCells(page, 'F1', 'G1');
    await page.keyboard.press('ControlOrMeta+r');
    await settle(page);
    // G1 = SUM(B1:F1) = 20+25+75+55+185 = 360.
    expect(await cellsOf(page, ['G1'])).toEqual({ G1: ['=SUM(B1:F1)', 360] });
    expect((await editState(page)).revision).toBe(1);

    await selectCells(page, 'A1', 'F3');
    await page.keyboard.press('ControlOrMeta+d');
    await settle(page);
    // Rows 2 and 3 repeat row 1: 10, 20, 25, 75, 55, 185.
    for (const row of [2, 3]) {
      expect(await cellsOf(page, ['A', 'B', 'C', 'D', 'E', 'F'].map((col) => `${col}${row}`))).toEqual({
        [`A${row}`]: [null, 10],
        [`B${row}`]: [`=A${row}*2`, 20],
        [`C${row}`]: [`=B${row}+5`, 25],
        [`D${row}`]: [`=C${row}*3`, 75],
        [`E${row}`]: [`=D${row}-B${row}`, 55],
        [`F${row}`]: [`=SUM(A${row}:E${row})`, 185],
      });
    }
    let state = await editState(page);
    expect(state.revision).toBe(2);
    expect(state.selection).toBe('A1:F3');

    await page.keyboard.press('ControlOrMeta+z');
    await settle(page);
    expect(await cellsOf(page, ['A2', 'F2', 'A3', 'F3', 'G1'])).toEqual({ A2: BLANK, F2: BLANK, A3: BLANK, F3: BLANK, G1: ['=SUM(B1:F1)', 360] });
    state = await editState(page);
    expect(state.revision).toBe(3);
    expect(state.blocked).toEqual([]);
    // Ctrl+R reloads the page and Ctrl+D bookmarks it unless the page takes the key.
    expect(await page.evaluate(() => (window as any).__shortcuts)).toEqual([['r', true], ['d', true]]);
    expect(errors).toEqual([]);
  });

  test('the fill handle copies formulas down, right, up and left, and a refused drag changes nothing', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    await pasteText(page, 'A2', '3\n4');
    await selectCells(page, 'B1');
    await dragFillHandle(page, 'B1', 'B3');
    // B2 = A2*2 = 6, B3 = A3*2 = 8.
    expect(await cellsOf(page, ['B2', 'B3', 'B4'])).toEqual({ B2: ['=A2*2', 6], B3: ['=A3*2', 8], B4: BLANK });
    let state = await editState(page);
    expect(state.revision).toBe(2);
    expect(state.selection).toBe('B1:B3');

    await selectCells(page, 'F1');
    await dragFillHandle(page, 'F1', 'H1');
    // G1 = SUM(B1:F1) = 360, H1 = SUM(C1:G1) = 25+75+55+185+360 = 700.
    expect(await cellsOf(page, ['G1', 'H1', 'I1'])).toEqual({ G1: ['=SUM(B1:F1)', 360], H1: ['=SUM(C1:G1)', 700], I1: BLANK });
    state = await editState(page);
    expect(state.revision).toBe(3);
    expect(state.selection).toBe('F1:H1');

    await typeInto(page, 'C5', '=A5+1');
    await selectCells(page, 'C5');
    await dragFillHandle(page, 'C5', 'C3');
    // C4 = A4+1 = 0+1 = 1, C3 = A3+1 = 4+1 = 5.
    expect(await cellsOf(page, ['C2', 'C3', 'C4', 'C5'])).toEqual({ C2: BLANK, C3: ['=A3+1', 5], C4: ['=A4+1', 1], C5: ['=A5+1', 1] });
    state = await editState(page);
    expect(state.revision).toBe(5);
    expect(state.selection).toBe('C3:C5');

    await typeInto(page, 'B7', '2');
    await typeInto(page, 'E7', '=D7*2');
    await selectCells(page, 'E7');
    await dragFillHandle(page, 'E7', 'C7');
    // C7 = B7*2 = 4, D7 = C7*2 = 8, E7 = D7*2 = 16.
    expect(await cellsOf(page, ['B7', 'C7', 'D7', 'E7'])).toEqual({ B7: [null, 2], C7: ['=B7*2', 4], D7: ['=C7*2', 8], E7: ['=D7*2', 16] });
    state = await editState(page);
    expect(state.revision).toBe(8);
    expect(state.selection).toBe('C7:E7');

    // =A5+1 one column to the left would point before column A: refused whole.
    await selectCells(page, 'C5');
    await dragFillHandle(page, 'C5', 'B5');
    expect(await cellsOf(page, ['B5', 'C5'])).toEqual({ B5: BLANK, C5: ['=A5+1', 1] });
    state = await editState(page);
    expect(state.revision).toBe(8);
    expect(state.notice).toBe('Change not applied. The formula in C5 cannot be copied: at B5 it would point outside the sheet.');

    // The next drag works, and one undo takes it back.
    await selectCells(page, 'H1');
    await dragFillHandle(page, 'H1', 'H2');
    // H2 = SUM(C2:G2); those cells are empty.
    expect(await cellsOf(page, ['H2'])).toEqual({ H2: ['=SUM(C2:G2)', 0] });
    expect((await editState(page)).revision).toBe(9);
    await page.keyboard.press('ControlOrMeta+z');
    await settle(page);
    expect(await cellsOf(page, ['H1', 'H2'])).toEqual({ H1: ['=SUM(C1:G1)', 700], H2: BLANK });
    expect((await editState(page)).revision).toBe(10);
    expect(errors).toEqual([]);
  });

  test('a double click on the fill handle fills down, dragging it back clears, and a click on it does nothing', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    await pasteText(page, 'A2', '3\n4\n5');
    await selectCells(page, 'B1');
    const handle = await fillHandle(page, 'B1');
    await page.mouse.dblclick(handle.x, handle.y);
    await settle(page);
    // Down as far as column A has entries: B2 = 6, B3 = 8, B4 = 10.
    expect(await cellsOf(page, ['B2', 'B3', 'B4', 'B5'])).toEqual({ B2: ['=A2*2', 6], B3: ['=A3*2', 8], B4: ['=A4*2', 10], B5: BLANK });
    let state = await editState(page);
    expect(state.revision).toBe(2);
    expect(state.selection).toBe('B1:B4');

    // Dragging the handle back over the selection clears what it gives up.
    await selectCells(page, 'B1', 'B4');
    await dragFillHandle(page, 'B4', 'B2');
    expect(await cellsOf(page, ['B1', 'B2', 'B3', 'B4'])).toEqual({ B1: ['=A1*2', 20], B2: ['=A2*2', 6], B3: BLANK, B4: BLANK });
    state = await editState(page);
    expect(state.revision).toBe(3);
    expect(state.selection).toBe('B1:B2');

    // The grid toolkit remembers a drag that changed nothing (here, one back
    // over empty cells); a click on another cell's handle must not replay it.
    await selectCells(page, 'H5', 'H7');
    await dragFillHandle(page, 'H7', 'H5');
    state = await editState(page);
    expect(state.revision).toBe(3);
    expect(state.selection).toBe('H5');
    await selectCells(page, 'C1');
    const other = await fillHandle(page, 'C1');
    await page.mouse.click(other.x, other.y);
    await settle(page);
    expect(await cellsOf(page, ['C1', 'C2', 'B3'])).toEqual({ C1: ['=B1+5', 25], C2: BLANK, B3: BLANK });
    state = await editState(page);
    expect(state.revision).toBe(3);
    expect(state.selection).toBe('C1');
    expect(state.blocked).toEqual([]);

    await page.keyboard.press('ControlOrMeta+z');
    await settle(page);
    expect(await cellsOf(page, ['B3', 'B4'])).toEqual({ B3: ['=A3*2', 8], B4: ['=A4*2', 10] });
    await page.keyboard.press('ControlOrMeta+z');
    await settle(page);
    expect(await cellsOf(page, ['B2', 'B3', 'B4'])).toEqual({ B2: BLANK, B3: BLANK, B4: BLANK });
    expect((await editState(page)).revision).toBe(5);
    expect(errors).toEqual([]);
  });

  test('a formula cell clicked while another cell is being edited keeps its outline and fill handle', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    // Open an editor with a double click and leave it by clicking a formula
    // cell. The grid toolkit used to erase that cell's outline, so the first
    // drag from its corner selected cells instead of filling them.
    await selectCells(page, 'H5');
    const h5 = await cellCentre(page, 'H5');
    await page.mouse.dblclick(h5.x, h5.y);
    await page.waitForTimeout(400);
    await selectCells(page, 'F1');
    await dragFillHandle(page, 'F1', 'F3');
    expect(await cellsOf(page, ['F2', 'F3'])).toEqual({ F2: ['=SUM(A2:E2)', 0], F3: ['=SUM(A3:E3)', 0] });
    let state = await editState(page);
    expect(state.revision).toBe(1);
    expect(state.selection).toBe('F1:F3');

    // The everyday case: type a value, then click a formula cell.
    await selectCells(page, 'A2');
    await page.keyboard.type('4');
    await selectCells(page, 'B1');
    await settle(page);
    await dragFillHandle(page, 'B1', 'B2');
    expect(await cellsOf(page, ['A2', 'B2', 'F2'])).toEqual({ A2: [null, 4], B2: ['=A2*2', 8], F2: ['=SUM(A2:E2)', 12] });
    state = await editState(page);
    expect(state.revision).toBe(3);
    expect(state.selection).toBe('B1:B2');

    // A formula still being typed hides the outline as before and commits normally.
    await selectCells(page, 'H8');
    await page.keyboard.type('=A1+');
    await clickCell(page, 'B1');
    await page.keyboard.press('Enter');
    await settle(page);
    expect(await cellsOf(page, ['H8'])).toEqual({ H8: ['=A1+B1', 30] });
    expect((await editState(page)).blocked).toEqual([]);
    expect(errors).toEqual([]);
  });

  test('the fill handle continues number, text and name series, copies a single number and refuses other patterns', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    const refused =
      'Fill continues numbers (1, 2, 3), text ending in a number (Item 1) and day and month names. Dates, times and other patterns are not available yet. Ctrl+D and Ctrl+R copy as they are.';
    // Microsoft: 1, 3 continues 5, 7, 9.
    await pasteText(page, 'H1', '1\n3');
    await selectCells(page, 'H1', 'H2');
    await dragFillHandle(page, 'H2', 'H5');
    expect(await cellsOf(page, ['H1', 'H2', 'H3', 'H4', 'H5', 'H6'])).toEqual({ H1: [null, 1], H2: [null, 3], H3: [null, 5], H4: [null, 7], H5: [null, 9], H6: BLANK });
    let state = await editState(page);
    expect(state.revision).toBe(2);
    expect(state.selection).toBe('H1:H5');
    expect(state.blocked).toEqual([]);
    // The series is one edit: one undo takes all of it back.
    await page.keyboard.press('ControlOrMeta+z');
    await settle(page);
    expect(await cellsOf(page, ['H2', 'H3', 'H4', 'H5'])).toEqual({ H2: [null, 3], H3: BLANK, H4: BLANK, H5: BLANK });
    expect((await editState(page)).revision).toBe(3);

    // Microsoft: Item1 continues Item2, Item3, Item4.
    await typeInto(page, 'I1', 'Item1');
    await selectCells(page, 'I1');
    await dragFillHandle(page, 'I1', 'I4');
    expect(await cellsOf(page, ['I1', 'I2', 'I3', 'I4', 'I5'])).toEqual({ I1: [null, 'Item1'], I2: [null, 'Item2'], I3: [null, 'Item3'], I4: [null, 'Item4'], I5: BLANK });
    expect((await editState(page)).revision).toBe(5);

    // Microsoft: Monday continues Tuesday, Wednesday, Thursday. Filled across a row.
    await typeInto(page, 'A6', 'Monday');
    await selectCells(page, 'A6');
    await dragFillHandle(page, 'A6', 'D6');
    expect(await cellsOf(page, ['A6', 'B6', 'C6', 'D6', 'E6'])).toEqual({ A6: [null, 'Monday'], B6: [null, 'Tuesday'], C6: [null, 'Wednesday'], D6: [null, 'Thursday'], E6: BLANK });
    state = await editState(page);
    expect(state.revision).toBe(7);
    expect(state.selection).toBe('A6:D6');

    // Microsoft: drag up to fill in decreasing order. Above 5, 6 come 4 and 3.
    await pasteText(page, 'G4', '5\n6');
    await selectCells(page, 'G4', 'G5');
    await dragFillHandle(page, 'G5', 'G2');
    expect(await cellsOf(page, ['G1', 'G2', 'G3', 'G4', 'G5'])).toEqual({ G1: BLANK, G2: [null, 3], G3: [null, 4], G4: [null, 5], G5: [null, 6] });
    state = await editState(page);
    expect(state.revision).toBe(9);
    expect(state.selection).toBe('G2:G5');

    // Microsoft: "For the series 2, 2, 2, 2..., type 2 in first cell only."
    await typeInto(page, 'C3', '2');
    await selectCells(page, 'C3');
    await dragFillHandle(page, 'C3', 'C5');
    expect(await cellsOf(page, ['C3', 'C4', 'C5', 'C6'])).toEqual({ C3: [null, 2], C4: [null, 2], C5: [null, 2], C6: [null, 'Wednesday'] });
    expect((await editState(page)).revision).toBe(11);

    // Counting back from Item1 gives Item0 and then nothing: the whole drag is refused.
    await typeInto(page, 'E9', 'Item1');
    await selectCells(page, 'E9');
    await dragFillHandle(page, 'E9', 'E7');
    expect(await cellsOf(page, ['E7', 'E8', 'E9'])).toEqual({ E7: BLANK, E8: BLANK, E9: [null, 'Item1'] });
    state = await editState(page);
    expect(state.revision).toBe(12);
    expect(state.notice).toBe('Change not applied. The series cannot be continued as far as E7.');
    await page.locator('#notice-close').click();

    // A number inside the text is a pattern this page does not continue: nothing is written.
    await typeInto(page, 'A8', 'Q1 2024');
    await selectCells(page, 'A8');
    await dragFillHandle(page, 'A8', 'A10');
    expect(await cellsOf(page, ['A8', 'A9', 'A10'])).toEqual({ A8: [null, 'Q1 2024'], A9: BLANK, A10: BLANK });
    state = await editState(page);
    expect(state.revision).toBe(13);
    expect(state.notice).toBe(refused);
    expect(state.blocked.at(-1)).toBe('sheet.command.auto-fill');
    await page.locator('#notice-close').click();

    // Ctrl+D copies the top cell down whatever it holds.
    await selectCells(page, 'H1', 'H3');
    await page.keyboard.press('ControlOrMeta+d');
    await settle(page);
    expect(await cellsOf(page, ['H1', 'H2', 'H3', 'H4'])).toEqual({ H1: [null, 1], H2: [null, 1], H3: [null, 1], H4: BLANK });
    expect((await editState(page)).revision).toBe(14);
    expect(errors).toEqual([]);
  });

  test('the fill handle refuses a date, which Excel would continue day by day', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    // fixtures/corpus/op_styles_number_formats.xlsx: B1 holds 45351 drawn as yyyy-mm-dd.
    // Column A is 18 characters (126px) and column B 22 (154px), after a 46px row header.
    await page.locator('#file').setInputFiles('../../fixtures/corpus/op_styles_number_formats.xlsx');
    await expect(page.locator('#status')).toHaveText('op_styles_number_formats.xlsx · All changes calculated · Version 0');
    const held = () =>
      page.evaluate(() => (window as any).__spike.then((s: any) => ['B1', 'B2', 'B3'].map((address) => s.adapter.cell('Formats', address).raw)));
    const before = await held();
    expect(before[0]).toBe(45351);
    const origin = await gridOrigin(page);
    const b1 = { x: origin.x + 46 + 126 + 77, y: origin.y + ROW1_CENTRE };
    await page.waitForTimeout(550);
    await page.mouse.click(b1.x, b1.y);
    await settle(page);
    await page.mouse.move(b1.x + 76, b1.y + 11);
    await page.waitForTimeout(120);
    await page.mouse.down();
    await page.mouse.move(b1.x + 38, b1.y + 30, { steps: 6 });
    await page.mouse.move(b1.x, b1.y + 48, { steps: 6 });
    await page.waitForTimeout(120);
    await page.mouse.up();
    await settle(page);
    const state = await editState(page);
    expect(state.notice).toBe(
      'Fill continues numbers (1, 2, 3), text ending in a number (Item 1) and day and month names. Dates, times and other patterns are not available yet. Ctrl+D and Ctrl+R copy as they are.',
    );
    expect(state.blocked.at(-1)).toBe('sheet.command.auto-fill');
    expect(state.revision).toBe(0);
    expect(await held()).toEqual(before);
    expect(errors).toEqual([]);
  });

  test('a copy pressed while Delete is still being applied is refused and writes nothing to the clipboard, so a paste cannot bring the deleted cells back', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    // B3 and C3 hold 1 and 2. The clipboard now holds that text, which is not a copy made on this page.
    await pasteText(page, 'B3', '1\t2');
    expect(await cellsOf(page, ['B3', 'C3'])).toEqual({ B3: [null, 1], C3: [null, 2] });
    expect((await editState(page)).revision).toBe(1);

    // Hold every reply from Forge until released, and count what the page writes to the clipboard.
    await page.evaluate(() =>
      (window as any).__spike.then((s: any) => {
        const w = window as any;
        w.__clipboardWrites = 0;
        for (const name of ['write', 'writeText'] as const) {
          const original = (Clipboard.prototype as any)[name];
          (Clipboard.prototype as any)[name] = function (...args: unknown[]) {
            w.__clipboardWrites += 1;
            return original.apply(this, args);
          };
        }
        w.__held = new Promise<void>((resolve) => (w.__release = resolve));
        const send = s.client.applyAndCalculate.bind(s.client);
        s.client.applyAndCalculate = async (...args: unknown[]) => {
          const reply = await send(...args);
          await w.__held;
          return reply;
        };
      }),
    );
    const writes = () => page.evaluate(() => (window as any).__clipboardWrites as number);

    await selectCells(page, 'B1', 'C1');
    await page.keyboard.press('Delete');
    await page.keyboard.press('ControlOrMeta+c');
    await page.waitForTimeout(250);
    // Forge has cleared B1 and C1, but its reply is held, so the view still shows them.
    expect(await cellsOf(page, ['B1', 'C1'])).toEqual({ B1: ['=A1*2', 20], C1: ['=B1+5', 25] });
    let state = await editState(page);
    expect.soft(state.notice).toBe('The last change is still being applied, so nothing was copied. Copy again.');
    expect.soft(state.blocked.at(-1)).toBe('univer.command.copy');
    expect.soft(await writes(), 'clipboard writes by the refused copy').toBe(0);

    await page.evaluate(() => (window as any).__release());
    await settle(page);
    // B1 and C1 are empty, so D1 = 0*3 = 0, E1 = 0-0 = 0, F1 = 10+0+0+0+0 = 10.
    expect(await cellsOf(page, ['B1', 'C1', 'D1', 'F1'])).toEqual({ B1: BLANK, C1: BLANK, D1: ['=C1*3', 0], F1: ['=SUM(A1:E1)', 10] });
    expect((await editState(page)).revision).toBe(2);

    // The clipboard is as it was before the refused copy: the text 1 and 2,
    // not the formulas Delete removed (which would arrive as =A5*2 and =B5+5).
    await selectCells(page, 'B5');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    expect(await cellsOf(page, ['B5', 'C5'])).toEqual({ B5: [null, 1], C5: [null, 2] });
    expect((await editState(page)).revision).toBe(3);

    // Copied again now that the clear is applied, B1:C1 is two empty cells, and pasting them over B3:C3 empties those.
    await copyCells(page, 'B1', 'C1');
    expect(await writes()).toBeGreaterThan(0);
    await selectCells(page, 'B3');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    expect(await cellsOf(page, ['B3', 'C3'])).toEqual({ B3: BLANK, C3: BLANK });
    state = await editState(page);
    expect(state.revision).toBe(4);
    expect(state.selection).toBe('B3:C3');
    expect(errors).toEqual([]);
  });

  test('copying text inside the cell editor or the formula bar is a text copy: it is not refused while a change is pending, and pasting it writes the copied text, not the whole cell', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    await typeInto(page, 'A3', 'hello');
    expect((await editState(page)).revision).toBe(1);
    await page.evaluate(() => navigator.clipboard.writeText('EARLIER'));

    // The last two letters, selected inside the editor and copied.
    const a3 = await cellCentre(page, 'A3');
    await page.waitForTimeout(550);
    await page.mouse.dblclick(a3.x, a3.y);
    await page.waitForTimeout(300);
    await page.keyboard.press('End');
    await page.keyboard.press('Shift+ArrowLeft');
    await page.keyboard.press('Shift+ArrowLeft');
    await page.keyboard.press('ControlOrMeta+c');
    await page.waitForTimeout(250);
    await page.keyboard.press('Escape');
    await page.waitForTimeout(250);
    // The paste is the two letters. A copy of the cell would have written
    // hello, and a copy that did not happen would have written EARLIER.
    await selectCells(page, 'A5');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    expect(await cellsOf(page, ['A3', 'A5'])).toEqual({ A3: [null, 'hello'], A5: [null, 'lo'] });
    expect((await editState(page)).revision).toBe(2);

    // The same copy while a change is still being applied: hold every reply from Forge until released.
    await page.evaluate(() => navigator.clipboard.writeText('EARLIER'));
    await page.evaluate(() =>
      (window as any).__spike.then((s: any) => {
        const w = window as any;
        w.__held = new Promise<void>((resolve) => (w.__release = resolve));
        const send = s.client.applyAndCalculate.bind(s.client);
        s.client.applyAndCalculate = async (...args: unknown[]) => {
          const reply = await send(...args);
          await w.__held;
          return reply;
        };
      }),
    );
    await selectCells(page, 'B3');
    await page.keyboard.type('7', { delay: 15 });
    await page.keyboard.press('Enter');
    await page.waitForTimeout(250);
    await page.waitForTimeout(550);
    await page.mouse.dblclick(a3.x, a3.y);
    await page.waitForTimeout(300);
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.press('ControlOrMeta+c');
    await page.waitForTimeout(250);
    let state = await editState(page);
    expect(state.notice).not.toContain('nothing was copied');
    expect(state.blocked).not.toContain('univer.command.copy');
    await page.keyboard.press('Escape');
    await page.evaluate(() => (window as any).__release());
    await settle(page);
    expect(await cellsOf(page, ['A3', 'B3'])).toEqual({ A3: [null, 'hello'], B3: [null, 7] });
    expect((await editState(page)).revision).toBe(3);
    // The clipboard holds the editor's text, not the EARLIER a refused copy would have left.
    await selectCells(page, 'A6');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    expect(await cellsOf(page, ['A6'])).toEqual({ A6: [null, 'hello'] });
    state = await editState(page);
    expect(state.revision).toBe(4);

    // The formula bar is the same editor reached another way: its text is copied while a change is pending too.
    await page.evaluate(() => navigator.clipboard.writeText('EARLIER'));
    await page.evaluate(() => {
      const w = window as any;
      w.__held = new Promise<void>((resolve) => (w.__release = resolve));
    });
    await selectCells(page, 'B3');
    await page.keyboard.type('8', { delay: 15 });
    await page.keyboard.press('Enter');
    await page.waitForTimeout(250);
    await selectCells(page, 'A3');
    await page.locator('[data-u-comp="formula-bar"] [contenteditable="true"], [data-u-comp="formula-bar"] canvas').last().click();
    await page.waitForTimeout(300);
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.press('ControlOrMeta+c');
    await page.waitForTimeout(250);
    state = await editState(page);
    expect(state.notice).not.toContain('nothing was copied');
    expect(state.blocked).not.toContain('univer.command.copy');
    await page.keyboard.press('Escape');
    await page.evaluate(() => (window as any).__release());
    await settle(page);
    expect(await cellsOf(page, ['A3', 'B3'])).toEqual({ A3: [null, 'hello'], B3: [null, 8] });
    await selectCells(page, 'A7');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    expect(await cellsOf(page, ['A7'])).toEqual({ A7: [null, 'hello'] });
    state = await editState(page);
    expect(state.revision).toBe(6);
    expect(errors).toEqual([]);
  });

  test('cut is refused, and a paste whose formula would leave the sheet changes nothing', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    await selectCells(page, 'B1');
    await page.keyboard.press('ControlOrMeta+x');
    await settle(page);
    let state = await editState(page);
    expect(state.notice).toBe('Cut is not available yet. Copy and paste, then clear the original with Delete.');
    expect(state.blocked.at(-1)).toMatch(/cut$/);
    expect(state.revision).toBe(0);
    await page.locator('#notice-close').click();

    // =A1*2 one column to the left would point before column A.
    await copyCells(page, 'B1');
    await selectCells(page, 'A3');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    state = await editState(page);
    expect(state.notice).toBe('Change not applied. The formula in B1 cannot be copied: at A3 it would point outside the sheet.');
    expect(state.revision).toBe(0);
    expect(await cellsOf(page, ['A3', 'B1'])).toEqual({ A3: BLANK, B1: ['=A1*2', 20] });
    expectDisplayed(await view(page), INITIAL);
    expect(errors).toEqual([]);
  });

  test('a copy repeats over a selection it fits a whole number of times, and a long paste grows the grid', async ({ page }) => {
    const errors = await boot(page, 'not-execute');
    // A1:B1 (10 and =A1*2) into A3:D4: two across and two down.
    await copyCells(page, 'A1', 'B1');
    await selectCells(page, 'A3', 'D4');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    for (const row of [3, 4]) {
      expect(await cellsOf(page, [`A${row}`, `B${row}`, `C${row}`, `D${row}`, `E${row}`])).toEqual({
        [`A${row}`]: [null, 10], [`B${row}`]: [`=A${row}*2`, 20], [`C${row}`]: [null, 10], [`D${row}`]: [`=C${row}*2`, 20], [`E${row}`]: BLANK,
      });
    }
    let state = await editState(page);
    expect(state.revision).toBe(1);
    expect(state.selection).toBe('A3:D4');
    await page.keyboard.press('ControlOrMeta+z');
    await settle(page);
    expect(await cellsOf(page, ['A3', 'B3', 'C3', 'D3', 'A4', 'D4'])).toEqual({ A3: BLANK, B3: BLANK, C3: BLANK, D3: BLANK, A4: BLANK, D4: BLANK });
    expect((await editState(page)).revision).toBe(2);

    // Three columns is not a whole number of two-column copies: one copy at the top left.
    await selectCells(page, 'A6', 'C6');
    await page.keyboard.press('ControlOrMeta+v');
    await settle(page);
    expect(await cellsOf(page, ['A6', 'B6', 'C6'])).toEqual({ A6: [null, 10], B6: ['=A6*2', 20], C6: BLANK });
    state = await editState(page);
    expect(state.revision).toBe(3);
    expect(state.selection).toBe('A6:B6');

    // 300 rows from row 10: the last is row 309, and the grid keeps 100 rows beyond it.
    const lines = Array.from({ length: 300 }, (_, i) => `${i + 10}\t=A${i + 10}*2`).join('\n');
    await pasteText(page, 'A10', lines);
    expect(await cellsOf(page, ['A10', 'B10', 'A309', 'B309', 'A310'])).toEqual({
      A10: [null, 10], B10: ['=A10*2', 20], A309: [null, 309], B309: ['=A309*2', 618], A310: BLANK,
    });
    expect((await editState(page)).revision).toBe(4);
    const shape = await page.evaluate(() =>
      (window as any).__spike.then((s: any) => {
        const sheet = s.host.univerAPI.getActiveWorkbook().getActiveSheet();
        return { rows: sheet.getMaxRows(), cols: sheet.getMaxColumns() };
      }),
    );
    expect(shape).toEqual({ rows: 409, cols: 26 });
    expect(errors).toEqual([]);
  });
});

