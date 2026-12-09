//! Boolean cells, empty values and error cells read as Python reads them.
//!
//! Rust read `true`/`false` in a Boolean cell that Python refuses, refused an
//! empty `<v/>` on shared-string and Boolean cells that Python reads as
//! blank, and gave an error cell without a value no code. The Python half is
//! `python/tests/test_boolean_and_empty_cells.py`.
use std::collections::BTreeMap;
use std::io::{Cursor, Read, Write};
use workbook_forge::toolkit::CellValue;
use workbook_forge::xlsx::{XlsxError, import_xlsx_bytes};

const MAIN_NS: &str = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";

fn with_cell(cell: &str) -> Vec<u8> {
    let base = std::fs::read(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../fixtures/realtime-chain.xlsx"
    ))
    .unwrap();
    let mut archive = zip::ZipArchive::new(Cursor::new(base)).unwrap();
    let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
    for index in 0..archive.len() {
        let mut file = archive.by_index(index).unwrap();
        let mut data = Vec::new();
        file.read_to_end(&mut data).unwrap();
        if file.name() == "xl/worksheets/sheet1.xml" {
            data = format!(
                r#"<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{MAIN_NS}"><sheetData><row r="1">{cell}</row></sheetData></worksheet>"#
            )
            .into_bytes();
        }
        writer
            .start_file(file.name(), zip::write::SimpleFileOptions::default())
            .unwrap();
        writer.write_all(&data).unwrap();
    }
    writer.finish().unwrap().into_inner()
}

fn read(cell: &str) -> Result<CellValue, XlsxError> {
    let workbook = import_xlsx_bytes(&with_cell(cell), BTreeMap::new(), BTreeMap::new())?;
    let snapshot = workbook.snapshot();
    Ok(snapshot.sheets[0]
        .cells
        .get("A1")
        .map(|cell| cell.value.clone())
        .unwrap_or(CellValue::Blank))
}

#[test]
fn boolean_and_shared_string_cells_read() {
    for (cell, expected) in [
        (r#"<c r="A1" t="b"><v>1</v></c>"#, CellValue::Boolean(true)),
        (r#"<c r="A1" t="b"><v>0</v></c>"#, CellValue::Boolean(false)),
        (r#"<c r="A1" t="b"><v></v></c>"#, CellValue::Blank),
        (r#"<c r="A1" t="b"/>"#, CellValue::Blank),
        (r#"<c r="A1" t="s"><v></v></c>"#, CellValue::Blank),
    ] {
        assert_eq!(read(cell).expect(cell), expected, "{cell}");
    }
}

#[test]
fn other_boolean_and_error_spellings_are_package_damaged() {
    for cell in [
        r#"<c r="A1" t="b"><v>true</v></c>"#,
        r#"<c r="A1" t="b"><v>false</v></c>"#,
        r#"<c r="A1" t="b"><v>2</v></c>"#,
        r#"<c r="A1" t="e"/>"#,
        r#"<c r="A1" t="e"><v></v></c>"#,
    ] {
        let error = read(cell).expect_err(cell);
        assert_eq!(error.code(), "package_damaged", "{cell}: {error}");
    }
}
