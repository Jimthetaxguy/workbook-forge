//! Each documented limit, tested at the limit and one step past it.
//!
//! Deliberately changing any of these comparisons by one used to leave every
//! test passing. The last worksheet cell is XFD1048576: column 16384, row
//! 1048576.
use std::collections::BTreeMap;
use std::fs;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};

use serde_json::{Value, json};
use workbook_forge::agent::{AgentWorkbook, MAX_REQUEST_BYTES};
use workbook_forge::model::{Scalar, hydrate};
use workbook_forge::primitives::MAX_INTERCHANGE_BYTES;
use workbook_forge::toolkit::{
    CalculatedValue, Cell, CellAddress, CellReference, CellValue, Sheet, WorkbookModel, calculate,
};
use workbook_forge::{
    ARRAY_VALUE_ELEMENTS, ARRAY_VALUE_JSON_BYTES, FormulaError, FormulaResult, MAX_WORKBOOK_CELLS,
    admit_array_wire, check_array_value_json_bytes, check_workbook_populated_cells,
    compact_json_utf8_bytes, evaluate_result, operating_scenario, xlsx,
};

const TEXT_UNIT_LIMIT: usize = 32_767;
const ARRAY_ELEMENT_LIMIT: usize = 100_000;
const WORKBOOK_CELL_LIMIT: usize = 1_000_000;
const ARRAY_JSON_BYTE_LIMIT: usize = 1_048_576;
const LIMIT_BOUNDARIES: &str = include_str!("../../fixtures/limit-boundaries.v1.json");

static NEXT: AtomicUsize = AtomicUsize::new(0);

struct Scratch(PathBuf);

impl Scratch {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "workbook-forge-limits-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir_all(&path).unwrap();
        Self(path)
    }

    fn path(&self, name: &str) -> PathBuf {
        self.0.join(name)
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn a_reference_to_the_last_cell_is_accepted() {
    for address in ["A1", "XFD1", "A1048576", "XFD1048576"] {
        let reference = CellReference::parse(None, address).unwrap();
        assert!(reference.column <= 16_384 && reference.row <= 1_048_576);
    }
    let last = CellReference::parse(None, "XFD1048576").unwrap();
    assert_eq!((last.column, last.row), (16_384, 1_048_576));
}

#[test]
fn a_reference_past_the_last_cell_is_refused() {
    for address in ["XFE1", "A1048577", "XFE1048577"] {
        let error = CellReference::parse(None, address).unwrap_err();
        assert_eq!(error.code, "invalid_reference", "{address}");
    }
}

/// A request whose serialized form is exactly `length` bytes.
fn request_of(length: usize) -> Value {
    let empty = json!({"schema_version": 1, "id": "limit", "operation": "inspect", "arguments": {"padding": ""}});
    let base = serde_json::to_vec(&empty).unwrap().len();
    let request = json!({
        "schema_version": 1,
        "id": "limit",
        "operation": "inspect",
        "arguments": {"padding": "x".repeat(length - base)},
    });
    assert_eq!(serde_json::to_vec(&request).unwrap().len(), length);
    request
}

fn error_of(response: &Value) -> (String, String) {
    (
        response["error"]["code"].as_str().unwrap_or("").to_owned(),
        response["error"]["message"]
            .as_str()
            .unwrap_or("")
            .to_owned(),
    )
}

#[test]
fn a_request_of_exactly_the_limit_is_read() {
    let scratch = Scratch::new();
    let agent = AgentWorkbook::new(operating_scenario(), scratch.path("out")).unwrap();
    let (_, message) = error_of(&agent.handle(request_of(MAX_REQUEST_BYTES)));
    assert_ne!(message, "request exceeds 1 MiB");
}

#[test]
fn a_request_one_byte_over_the_limit_is_refused() {
    let scratch = Scratch::new();
    let agent = AgentWorkbook::new(operating_scenario(), scratch.path("out")).unwrap();
    let response = agent.handle(request_of(MAX_REQUEST_BYTES + 1));
    assert_eq!(response["ok"], json!(false));
    assert_eq!(
        error_of(&response),
        (
            "resource_limit".to_owned(),
            "request exceeds 1 MiB".to_owned()
        )
    );
}

/// Export the scenario, then rewrite its first worksheet to declare one
/// column range ending at `last_column`.
fn workbook_with_column_range(scratch: &Scratch, last_column: u32) -> PathBuf {
    let exported = xlsx::export_xlsx(&operating_scenario(), scratch.path("exported.xlsx")).unwrap();
    let mut archive = zip::ZipArchive::new(fs::File::open(&exported).unwrap()).unwrap();
    let rewritten = scratch.path(&format!("columns-{last_column}.xlsx"));
    let mut writer = zip::ZipWriter::new(fs::File::create(&rewritten).unwrap());
    let options =
        zip::write::SimpleFileOptions::default().compression_method(zip::CompressionMethod::Stored);
    let mut changed = 0;
    for index in 0..archive.len() {
        let mut entry = archive.by_index(index).unwrap();
        let name = entry.name().to_owned();
        let mut bytes = Vec::new();
        entry.read_to_end(&mut bytes).unwrap();
        if name == "xl/worksheets/sheet1.xml" {
            let text = String::from_utf8(bytes).unwrap();
            let columns = format!(
                "<cols><col min=\"{last_column}\" max=\"{last_column}\" width=\"9\" customWidth=\"1\"/></cols>"
            );
            let text = match (text.find("<cols>"), text.find("</cols>")) {
                (Some(start), Some(end)) => {
                    format!(
                        "{}{columns}{}",
                        &text[..start],
                        &text[end + "</cols>".len()..]
                    )
                }
                _ => text.replacen("<sheetData>", &format!("{columns}<sheetData>"), 1),
            };
            assert!(text.contains(&columns));
            bytes = text.into_bytes();
            changed += 1;
        }
        writer.start_file(name, options).unwrap();
        writer.write_all(&bytes).unwrap();
    }
    writer.finish().unwrap();
    assert_eq!(
        changed, 1,
        "the export should hold xl/worksheets/sheet1.xml"
    );
    rewritten
}

fn import(path: &Path) -> Result<xlsx::ImportedWorkbook, xlsx::XlsxError> {
    xlsx::import_xlsx(path, BTreeMap::new(), BTreeMap::new())
}

#[test]
fn a_column_range_ending_at_the_last_column_is_imported() {
    let scratch = Scratch::new();
    assert!(import(&workbook_with_column_range(&scratch, 16_384)).is_ok());
}

#[test]
fn a_column_range_ending_past_the_last_column_is_refused() {
    let scratch = Scratch::new();
    let error = import(&workbook_with_column_range(&scratch, 16_385))
        .err()
        .expect("column 16385 is outside the sheet");
    assert!(
        error.to_string().contains("invalid column range"),
        "{error}"
    );
}

fn cell_text_utf16_fixture() -> Value {
    let root: Value = serde_json::from_str(LIMIT_BOUNDARIES).unwrap();
    assert_eq!(root["cell_text_utf16"]["limit"], json!(TEXT_UNIT_LIMIT));
    root["cell_text_utf16"].clone()
}

fn at_limit_text() -> String {
    let recipe = &cell_text_utf16_fixture()["at_limit"];
    let pad = recipe["ascii_pad_units"].as_u64().unwrap() as usize;
    let astral = recipe["astral"].as_str().unwrap();
    let body = format!("{}{astral}", "x".repeat(pad));
    assert_eq!(
        body.encode_utf16().count(),
        recipe["total_utf16_units"].as_u64().unwrap() as usize
    );
    body
}

fn over_limit_text() -> String {
    let recipe = &cell_text_utf16_fixture()["over_limit"];
    let pad = recipe["ascii_pad_units"].as_u64().unwrap() as usize;
    let body = "x".repeat(pad);
    assert_eq!(
        body.encode_utf16().count(),
        recipe["total_utf16_units"].as_u64().unwrap() as usize
    );
    body
}

#[test]
fn text_cell_at_limit_loads() {
    let body = at_limit_text();
    let document = format!(
        r#"{{"schema_version":1,"model_version":1,"metadata":{{}},"sheets":[{{"name":"S","cells":{{"A1":{{"address":"A1","value":{body:?},"data_type":"text"}}}}}}]}}"#
    );
    let workbook = hydrate(document.as_bytes()).unwrap();
    assert_eq!(
        workbook.sheets[0].cells.get("A1").unwrap().value,
        Scalar::Text(body)
    );
}

#[test]
fn text_cell_over_limit_is_resource_limit() {
    let body = over_limit_text();
    let document = format!(
        r#"{{"schema_version":1,"model_version":1,"metadata":{{}},"sheets":[{{"name":"S","cells":{{"A1":{{"address":"A1","value":{body:?},"data_type":"text"}}}}}}]}}"#
    );
    let error = hydrate(document.as_bytes()).unwrap_err();
    assert_eq!(error.code, "resource_limit");
    let fixture = cell_text_utf16_fixture();
    for fragment in fixture["message_contains"].as_array().unwrap() {
        assert!(
            error.message.contains(fragment.as_str().unwrap()),
            "{} missing {}",
            error.message,
            fragment
        );
    }
    assert!(error.message.contains("S!A1"), "{}", error.message);
    assert!(
        error
            .message
            .contains(&format!("observed {}", TEXT_UNIT_LIMIT + 1)),
        "{}",
        error.message
    );
}

fn workbook_with_shared_string(scratch: &Scratch, text: &str) -> PathBuf {
    let path = scratch.path("shared-string.xlsx");
    let mut writer = zip::ZipWriter::new(fs::File::create(&path).unwrap());
    let options =
        zip::write::SimpleFileOptions::default().compression_method(zip::CompressionMethod::Stored);
    let escaped = text
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;");
    let parts = [
        (
            "[Content_Types].xml",
            r#"<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/></Types>"#.to_string(),
        ),
        (
            "_rels/.rels",
            r#"<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>"#.to_string(),
        ),
        (
            "xl/workbook.xml",
            r#"<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>"#.to_string(),
        ),
        (
            "xl/_rels/workbook.xml.rels",
            r#"<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/></Relationships>"#.to_string(),
        ),
        (
            "xl/worksheets/sheet1.xml",
            r#"<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData></worksheet>"#.to_string(),
        ),
        (
            "xl/sharedStrings.xml",
            format!(
                r#"<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="1" uniqueCount="1"><si><t>{escaped}</t></si></sst>"#
            ),
        ),
    ];
    for (name, data) in parts {
        writer.start_file(name, options).unwrap();
        writer.write_all(data.as_bytes()).unwrap();
    }
    writer.finish().unwrap();
    path
}

#[test]
fn intake_shared_string_over_limit_is_resource_limit() {
    let scratch = Scratch::new();
    let path = workbook_with_shared_string(&scratch, &over_limit_text());
    let error = import(&path).err().expect("oversize SST must refuse");
    assert_eq!(error.code(), "resource_limit");
    let message = error.to_string();
    let fixture = cell_text_utf16_fixture();
    for fragment in fixture["message_contains"].as_array().unwrap() {
        assert!(
            message.contains(fragment.as_str().unwrap()),
            "{message} missing {fragment}"
        );
    }
    assert!(
        message.contains(&format!("observed {}", TEXT_UNIT_LIMIT + 1)),
        "{message}"
    );
}

#[test]
fn intake_shared_string_at_limit_loads() {
    let scratch = Scratch::new();
    let body = at_limit_text();
    let path = workbook_with_shared_string(&scratch, &body);
    let imported = import(&path).expect("at-limit SST must load");
    let snapshot = imported.snapshot();
    let cell = snapshot.sheets[0].cells.get("A1").expect("A1");
    match &cell.value {
        CellValue::Text(text) => assert_eq!(text, &body),
        other => panic!("expected text cell, got {other:?}"),
    }
}

fn array_value_elements_fixture() -> Value {
    let root: Value = serde_json::from_str(LIMIT_BOUNDARIES).unwrap();
    assert_eq!(
        root["array_value_elements"]["limit"],
        json!(ARRAY_ELEMENT_LIMIT)
    );
    assert_eq!(ARRAY_VALUE_ELEMENTS, ARRAY_ELEMENT_LIMIT);
    root["array_value_elements"].clone()
}

#[test]
fn array_result_over_element_cap_is_resource_limit() {
    let fixture = array_value_elements_fixture();
    let rows = fixture["over_limit"]["rows"].as_u64().unwrap();
    let columns = fixture["over_limit"]["columns"].as_u64().unwrap();
    let observed = fixture["over_limit"]["observed"].as_u64().unwrap();
    let formula = format!("=SEQUENCE({rows},{columns})");
    let error = match evaluate_result(&formula, &Default::default(), "Data") {
        Err(error) => error,
        Ok(FormulaResult::Array(_)) => panic!("oversize SEQUENCE must not materialise"),
        Ok(other) => panic!("expected resource_limit, got {other:?}"),
    };
    assert!(matches!(error, FormulaError::ResourceLimit(_)), "{error:?}");
    let message = error.to_string();
    for fragment in fixture["message_contains"].as_array().unwrap() {
        assert!(
            message.contains(fragment.as_str().unwrap()),
            "{message} missing {fragment}"
        );
    }
    assert!(
        message.contains(&format!("observed {observed}")),
        "{message}"
    );

    // Cell-tied calculation path carries sheet + address on the diagnostic.
    let mut sheet = Sheet::new("Data");
    sheet.cells.insert(
        "A1".to_owned(),
        Cell::formula(format!("=SEQUENCE({rows},{columns})")),
    );
    let model = WorkbookModel {
        schema_version: 1,
        sheets: vec![sheet],
        inputs: BTreeMap::new(),
        outputs: BTreeMap::from([("out".into(), CellAddress::new("Data", "A1"))]),
    };
    let report = calculate(&model, 1);
    let diagnostic = report
        .diagnostics
        .iter()
        .find(|item| {
            item.code == "resource_limit"
                && item.sheet.as_deref() == Some("Data")
                && item.address.as_deref() == Some("A1")
        })
        .unwrap_or_else(|| panic!("missing located diagnostic: {:?}", report.diagnostics));
    for fragment in fixture["message_contains"].as_array().unwrap() {
        assert!(
            diagnostic.message.contains(fragment.as_str().unwrap()),
            "{} missing {}",
            diagnostic.message,
            fragment
        );
    }
    assert!(
        diagnostic.message.contains(&format!("observed {observed}")),
        "{}",
        diagnostic.message
    );
}

fn workbook_populated_cells_fixture() -> Value {
    let root: Value = serde_json::from_str(LIMIT_BOUNDARIES).unwrap();
    assert_eq!(
        root["workbook_populated_cells"]["limit"],
        json!(WORKBOOK_CELL_LIMIT)
    );
    assert_eq!(MAX_WORKBOOK_CELLS, WORKBOOK_CELL_LIMIT);
    root["workbook_populated_cells"].clone()
}

#[test]
fn workbook_populated_cells_at_limit_loads() {
    let fixture = workbook_populated_cells_fixture();
    let observed = fixture["at_limit"]["observed"].as_u64().unwrap() as usize;
    check_workbook_populated_cells(observed).expect("at-limit populated count must load");
}

#[test]
fn workbook_populated_cells_over_limit_is_resource_limit() {
    let fixture = workbook_populated_cells_fixture();
    let observed = fixture["over_limit"]["observed"].as_u64().unwrap() as usize;
    let error = check_workbook_populated_cells(observed).expect_err("over-limit must refuse");
    assert_eq!(error.code, "resource_limit");
    let message = error.message;
    for fragment in fixture["message_contains"].as_array().unwrap() {
        assert!(
            message.contains(fragment.as_str().unwrap()),
            "{message} missing {fragment}"
        );
    }
    assert!(
        message.contains(&format!("observed {observed}")),
        "{message}"
    );
    // Workbook-wide: no sheet!address prefix before the limit name.
    assert!(
        message.starts_with("workbook_populated_cells exceeded:"),
        "{message}"
    );
}

fn array_value_json_bytes_fixture() -> Value {
    let root: Value = serde_json::from_str(LIMIT_BOUNDARIES).unwrap();
    assert_eq!(
        root["array_value_json_bytes"]["limit"],
        json!(ARRAY_JSON_BYTE_LIMIT)
    );
    assert_eq!(ARRAY_VALUE_JSON_BYTES, ARRAY_JSON_BYTE_LIMIT);
    assert_eq!(MAX_INTERCHANGE_BYTES, ARRAY_JSON_BYTE_LIMIT);
    root["array_value_json_bytes"].clone()
}

fn array_json_wire(pad_units: usize, pad_char: &str) -> CalculatedValue {
    let pad = pad_char.repeat(pad_units);
    CalculatedValue::Array {
        rows: vec![vec![CellValue::Text(pad)]],
    }
}

/// Independent compact-JSON UTF-8 length (serde; same wire shape as admit).
fn independent_array_json_bytes(wire: &CalculatedValue) -> usize {
    compact_json_utf8_bytes(wire).expect("wire must serialize")
}

#[test]
fn array_value_json_bytes_at_limit_admits() {
    let fixture = array_value_json_bytes_fixture();
    let pad_char = fixture["at_limit"]["pad_char"].as_str().unwrap();
    let overhead = independent_array_json_bytes(&array_json_wire(0, pad_char));
    assert_eq!(
        overhead,
        fixture["at_limit"]["wrapper_overhead_bytes"]
            .as_u64()
            .unwrap() as usize
    );
    let pad = ARRAY_JSON_BYTE_LIMIT - overhead;
    assert_eq!(
        pad,
        fixture["at_limit"]["pad_units"].as_u64().unwrap() as usize
    );
    let wire = array_json_wire(pad, pad_char);
    let observed = independent_array_json_bytes(&wire);
    assert_eq!(
        observed,
        fixture["at_limit"]["observed"].as_u64().unwrap() as usize
    );
    assert_eq!(observed, ARRAY_JSON_BYTE_LIMIT);
    admit_array_wire(&wire).expect("at-limit array JSON must admit");
    check_array_value_json_bytes(observed).expect("at-limit observed must admit");
}

#[test]
fn array_value_json_bytes_over_limit_is_resource_limit() {
    let fixture = array_value_json_bytes_fixture();
    let pad_char = fixture["over_limit"]["pad_char"].as_str().unwrap();
    let overhead = independent_array_json_bytes(&array_json_wire(0, pad_char));
    let pad = ARRAY_JSON_BYTE_LIMIT - overhead + 1;
    assert_eq!(
        pad,
        fixture["over_limit"]["pad_units"].as_u64().unwrap() as usize
    );
    let wire = array_json_wire(pad, pad_char);
    let observed = independent_array_json_bytes(&wire);
    assert_eq!(
        observed,
        fixture["over_limit"]["observed"].as_u64().unwrap() as usize
    );
    assert_eq!(observed, ARRAY_JSON_BYTE_LIMIT + 1);
    let error = admit_array_wire(&wire).expect_err("over-limit must refuse");
    assert_eq!(error.code, "resource_limit");
    let message = error.message;
    for fragment in fixture["message_contains"].as_array().unwrap() {
        assert!(
            message.contains(fragment.as_str().unwrap()),
            "{message} missing {fragment}"
        );
    }
    assert!(
        message.contains(&format!("observed {observed}")),
        "{message}"
    );
    assert!(message.starts_with("array_value_json_bytes exceeded:"));
}

#[test]
fn array_value_json_bytes_early_exits_without_full_encode() {
    // One shared pad across many rows: construction is cheap; a full compact
    // encode would be hundreds of MiB. Early-exit must keep refusal bounded.
    let pad = "a".repeat(32_767);
    let rows = vec![vec![CellValue::Text(pad)]; 40];
    let wire = CalculatedValue::Array { rows };
    let started = std::time::Instant::now();
    let error = admit_array_wire(&wire).expect_err("oversize multi-row must refuse");
    let elapsed = started.elapsed();
    assert_eq!(error.code, "resource_limit");
    assert!(
        error
            .message
            .contains("array_value_json_bytes exceeded: observed"),
        "{}",
        error.message
    );
    assert!(
        error.message.contains("(limit 1048576)"),
        "{}",
        error.message
    );
    assert!(
        elapsed.as_secs_f64() < 2.0,
        "admit must early-exit; took {elapsed:?}"
    );
}
