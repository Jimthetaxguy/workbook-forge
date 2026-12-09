//! The Rust XLSX reader against the shared package cases.
//!
//! `fixtures/package-reader-cases.v1.json` holds packages the Python and Rust
//! readers once read differently: unknown cell types, a leading plus sign on
//! an index, column and style metadata, and worksheet names. The Python half,
//! `python/tests/test_package_reader_cases.py`, builds the same packages from
//! the same file.
use serde_json::Value;
use std::collections::BTreeMap;
use std::io::{Cursor, Write};
use workbook_forge::xlsx::import_xlsx_bytes;

fn fixture() -> Value {
    serde_json::from_str(include_str!("../../fixtures/package-reader-cases.v1.json")).unwrap()
}

fn build(fixture: &Value, case: &Value) -> Vec<u8> {
    let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
    for (name, template) in fixture["parts"].as_object().unwrap() {
        let mut text = template.as_str().unwrap().to_string();
        for (field, default) in fixture["defaults"].as_object().unwrap() {
            let value = case.get(field).unwrap_or(default).as_str().unwrap();
            text = text.replace(&format!("{{{field}}}"), value);
        }
        writer
            .start_file(name.as_str(), zip::write::SimpleFileOptions::default())
            .unwrap();
        writer.write_all(text.as_bytes()).unwrap();
    }
    writer.finish().unwrap().into_inner()
}

/// JSON equality, except that numbers compare as binary64: the snapshot
/// writes 1.0 where the fixture writes 1.
fn same(read: &Value, expected: &Value) -> bool {
    match (read.as_f64(), expected.as_f64()) {
        (Some(a), Some(b)) => a == b,
        (None, None) => read == expected,
        _ => false,
    }
}

#[test]
fn rust_reader_matches_every_shared_case() {
    let fixture = fixture();
    let cases = fixture["cases"].as_array().unwrap();
    assert!(!cases.is_empty());
    let mut failures = Vec::new();
    for case in cases {
        let id = case["id"].as_str().unwrap();
        let result = import_xlsx_bytes(&build(&fixture, case), BTreeMap::new(), BTreeMap::new());
        let expected = &case["expected"];
        if let Some(code) = expected.get("refusal").and_then(Value::as_str) {
            match result {
                Ok(_) => failures.push(format!("{id}: read, expected {code}")),
                Err(error) if error.code() != code => {
                    failures.push(format!("{id}: {} ({error}), expected {code}", error.code()))
                }
                Err(_) => {}
            }
            continue;
        }
        let workbook = match result {
            Ok(workbook) => workbook,
            Err(error) => {
                failures.push(format!("{id}: refused with {error}"));
                continue;
            }
        };
        let snapshot = serde_json::to_value(workbook.snapshot()).unwrap();
        for (address, value) in expected["cells"].as_object().unwrap() {
            let read = snapshot["sheets"][0]["cells"]
                .get(address)
                .map(|cell| cell["value"].clone())
                .unwrap_or(Value::Null);
            if !same(&read, value) {
                failures.push(format!("{id}: {address} read {read}, expected {value}"));
            }
        }
    }
    assert!(failures.is_empty(), "{}", failures.join("\n"));
}
