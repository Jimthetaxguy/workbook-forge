//! Fresh workbook package generation (authored export, not preservation).
use super::{
    CT, MAIN, MAX_PACKAGE, MAX_XML, PKG, Package, REL, Result, WB_TYPE, WS_TYPE, address, cell_xml,
    checked_report, coordinate, encode_checked, err, formula_cache, publish, validation,
    xml_escape,
};
use crate::toolkit::{self, CalculationReport, Style, WorkbookModel};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

fn rgb(color: &str) -> String {
    if color.len() == 6 {
        format!("FF{}", color.to_ascii_uppercase())
    } else {
        color.to_ascii_uppercase()
    }
}
fn style_table(model: &WorkbookModel) -> Result<(String, BTreeMap<String, usize>)> {
    let default = Style::default();
    let mut styles = vec![default.clone()];
    let mut ids = BTreeMap::from([(serde_json::to_string(&default).unwrap(), 0)]);
    let mut work = 512;
    for sheet in &model.sheets {
        for cell in sheet.cells.values() {
            if let Some(style) = &cell.style {
                let key = serde_json::to_string(style).unwrap();
                if let std::collections::btree_map::Entry::Vacant(entry) = ids.entry(key) {
                    work += entry.key().len() * 6 + 512;
                    if work > MAX_XML {
                        return Err(err("style XML work limit"));
                    }
                    entry.insert(styles.len());
                    styles.push(style.clone());
                }
            }
        }
    }
    let mut formats = String::new();
    let mut fonts = String::new();
    let mut fills = String::from(
        "<fill><patternFill patternType=\"none\"/></fill><fill><patternFill patternType=\"gray125\"/></fill>",
    );
    let mut xfs = String::new();
    let mut fill_count = 2;
    let mut format_count = 0;
    for (index, style) in styles.iter().enumerate() {
        fonts.push_str("<font><sz val=\"11\"/><name val=\"Arial\"/>");
        if style.bold == Some(true) {
            fonts.push_str("<b/>");
        }
        if let Some(color) = &style.font_color {
            fonts.push_str(&format!("<color rgb=\"{}\"/>", rgb(color)));
        }
        fonts.push_str("</font>");
        let fill = if let Some(color) = &style.fill_color {
            let id = fill_count;
            fill_count += 1;
            fills.push_str(&format!("<fill><patternFill patternType=\"solid\"><fgColor rgb=\"{}\"/><bgColor indexed=\"64\"/></patternFill></fill>",rgb(color)));
            id
        } else {
            0
        };
        let format = if let Some(code) = &style.number_format {
            let id = 164 + index;
            format_count += 1;
            formats.push_str(&format!(
                "<numFmt numFmtId=\"{id}\" formatCode=\"{}\"/>",
                xml_escape(code)?
            ));
            id
        } else {
            0
        };
        xfs.push_str(&format!("<xf numFmtId=\"{format}\" fontId=\"{index}\" fillId=\"{fill}\" borderId=\"0\" xfId=\"0\" applyNumberFormat=\"1\" applyFont=\"1\" applyFill=\"1\""));
        if let Some(horizontal) = &style.horizontal {
            xfs.push_str(&format!(
                " applyAlignment=\"1\"><alignment horizontal=\"{horizontal}\"/></xf>"
            ));
        } else {
            xfs.push_str("/>");
        }
    }
    Ok((
        format!(
            "<?xml version=\"1.0\" encoding=\"UTF-8\"?><styleSheet xmlns=\"{MAIN}\"><numFmts count=\"{format_count}\">{formats}</numFmts><fonts count=\"{}\">{fonts}</fonts><fills count=\"{fill_count}\">{fills}</fills><borders count=\"1\"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count=\"1\"><xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\"/></cellStyleXfs><cellXfs count=\"{}\">{xfs}</cellXfs><cellStyles count=\"1\"><cellStyle name=\"Normal\" xfId=\"0\" builtinId=\"0\"/></cellStyles></styleSheet>",
            styles.len(),
            styles.len()
        ),
        ids,
    ))
}
pub(super) fn fresh(model: &WorkbookModel, report: &CalculationReport) -> Result<Package> {
    model.validate()?;
    checked_report(report)?;
    if model.sheets.is_empty() {
        return Err(err("at least one worksheet is required"));
    }
    let (mut parts, mut sheet_nodes, mut rel_nodes, mut type_nodes) =
        (BTreeMap::new(), String::new(), String::new(), String::new());
    let (styles, style_ids) = style_table(model)?;
    parts.insert("xl/styles.xml".into(), styles.into_bytes());
    for (index, sheet) in model.sheets.iter().enumerate() {
        let id = index + 1;
        let part = format!("xl/worksheets/sheet{id}.xml");
        sheet_nodes.push_str(&format!(
            "<sheet name=\"{}\" sheetId=\"{id}\" r:id=\"rId{id}\"/>",
            xml_escape(&sheet.name)?
        ));
        rel_nodes.push_str(&format!("<Relationship Id=\"rId{id}\" Type=\"{REL}/worksheet\" Target=\"worksheets/sheet{id}.xml\"/>"));
        type_nodes.push_str(&format!(
            "<Override PartName=\"/{part}\" ContentType=\"{WS_TYPE}\"/>"
        ));
        let mut xml =
            format!("<?xml version=\"1.0\" encoding=\"UTF-8\"?><worksheet xmlns=\"{MAIN}\">");
        if !sheet.column_widths.is_empty() {
            xml.push_str("<cols>");
            let mut widths = sheet
                .column_widths
                .iter()
                .map(|(c, w)| Ok((coordinate(&format!("{c}1"))?.0, w)))
                .collect::<Result<Vec<_>>>()?;
            widths.sort_by_key(|(c, _)| *c);
            for (column, width) in widths {
                xml.push_str(&format!(
                    "<col min=\"{column}\" max=\"{column}\" width=\"{width}\" customWidth=\"1\"/>"
                ));
            }
            xml.push_str("</cols>");
        }
        xml.push_str("<sheetData>");
        let mut cells = sheet
            .cells
            .iter()
            .map(|(a, c)| Ok((coordinate(a)?, a, c)))
            .collect::<Result<Vec<_>>>()?;
        cells.sort_by_key(|((c, r), _, _)| (*r, *c));
        let mut row = 0;
        for ((_, r), reference, cell) in cells {
            if cell.blocked_reason.is_some() {
                return Err(err("fresh export cannot invent preserved-only content"));
            }
            if r != row {
                if row != 0 {
                    xml.push_str("</row>");
                }
                xml.push_str(&format!("<row r=\"{r}\">"));
                row = r;
            }
            let cache = if cell.formula.is_some() {
                formula_cache(report, &sheet.name, reference)?
            } else {
                None
            };
            let style = style_ids
                .get(
                    &serde_json::to_string(cell.style.as_ref().unwrap_or(&Style::default()))
                        .unwrap(),
                )
                .copied();
            xml.push_str(&cell_xml(reference, cell, cache.as_ref(), None, style, "")?);
            if xml.len() > MAX_XML {
                return Err(err("worksheet XML exceeds 256 MiB"));
            }
        }
        if row != 0 {
            xml.push_str("</row>");
        }
        xml.push_str("</sheetData>");
        let bindings: Vec<_> = model
            .inputs
            .values()
            .filter(|b| b.sheet.eq_ignore_ascii_case(&sheet.name))
            .collect();
        if !bindings.is_empty() {
            xml.push_str(&format!("<dataValidations count=\"{}\">", bindings.len()));
            for binding in bindings {
                let (c, r) = coordinate(&binding.address)?;
                xml.push_str(&format!("<dataValidation type=\"custom\" allowBlank=\"{}\" showErrorMessage=\"1\" errorStyle=\"stop\" sqref=\"{}\"><formula1>{}</formula1></dataValidation>",u8::from(!binding.required),address(c,r),xml_escape(&validation(binding)?)?));
                if xml.len() > MAX_XML {
                    return Err(err("validation XML exceeds 256 MiB"));
                }
            }
            xml.push_str("</dataValidations>");
        }
        xml.push_str("</worksheet>");
        parts.insert(part, xml.into_bytes());
        if parts.values().map(Vec::len).sum::<usize>() > MAX_PACKAGE {
            return Err(err("output package exceeds 128 MiB"));
        }
    }
    parts.insert("xl/workbook.xml".into(),format!("<?xml version=\"1.0\" encoding=\"UTF-8\"?><workbook xmlns=\"{MAIN}\" xmlns:r=\"{REL}\"><workbookPr date1904=\"0\"/><sheets>{sheet_nodes}</sheets><calcPr calcMode=\"auto\" fullCalcOnLoad=\"1\" forceFullCalc=\"1\"/></workbook>").into_bytes());
    parts.insert("xl/_rels/workbook.xml.rels".into(),format!("<?xml version=\"1.0\" encoding=\"UTF-8\"?><Relationships xmlns=\"{PKG}\">{rel_nodes}<Relationship Id=\"styles\" Type=\"{REL}/styles\" Target=\"styles.xml\"/></Relationships>").into_bytes());
    parts.insert("_rels/.rels".into(),format!("<?xml version=\"1.0\" encoding=\"UTF-8\"?><Relationships xmlns=\"{PKG}\"><Relationship Id=\"rId1\" Type=\"{REL}/officeDocument\" Target=\"xl/workbook.xml\"/></Relationships>").into_bytes());
    parts.insert("[Content_Types].xml".into(),format!("<?xml version=\"1.0\" encoding=\"UTF-8\"?><Types xmlns=\"{CT}\"><Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/><Override PartName=\"/xl/workbook.xml\" ContentType=\"{WB_TYPE}\"/>{type_nodes}<Override PartName=\"/xl/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml\"/></Types>").into_bytes());
    Ok(Package { parts })
}
/// Calculate `model` and write a new `.xlsx` package built by `fresh`.
///
/// This does not preserve imported OOXML. That path is `ImportedWorkbook::export`.
pub fn export_xlsx(model: &WorkbookModel, path: impl AsRef<Path>) -> Result<PathBuf> {
    let report = toolkit::calculate(model, 1);
    publish(&fresh(model, &report)?, path.as_ref())
}

/// Generate a new `.xlsx` package entirely in memory.
pub fn export_xlsx_bytes(model: &WorkbookModel) -> Result<Vec<u8>> {
    let report = toolkit::calculate(model, 1);
    encode_checked(&fresh(model, &report)?)
}
