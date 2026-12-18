// Shared helpers for Formula Lab acceptance specs.
// Split from acceptance.spec.ts along FLOWS.md groups (edit/export, fill/clipboard, touch).
import { expect, type Page } from '@playwright/test';

export const ADDRESSES = ['A1', 'B1', 'C1', 'D1', 'E1', 'F1'] as const;
export const INITIAL = [10, 20, 25, 75, 55, 185];
export const AFTER_INPUT = [20, 40, 45, 135, 95, 335];
export const AFTER_FORMULA = [20, 40, 140, 420, 380, 1000];
export const FORMULAS = { B1: 'A1*2', C1: 'B1+5', D1: 'C1*3', E1: 'D1-B1', F1: 'SUM(A1:E1)' };

// Cell centres from the grid canvas's left edge (column width 88px, row 24px).
export const COLS: Record<string, number> = { A: 90, B: 178, C: 266, D: 354, E: 442, F: 530, G: 618, H: 706, I: 794 };

export async function boot(page: Page, mode: string) {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(`/?mode=${mode}`);
  await page.waitForFunction(() => (window as any).__spike, null, { timeout: 30_000 });
  await page.evaluate(() => (window as any).__spike.then(() => undefined));
  if (mode !== 'engine-only' && mode !== 'no-formula-plugins') {
    // Univer creates its cell and formula-bar editors after first render.
    await page.waitForFunction(
      () => (window as any).__spike.then((s: any) => s.adapter.docUnitIds().length === 2),
      null,
      { timeout: 15_000 },
    );
  }
  if (mode !== 'engine-only' && mode !== 'no-formula-plugins') {
    await focusGrid(page);
  } else {
    await clickCell(page, 'H5');
    await page.waitForTimeout(400);
  }
  return errors;
}

// Row 1's centre sits 32px below the grid canvas top (20px column header plus
// half a 24px row).
export const ROW1_CENTRE = 32;

// The grid canvas's page position. Measured rather than fixed because the app
// bar, the Developer strip and an open side panel all move or resize it.
export async function gridOrigin(page: Page) {
  return page.evaluate(() => {
    const rects = [...document.querySelectorAll('canvas')]
      .map((canvas) => canvas.getBoundingClientRect())
      .filter((rect) => rect.width > 0 && rect.height > 0);
    // Before Univer renders (or in modes without a grid) fall back to the
    // default 1280x800 layout, where the grid canvas starts at about y=86 (a
    // 58px app bar with the status on its own row, and Univer's 28px formula
    // bar).
    if (rects.length === 0) return { x: 0, y: 86 };
    const grid = rects.reduce((a, b) => (a.width * a.height >= b.width * b.height ? a : b));
    return { x: grid.x, y: grid.y };
  });
}

export async function clickCell(page: Page, address: string) {
  const origin = await gridOrigin(page);
  await page.mouse.click(
    origin.x + COLS[address[0]],
    origin.y + ROW1_CENTRE + (Number(address.slice(1)) - 1) * 24,
  );
}

// The first click focuses Univer's canvas; the editor is ready after it. The
// canvas is drawn a moment after the workbook and its editors exist, so click
// until the selection actually lands on H5.
export async function focusGrid(page: Page) {
  const selected = () =>
    page.evaluate(() =>
      (window as any).__spike.then((s: any) => {
        try {
          return s.host.univerAPI.getActiveWorkbook().getActiveSheet().getSelection().getActiveRange().getA1Notation();
        } catch {
          return null;
        }
      }),
    );
  await expect
    .poll(
      async () => {
        await clickCell(page, 'H5');
        await page.waitForTimeout(100);
        return selected();
      },
      { timeout: 10_000 },
    )
    .toBe('H5');
  await page.waitForTimeout(300);
}

/** Type into a cell through Univer's real cell editor and commit with Enter. */
export async function typeInto(page: Page, address: string, text: string) {
  await clickCell(page, address);
  await page.waitForTimeout(150);
  await page.keyboard.type(text, { delay: 15 });
  await page.keyboard.press('Enter');
  await settle(page);
}

export async function settle(page: Page) {
  await page.waitForTimeout(250);
  await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.idle().then(() => undefined)));
}

export async function view(page: Page) {
  return page.evaluate(async (addresses) => {
    const s = await (window as any).__spike;
    return {
      revision: s.adapter.revision as string,
      cells: Object.fromEntries(addresses.map((a: string) => [a, s.adapter.cell('Sheet1', a)])),
      divergence: s.adapter.divergence() as string[],
      audit: s.adapter.audit,
      notices: s.adapter.notices as string[],
    };
  }, [...ADDRESSES, 'H10']);
}

/** Forge's own state, read straight from the worker through the command API. */
export async function forge(page: Page) {
  return page.evaluate(async () => {
    const s = await (window as any).__spike;
    const [snapshot, calc] = await Promise.all([s.client.snapshot(), s.client.calculate()]);
    return { snapshot: snapshot.value, calc: calc.value };
  });
}

export function expectDisplayed(v: Awaited<ReturnType<typeof view>>, values: number[]) {
  ADDRESSES.forEach((address, i) => {
    expect(v.cells[address].displayed, `${address} displayed`).toBe(values[i]);
    expect(v.cells[address].raw, `${address} raw`).toBe(values[i]);
  });
  expect(v.divergence).toEqual([]);
}

export function expectUniverNeverCalculated(v: Awaited<ReturnType<typeof view>>) {
  expect(v.audit.calcRequests, 'Univer formula calculation requests').toEqual([]);
  expect(v.audit.calcOutputs, 'Univer formula calculation results').toEqual([]);
  expect(v.audit.facadeEvents, 'univerAPI.getFormula() calculation events').toEqual([]);
  expect(v.audit.foreignWrites, 'cell writes not from the projection').toEqual([]);
}

/** Select a cell and read Univer's formula bar (re-selecting while it settles). */
export async function formulaBarFor(page: Page, address: string) {
  await clickCell(page, address);
  await page.waitForTimeout(100);
  return page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.formulaBarText()));
}


/** `[formula, value]` for each address; a blank cell is `[null, null]`. */
export async function cellsOf(page: Page, addresses: string[]) {
  return page.evaluate(
    (list) =>
      (window as any).__spike.then((s: any) =>
        Object.fromEntries(list.map((a: string) => [a, [s.adapter.cell('Sheet1', a).formula, s.adapter.cell('Sheet1', a).raw]])),
      ),
    addresses,
  ) as Promise<Record<string, [string | null, unknown]>>;
}

export async function editState(page: Page) {
  return page.evaluate(() =>
    (window as any).__spike.then((s: any) => ({
      revision: Number(s.adapter.revision),
      selection: s.host.univerAPI.getActiveWorkbook().getActiveSheet().getSelection().getActiveRange().getA1Notation() as string,
      notice: (document.querySelector('#notices')?.textContent ?? '') as string,
      blocked: s.adapter.audit.blocked as string[],
      divergence: s.adapter.divergence() as string[],
      foreignWrites: s.adapter.audit.foreignWrites as string[],
    })),
  );
}

export async function cellCentre(page: Page, address: string) {
  const origin = await gridOrigin(page);
  return { x: origin.x + COLS[address[0]], y: origin.y + ROW1_CENTRE + (Number(address.slice(1)) - 1) * 24 };
}

/** Select one cell, or a range by clicking one corner and shift-clicking the other. */
export async function selectCells(page: Page, from: string, to = from) {
  // Two quick clicks on one cell would open its editor, so let any earlier click age first.
  await page.waitForTimeout(550);
  await clickCell(page, from);
  if (to !== from) {
    await page.keyboard.down('Shift');
    await clickCell(page, to);
    await page.keyboard.up('Shift');
  }
  await page.waitForTimeout(250);
}

// The fill handle is the small square on the selection's bottom-right corner:
// 44px right of and 12px below the centre of an 88 by 24 cell.
export async function fillHandle(page: Page, corner: string) {
  const centre = await cellCentre(page, corner);
  return { x: centre.x + 43, y: centre.y + 11 };
}

/** Drag the fill handle of a selection whose bottom-right cell is `corner` to the cell `to`. */
export async function dragFillHandle(page: Page, corner: string, to: string) {
  const handle = await fillHandle(page, corner);
  const target = await cellCentre(page, to);
  await page.mouse.move(handle.x, handle.y);
  await page.waitForTimeout(120);
  await page.mouse.down();
  await page.mouse.move((handle.x + target.x) / 2, (handle.y + target.y) / 2, { steps: 6 });
  await page.mouse.move(target.x, target.y, { steps: 6 });
  await page.waitForTimeout(120);
  await page.mouse.up();
  await settle(page);
}

export async function pasteText(page: Page, address: string, text: string) {
  await page.evaluate((value) => navigator.clipboard.writeText(value), text);
  await selectCells(page, address);
  await page.keyboard.press('ControlOrMeta+v');
  await settle(page);
}

export async function copyCells(page: Page, from: string, to = from) {
  await selectCells(page, from, to);
  await page.keyboard.press('ControlOrMeta+c');
  await page.waitForTimeout(250);
}

/** After a change, the version and the `Not downloaded` mark fit in the status line at each width. */
export async function expectStatusFits(page: Page, widths: number[], height: number) {
  for (const width of widths) {
    await page.setViewportSize({ width, height });
    await page.goto('/');
    await page.evaluate(() => (window as any).__spike.then(() => undefined));
    await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.edit([{ sheet: 'Sheet1', address: 'A1', value: 5 }], 'narrow')));
    await expect(page.locator('#save-state')).toHaveText(' · Not downloaded');
    await expect(page.locator('#version')).toHaveText('Version 1');
    const line = (await page.locator('#status').boundingBox())!;
    for (const id of ['version', 'save-state']) {
      const box = (await page.locator(`#${id}`).boundingBox())!;
      expect(box.x + box.width, `${id} at ${width}px`).toBeLessThanOrEqual(line.x + line.width);
    }
    // Calculated is the green dot alone; the words are still there for a screen reader.
    await expect(page.locator('#calc-state')).toHaveText('All changes calculated');
    expect((await page.locator('#calc-state').boundingBox())!.width, `dot at ${width}px`).toBeGreaterThan(0);
  }
}

/**
 * Above 720px the status used to share a row with the buttons, and the version
 * and `Not downloaded` were clipped on a tablet. They sit on the next row
 * through 1439px. One load, then each width, as a tablet rotating would.
 */
export async function expectWideStatusFits(page: Page, widths: number[], height: number) {
  await page.setViewportSize({ width: widths[0], height });
  await page.goto('/');
  await page.evaluate(() => (window as any).__spike.then(() => undefined));
  await page.evaluate(() => (window as any).__spike.then((s: any) => s.adapter.edit([{ sheet: 'Sheet1', address: 'A1', value: 5 }], 'tablet')));
  await expect(page.locator('#save-state')).toHaveText(' · Not downloaded');
  await expect(page.locator('#version')).toHaveText('Version 1');
  for (const width of widths) {
    await page.setViewportSize({ width, height });
    const clipped = await page.locator('#status').evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(clipped, `status overflow at ${width}px`).toBeLessThanOrEqual(1);
    const line = (await page.locator('#status').boundingBox())!;
    for (const id of ['doc-name', 'calc-state', 'version', 'save-state']) {
      const box = (await page.locator(`#${id}`).boundingBox())!;
      expect(box.width, `${id} at ${width}px`).toBeGreaterThan(0);
      expect(box.x, `${id} at ${width}px`).toBeGreaterThanOrEqual(line.x - 1);
      expect(box.x + box.width, `${id} at ${width}px`).toBeLessThanOrEqual(line.x + line.width + 1);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth), `page overflow at ${width}px`).toBe(width);
    for (const id of ['undo', 'redo', 'new', 'file', 'export', 'functions-toggle', 'bindings-toggle', 'theme-toggle']) {
      const box = (await page.locator(`#${id}`).boundingBox())!;
      expect(box, id).not.toBeNull();
      expect(box.x, `${id} at ${width}px`).toBeGreaterThanOrEqual(-1);
      expect(box.x + box.width, `${id} at ${width}px`).toBeLessThanOrEqual(width + 1);
      expect(box.y + box.height, `${id} at ${width}px`).toBeLessThanOrEqual(height + 1);
    }
  }
}

export const CELL_EDITOR = '__editor___INTERNAL_EDITOR__DOCS_NORMAL';
export const BAR_EDITOR = '__editor___INTERNAL_EDITOR__DOCS_FORMULA_BAR';
export const PHONE = { width: 390, height: 664 };

export async function touchState(page: Page) {
  return page.evaluate(() =>
    (window as any).__spike.then((s: any) => {
      const active = document.activeElement as HTMLElement | null;
      const book = s.host.univerAPI.getActiveWorkbook();
      const sheet = book.getActiveSheet();
      const scroll = sheet.getScrollState();
      return {
        focused: active?.id ?? '',
        inputmode: active?.getAttribute('inputmode') ?? null,
        fontSize: active ? Number.parseFloat(getComputedStyle(active).fontSize) : 0,
        editorModes: ['__editor___INTERNAL_EDITOR__DOCS_NORMAL', '__editor___INTERNAL_EDITOR__DOCS_FORMULA_BAR'].map(
          (id) => document.getElementById(id)?.getAttribute('inputmode') ?? null,
        ),
        editing: book.isCellEditing() as boolean,
        selection: sheet.getSelection().getActiveRange().getA1Notation() as string,
        revision: Number(s.adapter.revision),
        formulaBar: s.adapter.formulaBarText() as string,
        row: scroll.sheetViewStartRow as number,
        column: scroll.sheetViewStartColumn as number,
        offsetX: scroll.offsetX as number,
        offsetY: scroll.offsetY as number,
        zoom: sheet.getZoom() as number,
        pageScroll: [window.scrollX, window.scrollY, document.documentElement.scrollTop, document.body.scrollTop],
        pageScale: window.visualViewport!.scale,
        mode: document.documentElement.dataset.touchInput,
        support: s.touch.state() as {
          touch: boolean;
          editing: boolean;
          editors: boolean;
          canvas: boolean;
          editButton: boolean;
          keyboardInset: number;
          compact: boolean;
        },
      };
    }),
  );
}

export async function tapCell(page: Page, address: string) {
  const centre = await cellCentre(page, address);
  await page.touchscreen.tap(centre.x, centre.y);
}

/** Two taps on one cell, closer together than the 350 ms double tap window. */
export async function doubleTapCell(page: Page, address: string) {
  await tapCell(page, address);
  await page.waitForTimeout(90);
  await tapCell(page, address);
  await page.waitForTimeout(250);
}

export async function bootTouch(page: Page) {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto('/');
  await page.waitForFunction(() => (window as any).__spike, null, { timeout: 30_000 });
  await page.evaluate(() => (window as any).__spike.then(() => undefined));
  await page.waitForFunction(
    () => (window as any).__spike.then((s: any) => s.adapter.docUnitIds().length === 2),
    null,
    { timeout: 15_000 },
  );
  // The canvas is drawn a moment after the workbook exists: tap until a
  // selection lands. The taps are further apart than a double tap.
  await expect
    .poll(
      async () => {
        await tapCell(page, 'C3');
        await page.waitForTimeout(450);
        return (await touchState(page)).selection;
      },
      { timeout: 15_000, intervals: [100] },
    )
    .toBe('C3');
  await page.waitForTimeout(450);
  return errors;
}

/** One finger down at `from`, moved to `to` in steps, held still so nothing glides, then lifted. */
export async function swipe(page: Page, from: { x: number; y: number }, to: { x: number; y: number }, pressFor = 0) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [from] });
  if (pressFor) await page.waitForTimeout(pressFor);
  const steps = 10;
  for (let i = 1; i <= steps; i += 1) {
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchMove',
      touchPoints: [{ x: from.x + ((to.x - from.x) * i) / steps, y: from.y + ((to.y - from.y) * i) / steps }],
    });
    await page.waitForTimeout(20);
  }
  await page.waitForTimeout(250);
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  await cdp.detach();
  await page.waitForTimeout(350);
}

/**
 * Make the visual viewport report `height` while the layout viewport keeps
 * its size, which is what Safari on iOS does when its keyboard opens.
 * Chromium has no on-screen keyboard, so the property is replaced and the
 * resize event is sent by hand. `null` puts the real value back.
 */
export async function setVisibleHeight(page: Page, height: number | null) {
  await page.evaluate((h) => {
    const viewport = window.visualViewport!;
    if (h === null) delete (viewport as any).height;
    else Object.defineProperty(viewport, 'height', { configurable: true, get: () => h });
    viewport.dispatchEvent(new Event('resize'));
  }, height);
}

/** Where the shell, the formula bar, the cell editor and the focused element are, in CSS px from the page top. */
export async function typingLayout(page: Page, row: number) {
  return page.evaluate(
    ([rowIndex]) =>
      (window as any).__spike.then((s: any) => {
        const box = (element: Element | null) => {
          const rect = element?.getBoundingClientRect();
          return rect ? { top: rect.top, bottom: rect.bottom, left: rect.left, right: rect.right } : null;
        };
        const grid = document.querySelector('canvas[id^="univer-sheet-main-canvas"]')!.parentElement!;
        const scroll = s.host.univerAPI.getActiveWorkbook().getActiveSheet().getScrollState();
        const gridTop = grid.getBoundingClientRect().top;
        // Independent arithmetic: 20px column header, 24px rows.
        const cellTop = gridTop + 20 + (rowIndex - scroll.sheetViewStartRow) * 24 - scroll.offsetY;
        const editorCanvas = [...document.querySelectorAll('#app canvas[id^="univer-doc-main-canvas"]')].find(
          (canvas) => !canvas.closest('[data-u-comp="formula-bar"]') && canvas.getBoundingClientRect().width > 0,
        );
        return {
          body: box(document.body)!,
          formulaBar: box(document.querySelector('[data-u-comp="formula-bar"]'))!,
          grid: box(grid)!,
          cell: { top: cellTop, bottom: cellTop + 24 },
          editor: box(editorCanvas ?? null),
          focused: box(document.activeElement),
          appBarShown: getComputedStyle(document.querySelector('.appbar')!).display !== 'none',
          statusBarShown: getComputedStyle(document.querySelector('.statusbar')!).display !== 'none',
          visibleHeightSet: document.documentElement.style.getPropertyValue('--visible-height'),
          pageScroll: [window.scrollX, window.scrollY, document.documentElement.scrollTop],
        };
      }),
    [row],
  );
}

export function expectTypingFits(layout: Awaited<ReturnType<typeof typingLayout>>, visible: number) {
  expect(layout.body.top, 'shell top').toBe(0);
  expect(layout.body.bottom, 'shell bottom').toBeCloseTo(visible, 0);
  expect(layout.formulaBar.top, 'formula bar top').toBeGreaterThanOrEqual(0);
  expect(layout.formulaBar.bottom, 'formula bar bottom').toBeLessThanOrEqual(visible);
  expect(layout.grid.bottom, 'grid bottom').toBeLessThanOrEqual(visible);
  // The cell: below the column header, above the end of the grid.
  expect(layout.cell.top, 'cell top').toBeGreaterThanOrEqual(layout.grid.top + 20 - 0.5);
  expect(layout.cell.bottom, 'cell bottom').toBeLessThanOrEqual(layout.grid.bottom + 0.5);
  // Univer's editor is drawn on that cell, and the element with the focus is in it.
  expect(layout.editor, 'cell editor').not.toBeNull();
  expect(Math.abs(layout.editor!.top - layout.cell.top), 'editor sits on its cell').toBeLessThanOrEqual(2);
  expect(layout.focused!.top, 'focused element top').toBeGreaterThanOrEqual(layout.cell.top - 2);
  expect(layout.focused!.bottom, 'focused element bottom').toBeLessThanOrEqual(visible);
  expect(layout.pageScroll, 'page scroll').toEqual([0, 0, 0]);
}

/**
 * Every control of the shell that a finger can reach right now, with its box,
 * and every pair of them closer than 8 CSS px. A control under the open panel
 * is not counted. The arrow that opens the list of names sits inside the name
 * box, so that pair is not a gap.
 */
export async function touchTargets(page: Page) {
  return page.evaluate(() => {
    const selector = [
      '.appbar button',
      '.appbar label.btn',
      '#panel-close',
      '.search',
      '[data-u-comp="defined-name"] input',
      '[data-u-comp="defined-name"] > a',
      '[data-u-comp="formula-bar-actions"] > *',
      '#app footer button',
      '#app footer input',
      '[data-u-comp="slide-tab-item"]',
    ].join(', ');
    const found = [...document.querySelectorAll<HTMLElement>(selector)]
      .map((element) => ({ element, rect: element.getBoundingClientRect() }))
      .filter(({ element, rect }) => {
        if (rect.width === 0 || rect.height === 0) return false;
        const top = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
        return !!top && (element.contains(top) || top.contains(element));
      });
    const name = (element: HTMLElement) =>
      element.id ||
      element.getAttribute('aria-label') ||
      (element.matches('.search') ? 'search' : '') ||
      (element.closest('[data-u-comp="defined-name"]') ? `name-box-${element.tagName.toLowerCase()}` : '') ||
      (element.closest('[data-u-comp="formula-bar-actions"]')
        ? `formula-action-${[...element.parentElement!.children].indexOf(element)}`
        : '') ||
      element.getAttribute('data-u-comp') ||
      element.textContent!.trim().slice(0, 16);
    const targets = found.map(({ element, rect }) => ({
      name: name(element),
      width: Math.round(rect.width * 10) / 10,
      height: Math.round(rect.height * 10) / 10,
      left: rect.left,
      right: rect.right,
    }));
    const close: string[] = [];
    for (let i = 0; i < found.length; i += 1) {
      for (let j = i + 1; j < found.length; j += 1) {
        const a = found[i];
        const b = found[j];
        if (a.element.contains(b.element) || b.element.contains(a.element)) continue;
        if (a.element.closest('[data-u-comp="defined-name"]') && b.element.closest('[data-u-comp="defined-name"]')) continue;
        const dx = Math.max(a.rect.left, b.rect.left) - Math.min(a.rect.right, b.rect.right);
        const dy = Math.max(a.rect.top, b.rect.top) - Math.min(a.rect.bottom, b.rect.bottom);
        const gap = Math.max(dx, dy);
        if (gap < 8) close.push(`${targets[i].name} / ${targets[j].name}: ${Math.round(gap * 10) / 10}px`);
      }
    }
    return {
      targets,
      close,
      pageWidth: [document.documentElement.scrollWidth, document.body.scrollWidth],
    };
  });
}

export function expectTouchTargets(found: Awaited<ReturnType<typeof touchTargets>>, width: number, names: string[]) {
  const seen = found.targets.map((target) => target.name);
  for (const name of names) expect(seen, `${name} is reachable`).toContain(name);
  for (const target of found.targets) {
    expect(target.width, `${target.name} width`).toBeGreaterThanOrEqual(44);
    expect(target.height, `${target.name} height`).toBeGreaterThanOrEqual(44);
    expect(target.left, `${target.name} left edge`).toBeGreaterThanOrEqual(0);
    expect(target.right, `${target.name} right edge`).toBeLessThanOrEqual(width);
  }
  expect(found.close, 'controls closer than 8px').toEqual([]);
  expect(found.pageWidth, 'no sideways overflow').toEqual([width, width]);
}

export const BLANK: [null, null] = [null, null];
