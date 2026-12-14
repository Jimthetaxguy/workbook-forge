//! The browser command envelope, tested natively against the Univer spike
//! fixture. Expected values are independent arithmetic (see
//! examples/univer_spike_fixture.rs), never engine output.
use std::collections::BTreeMap;
use workbook_forge::browser_contract::{
    CommandSession, apply_edits_envelope, classify_edit_error, parse_envelope, parse_revision,
    revision_string,
};
use workbook_forge::event_log::{Baseline, replay};
use workbook_forge::xlsx::{ImportedWorkbook, import_xlsx_bytes};

fn fixture() -> ImportedWorkbook {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../fixtures/univer-spike-chain.xlsx"
    );
    let bytes = std::fs::read(path).expect("fixture");
    import_xlsx_bytes(&bytes, BTreeMap::new(), BTreeMap::new()).expect("import")
}

fn number(workbook: &ImportedWorkbook, address: &str) -> f64 {
    let report = serde_json::to_value(workbook.calculate(1)).unwrap();
    report["values"][format!("Sheet1!{address}")]
        .as_f64()
        .unwrap_or_else(|| panic!("{address} not numeric in {}", report["values"]))
}

#[test]
fn fixture_holds_five_prepopulated_dependent_formulas() {
    let workbook = fixture();
    let snapshot = workbook.snapshot();
    let cells = &snapshot.sheets[0].cells;
    for (address, formula) in [
        ("B1", "A1*2"),
        ("C1", "B1+5"),
        ("D1", "C1*3"),
        ("E1", "D1-B1"),
        ("F1", "SUM(A1:E1)"),
    ] {
        let stored = cells[address].formula.as_deref().unwrap();
        assert_eq!(stored.trim_start_matches('='), formula, "{address}");
    }
    for (address, expected) in [
        ("B1", 20.0),
        ("C1", 25.0),
        ("D1", 75.0),
        ("E1", 55.0),
        ("F1", 185.0),
    ] {
        assert_eq!(number(&workbook, address), expected, "{address}");
    }
}

#[test]
fn envelope_applies_with_string_revisions_and_recalculates() {
    let workbook = fixture();
    assert_eq!(revision_string(&workbook), "0");
    let ok = parse_envelope(&apply_edits_envelope(
        &workbook,
        r#"[{"sheet":"Sheet1","address":"A1","value":20}]"#,
        "0",
    ));
    assert_eq!(ok, serde_json::json!({"ok": true, "revision": "1"}));
    // A1=20: B1=40, C1=45, D1=135, E1=95, F1=335.
    assert_eq!(number(&workbook, "F1"), 335.0);
    let ok = parse_envelope(&apply_edits_envelope(
        &workbook,
        r#"[{"sheet":"Sheet1","address":"C1","formula":"=B1+100"}]"#,
        "1",
    ));
    assert_eq!(ok["revision"], "2");
    // C1=140, D1=420, E1=380, F1=20+40+140+420+380=1000.
    assert_eq!(number(&workbook, "F1"), 1000.0);
}

#[test]
fn envelope_reports_structured_conflicts_without_applying() {
    let workbook = fixture();
    let stale = parse_envelope(&apply_edits_envelope(
        &workbook,
        r#"[{"sheet":"Sheet1","address":"A1","value":20}]"#,
        "7",
    ));
    assert_eq!(stale["ok"], false);
    assert_eq!(stale["error"]["code"], "revision_conflict");
    assert_eq!(stale["error"]["expected_revision"], "7");
    assert_eq!(stale["error"]["current_revision"], "0");
    assert_eq!(revision_string(&workbook), "0");
    assert_eq!(number(&workbook, "A1"), 10.0);
}

#[test]
fn envelope_rejects_out_of_grid_cells_and_bad_input_with_codes() {
    let workbook = fixture();
    // Absent cells inside Excel's grid are insertions now; past it (column
    // XFE = 16,385) the edit is refused with a structured code.
    let outside = parse_envelope(&apply_edits_envelope(
        &workbook,
        r#"[{"sheet":"Sheet1","address":"XFE9","value":1}]"#,
        "0",
    ));
    assert_eq!(outside["error"]["code"], "out_of_bounds");
    assert_eq!(outside["error"]["current_revision"], "0");
    let rows = parse_envelope(&apply_edits_envelope(
        &workbook,
        r#"[{"sheet":"Sheet1","address":"A1048577","value":1}]"#,
        "0",
    ));
    assert_eq!(rows["error"]["code"], "out_of_bounds");
    let sheet = parse_envelope(&apply_edits_envelope(
        &workbook,
        r#"[{"sheet":"Nope","address":"A1","value":1}]"#,
        "0",
    ));
    assert_eq!(sheet["error"]["code"], "unknown_sheet");
    let json = parse_envelope(&apply_edits_envelope(&workbook, "not json", "0"));
    assert_eq!(json["error"]["code"], "invalid_request");
    let revision = parse_envelope(&apply_edits_envelope(&workbook, "[]", "-1"));
    assert_eq!(revision["error"]["code"], "invalid_revision");
    assert_eq!(revision_string(&workbook), "0");
}

#[test]
fn revision_strings_and_error_codes_are_stable() {
    assert_eq!(parse_revision("18446744073709551615").unwrap(), u64::MAX);
    assert!(parse_revision("18446744073709551616").is_err());
    assert!(parse_revision("").is_err());
    assert!(parse_revision("1e3").is_err());
    assert_eq!(
        classify_edit_error("parse_error: bad token").code,
        "parse_error"
    );
    assert_eq!(
        classify_edit_error("parse_error: bad token").message,
        "bad token"
    );
    assert_eq!(classify_edit_error("something else").code, "edit_rejected");
}

/// An empty legacy apply cannot move the revision. Recording it as applied
/// would make replay reject the log and would name that command as a cell's
/// writer. A stale expected revision is still a conflict.
#[test]
fn an_empty_legacy_apply_is_refused_and_the_log_replays() {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../fixtures/univer-spike-chain.xlsx"
    );
    let bytes = std::fs::read(path).expect("fixture");
    let workbook = import_xlsx_bytes(&bytes, BTreeMap::new(), BTreeMap::new()).expect("import");
    let session = CommandSession::new();
    session.set_baseline(Baseline::xlsx("univer-spike-chain.xlsx", &bytes));
    session.start_log(None, serde_json::json!({"wasm_sha256": null}), 0);

    let bad_revision = parse_envelope(&session.apply_edits_logged(&workbook, "[]", "-1"));
    assert_eq!(bad_revision["error"]["code"], "invalid_revision");

    let empty = parse_envelope(&session.apply_edits_logged(&workbook, "[]", "0"));
    assert_eq!(empty["ok"], false);
    assert_eq!(empty["error"]["code"], "invalid_request");
    assert_eq!(
        empty["error"]["message"],
        "applyEdits needs at least one edit"
    );
    assert_eq!(revision_string(&workbook), "0");
    assert_eq!(number(&workbook, "A1"), 10.0);

    let applied = parse_envelope(&session.apply_edits_logged(
        &workbook,
        r#"[{"sheet":"Sheet1","address":"A1","value":20}]"#,
        "0",
    ));
    assert_eq!(applied, serde_json::json!({"ok": true, "revision": "1"}));

    let again = parse_envelope(&session.apply_edits_logged(&workbook, "[]", "1"));
    assert_eq!(again["error"]["code"], "invalid_request");
    assert_eq!(
        again["error"]["message"],
        "applyEdits needs at least one edit"
    );
    assert_eq!(revision_string(&workbook), "1");
    assert_eq!(number(&workbook, "A1"), 20.0);

    let stale = parse_envelope(&session.apply_edits_logged(&workbook, "[]", "0"));
    assert_eq!(stale["error"]["code"], "revision_conflict");
    assert_eq!(stale["error"]["expected_revision"], "0");
    assert_eq!(stale["error"]["current_revision"], "1");
    assert_eq!(revision_string(&workbook), "1");

    let writer = session
        .events()
        .iter()
        .find(|event| event["kind"] == "intent" && event["status"] == "applied")
        .expect("the value edit")["id"]
        .as_str()
        .unwrap()
        .to_string();
    let conflict = serde_json::from_str::<serde_json::Value>(&session.apply_and_calculate(
        &workbook,
        &serde_json::json!({
            "v": 1,
            "command_id": "stale-a1",
            "client_id": "client-a",
            "client_seq": "1",
            "actor": {"kind": "human", "id": "alice"},
            "base_revision": "0",
            "mode": "cells",
            "preconditions": [{"sheet": "Sheet1", "address": "A1", "base_version": "0"}],
            "op": {"type": "set_cells", "edits": [{"sheet": "Sheet1", "address": "A1", "value": 7}]}
        })
        .to_string(),
    ))
    .unwrap();
    assert_eq!(conflict["error"]["code"], "revision_conflict");
    assert_eq!(
        conflict["error"]["stale_cells"][0]["overwritten_by"],
        writer
    );
    assert_eq!(number(&workbook, "A1"), 20.0);

    let applied_revisions: Vec<_> = session
        .events()
        .iter()
        .filter(|event| event["kind"] == "intent" && event["status"] == "applied")
        .map(|event| event["revision"].as_str().unwrap().to_string())
        .collect();
    assert_eq!(applied_revisions, vec!["1".to_string()]);

    let ndjson = session.export_log_ndjson(workbook.revision(), None);
    let replayed = replay(&bytes, &ndjson).expect("replay");
    assert_eq!(replayed["ok"], true);
    assert_eq!(replayed["revision"], "1");
}

#[test]
fn describe_model_json_omits_cell_bodies() {
    use workbook_forge::browser_contract::describe_model_json;
    let workbook = fixture();
    let snapshot = workbook.snapshot();
    let described = describe_model_json(&snapshot, workbook.revision());
    assert_eq!(described["revision"], "0");
    assert_eq!(described["sheets"][0]["populated_cells"], 6);
    assert!(described.get("sheets").unwrap()[0].get("cells").is_none());
    assert!(described["limits"]["max_workbook_cells"].as_u64().unwrap() >= 100_000);
}

#[test]
fn snapshot_page_json_pages_without_full_dump() {
    use workbook_forge::browser_contract::snapshot_page_json;
    let workbook = fixture();
    let snapshot = workbook.snapshot();
    let page = snapshot_page_json(&snapshot, workbook.revision(), 0, 2).expect("page");
    assert_eq!(page["paging"]["total_cells"], 6);
    assert_eq!(page["paging"]["truncated"], true);
    assert_eq!(page["paging"]["next_offset"], 2);
    let cells = page["sheets"][0]["cells"].as_object().unwrap();
    assert_eq!(cells.len(), 2);
    let next = snapshot_page_json(&snapshot, workbook.revision(), 2, 100).expect("rest");
    assert_eq!(next["paging"]["truncated"], false);
    assert!(next["paging"]["next_offset"].is_null());
}
