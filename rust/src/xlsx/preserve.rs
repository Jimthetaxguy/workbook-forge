//! Preservation-aware surgical patch export against an imported baseline.
use super::{
    CT, MAIN, MAX_XML, PKG, Package, REL, Result, address, attr, boolean, bounds, cell_xml,
    checked_report, coordinate, err, formula_cache, integer, rel_part, resolve, validation,
    xml_escape,
};
use crate::toolkit::{CalculationReport, Cell, CellValue, WorkbookModel};
use crate::xml_patterns::{Node, Xml};
use std::collections::{BTreeMap, BTreeSet};

fn replace_spans(bytes: &[u8], mut patches: Vec<(usize, usize, Vec<u8>)>) -> Result<Vec<u8>> {
    // A zero-width insertion and a replacement can start at the same offset
    // (a new row placed just before a row that is rewritten). Ordering by
    // `(start, end)` writes the insertion first, so it lands before the
    // rewritten span instead of being reported as an overlap.
    patches.sort_by_key(|p| (p.0, p.1));
    let mut out = Vec::new();
    let mut cursor = 0;
    for (start, end, replacement) in patches {
        if start < cursor || end < start || end > bytes.len() {
            return Err(err("overlapping or invalid XML patches"));
        }
        out.extend_from_slice(&bytes[cursor..start]);
        out.extend(replacement);
        cursor = end;
        if out.len() > MAX_XML {
            return Err(err("patched XML exceeds 256 MiB"));
        }
    }
    out.extend_from_slice(&bytes[cursor..]);
    if out.len() > MAX_XML {
        return Err(err("patched XML exceeds 256 MiB"));
    }
    Ok(out)
}
fn verify_validation(xml: &Xml, model: &WorkbookModel, sheet: &str) -> Result<()> {
    for binding in model
        .inputs
        .values()
        .filter(|b| b.sheet.eq_ignore_ascii_case(sheet))
    {
        let (c, r) = coordinate(&binding.address)?;
        let mut matching = Vec::new();
        for node in xml
            .child(xml.root(MAIN, "worksheet")?, "dataValidations")
            .into_iter()
            .flat_map(|n| xml.children(n, MAIN, "dataValidation"))
        {
            for reference in attr(node, "sqref")?.split_whitespace() {
                let (c1, r1, c2, r2) = bounds(reference)?;
                if c >= c1 && c <= c2 && r >= r1 && r <= r2 {
                    matching.push(node);
                    break;
                }
            }
        }
        let valid = if matching.len() == 1 {
            let node = matching[0];
            node.attrs.get("type").is_some_and(|s| s == "custom")
                && node.attrs.get("errorStyle").is_none_or(|s| s == "stop")
                && boolean(
                    node.attrs
                        .get("showErrorMessage")
                        .map(String::as_str)
                        .unwrap_or("0"),
                )?
                && boolean(
                    node.attrs
                        .get("allowBlank")
                        .map(String::as_str)
                        .unwrap_or("0"),
                )? != binding.required
                && xml.child(node, "formula1").is_some_and(|f| {
                    f.text.trim().trim_start_matches('=') == validation(binding).unwrap_or_default()
                })
        } else {
            false
        };
        if !valid {
            return Err(err(format!(
                "input validation mismatch at {sheet}!{}; imported validation changes are unsupported",
                binding.address
            )));
        }
    }
    Ok(())
}
fn recalc(package: &mut Package, workbook_part: &str) -> Result<()> {
    let rel_path = rel_part(workbook_part);
    let rel_xml = Xml::parse(package.get(&rel_path)?)?;
    let mut rel_patches = Vec::new();
    let mut removed = BTreeSet::new();
    for node in rel_xml.children(rel_xml.root(PKG, "Relationships")?, PKG, "Relationship") {
        if node
            .attrs
            .get("Type")
            .is_some_and(|s| s == &format!("{REL}/calcChain"))
        {
            if node
                .attrs
                .get("TargetMode")
                .is_some_and(|s| s == "External")
            {
                return Err(err("external calculation chain"));
            }
            removed.insert(resolve(workbook_part, attr(node, "Target")?)?);
            rel_patches.push((node.start, node.end, Vec::new()));
        }
    }
    if !rel_patches.is_empty() {
        package
            .parts
            .insert(rel_path, replace_spans(&rel_xml.bytes, rel_patches)?);
        let types = Xml::parse(package.get("[Content_Types].xml")?)?;
        let patches = types
            .children(types.root(CT, "Types")?, CT, "Override")
            .filter(|n| {
                n.attrs
                    .get("PartName")
                    .is_some_and(|s| removed.contains(s.trim_start_matches('/')))
            })
            .map(|n| (n.start, n.end, Vec::new()))
            .collect();
        package.parts.insert(
            "[Content_Types].xml".into(),
            replace_spans(&types.bytes, patches)?,
        );
        for part in removed {
            package.parts.remove(&part);
        }
    }
    let xml = Xml::parse(package.get(workbook_part)?)?;
    let root = xml.root(MAIN, "workbook")?;
    let prefix = root
        .name
        .rsplit_once(':')
        .map(|(p, _)| format!("{p}:"))
        .unwrap_or_default();
    let node = xml.child(root, "calcPr");
    let mut attrs = node.map(|n| n.attrs.clone()).unwrap_or_default();
    attrs.insert("calcMode".into(), "auto".into());
    attrs.insert("fullCalcOnLoad".into(), "1".into());
    attrs.insert("forceFullCalc".into(), "1".into());
    let attributes = attrs
        .iter()
        .filter(|(k, _)| !k.starts_with('{'))
        .map(|(k, v)| Ok(format!(" {k}=\"{}\"", xml_escape(v)?)))
        .collect::<Result<Vec<_>>>()?
        .join("");
    let replacement = format!("<{prefix}calcPr{attributes}/>").into_bytes();
    let patch = if let Some(node) = node {
        (node.start, node.end, replacement)
    } else {
        let trailing = [
            "oleSize",
            "customWorkbookViews",
            "pivotCaches",
            "smartTagPr",
            "smartTagTypes",
            "webPublishing",
            "fileRecoveryPr",
            "webPublishObjects",
            "extLst",
        ];
        let offset = root
            .children
            .iter()
            .map(|id| &xml.nodes[*id])
            .find(|n| n.ns == MAIN && trailing.contains(&n.local.as_str()))
            .map(|n| n.start)
            .unwrap_or(root.close_start);
        (offset, offset, replacement)
    };
    package.parts.insert(
        workbook_part.into(),
        replace_spans(&xml.bytes, vec![patch])?,
    );
    Ok(())
}
/// `prefix:` of a qualified element name, or the empty string.
fn element_prefix(node: &Node) -> String {
    node.name
        .rsplit_once(':')
        .map(|(p, _)| format!("{p}:"))
        .unwrap_or_default()
}
/// The start tag of `node` (`<row r="1" spans="1:3">`), written as an open
/// tag even when the element was self-closing (`<row r="1"/>`).
fn open_tag(xml: &Xml, node: &Node) -> Result<String> {
    let bytes = &xml.bytes[node.start..node.end];
    let mut quote = None;
    for (i, &b) in bytes.iter().enumerate() {
        match quote {
            Some(q) if b == q => quote = None,
            Some(_) => {}
            None if b == b'"' || b == b'\'' => quote = Some(b),
            None if b == b'>' => {
                let tag = std::str::from_utf8(&bytes[..=i])
                    .map_err(|_| err("only UTF-8 OOXML is supported"))?;
                return Ok(match tag.strip_suffix("/>") {
                    Some(open) => format!("{}>", open.trim_end()),
                    None => tag.to_string(),
                });
            }
            None => {}
        }
    }
    Err(err("unterminated XML start tag"))
}
/// Replace (or leave absent) one attribute's value inside a start tag.
fn set_tag_attribute(tag: &str, name: &str, value: &str) -> String {
    let bytes = tag.as_bytes();
    let mut at = 0;
    while let Some(found) = tag[at..].find(name) {
        let index = at + found;
        let after = index + name.len();
        let boundary = index > 0 && bytes[index - 1].is_ascii_whitespace();
        let rest = tag[after..].trim_start();
        if boundary && rest.starts_with('=') {
            let eq = tag.len() - rest.len();
            let value_part = tag[eq + 1..].trim_start();
            let quote_at = tag.len() - value_part.len();
            if let Some(quote) = value_part
                .chars()
                .next()
                .filter(|c| *c == '"' || *c == '\'')
                && let Some(close) = tag[quote_at + 1..].find(quote)
            {
                let close = quote_at + 1 + close;
                return format!("{}{value}{}", &tag[..quote_at + 1], &tag[close..]);
            }
        }
        at = after;
    }
    tag.to_string()
}
/// `min:max` over every `a:b` range in a row's `spans`.
fn parse_spans(spans: &str) -> Option<(u32, u32)> {
    let mut out: Option<(u32, u32)> = None;
    for part in spans.split_whitespace() {
        let (a, b) = part.split_once(':')?;
        let (a, b) = (a.parse().ok()?, b.parse().ok()?);
        out = Some(out.map_or((a, b), |(lo, hi): (u32, u32)| (lo.min(a), hi.max(b))));
    }
    out
}
/// Style index written on a cell inserted into an empty position: the row's
/// `s` when that row has `customFormat`, otherwise the `style` of the `col`
/// range that covers the column.
fn inherited_style(xml: &Xml, root: &Node, row: Option<&Node>, col: u32) -> Result<Option<usize>> {
    if let Some(row) = row
        && row
            .attrs
            .get("customFormat")
            .is_some_and(|v| boolean(v).unwrap_or(false))
        && let Some(s) = row.attrs.get("s")
    {
        return Ok(Some(integer(s)?));
    }
    for node in xml
        .child(root, "cols")
        .into_iter()
        .flat_map(|n| xml.children(n, MAIN, "col"))
    {
        let (min, max) = (integer(attr(node, "min")?)?, integer(attr(node, "max")?)?);
        if (min..=max).contains(&(col as usize))
            && let Some(style) = node.attrs.get("style")
        {
            return Ok(Some(integer(style)?));
        }
    }
    Ok(None)
}
/// Byte patches for one worksheet: changed source cells in place, and
/// inserted cells merged into their rows in column order (a missing `<row>`
/// is created in row order). A row that receives a cell is rewritten whole,
/// so its changed source cells are written inside it, its `spans` widen to
/// cover the new columns, and the `<dimension>` ref grows to cover them.
fn sheet_patches(
    xml: &Xml,
    root: &Node,
    data: &Node,
    replaced: &BTreeMap<String, String>,
    inserted: &BTreeMap<u32, BTreeMap<u32, (&String, &Cell)>>,
    sheet: &str,
    report: &CalculationReport,
) -> Result<Vec<(usize, usize, Vec<u8>)>> {
    let prefix = element_prefix(data);
    let rows: Vec<&Node> = xml.children(data, MAIN, "row").collect();
    let mut by_number: BTreeMap<u32, &Node> = BTreeMap::new();
    for row in &rows {
        let number = integer(attr(row, "r")?)?;
        by_number.entry(number as u32).or_insert(row);
    }
    let any_spans = rows.iter().any(|row| row.attrs.contains_key("spans"));
    let new_cell = |row: Option<&Node>, col: u32, reference: &str, cell: &Cell| -> Result<String> {
        let cache = if cell.formula.is_some() {
            formula_cache(report, sheet, reference)?
        } else {
            None
        };
        let style = inherited_style(xml, root, row, col)?;
        cell_xml(reference, cell, cache.as_ref(), None, style, &prefix)
    };
    let mut patches = Vec::new();
    let mut used = 0usize;
    for row in &rows {
        let number = integer(attr(row, "r")?)? as u32;
        let additions = inserted.get(&number).filter(|_| {
            by_number
                .get(&number)
                .is_some_and(|first| std::ptr::eq(*first, *row))
        });
        let Some(additions) = additions else {
            for node in xml.children(row, MAIN, "c") {
                if let Some(text) = replaced.get(attr(node, "r")?) {
                    used += 1;
                    patches.push((node.start, node.end, text.clone().into_bytes()));
                }
            }
            continue;
        };
        let mut pending = additions.iter().peekable();
        let mut body = String::new();
        let (mut lo, mut hi) = (u32::MAX, 0u32);
        for child in &row.children {
            let child = &xml.nodes[*child];
            if child.ns == MAIN && child.local == "c" {
                let reference = attr(child, "r")?;
                let (col, _) = coordinate(reference)?;
                while let Some(&(&new_col, &(new_ref, cell))) = pending.peek() {
                    if new_col >= col {
                        break;
                    }
                    body.push_str(&new_cell(Some(row), new_col, new_ref, cell)?);
                    pending.next();
                }
                (lo, hi) = (lo.min(col), hi.max(col));
                match replaced.get(reference) {
                    Some(text) => {
                        used += 1;
                        body.push_str(text);
                    }
                    None => body.push_str(
                        std::str::from_utf8(xml.raw(child))
                            .map_err(|_| err("only UTF-8 OOXML is supported"))?,
                    ),
                }
            } else {
                for (&new_col, &(new_ref, cell)) in pending.by_ref() {
                    body.push_str(&new_cell(Some(row), new_col, new_ref, cell)?);
                }
                body.push_str(
                    std::str::from_utf8(xml.raw(child))
                        .map_err(|_| err("only UTF-8 OOXML is supported"))?,
                );
            }
        }
        for (&new_col, &(new_ref, cell)) in pending {
            body.push_str(&new_cell(Some(row), new_col, new_ref, cell)?);
        }
        for &col in additions.keys() {
            (lo, hi) = (lo.min(col), hi.max(col));
        }
        let mut tag = open_tag(xml, row)?;
        if let Some((a, b)) = row.attrs.get("spans").and_then(|s| parse_spans(s)) {
            tag = set_tag_attribute(&tag, "spans", &format!("{}:{}", a.min(lo), b.max(hi)));
        }
        patches.push((
            row.start,
            row.end,
            format!("{tag}{body}</{}>", row.name).into_bytes(),
        ));
    }
    if used != replaced.len() {
        return Err(err("missing imported cell XML"));
    }
    // Rows that do not exist yet, each placed before the first row after it.
    let mut created: BTreeMap<usize, String> = BTreeMap::new();
    let self_closing = data.close_start == data.end;
    for (&number, additions) in inserted {
        if by_number.contains_key(&number) {
            continue;
        }
        let offset = rows
            .iter()
            .find(|row| {
                attr(row, "r")
                    .ok()
                    .and_then(|r| r.parse::<u32>().ok())
                    .is_some_and(|r| r > number)
            })
            .map(|row| row.start)
            .unwrap_or(data.close_start);
        let spans = if any_spans {
            let lo = additions.keys().next().copied().unwrap_or(1);
            let hi = additions.keys().last().copied().unwrap_or(1);
            format!(" spans=\"{lo}:{hi}\"")
        } else {
            String::new()
        };
        let mut text = format!("<{prefix}row r=\"{number}\"{spans}>");
        for (&col, &(reference, cell)) in additions {
            text.push_str(&new_cell(None, col, reference, cell)?);
        }
        text.push_str(&format!("</{prefix}row>"));
        created.entry(offset).or_default().push_str(&text);
    }
    if self_closing && !created.is_empty() {
        let rows_xml: String = created.into_values().collect();
        patches.push((
            data.start,
            data.end,
            format!("{}{rows_xml}</{}>", open_tag(xml, data)?, data.name).into_bytes(),
        ));
    } else {
        for (offset, text) in created {
            patches.push((offset, offset, text.into_bytes()));
        }
    }
    // Grow <dimension ref> to cover every inserted cell.
    if !inserted.is_empty()
        && let Some(dimension) = xml.child(root, "dimension")
        && let Some(reference) = dimension.attrs.get("ref")
    {
        let (mut c1, mut r1, mut c2, mut r2) = bounds(reference)?;
        for (&row, additions) in inserted {
            for &col in additions.keys() {
                (c1, r1, c2, r2) = (c1.min(col), r1.min(row), c2.max(col), r2.max(row));
            }
        }
        let grown = if (c1, r1) == (c2, r2) {
            address(c1, r1)
        } else {
            format!("{}:{}", address(c1, r1), address(c2, r2))
        };
        if grown != *reference {
            let tag = open_tag(xml, dimension)?;
            let tag = set_tag_attribute(&tag, "ref", &grown);
            let text = match dimension.close_start == dimension.end {
                true => format!("{}/>", tag.trim_end_matches('>')),
                false => format!(
                    "{tag}{}",
                    std::str::from_utf8(&xml.bytes[dimension.close_start..dimension.end])
                        .map_err(|_| err("only UTF-8 OOXML is supported"))?
                ),
            };
            patches.push((dimension.start, dimension.end, text.into_bytes()));
        }
    }
    Ok(patches)
}
pub(super) fn patch(
    package: &mut Package,
    original: &WorkbookModel,
    model: &WorkbookModel,
    report: &CalculationReport,
    workbook_part: &str,
    sheet_parts: &BTreeMap<String, String>,
    date1904: bool,
) -> Result<()> {
    checked_report(report)?;
    if original.inputs != model.inputs || original.sheets.len() != model.sheets.len() {
        return Err(err("imported structure/validation edits are unsupported"));
    }
    for (before, after) in original.sheets.iter().zip(&model.sheets) {
        if before.id != after.id
            || before.name != after.name
            || before.column_widths != after.column_widths
        {
            return Err(err("imported layout edits are unsupported"));
        }
        let part = &sheet_parts[&after.name];
        let xml = Xml::parse(package.get(part)?)?;
        verify_validation(&xml, model, &after.name)?;
        let root = xml.root(MAIN, "worksheet")?;
        let data = xml
            .child(root, "sheetData")
            .ok_or_else(|| err("missing sheetData"))?;
        let cells: BTreeMap<_, _> = xml
            .children(data, MAIN, "row")
            .flat_map(|row| xml.children(row, MAIN, "c"))
            .map(|n| Ok((attr(n, "r")?.to_string(), n)))
            .collect::<Result<_>>()?;
        if let Some(missing) = before.cells.keys().find(|a| !after.cells.contains_key(*a)) {
            return Err(err(format!(
                "imported source cell {}!{missing} cannot be removed",
                after.name
            )));
        }
        // Rewritten XML for source cells whose content changed, by reference.
        let mut replaced: BTreeMap<String, String> = BTreeMap::new();
        // Cells the source did not hold: row -> column -> (reference, cell).
        let mut inserted: BTreeMap<u32, BTreeMap<u32, (&String, &Cell)>> = BTreeMap::new();
        for (reference, cell) in &after.cells {
            let Some(old) = before.cells.get(reference) else {
                if cell.blocked_reason.is_some() {
                    return Err(err("cannot insert preserved-only cell"));
                }
                if cell.style.is_some() {
                    return Err(err("imported style edits are unsupported"));
                }
                // A new cell with no content is absent on disk (see
                // docs/specs/univer-spike.md, "Absent, blank and cleared").
                if cell.formula.is_none() && cell.value == CellValue::Blank {
                    continue;
                }
                if date1904 && cell.formula.is_some() {
                    return Err(err("1904 formula edits/caches are unsupported"));
                }
                let (col, row) = coordinate(reference)?;
                inserted
                    .entry(row)
                    .or_default()
                    .insert(col, (reference, cell));
                continue;
            };
            if old.style != cell.style {
                return Err(err("imported style edits are unsupported"));
            }
            // CellValue enum equality separates types, but f64 equality erases
            // zero sign; use exact bits for numeric package-change detection.
            let same_value = match (&old.value, &cell.value) {
                (CellValue::Number(before), CellValue::Number(after)) => {
                    before.to_bits() == after.to_bits()
                }
                _ => old.value == cell.value,
            };
            let content_changed = !same_value || old.formula != cell.formula;
            let cache = if cell.formula.is_some() {
                formula_cache(report, &after.name, reference)?
            } else {
                None
            };
            if !content_changed && cache.is_none() {
                continue;
            }
            if old.blocked_reason.is_some() || cell.blocked_reason.is_some() {
                return Err(err("cannot change preserved-only cell"));
            }
            if date1904 && (cell.formula.is_some() || old.formula.is_some()) {
                return Err(err("1904 formula edits/caches are unsupported"));
            }
            let node = cells
                .get(reference)
                .ok_or_else(|| err("missing imported cell XML"))?;
            replaced.insert(
                reference.clone(),
                cell_xml(
                    reference,
                    cell,
                    cache.as_ref(),
                    Some((&xml, node)),
                    None,
                    "",
                )?,
            );
        }
        let patches = sheet_patches(&xml, root, data, &replaced, &inserted, &after.name, report)?;
        if !patches.is_empty() {
            package
                .parts
                .insert(part.clone(), replace_spans(&xml.bytes, patches)?);
        }
    }
    recalc(package, workbook_part)?;
    Ok(())
}
