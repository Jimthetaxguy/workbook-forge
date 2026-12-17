//! Spec 12 composition extract / place — closed nine-function catalog.
//! Shares `fixtures/composition-cases.jsonl` with the Python tests.

use serde_json::{Value as Json, json};
use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;
use workbook_forge::compositions::{
    count_nodes_in_composition, extract, formulas_equal_under_n, place,
};
use workbook_forge::convert::to_toolkit;
use workbook_forge::model::{self, content_fingerprint};
use workbook_forge::primitives::{Expression, PrimitiveValue};
use workbook_forge::toolkit::WorkbookModel;
use workbook_forge::{FormulaResult, Value};

fn fixtures() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../fixtures")
}

fn cases() -> Vec<Json> {
    let text = fs::read_to_string(fixtures().join("composition-cases.jsonl")).unwrap();
    text.lines()
        .filter(|line| !line.trim().is_empty())
        .map(|line| serde_json::from_str(line).unwrap())
        .collect()
}

fn document(case: &Json) -> (WorkbookModel, String) {
    if let Some(name) = case.get("workbook").and_then(|v| v.as_str()) {
        let raw = fs::read(fixtures().join(name)).unwrap();
        let workbook = model::hydrate(&raw).unwrap();
        let mut kinds = BTreeMap::new();
        if let Some(obj) = case.get("input_kinds").and_then(|v| v.as_object()) {
            for (k, v) in obj {
                kinds.insert(k.clone(), v.as_str().unwrap().to_string());
            }
        }
        let (document, _) = to_toolkit(&workbook, &kinds).unwrap();
        (document, content_fingerprint(&raw))
    } else {
        let doc = case.get("document").unwrap().clone();
        let model: WorkbookModel = serde_json::from_value(doc.clone()).unwrap();
        let bytes = serde_json::to_vec(&doc).unwrap();
        (model, content_fingerprint(&bytes))
    }
}

fn inputs(case: &Json) -> BTreeMap<String, String> {
    let mut map = BTreeMap::new();
    if let Some(obj) = case.get("inputs").and_then(|v| v.as_object()) {
        for (k, v) in obj {
            map.insert(k.clone(), v.as_str().unwrap().to_string());
        }
    }
    map
}

fn blocker_match(got: &[Json], want: &Json) -> bool {
    let code = want.get("code").and_then(|v| v.as_str());
    let cell = want.get("cell").and_then(|v| v.as_str());
    let detail = want.get("detail").and_then(|v| v.as_str());
    got.iter().any(|b| {
        b.get("code").and_then(|v| v.as_str()) == code
            && (cell.is_none() || b.get("cell").and_then(|v| v.as_str()) == cell)
            && (detail.is_none() || b.get("detail").and_then(|v| v.as_str()) == detail)
    })
}

#[test]
fn composition_fixture_cases() {
    for case in cases() {
        let name = case["name"].as_str().unwrap();
        let (model, fingerprint) = document(&case);
        let result = extract(
            &model,
            case["output"].as_str().unwrap(),
            &inputs(&case),
            case.get("form")
                .and_then(|v| v.as_str())
                .unwrap_or("inline"),
            None,
            Some(&fingerprint),
        );
        let expect = &case["expect"];
        if let Some(blockers) = expect.get("blockers").and_then(|v| v.as_array()) {
            let got = result["blockers"]
                .as_array()
                .unwrap_or_else(|| panic!("{name}: expected blockers, got {result}"));
            for want in blockers {
                assert!(
                    blocker_match(got, want),
                    "{name}: missing {want} in {got:?}"
                );
            }
            continue;
        }
        assert!(result.get("composition").is_some(), "{name}: {result}");
        if case.get("form").and_then(|v| v.as_str()) == Some("set") {
            if expect.get("round_trip").and_then(|v| v.as_bool()) == Some(true) {
                let members = result["composition"]["members"].as_object().unwrap();
                for (member_name, envelope) in members {
                    let mut cell = result["extraction"]["output"]["cell"]
                        .as_str()
                        .unwrap()
                        .to_string();
                    if let Some(items) = result["extraction"]["intermediates"].as_array() {
                        for item in items {
                            if item.get("name").and_then(|v| v.as_str()) == Some(member_name) {
                                cell = item["cell"].as_str().unwrap().to_string();
                            }
                        }
                    }
                    if member_name == "revenue" || member_name == "profit" {
                        cell = result["extraction"]["output"]["cell"]
                            .as_str()
                            .unwrap()
                            .to_string();
                    }
                    let edits =
                        place(envelope, &json!({}), &cell, Some(&result["extraction"])).unwrap();
                    let (sheet, address) = cell.split_once('!').unwrap();
                    let original = model
                        .sheets
                        .iter()
                        .find(|s| s.name == sheet)
                        .unwrap()
                        .cells
                        .get(address)
                        .unwrap()
                        .formula
                        .as_ref()
                        .unwrap();
                    assert!(
                        formulas_equal_under_n(edits[0]["formula"].as_str().unwrap(), original)
                            .unwrap(),
                        "{name}/{member_name}: {} vs {original}",
                        edits[0]["formula"]
                    );
                }
            }
            continue;
        }
        let composition = &result["composition"];
        if let Some(nodes) = expect.get("nodes").and_then(|v| v.as_u64()) {
            assert_eq!(
                count_nodes_in_composition(composition),
                Some(nodes as usize),
                "{name} node count"
            );
        }
        let expression = Expression::from_dict(composition).unwrap();
        if let Some(value) = expect.get("value") {
            let mut eval_inputs = BTreeMap::new();
            for (k, v) in expect["eval"].as_object().unwrap() {
                eval_inputs.insert(
                    k.clone(),
                    PrimitiveValue::Scalar(Value::Number(v.as_f64().unwrap())),
                );
            }
            let result = expression.evaluate(&eval_inputs).unwrap();
            assert_eq!(
                result,
                FormulaResult::Scalar(Value::Number(value.as_f64().unwrap())),
                "{name}"
            );
        }
        if let Some(error) = expect.get("error").and_then(|v| v.as_str()) {
            let eval_inputs = BTreeMap::new();
            let result = expression.evaluate(&eval_inputs).unwrap();
            match result {
                FormulaResult::Scalar(Value::Error(e)) => {
                    assert_eq!(e.excel_code(), Some(error), "{name}")
                }
                other => panic!("{name}: expected error, got {other:?}"),
            }
        }
        if let Some(under_n) = expect.get("place_under_n").and_then(|v| v.as_str()) {
            let edits = place(
                composition,
                &json!({}),
                case["output"].as_str().unwrap(),
                Some(&result["extraction"]),
            )
            .unwrap();
            assert!(
                formulas_equal_under_n(edits[0]["formula"].as_str().unwrap(), under_n).unwrap(),
                "{name}"
            );
        }
        if let Some(place_spec) = expect.get("place") {
            let edits = place(
                composition,
                &place_spec["bindings"],
                place_spec["result"].as_str().unwrap(),
                Some(&result["extraction"]),
            )
            .unwrap();
            let formulas = place_spec["formulas_under_n"].as_array().unwrap();
            assert_eq!(edits.len(), formulas.len(), "{name}");
            for (edit, formula) in edits.iter().zip(formulas) {
                assert!(
                    formulas_equal_under_n(
                        edit["formula"].as_str().unwrap(),
                        formula.as_str().unwrap()
                    )
                    .unwrap(),
                    "{name}: {} vs {}",
                    edit["formula"],
                    formula
                );
            }
        }
    }
}

#[test]
fn extract_uses_an_input_bounded_single_output_closure() {
    let raw = fs::read(fixtures().join("operating-scenario.workbook.json")).unwrap();
    let workbook = model::hydrate(&raw).unwrap();
    let mut kinds = BTreeMap::new();
    kinds.insert("unit_price".into(), "number".into());
    kinds.insert("unit_cost".into(), "number".into());
    kinds.insert("fixed_cost".into(), "number".into());
    let (document, _) = to_toolkit(&workbook, &kinds).unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("q1".into(), "Forecast!B2".into());
    inputs.insert("q2".into(), "Forecast!B3".into());
    inputs.insert("q3".into(), "Forecast!B4".into());
    inputs.insert("unit_price".into(), "Assumptions!B1".into());
    let result = extract(
        &document,
        "Forecast!F2",
        &inputs,
        "inline",
        None,
        Some(&content_fingerprint(&raw)),
    );
    assert!(result.get("composition").is_some(), "{result}");
    assert!(result.get("blockers").is_none());
}

#[test]
fn extract_profit_inline_evaluates_1440_then_3290_with_28_nodes() {
    let raw = fs::read(fixtures().join("operating-scenario.workbook.json")).unwrap();
    let workbook = model::hydrate(&raw).unwrap();
    let mut kinds = BTreeMap::new();
    kinds.insert("unit_price".into(), "number".into());
    kinds.insert("unit_cost".into(), "number".into());
    kinds.insert("fixed_cost".into(), "number".into());
    let (document, _) = to_toolkit(&workbook, &kinds).unwrap();
    let mut inputs = BTreeMap::new();
    for (k, v) in [
        ("q1", "Forecast!B2"),
        ("q2", "Forecast!B3"),
        ("q3", "Forecast!B4"),
        ("unit_price", "Assumptions!B1"),
        ("unit_cost", "Assumptions!B2"),
        ("fixed_cost", "Assumptions!B3"),
    ] {
        inputs.insert(k.into(), v.into());
    }
    let result = extract(&document, "Forecast!F3", &inputs, "inline", None, None);
    let composition = &result["composition"];
    assert_eq!(count_nodes_in_composition(composition), Some(28));
    let expression = Expression::from_dict(composition).unwrap();
    let mut eval = BTreeMap::new();
    for (k, v) in [
        ("q1", 100.0),
        ("q2", 120.0),
        ("q3", 150.0),
        ("unit_price", 20.0),
        ("unit_cost", 8.0),
        ("fixed_cost", 1000.0),
    ] {
        eval.insert(k.into(), PrimitiveValue::Scalar(Value::Number(v)));
    }
    assert_eq!(
        expression.evaluate(&eval).unwrap(),
        FormulaResult::Scalar(Value::Number(1440.0))
    );
    eval.insert(
        "unit_price".into(),
        PrimitiveValue::Scalar(Value::Number(25.0)),
    );
    assert_eq!(
        expression.evaluate(&eval).unwrap(),
        FormulaResult::Scalar(Value::Number(3290.0))
    );
}

#[test]
fn extract_refuses_direct_bool_or_text_literal_under_aggregates() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{"id":"s1","name":"S","cells":{"A1":{"value":null,"formula":"=SUM(TRUE,1)"}},"column_widths":{}}],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let result = extract(&model, "S!A1", &BTreeMap::new(), "inline", None, None);
    let blockers = result["blockers"].as_array().unwrap();
    assert!(
        blockers
            .iter()
            .any(|b| { b.get("detail").and_then(|v| v.as_str()) == Some("profile_difference") })
    );
}

#[test]
fn place_pattern_across_range_shifts_relative_axes_only() {
    let raw = fs::read(fixtures().join("operating-scenario.workbook.json")).unwrap();
    let workbook = model::hydrate(&raw).unwrap();
    let mut kinds = BTreeMap::new();
    kinds.insert("unit_price".into(), "number".into());
    let (document, _) = to_toolkit(&workbook, &kinds).unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("quantity".into(), "Forecast!B2".into());
    inputs.insert("unit_price".into(), "Assumptions!B1".into());
    let result = extract(&document, "Forecast!C2", &inputs, "inline", None, None);
    let edits = place(
        &result["composition"],
        &json!({"quantity":"B2","unit_price":"Assumptions!$B$1"}),
        "Forecast!C2:C4",
        Some(&result["extraction"]),
    )
    .unwrap();
    for (edit, formula) in edits.iter().zip([
        "=B2*Assumptions!$B$1",
        "=B3*Assumptions!$B$1",
        "=B4*Assumptions!$B$1",
    ]) {
        assert!(
            formulas_equal_under_n(edit["formula"].as_str().unwrap(), formula).unwrap(),
            "{} vs {formula}",
            edit["formula"]
        );
    }
}

#[test]
fn extract_refuses_workbook_input_name_collision() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 2.0},
                "A2": {"value": 3.0},
                "B1": {"value": null, "formula": "=A1+A2"}
            },
            "column_widths": {}
        }],
        "inputs": {
            "x": {"sheet": "S", "address": "A1", "kind": "number", "required": true}
        },
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("a".into(), "S!A1".into());
    inputs.insert("x".into(), "S!A2".into());
    let result = extract(&model, "S!B1", &inputs, "inline", None, None);
    let blockers = result["blockers"].as_array().expect("expected blockers");
    assert!(
        blockers.iter().any(|b| {
            b.get("code").and_then(|v| v.as_str()) == Some("invalid_input")
                && b.get("detail")
                    .and_then(|v| v.as_str())
                    .is_some_and(|d| d.contains("collides"))
        }),
        "{result}"
    );
}

#[test]
fn place_set_member_preserves_cross_sheet_intermediate_and_occurrence_anchors() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1.0},
                    "B1": {"value": null, "formula": "=$A$1+1"}
                },
                "column_widths": {}
            },
            {
                "id": "s2",
                "name": "T",
                "cells": {"C1": {"value": null, "formula": "=S!B1+1"}},
                "column_widths": {}
            }
        ],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("a".into(), "S!A1".into());
    let result = extract(&model, "T!C1", &inputs, "set", None, None);
    let members = result["composition"]["members"].as_object().unwrap();
    for (name, envelope) in members {
        let mut cell = result["extraction"]["output"]["cell"]
            .as_str()
            .unwrap()
            .to_string();
        if let Some(items) = result["extraction"]["intermediates"].as_array() {
            for item in items {
                if item.get("name").and_then(|v| v.as_str()) == Some(name) {
                    cell = item["cell"].as_str().unwrap().to_string();
                }
            }
        }
        let edits = place(envelope, &json!({}), &cell, Some(&result["extraction"])).unwrap();
        let formula = edits[0]["formula"].as_str().unwrap();
        if cell == "T!C1" {
            assert!(formula.contains('S') && formula.contains("B1"), "{formula}");
        }
        if cell == "S!B1" {
            assert!(
                formulas_equal_under_n(formula, "=$A$1+1").unwrap(),
                "{formula}"
            );
        }
    }
}

#[test]
fn place_honors_explicit_bindings_before_folding_flattened_ranges() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1.0},
                "A2": {"value": 2.0},
                "B1": {"value": null, "formula": "=A1*1"},
                "B2": {"value": null, "formula": "=A2*1"},
                "C1": {"value": null, "formula": "=SUM(B1:B2)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("a1".into(), "S!A1".into());
    inputs.insert("a2".into(), "S!A2".into());
    let result = extract(&model, "S!C1", &inputs, "set", None, None);
    let mut inter = BTreeMap::new();
    for item in result["extraction"]["intermediates"].as_array().unwrap() {
        inter.insert(
            item["cell"].as_str().unwrap().to_string(),
            item["name"].as_str().unwrap().to_string(),
        );
    }
    let envelope = &result["composition"]["members"]["c1"];
    let mut rebound = serde_json::Map::new();
    rebound.insert(inter["S!B1"].clone(), json!("S!D1"));
    rebound.insert(inter["S!B2"].clone(), json!("S!D2"));
    let edits = place(
        envelope,
        &Json::Object(rebound),
        "S!E1",
        Some(&result["extraction"]),
    )
    .unwrap();
    let formula = edits[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace('$', "");
    assert!(
        formula.contains("D1") && formula.contains("D2"),
        "{formula}"
    );
    assert!(!formula.contains("B1:B2"), "{formula}");
}

#[test]
fn place_refuses_unbound_input_shape_mismatch_3d_and_array_literals() {
    // Spec D3: illegal bindings are invalid_input before any formula text.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 2.0},
                "A2": {"value": 3.0},
                "B1": {"value": null, "formula": "=A1*2"},
                "C1": {"value": null, "formula": "=SUM(A1:A2)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut scalar_inputs = BTreeMap::new();
    scalar_inputs.insert("x".into(), "S!A1".into());
    let scalar = extract(&model, "S!B1", &scalar_inputs, "inline", None, None);
    assert!(scalar.get("composition").is_some(), "{scalar}");
    let mut range_inputs = BTreeMap::new();
    range_inputs.insert("vals".into(), "S!A1:A2".into());
    let ranged = extract(&model, "S!C1", &range_inputs, "inline", None, None);
    assert!(ranged.get("composition").is_some(), "{ranged}");
    assert!(
        ranged["extraction"]["inputs"]["vals"]
            .get("range")
            .is_some()
    );

    let refuse = |composition: &Json, bindings: Json, extraction: Option<&Json>| {
        let err = place(composition, &bindings, "S!Z1", extraction).unwrap_err();
        assert_eq!(err.code, "invalid_input", "{err}");
        err
    };

    let err = refuse(&scalar["composition"], json!({}), None);
    assert!(err.message.contains("unbound"), "{err}");

    for binding in ["A:A", "1:1", "$A:$A", "$1:$1"] {
        let err = refuse(&scalar["composition"], json!({"x": binding}), None);
        assert!(
            err.message.contains("whole-") || err.message.contains("not allowed"),
            "{err}"
        );
    }

    for binding in ["S:T!A1", "[Book.xlsx]S!A1"] {
        refuse(&scalar["composition"], json!({"x": binding}), None);
        refuse(
            &scalar["composition"],
            json!({"x": binding}),
            Some(&scalar["extraction"]),
        );
    }

    refuse(&scalar["composition"], json!({"x": "{1,2}"}), None);

    let err = refuse(&scalar["composition"], json!({"x": "S!A1:A2"}), None);
    assert!(err.message.contains("shape mismatch"), "{err}");
    let err = refuse(
        &scalar["composition"],
        json!({"x": "S!A1:A2"}),
        Some(&scalar["extraction"]),
    );
    assert!(err.message.contains("shape mismatch"), "{err}");
    let err = refuse(
        &ranged["composition"],
        json!({"vals": "S!A1"}),
        Some(&ranged["extraction"]),
    );
    assert!(err.message.contains("shape mismatch"), "{err}");

    let edits = place(
        &scalar["composition"],
        &json!({"x": "S!A1"}),
        "S!Z1",
        Some(&scalar["extraction"]),
    )
    .unwrap();
    assert!(edits[0]["formula"].as_str().unwrap().starts_with('='));
    let edits = place(
        &ranged["composition"],
        &json!({"vals": "S!A1:A2"}),
        "S!Z1",
        Some(&ranged["extraction"]),
    )
    .unwrap();
    let formula = edits[0]["formula"].as_str().unwrap().to_ascii_uppercase();
    assert!(formula.replace('$', "").contains("A1:A2"), "{formula}");
}

#[test]
fn round_trip_into_same_cells_equals_original_under_normalisation() {
    let raw = fs::read(fixtures().join("operating-scenario.workbook.json")).unwrap();
    let workbook = model::hydrate(&raw).unwrap();
    let mut kinds = BTreeMap::new();
    kinds.insert("unit_price".into(), "number".into());
    kinds.insert("unit_cost".into(), "number".into());
    kinds.insert("fixed_cost".into(), "number".into());
    let (document, _) = to_toolkit(&workbook, &kinds).unwrap();
    let mut inputs = BTreeMap::new();
    for (k, v) in [
        ("q1", "Forecast!B2"),
        ("q2", "Forecast!B3"),
        ("q3", "Forecast!B4"),
        ("unit_price", "Assumptions!B1"),
        ("unit_cost", "Assumptions!B2"),
        ("fixed_cost", "Assumptions!B3"),
    ] {
        inputs.insert(k.into(), v.into());
    }
    let result = extract(&document, "Forecast!F2", &inputs, "set", None, None);
    let members = result["composition"]["members"].as_object().unwrap();
    for (member_name, envelope) in members {
        let mut cell = result["extraction"]["output"]["cell"]
            .as_str()
            .unwrap()
            .to_string();
        if let Some(items) = result["extraction"]["intermediates"].as_array() {
            for item in items {
                if item.get("name").and_then(|v| v.as_str()) == Some(member_name) {
                    cell = item["cell"].as_str().unwrap().to_string();
                }
            }
        }
        if member_name == "revenue" {
            cell = result["extraction"]["output"]["cell"]
                .as_str()
                .unwrap()
                .to_string();
        }
        let edits = place(envelope, &json!({}), &cell, Some(&result["extraction"])).unwrap();
        let (sheet, address) = cell.split_once('!').unwrap();
        let original = document
            .sheets
            .iter()
            .find(|s| s.name == sheet)
            .unwrap()
            .cells
            .get(address)
            .unwrap()
            .formula
            .as_ref()
            .unwrap();
        assert!(
            formulas_equal_under_n(edits[0]["formula"].as_str().unwrap(), original).unwrap(),
            "{member_name}: {} vs {original}",
            edits[0]["formula"]
        );
    }
}

#[test]
fn place_preserves_explicit_cross_sheet_destination() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1.0},
                "B1": {"value": null, "formula": "=A1+1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    let result = extract(&model, "S!B1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let edits = place(
        &result["composition"],
        &json!({"x": "T!$C$3"}),
        "S!B1",
        Some(&result["extraction"]),
    )
    .unwrap();
    let formula = edits[0]["formula"].as_str().unwrap().to_ascii_uppercase();
    assert!(
        formula.contains('T') && formula.replace('$', "").contains("C3"),
        "{formula}"
    );
    assert!(formula.contains("$C$3"), "{formula}");
}

#[test]
fn extract_refuses_oversized_range_before_materializing_cells() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {"A1": {"value": null, "formula": "=SUM(A1:A1)"}},
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("vals".into(), "S!A1:XFD1048576".into());
    let result = extract(&model, "S!A1", &inputs, "inline", None, None);
    let blockers = result["blockers"].as_array().unwrap();
    assert!(
        blockers.iter().any(|b| b["code"] == "resource_limit"),
        "{result}"
    );
}

#[test]
fn extract_refuses_scalar_reference_into_range_shaped_input() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1.0},
                "A2": {"value": 2.0},
                "B1": {"value": null, "formula": "=A1+1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("vals".into(), "S!A1:A2".into());
    let result = extract(&model, "S!B1", &inputs, "inline", None, None);
    let blockers = result["blockers"].as_array().expect("{result}");
    assert!(
        blockers.iter().any(|b| {
            b["code"] == "invalid_input"
                && b.get("detail")
                    .and_then(|d| d.as_str())
                    .is_some_and(|d| d.contains("scalar_into_range_input"))
        }),
        "{result}"
    );
}

#[test]
fn place_fold_retains_cross_sheet_range_qualification() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [
            {
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": 1.0},
                    "A2": {"value": 2.0},
                    "B1": {"value": null, "formula": "=A1*1"},
                    "B2": {"value": null, "formula": "=A2*1"}
                },
                "column_widths": {}
            },
            {
                "id": "s2",
                "name": "T",
                "cells": {"C1": {"value": null, "formula": "=SUM(S!$B$1:$B$2)"}},
                "column_widths": {}
            }
        ],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("a1".into(), "S!A1".into());
    inputs.insert("a2".into(), "S!A2".into());
    let result = extract(&model, "T!C1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let envelope = &result["composition"]["members"]["c1"];
    let edits = place(envelope, &json!({}), "T!C1", Some(&result["extraction"])).unwrap();
    let formula = edits[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace('$', "");
    assert!(
        formula.contains('S') && formula.contains("B1") && formula.contains("B2"),
        "{formula}"
    );
    assert!(!formula.contains("SUM(B1:B2)"), "{formula}");
}

#[test]
fn extract_set_reserves_output_name_before_intermediate_names() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1.0},
                "B1": {"value": null, "formula": "=A1+1"},
                "C1": {"value": null, "formula": "=B1+1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {"b1": {"sheet": "S", "address": "C1"}}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    let result = extract(&model, "S!C1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let members = result["composition"]["members"].as_object().unwrap();
    assert!(members.contains_key("b1"), "{result}");
    assert_eq!(members.len(), 2, "{result}");
    assert!(members.keys().any(|name| name != "b1"), "{result}");
}

#[test]
fn place_preserves_anchors_for_scalar_inputs_flattened_from_ranges() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1.0},
                "A2": {"value": 2.0},
                "B1": {"value": null, "formula": "=SUM($A$1:$A$2)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    inputs.insert("y".into(), "S!A2".into());
    let result = extract(&model, "S!B1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let envelope = &result["composition"]["members"]["b1"];
    let edits = place(envelope, &json!({}), "S!B1:B2", Some(&result["extraction"])).unwrap();
    let first = edits[0]["formula"].as_str().unwrap().to_ascii_uppercase();
    let second = edits[1]["formula"].as_str().unwrap().to_ascii_uppercase();
    assert!(first.contains("$A$1") && first.contains("$A$2"), "{first}");
    assert!(
        second.contains("$A$1") && second.contains("$A$2"),
        "{second}"
    );
    assert!(!second.replace('$', "").contains("A3"), "{second}");
}

#[test]
fn place_inline_keeps_all_occurrence_contexts() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1.0},
                "B1": {"value": null, "formula": "=$A$1+1"},
                "C1": {"value": null, "formula": "=B1+A1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("a".into(), "S!A1".into());
    let result = extract(&model, "S!C1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let edits = place(
        &result["composition"],
        &json!({}),
        "S!C1",
        Some(&result["extraction"]),
    )
    .unwrap();
    let formula = edits[0]["formula"].as_str().unwrap().to_ascii_uppercase();
    assert!(formula.contains("$A$1"), "{formula}");
    let edits = place(
        &result["composition"],
        &json!({}),
        "S!C1:C2",
        Some(&result["extraction"]),
    )
    .unwrap();
    assert!(
        edits[0]["formula"]
            .as_str()
            .unwrap()
            .to_ascii_uppercase()
            .contains("$A$1"),
        "{:?}",
        edits[0]
    );
    assert!(
        edits[1]["formula"]
            .as_str()
            .unwrap()
            .to_ascii_uppercase()
            .contains("$A$1"),
        "{:?}",
        edits[1]
    );
}

#[test]
fn extract_refuses_inlined_bool_under_sum_profile_difference() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "B1": {"value": null, "formula": "=TRUE"},
                "C1": {"value": null, "formula": "=SUM(B1)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let result = extract(&model, "S!C1", &BTreeMap::new(), "inline", None, None);
    let blockers = result["blockers"].as_array().expect("{result}");
    assert!(
        blockers
            .iter()
            .any(|b| b.get("detail").and_then(|d| d.as_str()) == Some("profile_difference")),
        "{result}"
    );
    let model2: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "B1": {"value": null, "formula": "=TRUE"},
                "B2": {"value": null, "formula": "=TRUE"},
                "C1": {"value": null, "formula": "=SUM(B1:B2)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let ranged = extract(&model2, "S!C1", &BTreeMap::new(), "inline", None, None);
    let blockers = ranged["blockers"].as_array().expect("{ranged}");
    assert!(
        blockers
            .iter()
            .any(|b| b.get("detail").and_then(|d| d.as_str()) == Some("profile_difference")),
        "{ranged}"
    );
}

#[test]
fn extract_refuses_dependency_cycle_without_stack_overflow() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": null, "formula": "=B1+1"},
                "B1": {"value": null, "formula": "=A1+1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let result = extract(&model, "S!A1", &BTreeMap::new(), "inline", None, None);
    let blockers = result["blockers"].as_array().expect("{result}");
    assert!(
        blockers
            .iter()
            .any(|b| b.get("detail").and_then(|d| d.as_str()) == Some("dependency_cycle")),
        "{result}"
    );
}

#[test]
fn place_replays_occurrence_metadata_on_inlined_tree_reuse() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "B1": {"value": null, "formula": "=$A$1+A1"},
                "C1": {"value": null, "formula": "=B1+B1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    let result = extract(&model, "S!C1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let edits = place(
        &result["composition"],
        &json!({}),
        "S!C1",
        Some(&result["extraction"]),
    )
    .unwrap();
    let formula = edits[0]["formula"].as_str().unwrap();
    assert_eq!(formula.matches("$A$1").count(), 2, "{formula}");
}

#[test]
fn place_matches_flattened_ranges_by_occurrence() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 2},
                "B1": {"value": null, "formula": "=SUM($A$1:$A$2)+SUM(A1:A2)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    inputs.insert("y".into(), "S!A2".into());
    let result = extract(&model, "S!B1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let edits = place(
        &result["composition"],
        &json!({}),
        "S!B1",
        Some(&result["extraction"]),
    )
    .unwrap();
    let formula = edits[0]["formula"].as_str().unwrap().to_ascii_uppercase();
    assert!(formula.contains("SUM($A$1:$A$2)"), "{formula}");
    assert!(formula.contains("SUM(A1:A2)"), "{formula}");
    assert_eq!(formula.matches("SUM($A$1:$A$2)").count(), 1, "{formula}");
}

#[test]
fn place_fold_advances_occurrence_cursors_for_trailing_ref() {
    // Folding SUM($A$1:$A$2) must consume those occurrence anchors so a later
    // +A1 stays relative, not inheriting $A$1 from the flattened range.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 2},
                "B1": {"value": null, "formula": "=SUM($A$1:$A$2)+A1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    inputs.insert("y".into(), "S!A2".into());
    let result = extract(&model, "S!B1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let envelope = &result["composition"]["members"]["b1"];
    let edits = place(envelope, &json!({}), "S!B1", Some(&result["extraction"])).unwrap();
    let formula = edits[0]["formula"].as_str().unwrap().to_ascii_uppercase();
    // Parentheses around the binary are a render detail; the bug was emitting
    // +$A$1 after fold instead of the relative trailing +A1.
    assert!(formula.contains("SUM($A$1:$A$2)"), "{formula}");
    assert!(formula.ends_with("+A1)"), "{formula}");
    assert_eq!(formula.matches("$A$1").count(), 1, "{formula}");
}

#[test]
fn place_fold_consumes_occurrences_in_substitution_order() {
    // A leading A1 before a folded SUM must keep its relative occurrence; the
    // fold must not advance cursors until substitution reaches the fold site.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 2},
                "B1": {"value": null, "formula": "=A1+SUM($A$1:$A$2)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    inputs.insert("y".into(), "S!A2".into());
    let result = extract(&model, "S!B1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let envelope = &result["composition"]["members"]["b1"];
    let edits = place(envelope, &json!({}), "S!B1", Some(&result["extraction"])).unwrap();
    let formula = edits[0]["formula"].as_str().unwrap().to_ascii_uppercase();
    assert!(formula.contains("SUM($A$1:$A$2)"), "{formula}");
    assert!(
        formula.starts_with("=(A1+") || formula.starts_with("=A1+"),
        "{formula}"
    );
    assert!(
        !formula.starts_with("=($A$1+") && !formula.starts_with("=$A$1+"),
        "{formula}"
    );
    assert_eq!(formula.matches("$A$1").count(), 1, "{formula}");
}

#[test]
fn extract_preserves_range_input_when_workbook_names_overlap_cells() {
    // Workbook inputs bound to A1 and A2 must not rename cells out of a chosen
    // multi-cell range parameter (KeyError / missing target on the second cell).
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 2},
                "B1": {"value": null, "formula": "=SUM(A1:A2)"}
            },
            "column_widths": {}
        }],
        "inputs": {
            "one": {"sheet": "S", "address": "A1", "kind": "number"},
            "two": {"sheet": "S", "address": "A2", "kind": "number"}
        },
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("values".into(), "S!A1:A2".into());
    let result = extract(&model, "S!B1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    assert!(result.get("blockers").is_none(), "{result}");
    assert!(
        result["extraction"]["inputs"].get("values").is_some(),
        "{result}"
    );
    assert_eq!(
        result["composition"]["expression"]["arguments"][0]["name"],
        "values"
    );
}

#[test]
fn extract_matches_range_input_with_case_insensitive_sheet() {
    // Sheet name casing in a rectangular input must not miss the range key
    // (caller "s!A1:A2" vs workbook sheet "S"). Rust already resolve_sheet's.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 2},
                "B1": {"value": null, "formula": "=SUM(A1:A2)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut mismatched = BTreeMap::new();
    mismatched.insert("vals".into(), "s!A1:A2".into());
    let result = extract(&model, "S!B1", &mismatched, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    assert!(result.get("blockers").is_none(), "{result}");
    assert_eq!(
        result["composition"]["expression"]["arguments"][0]["name"],
        "vals"
    );
    assert_eq!(result["extraction"]["inputs"]["vals"]["range"], "S!A1:A2");
    let mut matched = BTreeMap::new();
    matched.insert("vals".into(), "S!A1:A2".into());
    let ok = extract(&model, "S!B1", &matched, "inline", None, None);
    assert_eq!(ok["extraction"]["inputs"]["vals"]["range"], "S!A1:A2");
}

#[test]
fn extract_refuses_boolean_comparison_in_direct_sum_arg() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": null, "formula": "=SUM(1>0)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let result = extract(&model, "S!A1", &BTreeMap::new(), "inline", None, None);
    let blockers = result["blockers"].as_array().expect("{result}");
    assert!(
        blockers
            .iter()
            .any(|b| b.get("detail").and_then(|d| d.as_str()) == Some("profile_difference")),
        "{result}"
    );
}

#[test]
fn place_refuses_authored_profile_difference() {
    let comp = json!({
        "schema_version": 1,
        "expression": {
            "kind": "binary",
            "operator": "<",
            "left": {"kind": "literal", "value": "2"},
            "right": {"kind": "literal", "value": 3.0}
        }
    });
    let err = place(&comp, &json!({}), "S!Z1", None).unwrap_err();
    assert_eq!(err.code, "unsupported_operation", "{err:?}");
    assert!(err.message.contains("profile_difference"), "{err:?}");
    let sum_true = json!({
        "schema_version": 1,
        "expression": {
            "kind": "call",
            "function": "SUM",
            "arguments": [{"kind": "literal", "value": true}]
        }
    });
    let err = place(&sum_true, &json!({}), "S!Z1", None).unwrap_err();
    assert!(err.message.contains("profile_difference"), "{err:?}");
}

#[test]
fn place_refuses_blank_literal() {
    // Independent: Excel empty cell is blank; formula ="" is text "".
    let blank = json!({
        "schema_version": 1,
        "expression": {"kind": "literal", "value": null}
    });
    let evaluated = Expression::from_dict(&blank)
        .unwrap()
        .evaluate(&BTreeMap::new())
        .unwrap();
    assert_eq!(
        evaluated,
        FormulaResult::Scalar(Value::Blank),
        "evaluate keeps Blank"
    );
    let err = place(&blank, &json!({}), "S!Z1", None).unwrap_err();
    assert_eq!(err.code, "unsupported_operation", "{err:?}");
    assert!(err.message.contains("blank_literal"), "{err:?}");
    let nested = json!({
        "schema_version": 1,
        "expression": {
            "kind": "call",
            "function": "IF",
            "arguments": [
                {"kind": "literal", "value": 1.0},
                {"kind": "literal", "value": null},
                {"kind": "literal", "value": 0.0}
            ]
        }
    });
    let err = place(&nested, &json!({}), "S!Z1", None).unwrap_err();
    assert!(err.message.contains("blank_literal"), "{err:?}");
}

#[test]
fn extract_accepts_quoted_worksheet_output() {
    // Independent arithmetic: 2*3 = 6.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "Sales Data",
            "cells": {
                "A1": {"value": 2},
                "B1": {"value": null, "formula": "=A1*3"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "'Sales Data'!A1".into());
    let result = extract(&model, "'Sales Data'!B1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let mut eval_inputs = BTreeMap::new();
    eval_inputs.insert("x".into(), PrimitiveValue::Scalar(Value::Number(2.0)));
    let value = Expression::from_dict(result.get("composition").unwrap())
        .unwrap()
        .evaluate(&eval_inputs)
        .unwrap();
    assert_eq!(value, FormulaResult::Scalar(Value::Number(6.0)));

    // Independent arithmetic: 4+1 = 5; sheet name contains '!'.
    let bang: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "Odd!Name",
            "cells": {
                "A1": {"value": 4},
                "B1": {"value": null, "formula": "=A1+1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut bang_inputs = BTreeMap::new();
    bang_inputs.insert("x".into(), "'Odd!Name'!A1".into());
    let bang_result = extract(&bang, "'Odd!Name'!B1", &bang_inputs, "inline", None, None);
    assert!(bang_result.get("composition").is_some(), "{bang_result}");
    let mut bang_eval = BTreeMap::new();
    bang_eval.insert("x".into(), PrimitiveValue::Scalar(Value::Number(4.0)));
    let bang_value = Expression::from_dict(bang_result.get("composition").unwrap())
        .unwrap()
        .evaluate(&bang_eval)
        .unwrap();
    assert_eq!(bang_value, FormulaResult::Scalar(Value::Number(5.0)));
}

#[test]
fn extract_refuses_array_producing_intermediate_on_scalar_inline() {
    // Independent: worksheet refuses C1 with unsupported_array_reference
    // (spill projection unsupported). Composition must not silently succeed.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 2},
                "B1": {"value": null, "formula": "=A1:A2*2"},
                "C1": {"value": null, "formula": "=SUM(B1)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("vals".into(), "S!A1:A2".into());
    let result = extract(&model, "S!C1", &inputs, "inline", None, None);
    let blockers = result["blockers"].as_array().expect("{result}");
    assert!(
        blockers.iter().any(|b| {
            b.get("detail").and_then(|d| d.as_str()) == Some("array_producing_intermediate")
        }),
        "{result}"
    );
}

#[test]
fn extract_allows_scalar_sum_of_range_then_arithmetic() {
    // Independent arithmetic: SUM(1,2)+1 = 4. SUM(range) is scalar.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 2},
                "B1": {"value": null, "formula": "=SUM(A1:A2)"},
                "C1": {"value": null, "formula": "=B1+1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("vals".into(), "S!A1:A2".into());
    let result = extract(&model, "S!C1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let mut eval_inputs = BTreeMap::new();
    eval_inputs.insert(
        "vals".into(),
        PrimitiveValue::Range(vec![vec![Value::Number(1.0)], vec![Value::Number(2.0)]]),
    );
    let value = Expression::from_dict(result.get("composition").unwrap())
        .unwrap()
        .evaluate(&eval_inputs)
        .unwrap();
    assert_eq!(value, FormulaResult::Scalar(Value::Number(4.0)));
}

#[test]
fn place_restores_flattened_range_inside_multi_arg_sum() {
    // Independent: A1=1, A2=3 → B1=SUM(A1:A$2,1)=5; copy to B2 → SUM(A2:A$2,1)=4.
    // Loose cells SUM(A2,A$2,1) would wrongly yield 7.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 3},
                "B1": {"value": null, "formula": "=SUM(A1:A$2,1)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    inputs.insert("y".into(), "S!A2".into());
    let result = extract(&model, "S!B1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let member = result["composition"]["members"]["b1"].clone();
    let edits = place(&member, &json!({}), "S!B1:B2", Some(&result["extraction"])).unwrap();
    assert_eq!(edits.len(), 2, "{edits:?}");
    let first = edits[0]["formula"].as_str().unwrap().to_ascii_uppercase();
    let second = edits[1]["formula"].as_str().unwrap().to_ascii_uppercase();
    assert!(first.replace(' ', "").contains("A1:A$2"), "{first}");
    assert!(second.replace(' ', "").contains("A2:A$2"), "{second}");
    assert_eq!(
        second.matches(',').count(),
        1,
        "expected one range + literal, got {second}"
    );
}

#[test]
fn extract_flattens_range_on_sheet_name_containing_bang() {
    // Independent arithmetic: SUM(3,4)=7. Sheet name contains '!'.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "A!B",
            "cells": {
                "A1": {"value": 3},
                "A2": {"value": 4},
                "B1": {"value": null, "formula": "=SUM(A1:A2)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "'A!B'!A1".into());
    inputs.insert("y".into(), "'A!B'!A2".into());
    let result = extract(&model, "'A!B'!B1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let mut eval_inputs = BTreeMap::new();
    eval_inputs.insert("x".into(), PrimitiveValue::Scalar(Value::Number(3.0)));
    eval_inputs.insert("y".into(), PrimitiveValue::Scalar(Value::Number(4.0)));
    let value = Expression::from_dict(result.get("composition").unwrap())
        .unwrap()
        .evaluate(&eval_inputs)
        .unwrap();
    assert_eq!(value, FormulaResult::Scalar(Value::Number(7.0)));
}

#[test]
fn extract_refuses_blank_input_passthrough_profile_difference() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": null},
                "B1": {"value": null, "formula": "=A1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    let result = extract(&model, "S!B1", &inputs, "inline", None, None);
    let blockers = result["blockers"].as_array().expect("{result}");
    assert!(
        blockers
            .iter()
            .any(|b| b.get("detail").and_then(|d| d.as_str()) == Some("profile_difference")),
        "{result}"
    );
    let model2: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": null},
                "B1": {"value": null, "formula": "=IF(1,A1,0)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let if_result = extract(&model2, "S!B1", &inputs, "inline", None, None);
    let blockers = if_result["blockers"].as_array().expect("{if_result}");
    assert!(
        blockers
            .iter()
            .any(|b| b.get("detail").and_then(|d| d.as_str()) == Some("profile_difference")),
        "{if_result}"
    );
}

#[test]
fn extract_refuses_doubling_chain_before_occurrence_explosion() {
    let mut cells = serde_json::Map::new();
    cells.insert("A1".into(), json!({"value": 1}));
    for i in 2..=14 {
        let prev = format!("A{}", i - 1);
        cells.insert(
            format!("A{i}"),
            json!({"value": null, "formula": format!("={prev}+{prev}")}),
        );
    }
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": cells,
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    let result = extract(&model, "S!A14", &inputs, "inline", None, None);
    let blockers = result["blockers"].as_array().expect("{result}");
    assert!(
        blockers
            .iter()
            .any(|b| b.get("code").and_then(|c| c.as_str()) == Some("resource_limit")),
        "{result}"
    );
}

#[test]
fn extract_allows_linear_chain_within_node_budget() {
    // A1 input through A33=A32+1 is ~65 nodes. First-lower must not
    // re-charge already-budgeted descendants (false nodes=1088).
    let mut cells = serde_json::Map::new();
    cells.insert("A1".into(), json!({"value": 1}));
    for i in 2..=33 {
        let prev = format!("A{}", i - 1);
        cells.insert(
            format!("A{i}"),
            json!({"value": null, "formula": format!("={prev}+1")}),
        );
    }
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": cells,
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    let result = extract(&model, "S!A33", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    assert!(result.get("blockers").is_none(), "{result}");
}

#[test]
fn extract_refuses_computed_bool_under_count_and_average() {
    for formula in ["=COUNT(1=1,3)", "=AVERAGE(1=1,3)"] {
        let model: WorkbookModel = serde_json::from_value(json!({
            "schema_version": 1,
            "sheets": [{
                "id": "s1",
                "name": "S",
                "cells": {
                    "A1": {"value": null, "formula": formula}
                },
                "column_widths": {}
            }],
            "inputs": {},
            "outputs": {}
        }))
        .unwrap();
        let result = extract(&model, "S!A1", &BTreeMap::new(), "inline", None, None);
        let blockers = result["blockers"]
            .as_array()
            .unwrap_or_else(|| panic!("{result}"));
        assert!(
            blockers
                .iter()
                .any(|b| b.get("detail").and_then(|d| d.as_str()) == Some("profile_difference")),
            "{formula} => {result}"
        );
    }
}

#[test]
fn extract_set_iferror_resolves_numeric_intermediate() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": null, "formula": "=1+2"},
                "B1": {"value": null, "formula": "=IFERROR(A1,42)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let result = extract(&model, "S!B1", &BTreeMap::new(), "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    assert_eq!(
        result["composition"]["form"].as_str(),
        Some("set"),
        "{result}"
    );
}

#[test]
fn place_restores_flattened_range_only_for_recording_aggregate() {
    // Independent: COUNT(A1,A2) stays scalar args; AVERAGE($A$1:$A$2) restores
    // the absolute range. Crossing the AVERAGE flatten onto COUNT would emit
    // COUNT($A$1:$A$2)+AVERAGE($A$1,$A$2) and change copy results.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 2},
                "B1": {"value": null, "formula": "=COUNT(A1,A2)+AVERAGE($A$1:$A$2)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    inputs.insert("y".into(), "S!A2".into());
    let result = extract(&model, "S!B1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let edits = place(
        result.get("composition").unwrap(),
        &json!({}),
        "S!B1",
        Some(&result["extraction"]),
    )
    .unwrap();
    let formula = edits[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    assert!(formula.contains("COUNT(A1,A2)"), "{formula}");
    assert!(formula.contains("AVERAGE($A$1:$A$2)"), "{formula}");
    assert!(!formula.contains("COUNT($A$1:$A$2)"), "{formula}");
    assert!(!formula.contains("AVERAGE($A$1,$A$2)"), "{formula}");
}

#[test]
fn extract_set_form_long_chain_does_not_blow_warm_stack() {
    // A1=A2+1 … A199=A200+1 with A200 chosen: each formula is shallow; recursive
    // set-form cache warm must not exhaust the call stack mid-chain.
    let mut cells = serde_json::Map::new();
    for i in 1..200 {
        cells.insert(
            format!("A{i}"),
            json!({"value": null, "formula": format!("=A{}+1", i + 1)}),
        );
    }
    cells.insert("A200".into(), json!({"value": 1}));
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": cells,
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A200".into());
    let result = extract(&model, "S!A1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    assert!(result.get("blockers").is_none(), "{result}");
    let members = result["composition"]["members"].as_object().unwrap();
    assert_eq!(members.len(), 199, "{result}");
}

#[test]
fn place_preserves_anchors_after_nested_set_form_cache_warm() {
    // Nested set-form cache warm must not leak partial occurrences: with
    // A1=B1+1, B1=$D$1+C1+D1, C1=D1*2, E1=A1 and D1 chosen, placing member
    // B1 must keep $D$1 before the relative D1 (not D1…$D$1).
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": null, "formula": "=B1+1"},
                "B1": {"value": null, "formula": "=$D$1+C1+D1"},
                "C1": {"value": null, "formula": "=D1*2"},
                "D1": {"value": 5},
                "E1": {"value": null, "formula": "=A1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("d".into(), "S!D1".into());
    let result = extract(&model, "S!E1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let occs = result["extraction"]["inputs"]["d"]["occurrences"]
        .as_array()
        .expect("d occurrences");
    let b1_d: Vec<_> = occs
        .iter()
        .filter(|o| o.get("at").and_then(|a| a.as_str()) == Some("S!B1"))
        .collect();
    assert_eq!(b1_d.len(), 2, "{b1_d:?}");
    assert_eq!(
        b1_d[0]["anchors"]["row_absolute"].as_bool(),
        Some(true),
        "{b1_d:?}"
    );
    assert_eq!(
        b1_d[0]["anchors"]["column_absolute"].as_bool(),
        Some(true),
        "{b1_d:?}"
    );
    assert_eq!(
        b1_d[1]["anchors"]["row_absolute"].as_bool(),
        Some(false),
        "{b1_d:?}"
    );
    assert_eq!(
        b1_d[1]["anchors"]["column_absolute"].as_bool(),
        Some(false),
        "{b1_d:?}"
    );
    let envelope = &result["composition"]["members"]["b1"];
    let edits = place(envelope, &json!({}), "S!B1", Some(&result["extraction"])).unwrap();
    let formula = edits[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    let abs = formula.find("$D$1").expect(&formula);
    let rel = formula.rfind("D1").expect(&formula);
    assert!(abs < rel, "{formula}");
    assert_eq!(formula.matches("$D$1").count(), 1, "{formula}");
}

#[test]
fn place_replays_flattened_range_on_inlined_tree_reuse() {
    // Independent: A1=1, A2=3 → each SUM(A2:A$2)=3; C2 = 3+3 = 6.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 3},
                "B1": {"value": null, "formula": "=SUM(A1:A$2)"},
                "C1": {"value": null, "formula": "=B1+B1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("x".into(), "S!A1".into());
    inputs.insert("y".into(), "S!A2".into());
    let result = extract(&model, "S!C1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let flattened = result["extraction"]["range_flattened"]
        .as_array()
        .expect("range_flattened");
    assert_eq!(flattened.len(), 2, "{result}");
    let edits = place(
        result.get("composition").unwrap(),
        &json!({}),
        "S!C1:C2",
        Some(&result["extraction"]),
    )
    .unwrap();
    assert_eq!(edits.len(), 2, "{edits:?}");
    let second = edits[1]["formula"].as_str().unwrap().to_ascii_uppercase();
    let compact = second.replace(' ', "");
    assert_eq!(compact.matches("A2:A$2").count(), 2, "{second}");
    assert_eq!(compact.matches(',').count(), 0, "{second}");
}

#[test]
fn place_prefers_caller_anchors_on_same_orient_range_input() {
    // Same-orient: caller binding $ must survive orientation remap.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 2},
                "B1": {"value": null, "formula": "=SUM(A1:A2)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("vals".into(), "S!A1:A2".into());
    let result = extract(&model, "S!B1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let edits = place(
        result.get("composition").unwrap(),
        &json!({"vals": "S!A$1:A$2"}),
        "S!B1",
        Some(&result["extraction"]),
    )
    .unwrap();
    let formula = edits[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    assert!(formula.contains("A$1:A$2"), "{formula}");
}

#[test]
fn place_preserves_set_form_intermediate_occurrence_anchors() {
    // Set-form member refs another formula cell: $B$1 vs B1 must survive place.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "B1": {"value": null, "formula": "=A1+1"},
                "C1": {"value": null, "formula": "=$B$1+B1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("a".into(), "S!A1".into());
    let result = extract(&model, "S!C1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let ext = &result["extraction"];
    let b1 = ext["intermediates"]
        .as_array()
        .unwrap()
        .iter()
        .find(|i| i["cell"].as_str() == Some("S!B1"))
        .unwrap();
    assert_eq!(
        b1["occurrences"].as_array().map(|a| a.len()).unwrap_or(0),
        2,
        "{b1}"
    );
    let mut envelope = None;
    for (name, member) in result["composition"]["members"].as_object().unwrap() {
        let mut cell = ext["output"]["cell"].as_str().unwrap().to_string();
        if let Some(items) = ext["intermediates"].as_array() {
            for item in items {
                if item.get("name").and_then(|v| v.as_str()) == Some(name) {
                    cell = item["cell"].as_str().unwrap().to_string();
                }
            }
        }
        if cell == "S!C1" {
            envelope = Some(member);
            break;
        }
    }
    let envelope = envelope.expect("C1 member");
    let edits = place(envelope, &json!({}), "S!C1:C2", Some(ext)).unwrap();
    assert_eq!(edits.len(), 2, "{edits:?}");
    let first = edits[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    let second = edits[1]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    assert_eq!(first, "=($B$1+B1)", "{first}");
    assert_eq!(second, "=($B$1+B2)", "{second}");
}

#[test]
fn place_records_flattened_set_form_intermediate_occurrences() {
    // Flattened SUM(B1:B2) must record intermediate occs so fold_consume does
    // not steal anchors from later explicit $B$1+B1 refs.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 2},
                "B1": {"value": null, "formula": "=A1+1"},
                "B2": {"value": null, "formula": "=A2+1"},
                "D1": {"value": null, "formula": "=SUM(B1:B2)+$B$1+B1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("a1".into(), "S!A1".into());
    inputs.insert("a2".into(), "S!A2".into());
    let result = extract(&model, "S!D1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let ext = &result["extraction"];
    let b1 = ext["intermediates"]
        .as_array()
        .unwrap()
        .iter()
        .find(|i| i["cell"].as_str() == Some("S!B1"))
        .unwrap();
    assert_eq!(
        b1["occurrences"].as_array().map(|a| a.len()).unwrap_or(0),
        3,
        "{b1}"
    );
    let mut envelope = None;
    for (name, member) in result["composition"]["members"].as_object().unwrap() {
        let mut cell = ext["output"]["cell"].as_str().unwrap().to_string();
        if let Some(items) = ext["intermediates"].as_array() {
            for item in items {
                if item.get("name").and_then(|v| v.as_str()) == Some(name) {
                    cell = item["cell"].as_str().unwrap().to_string();
                }
            }
        }
        if cell == "S!D1" {
            envelope = Some(member);
            break;
        }
    }
    let envelope = envelope.expect("D1 member");
    let edits = place(envelope, &json!({}), "S!D1:D2", Some(ext)).unwrap();
    assert_eq!(edits.len(), 2, "{edits:?}");
    let first = edits[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    let second = edits[1]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    assert!(first.contains("$B$1") && first.ends_with("+B1)"), "{first}");
    assert!(
        second.contains("$B$1") && second.ends_with("+B2)"),
        "{second}"
    );
}

#[test]
fn place_scopes_set_form_occurrences_to_source_member_on_relocate() {
    // Relocating member b1 must keep $A$1; must not borrow C1's relative A1 occ.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "B1": {"value": null, "formula": "=$A$1+1"},
                "C1": {"value": null, "formula": "=A1+B1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("a".into(), "S!A1".into());
    let result = extract(&model, "S!C1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let ext = &result["extraction"];
    let mut envelope = None;
    for (name, member) in result["composition"]["members"].as_object().unwrap() {
        let mut cell = ext["output"]["cell"].as_str().unwrap().to_string();
        if let Some(items) = ext["intermediates"].as_array() {
            for item in items {
                if item.get("name").and_then(|v| v.as_str()) == Some(name) {
                    cell = item["cell"].as_str().unwrap().to_string();
                }
            }
        }
        if cell == "S!B1" {
            envelope = Some(member);
            break;
        }
    }
    let envelope = envelope.expect("B1 member");
    let edits = place(envelope, &json!({}), "S!D1:D2", Some(ext)).unwrap();
    assert_eq!(edits.len(), 2, "{edits:?}");
    let first = edits[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    let second = edits[1]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    assert!(first.starts_with("=($A$1+1"), "{first}");
    assert!(second.starts_with("=($A$1+1"), "{second}");
    assert!(
        !first.contains("=(A1+") && !second.contains("=(A2+"),
        "{first} {second}"
    );
    let mut legacy = ext.clone();
    for item in legacy["intermediates"].as_array_mut().unwrap() {
        item.as_object_mut().unwrap().remove("member_expression");
    }
    assert_eq!(
        place(envelope, &json!({}), "S!D1:D2", Some(&legacy)).unwrap(),
        edits
    );
}

#[test]
fn place_and_count_nodes_preflight_deep_source_cell_without_clone() {
    // Codex P2: comp_from_dict must not deep-clone before Expression::from_dict.
    let mut node = json!({"kind": "literal", "value": -1});
    for _ in 0..64 {
        node = json!({"kind": "call", "function": "ABS", "arguments": [node]});
    }
    let composition = json!({
        "schema_version": 1,
        "expression": node,
        "source_cell": "S!B1"
    });
    assert_eq!(count_nodes_in_composition(&composition), None);
    let err = place(&composition, &json!({}), "S!D1", None).unwrap_err();
    assert_eq!(err.code, "resource_limit", "{err:?}");
}

#[test]
fn set_member_with_source_cell_loads_as_expression() {
    // Codex P2: source_cell must not break Expression::from_dict on set members.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "B1": {"value": null, "formula": "=A1+1"},
                "C1": {"value": null, "formula": "=B1"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("a".into(), "S!A1".into());
    let result = extract(&model, "S!C1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let member = &result["composition"]["members"]["b1"];
    assert_eq!(
        member.get("source_cell").and_then(|v| v.as_str()),
        Some("S!B1"),
        "{member}"
    );
    let expression = Expression::from_dict(member).unwrap();
    let mut eval = BTreeMap::new();
    eval.insert("a".into(), PrimitiveValue::Scalar(Value::Number(1.0)));
    assert_eq!(
        expression.evaluate(&eval).unwrap(),
        FormulaResult::Scalar(Value::Number(2.0))
    );
    let mut with_extra = member.clone();
    with_extra
        .as_object_mut()
        .unwrap()
        .insert("extra".into(), json!(true));
    assert_eq!(
        Expression::from_dict(&with_extra).unwrap_err().code,
        "invalid_expression"
    );
}

#[test]
fn place_disambiguates_same_shape_set_members_by_source_cell() {
    // B1=$A$1+1 and B2=A1+2: place b2 must keep relative A1, not borrow $A$1.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "B1": {"value": null, "formula": "=$A$1+1"},
                "B2": {"value": null, "formula": "=A1+2"},
                "C1": {"value": null, "formula": "=B1+B2"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("a".into(), "S!A1".into());
    let result = extract(&model, "S!C1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let ext = &result["extraction"];
    let envelope = &result["composition"]["members"]["b2"];
    assert_eq!(
        envelope.get("source_cell").and_then(|v| v.as_str()),
        Some("S!B2"),
        "{envelope}"
    );
    let edits = place(envelope, &json!({}), "S!D1:D2", Some(ext)).unwrap();
    assert_eq!(edits.len(), 2, "{edits:?}");
    let first = edits[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    let second = edits[1]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    assert!(first.starts_with("=(A1+2"), "{first}");
    assert!(second.starts_with("=(A2+2"), "{second}");
    // Identical lowered trees still resolve via source_cell.
    let same: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "B1": {"value": null, "formula": "=$A$1+1"},
                "B2": {"value": null, "formula": "=A1+1"},
                "C1": {"value": null, "formula": "=B1+B2"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let result2 = extract(&same, "S!C1", &inputs, "set", None, None);
    let ext2 = &result2["extraction"];
    let b2 = &result2["composition"]["members"]["b2"];
    let edits2 = place(b2, &json!({}), "S!D1:D2", Some(ext2)).unwrap();
    let first2 = edits2[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    let second2 = edits2[1]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    assert!(first2.starts_with("=(A1+1"), "{first2}");
    assert!(second2.starts_with("=(A2+1"), "{second2}");
}

#[test]
fn place_scopes_flattened_range_restore_to_source_set_member() {
    // Placing b2 must restore B2's relative SUM, not B1's absolute $A$1:$A$2.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 1},
                "A2": {"value": 2},
                "B1": {"value": null, "formula": "=SUM($A$1:$A$2)"},
                "B2": {"value": null, "formula": "=SUM(A1:A2)+A1"},
                "C1": {"value": null, "formula": "=B1+B2"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("a1".into(), "S!A1".into());
    inputs.insert("a2".into(), "S!A2".into());
    let result = extract(&model, "S!C1", &inputs, "set", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let ext = &result["extraction"];
    let envelope = &result["composition"]["members"]["b2"];
    assert_eq!(
        envelope.get("source_cell").and_then(|v| v.as_str()),
        Some("S!B2"),
        "{envelope}"
    );
    let edits = place(envelope, &json!({}), "S!D1:D2", Some(ext)).unwrap();
    assert_eq!(edits.len(), 2, "{edits:?}");
    let first = edits[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    let second = edits[1]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    assert!(
        first.contains("SUM(A1:A2)") && first.contains("+A1"),
        "{first}"
    );
    assert!(
        !first.contains("$A$1:$A$2") && !second.contains("$A$1:$A$2"),
        "{first} {second}"
    );
    assert!(
        second.contains("SUM(A2:A3)") && second.ends_with("+A2)"),
        "{second}"
    );
}

#[test]
fn place_preserves_reversed_range_input_endpoints() {
    // Independent: A1=2, A2=3, A3=7. B1=SUM(A$2:A1)=5; copy → SUM(A$2:A2)=3.
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s1",
            "name": "S",
            "cells": {
                "A1": {"value": 2},
                "A2": {"value": 3},
                "A3": {"value": 7},
                "B1": {"value": null, "formula": "=SUM(A$2:A1)"}
            },
            "column_widths": {}
        }],
        "inputs": {},
        "outputs": {}
    }))
    .unwrap();
    let mut inputs = BTreeMap::new();
    inputs.insert("vals".into(), "S!A1:A2".into());
    let result = extract(&model, "S!B1", &inputs, "inline", None, None);
    assert!(result.get("composition").is_some(), "{result}");
    let edits = place(
        result.get("composition").unwrap(),
        &json!({}),
        "S!B1:B2",
        Some(&result["extraction"]),
    )
    .unwrap();
    assert_eq!(edits.len(), 2, "{edits:?}");
    let first = edits[0]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    let second = edits[1]["formula"]
        .as_str()
        .unwrap()
        .to_ascii_uppercase()
        .replace(' ', "");
    assert!(first.contains("A$2:A1"), "{first}");
    assert!(second.contains("A$2:A2"), "{second}");
}

#[test]
fn set_member_relocation_keeps_source_anchors_and_consumes_folded_cells() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1,
        "sheets": [{
            "id": "s", "name": "S", "column_widths": {},
            "cells": {
                "A1": {"value": 2},
                "A2": {"value": 3},
                "B1": {"value": null, "formula": "=$A$1+1"},
                "B2": {"value": null, "formula": "=A2+1"},
                "C1": {"value": null, "formula": "=A1+SUM(B1:B2)+$B$1+B1"}
            }
        }],
        "inputs": {}, "outputs": {}
    }))
    .unwrap();
    let inputs = BTreeMap::from([("a".into(), "S!A1".into()), ("b".into(), "S!A2".into())]);
    let result = extract(&model, "S!C1", &inputs, "set", None, None);
    let ext = &result["extraction"];
    let members = &result["composition"]["members"];
    let edits = place(&members["b1"], &json!({}), "S!D1:D2", Some(ext)).unwrap();
    assert!(
        edits
            .iter()
            .all(|e| e["formula"].as_str().unwrap().contains("$A$1"))
    );
    let edits = place(&members["c1"], &json!({}), "S!D1:D2", Some(ext)).unwrap();
    assert_eq!(edits[0]["formula"], "=(((A1+SUM(B1:B2))+$B$1)+B1)");
    assert_eq!(edits[1]["formula"], "=(((A2+SUM(B2:B3))+$B$1)+B2)");
}

#[test]
fn numeric_sheet_collision_and_duplicate_cells_before_flattened_range() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1, "inputs": {}, "outputs": {},
        "sheets": [{"id": "s", "name": "2025", "column_widths": {}, "cells": {
            "A1": {"value": 1}, "A2": {"value": 2},
            "B1": {"value": null, "formula": "=SUM(A1,A2,$A$1:$A$2)"}
        }}]
    }))
    .unwrap();
    let inputs = BTreeMap::from([
        ("b1".into(), "'2025'!A1".into()),
        ("a2".into(), "'2025'!A2".into()),
    ]);
    let result = extract(&model, "'2025'!B1", &inputs, "set", None, None);
    let member = &result["composition"]["members"]["_2025_b1"];
    let edits = place(
        member,
        &json!({}),
        "'2025'!B1:B2",
        Some(&result["extraction"]),
    )
    .unwrap();
    assert_eq!(edits[1]["formula"], "=SUM(A2,A3,$A$1:$A$2)");
}

#[test]
fn set_refuses_cycle_before_iferror_blank_check() {
    let model: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1, "inputs": {}, "outputs": {},
        "sheets": [{"id": "s", "name": "S", "column_widths": {}, "cells": {
            "A1": {"value": null, "formula": "=B1"},
            "B1": {"value": null, "formula": "=A1"},
            "C1": {"value": null, "formula": "=IFERROR(B1,0)"}
        }}]
    }))
    .unwrap();
    let result = extract(&model, "S!C1", &BTreeMap::new(), "set", None, None);
    assert_eq!(result["blockers"][0]["detail"], "dependency_cycle");
}

#[test]
fn inline_refuses_to_lose_formula_blank_to_zero() {
    let inputs = BTreeMap::from([("a".into(), "S!A1".into())]);
    for host in ["COUNT", "AVERAGE"] {
        for arg in ["B1", "B1:B2"] {
            let model: WorkbookModel = serde_json::from_value(json!({
                "schema_version": 1, "inputs": {}, "outputs": {},
                "sheets": [{"id": "s", "name": "S", "column_widths": {}, "cells": {
                    "A1": {"value": null},
                    "B1": {"value": null, "formula": "=A1"},
                    "B2": {"value": null, "formula": "=1+2"},
                    "C1": {"value": null, "formula": format!("={host}({arg},3)")}
                }}]
            }))
            .unwrap();
            let result = extract(&model, "S!C1", &inputs, "inline", None, None);
            assert_eq!(
                result["blockers"][0]["detail"], "profile_difference",
                "{result}"
            );
        }
    }
}

#[test]
fn inline_allows_blank_under_sum_and_direct_count() {
    // Independent/Excel: A1 blank, B1=A1 stores 0 on the grid; COUNT(B1,3)=2 and
    // AVERAGE(B1,3)=1.5. Inlining to COUNT(x,3)/AVERAGE(x,3) with x=None yields
    // 1 and 3 — refused above. Direct COUNT(A1,3) and SUM(B1,3) still extract:
    // SUM(None)=0 matches sheet formula blank→0 under SUM.
    let inputs = BTreeMap::from([("x".into(), "S!A1".into())]);
    let direct: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1, "inputs": {}, "outputs": {},
        "sheets": [{"id": "s", "name": "S", "column_widths": {}, "cells": {
            "A1": {"value": null},
            "C1": {"value": null, "formula": "=COUNT(A1,3)"}
        }}]
    }))
    .unwrap();
    let ok = extract(&direct, "S!C1", &inputs, "inline", None, None);
    assert!(ok.get("composition").is_some(), "{ok}");
    let sum_ok: WorkbookModel = serde_json::from_value(json!({
        "schema_version": 1, "inputs": {}, "outputs": {},
        "sheets": [{"id": "s", "name": "S", "column_widths": {}, "cells": {
            "A1": {"value": null},
            "B1": {"value": null, "formula": "=A1"},
            "C1": {"value": null, "formula": "=SUM(B1,3)"}
        }}]
    }))
    .unwrap();
    let sum_result = extract(&sum_ok, "S!C1", &inputs, "inline", None, None);
    assert!(sum_result.get("composition").is_some(), "{sum_result}");
}
