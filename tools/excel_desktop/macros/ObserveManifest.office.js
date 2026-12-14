/**
 * Workbook Forge — Excel Desktop / Excel on the web Office Script observer.
 * Paste into Automate → New Script. Edit OBSERVE_REFS to match the manifest.
 * Forces a recalculation via context, then returns a JSON dump string.
 * No usernames, home paths, machine names, or licence fields.
 *
 * After running, save the returned JSON as <workbook-id>.dump.json and run:
 *   python -m tools.excel_desktop observe --manifest MANIFEST.json \
 *     --driver manual --workbook-id <id> --manual-dump <dump.json>
 */
function main(workbook: ExcelScript.Workbook): string {
  const OBSERVE_REFS: string[] = ["Sheet1!A1", "Sheet1!B1"];

  // Application-level full rebuild is not exposed in Office Scripts; calculate
  // each sheet, then read displayed values. Prefer the VBA macro on Desktop
  // when CalculateFullRebuild is required.
  for (const sheet of workbook.getWorksheets()) {
    sheet.getUsedRange()?.calculate();
  }

  const cells: Record<string, string | number | boolean | null> = {};
  for (const ref of OBSERVE_REFS) {
    const bang = ref.indexOf("!");
    if (bang < 1) {
      continue;
    }
    const sheetName = ref.slice(0, bang);
    const address = ref.slice(bang + 1);
    const sheet = workbook.getWorksheet(sheetName);
    const range = sheet.getRange(address);
    const raw = range.getValue();
    const text = range.getText();
    if (text.startsWith("#")) {
      cells[ref] = text;
    } else if (raw === "" || raw === null || raw === undefined) {
      cells[ref] = null;
    } else if (typeof raw === "number" || typeof raw === "boolean") {
      cells[ref] = raw;
    } else {
      cells[ref] = String(raw);
    }
  }

  const dump = {
    driver: "manual_office_script",
    excel_version: null,
    full_recalc: false,
    workbook: workbook.getName(),
    cells,
    note: "Office Script uses per-sheet calculate; Desktop VBA uses CalculateFullRebuild.",
  };
  return JSON.stringify(dump, null, 2);
}
