//! Composition extract / place / render (spec 12, closed nine-function catalog).
//!
//! Scalar arithmetic `+ - * /`, unary `-`, and the nine primitive functions
//! `SUM`, `AVERAGE`, `MIN`, `MAX`, `COUNT`, `IF`, `IFERROR`, `ROUND`, `ABS`.
//! Chosen cells become named inputs. Outside the closure is refused with a
//! complete blocker list.

use crate::primitives::{Expression as PrimitiveExpression, PrimitiveError, PrimitiveValue};
use crate::toolkit::{
    self, CellReference, Expression as FormulaExpression, Graph, ToolkitError, WorkbookModel, key,
    render_expr,
};
use crate::volatile::VOLATILE_FUNCTIONS;
use crate::{Expr, FormulaError, Value, decode_ref, encode_ref};
use serde_json::{Map, Value as Json, json};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

const ALLOWED_FUNCTIONS: &[&str] = &[
    "SUM", "AVERAGE", "MIN", "MAX", "COUNT", "IF", "IFERROR", "ROUND", "ABS",
];
const ARITHMETIC: &[&str] = &["+", "-", "*", "/"];
const COMPARISONS: &[&str] = &["=", "<>", "<", "<=", ">", ">="];
const AGGREGATES: &[&str] = &["SUM", "AVERAGE", "MIN", "MAX", "COUNT"];
const PROFILE_LITERAL_HOSTS: &[&str] = &["SUM", "AVERAGE", "COUNT"];
// Worksheet formula cells store blank results as 0.0. Inlining a bare chosen
// input under COUNT/AVERAGE therefore drops a counted zero (COUNT/AVERAGE skip
// blank). SUM(None) already matches SUM(0), so it stays allowed.
const BLANK_ZERO_INLINE_HOSTS: &[&str] = &["AVERAGE", "COUNT"];
const MAX_COMPOSITION_NODES: usize = 1024;

fn arity_bounds(name: &str) -> Option<(usize, usize)> {
    match name {
        "SUM" | "AVERAGE" | "MIN" | "MAX" | "COUNT" => Some((1, 255)),
        "IF" => Some((2, 3)),
        "IFERROR" | "ROUND" => Some((2, 2)),
        "ABS" => Some((1, 1)),
        _ => None,
    }
}

fn blocker(code: &str, cell: Option<&str>, detail: Option<&str>) -> Json {
    let mut map = Map::new();
    map.insert("code".into(), json!(code));
    if let Some(cell) = cell {
        map.insert("cell".into(), json!(cell));
    }
    if let Some(detail) = detail {
        map.insert("detail".into(), json!(detail));
    }
    Json::Object(map)
}

fn unique_blockers(blockers: Vec<Json>) -> Vec<Json> {
    let mut seen = BTreeSet::new();
    let mut out = Vec::new();
    for item in blockers {
        let key = (
            item.get("code")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            item.get("cell")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            item.get("detail")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
        );
        if seen.insert(key) {
            out.push(item);
        }
    }
    out
}

fn fingerprint_document(model: &WorkbookModel) -> String {
    let payload = serde_json::to_vec(model).unwrap_or_default();
    sha256_hex(&payload)
}

fn sha256_hex(bytes: &[u8]) -> String {
    // Minimal SHA-256 so the crate stays dependency-light (matches Python
    // hashlib for the extraction record fingerprint field).
    fn rotr(x: u32, n: u32) -> u32 {
        x.rotate_right(n)
    }
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
        0x5be0cd19,
    ];
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4,
        0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe,
        0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f,
        0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
        0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
        0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
        0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116,
        0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let bit_len = (bytes.len() as u64) * 8;
    let mut msg = bytes.to_vec();
    msg.push(0x80);
    while (msg.len() % 64) != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bit_len.to_be_bytes());
    for chunk in msg.as_chunks::<64>().0 {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes([
                chunk[i * 4],
                chunk[i * 4 + 1],
                chunk[i * 4 + 2],
                chunk[i * 4 + 3],
            ]);
        }
        for i in 16..64 {
            let s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
            let s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let mut a = h[0];
        let mut b = h[1];
        let mut c = h[2];
        let mut d = h[3];
        let mut e = h[4];
        let mut f = h[5];
        let mut g = h[6];
        let mut hh = h[7];
        for i in 0..64 {
            let s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
            let ch = (e & f) ^ ((!e) & g);
            let t1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        h[0] = h[0].wrapping_add(a);
        h[1] = h[1].wrapping_add(b);
        h[2] = h[2].wrapping_add(c);
        h[3] = h[3].wrapping_add(d);
        h[4] = h[4].wrapping_add(e);
        h[5] = h[5].wrapping_add(f);
        h[6] = h[6].wrapping_add(g);
        h[7] = h[7].wrapping_add(hh);
    }
    let mut out = String::from("sha256:");
    for word in h {
        out.push_str(&format!("{word:08x}"));
    }
    out
}

fn resolve_sheet<'a>(model: &'a WorkbookModel, sheet: &str) -> Result<&'a str, ToolkitError> {
    model
        .sheets
        .iter()
        .find(|s| s.name.eq_ignore_ascii_case(sheet))
        .map(|s| s.name.as_str())
        .ok_or_else(|| ToolkitError::new("invalid_reference", format!("unknown worksheet {sheet}")))
}

fn resolve_key(model: &WorkbookModel, sheet: &str, address: &str) -> Result<String, ToolkitError> {
    let actual = resolve_sheet(model, sheet)?;
    let bare = address.replace('$', "");
    let (c, r) = decode_ref(&bare).map_err(|_| {
        ToolkitError::new(
            "invalid_reference",
            format!("invalid A1 reference: {address}"),
        )
    })?;
    Ok(key(actual, &encode_ref(c, r)))
}

fn resolve_output(model: &WorkbookModel, output: &str) -> Result<String, ToolkitError> {
    if let Some(binding) = model.outputs.get(output) {
        return resolve_key(model, &binding.sheet, &binding.address);
    }
    // Same quoted-sheet / last-`!` split as bindings and place results.
    let (sheet, address) = match split_sheet_address(output)? {
        (Some(sheet), address) => (sheet, address),
        (None, _) => {
            return Err(ToolkitError::new(
                "invalid_input",
                format!("unknown output {output}"),
            ));
        }
    };
    resolve_key(model, &sheet, &address)
}

fn parse_target(text: &str) -> Result<(String, String, Option<String>), ToolkitError> {
    let text = text.trim();
    let Some((sheet_part, rest)) = text.rsplit_once('!') else {
        return Err(ToolkitError::new(
            "invalid_input",
            "input target must be Sheet!A1 or Sheet!A1:B9",
        ));
    };
    let sheet = if sheet_part.starts_with('\'') && sheet_part.ends_with('\'') {
        sheet_part[1..sheet_part.len() - 1].replace("''", "'")
    } else {
        sheet_part.to_string()
    };
    if let Some((start, end)) = rest.split_once(':') {
        CellReference::parse(Some(sheet.clone()), &start.replace('$', ""))?;
        CellReference::parse(Some(sheet.clone()), &end.replace('$', ""))?;
        Ok((
            sheet,
            start.replace('$', "").to_uppercase(),
            Some(end.replace('$', "").to_uppercase()),
        ))
    } else {
        CellReference::parse(Some(sheet.clone()), &rest.replace('$', ""))?;
        Ok((sheet, rest.replace('$', "").to_uppercase(), None))
    }
}

fn rect_size(start: &str, end: &str) -> Result<usize, ToolkitError> {
    let (c1, r1) = decode_ref(start).map_err(|_| ToolkitError::new("invalid_reference", start))?;
    let (c2, r2) = decode_ref(end).map_err(|_| ToolkitError::new("invalid_reference", end))?;
    let rows = r1.abs_diff(r2) + 1;
    let cols = c1.abs_diff(c2) + 1;
    Ok(rows.saturating_mul(cols))
}

fn rect_cells(sheet: &str, start: &str, end: &str) -> Result<Vec<String>, ToolkitError> {
    let (c1, r1) = decode_ref(start).map_err(|_| ToolkitError::new("invalid_reference", start))?;
    let (c2, r2) = decode_ref(end).map_err(|_| ToolkitError::new("invalid_reference", end))?;
    let (r_lo, r_hi) = if r1 <= r2 { (r1, r2) } else { (r2, r1) };
    let (c_lo, c_hi) = if c1 <= c2 { (c1, c2) } else { (c2, c1) };
    let mut cells = Vec::new();
    for row in r_lo..=r_hi {
        for col in c_lo..=c_hi {
            cells.push(key(sheet, &encode_ref(col, row)));
        }
    }
    Ok(cells)
}

fn input_name_ok(name: &str) -> bool {
    let bytes = name.as_bytes();
    if bytes.is_empty() || bytes.len() > 64 {
        return false;
    }
    let first = bytes[0];
    if !(first.is_ascii_alphabetic() || first == b'_') {
        return false;
    }
    bytes[1..]
        .iter()
        .all(|b| b.is_ascii_alphanumeric() || *b == b'_')
}

struct InputMaps {
    cell_to_name: HashMap<String, String>,
    range_to_name: HashMap<String, (String, String, String)>,
    name_targets: BTreeMap<String, String>,
    range_input_names: BTreeSet<String>,
}

fn build_input_maps(
    model: &WorkbookModel,
    inputs: &BTreeMap<String, String>,
) -> Result<InputMaps, ToolkitError> {
    let mut cell_to_name = HashMap::new();
    let mut range_to_name = HashMap::new();
    let mut name_targets = BTreeMap::new();
    let mut range_input_names = BTreeSet::new();
    for (name, target) in inputs {
        if !input_name_ok(name) {
            return Err(ToolkitError::new(
                "invalid_input",
                format!("invalid input name {name}"),
            ));
        }
        if name_targets.len() >= 256 {
            return Err(ToolkitError::new(
                "resource_limit",
                "at most 256 named inputs",
            ));
        }
        let (sheet, start, end) = parse_target(target)?;
        if let Some(end) = end {
            let actual = resolve_sheet(model, &sheet)?.to_string();
            let count = rect_size(&start, &end)?;
            if count > 255 {
                return Err(ToolkitError::new(
                    "resource_limit",
                    format!("input range has {count} cells"),
                ));
            }
            let cells = rect_cells(&actual, &start, &end)?;
            let range_key = format!("{actual}!{start}:{end}");
            range_to_name.insert(range_key.clone(), (name.clone(), start, end));
            range_input_names.insert(name.clone());
            for cell in &cells {
                if cell_to_name.contains_key(cell) {
                    return Err(ToolkitError::new(
                        "invalid_input",
                        format!("multiple inputs bind {cell}"),
                    ));
                }
                cell_to_name.insert(cell.clone(), name.clone());
            }
            name_targets.insert(name.clone(), range_key);
        } else {
            let cell = resolve_key(model, &sheet, &start)?;
            if cell_to_name.contains_key(&cell) {
                return Err(ToolkitError::new(
                    "invalid_input",
                    format!("multiple inputs bind {cell}"),
                ));
            }
            cell_to_name.insert(cell.clone(), name.clone());
            name_targets.insert(name.clone(), cell);
        }
    }
    // Prefer workbook binding names.
    for (binding_name, binding) in &model.inputs {
        if !input_name_ok(binding_name) {
            continue;
        }
        let cell = resolve_key(model, &binding.sheet, &binding.address)?;
        if let Some(old) = cell_to_name.get(&cell).cloned()
            && old != *binding_name
        {
            // A multi-cell range input must stay one parameter — renaming
            // individual cells to workbook names drops the range target.
            if range_input_names.contains(&old) {
                continue;
            }
            // Refuse silently merging two caller params onto one workbook name.
            if cell_to_name
                .iter()
                .any(|(other, name)| *name == *binding_name && other != &cell)
            {
                return Err(ToolkitError::new(
                    "invalid_input",
                    format!("input name {binding_name:?} collides with workbook binding"),
                ));
            }
            if let Some(existing_target) = name_targets.get(binding_name)
                && name_targets.get(&old) != Some(existing_target)
            {
                return Err(ToolkitError::new(
                    "invalid_input",
                    format!("input name {binding_name:?} collides with workbook binding"),
                ));
            }
            cell_to_name.insert(cell, binding_name.clone());
            if let Some(target) = name_targets.remove(&old) {
                name_targets.insert(binding_name.clone(), target);
            }
            for (n, _, _) in range_to_name.values_mut() {
                if *n == old {
                    *n = binding_name.clone();
                }
            }
        }
    }
    Ok(InputMaps {
        cell_to_name,
        range_to_name,
        name_targets,
        range_input_names,
    })
}

fn input_bounded_closure(
    graph: &Graph,
    model: &WorkbookModel,
    output: &str,
    stop: &HashMap<String, String>,
) -> (Vec<String>, Vec<Json>) {
    let mut blockers = Vec::new();
    let mut selected = BTreeSet::new();
    let mut active = HashSet::new();
    let mut ordered = Vec::new();
    let mut pending = vec![(output.to_string(), false)];
    while let Some((current, leaving)) = pending.pop() {
        if leaving {
            active.remove(&current);
            ordered.push(current);
            continue;
        }
        if active.contains(&current) {
            return (
                Vec::new(),
                vec![blocker(
                    "invalid_input",
                    Some(&current),
                    Some("dependency_cycle"),
                )],
            );
        }
        if selected.contains(&current) || stop.contains_key(&current) {
            continue;
        }
        selected.insert(current.clone());
        if let Some(error) = graph.errors.get(&current) {
            blockers.push(blocker(&error.code, Some(&current), Some(&error.message)));
            continue;
        }
        let has_formula = model
            .get_cell(&current)
            .and_then(|c| c.formula.as_ref())
            .is_some();
        if !has_formula {
            blockers.push(blocker(
                "invalid_input",
                Some(&current),
                Some("unbound_reference"),
            ));
            continue;
        }
        active.insert(current.clone());
        pending.push((current.clone(), true));
        for dep in graph.expanded_deps(&current) {
            if !stop.contains_key(&dep) {
                pending.push((dep, false));
            }
        }
    }
    (ordered, blockers)
}

fn intermediate_name(cell_key: &str, used: &BTreeSet<String>) -> String {
    let address = cell_key
        .rsplit_once('!')
        .map(|(_, a)| a)
        .unwrap_or(cell_key);
    let base = address.to_ascii_lowercase();
    if input_name_ok(&base) && !used.contains(&base) {
        return base;
    }
    let sheet = cell_key.rsplit_once('!').map(|(s, _)| s).unwrap_or("s");
    let sheet_part: String = sheet
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() { c } else { '_' })
        .collect::<String>()
        .to_ascii_lowercase();
    let prefix = if sheet_part
        .as_bytes()
        .first()
        .is_some_and(u8::is_ascii_digit)
    {
        "_"
    } else {
        ""
    };
    let stem = format!("{prefix}{sheet_part}");
    let candidate = format!("{}_{base}", &stem[..stem.len().min(48)]);
    if input_name_ok(&candidate) && !used.contains(&candidate) {
        return candidate;
    }
    let mut index = 2;
    loop {
        let suffix = format!("_{index}");
        let name = format!(
            "{}{suffix}",
            &candidate[..candidate.len().min(64 - suffix.len())]
        );
        if input_name_ok(&name) && !used.contains(&name) {
            return name;
        }
        index += 1;
    }
}

fn binding_copy(model: &WorkbookModel, cell: &str) -> Option<Json> {
    for binding in model.inputs.values() {
        let Ok(key) = resolve_key(model, &binding.sheet, &binding.address) else {
            continue;
        };
        if key == cell {
            let mut map = Map::new();
            map.insert("kind".into(), json!(binding.kind));
            map.insert("required".into(), json!(binding.required));
            if let Some(min) = binding.min {
                map.insert("min".into(), json!(min));
            }
            if let Some(max) = binding.max {
                map.insert("max".into(), json!(max));
            }
            if let Some(choices) = &binding.choices {
                map.insert(
                    "choices".into(),
                    serde_json::to_value(choices).unwrap_or(json!([])),
                );
            }
            return Some(Json::Object(map));
        }
    }
    None
}

fn input_kind(model: &WorkbookModel, cell: &str) -> Option<String> {
    binding_copy(model, cell)
        .and_then(|b| b.get("kind").and_then(|v| v.as_str()).map(str::to_string))
}

#[derive(Clone)]
enum CompNode {
    Input(String),
    Literal(PrimitiveValue),
    Call(String, Vec<CompNode>),
    Binary(String, Box<CompNode>, Box<CompNode>),
    Omitted,
}

impl CompNode {
    fn to_primitive(&self) -> Result<PrimitiveExpression, PrimitiveError> {
        match self {
            CompNode::Input(name) => PrimitiveExpression::input(name.clone()),
            CompNode::Literal(value) => PrimitiveExpression::literal(value.clone()),
            CompNode::Omitted => Ok(PrimitiveExpression::omitted()),
            CompNode::Call(name, args) => {
                let args = args
                    .iter()
                    .map(CompNode::to_primitive)
                    .collect::<Result<Vec<_>, _>>()?;
                PrimitiveExpression::call(name, args)
            }
            CompNode::Binary(op, left, right) => {
                PrimitiveExpression::binary(op, left.to_primitive()?, right.to_primitive()?)
            }
        }
    }

    fn count_nodes(&self) -> usize {
        match self {
            CompNode::Call(_, args) => 1 + args.iter().map(CompNode::count_nodes).sum::<usize>(),
            CompNode::Binary(_, a, b) => 1 + a.count_nodes() + b.count_nodes(),
            _ => 1,
        }
    }
}

fn is_numeric_provable(node: &CompNode, kinds: &HashMap<String, Option<String>>) -> bool {
    match node {
        CompNode::Literal(PrimitiveValue::Scalar(Value::Number(_))) => true,
        CompNode::Binary(op, _, _) if ARITHMETIC.contains(&op.as_str()) => true,
        CompNode::Call(name, _)
            if matches!(
                name.as_str(),
                "ROUND" | "ABS" | "SUM" | "AVERAGE" | "MIN" | "MAX" | "COUNT"
            ) =>
        {
            true
        }
        CompNode::Input(name) => kinds.get(name).and_then(|k| k.as_deref()) == Some("number"),
        _ => false,
    }
}

/// True when a tree can evaluate to blank under the composition profile.
/// Worksheet `IFERROR` replaces blank with `""`; primitives keep blank.
fn may_yield_blank(
    node: &CompNode,
    input_kinds: &HashMap<String, Option<String>>,
    intermediate_names: &HashMap<String, String>,
    cache: &HashMap<String, CompNode>,
) -> bool {
    match node {
        CompNode::Literal(PrimitiveValue::Scalar(Value::Blank)) | CompNode::Omitted => true,
        CompNode::Input(name) => {
            if input_kinds.contains_key(name) {
                return true;
            }
            for (key, iname) in intermediate_names {
                if iname == name
                    && let Some(tree) = cache.get(key)
                {
                    return may_yield_blank(tree, input_kinds, intermediate_names, cache);
                }
            }
            true
        }
        CompNode::Call(name, args) if name == "IF" => args
            .iter()
            .skip(1)
            .any(|a| may_yield_blank(a, input_kinds, intermediate_names, cache)),
        CompNode::Call(name, args) if name == "IFERROR" => args
            .iter()
            .any(|a| may_yield_blank(a, input_kinds, intermediate_names, cache)),
        CompNode::Binary(op, _, _) if ARITHMETIC.contains(&op.as_str()) => false,
        CompNode::Call(name, _)
            if matches!(
                name.as_str(),
                "ROUND" | "ABS" | "SUM" | "AVERAGE" | "MIN" | "MAX" | "COUNT"
            ) =>
        {
            false
        }
        CompNode::Literal(_) => false,
        CompNode::Binary(op, _, _) if COMPARISONS.contains(&op.as_str()) => false,
        _ => false,
    }
}

fn tree_has_range_input(node: &CompNode, range_names: &BTreeSet<String>) -> bool {
    match node {
        CompNode::Input(name) => range_names.contains(name),
        CompNode::Call(_, args) => args.iter().any(|a| tree_has_range_input(a, range_names)),
        CompNode::Binary(_, a, b) => {
            tree_has_range_input(a, range_names) || tree_has_range_input(b, range_names)
        }
        _ => false,
    }
}

/// True when the tree's value is array-shaped (not a scalar aggregate).
///
/// `SUM(vals)` is scalar even though `vals` is a range input; `vals*2` is
/// array-shaped and must not be inlined through a scalar cell reference.
fn tree_produces_array(node: &CompNode, range_names: &BTreeSet<String>) -> bool {
    match node {
        CompNode::Input(name) => range_names.contains(name),
        CompNode::Call(name, _) if AGGREGATES.contains(&name.as_str()) => {
            // Aggregates reduce range/array args to a scalar.
            false
        }
        CompNode::Call(_, args) => args.iter().any(|a| tree_produces_array(a, range_names)),
        CompNode::Binary(_, a, b) => {
            tree_produces_array(a, range_names) || tree_produces_array(b, range_names)
        }
        _ => false,
    }
}

fn tree_has_bool_or_text_literal(node: &CompNode) -> bool {
    match node {
        CompNode::Literal(PrimitiveValue::Scalar(Value::Bool(_))) => true,
        CompNode::Literal(PrimitiveValue::Scalar(Value::Text(_))) => true,
        CompNode::Call(_, args) => args.iter().any(tree_has_bool_or_text_literal),
        CompNode::Binary(_, a, b) => {
            tree_has_bool_or_text_literal(a) || tree_has_bool_or_text_literal(b)
        }
        _ => false,
    }
}

fn direct_aggregate_arg_profile_mismatch(node: &CompNode) -> bool {
    matches!(node, CompNode::Binary(op, _, _) if COMPARISONS.contains(&op.as_str()))
}

fn has_blank_result_passthrough(
    node: &CompNode,
    input_names: &HashMap<String, Option<String>>,
) -> bool {
    match node {
        CompNode::Input(name) => input_names.contains_key(name),
        CompNode::Call(name, args) if name == "IF" => args
            .iter()
            .skip(1)
            .any(|child| has_blank_result_passthrough(child, input_names)),
        _ => false,
    }
}

fn assert_placeable_profiles(
    node: &CompNode,
    kinds: &HashMap<String, Option<String>>,
) -> Result<(), ToolkitError> {
    fn walk(
        node: &CompNode,
        under: Option<&str>,
        kinds: &HashMap<String, Option<String>>,
    ) -> Result<(), ToolkitError> {
        match node {
            CompNode::Call(name, args) => {
                let host = if PROFILE_LITERAL_HOSTS.contains(&name.as_str()) {
                    Some(name.as_str())
                } else {
                    under
                };
                if PROFILE_LITERAL_HOSTS.contains(&name.as_str()) {
                    for arg in args {
                        if direct_aggregate_arg_profile_mismatch(arg)
                            || tree_has_bool_or_text_literal(arg)
                        {
                            return Err(ToolkitError::new(
                                "unsupported_operation",
                                "profile_difference",
                            ));
                        }
                    }
                }
                for arg in args {
                    walk(arg, host, kinds)?;
                }
                Ok(())
            }
            CompNode::Binary(op, left, right) => {
                if COMPARISONS.contains(&op.as_str())
                    && !(is_numeric_provable(left, kinds) && is_numeric_provable(right, kinds))
                {
                    return Err(ToolkitError::new(
                        "unsupported_operation",
                        "profile_difference",
                    ));
                }
                walk(left, under, kinds)?;
                walk(right, under, kinds)
            }
            // Blank evaluates as Blank; worksheet has no blank literal (only
            // `=""` empty text). Refuse rather than change the type.
            CompNode::Literal(PrimitiveValue::Scalar(Value::Blank)) => {
                Err(ToolkitError::new("unsupported_operation", "blank_literal"))
            }
            CompNode::Literal(PrimitiveValue::Scalar(Value::Bool(_)))
            | CompNode::Literal(PrimitiveValue::Scalar(Value::Text(_)))
                if under.is_some_and(|h| PROFILE_LITERAL_HOSTS.contains(&h)) =>
            {
                Err(ToolkitError::new(
                    "unsupported_operation",
                    "profile_difference",
                ))
            }
            _ => Ok(()),
        }
    }
    walk(node, None, kinds)
}

fn input_kinds_from_extraction(extraction: Option<&Json>) -> HashMap<String, Option<String>> {
    let mut kinds = HashMap::new();
    let Some(inputs) = extraction
        .and_then(|e| e.get("inputs"))
        .and_then(|v| v.as_object())
    else {
        return kinds;
    };
    for (name, meta) in inputs {
        if let Some(kind) = meta
            .get("binding")
            .and_then(|b| b.get("kind"))
            .and_then(|k| k.as_str())
        {
            kinds.insert(name.clone(), Some(kind.to_string()));
        }
    }
    kinds
}

fn range_cell_anchors(
    address: &str,
    start: &str,
    end: &str,
    start_row_abs: bool,
    start_col_abs: bool,
    end_row_abs: bool,
    end_col_abs: bool,
) -> (bool, bool) {
    let Ok((c, r)) = decode_ref(address) else {
        return (false, false);
    };
    let Ok((c1, r1)) = decode_ref(start) else {
        return (false, false);
    };
    let Ok((c2, r2)) = decode_ref(end) else {
        return (false, false);
    };
    let row_abs = if r == r1 { start_row_abs } else { end_row_abs };
    let col_abs = if c == c1 { start_col_abs } else { end_col_abs };
    let _ = (c2, r2); // endpoint decode validates the range end
    (row_abs, col_abs)
}

fn scalar_flatten_root(node: &CompNode) -> bool {
    match node {
        CompNode::Binary(op, _, _) if ARITHMETIC.contains(&op.as_str()) => true,
        CompNode::Call(name, _)
            if matches!(
                name.as_str(),
                "ROUND" | "ABS" | "SUM" | "AVERAGE" | "MIN" | "MAX" | "COUNT"
            ) =>
        {
            true
        }
        CompNode::Input(_) | CompNode::Literal(_) => true,
        _ => false,
    }
}

struct Lowering<'a> {
    model: &'a WorkbookModel,
    maps: &'a InputMaps,
    form: &'a str,
    intermediate_names: &'a HashMap<String, String>,
    input_kinds: HashMap<String, Option<String>>,
    blockers: Vec<Json>,
    occurrences: BTreeMap<String, Vec<Json>>,
    range_flattened: Vec<Json>,
    rewrites: Vec<Json>,
    cache: HashMap<String, CompNode>,
    cache_sizes: HashMap<String, usize>,
    occurrence_replay: HashMap<String, Vec<(String, Json)>>,
    occ_capture_stack: Vec<Vec<(String, Json)>>,
    flatten_replay: HashMap<String, Vec<Json>>,
    flatten_capture_stack: Vec<Vec<Json>>,
    inline_counts: HashMap<String, usize>,
    lowering: HashSet<String>,
    expanded_nodes: usize,
    expanded_occs: usize,
}

impl<'a> Lowering<'a> {
    fn add(&mut self, code: &str, cell: Option<&str>, detail: Option<&str>) -> CompNode {
        self.blockers.push(blocker(code, cell, detail));
        CompNode::Omitted
    }

    fn budget_allows(&self, add_nodes: usize, add_occs: usize) -> bool {
        self.expanded_nodes + add_nodes <= MAX_COMPOSITION_NODES
            && self.expanded_occs + add_occs <= MAX_COMPOSITION_NODES
    }

    fn record_occurrence(&mut self, name: &str, occ: Json) {
        if !self.budget_allows(0, 1) {
            self.add(
                "resource_limit",
                None,
                Some(&format!("occurrences>{MAX_COMPOSITION_NODES}")),
            );
            return;
        }
        self.occurrences
            .entry(name.to_string())
            .or_default()
            .push(occ.clone());
        self.expanded_occs += 1;
        for bucket in &mut self.occ_capture_stack {
            bucket.push((name.to_string(), occ.clone()));
        }
    }

    fn replay_occurrences(&mut self, cell_key: &str) -> bool {
        let Some(replay) = self.occurrence_replay.get(cell_key).cloned() else {
            return true;
        };
        if !self.budget_allows(0, replay.len()) {
            self.add(
                "resource_limit",
                Some(cell_key),
                Some(&format!("occurrences>{MAX_COMPOSITION_NODES}")),
            );
            return false;
        }
        for (name, occ) in replay {
            self.occurrences
                .entry(name.clone())
                .or_default()
                .push(occ.clone());
            self.expanded_occs += 1;
            for bucket in &mut self.occ_capture_stack {
                bucket.push((name.clone(), occ.clone()));
            }
        }
        true
    }

    fn record_flattened(&mut self, entry: Json) {
        self.range_flattened.push(entry.clone());
        for bucket in &mut self.flatten_capture_stack {
            bucket.push(entry.clone());
        }
    }

    fn replay_flattened(&mut self, cell_key: &str) {
        let Some(replay) = self.flatten_replay.get(cell_key).cloned() else {
            return;
        };
        for entry in replay {
            self.range_flattened.push(entry.clone());
            for bucket in &mut self.flatten_capture_stack {
                bucket.push(entry.clone());
            }
        }
    }

    fn lower_cell(&mut self, cell_key: &str) -> CompNode {
        if let Some(name) = self.maps.cell_to_name.get(cell_key) {
            return CompNode::Input(name.clone());
        }
        if self.cache.contains_key(cell_key) {
            let size = self.cache_sizes.get(cell_key).copied().unwrap_or_else(|| {
                self.cache
                    .get(cell_key)
                    .map(CompNode::count_nodes)
                    .unwrap_or(0)
            });
            let replay_n = self
                .occurrence_replay
                .get(cell_key)
                .map(|r| r.len())
                .unwrap_or(0);
            if !self.budget_allows(size, replay_n) {
                return self.add(
                    "resource_limit",
                    Some(cell_key),
                    Some(&format!(
                        "nodes={} occurrences={}",
                        self.expanded_nodes + size,
                        self.expanded_occs + replay_n
                    )),
                );
            }
            *self.inline_counts.entry(cell_key.to_string()).or_insert(1) += 1;
            if !self.replay_occurrences(cell_key) {
                return CompNode::Omitted;
            }
            self.replay_flattened(cell_key);
            self.expanded_nodes += size;
            return self.cache.get(cell_key).cloned().unwrap();
        }
        if self.lowering.contains(cell_key) {
            return self.add("invalid_input", Some(cell_key), Some("dependency_cycle"));
        }
        let Some(cell) = self.model.get_cell(cell_key) else {
            return self.add("invalid_input", Some(cell_key), Some("unbound_reference"));
        };
        if let Some(reason) = &cell.blocked_reason {
            return self.add("unsupported_cell", Some(cell_key), Some(reason));
        }
        let Some(formula) = &cell.formula else {
            return self.add("invalid_input", Some(cell_key), Some("unbound_reference"));
        };
        let parsed = match FormulaExpression::parse(formula) {
            Ok(expr) => expr,
            Err(error) => {
                let code = if error.message.to_ascii_lowercase().contains("limit")
                    || error.message.to_ascii_lowercase().contains("nesting")
                {
                    "resource_limit"
                } else {
                    "parse_error"
                };
                return self.add(code, Some(cell_key), Some(&error.message));
            }
        };
        self.lowering.insert(cell_key.to_string());
        self.occ_capture_stack.push(Vec::new());
        self.flatten_capture_stack.push(Vec::new());
        let lowered = self.lower_expr(&parsed.inner, cell_key, None);
        let flatten_bucket = self.flatten_capture_stack.pop().unwrap_or_default();
        let bucket = self.occ_capture_stack.pop().unwrap_or_default();
        self.lowering.remove(cell_key);
        let size = lowered.count_nodes();
        // A single formula's tree may not exceed the node cap; do not add its
        // full size into the shared counter — descendants were already charged
        // when first lowered (or will be counted once in the final tree). Only
        // cache-hit duplication charges again below.
        if size > MAX_COMPOSITION_NODES {
            return self.add(
                "resource_limit",
                Some(cell_key),
                Some(&format!("nodes={size}")),
            );
        }
        self.cache.insert(cell_key.to_string(), lowered.clone());
        self.cache_sizes.insert(cell_key.to_string(), size);
        self.occurrence_replay.insert(cell_key.to_string(), bucket);
        self.flatten_replay
            .insert(cell_key.to_string(), flatten_bucket);
        self.inline_counts.entry(cell_key.to_string()).or_insert(1);
        lowered
    }

    fn lower_expr(&mut self, expr: &Expr, at: &str, under_aggregate: Option<&str>) -> CompNode {
        match expr {
            Expr::Number(value, _) => {
                if value.is_finite() {
                    CompNode::Literal(PrimitiveValue::Scalar(Value::Number(*value)))
                } else {
                    self.add("invalid_expression", Some(at), Some("number"))
                }
            }
            Expr::Bool(v) => {
                if under_aggregate.is_some_and(|h| PROFILE_LITERAL_HOSTS.contains(&h)) {
                    return self.add(
                        "unsupported_operation",
                        Some(at),
                        Some("profile_difference"),
                    );
                }
                CompNode::Literal(PrimitiveValue::Scalar(Value::Bool(*v)))
            }
            Expr::Text(v) => {
                if under_aggregate.is_some_and(|h| PROFILE_LITERAL_HOSTS.contains(&h)) {
                    return self.add(
                        "unsupported_operation",
                        Some(at),
                        Some("profile_difference"),
                    );
                }
                CompNode::Literal(PrimitiveValue::Scalar(Value::Text(v.clone())))
            }
            Expr::Error(error) => {
                let code = error.to_string();
                if code == "#NULL!" || code == "#SPILL!" {
                    return self.add("unsupported_operation", Some(at), Some(&code));
                }
                CompNode::Literal(PrimitiveValue::Scalar(Value::Error(error.clone())))
            }
            Expr::Missing => CompNode::Omitted,
            Expr::Ref(sheet, address) => {
                let host = at.rsplit_once('!').map(|(s, _)| s).unwrap_or("");
                let resolved_sheet = if sheet.is_empty() { host } else { sheet };
                let Ok(cell_key) = resolve_key(self.model, resolved_sheet, address) else {
                    return self.add("invalid_reference", Some(at), Some(address));
                };
                if let Some(name) = self.maps.cell_to_name.get(&cell_key).cloned() {
                    // A scalar A1 must not become a range-shaped input (would place as A1:A2).
                    if self.maps.range_input_names.contains(&name) {
                        return self.add(
                            "invalid_input",
                            Some(at),
                            Some("scalar_into_range_input"),
                        );
                    }
                    let Ok(reference) = CellReference::parse(
                        if sheet.is_empty() {
                            None
                        } else {
                            Some(sheet.clone())
                        },
                        address,
                    ) else {
                        return self.add("invalid_reference", Some(at), Some(address));
                    };
                    self.record_occurrence(
                        &name,
                        json!({
                            "at": at,
                            "anchors": {
                                "row_absolute": reference.absolute_row,
                                "column_absolute": reference.absolute_column,
                            },
                            "qualified": !sheet.is_empty(),
                        }),
                    );
                    return CompNode::Input(name);
                }
                if self
                    .model
                    .get_cell(&cell_key)
                    .and_then(|c| c.formula.as_ref())
                    .is_some()
                {
                    if self.form == "set"
                        && let Some(name) = self.intermediate_names.get(&cell_key)
                    {
                        // Record anchors/qualification so place can restore
                        // $B$1 vs B1 for set-form intermediate refs.
                        let Ok(reference) = CellReference::parse(
                            if sheet.is_empty() {
                                None
                            } else {
                                Some(sheet.clone())
                            },
                            address,
                        ) else {
                            return self.add("invalid_reference", Some(at), Some(address));
                        };
                        let name = name.clone();
                        self.record_occurrence(
                            &name,
                            json!({
                                "at": at,
                                "anchors": {
                                    "row_absolute": reference.absolute_row,
                                    "column_absolute": reference.absolute_column,
                                },
                                "qualified": !sheet.is_empty(),
                            }),
                        );
                        return CompNode::Input(name);
                    }
                    let tree = self.lower_cell(&cell_key);
                    // Inlining bool/text under SUM/AVERAGE/COUNT changes ref-origin coercion.
                    // Inlining blank passthrough (B1=A1) under COUNT/AVERAGE: the
                    // formula cell stores 0.0 on the grid and is counted; the inlined
                    // input stays blank and is skipped.
                    if under_aggregate.is_some_and(|h| PROFILE_LITERAL_HOSTS.contains(&h))
                        && (tree_has_bool_or_text_literal(&tree)
                            || (under_aggregate
                                .is_some_and(|h| BLANK_ZERO_INLINE_HOSTS.contains(&h))
                                && has_blank_result_passthrough(&tree, &self.input_kinds)))
                    {
                        return self.add(
                            "unsupported_operation",
                            Some(at),
                            Some("profile_difference"),
                        );
                    }
                    // Refuse array-shaped intermediates (e.g. A1:A2*2) inlined via a
                    // scalar A1 — worksheet spill projection is unsupported. Scalar
                    // aggregates such as SUM(range) are allowed.
                    if tree_produces_array(&tree, &self.maps.range_input_names) {
                        return self.add(
                            "invalid_input",
                            Some(&cell_key),
                            Some("array_producing_intermediate"),
                        );
                    }
                    return tree;
                }
                self.add("invalid_input", Some(&cell_key), Some("unbound_reference"))
            }
            Expr::Range(sheet, start, end) => {
                // Handled by call splicing for aggregates; bare range is a blocker
                // unless it matches a chosen rectangle input.
                let host = at.rsplit_once('!').map(|(s, _)| s).unwrap_or("");
                let resolved_sheet = if sheet.is_empty() { host } else { sheet };
                let Ok(actual) = resolve_sheet(self.model, resolved_sheet) else {
                    return self.add("invalid_reference", Some(at), Some(resolved_sheet));
                };
                let start_bare = start.replace('$', "");
                let end_bare = end.replace('$', "");
                let size_ok = rect_size(&start_bare, &end_bare)
                    .ok()
                    .is_some_and(|n| n <= 255);
                if size_ok && let Ok(cells) = rect_cells(actual, &start_bare, &end_bare) {
                    let mut matched: Option<(String, Json)> = None;
                    for (range_key, (name, rs, re)) in &self.maps.range_to_name {
                        if !range_key.starts_with(&format!("{actual}!")) {
                            continue;
                        }
                        if rect_size(rs, re).ok() != Some(cells.len()) {
                            continue;
                        }
                        if let Ok(want) = rect_cells(actual, rs, re)
                            && want == cells
                        {
                            let Ok(start_ref) = CellReference::parse(
                                if sheet.is_empty() {
                                    None
                                } else {
                                    Some(sheet.clone())
                                },
                                start,
                            ) else {
                                break;
                            };
                            let Ok(end_ref) = CellReference::parse(None, end) else {
                                break;
                            };
                            matched = Some((
                                name.clone(),
                                json!({
                                    "at": at,
                                    // Formula endpoint order (may reverse the binding).
                                    "start_address": start_bare.to_ascii_uppercase(),
                                    "end_address": end_bare.to_ascii_uppercase(),
                                    "anchors": {
                                        "start": {
                                            "row_absolute": start_ref.absolute_row,
                                            "column_absolute": start_ref.absolute_column,
                                        },
                                        "end": {
                                            "row_absolute": end_ref.absolute_row,
                                            "column_absolute": end_ref.absolute_column,
                                        },
                                    },
                                    "qualified": !sheet.is_empty(),
                                }),
                            ));
                            break;
                        }
                    }
                    if let Some((input_name, occ)) = matched {
                        self.record_occurrence(&input_name, occ);
                        return CompNode::Input(input_name);
                    }
                }
                self.add("invalid_input", Some(at), Some("range_requires_input"))
            }
            Expr::Unary('-', inner) => {
                let child = self.lower_expr(inner, at, under_aggregate);
                self.rewrites.push(json!({
                    "path": "unary-",
                    "from": "unary-",
                    "to": "0-",
                }));
                CompNode::Binary(
                    "-".into(),
                    Box::new(CompNode::Literal(PrimitiveValue::Scalar(Value::Number(
                        0.0,
                    )))),
                    Box::new(child),
                )
            }
            Expr::Unary(op, _) => {
                self.add("unsupported_operation", Some(at), Some(&op.to_string()))
            }
            Expr::Binary(op, left, right) => {
                if op == "^"
                    || op == "&"
                    || !(ARITHMETIC.contains(&op.as_str()) || COMPARISONS.contains(&op.as_str()))
                {
                    return self.add("unsupported_operation", Some(at), Some(op));
                }
                let left_n = self.lower_expr(left, at, under_aggregate);
                let right_n = self.lower_expr(right, at, under_aggregate);
                if COMPARISONS.contains(&op.as_str())
                    && !(is_numeric_provable(&left_n, &self.input_kinds)
                        && is_numeric_provable(&right_n, &self.input_kinds))
                {
                    return self.add(
                        "unsupported_operation",
                        Some(at),
                        Some("profile_difference"),
                    );
                }
                CompNode::Binary(op.clone(), Box::new(left_n), Box::new(right_n))
            }
            Expr::Call(name, args) => {
                let upper = name.to_ascii_uppercase();
                if VOLATILE_FUNCTIONS.contains(&upper.as_str()) {
                    self.blockers.push(blocker(
                        "unsupported_operation",
                        Some(at),
                        Some("volatile"),
                    ));
                    if !ALLOWED_FUNCTIONS.contains(&upper.as_str()) {
                        self.blockers.push(blocker(
                            "unsupported_operation",
                            Some(at),
                            Some(&upper),
                        ));
                    }
                    return CompNode::Omitted;
                }
                if !ALLOWED_FUNCTIONS.contains(&upper.as_str()) {
                    return self.add("unsupported_operation", Some(at), Some(&upper));
                }
                if let Some((lo, hi)) = arity_bounds(&upper)
                    && !(lo..=hi).contains(&args.len())
                {
                    return self.add(
                        "invalid_expression",
                        Some(at),
                        Some(&format!("{upper} arity")),
                    );
                }
                let host = if PROFILE_LITERAL_HOSTS.contains(&upper.as_str()) {
                    Some(upper.as_str())
                } else {
                    under_aggregate
                };
                let mut out_args = Vec::new();
                for arg in args {
                    if let Expr::Range(sheet, start, end) = arg
                        && AGGREGATES.contains(&upper.as_str())
                    {
                        let host_sheet = at.rsplit_once('!').map(|(s, _)| s).unwrap_or("");
                        let resolved = if sheet.is_empty() { host_sheet } else { sheet };
                        // Range-shaped chosen input?
                        let range_node = self.lower_expr(arg, at, host);
                        if let CompNode::Input(ref n) = range_node
                            && self.maps.range_input_names.contains(n)
                        {
                            out_args.push(range_node);
                            continue;
                        }
                        // Not a chosen range input — flatten.
                        if self.blockers.last().is_some_and(|b| {
                            b.get("detail").and_then(|d| d.as_str()) == Some("range_requires_input")
                        }) {
                            self.blockers.pop();
                        }
                        out_args.extend(self.flatten_range_args(
                            at,
                            resolved,
                            start,
                            end,
                            &upper,
                            !sheet.is_empty(),
                        ));
                        continue;
                    }
                    out_args.push(self.lower_expr(arg, at, host));
                }
                if AGGREGATES.contains(&upper.as_str())
                    && let Some((lo, hi)) = arity_bounds(&upper)
                    && !(lo..=hi).contains(&out_args.len())
                {
                    return self.add(
                        "invalid_expression",
                        Some(at),
                        Some(&format!("{upper} arity after flatten")),
                    );
                }
                // Comparison expressions yield booleans; the primitive aggregate
                // profile ignores them (SUM(1>0)→0) while the worksheet coerces
                // TRUE→1. Refuse rather than emit a different value.
                if PROFILE_LITERAL_HOSTS.contains(&upper.as_str())
                    && out_args.iter().any(direct_aggregate_arg_profile_mismatch)
                {
                    return self.add(
                        "unsupported_operation",
                        Some(at),
                        Some("profile_difference"),
                    );
                }
                if upper == "IFERROR"
                    && out_args.len() == 2
                    && (may_yield_blank(
                        &out_args[0],
                        &self.input_kinds,
                        self.intermediate_names,
                        &self.cache,
                    ) || may_yield_blank(
                        &out_args[1],
                        &self.input_kinds,
                        self.intermediate_names,
                        &self.cache,
                    ))
                {
                    // Worksheet IFERROR turns blank into ""; primitives keep blank.
                    return self.add(
                        "unsupported_operation",
                        Some(at),
                        Some("profile_difference"),
                    );
                }
                CompNode::Call(upper, out_args)
            }
            Expr::Array(_, _) => {
                self.add("unsupported_operation", Some(at), Some("array_constant"))
            }
            Expr::Ident(_) => self.add("unsupported_operation", Some(at), Some("defined_name")),
            Expr::Native(_) => self.add("unsupported_operation", Some(at), Some("native")),
            // Reference operators are not lowered to primitives; the detail
            // is the node kind, as in Python's `lower_node`.
            Expr::Intersect(_, _) => self.add("unsupported_operation", Some(at), Some("intersect")),
            Expr::Union(_) => self.add("unsupported_operation", Some(at), Some("union")),
        }
    }

    fn flatten_range_args(
        &mut self,
        at: &str,
        sheet: &str,
        start: &str,
        end: &str,
        aggregate: &str,
        qualified: bool,
    ) -> Vec<CompNode> {
        let Ok(actual) = resolve_sheet(self.model, sheet) else {
            self.add("invalid_reference", Some(at), Some(sheet));
            return Vec::new();
        };
        let start_bare = start.replace('$', "");
        let end_bare = end.replace('$', "");
        let Ok(count) = rect_size(&start_bare, &end_bare) else {
            self.add("invalid_reference", Some(at), None);
            return Vec::new();
        };
        if count > 255 {
            self.add(
                "resource_limit",
                Some(at),
                Some(&format!("flatten count {count}")),
            );
            return Vec::new();
        }
        let Ok(cells) = rect_cells(actual, &start_bare, &end_bare) else {
            self.add("invalid_reference", Some(at), None);
            return Vec::new();
        };
        let start_ref = CellReference::parse(
            if qualified {
                Some(sheet.to_string())
            } else {
                None
            },
            start,
        );
        let end_ref = CellReference::parse(None, end);
        let (start_row_abs, start_col_abs) = match &start_ref {
            Ok(reference) => (reference.absolute_row, reference.absolute_column),
            Err(_) => (false, false),
        };
        let (end_row_abs, end_col_abs) = match &end_ref {
            Ok(reference) => (reference.absolute_row, reference.absolute_column),
            Err(_) => (false, false),
        };
        let mut args = Vec::new();
        for cell in &cells {
            // Folded ranges consume one occurrence per cell, including intermediates.
            let mut input = self.maps.cell_to_name.get(cell).cloned();
            if input.is_none() && self.form == "set" {
                input = self.intermediate_names.get(cell).cloned();
            }
            if let Some(name) = input {
                if self.maps.range_input_names.contains(&name) {
                    self.add("invalid_input", Some(at), Some("scalar_into_range_input"));
                    return Vec::new();
                }
                let address = cell.rsplit_once('!').map(|(_, a)| a).unwrap_or(cell);
                let (row_abs, col_abs) = range_cell_anchors(
                    address,
                    &start_bare,
                    &end_bare,
                    start_row_abs,
                    start_col_abs,
                    end_row_abs,
                    end_col_abs,
                );
                self.record_occurrence(
                    &name,
                    json!({
                        "at": at,
                        "flattened": true,
                        "anchors": {
                            "row_absolute": row_abs,
                            "column_absolute": col_abs,
                        },
                        "qualified": qualified,
                    }),
                );
                args.push(CompNode::Input(name));
                continue;
            }
            if self
                .model
                .get_cell(cell)
                .and_then(|c| c.formula.as_ref())
                .is_none()
            {
                self.add("invalid_input", Some(cell), Some("range_requires_input"));
                return Vec::new();
            }
            let tree = self.lower_cell(cell);
            if PROFILE_LITERAL_HOSTS.contains(&aggregate)
                && (tree_has_bool_or_text_literal(&tree)
                    || (BLANK_ZERO_INLINE_HOSTS.contains(&aggregate)
                        && has_blank_result_passthrough(&tree, &self.input_kinds)))
            {
                self.add(
                    "unsupported_operation",
                    Some(at),
                    Some("profile_difference"),
                );
                return Vec::new();
            }
            if !scalar_flatten_root(&tree) {
                self.add("invalid_input", Some(cell), Some("range_requires_input"));
                return Vec::new();
            }
            if tree_has_range_input(&tree, &self.maps.range_input_names) {
                self.add("invalid_input", Some(at), Some("range_requires_input"));
                return Vec::new();
            }
            args.push(tree);
        }
        self.record_flattened(json!({
            "at": at,
            "sheet": actual,
            "start": start_bare.to_ascii_uppercase(),
            "end": end_bare.to_ascii_uppercase(),
            "function": aggregate,
            "cells": cells,
            "qualified": qualified,
            "anchors": {
                "start": {
                    "row_absolute": start_row_abs,
                    "column_absolute": start_col_abs,
                },
                "end": {
                    "row_absolute": end_row_abs,
                    "column_absolute": end_col_abs,
                },
            },
        }));
        args
    }
}

/// Extract a composition from one output's input-bounded dependency closure.
pub fn extract(
    model: &WorkbookModel,
    output: &str,
    inputs: &BTreeMap<String, String>,
    form: &str,
    revision: Option<u64>,
    fingerprint: Option<&str>,
) -> Json {
    if form != "inline" && form != "set" {
        return json!({"blockers": [blocker("invalid_input", None, Some("form must be 'inline' or 'set'"))]});
    }
    let output_key = match resolve_output(model, output) {
        Ok(key) => key,
        Err(error) => {
            return json!({"blockers": [blocker(&error.code, None, Some(&error.message))]});
        }
    };
    let maps = match build_input_maps(model, inputs) {
        Ok(maps) => maps,
        Err(error) => {
            return json!({"blockers": [blocker(&error.code, None, Some(&error.message))]});
        }
    };
    if maps.cell_to_name.contains_key(&output_key) {
        return json!({"blockers": [blocker("invalid_input", Some(&output_key), Some("output cannot be a chosen input"))]});
    }
    let graph = match Graph::build(model, None) {
        Ok(graph) => graph,
        Err(error) => {
            return json!({"blockers": [blocker(&error.code, None, Some(&error.message))]});
        }
    };
    let (closure, mut blockers) =
        input_bounded_closure(&graph, model, &output_key, &maps.cell_to_name);
    if closure.is_empty() && !blockers.is_empty() {
        return json!({"blockers": blockers});
    }
    let formula_cells: Vec<String> = closure
        .iter()
        .filter(|k| model.get_cell(k).and_then(|c| c.formula.as_ref()).is_some())
        .cloned()
        .collect();
    let mut used: BTreeSet<String> = maps.cell_to_name.values().cloned().collect();
    // Reserve the workbook output name first so an auto intermediate cannot collide.
    let out_name = model.outputs.iter().find_map(|(name, binding)| {
        resolve_key(model, &binding.sheet, &binding.address)
            .ok()
            .filter(|k| k == &output_key)
            .filter(|_| input_name_ok(name))
            .map(|_| name.clone())
    });
    if let Some(name) = &out_name {
        used.insert(name.clone());
    }
    let mut intermediate_names = HashMap::new();
    // Naming remains lexical regardless of the dependency traversal order.
    let mut naming_order: Vec<_> = formula_cells.iter().collect();
    naming_order.sort();
    for key in naming_order {
        if key == &output_key {
            continue;
        }
        let name = intermediate_name(key, &used);
        used.insert(name.clone());
        intermediate_names.insert(key.clone(), name);
    }
    if formula_cells.iter().any(|k| k == &output_key) {
        let name = out_name
            .clone()
            .unwrap_or_else(|| intermediate_name(&output_key, &used));
        intermediate_names.insert(output_key.clone(), name);
    }
    let mut input_kinds = HashMap::new();
    for (cell, name) in &maps.cell_to_name {
        input_kinds.insert(name.clone(), input_kind(model, cell));
    }
    let mut lowering = Lowering {
        model,
        maps: &maps,
        form,
        intermediate_names: &intermediate_names,
        input_kinds,
        blockers: Vec::new(),
        occurrences: BTreeMap::new(),
        range_flattened: Vec::new(),
        rewrites: Vec::new(),
        cache: HashMap::new(),
        cache_sizes: HashMap::new(),
        occurrence_replay: HashMap::new(),
        occ_capture_stack: Vec::new(),
        flatten_replay: HashMap::new(),
        flatten_capture_stack: Vec::new(),
        inline_counts: HashMap::new(),
        lowering: HashSet::new(),
        expanded_nodes: 0,
        expanded_occs: 0,
    };
    let composition = if form == "inline" {
        let root = lowering.lower_cell(&output_key);
        blockers.append(&mut lowering.blockers);
        if !blockers.is_empty() {
            return json!({"blockers": unique_blockers(blockers)});
        }
        if has_blank_result_passthrough(&root, &lowering.input_kinds) {
            return json!({"blockers": [blocker(
                "unsupported_operation",
                Some(&output_key),
                Some("profile_difference"),
            )]});
        }
        match root.to_primitive().and_then(|e| e.to_dict()) {
            Ok(doc) => {
                if root.count_nodes() > MAX_COMPOSITION_NODES {
                    return json!({"blockers": [blocker("resource_limit", Some(&output_key), Some(&format!("nodes={}", root.count_nodes())))]});
                }
                doc
            }
            Err(error) => {
                return json!({"blockers": [blocker(&error.code, Some(&output_key), Some(&error.message))]});
            }
        }
    } else {
        let mut members = Map::new();
        // Postorder supplies the IFERROR blank check with completed dependencies.
        // Lower each member once so occurrence records never need a warm-up pass.
        for key in &formula_cells {
            let Some(formula) = model.get_cell(key).and_then(|c| c.formula.clone()) else {
                continue;
            };
            let parsed = match FormulaExpression::parse(&formula) {
                Ok(expr) => expr,
                Err(error) => {
                    blockers.push(blocker("parse_error", Some(key), Some(&error.message)));
                    continue;
                }
            };
            let before = lowering.blockers.len();
            let lowered = lowering.lower_expr(&parsed.inner, key, None);
            if lowering.blockers.len() > before {
                continue;
            }
            if has_blank_result_passthrough(&lowered, &lowering.input_kinds) {
                blockers.push(blocker(
                    "unsupported_operation",
                    Some(key),
                    Some("profile_difference"),
                ));
                continue;
            }
            // Keep member trees in `cache` for IFERROR blank resolution when a
            // later member references this intermediate by name.
            lowering.cache.insert(key.clone(), lowered.clone());
            let name = intermediate_names.get(key).cloned().unwrap_or(key.clone());
            match lowered.to_primitive().and_then(|e| e.to_dict()) {
                Ok(mut doc) => {
                    // Explicit source identity so place can disambiguate members
                    // that lower to the same expression tree ($A$1+1 vs A1+1).
                    if let Some(obj) = doc.as_object_mut() {
                        obj.insert("source_cell".into(), json!(key));
                    }
                    members.insert(name, doc);
                }
                Err(error) => {
                    blockers.push(blocker(&error.code, Some(key), Some(&error.message)));
                }
            }
        }
        blockers.append(&mut lowering.blockers);
        if !blockers.is_empty() {
            return json!({"blockers": unique_blockers(blockers)});
        }
        json!({"form": "set", "members": members})
    };

    let mut record_inputs = Map::new();
    for (name, target) in &maps.name_targets {
        let mut entry = Map::new();
        if target.contains(':') {
            entry.insert("range".into(), json!(target));
        } else {
            entry.insert("cell".into(), json!(target));
            if let Some(binding) = binding_copy(model, target) {
                entry.insert("binding".into(), binding);
            }
        }
        entry.insert(
            "occurrences".into(),
            json!(lowering.occurrences.get(name).cloned().unwrap_or_default()),
        );
        record_inputs.insert(name.clone(), Json::Object(entry));
    }
    let mut intermediates = Vec::new();
    let mut names: Vec<_> = intermediate_names.iter().collect();
    names.sort_by(|a, b| a.0.cmp(b.0));
    for (cell, name) in names {
        if form == "inline" && cell == &output_key {
            continue;
        }
        if !formula_cells.iter().any(|k| k == cell) {
            continue;
        }
        let formula = model
            .get_cell(cell)
            .and_then(|c| c.formula.clone())
            .unwrap_or_default();
        let mut entry = json!({
            "cell": cell,
            "name": name,
            "formula": formula,
            "inlined_count": lowering.inline_counts.get(cell).copied().unwrap_or(if form == "set" { 0 } else { 1 }),
        });
        // Set-form members that reference this intermediate need per-occurrence
        // anchors (e.g. $B$1 vs B1) on place.
        if form == "set" {
            entry["member_expression"] = composition["members"][name]["expression"].clone();
        }
        if let Some(occs) = lowering.occurrences.get(name)
            && !occs.is_empty()
        {
            entry
                .as_object_mut()
                .unwrap()
                .insert("occurrences".into(), json!(occs));
        }
        intermediates.push(entry);
    }
    let mut output_obj = Map::new();
    output_obj.insert("cell".into(), json!(output_key));
    if let Some(name) = out_name {
        output_obj.insert("name".into(), json!(name));
    }
    let extraction = json!({
        "schema_version": 1,
        "source": {
            "kind": "toolkit_snapshot",
            "fingerprint": fingerprint.unwrap_or(&fingerprint_document(model)).to_string(),
            "revision": revision.unwrap_or(0),
        },
        "output": output_obj,
        "inputs": record_inputs,
        "intermediates": intermediates,
        "range_flattened": lowering.range_flattened,
        "rewrites": lowering.rewrites,
        "form": form,
    });
    json!({"composition": composition, "extraction": extraction})
}

fn fold_endpoint_with_anchors(address: &str, anchors: Option<&Json>) -> String {
    let Ok(bare) = CellReference::parse(None, &address.replace('$', "")) else {
        return address.to_string();
    };
    let row_abs = anchors
        .and_then(|a| a.get("row_absolute"))
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let col_abs = anchors
        .and_then(|a| a.get("column_absolute"))
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let mut addr = String::new();
    if col_abs {
        addr.push('$');
    }
    let base = encode_ref(bare.column as usize, bare.row as usize);
    let split = base.find(|c: char| c.is_ascii_digit()).unwrap();
    addr.push_str(&base[..split]);
    if row_abs {
        addr.push('$');
    }
    addr.push_str(&base[split..]);
    addr
}

fn fold_flattened(
    root: &CompNode,
    extraction: &Json,
    caller_bindings: &Json,
    at_sheet: &str,
    source: Option<&str>,
) -> CompNode {
    let Some(flattened) = extraction.get("range_flattened").and_then(|v| v.as_array()) else {
        return root.clone();
    };
    if flattened.is_empty() {
        return root.clone();
    }
    let mut member_cells = HashMap::new();
    if let Some(items) = extraction.get("intermediates").and_then(|v| v.as_array()) {
        for item in items {
            if let (Some(name), Some(cell)) = (
                item.get("name").and_then(|v| v.as_str()),
                item.get("cell").and_then(|v| v.as_str()),
            ) {
                member_cells.insert(name.to_string(), cell.to_string());
            }
        }
    }
    // Scalar inputs flattened from a range also participate in fold restoration.
    if let Some(inputs) = extraction.get("inputs").and_then(|v| v.as_object()) {
        for (name, meta) in inputs {
            if member_cells.contains_key(name) {
                continue;
            }
            if let Some(cell) = meta.get("cell").and_then(|v| v.as_str()) {
                member_cells.insert(name.clone(), cell.to_string());
            }
        }
    }
    let caller_keys: BTreeSet<String> = caller_bindings
        .as_object()
        .map(|obj| obj.keys().cloned().collect())
        .unwrap_or_default();
    // Consume matching range occurrences in tree order so identical cell lists
    // with different anchors/qualification each restore their own context.
    let mut remaining: Vec<Json> = flattened
        .iter()
        .filter(|item| {
            extraction["form"] != "set" || source.is_none() || item["at"].as_str() == source
        })
        .cloned()
        .collect();
    // Only a flattened occurrence can start a range. Explicit scalar
    // arguments may name the same cells in the same order.
    let mut marks: HashMap<String, Vec<bool>> = HashMap::new();
    let inputs = extraction["inputs"]
        .as_object()
        .into_iter()
        .flatten()
        .map(|(name, meta)| (name.as_str(), meta));
    let intermediates = extraction["intermediates"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|meta| Some((meta["name"].as_str()?, meta)));
    for (name, meta) in inputs.chain(intermediates) {
        let flags = meta["occurrences"]
            .as_array()
            .into_iter()
            .flatten()
            .rev()
            .filter(|occ| {
                extraction["form"] != "set" || source.is_none() || occ["at"].as_str() == source
            })
            .map(|occ| occ["flattened"] == true)
            .collect();
        marks.insert(name.to_string(), flags);
    }
    fn fold(
        node: &CompNode,
        marks: &mut HashMap<String, Vec<bool>>,
        remaining: &mut Vec<Json>,
        member_cells: &HashMap<String, String>,
        caller_keys: &BTreeSet<String>,
        at_sheet: &str,
    ) -> CompNode {
        match node {
            CompNode::Call(name, args) if AGGREGATES.contains(&name.as_str()) => {
                let mut flags = Vec::new();
                let mut folded_args = Vec::new();
                for a in args {
                    let from_range = matches!(a, CompNode::Input(n) if marks.get(n).and_then(|v| v.last()) == Some(&true));
                    flags.push(from_range);
                    folded_args.push(fold(
                        a,
                        marks,
                        remaining,
                        member_cells,
                        caller_keys,
                        at_sheet,
                    ));
                }
                // Restore each recorded flattened range as a contiguous input
                // window, even when the aggregate also has other arguments.
                let mut changed = true;
                while changed && !remaining.is_empty() {
                    changed = false;
                    let mut matched: Option<(usize, usize, usize)> = None;
                    'entries: for (entry_index, entry) in remaining.iter().enumerate() {
                        if entry["function"].as_str() != Some(name.as_str()) {
                            continue;
                        }
                        let Some(want) = entry
                            .get("cells")
                            .and_then(|v| serde_json::from_value::<Vec<String>>(v.clone()).ok())
                        else {
                            continue;
                        };
                        if want.is_empty() {
                            continue;
                        }
                        let width = want.len();
                        if folded_args.len() < width {
                            continue;
                        }
                        for start_i in 0..=folded_args.len() - width {
                            if !flags[start_i..start_i + width].iter().all(|flag| *flag) {
                                continue;
                            }
                            let window = &folded_args[start_i..start_i + width];
                            if !window.iter().all(|a| matches!(a, CompNode::Input(_))) {
                                continue;
                            }
                            let names: Vec<String> = window
                                .iter()
                                .map(|a| match a {
                                    CompNode::Input(n) => n.clone(),
                                    _ => String::new(),
                                })
                                .collect();
                            if names.iter().any(|n| caller_keys.contains(n)) {
                                continue;
                            }
                            let cells: Vec<Option<&String>> =
                                names.iter().map(|n| member_cells.get(n)).collect();
                            if cells.iter().any(|c| c.is_none()) {
                                continue;
                            }
                            let cells: Vec<String> =
                                cells.into_iter().map(|c| c.unwrap().clone()).collect();
                            if cells != want {
                                continue;
                            }
                            matched = Some((entry_index, start_i, width));
                            break 'entries;
                        }
                    }
                    if let Some((entry_index, start_i, width)) = matched {
                        let entry = remaining.remove(entry_index);
                        let names: Vec<String> = folded_args[start_i..start_i + width]
                            .iter()
                            .map(|a| match a {
                                CompNode::Input(n) => n.clone(),
                                _ => String::new(),
                            })
                            .collect();
                        let start = fold_endpoint_with_anchors(
                            entry.get("start").and_then(|v| v.as_str()).unwrap_or(""),
                            entry.get("anchors").and_then(|a| a.get("start")),
                        );
                        let end = fold_endpoint_with_anchors(
                            entry.get("end").and_then(|v| v.as_str()).unwrap_or(""),
                            entry.get("anchors").and_then(|a| a.get("end")),
                        );
                        let range_sheet = entry.get("sheet").and_then(|v| v.as_str()).unwrap_or("");
                        let qualified = entry
                            .get("qualified")
                            .and_then(|v| v.as_bool())
                            .unwrap_or(false);
                        let range_marker =
                            if !range_sheet.is_empty() && (qualified || range_sheet != at_sheet) {
                                format!("__range__:{range_sheet}!{start}:{end}")
                            } else {
                                format!("__range__:{start}:{end}")
                            };
                        let marker = format!("__fold_consume__:{}|{range_marker}", names.join(","));
                        let restored = CompNode::Input(marker);
                        flags.splice(start_i..start_i + width, std::iter::once(false));
                        folded_args.splice(start_i..start_i + width, std::iter::once(restored));
                        changed = true;
                    }
                }
                CompNode::Call(name.clone(), folded_args)
            }
            CompNode::Call(name, args) => CompNode::Call(
                name.clone(),
                args.iter()
                    .map(|a| fold(a, marks, remaining, member_cells, caller_keys, at_sheet))
                    .collect(),
            ),
            CompNode::Binary(op, a, b) => CompNode::Binary(
                op.clone(),
                Box::new(fold(
                    a,
                    marks,
                    remaining,
                    member_cells,
                    caller_keys,
                    at_sheet,
                )),
                Box::new(fold(
                    b,
                    marks,
                    remaining,
                    member_cells,
                    caller_keys,
                    at_sheet,
                )),
            ),
            CompNode::Input(name) => {
                if let Some(flags) = marks.get_mut(name) {
                    flags.pop();
                }
                node.clone()
            }
            other => other.clone(),
        }
    }
    fold(
        root,
        &mut marks,
        &mut remaining,
        &member_cells,
        &caller_keys,
        at_sheet,
    )
}

fn comp_from_dict(composition: &Json) -> Result<CompNode, ToolkitError> {
    if composition.get("form").and_then(|v| v.as_str()) == Some("set") {
        return Err(ToolkitError::new(
            "invalid_input",
            "place a set member, not the whole set",
        ));
    }
    // Expression::from_dict already ignores optional source_cell on the
    // borrowed envelope; do not clone/strip here (deep trees must hit
    // iterative resource_limit, not a recursive clone overflow).
    let expr = PrimitiveExpression::from_dict(composition)
        .map_err(|e| ToolkitError::new(e.code, e.message))?;
    Ok(primitive_to_comp(&expr))
}

fn primitive_to_comp(expr: &PrimitiveExpression) -> CompNode {
    // Re-parse via to_dict walk.
    let doc = expr.to_dict().expect("validated expression");
    node_from_json(&doc["expression"])
}

fn node_from_json(node: &Json) -> CompNode {
    match node.get("kind").and_then(|v| v.as_str()) {
        Some("input") => CompNode::Input(
            node.get("name")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
        ),
        Some("literal") => {
            let value = &node["value"];
            if value.is_null() {
                CompNode::Literal(PrimitiveValue::Scalar(Value::Blank))
            } else if let Some(n) = value.as_f64() {
                CompNode::Literal(PrimitiveValue::Scalar(Value::Number(n)))
            } else if let Some(b) = value.as_bool() {
                CompNode::Literal(PrimitiveValue::Scalar(Value::Bool(b)))
            } else if let Some(s) = value.as_str() {
                CompNode::Literal(PrimitiveValue::Scalar(Value::Text(s.into())))
            } else if let Some(code) = value.get("error").and_then(|v| v.as_str()) {
                CompNode::Literal(PrimitiveValue::Scalar(Value::Error(
                    crate::error_from_excel_code(code).unwrap_or(FormulaError::Value),
                )))
            } else {
                CompNode::Omitted
            }
        }
        Some("omitted") => CompNode::Omitted,
        Some("call") => {
            let name = node
                .get("function")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string();
            let args = node
                .get("arguments")
                .and_then(|v| v.as_array())
                .map(|a| a.iter().map(node_from_json).collect())
                .unwrap_or_default();
            CompNode::Call(name, args)
        }
        Some("binary") => CompNode::Binary(
            node.get("operator")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            Box::new(node_from_json(&node["left"])),
            Box::new(node_from_json(&node["right"])),
        ),
        _ => CompNode::Omitted,
    }
}

fn binding_has_external(text: &str) -> bool {
    let mut chars = text.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '"' {
            while let Some(inner) = chars.next() {
                if inner == '"' {
                    if chars.peek() == Some(&'"') {
                        chars.next();
                        continue;
                    }
                    break;
                }
            }
            continue;
        }
        if ch == '[' {
            return true;
        }
    }
    false
}

fn is_cell_address(part: &str) -> bool {
    let bytes = part.as_bytes();
    if bytes.is_empty() {
        return false;
    }
    let mut i = 0;
    if bytes[i] == b'$' {
        i += 1;
    }
    let col_start = i;
    while i < bytes.len() && bytes[i].is_ascii_alphabetic() {
        i += 1;
    }
    if i == col_start || i - col_start > 3 {
        return false;
    }
    if i < bytes.len() && bytes[i] == b'$' {
        i += 1;
    }
    let row_start = i;
    if row_start >= bytes.len() || bytes[row_start] == b'0' {
        return false;
    }
    while i < bytes.len() && bytes[i].is_ascii_digit() {
        i += 1;
    }
    i == bytes.len() && i > row_start
}

fn is_whole_column(part: &str) -> bool {
    let bytes = part.as_bytes();
    if bytes.is_empty() {
        return false;
    }
    let mut i = 0;
    if bytes[i] == b'$' {
        i += 1;
    }
    let start = i;
    while i < bytes.len() && bytes[i].is_ascii_alphabetic() {
        i += 1;
    }
    i == bytes.len() && i > start && i - start <= 3
}

fn is_whole_row(part: &str) -> bool {
    let bytes = part.as_bytes();
    if bytes.is_empty() {
        return false;
    }
    let mut i = 0;
    if bytes[i] == b'$' {
        i += 1;
    }
    if i >= bytes.len() || bytes[i] == b'0' || !bytes[i].is_ascii_digit() {
        return false;
    }
    while i < bytes.len() && bytes[i].is_ascii_digit() {
        i += 1;
    }
    i == bytes.len()
}

fn split_sheet_address(source: &str) -> Result<(Option<String>, String), ToolkitError> {
    if let Some((sheet_part, address)) = source.rsplit_once('!') {
        let sheet = if sheet_part.starts_with('\'') && sheet_part.ends_with('\'') {
            sheet_part[1..sheet_part.len() - 1].replace("''", "'")
        } else {
            sheet_part.to_string()
        };
        if sheet.contains(':') {
            return Err(ToolkitError::new(
                "invalid_input",
                "3D references are not allowed",
            ));
        }
        Ok((Some(sheet), address.to_string()))
    } else {
        Ok((None, source.to_string()))
    }
}

fn refuse_illegal_binding_form(text: &str) -> Result<(), ToolkitError> {
    let source = text.trim();
    if source.is_empty() {
        return Err(ToolkitError::new(
            "invalid_input",
            "binding address must be text",
        ));
    }
    if source.starts_with('{') {
        return Err(ToolkitError::new(
            "invalid_input",
            "array literals are not allowed",
        ));
    }
    if binding_has_external(source) {
        return Err(ToolkitError::new(
            "invalid_input",
            "external references are not allowed",
        ));
    }
    let (_sheet, address) = split_sheet_address(source)?;
    if !address.contains(':') {
        return Ok(());
    }
    let (start, end) = address
        .split_once(':')
        .ok_or_else(|| ToolkitError::new("invalid_input", "expected a range binding"))?;
    if start.contains('!') || end.contains('!') {
        return Err(ToolkitError::new(
            "invalid_input",
            "3D references are not allowed",
        ));
    }
    if is_whole_column(start)
        || is_whole_column(end)
        || is_whole_row(start)
        || is_whole_row(end)
        || !is_cell_address(start)
        || !is_cell_address(end)
    {
        return Err(ToolkitError::new(
            "invalid_input",
            "whole-column and whole-row ranges are not allowed",
        ));
    }
    Ok(())
}

fn binding_is_range_address(text: &str) -> Result<bool, ToolkitError> {
    let (_sheet, address) = split_sheet_address(text.trim())?;
    Ok(address.contains(':'))
}

fn input_shapes(extraction: Option<&Json>) -> BTreeMap<String, String> {
    let mut shapes = BTreeMap::new();
    let Some(inputs) = extraction
        .and_then(|e| e.get("inputs"))
        .and_then(|v| v.as_object())
    else {
        return shapes;
    };
    for (name, meta) in inputs {
        if meta.get("range").is_some() {
            shapes.insert(name.clone(), "range".into());
        } else if meta.get("cell").is_some() {
            shapes.insert(name.clone(), "cell".into());
        }
    }
    shapes
}

fn binding_texts(binding: &Json) -> Vec<String> {
    if let Some(text) = binding.as_str() {
        return vec![text.to_string()];
    }
    if let Some(arr) = binding.as_array() {
        return arr.iter().flat_map(binding_texts).collect();
    }
    if let Some(obj) = binding.as_object() {
        if let Some(text) = obj.get("binding").and_then(|v| v.as_str()) {
            return vec![text.to_string()];
        }
        if let Some(text) = obj.get("cell").and_then(|v| v.as_str()) {
            return vec![text.to_string()];
        }
        if let Some(text) = obj.get("range").and_then(|v| v.as_str()) {
            return vec![text.to_string()];
        }
        if let Some(occurrences) = obj.get("occurrences") {
            return binding_texts(occurrences);
        }
    }
    Vec::new()
}

fn check_binding_shapes(bindings: &Json, extraction: Option<&Json>) -> Result<(), ToolkitError> {
    let shapes = input_shapes(extraction);
    let Some(obj) = bindings.as_object() else {
        return Ok(());
    };
    for (name, binding) in obj {
        let texts = binding_texts(binding);
        if texts.is_empty() && !binding.is_null() {
            return Err(ToolkitError::new(
                "invalid_input",
                format!("invalid binding for {name}"),
            ));
        }
        for text in texts {
            refuse_illegal_binding_form(&text)?;
            let shape = match shapes.get(name) {
                Some(shape) => Some(shape.as_str()),
                None if extraction.is_none() => Some("cell"),
                None => None,
            };
            let Some(shape) = shape else {
                continue;
            };
            let is_range = binding_is_range_address(&text)?;
            if shape == "cell" && is_range {
                return Err(ToolkitError::new(
                    "invalid_input",
                    format!("shape mismatch for {name}: scalar input bound to a range"),
                ));
            }
            if shape == "range" && !is_range {
                return Err(ToolkitError::new(
                    "invalid_input",
                    format!("shape mismatch for {name}: range input bound to a cell"),
                ));
            }
        }
    }
    Ok(())
}

fn occurrences_for_member(
    occurrences: &[Json],
    at_cell: Option<&str>,
    set_form: bool,
) -> Vec<Json> {
    // Scope to the placed set member; keep full expanded-tree order for inline.
    if !set_form {
        return occurrences.to_vec();
    }
    let Some(at_cell) = at_cell else {
        return occurrences.to_vec();
    };
    occurrences
        .iter()
        .filter(|occ| occ.get("at").and_then(|v| v.as_str()) == Some(at_cell))
        .cloned()
        .collect()
}

fn merge_bindings(
    bindings: &Json,
    extraction: Option<&Json>,
    at_cell: Option<&str>,
    at_sheet: &str,
) -> BTreeMap<String, Json> {
    let mut merged = BTreeMap::new();
    if let Some(obj) = bindings.as_object() {
        for (k, v) in obj {
            merged.insert(k.clone(), v.clone());
        }
    }
    let Some(extraction) = extraction else {
        return merged;
    };
    let set_form = extraction.get("form").and_then(|v| v.as_str()) == Some("set");
    if let Some(inputs) = extraction.get("inputs").and_then(|v| v.as_object()) {
        for (name, meta) in inputs {
            let occurrences = meta
                .get("occurrences")
                .and_then(|v| v.as_array())
                .cloned()
                .unwrap_or_default();
            let scoped = occurrences_for_member(&occurrences, at_cell, set_form);
            if let Some(existing) = merged.get(name).cloned() {
                if existing.as_array().is_none()
                    && !existing.is_object()
                    && let Some(text) = existing.as_str()
                    && !scoped.is_empty()
                {
                    let expanded: Vec<Json> = scoped
                        .into_iter()
                        .map(|occ| json!({"binding": text, "occurrence": occ}))
                        .collect();
                    merged.insert(name.clone(), Json::Array(expanded));
                }
            } else if let Some(cell) = meta.get("cell").or_else(|| meta.get("range")) {
                if !scoped.is_empty() {
                    let expanded: Vec<Json> = scoped
                        .into_iter()
                        .map(|occ| json!({"binding": cell, "occurrence": occ}))
                        .collect();
                    merged.insert(name.clone(), Json::Array(expanded));
                } else {
                    merged.insert(name.clone(), cell.clone());
                }
            }
        }
    }
    // Keep Sheet!A1 when the place sheet differs; same-sheet stays bare A1.
    // Expand recorded occurrences so $B$1 vs B1 survive round-trip place.
    if let Some(items) = extraction.get("intermediates").and_then(|v| v.as_array()) {
        for item in items {
            if let (Some(name), Some(cell)) = (
                item.get("name").and_then(|v| v.as_str()),
                item.get("cell").and_then(|v| v.as_str()),
            ) {
                if merged.contains_key(name) {
                    continue;
                }
                // Last `!` — sheet names may contain `!` (same as flatten /
                // resolve_output / host-sheet lookup).
                let binding_text = if let Some((sheet_part, address)) = cell.rsplit_once('!') {
                    if at_sheet == sheet_part {
                        address.to_string()
                    } else {
                        cell.to_string()
                    }
                } else {
                    cell.to_string()
                };
                let occurrences = item
                    .get("occurrences")
                    .and_then(|v| v.as_array())
                    .cloned()
                    .unwrap_or_default();
                let scoped = occurrences_for_member(&occurrences, at_cell, set_form);
                if !scoped.is_empty() {
                    let expanded: Vec<Json> = scoped
                        .into_iter()
                        .map(|occ| json!({"binding": cell, "occurrence": occ}))
                        .collect();
                    merged.insert(name.to_string(), Json::Array(expanded));
                } else {
                    merged.insert(name.to_string(), json!(binding_text));
                }
            }
        }
    }
    merged
}

fn parse_folded_range_marker(rest: &str) -> Result<Expr, ToolkitError> {
    let (left, end) = rest
        .rsplit_once(':')
        .ok_or_else(|| ToolkitError::new("invalid_input", "bad folded range"))?;
    if let Some((sheet, start)) = left.rsplit_once('!') {
        Ok(Expr::Range(sheet.into(), start.into(), end.into()))
    } else {
        Ok(Expr::Range(String::new(), left.into(), end.into()))
    }
}

fn binding_sheet_for_expr(sheet: &Option<String>, qualified: bool, at_sheet: &str) -> String {
    // Extraction merge always supplies Sheet!A1 text, so a bare '!' is not enough
    // to force qualification. Cross-sheet destinations must stay qualified.
    match sheet {
        Some(name) if qualified || name.as_str() != at_sheet => name.clone(),
        _ => String::new(),
    }
}

fn orient_range_endpoints(
    binding_start: &str,
    binding_end: &str,
    occ_start: Option<&str>,
    occ_end: Option<&str>,
) -> (String, String) {
    // Map formula endpoint orientation onto the caller's binding rectangle.
    let unchanged = || (binding_start.to_string(), binding_end.to_string());
    let (Some(occ_start), Some(occ_end)) = (occ_start, occ_end) else {
        return unchanged();
    };
    let Ok((osc, osr)) = decode_ref(&occ_start.replace('$', "")) else {
        return unchanged();
    };
    let Ok((oec, oer)) = decode_ref(&occ_end.replace('$', "")) else {
        return unchanged();
    };
    let Ok((bsc, bsr)) = decode_ref(&binding_start.replace('$', "")) else {
        return unchanged();
    };
    let Ok((bec, ber)) = decode_ref(&binding_end.replace('$', "")) else {
        return unchanged();
    };
    let (o_r1, o_r2) = if osr <= oer { (osr, oer) } else { (oer, osr) };
    let (o_c1, o_c2) = if osc <= oec { (osc, oec) } else { (oec, osc) };
    let (b_r1, b_r2) = if bsr <= ber { (bsr, ber) } else { (ber, bsr) };
    let (b_c1, b_c2) = if bsc <= bec { (bsc, bec) } else { (bec, bsc) };
    if (o_r2 - o_r1, o_c2 - o_c1) != (b_r2 - b_r1, b_c2 - b_c1) {
        return unchanged();
    }
    (
        encode_ref(b_c1 + (osc - o_c1), b_r1 + (osr - o_r1)),
        encode_ref(b_c1 + (oec - o_c1), b_r1 + (oer - o_r1)),
    )
}

fn binding_to_expr(
    binding: &Json,
    at_sheet: &str,
    occurrence: Option<&Json>,
) -> Result<Expr, ToolkitError> {
    if let Some(arr) = binding.as_array() {
        let item = arr
            .first()
            .ok_or_else(|| ToolkitError::new("invalid_input", "empty occurrence binding"))?;
        if let (Some(text), Some(occ)) = (item.get("binding"), item.get("occurrence")) {
            return binding_to_expr(text, at_sheet, Some(occ));
        }
        return binding_to_expr(item, at_sheet, None);
    }
    let text = binding
        .as_str()
        .ok_or_else(|| ToolkitError::new("invalid_input", "binding must be text"))?;
    if let Some(rest) = text.strip_prefix("__range__:") {
        return parse_folded_range_marker(rest);
    }
    // Spec D3: validate before occurrence qualification may drop the sheet.
    refuse_illegal_binding_form(text)?;
    let (sheet, address) = split_sheet_address(text)?;
    if let Some((start, end)) = address.split_once(':') {
        let (oriented_start, oriented_end) = orient_range_endpoints(
            start,
            end,
            occurrence.and_then(|o| o.get("start_address").and_then(|v| v.as_str())),
            occurrence.and_then(|o| o.get("end_address").and_then(|v| v.as_str())),
        );
        // Same-orient: keep the caller's binding text so explicit $ survives.
        // Reverse-orient: use remapped bare corners + occurrence anchors.
        let same_orient = oriented_start
            .replace('$', "")
            .eq_ignore_ascii_case(&start.replace('$', ""))
            && oriented_end
                .replace('$', "")
                .eq_ignore_ascii_case(&end.replace('$', ""));
        let (use_start, use_end) = if same_orient {
            (start.to_string(), end.to_string())
        } else {
            (oriented_start, oriented_end)
        };
        let written_start = CellReference::parse(sheet.clone(), &use_start)
            .map_err(|err| ToolkitError::new("invalid_input", err.message))?;
        let written_end = CellReference::parse(None, &use_end)
            .map_err(|err| ToolkitError::new("invalid_input", err.message))?;
        CellReference::parse(sheet.clone(), &use_start.replace('$', ""))
            .map_err(|err| ToolkitError::new("invalid_input", err.message))?;
        CellReference::parse(None, &use_end.replace('$', ""))
            .map_err(|err| ToolkitError::new("invalid_input", err.message))?;
        let occ_qualified = occurrence
            .and_then(|o| o.get("qualified").and_then(|v| v.as_bool()))
            .unwrap_or(false);
        let sheet_for = binding_sheet_for_expr(&sheet, occ_qualified, at_sheet);
        // Prefer $ from the caller's (or remapped) address text; else occurrence.
        let start_abs = if use_start.contains('$') {
            (written_start.absolute_row, written_start.absolute_column)
        } else if let Some(occ) = occurrence {
            let anchors = &occ["anchors"]["start"];
            (
                anchors
                    .get("row_absolute")
                    .and_then(|v| v.as_bool())
                    .unwrap_or(false),
                anchors
                    .get("column_absolute")
                    .and_then(|v| v.as_bool())
                    .unwrap_or(false),
            )
        } else {
            (false, false)
        };
        let end_abs = if use_end.contains('$') {
            (written_end.absolute_row, written_end.absolute_column)
        } else if let Some(occ) = occurrence {
            let anchors = &occ["anchors"]["end"];
            (
                anchors
                    .get("row_absolute")
                    .and_then(|v| v.as_bool())
                    .unwrap_or(false),
                anchors
                    .get("column_absolute")
                    .and_then(|v| v.as_bool())
                    .unwrap_or(false),
            )
        } else {
            (false, false)
        };
        let start_addr = fold_endpoint_with_anchors(
            &use_start.replace('$', ""),
            Some(&json!({
                "row_absolute": start_abs.0,
                "column_absolute": start_abs.1,
            })),
        );
        let end_addr = fold_endpoint_with_anchors(
            &use_end.replace('$', ""),
            Some(&json!({
                "row_absolute": end_abs.0,
                "column_absolute": end_abs.1,
            })),
        );
        return Ok(Expr::Range(sheet_for, start_addr, end_addr));
    }
    let bare = CellReference::parse(sheet.clone(), &address.replace('$', ""))
        .map_err(|err| ToolkitError::new("invalid_input", err.message))?;
    let written = CellReference::parse(sheet.clone(), &address)
        .map_err(|err| ToolkitError::new("invalid_input", err.message))?;
    let (row_abs, col_abs) = if address.contains('$') {
        (written.absolute_row, written.absolute_column)
    } else if let Some(occ) = occurrence {
        let anchors = &occ["anchors"];
        (
            anchors
                .get("row_absolute")
                .and_then(|v| v.as_bool())
                .unwrap_or(bare.absolute_row),
            anchors
                .get("column_absolute")
                .and_then(|v| v.as_bool())
                .unwrap_or(bare.absolute_column),
        )
    } else {
        (written.absolute_row, written.absolute_column)
    };
    let reference = CellReference {
        sheet: sheet.clone(),
        row: bare.row,
        column: bare.column,
        absolute_row: row_abs,
        absolute_column: col_abs,
    };
    let occ_qualified = occurrence
        .and_then(|o| o.get("qualified").and_then(|v| v.as_bool()))
        .unwrap_or(false);
    let sheet_for = binding_sheet_for_expr(&sheet, occ_qualified, at_sheet);
    let mut addr = String::new();
    if reference.absolute_column {
        addr.push('$');
    }
    let base = encode_ref(reference.column as usize, reference.row as usize);
    let split = base.find(|c: char| c.is_ascii_digit()).unwrap();
    addr.push_str(&base[..split]);
    if reference.absolute_row {
        addr.push('$');
    }
    addr.push_str(&base[split..]);
    Ok(Expr::Ref(sheet_for, addr))
}

fn substitute(
    node: &CompNode,
    bindings: &BTreeMap<String, Json>,
    at_sheet: &str,
    rewrites: bool,
    occurrence_index: &mut HashMap<String, usize>,
) -> Result<Expr, ToolkitError> {
    match node {
        CompNode::Input(name) => {
            if let Some(rest) = name.strip_prefix("__fold_consume__:") {
                // Advance at the fold's position so refs before the fold keep
                // their own occurrence metadata; refs after see the post-fold
                // cursor. Marker form: names|__range__:...
                let (names_part, range_part) = rest.split_once('|').ok_or_else(|| {
                    ToolkitError::new("invalid_expression", "malformed fold_consume marker")
                })?;
                for n in names_part.split(',').filter(|n| !n.is_empty()) {
                    let next = occurrence_index.get(n).copied().unwrap_or(0) + 1;
                    occurrence_index.insert(n.to_string(), next);
                }
                return substitute(
                    &CompNode::Input(range_part.to_string()),
                    bindings,
                    at_sheet,
                    rewrites,
                    occurrence_index,
                );
            }
            if let Some(rest) = name.strip_prefix("__range__:") {
                return parse_folded_range_marker(rest);
            }
            let binding = bindings.get(name).ok_or_else(|| {
                ToolkitError::new("invalid_input", format!("unbound input {name}"))
            })?;
            if let Some(arr) = binding.as_array() {
                let index = *occurrence_index.get(name).unwrap_or(&0);
                let item = arr.get(index).or_else(|| arr.last()).ok_or_else(|| {
                    ToolkitError::new("invalid_input", format!("unbound input {name}"))
                })?;
                occurrence_index.insert(name.clone(), index + 1);
                if let (Some(text), Some(occ)) = (item.get("binding"), item.get("occurrence")) {
                    return binding_to_expr(text, at_sheet, Some(occ));
                }
                return binding_to_expr(item, at_sheet, None);
            }
            binding_to_expr(binding, at_sheet, None)
        }
        CompNode::Literal(PrimitiveValue::Scalar(Value::Number(n))) => {
            Ok(Expr::Number(*n, format!("{n}")))
        }
        CompNode::Literal(PrimitiveValue::Scalar(Value::Bool(b))) => Ok(Expr::Bool(*b)),
        CompNode::Literal(PrimitiveValue::Scalar(Value::Text(t))) => Ok(Expr::Text(t.clone())),
        CompNode::Literal(PrimitiveValue::Scalar(Value::Error(e))) => Ok(Expr::Error(e.clone())),
        CompNode::Literal(PrimitiveValue::Scalar(Value::Blank)) => {
            Err(ToolkitError::new("unsupported_operation", "blank_literal"))
        }
        CompNode::Literal(_) => Err(ToolkitError::new(
            "unsupported_operation",
            "array native_value",
        )),
        CompNode::Omitted => Ok(Expr::Missing),
        CompNode::Call(name, args) => Ok(Expr::Call(
            name.clone(),
            args.iter()
                .map(|a| substitute(a, bindings, at_sheet, rewrites, occurrence_index))
                .collect::<Result<Vec<_>, _>>()?,
        )),
        CompNode::Binary(op, left, right) => {
            let l = substitute(left, bindings, at_sheet, rewrites, occurrence_index)?;
            let r = substitute(right, bindings, at_sheet, rewrites, occurrence_index)?;
            if rewrites && op == "-" && matches!(&l, Expr::Number(n, _) if *n == 0.0) {
                return Ok(Expr::Unary('-', Box::new(r)));
            }
            Ok(Expr::Binary(op.clone(), Box::new(l), Box::new(r)))
        }
    }
}

/// Render one composition into a worksheet formula for `sheet`.
pub fn render(
    composition: &Json,
    bindings: &Json,
    sheet: &str,
    extraction: Option<&Json>,
) -> Result<String, ToolkitError> {
    render_at(composition, bindings, sheet, extraction, None)
}

fn collect_input_ref_counts(node: &CompNode, counts: &mut BTreeMap<String, usize>) {
    match node {
        CompNode::Input(name) => {
            *counts.entry(name.clone()).or_insert(0) += 1;
        }
        CompNode::Call(_, args) => {
            for arg in args {
                collect_input_ref_counts(arg, counts);
            }
        }
        CompNode::Binary(_, left, right) => {
            collect_input_ref_counts(left, counts);
            collect_input_ref_counts(right, counts);
        }
        CompNode::Literal(_) | CompNode::Omitted => {}
    }
}

fn member_source<'a>(
    root: &CompNode,
    composition: &'a Json,
    extraction: Option<&'a Json>,
    destination: Option<&'a str>,
) -> Result<Option<&'a str>, ToolkitError> {
    let Some(record) = extraction.filter(|e| e["form"] == "set") else {
        return Ok(destination);
    };
    // Prefer explicit source_cell stamped at extract time.
    if let Some(explicit) = composition.get("source_cell").and_then(|v| v.as_str())
        && !explicit.is_empty()
    {
        return Ok(Some(explicit));
    }
    let members = record["intermediates"].as_array().into_iter().flatten();
    let matches: Vec<&str> = if members
        .clone()
        .any(|m| m.get("member_expression").is_some())
    {
        members
            .filter(|item| item.get("member_expression") == composition.get("expression"))
            .filter_map(|item| item["cell"].as_str())
            .collect()
    } else {
        // Older extraction records identify a member by its input multiplicities.
        let mut wanted = BTreeMap::new();
        collect_input_ref_counts(root, &mut wanted);
        let mut observed: BTreeMap<&str, BTreeMap<String, usize>> = BTreeMap::new();
        let inputs = record["inputs"]
            .as_object()
            .into_iter()
            .flatten()
            .map(|(name, meta)| (name.as_str(), meta));
        let intermediates = members.filter_map(|m| Some((m["name"].as_str()?, m)));
        for (name, meta) in inputs.chain(intermediates) {
            for occurrence in meta["occurrences"].as_array().into_iter().flatten() {
                if let Some(at) = occurrence["at"].as_str() {
                    *observed
                        .entry(at)
                        .or_default()
                        .entry(name.to_owned())
                        .or_default() += 1;
                }
            }
        }
        observed
            .into_iter()
            .filter_map(|(at, counts)| (counts == wanted).then_some(at))
            .collect()
    };
    match matches.as_slice() {
        [] => Ok(destination),
        [cell] => Ok(Some(*cell)),
        _ if destination.is_some_and(|dest| matches.contains(&dest)) => Ok(destination),
        _ => Err(ToolkitError::new(
            "invalid_input",
            "ambiguous set member source",
        )),
    }
}

fn render_at(
    composition: &Json,
    bindings: &Json,
    sheet: &str,
    extraction: Option<&Json>,
    at_cell: Option<&str>,
) -> Result<String, ToolkitError> {
    // Spec D3: form and shape refusals before any formula text.
    check_binding_shapes(bindings, extraction)?;
    let root = comp_from_dict(composition)?;
    // Authored compositions skip extract-time profile checks; refuse here so
    // place cannot emit formulas whose worksheet results diverge.
    assert_placeable_profiles(&root, &input_kinds_from_extraction(extraction))?;
    let mut occurrence_index = HashMap::new();
    let source = member_source(&root, composition, extraction, at_cell)?;
    let folded = if let Some(extraction) = extraction {
        fold_flattened(&root, extraction, bindings, sheet, source)
    } else {
        root
    };
    let merged = merge_bindings(bindings, extraction, source, sheet);
    let merged_json = Json::Object(merged.iter().map(|(k, v)| (k.clone(), v.clone())).collect());
    check_binding_shapes(&merged_json, extraction)?;
    let rewrites = extraction
        .and_then(|e| e.get("rewrites"))
        .and_then(|v| v.as_array())
        .is_some_and(|a| !a.is_empty());
    let tree = substitute(&folded, &merged, sheet, rewrites, &mut occurrence_index)?;
    Ok(format!("={}", render_expr(&tree, 0, 0)?))
}

/// Place a composition into `result` (Sheet!A1 or Sheet!A1:B9).
pub fn place(
    composition: &Json,
    bindings: &Json,
    result: &str,
    extraction: Option<&Json>,
) -> Result<Vec<Json>, ToolkitError> {
    if composition.get("form").and_then(|v| v.as_str()) == Some("set") {
        return Err(ToolkitError::new(
            "invalid_input",
            "place each set member with place(member, ...)",
        ));
    }
    let (sheet, start, end) = parse_result(result)?;
    let (c1, r1) =
        decode_ref(&start).map_err(|_| ToolkitError::new("invalid_reference", &start))?;
    let (c2, r2) = decode_ref(&end).map_err(|_| ToolkitError::new("invalid_reference", &end))?;
    let (r_lo, r_hi) = if r1 <= r2 { (r1, r2) } else { (r2, r1) };
    let (c_lo, c_hi) = if c1 <= c2 { (c1, c2) } else { (c2, c1) };
    let mut edits = Vec::new();
    let anchor = format!("{sheet}!{}", encode_ref(c_lo, r_lo));
    let base_formula = render_at(composition, bindings, &sheet, extraction, Some(&anchor))?;
    for row in r_lo..=r_hi {
        for col in c_lo..=c_hi {
            let dr = row as i32 - r_lo as i32;
            let dc = col as i32 - c_lo as i32;
            let address = encode_ref(col, row);
            let formula = if dr == 0 && dc == 0 {
                base_formula.clone()
            } else {
                toolkit::copy_formula(&base_formula, dr, dc)?
            };
            edits.push(json!({
                "sheet": sheet,
                "address": address,
                "formula": formula,
            }));
        }
    }
    Ok(edits)
}

fn parse_result(result: &str) -> Result<(String, String, String), ToolkitError> {
    let (sheet, rest) = split_sheet_address(result.trim())
        .map_err(|_| ToolkitError::new("invalid_input", "3D result references are not allowed"))?;
    let Some(sheet) = sheet else {
        return Err(ToolkitError::new(
            "invalid_input",
            "result must be Sheet!A1 or Sheet!A1:B9",
        ));
    };
    let (start, end) = if let Some((a, b)) = rest.split_once(':') {
        (a, b)
    } else {
        (rest.as_str(), rest.as_str())
    };
    if start.contains('!') || end.contains('!') {
        return Err(ToolkitError::new(
            "invalid_input",
            "3D result references are not allowed",
        ));
    }
    CellReference::parse(Some(sheet.clone()), &start.replace('$', ""))
        .map_err(|err| ToolkitError::new("invalid_input", err.message))?;
    CellReference::parse(Some(sheet.clone()), &end.replace('$', ""))
        .map_err(|err| ToolkitError::new("invalid_input", err.message))?;
    Ok((
        sheet,
        start.replace('$', "").to_uppercase(),
        end.replace('$', "").to_uppercase(),
    ))
}

/// Number-by-value formula equality under parse/render normalisation.
pub fn formulas_equal_under_n(left: &str, right: &str) -> Result<bool, ToolkitError> {
    let a = FormulaExpression::parse(left)?;
    let b = FormulaExpression::parse(right)?;
    let a = FormulaExpression::parse(&format!("={}", render_expr(&a.inner, 0, 0)?))?;
    let b = FormulaExpression::parse(&format!("={}", render_expr(&b.inner, 0, 0)?))?;
    Ok(expr_equal_under_n(&a.inner, &b.inner))
}

fn expr_equal_under_n(left: &Expr, right: &Expr) -> bool {
    match (left, right) {
        (Expr::Number(a, _), Expr::Number(b, _)) => a == b,
        (Expr::Text(a), Expr::Text(b)) => a == b,
        (Expr::Bool(a), Expr::Bool(b)) => a == b,
        (Expr::Error(a), Expr::Error(b)) => a == b,
        (Expr::Missing, Expr::Missing) => true,
        (Expr::Ref(sa, aa), Expr::Ref(sb, ab)) => sa == sb && aa == ab,
        (Expr::Range(sa, a1, a2), Expr::Range(sb, b1, b2)) => sa == sb && a1 == b1 && a2 == b2,
        (Expr::Unary(oa, a), Expr::Unary(ob, b)) => oa == ob && expr_equal_under_n(a, b),
        (Expr::Binary(oa, a1, a2), Expr::Binary(ob, b1, b2)) => {
            oa == ob && expr_equal_under_n(a1, b1) && expr_equal_under_n(a2, b2)
        }
        (Expr::Call(na, aa), Expr::Call(nb, bb)) => {
            na == nb
                && aa.len() == bb.len()
                && aa.iter().zip(bb).all(|(a, b)| expr_equal_under_n(a, b))
        }
        // Reference intersection and union: operands compared in order.
        (Expr::Intersect(a1, a2), Expr::Intersect(b1, b2)) => {
            expr_equal_under_n(a1, b1) && expr_equal_under_n(a2, b2)
        }
        (Expr::Union(aa), Expr::Union(bb)) => {
            aa.len() == bb.len() && aa.iter().zip(bb).all(|(a, b)| expr_equal_under_n(a, b))
        }
        _ => false,
    }
}

pub fn count_nodes_in_composition(composition: &Json) -> Option<usize> {
    let Ok(node) = comp_from_dict(composition) else {
        return None;
    };
    Some(node.count_nodes())
}
