//! Independent, bounded OOXML workbook import and preservation-aware export.
//!
//! ZIP/XML crates supply container primitives only. Workbook semantics, model
//! translation, styles, validation, and surgical cell patches are implemented
//! here. Imported packages retain an immutable byte baseline; no Python runs.
use crate::envelope::{Baseline, PreservationEnvelope, SourceIdentity, TextPreservation};
use crate::model::content_fingerprint;
use crate::toolkit::{
    self, CalculationReport, Cell, CellAddress, CellValue, Edit, InputBinding, Session, Sheet,
    Style, WorkbookModel,
};
use crate::xml_patterns::{Node, Xml};
#[path = "../xlsx_features.rs"]
mod features;
pub(crate) use features::FeatureGuard;

mod bytes;
mod generate;
mod preserve;
pub use bytes::link_new;
use bytes::{Package, encode_checked, publish};
#[cfg(test)]
use generate::fresh;
pub use generate::{export_xlsx, export_xlsx_bytes};
use preserve::patch;
use serde_json::{Value as Json, json};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicU64;
#[cfg(test)]
use std::sync::atomic::Ordering;

const MAIN: &str = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
const REL: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const PKG: &str = "http://schemas.openxmlformats.org/package/2006/relationships";
const CT: &str = "http://schemas.openxmlformats.org/package/2006/content-types";
const WB_TYPE: &str = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml";
const WS_TYPE: &str = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml";
// Lists, arrays in cells and nested arrays (Excel Beta, September 2026).
// Published: rich-value parts ([MS-XLSX] Rich Value Data, Rich Value
// Structure, Rich Value Array: a structure with `t="_array"`, items in
// rdarray.xml). Guessed: the cell's fallback value and how `vm` is wired.
// Shared with Python (`workbook_forge.workbook.in_cell_array_message` and
// `COMPAT_V3_*`).
const RICH_DATA_NS: &str = "http://schemas.microsoft.com/office/spreadsheetml/2017/richdata";
const RICH_ARRAY_TYPE: &str = "application/vnd.ms-excel.rdarray+xml";
const RICH_STRUCTURE_TYPE: &str = "application/vnd.ms-excel.rdrichvaluestructure+xml";
const COMPATIBILITY_VERSION_NS: &str =
    "http://schemas.microsoft.com/office/spreadsheetml/2024/workbookCompatibilityVersion";
pub const COMPAT_V3_CALCULATION: &str = "Compatibility Version 3 formula calculation is unsupported: Excel may calculate this workbook's formulas differently";
pub const COMPAT_V3_EDIT: &str =
    "formula edits in a Compatibility Version 3 workbook are unsupported";
pub fn in_cell_array_message(sheet: &str, address: &str) -> String {
    format!(
        "cell {address} on sheet '{sheet}' holds an Excel array in a cell (a list, an array or a nested array stored as a rich array value); in-cell arrays are not read, so the workbook is refused rather than the array replaced by its fallback value"
    )
}
/// True when the package stores rich arrays: a rich array part, or a rich
/// value structure of type `_array`. A cell with value metadata (`vm`) in
/// such a package may hold an array, so it is not read as its fallback. A
/// structure part that does not parse is left to the preserved parts.
fn holds_rich_arrays(package: &Package, types: &BTreeMap<String, String>) -> bool {
    types.iter().any(|(part, kind)| {
        let kind = kind.to_ascii_lowercase();
        if kind == RICH_ARRAY_TYPE {
            return true;
        }
        kind == RICH_STRUCTURE_TYPE
            && package
                .get(part)
                .ok()
                .and_then(|bytes| Xml::parse(bytes).ok())
                .is_some_and(|xml| {
                    xml.nodes.iter().any(|node| {
                        node.ns == RICH_DATA_NS
                            && node.local == "s"
                            && node.attrs.get("t").map(String::as_str) == Some("_array")
                    })
                })
    })
}
/// The workbook's Compatibility Version ([MS-XLSX] 2.6.260); 1 when unset.
fn compatibility_version(wb: &Xml, root: &Node) -> u32 {
    let mut version = 1;
    if let Some(list) = wb.child(root, "extLst") {
        for ext in wb.children(list, MAIN, "ext") {
            for node in wb.children(ext, COMPATIBILITY_VERSION_NS, "version") {
                if let Some(raw) = node.attrs.get("setVersion")
                    && !raw.is_empty()
                    && raw.len() <= 9
                    && raw.bytes().all(|b| b.is_ascii_digit())
                    && let Ok(value) = raw.parse::<u32>()
                {
                    version = version.max(value);
                }
            }
        }
    }
    version
}
const MAX_PACKAGE: usize = 128 * 1024 * 1024;
const MAX_COMPRESSED: usize = 130 * 1024 * 1024;
const MAX_XML: usize = 256 * 1024 * 1024;
// Python's MAX_CENTRAL_DIRECTORY_BYTES. Wave 6 raised only the XML part cap.
const MAX_CENTRAL_DIRECTORY: usize = 32 * 1024 * 1024;
const MAX_ENTRIES: usize = 10_000;
static TEMP_ID: AtomicU64 = AtomicU64::new(0);

#[derive(Debug)]
pub struct XlsxError(pub String);
impl std::fmt::Display for XlsxError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        self.0.fmt(f)
    }
}
impl std::error::Error for XlsxError {}
impl XlsxError {
    /// The refusal's typed code (docs/refusal-codes.md).
    ///
    /// A message that starts with a `token: ` prefix carries that code when
    /// `token` is a non-empty `[a-z0-9_]+` sequence. The shared phrase table
    /// classifies every other message. A message no rule matches is
    /// `xlsx_error`.
    ///
    /// [`toolkit::ToolkitError`] displays as `code: message`, so converting
    /// one into `XlsxError` keeps its code under this prefix rule, including
    /// toolkit codes that are absent from the catalog's `inherited` list.
    pub fn code(&self) -> &str {
        if let Some((code, _)) = self.0.split_once(": ")
            && !code.is_empty()
            && code
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b == b'_' || b.is_ascii_digit())
        {
            return code;
        }
        refusal_code(&self.0).unwrap_or("xlsx_error")
    }
}
impl From<std::io::Error> for XlsxError {
    fn from(e: std::io::Error) -> Self {
        Self(e.to_string())
    }
}
impl From<toolkit::ToolkitError> for XlsxError {
    fn from(e: toolkit::ToolkitError) -> Self {
        Self(e.to_string())
    }
}
/// The shared refusal-code table; `catalog/refusal-codes.json` holds the
/// same bytes (a Python test keeps them identical).
const REFUSAL_CODES: &str = include_str!("../refusal_codes.json");
static REFUSAL_RULES: std::sync::OnceLock<Vec<(String, Vec<String>)>> = std::sync::OnceLock::new();

/// Classify a refusal message with the shared table, as Python's
/// `workbook_forge.workbook.refusal_code` does. `None` when no rule matches.
pub fn refusal_code(message: &str) -> Option<&'static str> {
    let rules = REFUSAL_RULES.get_or_init(|| {
        let table: Json = serde_json::from_str(REFUSAL_CODES).unwrap_or(Json::Null);
        table["rules"]
            .as_array()
            .map(|rules| {
                rules
                    .iter()
                    .map(|rule| {
                        let code = rule["code"].as_str().unwrap_or("xlsx_error").to_string();
                        let phrases = rule["phrases"]
                            .as_array()
                            .map(|items| {
                                items
                                    .iter()
                                    .filter_map(Json::as_str)
                                    .map(str::to_lowercase)
                                    .collect()
                            })
                            .unwrap_or_default();
                        (code, phrases)
                    })
                    .collect()
            })
            .unwrap_or_default()
    });
    let folded = message.to_lowercase();
    rules
        .iter()
        .find(|(_, phrases)| {
            phrases
                .iter()
                .any(|phrase| folded.contains(phrase.as_str()))
        })
        .map(|(code, _)| code.as_str())
}
fn err(message: impl Into<String>) -> XlsxError {
    XlsxError(message.into())
}
type Result<T> = std::result::Result<T, XlsxError>;

/// Spec 03: `cell_text_utf16` — refuse before retaining oversized cell text.
fn refuse_oversized_cell_text(
    text: &str,
    sheet: Option<&str>,
    address: Option<&str>,
) -> Result<()> {
    let observed = text.encode_utf16().count();
    if observed <= crate::MAX_TEXT_LENGTH_UNITS {
        return Ok(());
    }
    let location = match (sheet, address) {
        (Some(sheet), Some(address)) => format!("{sheet}!{address}: "),
        _ => String::new(),
    };
    Err(err(format!(
        "resource_limit: {location}cell_text_utf16 exceeded: observed {observed} (limit {})",
        crate::MAX_TEXT_LENGTH_UNITS
    )))
}

fn attr<'a>(node: &'a Node, name: &str) -> Result<&'a str> {
    node.attrs
        .get(name)
        .map(String::as_str)
        .ok_or_else(|| err(format!("missing {name} on {}", node.name)))
}
/// Shared with Python (`workbook.POSITIONAL_CELLS_MESSAGE`); the refusal
/// table maps it to `positional_cells`.
pub const POSITIONAL_CELLS_MESSAGE: &str =
    "a worksheet row or cell has no r reference; rows and cells placed by position are not read";
/// A row's or cell's `r`, refused with the shared message when absent or empty.
fn positioned(node: &Node) -> Result<&str> {
    match node.attrs.get("r").map(String::as_str) {
        Some(reference) if !reference.is_empty() => Ok(reference),
        _ => Err(err(POSITIONAL_CELLS_MESSAGE)),
    }
}

/// Well-formedness check for every XML part at open. Parts the engine reads
/// are parsed again as UTF-8; a part stored as UTF-16 with a byte-order mark
/// (a synthetic Power Query `DataMashup` customXml item, shaped after the
/// published OOXML schema) is checked through its UTF-8 text and kept
/// byte-for-byte.
fn check_xml_part(data: &[u8]) -> Result<()> {
    let little = data.starts_with(&[0xFF, 0xFE]);
    if !little && !data.starts_with(&[0xFE, 0xFF]) {
        Xml::parse(data)?;
        return Ok(());
    }
    let (pairs, rest) = data[2..].as_chunks::<2>();
    if !rest.is_empty() {
        return Err(err("invalid UTF-16 XML part"));
    }
    let units: Vec<u16> = pairs
        .iter()
        .map(|&pair| {
            if little {
                u16::from_le_bytes(pair)
            } else {
                u16::from_be_bytes(pair)
            }
        })
        .collect();
    let text = String::from_utf16(&units).map_err(|_| err("invalid UTF-16 XML part"))?;
    // The declaration names UTF-16; the checked copy is UTF-8, so drop it.
    let text = match text.strip_prefix("<?xml") {
        Some(rest) => match rest.find("?>") {
            Some(end) => &rest[end + 2..],
            None => return Err(err("invalid UTF-16 XML part")),
        },
        None => text.as_str(),
    };
    Xml::parse(text.as_bytes())?;
    Ok(())
}

fn xml_escape(value: &str) -> Result<String> {
    if value.chars().any(|c| {
        !matches!(c, '\t' | '\r' | '\n') && (c < ' ' || matches!(c, '\u{fffe}' | '\u{ffff}'))
    }) {
        return Err(err("invalid XML text character"));
    }
    Ok(value
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&apos;"))
}
fn resolve(base: &str, target: &str) -> Result<String> {
    if target.is_empty() || target.contains(['\\', '%', ':', '?', '#']) {
        return Err(err("unsupported relationship target"));
    }
    let mut parts: Vec<&str> = if target.starts_with('/') {
        Vec::new()
    } else {
        base.rsplit_once('/')
            .map(|(p, _)| p.split('/').collect())
            .unwrap_or_default()
    };
    for part in target.split('/') {
        match part {
            "" | "." => {}
            ".." => {
                if parts.pop().is_none() {
                    return Err(err("relationship escapes package"));
                }
            }
            p => parts.push(p),
        }
    }
    Ok(parts.join("/"))
}
fn rel_part(part: &str) -> String {
    match part.rsplit_once('/') {
        Some((dir, name)) => format!("{dir}/_rels/{name}.rels"),
        None => format!("_rels/{part}.rels"),
    }
}
fn relationships(bytes: &[u8]) -> Result<BTreeMap<String, (String, String, bool)>> {
    let xml = Xml::parse(bytes)?;
    let root = xml.root(PKG, "Relationships")?;
    let mut result = BTreeMap::new();
    for node in xml.children(root, PKG, "Relationship") {
        let id = attr(node, "Id")?.to_string();
        if result
            .insert(
                id,
                (
                    attr(node, "Type")?.into(),
                    attr(node, "Target")?.into(),
                    node.attrs
                        .get("TargetMode")
                        .is_some_and(|s| s == "External"),
                ),
            )
            .is_some()
        {
            return Err(err("duplicate relationship ID"));
        }
    }
    Ok(result)
}

fn number(text: &str) -> Result<f64> {
    let value: f64 = text.parse().map_err(|_| err("invalid numeric value"))?;
    if !value.is_finite() {
        return Err(err("invalid numeric value: outside the binary64 range"));
    }
    Ok(value)
}
/// An index or count as OOXML writes one: ASCII digits only. `usize`'s own
/// parser also reads a leading `+`, which the Python reader refuses.
fn integer(text: &str) -> Result<usize> {
    if text.is_empty() || !text.bytes().all(|b| b.is_ascii_digit()) {
        return Err(err("invalid integer metadata"));
    }
    text.parse().map_err(|_| err("invalid integer metadata"))
}
fn boolean(text: &str) -> Result<bool> {
    match text {
        "1" | "true" => Ok(true),
        "0" | "false" => Ok(false),
        _ => Err(err("invalid Boolean metadata")),
    }
}
fn coordinate(address: &str) -> Result<(u32, u32)> {
    let cell = toolkit::CellReference::parse(None, address)?;
    Ok((cell.column, cell.row))
}
fn address(column: u32, row: u32) -> String {
    crate::encode_ref(column as usize, row as usize)
}
fn bounds(reference: &str) -> Result<(u32, u32, u32, u32)> {
    let (first, last) = reference.split_once(':').unwrap_or((reference, reference));
    let (c1, r1) = coordinate(first)?;
    let (c2, r2) = coordinate(last)?;
    if c1 > c2 || r1 > r2 {
        return Err(err("reversed result range"));
    }
    Ok((c1, r1, c2, r2))
}
fn block_range(sheet: &mut Sheet, reference: &str, reason: &str, work: &mut usize) -> Result<()> {
    let (c1, r1, c2, r2) = bounds(reference)?;
    *work = work.saturating_add(((c2 - c1 + 1) as usize).saturating_mul((r2 - r1 + 1) as usize));
    if *work > toolkit::MAX_WORKBOOK_CELLS {
        return Err(err(format!(
            "unsupported region expansion exceeds {} cells",
            toolkit::MAX_WORKBOOK_CELLS
        )));
    }
    for row in r1..=r2 {
        for col in c1..=c2 {
            let cell = sheet.cells.entry(address(col, row)).or_default();
            if cell.value != CellValue::Blank {
                cell.cached_value = Some(std::mem::take(&mut cell.value));
            }
            cell.blocked_reason = Some(reason.into());
        }
    }
    Ok(())
}
/// Read a string part run. Each run is decoded on its own: an escape never
/// spans two runs.
pub(crate) fn rich_text(xml: &Xml, node: &Node) -> String {
    let mut out = String::new();
    for child in &node.children {
        let child = &xml.nodes[*child];
        if child.ns != MAIN {
            continue;
        }
        if child.local == "t" {
            out.push_str(&decode_ooxml_escapes(&child.text));
        } else if child.local == "r"
            && let Some(text) = xml.child(child, "t")
        {
            out.push_str(&decode_ooxml_escapes(&text.text));
        }
    }
    out
}

// OOXML string parts write a character that XML 1.0 cannot hold as `_xHHHH_`
// (ECMA-376 part 1, 22.9.2.19 ST_Xstring). Excel also writes a carriage
// return that way, since an XML parser would fold it into a line feed. A
// literal `_xHHHH_` is written with its underscore escaped: `_x005F_xHHHH_`.

/// The character an `_xHHHH_` escape starting at `bytes[at]` stands for, if
/// one starts there.
fn ooxml_escape_at(bytes: &[u8], at: usize) -> Option<char> {
    let hex = bytes.get(at..at + 7)?;
    if hex[0] != b'_' || hex[1] != b'x' || hex[6] != b'_' {
        return None;
    }
    let digits = std::str::from_utf8(&hex[2..6]).ok()?;
    if !digits.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    char::from_u32(u32::from_str_radix(digits, 16).ok()?)
}

/// Replace each `_xHHHH_` with the character it stands for, in one pass from
/// the left, so `_x005F_x0041_` yields the literal `_x0041_`. An escape that
/// names a surrogate is left as written.
pub(crate) fn decode_ooxml_escapes(text: &str) -> String {
    if !text.contains("_x") {
        return text.to_string();
    }
    let bytes = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut at = 0;
    while at < bytes.len() {
        if let Some(decoded) = ooxml_escape_at(bytes, at) {
            out.push(decoded);
            at += 7;
            continue;
        }
        let rest = &text[at..];
        let next = rest.chars().next().unwrap();
        out.push(next);
        at += next.len_utf8();
    }
    out
}

/// Write text the way `decode_ooxml_escapes` reads it back unchanged.
/// Characters XML 1.0 cannot hold, and the carriage return, become
/// `_xHHHH_`; a literal `_xHHHH_` becomes `_x005F_xHHHH_`.
pub(crate) fn encode_ooxml_escapes(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut at = 0;
    while at < bytes.len() {
        if ooxml_escape_at(bytes, at).is_some() {
            // The leading underscore is what makes it an escape; spell it
            // out. The trailing underscore may begin the next escape-shaped
            // token, as in `_x005F_x0041_`, so it is left for the next pass.
            out.push_str("_x005F_");
            out.push_str(&text[at + 1..at + 6]);
            at += 6;
            continue;
        }
        let next = text[at..].chars().next().unwrap();
        let code = next as u32;
        if (code < 0x20 && !matches!(next, '\t' | '\n')) || matches!(code, 0xFFFE | 0xFFFF) {
            out.push_str(&format!("_x{code:04X}_"));
        } else {
            out.push(next);
        }
        at += next.len_utf8();
    }
    out
}

pub(crate) fn stored_value(xml: &Xml, node: &Node, strings: &[String]) -> Result<CellValue> {
    stored_value_at(xml, node, strings, None, None)
}

pub(crate) fn stored_value_at(
    xml: &Xml,
    node: &Node,
    strings: &[String],
    sheet: Option<&str>,
    address: Option<&str>,
) -> Result<CellValue> {
    let value = xml.child(node, "v").map(|v| v.text.as_str());
    match node.attrs.get("t").map(String::as_str).unwrap_or("n") {
        "inlineStr" => {
            let text = xml
                .child(node, "is")
                .map(|n| rich_text(xml, n))
                .unwrap_or_default();
            refuse_oversized_cell_text(&text, sheet, address)?;
            Ok(CellValue::Text(text))
        }
        "s" => match value.filter(|v| !v.is_empty()) {
            Some(v) => {
                let text = strings
                    .get(integer(v)?)
                    .ok_or_else(|| err("invalid shared string index"))?
                    .clone();
                refuse_oversized_cell_text(&text, sheet, address)?;
                Ok(CellValue::Text(text))
            }
            None => Ok(CellValue::Blank),
        },
        "str" | "d" => {
            let text = value.map(decode_ooxml_escapes);
            if let Some(ref body) = text {
                if node.attrs.get("t").map(String::as_str) == Some("str") {
                    refuse_oversized_cell_text(body, sheet, address)?;
                }
            }
            Ok(text.map(CellValue::Text).unwrap_or(CellValue::Blank))
        }
        "b" => match value {
            Some("1") => Ok(CellValue::Boolean(true)),
            Some("0") => Ok(CellValue::Boolean(false)),
            Some("") | None => Ok(CellValue::Blank),
            Some(_) => Err(err("invalid Boolean value")),
        },
        "e" => {
            let code = value.unwrap_or_default();
            if !SUPPORTED_ERRORS.contains(&code) {
                if NEWER_ERRORS.contains(&code) {
                    return Err(err(format!(
                        "unsupported_error_value: stored error value {code} is outside the supported error set ({})",
                        SUPPORTED_ERRORS.join(", ")
                    )));
                }
                return Err(err("invalid Excel error value"));
            }
            Ok(CellValue::Error {
                error: code.into(),
                message: None,
            })
        }
        "n" => Ok(match value {
            Some("") | None => CellValue::Blank,
            Some(v) => CellValue::Number(number(v)?),
        }),
        // ST_CellType has no other member. Reading the cell as blank would
        // drop its value without a refusal.
        _ => Err(err("invalid cell type")),
    }
}
fn parse_styles(package: &Package, types: &BTreeMap<String, String>) -> Result<Vec<Style>> {
    let candidates: Vec<_> = types
        .iter()
        .filter(|(_, kind)| kind.ends_with("spreadsheetml.styles+xml"))
        .map(|(part, _)| part)
        .collect();
    if candidates.len() > 1 {
        return Err(err("multiple style tables"));
    }
    let Some(part) = candidates.first() else {
        return Ok(Vec::new());
    };
    let xml = Xml::parse(package.get(part)?)?;
    let root = xml.root(MAIN, "styleSheet")?;
    // The built-in number formats that are the same in every language
    // (ECMA-376 part 1, 18.8.30). Ids 5 to 8, 23 to 36 and 41 to 44 depend on
    // the locale and are left out. python/workbook_forge/xlsx.py holds the
    // same table.
    let mut formats: BTreeMap<usize, String> = [
        (0, "General"),
        (1, "0"),
        (2, "0.00"),
        (3, "#,##0"),
        (4, "#,##0.00"),
        (9, "0%"),
        (10, "0.00%"),
        (11, "0.00E+00"),
        (12, "# ?/?"),
        (13, "# ??/??"),
        (14, "mm-dd-yy"),
        (15, "d-mmm-yy"),
        (16, "d-mmm"),
        (17, "mmm-yy"),
        (18, "h:mm AM/PM"),
        (19, "h:mm:ss AM/PM"),
        (20, "h:mm"),
        (21, "h:mm:ss"),
        (22, "m/d/yy h:mm"),
        (37, "#,##0 ;(#,##0)"),
        (38, "#,##0 ;[Red](#,##0)"),
        (39, "#,##0.00;(#,##0.00)"),
        (40, "#,##0.00;[Red](#,##0.00)"),
        (45, "mm:ss"),
        (46, "[h]:mm:ss"),
        (47, "mmss.0"),
        (48, "##0.0E+0"),
        (49, "@"),
    ]
    .into_iter()
    .map(|(id, s)| (id, s.into()))
    .collect();
    for node in xml
        .child(root, "numFmts")
        .into_iter()
        .flat_map(|n| xml.children(n, MAIN, "numFmt"))
    {
        formats.insert(
            integer(attr(node, "numFmtId")?)?,
            attr(node, "formatCode")?.into(),
        );
    }
    let fonts = xml
        .child(root, "fonts")
        .map(|n| xml.children(n, MAIN, "font").collect::<Vec<_>>())
        .unwrap_or_default();
    let fills = xml
        .child(root, "fills")
        .map(|n| xml.children(n, MAIN, "fill").collect::<Vec<_>>())
        .unwrap_or_default();
    let mut styles = Vec::new();
    if let Some(xfs) = xml.child(root, "cellXfs") {
        for xf in xml.children(xfs, MAIN, "xf") {
            let mut style = Style {
                number_format: formats
                    .get(&integer(
                        xf.attrs.get("numFmtId").map(String::as_str).unwrap_or("0"),
                    )?)
                    .cloned(),
                ..Style::default()
            };
            let font = fonts
                .get(integer(
                    xf.attrs.get("fontId").map(String::as_str).unwrap_or("0"),
                )?)
                .ok_or_else(|| err("style font index out of bounds"))?;
            if let Some(b) = xml.child(font, "b") {
                style.bold = Some(boolean(
                    b.attrs.get("val").map(String::as_str).unwrap_or("1"),
                )?);
            }
            style.font_color = xml
                .child(font, "color")
                .and_then(|c| c.attrs.get("rgb"))
                .cloned();
            let fill = fills
                .get(integer(
                    xf.attrs.get("fillId").map(String::as_str).unwrap_or("0"),
                )?)
                .ok_or_else(|| err("style fill index out of bounds"))?;
            if let Some(pattern) = xml.child(fill, "patternFill")
                && pattern
                    .attrs
                    .get("patternType")
                    .is_some_and(|s| s == "solid")
            {
                style.fill_color = xml
                    .child(pattern, "fgColor")
                    .and_then(|c| c.attrs.get("rgb"))
                    .cloned();
            }
            style.horizontal = xml
                .child(xf, "alignment")
                .and_then(|n| n.attrs.get("horizontal"))
                .filter(|s| matches!(s.as_str(), "left" | "center" | "right"))
                .cloned();
            styles.push(style);
        }
    }
    Ok(styles)
}
struct Decoded {
    model: WorkbookModel,
    workbook_part: String,
    sheet_parts: BTreeMap<String, String>,
    /// Sheet name -> merged ranges `(c1, r1, c2, r2)` from `<mergeCells>`.
    merged: BTreeMap<String, Vec<(u32, u32, u32, u32)>>,
    date1904: bool,
    /// The workbook's Compatibility Version (1 when unset). Version 3 or
    /// later: formulas are preserved, not calculated.
    compatibility_version: u32,
    capabilities: Json,
    /// Every `<sheet>` entry in workbook order (worksheets and chartsheets),
    /// the order `localSheetId` counts.
    sheet_entries: Vec<String>,
    /// Drop-down, pivot and chart rules (docs/xlsx-features.md).
    guard: FeatureGuard,
    /// Lowercased sheet name -> where an inserted cell inherits Text (@).
    text_layouts: BTreeMap<String, TextLayout>,
    /// Defined names, read-only and calculated (docs/defined-names.md).
    names: crate::DefinedNames,
}
/// Where a newly inserted cell inherits the Text (`@`) number format. An
/// inserted cell takes its row style when `customFormat` is set, otherwise
/// its column style: the first `<col>` range covering the column that carries
/// a style. Workbook Forge follows this rule; not checked against Excel.
/// `inherited_style` writes the same choice at export.
#[derive(Clone, Debug, Default)]
pub(crate) struct TextLayout {
    pub(crate) name: String,
    rows: BTreeMap<u32, bool>,
    columns: Vec<(u32, u32, bool)>,
}
impl TextLayout {
    fn is_text(&self, col: u32, row: u32) -> bool {
        if let Some(text) = self.rows.get(&row) {
            return *text;
        }
        self.columns
            .iter()
            .find(|(first, last, _)| (*first..=*last).contains(&col))
            .is_some_and(|(_, _, text)| *text)
    }
    pub(crate) fn public(&self) -> Json {
        json!({
            "text_columns": self.columns.iter().filter(|c| c.2).map(|c| [c.0, c.1]).collect::<Vec<_>>(),
            "text_rows": self.rows.iter().filter(|r| *r.1).map(|r| *r.0).collect::<Vec<_>>(),
            "general_rows": self.rows.iter().filter(|r| !*r.1).map(|r| *r.0).collect::<Vec<_>>(),
        })
    }
}
fn text_layout(
    xml: &Xml,
    root: &Node,
    data: &Node,
    name: &str,
    styles: &[Style],
) -> Option<TextLayout> {
    let is_text = |raw: &str| {
        raw.parse::<usize>()
            .ok()
            .and_then(|i| styles.get(i))
            .is_some_and(|s| s.number_format.as_deref() == Some("@"))
    };
    let columns: Vec<(u32, u32, bool)> = xml
        .child(root, "cols")
        .into_iter()
        .flat_map(|n| xml.children(n, MAIN, "col"))
        .filter_map(|col| {
            let style = col.attrs.get("style")?;
            let first = col.attrs.get("min")?.parse().ok()?;
            let last = col.attrs.get("max")?.parse().ok()?;
            Some((first, last, is_text(style)))
        })
        .collect();
    let rows: BTreeMap<u32, bool> = xml
        .children(data, MAIN, "row")
        .filter(|row| {
            row.attrs
                .get("customFormat")
                .is_some_and(|v| boolean(v).unwrap_or(false))
        })
        .filter_map(|row| {
            let number = row.attrs.get("r")?.parse().ok()?;
            Some((number, is_text(row.attrs.get("s")?)))
        })
        .collect();
    (columns.iter().any(|c| c.2) || rows.values().any(|t| *t)).then(|| TextLayout {
        name: name.to_string(),
        rows,
        columns,
    })
}
/// Error values newer Excel versions store that the v1 model does not
/// represent. They refuse as `unsupported_error_value`; any other unknown
/// text after `t="e"` is still an invalid error value.
const NEWER_ERRORS: &[&str] = &[
    "#GETTING_DATA",
    "#FIELD!",
    "#BLOCKED!",
    "#CONNECT!",
    "#BUSY!",
    "#UNKNOWN!",
    "#EXTERNAL!",
    "#PYTHON!",
];
/// Stored error values the model represents (the v1 error set).
const SUPPORTED_ERRORS: [&str; 9] = [
    "#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#SPILL!", "#CALC!",
];
fn decode(
    package: &Package,
    inputs: BTreeMap<String, InputBinding>,
    outputs: BTreeMap<String, CellAddress>,
) -> Result<Decoded> {
    decode_mode(package, inputs, outputs, false)
}
fn decode_mode(
    package: &Package,
    inputs: BTreeMap<String, InputBinding>,
    outputs: BTreeMap<String, CellAddress>,
    inspect_shared: bool,
) -> Result<Decoded> {
    let ct = Xml::parse(package.get("[Content_Types].xml")?)?;
    ct.root(CT, "Types")?;
    let mut types = BTreeMap::new();
    for node in ct.select(CT, &["Types", "Override"]) {
        let kind = attr(node, "ContentType")?;
        if kind.to_ascii_lowercase().contains("macroenabled")
            || kind.to_ascii_lowercase().contains("vba")
        {
            return Err(err("macro content is forbidden"));
        }
        let part = attr(node, "PartName")?.trim_start_matches('/').to_string();
        if types.insert(part, kind.into()).is_some() {
            return Err(err("duplicate content type"));
        }
    }
    for node in ct.select(CT, &["Types", "Default"]) {
        let kind = attr(node, "ContentType")?.to_ascii_lowercase();
        if kind.contains("macroenabled") || kind.contains("vba") {
            return Err(err("macro content is forbidden"));
        }
    }
    let roots = relationships(package.get("_rels/.rels")?)?;
    if roots
        .values()
        .any(|(kind, _, _)| kind.starts_with("http://purl.oclc.org/ooxml/"))
    {
        return Err(err(
            "strict_ooxml: Strict OOXML (purl.oclc.org namespaces) is not read; save the workbook as a Transitional .xlsx",
        ));
    }
    let offices: Vec<_> = roots
        .values()
        .filter(|(kind, _, _)| kind == &format!("{REL}/officeDocument"))
        .collect();
    if offices.len() != 1 || offices[0].2 {
        return Err(err("one internal workbook relationship required"));
    }
    let workbook_part = resolve("", &offices[0].1)?;
    if types.get(&workbook_part).map(String::as_str) != Some(WB_TYPE) {
        return Err(err(
            "unsupported_package: macro-free transitional workbook content type required",
        ));
    }
    let wb = Xml::parse(package.get(&workbook_part)?)?;
    let wbroot = wb.root(MAIN, "workbook")?;
    let date1904 = wb
        .child(wbroot, "workbookPr")
        .and_then(|n| n.attrs.get("date1904"))
        .map(|s| boolean(s))
        .transpose()?
        .unwrap_or(false);
    let compat_version = compatibility_version(&wb, wbroot);
    let rich_arrays = holds_rich_arrays(package, &types);
    let rels = relationships(package.get(&rel_part(&workbook_part))?)?;
    let mut strings = Vec::new();
    let string_parts: Vec<_> = types
        .iter()
        .filter(|(_, kind)| kind.ends_with("spreadsheetml.sharedStrings+xml"))
        .collect();
    if string_parts.len() > 1 {
        return Err(err("multiple shared string tables"));
    }
    if let Some((part, _)) = string_parts.first() {
        let xml = Xml::parse(package.get(part)?)?;
        let root = xml.root(MAIN, "sst")?;
        for item in xml.children(root, MAIN, "si") {
            let text = rich_text(&xml, item);
            // Spec 03: refuse before retaining an oversized SST item.
            refuse_oversized_cell_text(&text, None, None)?;
            strings.push(text);
        }
    }
    let styles = parse_styles(package, &types)?;
    let mut model = WorkbookModel {
        inputs,
        outputs,
        ..WorkbookModel::default()
    };
    let mut sheet_parts = BTreeMap::new();
    let mut merged = BTreeMap::new();
    let mut region_work = 0;
    let mut cell_work = 0;
    let mut width_work = 0;
    let mut table_metadata = Vec::new();
    let mut validation_metadata = Vec::new();
    let mut sheet_entries = Vec::new();
    let mut chartsheets = BTreeMap::new();
    let entry_names: Vec<String> = wb
        .select(MAIN, &["workbook", "sheets", "sheet"])
        .filter_map(|n| n.attrs.get("name").cloned())
        .collect();
    let defined = features::defined_names(&wb, wbroot, &entry_names);
    let mut rules = Vec::new();
    let mut text_layouts: BTreeMap<String, TextLayout> = BTreeMap::new();
    let _sheets = wb
        .child(wbroot, "sheets")
        .ok_or_else(|| err("workbook has no worksheets"))?;
    for node in wb.select(MAIN, &["workbook", "sheets", "sheet"]) {
        let name = attr(node, "name")?;
        let rel_id = attr(node, &format!("{{{REL}}}id"))?;
        let (kind, target, external) = rels
            .get(rel_id)
            .ok_or_else(|| err("missing worksheet relationship"))?;
        sheet_entries.push(name.to_string());
        if kind == &format!("{REL}/chartsheet") {
            // A chartsheet holds one chart and no cells. It stays in the
            // package byte-for-byte and is listed, not modeled.
            if *external {
                return Err(err(
                    "package_damaged: chartsheet relationships must be internal",
                ));
            }
            let part = resolve(&workbook_part, target)?;
            package.get(&part)?;
            chartsheets.insert(name.to_string(), part);
            continue;
        }
        if *external || kind != &format!("{REL}/worksheet") {
            return Err(err(
                "unsupported_sheet_type: dialog, macro and other non-worksheet sheet types are outside this adapter",
            ));
        }
        let part = resolve(&workbook_part, target)?;
        if types.get(&part).map(String::as_str) != Some(WS_TYPE) {
            return Err(err("invalid worksheet content type"));
        }
        let xml = Xml::parse(package.get(&part)?)?;
        let root = xml.root(MAIN, "worksheet")?;
        let mut sheet = Sheet::new(name);
        sheet.id = attr(node, "sheetId")?.into();
        let mut groups = Vec::new();
        let mut masters = BTreeSet::new();
        let mut followers = Vec::new();
        let data = xml
            .child(root, "sheetData")
            .ok_or_else(|| err("worksheet missing sheetData"))?;
        for row in xml.children(data, MAIN, "row") {
            let row_number: usize = integer(positioned(row)?)?;
            for source in xml.children(row, MAIN, "c") {
                cell_work += 1;
                if cell_work > toolkit::MAX_WORKBOOK_CELLS {
                    return Err(err(format!(
                        "import exceeds {} populated cells",
                        toolkit::MAX_WORKBOOK_CELLS
                    )));
                }
                let reference = positioned(source)?;
                let (col, r) = coordinate(reference)?;
                if r as usize != row_number || reference != address(col, r) {
                    return Err(err("cell/row coordinates must be canonical and consistent"));
                }
                // Ambiguous scalar/formula payloads have no stable meaning to
                // extract or patch. Foreign extension payloads remain opaque.
                for name in ["f", "v", "is"] {
                    let children = xml.children(source, MAIN, name).collect::<Vec<_>>();
                    if children.len() > 1 {
                        return Err(err(format!("duplicate cell {name} element")));
                    }
                    if name != "is" && children.iter().any(|node| !node.children.is_empty()) {
                        return Err(err(format!("cell {name} cannot contain child elements")));
                    }
                }
                if rich_arrays && source.attrs.contains_key("vm") {
                    return Err(err(format!(
                        "in_cell_array: {}",
                        in_cell_array_message(name, reference)
                    )));
                }
                if xml.child(source, "is").is_some()
                    && (xml.child(source, "v").is_some() || xml.child(source, "f").is_some())
                {
                    return Err(err(
                        "inline-string payload cannot coexist with a value or formula",
                    ));
                }
                let value = stored_value_at(&xml, source, &strings, Some(name), Some(reference))?;
                let mut cell = Cell::default();
                if let Some(formula) = xml.child(source, "f") {
                    cell.formula = Some(formula_from_ooxml(&formula.text));
                    cell.cached_value = Some(value);
                    let kind = formula
                        .attrs
                        .get("t")
                        .map(String::as_str)
                        .unwrap_or("normal");
                    if kind != "normal" || formula.text.is_empty() {
                        cell.blocked_reason = Some(format!("unsupported formula kind {kind}"));
                    }
                    if date1904 {
                        cell.blocked_reason =
                            Some("1904 date-system formula calculation is unsupported".into());
                    }
                    if compat_version >= 3 {
                        cell.blocked_reason = Some(COMPAT_V3_CALCULATION.into());
                    }
                    if matches!(kind, "array" | "dataTable" | "shared")
                        && !(inspect_shared && kind == "shared")
                    {
                        if let Some(reference) = formula.attrs.get("ref") {
                            bounds(reference)?;
                            groups.push(reference.clone());
                            if kind == "shared" {
                                masters.insert(attr(formula, "si")?.to_string());
                            }
                        } else if kind == "shared" {
                            followers.push(attr(formula, "si")?.to_string());
                        } else {
                            return Err(err("unbounded grouped formula"));
                        }
                    }
                } else {
                    cell.value = value;
                }
                if source.attrs.get("t").is_some_and(|s| {
                    !matches!(s.as_str(), "n" | "b" | "e" | "s" | "str" | "inlineStr")
                }) {
                    cell.blocked_reason = Some("unsupported stored cell type".into());
                }
                if let Some(style) = source.attrs.get("s") {
                    cell.style = Some(
                        styles
                            .get(integer(style)?)
                            .ok_or_else(|| err("invalid cell style index"))?
                            .clone(),
                    );
                }
                if sheet.cells.insert(reference.into(), cell).is_some() {
                    return Err(err("duplicate cell address"));
                }
            }
        }
        if !inspect_shared && followers.iter().any(|id| !masters.contains(id)) {
            return Err(err("shared formula follower missing master"));
        }
        for reference in groups {
            block_range(
                &mut sheet,
                &reference,
                "grouped formula result region",
                &mut region_work,
            )?;
        }
        if let Some(cols) = xml.child(root, "cols") {
            for col in xml.children(cols, MAIN, "col") {
                let first = integer(attr(col, "min")?)?;
                let last = integer(attr(col, "max")?)?;
                if first == 0 || last < first || last > 16384 {
                    return Err(err("invalid column range"));
                }
                width_work += last - first + 1;
                if width_work > 100_000 {
                    return Err(err("column expansion work limit"));
                }
                if let Some(width) = col.attrs.get("width") {
                    let width = number(width)?;
                    if !(0.0..=255.0).contains(&width) {
                        return Err(err("column width outside range"));
                    }
                    if width > 0.0 {
                        for column in first..=last {
                            sheet.column_widths.insert(
                                crate::encode_ref(column, 1).trim_end_matches('1').into(),
                                width,
                            );
                        }
                    }
                }
            }
        }
        if let Some(layout) = text_layout(&xml, root, data, name, &styles) {
            text_layouts.insert(name.to_lowercase(), layout);
        }
        if let Some(validations) = xml.child(root, "dataValidations") {
            for validation in xml.children(validations, MAIN, "dataValidation") {
                validation_metadata.push(json!({"sheet":name,"attributes":validation.attrs,"formula":xml.child(validation,"formula1").map(|n|&n.text)}));
            }
        }
        rules.extend(features::read_validations(name, &xml, root, &defined));
        if let Some(tables) = xml.child(root, "tableParts") {
            let sheet_rels = relationships(package.get(&rel_part(&part))?)?;
            for table in xml.children(tables, MAIN, "tablePart") {
                let rid = attr(table, &format!("{{{REL}}}id"))?;
                let (kind, target, external) = sheet_rels
                    .get(rid)
                    .ok_or_else(|| err("missing table relationship"))?;
                if *external || kind != &format!("{REL}/table") {
                    return Err(err("invalid table relationship"));
                }
                let table_part = resolve(&part, target)?;
                if types
                    .get(&table_part)
                    .is_none_or(|s| !s.ends_with("spreadsheetml.table+xml"))
                {
                    return Err(err("invalid table content type"));
                }
                let tx = Xml::parse(package.get(&table_part)?)?;
                let tr = tx.root(MAIN, "table")?;
                let (c1, r1, c2, r2) = bounds(attr(tr, "ref")?)?;
                let header = integer(
                    tr.attrs
                        .get("headerRowCount")
                        .map(String::as_str)
                        .unwrap_or("1"),
                )?;
                let totals = integer(
                    tr.attrs
                        .get("totalsRowCount")
                        .map(String::as_str)
                        .unwrap_or("0"),
                )?;
                let insert = usize::from(boolean(
                    tr.attrs.get("insertRow").map(String::as_str).unwrap_or("0"),
                )?);
                let totals_shown = boolean(
                    tr.attrs
                        .get("totalsRowShown")
                        .map(String::as_str)
                        .unwrap_or("0"),
                )?;
                if header > 1 || totals > 1 || header + totals + insert > (r2 - r1 + 1) as usize {
                    return Err(err("unsupported table header/totals bounds"));
                }
                let (header, totals, insert) = (header as u32, totals as u32, insert as u32);
                let columns = tx
                    .child(tr, "tableColumns")
                    .ok_or_else(|| err("table missing columns"))?;
                let columns: Vec<_> = tx.children(columns, MAIN, "tableColumn").collect();
                if columns.len() != (c2 - c1 + 1) as usize {
                    return Err(err("table column count mismatch"));
                }
                for (index, column) in columns.iter().enumerate() {
                    let col = c1 + index as u32;
                    if tx.child(column, "calculatedColumnFormula").is_some() {
                        let (first, last) = if totals_shown && totals == 0 {
                            (r1, r2)
                        } else {
                            (r1 + header, r2 - totals - insert)
                        };
                        if first <= last {
                            block_range(
                                &mut sheet,
                                &format!("{}:{}", address(col, first), address(col, last)),
                                "table calculated-column region",
                                &mut region_work,
                            )?;
                        }
                    }
                    if tx.child(column, "totalsRowFormula").is_some()
                        || column
                            .attrs
                            .get("totalsRowFunction")
                            .is_some_and(|s| s != "none")
                    {
                        let first = if totals > 0 { r2 - totals + 1 } else { r1 };
                        block_range(
                            &mut sheet,
                            &format!("{}:{}", address(col, first), address(col, r2)),
                            "table totals result region",
                            &mut region_work,
                        )?;
                    }
                }
                table_metadata.push(json!({"sheet":name,"part":table_part,"attributes":tr.attrs}));
            }
        }
        if sheet_parts.values().any(|existing| existing == &part) {
            return Err(err("worksheets cannot share the same package part"));
        }
        let mut ranges = Vec::new();
        for merge in xml
            .child(root, "mergeCells")
            .into_iter()
            .flat_map(|n| xml.children(n, MAIN, "mergeCell"))
        {
            ranges.push(bounds(attr(merge, "ref")?)?);
        }
        merged.insert(name.to_string(), ranges);
        sheet_parts.insert(name.into(), part);
        model.sheets.push(sheet);
    }
    if model.sheets.is_empty() {
        return Err(err("workbook has no worksheets"));
    }
    model.validate()?;
    let order: Vec<String> = model.sheets.iter().map(|s| s.name.clone()).collect();
    let pivots = features::read_pivots(package, &sheet_parts, &order)?;
    let mut hosts: Vec<(String, String, &'static str)> = order
        .iter()
        .map(|name| (name.clone(), sheet_parts[name].clone(), "worksheet"))
        .collect();
    for (name, part) in &chartsheets {
        hosts.push((name.clone(), part.clone(), "chartsheet"));
    }
    let charts = features::read_charts(package, &hosts)?;
    let mut guard = FeatureGuard::new(rules, &pivots, &charts);
    {
        let mut read = |sheet: &str, reference: &str| -> Option<CellValue> {
            let found = model
                .sheets
                .iter()
                .find(|s| s.name.eq_ignore_ascii_case(sheet))?;
            let cell = found.cells.get(reference)?;
            Some(match (&cell.formula, &cell.cached_value) {
                (Some(_), Some(cached)) => cached.clone(),
                _ => cell.value.clone(),
            })
        };
        guard.resolve_records(&mut read);
    }
    let pivot_records: Vec<Json> = pivots.iter().map(|p| p.record.clone()).collect();
    let name_nodes: Vec<_> = wb
        .child(wbroot, "definedNames")
        .into_iter()
        .flat_map(|n| wb.children(n, MAIN, "definedName"))
        .collect();
    let defined_names = crate::DefinedNames::from_ooxml(
        name_nodes.iter().map(|n| (&n.attrs, n.text.as_str())),
        &sheet_entries,
    );
    let names: Vec<_> = name_nodes
        .iter()
        .map(|n| json!({"attributes":n.attrs,"expression":n.text}))
        .collect();
    let capabilities = json!({"backend":"rust-ooxml","date_system":if date1904{"1904"}else{"1900"},"styles":styles.len(),"defined_names":names,"tables":table_metadata,"validation":validation_metadata,"data_validations":guard.records(),"text_layouts":text_layouts.values().map(|l| (l.name.clone(), l.public())).collect::<serde_json::Map<_, _>>(),"pivots":pivot_records,"charts":charts,"chartsheets":chartsheets,"supported":["typed data-validation inspection; enforced (stop) rules refuse out-of-rule values","pivot table and chart inspection","UTF-8 macro-free transitional XLSX","scalar cells","normal formulas","defined names, read-only and calculated","basic styles","column widths","existing-cell content edits","absent-cell value/formula insertion within the session grid bound"],"preserved_only":["pivot tables and caches","charts and chartsheets","unknown package parts","unknown worksheet XML","tables","imported styles and validation"],"rejected":["pivot refresh and writes into pivot output ranges","structural changes to sheets a chart reads","macros","external execution","insertion into merged non-anchor cells or outside the session grid bound","imported style/layout/validation changes","1904 formula calculation and edits","grouped/table result edits"],"parts":package.parts.keys().collect::<Vec<_>>()});
    Ok(Decoded {
        model,
        workbook_part,
        sheet_parts,
        merged,
        date1904,
        compatibility_version: compat_version,
        capabilities,
        sheet_entries,
        guard,
        text_layouts,
        names: defined_names,
    })
}

/// One validated read for inspection, retaining the strict importer for editing.
pub(crate) struct ExtractionSource {
    pub parts: BTreeMap<String, Vec<u8>>,
    pub part_kinds: BTreeMap<String, String>,
    pub part_sheets: BTreeMap<String, String>,
    pub sheets: Vec<String>,
    pub strings: Vec<String>,
}
pub(crate) fn extraction_source(path: &Path) -> Result<ExtractionSource> {
    let package = Package::read(path)?;
    let decoded = decode_mode(&package, BTreeMap::new(), BTreeMap::new(), true)?;
    let mut kinds = BTreeMap::from([(decoded.workbook_part, "workbook".into())]);
    let mut owners = BTreeMap::new();
    for (sheet, part) in decoded.sheet_parts {
        kinds.insert(part.clone(), "worksheet".into());
        owners.insert(part, sheet);
    }
    for table in decoded.capabilities["tables"]
        .as_array()
        .into_iter()
        .flatten()
    {
        let part = table["part"].as_str().expect("decoded table part");
        let sheet = table["sheet"].as_str().expect("decoded table sheet");
        if owners.insert(part.into(), sheet.into()).is_some() {
            return Err(err("table part has more than one worksheet owner"));
        }
    }
    let ct = Xml::parse(package.get("[Content_Types].xml")?)?;
    let mut strings = Vec::new();
    for node in ct.select(CT, &["Types", "Override"]) {
        let part = attr(node, "PartName")?.trim_start_matches('/');
        let kind = attr(node, "ContentType")?;
        if kind.ends_with("spreadsheetml.table+xml") {
            let xml = Xml::parse(package.get(part)?)?;
            xml.root(MAIN, "table")?;
            kinds.insert(part.into(), "table".into());
        } else if kind.ends_with("spreadsheetml.sharedStrings+xml") {
            let xml = Xml::parse(package.get(part)?)?;
            for node in xml.select(MAIN, &["sst", "si"]) {
                strings.push(rich_text(&xml, node));
            }
            kinds.insert(part.into(), "shared_strings".into());
        }
    }
    Ok(ExtractionSource {
        parts: package.parts,
        part_kinds: kinds,
        part_sheets: owners,
        // localSheetId counts every sheet entry, chartsheets included.
        sheets: decoded.sheet_entries,
        strings,
    })
}

/// An immutable source package plus a native transient workbook session.
pub struct ImportedWorkbook {
    source: Option<PathBuf>,
    /// `sha256:` fingerprint of the imported bytes.
    fingerprint: String,
    baseline: Package,
    original: WorkbookModel,
    session: Session,
    workbook_part: String,
    sheet_parts: BTreeMap<String, String>,
    /// Every `<sheet>` entry in workbook order, chartsheets included.
    sheet_entries: Vec<String>,
    /// Sheet name -> merged ranges `(c1, r1, c2, r2)`; their non-anchor cells
    /// never receive inserted cells.
    merged: BTreeMap<String, Vec<(u32, u32, u32, u32)>>,
    /// `(rows, columns)`: the largest row and column an absent cell may be
    /// inserted at. Excel's grid unless the session declared a smaller one.
    insertion_bound: (u32, u32),
    date1904: bool,
    compatibility_version: u32,
    capabilities: Json,
    guard: FeatureGuard,
    /// (lowercased sheet, address) of Text-formatted (`@`) cells.
    text_cells: BTreeSet<(String, String)>,
    text_layouts: BTreeMap<String, TextLayout>,
}
/// Excel's last row (1,048,576).
pub const EXCEL_MAX_ROWS: u32 = 1_048_576;
/// Excel's last column (16,384, `XFD`).
pub const EXCEL_MAX_COLUMNS: u32 = 16_384;
/// Whether a syntactically A1-shaped address lies beyond Excel's grid.
/// Malformed addresses return `false` and are reported by the resolver.
fn outside_excel_grid(address: &str) -> bool {
    let plain = address.replace('$', "");
    let letters = plain.bytes().take_while(u8::is_ascii_alphabetic).count();
    let (column, row) = plain.split_at(letters);
    if column.is_empty()
        || row.is_empty()
        || !row.bytes().all(|b| b.is_ascii_digit())
        || row.starts_with('0')
    {
        return false;
    }
    let column = column.bytes().try_fold(0u64, |acc, b| {
        acc.checked_mul(26)?
            .checked_add(u64::from(b.to_ascii_uppercase() - b'A' + 1))
    });
    match (column, row.parse::<u64>()) {
        (Some(column), Ok(row)) => {
            column > u64::from(EXCEL_MAX_COLUMNS) || row > u64::from(EXCEL_MAX_ROWS)
        }
        _ => true,
    }
}
pub fn import_xlsx(
    path: impl AsRef<Path>,
    inputs: BTreeMap<String, InputBinding>,
    outputs: BTreeMap<String, CellAddress>,
) -> Result<ImportedWorkbook> {
    let path = path.as_ref();
    let bytes = Package::read_bytes(path)?;
    let package = Package::from_bytes(&bytes)?;
    import_package(
        package,
        Some(fs::canonicalize(path)?),
        inputs,
        outputs,
        content_fingerprint(&bytes),
    )
}

/// Import an `.xlsx` package directly from caller-owned bytes.
///
/// The same ZIP/XML limits and parsing rules as [`import_xlsx`] apply. No
/// filesystem path is retained; export this workbook with
/// [`ImportedWorkbook::export_bytes`] so the caller controls where the bytes
/// are saved.
pub fn import_xlsx_bytes(
    bytes: &[u8],
    inputs: BTreeMap<String, InputBinding>,
    outputs: BTreeMap<String, CellAddress>,
) -> Result<ImportedWorkbook> {
    import_package(
        Package::from_bytes(bytes)?,
        None,
        inputs,
        outputs,
        content_fingerprint(bytes),
    )
}

fn import_package(
    package: Package,
    source: Option<PathBuf>,
    inputs: BTreeMap<String, InputBinding>,
    outputs: BTreeMap<String, CellAddress>,
    fingerprint: String,
) -> Result<ImportedWorkbook> {
    let decoded = decode(&package, inputs, outputs)?;
    let text_cells = decoded
        .model
        .sheets
        .iter()
        .flat_map(|sheet| {
            sheet.cells.iter().filter_map(move |(address, cell)| {
                cell.style
                    .as_ref()
                    .and_then(|s| s.number_format.as_deref())
                    .filter(|f| *f == "@")
                    .map(|_| (sheet.name.to_lowercase(), address.clone()))
            })
        })
        .collect();
    Ok(ImportedWorkbook {
        source,
        fingerprint,
        baseline: package,
        original: decoded.model.clone(),
        session: Session::with_names(decoded.model, Some(decoded.names))?,
        workbook_part: decoded.workbook_part,
        sheet_parts: decoded.sheet_parts,
        sheet_entries: decoded.sheet_entries,
        merged: decoded.merged,
        insertion_bound: (EXCEL_MAX_ROWS, EXCEL_MAX_COLUMNS),
        date1904: decoded.date1904,
        compatibility_version: decoded.compatibility_version,
        capabilities: decoded.capabilities,
        guard: decoded.guard,
        text_cells,
        text_layouts: decoded.text_layouts,
    })
}
impl ImportedWorkbook {
    /// Calculate a transferred toolkit IR against this immutable package baseline.
    /// The ordinary preservation checks still govern layout, styles and blocked
    /// regions. A snapshot cannot silently remove source cells from the package.
    pub fn export_snapshot(&self, model: WorkbookModel, path: impl AsRef<Path>) -> Result<PathBuf> {
        for (index, before) in self.original.sheets.iter().enumerate() {
            let kept = model
                .sheets
                .get(index)
                .is_some_and(|after| after.name == before.name);
            if !kept && self.guard.is_charted(&before.name) {
                return Err(err(format!(
                    "chart_reference_protected: renaming, removing or moving sheet '{}' would break the chart series that read it",
                    before.name
                )));
            }
        }
        if self.original.sheets.len() != model.sheets.len()
            || self
                .original
                .sheets
                .iter()
                .zip(&model.sheets)
                .any(|(before, after)| {
                    before.name != after.name
                        || before.cells.keys().any(|a| !after.cells.contains_key(a))
                })
        {
            return Err(err(
                "transferred snapshot must retain all source cell addresses",
            ));
        }
        if self.compatibility_version >= 3 {
            // A snapshot is an edit batch by another route: the live-edit
            // refusal of new or changed formulas holds here too.
            let changed = self
                .original
                .sheets
                .iter()
                .zip(&model.sheets)
                .any(|(before, after)| {
                    after.cells.iter().any(|(address, cell)| {
                        cell.formula.is_some()
                            && before
                                .cells
                                .get(address)
                                .and_then(|old| old.formula.as_ref())
                                != cell.formula.as_ref()
                    })
                });
            if changed {
                return Err(err(format!("compat_version_3: {COMPAT_V3_EDIT}")));
            }
        }
        for (before, after) in self.original.sheets.iter().zip(&model.sheets) {
            for (address, cell) in &before.cells {
                if cell.blocked_reason != after.cells[address].blocked_reason {
                    return Err(err(
                        "transferred snapshot cannot change preserved-only guards",
                    ));
                }
            }
            // Cells the source did not hold are insertions: the same bound
            // and merge guards as a live edit apply.
            for (address, cell) in &after.cells {
                if before.cells.contains_key(address) {
                    continue;
                }
                if cell.blocked_reason.is_some() {
                    return Err(err("transferred snapshot cannot add preserved-only guards"));
                }
                let (col, row) = coordinate(address)?;
                self.check_insertion(&after.name, col, row)?;
            }
            for (address, cell) in &after.cells {
                if before.cells.get(address) == Some(cell) {
                    continue;
                }
                let mut read = |sheet: &str, reference: &str| -> Option<CellValue> {
                    let found = model
                        .sheets
                        .iter()
                        .find(|s| s.name.eq_ignore_ascii_case(sheet))?;
                    let cell = found.cells.get(reference)?;
                    Some(match (&cell.formula, &cell.cached_value) {
                        (Some(_), Some(cached)) => cached.clone(),
                        _ => cell.value.clone(),
                    })
                };
                self.guard
                    .check(
                        &after.name,
                        address,
                        Some(&cell.value),
                        cell.formula.is_some(),
                        &mut read,
                    )
                    .map_err(err)?;
            }
        }
        // Changed formula cells meet the same result check as a live entry.
        let entries: Vec<(String, String, String)> = self
            .original
            .sheets
            .iter()
            .zip(&model.sheets)
            .flat_map(|(before, after)| {
                after.cells.iter().filter_map(move |(address, cell)| {
                    let formula = cell.formula.as_ref()?;
                    (before.cells.get(address) != Some(cell))
                        .then(|| (after.name.clone(), address.clone(), formula.clone()))
                })
            })
            .collect();
        if !entries.is_empty() {
            let mut read = |sheet: &str, reference: &str| -> Option<CellValue> {
                let found = model
                    .sheets
                    .iter()
                    .find(|s| s.name.eq_ignore_ascii_case(sheet))?;
                let cell = found.cells.get(reference)?;
                Some(match (&cell.formula, &cell.cached_value) {
                    (Some(_), Some(cached)) => cached.clone(),
                    _ => cell.value.clone(),
                })
            };
            let names = self.session.names();
            self.guard
                .check_formula_results(&model, &entries, &mut read, names.as_ref())
                .map_err(err)?;
        }
        Self {
            source: self.source.clone(),
            fingerprint: self.fingerprint.clone(),
            baseline: self.baseline.clone(),
            original: self.original.clone(),
            session: Session::with_names(model, self.session.names())?,
            workbook_part: self.workbook_part.clone(),
            sheet_parts: self.sheet_parts.clone(),
            sheet_entries: self.sheet_entries.clone(),
            merged: self.merged.clone(),
            insertion_bound: self.insertion_bound,
            date1904: self.date1904,
            compatibility_version: self.compatibility_version,
            capabilities: self.capabilities.clone(),
            guard: self.guard.clone(),
            text_cells: self.text_cells.clone(),
            text_layouts: self.text_layouts.clone(),
        }
        .export(path)
    }

    /// The workbook's defined names (read-only).
    pub fn names(&self) -> Option<crate::DefinedNames> {
        self.session.names()
    }
    pub fn snapshot(&self) -> WorkbookModel {
        self.session.snapshot()
    }
    pub(crate) fn shared_snapshot(&self) -> (std::sync::Arc<WorkbookModel>, u64) {
        self.session.shared_snapshot()
    }
    /// The model and the revision it is at, read under one lock.
    pub fn snapshot_with_revision(&self) -> (WorkbookModel, u64) {
        self.session.snapshot_with_revision()
    }
    /// The current revision without cloning the model.
    pub fn revision(&self) -> u64 {
        self.session.revision()
    }
    /// Canonical `Sheet!A1` key for a sheet name and address.
    pub fn resolve_key(&self, sheet: &str, address: &str) -> Result<String> {
        Ok(self.session.resolve_key(sheet, address)?)
    }
    /// Copy only the named cells (canonical keys), not the whole model.
    pub fn read_cells(&self, keys: &[String]) -> Vec<Option<Cell>> {
        self.session.read_cells(keys)
    }
    /// The current revision and each named cell's version (see
    /// [`Session::cell_revisions`]).
    pub fn cell_revisions(&self, keys: &[String]) -> (u64, Vec<u64>) {
        self.session.cell_revisions(keys)
    }
    /// Cells written in this session with their versions; any other cell
    /// has the opening revision.
    pub fn written_cell_revisions(&self) -> BTreeMap<String, u64> {
        self.session.written_cell_revisions()
    }
    /// The revision the session opened at.
    pub fn opened_revision(&self) -> u64 {
        self.session.opened_revision()
    }
    pub fn capabilities(&self) -> &Json {
        &self.capabilities
    }
    /// True when the workbook counts date serials from January 1, 1904
    /// (`<workbookPr date1904="1">`). Serials are kept as stored either way.
    pub fn uses_date1904(&self) -> bool {
        self.date1904
    }
    pub fn calculate(&self, workers: usize) -> CalculationReport {
        self.session.calculate(workers)
    }
    /// Calculate with a pinned clock and seed for volatile functions.
    pub fn calculate_with(
        &self,
        workers: usize,
        context: &crate::volatile::CalcContext,
    ) -> CalculationReport {
        self.session.calculate_with(workers, context)
    }
    pub(crate) fn calculation_session(&self) -> &Session {
        &self.session
    }
    /// The session's offset from UTC in minutes, for NOW and TODAY.
    pub fn utc_offset_minutes(&self) -> i32 {
        self.session.utc_offset_minutes()
    }
    /// Set the session's offset from UTC (within +/-14:00).
    pub fn set_utc_offset_minutes(&self, minutes: i32) -> Result<()> {
        self.session
            .set_utc_offset_minutes(minutes)
            .map_err(|error| err(format!("{}: {}", error.code, error.message)))
    }
    /// Declare a smaller grid for this session: absent cells may only be
    /// inserted at rows `1..=rows` and columns `1..=columns`. Cells the
    /// workbook already holds stay editable wherever they are.
    pub fn with_insertion_bound(mut self, rows: u32, columns: u32) -> Result<Self> {
        if !(1..=EXCEL_MAX_ROWS).contains(&rows) || !(1..=EXCEL_MAX_COLUMNS).contains(&columns) {
            return Err(err(format!(
                "invalid_bound: insertion bound must be within 1..={EXCEL_MAX_ROWS} rows and 1..={EXCEL_MAX_COLUMNS} columns"
            )));
        }
        self.insertion_bound = (rows, columns);
        Ok(self)
    }
    /// Merged ranges per sheet as `(c1, r1, c2, r2)`.
    pub fn merged_ranges(&self) -> BTreeMap<String, Vec<(u32, u32, u32, u32)>> {
        self.merged.clone()
    }
    /// `(rows, columns)` an absent cell may be inserted within.
    pub fn insertion_bound(&self) -> (u32, u32) {
        self.insertion_bound
    }
    /// The preservation envelope (spec 10 Design 1): everything this import
    /// holds beyond its document, cloned. `tables`, pivot and chart records
    /// and `chartsheets` are the ones `capabilities()` already lists.
    pub fn envelope(&self) -> PreservationEnvelope {
        let records = |key: &str| -> Vec<Json> {
            self.capabilities[key]
                .as_array()
                .cloned()
                .unwrap_or_default()
        };
        let chartsheets = self.capabilities["chartsheets"]
            .as_object()
            .map(|map| {
                map.iter()
                    .filter_map(|(name, part)| Some((name.clone(), part.as_str()?.to_string())))
                    .collect()
            })
            .unwrap_or_default();
        PreservationEnvelope {
            source: SourceIdentity {
                fingerprint: self.fingerprint.clone(),
                parts: self.baseline.parts.keys().cloned().collect(),
                workbook_part: self.workbook_part.clone(),
                sheet_parts: self.sheet_parts.clone(),
                sheet_entries: self.sheet_entries.clone(),
                chartsheets,
                handle: self.source.clone(),
            },
            baseline: Baseline {
                parts: self.baseline.parts.clone(),
                container: None,
                document: self.original.clone(),
            },
            tables: records("tables"),
            merged: self.merged.clone(),
            date_system: if self.date1904 { "1904" } else { "1900" }.to_string(),
            compatibility_version: self.compatibility_version,
            guards: self.guard.clone(),
            pivot_records: records("pivots"),
            chart_records: records("charts"),
            text: TextPreservation {
                cells: self.text_cells.clone(),
                layouts: self.text_layouts.clone(),
            },
            insertion_bound: self.insertion_bound,
        }
    }
    /// May a cell absent from `sheet` be inserted at `(col, row)`?
    fn check_insertion(&self, sheet: &str, col: u32, row: u32) -> Result<()> {
        let (rows, columns) = self.insertion_bound;
        if row > rows || col > columns {
            return Err(err(format!(
                "out_of_bounds: {sheet}!{} is outside this session's grid of {rows} rows x {columns} columns",
                address(col, row)
            )));
        }
        if self.merged.get(sheet).is_some_and(|ranges| {
            ranges.iter().any(|&(c1, r1, c2, r2)| {
                (c1..=c2).contains(&col) && (r1..=r2).contains(&row) && (col, row) != (c1, r1)
            })
        }) {
            return Err(err(format!(
                "unsupported_edit: {sheet}!{} is inside a merged range; only its top-left cell can hold content",
                address(col, row)
            )));
        }
        Ok(())
    }
    /// Check edits against the session's current model (not the import):
    /// a cell an earlier edit inserted is an existing cell now, and a cell
    /// an undo made absent again is an insertion again.
    pub(crate) fn validate_edits(&self, edits: &[Edit]) -> Result<()> {
        let mut keys = Vec::with_capacity(edits.len());
        for edit in edits {
            if self.date1904 && edit.formula.is_some() {
                return Err(err("1904 formula edits are unsupported"));
            }
            if self.compatibility_version >= 3 && edit.formula.is_some() {
                return Err(err(format!("compat_version_3: {COMPAT_V3_EDIT}")));
            }
            if edit.style.is_some() {
                return Err(err("imported style edits are unsupported"));
            }
            if !self
                .original
                .sheets
                .iter()
                .any(|s| s.name.eq_ignore_ascii_case(&edit.sheet))
            {
                return Err(err("unknown worksheet"));
            }
            if outside_excel_grid(&edit.address) {
                return Err(err(format!(
                    "out_of_bounds: {}!{} is outside the Excel grid of {EXCEL_MAX_ROWS} rows x {EXCEL_MAX_COLUMNS} columns",
                    edit.sheet, edit.address
                )));
            }
            keys.push(self.session.resolve_key(&edit.sheet, &edit.address)?);
        }
        let current = self.session.read_cells(&keys);
        for ((edit, key), cell) in edits.iter().zip(&keys).zip(&current) {
            let (sheet, reference) = key.rsplit_once('!').unwrap_or(("", key));
            if edit.restore_absent {
                let source = self
                    .original
                    .sheets
                    .iter()
                    .find(|s| s.name == sheet)
                    .is_some_and(|s| s.cells.contains_key(reference));
                if source {
                    return Err(err(format!(
                        "unsupported_edit: {key} is a source cell and cannot be made absent"
                    )));
                }
                continue;
            }
            if cell.is_none() {
                let (col, row) = coordinate(reference)?;
                self.check_insertion(sheet, col, row)?;
            }
            if edit.value.is_some() || edit.formula.is_some() {
                let mut read = |s: &str, a: &str| -> Option<CellValue> {
                    let key = self.session.resolve_key(s, a).ok()?;
                    let cell = self.session.read_cells(&[key]).pop().flatten()?;
                    Some(match (cell.formula, cell.cached_value) {
                        (Some(_), Some(cached)) => cached,
                        _ => cell.value,
                    })
                };
                self.guard
                    .check(
                        sheet,
                        reference,
                        edit.value.as_ref(),
                        edit.formula.is_some(),
                        &mut read,
                    )
                    .map_err(err)?;
            }
        }
        // Formula entries under an enforced rule are checked by their result,
        // calculated on a detached copy with the whole batch applied.
        let entries: Vec<(String, String, String)> = edits
            .iter()
            .zip(&keys)
            .filter_map(|(edit, key)| {
                let formula = edit.formula.as_ref()?;
                let (sheet, reference) = key.rsplit_once('!')?;
                Some((sheet.to_string(), reference.to_string(), formula.clone()))
            })
            .filter(|(sheet, reference, _)| self.guard.has_formula_rule(sheet, reference))
            .collect();
        if !entries.is_empty() {
            let names = self.session.names();
            let scratch = Session::with_names(self.session.snapshot(), names.clone())?;
            // An invalid batch fails here exactly as the real apply would.
            scratch.apply(edits.to_vec(), None)?;
            let mut read = |s: &str, a: &str| -> Option<CellValue> {
                let key = self.session.resolve_key(s, a).ok()?;
                let cell = self.session.read_cells(&[key]).pop().flatten()?;
                Some(match (cell.formula, cell.cached_value) {
                    (Some(_), Some(cached)) => cached,
                    _ => cell.value,
                })
            };
            self.guard
                .check_formula_results(&scratch.snapshot(), &entries, &mut read, names.as_ref())
                .map_err(err)?;
        }
        Ok(())
    }
    pub fn apply(&self, mut edits: Vec<Edit>, expected_revision: Option<u64>) -> Result<u64> {
        // A number written into a Text-formatted (@) cell is stored as text.
        // Workbook Forge follows this rule; not checked against Excel
        // (docs/text-cells.md).
        if !self.text_cells.is_empty() || !self.text_layouts.is_empty() {
            for edit in &mut edits {
                if edit.formula.is_none()
                    && let Some(CellValue::Number(n)) = edit.value
                    && self.is_text_cell(&edit.sheet, &edit.address)
                {
                    edit.value = Some(CellValue::Text(features::general_text(n)));
                }
            }
        }
        self.validate_edits(&edits)?;
        Ok(self.session.apply(edits, expected_revision)?)
    }
    /// True when a number written here is stored as text: the imported cell
    /// is Text-formatted (`@`), or the import held no cell here and the row
    /// or column style it inherits is Text.
    pub fn is_text_cell(&self, sheet: &str, address: &str) -> bool {
        let sheet = sheet.to_lowercase();
        let address = address.replace('$', "").to_ascii_uppercase();
        if self.text_cells.contains(&(sheet.clone(), address.clone())) {
            return true;
        }
        let Some(layout) = self.text_layouts.get(&sheet) else {
            return false;
        };
        let imported = self
            .original
            .sheets
            .iter()
            .find(|s| s.name.to_lowercase() == sheet)
            .is_some_and(|s| s.cells.contains_key(&address));
        !imported
            && coordinate(&address)
                .map(|(col, row)| layout.is_text(col, row))
                .unwrap_or(false)
    }
    /// Per sheet name, where an inserted cell inherits Text (`@`):
    /// `{"text_columns": [[min, max]], "text_rows": [..], "general_rows": [..]}`.
    pub fn text_layouts(&self) -> Json {
        Json::Object(
            self.text_layouts
                .values()
                .map(|l| (l.name.clone(), l.public()))
                .collect(),
        )
    }
    pub fn set_inputs(
        &self,
        values: &BTreeMap<String, CellValue>,
        expected_revision: Option<u64>,
    ) -> Result<u64> {
        let (model, revision) = self.snapshot_with_revision();
        if expected_revision.is_some_and(|r| r != revision) {
            return Err(err("revision conflict"));
        }
        self.apply(toolkit::validate_inputs(&model, values)?, Some(revision))
    }
    fn export_package(&self) -> Result<Package> {
        let (model, revision) = self.snapshot_with_revision();
        let report = self.calculate(1);
        if report.stale || report.revision != revision {
            return Err(err("stale calculation during export"));
        }
        let mut package = self.baseline.clone();
        patch(
            &mut package,
            &self.original,
            &model,
            &report,
            &self.workbook_part,
            &self.sheet_parts,
            self.date1904,
        )?;
        if self.revision() != revision {
            return Err(err("model changed during export"));
        }
        Ok(package)
    }
    /// Export the current workbook as a validated `.xlsx` byte buffer.
    pub fn export_bytes(&self) -> Result<Vec<u8>> {
        encode_checked(&self.export_package()?)
    }
    /// Export to a new filesystem path, refusing to overwrite the original
    /// source when this workbook was imported from a path.
    pub fn export(&self, path: impl AsRef<Path>) -> Result<PathBuf> {
        let path = path.as_ref();
        if let Some(source) = &self.source {
            let canonical_parent = path
                .parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or_else(|| Path::new("."));
            let same_original_path = fs::canonicalize(canonical_parent)
                .ok()
                .zip(path.file_name())
                .is_some_and(|(parent, name)| parent.join(name) == *source);
            if same_original_path || (path.exists() && fs::canonicalize(path)? == *source) {
                return Err(err("refusing source overwrite"));
            }
        }
        publish(&self.export_package()?, path)
    }
}

fn validation(binding: &InputBinding) -> Result<String> {
    let (c, r) = coordinate(&binding.address)?;
    let address = address(c, r);
    let kind = match binding.kind.as_str() {
        "number" => "ISNUMBER",
        "text" => "ISTEXT",
        "boolean" => "ISLOGICAL",
        _ => return Err(err("invalid input type")),
    };
    let mut clauses = vec![format!("{kind}({address})")];
    if let Some(min) = binding.min {
        clauses.push(format!(
            "{address}>={}",
            serde_json::to_string(&min).unwrap()
        ));
    }
    if let Some(max) = binding.max {
        clauses.push(format!(
            "{address}<={}",
            serde_json::to_string(&max).unwrap()
        ));
    }
    if let Some(choices) = &binding.choices {
        let mut options = Vec::new();
        for choice in choices {
            options.push(match choice {
                CellValue::Text(text) => {
                    format!("EXACT({address},\"{}\")", text.replace('"', "\"\""))
                }
                CellValue::Boolean(b) => {
                    format!("{address}={}()", if *b { "TRUE" } else { "FALSE" })
                }
                CellValue::Number(n) => format!("{address}={}", serde_json::to_string(n).unwrap()),
                _ => return Err(err("unsupported XLSX validation choice")),
            });
        }
        clauses.push(format!("OR({})", options.join(",")));
    }
    let mut formula = format!("AND({})", clauses.join(","));
    if !binding.required {
        formula = format!("OR(ISBLANK({address}),{formula})");
    }
    if formula.encode_utf16().count() > 255 {
        return Err(err("XLSX validation formula exceeds 255 UTF-16 units"));
    }
    xml_escape(&formula)?;
    Ok(formula)
}
fn checked_report(report: &CalculationReport) -> Result<()> {
    if report.stale || !report.diagnostics.is_empty() {
        return Err(err(format!(
            "calculation cannot be exported: {:?}",
            report.diagnostics
        )));
    }
    Ok(())
}
fn formula_cache(
    report: &CalculationReport,
    sheet: &str,
    address: &str,
) -> Result<Option<CellValue>> {
    match report.values.get(&format!("{sheet}!{address}")) {
        Some(toolkit::CalculatedValue::Scalar(value)) => Ok(Some(value.clone())),
        Some(toolkit::CalculatedValue::Array { .. }) => {
            Err(err("worksheet array spill export is unsupported"))
        }
        None => Ok(None),
    }
}

/// Add or remove this crate's OOXML spelling (`_xlfn.`) for XLOOKUP and XMATCH.
fn rewrite_ooxml_function_markers(formula: &str, add_markers: bool) -> String {
    let formula = formula.strip_prefix('=').unwrap_or(formula);
    let bytes = formula.as_bytes();
    let mut output = String::with_capacity(formula.len() + 8);
    let mut offset = 0;
    let mut in_string = false;

    while offset < bytes.len() {
        if bytes[offset] == b'"' {
            output.push('"');
            offset += 1;
            if in_string && bytes.get(offset) == Some(&b'"') {
                output.push('"');
                offset += 1;
            } else {
                in_string = !in_string;
            }
            continue;
        }

        if !in_string && (bytes[offset].is_ascii_alphabetic() || bytes[offset] == b'_') {
            let start = offset;
            while offset < bytes.len()
                && (bytes[offset].is_ascii_alphanumeric() || matches!(bytes[offset], b'_' | b'.'))
            {
                offset += 1;
            }
            let token = &formula[start..offset];
            let mut lookahead = offset;
            while bytes.get(lookahead).is_some_and(u8::is_ascii_whitespace) {
                lookahead += 1;
            }
            if bytes.get(lookahead) == Some(&b'(') {
                let has_marker = token
                    .get(..6)
                    .is_some_and(|marker| marker.eq_ignore_ascii_case("_xlfn."));
                let name = if has_marker { &token[6..] } else { token };
                let is_new_function =
                    name.eq_ignore_ascii_case("XLOOKUP") || name.eq_ignore_ascii_case("XMATCH");
                if is_new_function {
                    match (add_markers, has_marker) {
                        (true, false) => {
                            output.push_str("_xlfn.");
                            output.push_str(name);
                        }
                        (false, true) => output.push_str(name),
                        _ => output.push_str(token),
                    }
                    continue;
                }
            }
            output.push_str(token);
            continue;
        }

        let character = formula[offset..]
            .chars()
            .next()
            .expect("offset is before the end of a valid UTF-8 formula");
        output.push(character);
        offset += character.len_utf8();
    }
    output
}

/// Write XLOOKUP and XMATCH in this crate's OOXML spelling (`_xlfn.`).
fn formula_for_ooxml(formula: &str) -> String {
    rewrite_ooxml_function_markers(formula, true)
}

fn formula_from_ooxml(formula: &str) -> String {
    rewrite_ooxml_function_markers(formula, false)
}

fn cell_xml(
    reference: &str,
    cell: &Cell,
    cache: Option<&CellValue>,
    original: Option<(&Xml, &Node)>,
    style: Option<usize>,
    default_prefix: &str,
) -> Result<String> {
    let prefix = match original {
        Some((_, n)) => n
            .name
            .rsplit_once(':')
            .map(|(p, _)| format!("{p}:"))
            .unwrap_or_default(),
        None => default_prefix.to_string(),
    };
    let mut attributes = original
        .map(|(_, n)| {
            n.attrs
                .iter()
                .filter(|(k, _)| !k.starts_with('{'))
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect::<BTreeMap<_, _>>()
        })
        .unwrap_or_default();
    attributes.insert("r".into(), reference.into());
    attributes.remove("t");
    if let Some(style) = style {
        attributes.insert("s".into(), style.to_string());
    }
    let value = if cell.formula.is_some() {
        cache
    } else {
        Some(&cell.value)
    };
    let mut body = String::new();
    if let Some(formula) = &cell.formula {
        if let Some((xml, node)) = original
            && let Some(old) = xml.child(node, "f")
            && old.text == formula.trim_start_matches('=')
        {
            body.push_str(std::str::from_utf8(xml.raw(old)).unwrap());
        } else {
            body.push_str(&format!(
                "<{prefix}f>{}</{prefix}f>",
                xml_escape(&formula_for_ooxml(formula))?
            ));
        }
    }
    if let Some(value) = value {
        match value {
            CellValue::Blank => {}
            CellValue::Number(n) => {
                body.push_str(&format!("<{prefix}v>{n}</{prefix}v>"));
            }
            CellValue::Boolean(b) => {
                attributes.insert("t".into(), "b".into());
                body.push_str(&format!("<{prefix}v>{}</{prefix}v>", u8::from(*b)));
            }
            CellValue::Error { error, .. } => {
                attributes.insert("t".into(), "e".into());
                body.push_str(&format!("<{prefix}v>{}</{prefix}v>", xml_escape(error)?));
            }
            CellValue::Text(text) => {
                let text = xml_escape(&encode_ooxml_escapes(text))?;
                if cell.formula.is_some() {
                    attributes.insert("t".into(), "str".into());
                    body.push_str(&format!("<{prefix}v>{text}</{prefix}v>"));
                } else {
                    attributes.insert("t".into(), "inlineStr".into());
                    body.push_str(&format!(
                        "<{prefix}is><{prefix}t xml:space=\"preserve\">{text}</{prefix}t></{prefix}is>",
                    ));
                }
            }
        }
    }
    if let Some((xml, node)) = original {
        for child in &node.children {
            let child = &xml.nodes[*child];
            if child.ns != MAIN || !matches!(child.local.as_str(), "f" | "v" | "is") {
                body.push_str(std::str::from_utf8(xml.raw(child)).unwrap());
            }
        }
    }
    let attrs = attributes
        .iter()
        .map(|(k, v)| Ok(format!(" {k}=\"{}\"", xml_escape(v)?)))
        .collect::<Result<Vec<_>>>()?
        .join("");
    Ok(format!("<{prefix}c{attrs}>{body}</{prefix}c>"))
}
#[cfg(test)]
mod tests {
    use super::*;
    struct Temp(PathBuf);
    impl Temp {
        fn new() -> Self {
            let unique = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos();
            let path = std::env::temp_dir().join(format!(
                "workbook-forge-rust-test-{}-{unique}-{}",
                std::process::id(),
                TEMP_ID.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&path).unwrap();
            Self(path)
        }
        fn path(&self, name: &str) -> PathBuf {
            self.0.join(name)
        }
    }
    impl Drop for Temp {
        fn drop(&mut self) {
            if let Ok(entries) = fs::read_dir(&self.0) {
                for entry in entries.flatten() {
                    let _ = fs::remove_file(entry.path());
                }
            }
            let _ = fs::remove_dir(&self.0);
        }
    }
    fn scenario_package() -> Package {
        let model = toolkit::operating_scenario();
        fresh(&model, &toolkit::calculate(&model, 1)).unwrap()
    }
    fn modify(package: &mut Package, part: &str, from: &str, to: &str) {
        let source = String::from_utf8(package.parts[part].clone()).unwrap();
        assert!(source.contains(from));
        package
            .parts
            .insert(part.into(), source.replace(from, to).into_bytes());
    }
    #[test]
    fn native_scenario_roundtrip_and_new_path_contract() {
        let temp = Temp::new();
        let model = toolkit::operating_scenario();
        let source = temp.path("scenario.xlsx");
        export_xlsx(&model, &source).unwrap();
        let imported = import_xlsx(&source, model.inputs.clone(), model.outputs.clone()).unwrap();
        assert_eq!(
            imported.calculate(1).outputs,
            toolkit::calculate(&model, 1).outputs
        );
        assert!(imported.capabilities()["styles"].as_u64().unwrap() > 1);
        imported
            .set_inputs(
                &BTreeMap::from([("unit_price".into(), CellValue::Number(25.0))]),
                Some(0),
            )
            .unwrap();
        let output = temp.path("edited.xlsx");
        imported.export(&output).unwrap();
        let reopened = import_xlsx(&output, model.inputs, model.outputs).unwrap();
        assert_eq!(
            reopened.calculate(1).outputs["revenue"],
            toolkit::CalculatedValue::Scalar(CellValue::Number(9250.0))
        );
        assert!(imported.export(&output).is_err());
        assert!(imported.export(&source).is_err());
    }
    #[test]
    fn byte_import_export_preserves_the_package_without_a_filesystem_path() {
        let model = toolkit::operating_scenario();
        let mut package = scenario_package();
        package
            .parts
            .insert("custom/payload.bin".into(), vec![0, 255, 7, 19]);
        let source = encode_checked(&package).unwrap();
        let imported =
            import_xlsx_bytes(&source, model.inputs.clone(), model.outputs.clone()).unwrap();
        assert!(imported.source.is_none());

        imported
            .set_inputs(
                &BTreeMap::from([("unit_price".into(), CellValue::Number(25.0))]),
                Some(0),
            )
            .unwrap();
        let output = imported.export_bytes().unwrap();
        let exported_package = Package::from_bytes(&output).unwrap();
        assert_eq!(
            exported_package.parts["custom/payload.bin"],
            [0, 255, 7, 19]
        );

        let reopened = import_xlsx_bytes(&output, model.inputs, model.outputs).unwrap();
        assert_eq!(
            reopened.calculate(1).outputs["revenue"],
            toolkit::CalculatedValue::Scalar(CellValue::Number(9250.0))
        );
        assert!(
            import_xlsx_bytes(b"not an xlsx package", BTreeMap::new(), BTreeMap::new()).is_err()
        );
    }
    #[test]
    fn authored_xlookup_and_xmatch_use_excel_ooxml_function_markers() {
        assert_eq!(
            formula_for_ooxml("=XLOOKUP(\"pear\",A1:A2,B1:B2)"),
            "_xlfn.XLOOKUP(\"pear\",A1:A2,B1:B2)"
        );
        assert_eq!(
            formula_for_ooxml("=IF(A1=\"XLOOKUP(\",XMATCH(\"pear\",A1:A2,0),0)"),
            "IF(A1=\"XLOOKUP(\",_xlfn.XMATCH(\"pear\",A1:A2,0),0)"
        );
        assert_eq!(
            formula_for_ooxml("=_xlfn.XLOOKUP(\"pear\",A1:A2,B1:B2)"),
            "_xlfn.XLOOKUP(\"pear\",A1:A2,B1:B2)"
        );
        assert_eq!(
            formula_from_ooxml("_xlfn.XLOOKUP(\"pear\",A1:A2,B1:B2)"),
            "XLOOKUP(\"pear\",A1:A2,B1:B2)"
        );
        assert_eq!(
            formula_from_ooxml("IF(A1=\"_xlfn.XLOOKUP(\",_xlfn.XMATCH(\"pear\",A1:A2,0),0)"),
            "IF(A1=\"_xlfn.XLOOKUP(\",XMATCH(\"pear\",A1:A2,0),0)"
        );

        let mut model = WorkbookModel::default();
        let mut sheet = Sheet::new("Formula Lab");
        sheet
            .cells
            .insert("A1".into(), Cell::value(CellValue::Text("apple".into())));
        sheet
            .cells
            .insert("A2".into(), Cell::value(CellValue::Text("pear".into())));
        sheet
            .cells
            .insert("B1".into(), Cell::value(CellValue::Number(10.0)));
        sheet
            .cells
            .insert("B2".into(), Cell::value(CellValue::Number(20.0)));
        sheet
            .cells
            .insert("C1".into(), Cell::formula("=XLOOKUP(\"pear\",A1:A2,B1:B2)"));
        sheet
            .cells
            .insert("C2".into(), Cell::formula("=XMATCH(\"pear\",A1:A2,0)"));
        model.sheets.push(sheet);

        let bytes = export_xlsx_bytes(&model).unwrap();
        let package = Package::from_bytes(&bytes).unwrap();
        let worksheet = std::str::from_utf8(&package.parts["xl/worksheets/sheet1.xml"]).unwrap();
        assert!(worksheet.contains("<f>_xlfn.XLOOKUP(&quot;pear&quot;,A1:A2,B1:B2)</f>"));
        assert!(worksheet.contains("<f>_xlfn.XMATCH(&quot;pear&quot;,A1:A2,0)</f>"));

        let reopened = import_xlsx_bytes(&bytes, BTreeMap::new(), BTreeMap::new()).unwrap();
        let snapshot = reopened.snapshot();
        assert_eq!(
            snapshot.sheets[0].cells["C1"].formula.as_deref(),
            Some("XLOOKUP(\"pear\",A1:A2,B1:B2)")
        );
        assert_eq!(
            snapshot.sheets[0].cells["C2"].formula.as_deref(),
            Some("XMATCH(\"pear\",A1:A2,0)")
        );
        let report = reopened.calculate(1);
        assert_eq!(
            report.values["Formula Lab!C1"],
            toolkit::CalculatedValue::Scalar(CellValue::Number(20.0))
        );
        assert_eq!(
            report.values["Formula Lab!C2"],
            toolkit::CalculatedValue::Scalar(CellValue::Number(2.0))
        );
    }
    #[test]
    fn authored_workbook_can_be_exported_and_reopened_as_bytes() {
        let model = toolkit::operating_scenario();
        let bytes = export_xlsx_bytes(&model).unwrap();
        let imported =
            import_xlsx_bytes(&bytes, model.inputs.clone(), model.outputs.clone()).unwrap();
        assert_eq!(
            imported.calculate(1).outputs,
            toolkit::calculate(&model, 1).outputs
        );
        assert!(imported.source.is_none());
    }
    #[test]
    fn immutable_baseline_preserves_unknown_parts_and_unrelated_formula_xml() {
        let temp = Temp::new();
        let mut package = scenario_package();
        package
            .parts
            .insert("custom/payload.bin".into(), vec![0, 255, 7, 19]);
        modify(
            &mut package,
            "xl/worksheets/sheet2.xml",
            "</sheetData>",
            "<row r=\"10\"><c r=\"K10\"><f>UNKNOWN_FUNCTION(1)</f><v>123</v><extLst><ext uri=\"urn:opaque\"><x:payload xmlns:x=\"urn:opaque\">opaque</x:payload></ext></extLst></c></row></sheetData>",
        );
        let untouched = package.parts["xl/worksheets/sheet2.xml"].clone();
        let source = temp.path("source.xlsx");
        publish(&package, &source).unwrap();
        let model = toolkit::operating_scenario();
        let imported = import_xlsx(&source, model.inputs, model.outputs).unwrap();
        fs::write(&source, b"source path replaced after import").unwrap();
        imported
            .set_inputs(
                &BTreeMap::from([("unit_price".into(), CellValue::Number(25.0))]),
                None,
            )
            .unwrap();
        let target = temp.path("preserved.xlsx");
        imported.export(&target).unwrap();
        let output = Package::read(&target).unwrap();
        assert_eq!(output.parts["custom/payload.bin"], vec![0, 255, 7, 19]);
        let old = Xml::parse(&untouched).unwrap();
        let new = Xml::parse(output.get("xl/worksheets/sheet2.xml").unwrap()).unwrap();
        let old_cell = old
            .all(MAIN, "c")
            .find(|n| n.attrs.get("r").is_some_and(|s| s == "K10"))
            .unwrap();
        let new_cell = new
            .all(MAIN, "c")
            .find(|n| n.attrs.get("r").is_some_and(|s| s == "K10"))
            .unwrap();
        assert_eq!(old.raw(old_cell), new.raw(new_cell));
    }
    #[test]
    fn imported_edit_guards_are_atomic_and_snapshots_cannot_tamper_caches() {
        let temp = Temp::new();
        let model = toolkit::operating_scenario();
        let source = temp.path("source.xlsx");
        export_xlsx(&model, &source).unwrap();
        let imported = import_xlsx(&source, model.inputs, model.outputs).unwrap();
        let before = imported.snapshot();
        let edits = vec![
            Edit::value("Assumptions", "B1", CellValue::Number(30.0)),
            Edit::formula("Forecast", "XFE100", "=1"),
        ];
        assert!(imported.apply(edits, None).is_err());
        assert_eq!(imported.snapshot(), before);
        assert!(
            imported
                .apply(
                    vec![Edit {
                        sheet: "Assumptions".into(),
                        address: "B1".into(),
                        value: None,
                        formula: None,
                        style: Some(Style {
                            bold: Some(true),
                            ..Style::default()
                        }),
                        restore_absent: false,
                    }],
                    None
                )
                .is_err()
        );
        let mut detached = imported.snapshot();
        detached.sheets[0].cells.get_mut("B1").unwrap().value = CellValue::Number(999.0);
        assert_eq!(imported.snapshot(), before);
        assert!(
            imported
                .apply(
                    vec![Edit::value("Assumptions", "B1", CellValue::Number(30.0))],
                    Some(99)
                )
                .is_err()
        );
    }
    #[test]
    fn grouped_result_caches_never_become_inputs() {
        let temp = Temp::new();
        let mut package = scenario_package();
        modify(
            &mut package,
            "xl/worksheets/sheet1.xml",
            "</sheetData>",
            "<row r=\"10\"><c r=\"A10\"><f t=\"array\" ref=\"A10:A11\">1</f><v>99</v></c><c r=\"B10\"><f>A11+1</f><v>100</v></c></row><row r=\"11\"><c r=\"A11\"><v>99</v></c></row></sheetData>",
        );
        let source = temp.path("group.xlsx");
        publish(&package, &source).unwrap();
        let imported = import_xlsx(
            source,
            BTreeMap::new(),
            BTreeMap::from([("r".into(), CellAddress::new("Assumptions", "B10"))]),
        )
        .unwrap();
        let snap = imported.snapshot();
        let cell = &snap.sheets[0].cells["A11"];
        assert_eq!(cell.value, CellValue::Blank);
        assert_eq!(cell.cached_value, Some(CellValue::Number(99.0)));
        assert!(!imported.calculate(1).diagnostics.is_empty());
        let target = temp.path("blocked.xlsx");
        assert!(imported.export(&target).is_err());
        assert!(!target.exists());
    }
    #[test]
    fn a_stored_number_that_is_not_finite_is_package_damaged() {
        for stored in ["1e400", "-1e400", "INF", "inf", "NaN", "infinity"] {
            let mut package = scenario_package();
            modify(
                &mut package,
                "xl/worksheets/sheet1.xml",
                "</sheetData>",
                &format!("<row r=\"10\"><c r=\"A10\"><v>{stored}</v></c></row></sheetData>"),
            );
            let bytes = package.encode().unwrap();
            let error = import_xlsx_bytes(&bytes, BTreeMap::new(), BTreeMap::new())
                .err()
                .unwrap_or_else(|| panic!("{stored} was read as a number"));
            assert_eq!(error.code(), "package_damaged", "{stored}: {error}");
        }
    }
    #[test]
    fn date1904_existing_and_new_formulas_remain_blocked() {
        let temp = Temp::new();
        let mut package = scenario_package();
        modify(
            &mut package,
            "xl/workbook.xml",
            "date1904=\"0\"",
            "date1904=\"1\"",
        );
        let source = temp.path("date1904.xlsx");
        publish(&package, &source).unwrap();
        let imported = import_xlsx(
            source,
            BTreeMap::new(),
            BTreeMap::from([("input".into(), CellAddress::new("Assumptions", "B1"))]),
        )
        .unwrap();
        assert!(
            imported
                .apply(
                    vec![Edit::formula("Assumptions", "B1", "=DATE(2024,1,1)")],
                    None
                )
                .is_err()
        );
        assert!(
            imported
                .apply(
                    vec![Edit::formula("Forecast", "F2", "=DATE(2024,1,1)")],
                    None
                )
                .is_err()
        );
        imported.export(temp.path("preserved1904.xlsx")).unwrap();
        assert_eq!(imported.revision(), 0);
    }
    /// The date system comes from `<workbookPr date1904>` alone, and the
    /// stored serials are the same whichever system the workbook names.
    #[test]
    fn date_system_is_reported_from_workbook_xml_and_serials_stay_as_stored() {
        let temp = Temp::new();
        let package = scenario_package();
        let source1900 = temp.path("date1900.xlsx");
        publish(&package, &source1900).unwrap();
        let mut package1904 = scenario_package();
        modify(
            &mut package1904,
            "xl/workbook.xml",
            "date1904=\"0\"",
            "date1904=\"1\"",
        );
        let source1904 = temp.path("date1904.xlsx");
        publish(&package1904, &source1904).unwrap();
        let import = |path: PathBuf| import_xlsx(path, BTreeMap::new(), BTreeMap::new()).unwrap();
        let (plain, dated) = (import(source1900), import(source1904));
        assert!(!plain.uses_date1904());
        assert!(dated.uses_date1904());
        assert_eq!(plain.capabilities()["date_system"], "1900");
        assert_eq!(dated.capabilities()["date_system"], "1904");
        let value =
            |workbook: &ImportedWorkbook| workbook.snapshot().sheets[0].cells["B1"].value.clone();
        assert_eq!(value(&plain), value(&dated));
    }
    #[test]
    fn imported_validation_changes_are_not_silently_accepted() {
        let temp = Temp::new();
        let mut package = scenario_package();
        modify(
            &mut package,
            "xl/worksheets/sheet1.xml",
            "B1&gt;=0.0",
            "B1&gt;=1.0",
        );
        let source = temp.path("different-validation.xlsx");
        publish(&package, &source).unwrap();
        let model = toolkit::operating_scenario();
        let imported = import_xlsx(source, model.inputs, model.outputs).unwrap();
        let output = temp.path("rejected.xlsx");
        assert!(
            imported
                .export(&output)
                .unwrap_err()
                .0
                .contains("validation mismatch")
        );
        assert!(!output.exists());
    }
    #[test]
    fn scalar_error_caches_and_array_export_boundaries() {
        let temp = Temp::new();
        let mut model = toolkit::operating_scenario();
        model.sheets[0].cells.get_mut("B1").unwrap().value = CellValue::Number(8.0);
        let source = temp.path("error.xlsx");
        export_xlsx(&model, &source).unwrap();
        let imported = import_xlsx(source, model.inputs.clone(), model.outputs.clone()).unwrap();
        assert!(
            matches!(&imported.snapshot().sheets[1].cells["F4"].cached_value,Some(CellValue::Error{error,..})if error=="#N/A")
        );
        model.sheets[1].cells.get_mut("F2").unwrap().formula = Some("=SORT(B2:B4)".into());
        let output = temp.path("array.xlsx");
        assert!(export_xlsx(&model, &output).is_err());
        assert!(!output.exists());
    }
    #[test]
    fn ambiguous_table_totals_never_expose_cached_inputs() {
        let temp = Temp::new();
        let mut package = scenario_package();
        modify(
            &mut package,
            "xl/worksheets/sheet1.xml",
            "</sheetData>",
            "<row r=\"10\"><c r=\"H10\" t=\"inlineStr\"><is><t>Input</t></is></c><c r=\"I10\" t=\"inlineStr\"><is><t>Total</t></is></c><c r=\"K10\"><f>I12+1</f><v>100</v></c></row><row r=\"11\"><c r=\"H11\"><v>1</v></c><c r=\"I11\"><v>2</v></c></row><row r=\"12\"><c r=\"H12\"><v>1</v></c><c r=\"I12\"><v>99</v></c></row></sheetData>",
        );
        modify(
            &mut package,
            "xl/worksheets/sheet1.xml",
            "</worksheet>",
            &format!(
                "<tableParts count=\"1\"><tablePart xmlns:r=\"{REL}\" r:id=\"table1\"/></tableParts></worksheet>"
            ),
        );
        package.parts.insert("xl/worksheets/_rels/sheet1.xml.rels".into(),format!("<Relationships xmlns=\"{PKG}\"><Relationship Id=\"table1\" Type=\"{REL}/table\" Target=\"../tables/table1.xml\"/></Relationships>").into_bytes());
        package.parts.insert("xl/tables/table1.xml".into(),format!("<table xmlns=\"{MAIN}\" id=\"1\" name=\"Table1\" displayName=\"Table1\" ref=\"H10:I12\"><tableColumns count=\"2\"><tableColumn id=\"1\" name=\"Input\"/><tableColumn id=\"2\" name=\"Total\" totalsRowFunction=\"sum\"/></tableColumns></table>").into_bytes());
        modify(
            &mut package,
            "[Content_Types].xml",
            "</Types>",
            "<Override PartName=\"/xl/tables/table1.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml\"/></Types>",
        );
        let source = temp.path("ambiguous-totals.xlsx");
        publish(&package, &source).unwrap();
        let imported = import_xlsx(
            &source,
            BTreeMap::new(),
            BTreeMap::from([("r".into(), CellAddress::new("Assumptions", "K10"))]),
        )
        .unwrap();
        assert!(
            imported.snapshot().sheets[0].cells["I12"]
                .blocked_reason
                .is_some()
        );
        assert!(!imported.calculate(1).diagnostics.is_empty());
        modify(
            &mut package,
            "xl/tables/table1.xml",
            "ref=\"H10:I12\"",
            "ref=\"H10:I12\" headerRowCount=\"4294967296\"",
        );
        let invalid = temp.path("overflow-header.xlsx");
        publish(&package, &invalid).unwrap();
        assert!(import_xlsx(invalid, BTreeMap::new(), BTreeMap::new()).is_err());
    }

    #[test]
    fn ooxml_escapes_decode_and_encode_as_excel_writes_them() {
        assert_eq!(decode_ooxml_escapes("_x0041_B"), "AB");
        assert_eq!(decode_ooxml_escapes("tab_x0009_sep"), "tab\tsep");
        assert_eq!(decode_ooxml_escapes("a_x000D_"), "a\r");
        assert_eq!(decode_ooxml_escapes("_x005F_x0041_"), "_x0041_");
        assert_eq!(decode_ooxml_escapes("_x005F__x0041_"), "_A");
        assert_eq!(
            decode_ooxml_escapes("_x00G1_ _x41_ _X0041_ _x0041"),
            "_x00G1_ _x41_ _X0041_ _x0041"
        );
        assert_eq!(decode_ooxml_escapes("_xD800_ stays"), "_xD800_ stays");
        assert_eq!(decode_ooxml_escapes("東京_x0009_大阪"), "東京\t大阪");
        assert_eq!(encode_ooxml_escapes("a\r\nb\tc"), "a_x000D_\nb\tc");
        assert_eq!(encode_ooxml_escapes("bell\u{7}"), "bell_x0007_");
        assert_eq!(encode_ooxml_escapes("_x0041_"), "_x005F_x0041_");
        assert_eq!(
            encode_ooxml_escapes("\u{fffe}\u{1f600}"),
            "_xFFFE_\u{1f600}"
        );
        for text in [
            "a\rb",
            "_x0041_",
            "_x005F_x0041_",
            "\u{1}\u{1f}\u{fffe}",
            "plain",
        ] {
            assert_eq!(decode_ooxml_escapes(&encode_ooxml_escapes(text)), text);
        }
    }
    #[test]
    fn string_parts_decode_escapes_and_written_text_round_trips() {
        let temp = Temp::new();
        let mut package = scenario_package();
        modify(
            &mut package,
            "xl/worksheets/sheet1.xml",
            "</sheetData>",
            "<row r=\"20\"><c r=\"A20\" t=\"inlineStr\"><is><t>_x0041_B</t></is></c>\
             <c r=\"B20\" t=\"inlineStr\"><is><r><t>literal _x005F_x0041_</t></r><r><t> kept</t></r></is></c>\
             <c r=\"C20\" t=\"s\"><v>0</v></c>\
             <c r=\"D20\" t=\"str\"><f>\"a\"&amp;CHAR(13)</f><v>a_x000D_</v></c></row></sheetData>",
        );
        modify(
            &mut package,
            "[Content_Types].xml",
            "</Types>",
            "<Override PartName=\"/xl/sharedStrings.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml\"/></Types>",
        );
        package.parts.insert(
            "xl/sharedStrings.xml".into(),
            format!("<sst xmlns=\"{MAIN}\" count=\"1\" uniqueCount=\"1\"><si><t>tab_x0009_sep</t></si></sst>")
                .into_bytes(),
        );
        let source = temp.path("escaped.xlsx");
        publish(&package, &source).unwrap();
        let imported = import_xlsx(&source, BTreeMap::new(), BTreeMap::new()).unwrap();
        let cells = &imported.snapshot().sheets[0].cells;
        assert_eq!(cells["A20"].value, CellValue::Text("AB".into()));
        assert_eq!(
            cells["B20"].value,
            CellValue::Text("literal _x0041_ kept".into())
        );
        assert_eq!(cells["C20"].value, CellValue::Text("tab\tsep".into()));
        assert_eq!(
            cells["D20"].cached_value,
            Some(CellValue::Text("a\r".into()))
        );

        let mut sheet = toolkit::Sheet::new("Text");
        let written = [
            ("A1", "line one\r\nline two"),
            ("A2", "bell\u{7} and tab\t"),
            ("A3", "literal _x0041_ stays literal"),
            ("A4", "\u{fffe} is escaped, \u{1f600} is not"),
        ];
        for (address, text) in written {
            sheet.cells.insert(
                address.into(),
                toolkit::Cell::value(CellValue::Text(text.into())),
            );
        }
        let model = WorkbookModel {
            sheets: vec![sheet],
            ..WorkbookModel::default()
        };
        let target = temp.path("written.xlsx");
        export_xlsx(&model, &target).unwrap();
        let stored = String::from_utf8(
            Package::read(&target).unwrap().parts["xl/worksheets/sheet1.xml"].clone(),
        )
        .unwrap();
        assert!(stored.contains("line one_x000D_\nline two"));
        assert!(stored.contains("bell_x0007_ and tab\t"));
        assert!(stored.contains("literal _x005F_x0041_ stays literal"));
        assert!(stored.contains("_xFFFE_ is escaped, \u{1f600} is not"));
        let reopened = import_xlsx(&target, BTreeMap::new(), BTreeMap::new()).unwrap();
        let cells = &reopened.snapshot().sheets[0].cells;
        for (address, text) in written {
            assert_eq!(
                cells[address].value,
                CellValue::Text(text.into()),
                "{address}"
            );
        }
    }
    #[test]
    fn xml_entities_namespaces_phonetics_and_archive_limits() {
        assert!(Xml::parse(b"<!DOCTYPE x [<!ENTITY boom 'x'>]><x>&boom;</x>").is_err());
        assert!(Xml::parse(b"<x xmlns:a='u' xmlns:b='u' a:id='1' b:id='2'/>").is_err());
        assert!(Xml::parse(b"<x xmlns:xml='bad'/>").is_err());
        let source = format!(
            "<is xmlns=\"{MAIN}\"><t>東京</t><rPh sb=\"0\" eb=\"2\"><t>とうきょう</t></rPh><r><t>&amp;大阪</t></r></is>"
        );
        let xml = Xml::parse(source.as_bytes()).unwrap();
        assert_eq!(rich_text(&xml, &xml.nodes[0]), "東京&大阪");
        let mut package = scenario_package();
        package
            .parts
            .insert("custom/ANNOTATION.XML".into(), b"<!DOCTYPE x><x/>".to_vec());
        assert!(Package::from_bytes(&package.encode().unwrap()).is_err());
        let bytes = scenario_package().encode().unwrap();
        let mut wrong = bytes.clone();
        let offset = wrong.len() - 22;
        wrong[offset + 10..offset + 12].copy_from_slice(&0u16.to_le_bytes());
        wrong[offset + 8..offset + 10].copy_from_slice(&0u16.to_le_bytes());
        assert!(Package::from_bytes(&wrong).is_err());
        let mut traversal = scenario_package();
        traversal.parts.insert("../outside.bin".into(), vec![0]);
        assert!(Package::from_bytes(&traversal.encode().unwrap()).is_err());
    }
}

#[cfg(test)]
mod refusal_code_tests {
    use super::*;

    #[test]
    fn prefixed_and_classified_codes() {
        assert_eq!(
            XlsxError("unsupported_edit: merged".into()).code(),
            "unsupported_edit"
        );
        assert_eq!(
            XlsxError("VBA content is forbidden".into()).code(),
            "macro_content"
        );
        assert_eq!(
            XlsxError("compressed package exceeds 130 MiB".into()).code(),
            "package_limit"
        );
        assert_eq!(
            XlsxError("invalid XML: ill-formed document".into()).code(),
            "package_damaged"
        );
        assert_eq!(XlsxError("zzz".into()).code(), "xlsx_error");
        assert_eq!(XlsxError("unknown worksheet".into()).code(), "xlsx_error");
        assert_eq!(
            XlsxError("formula references unknown worksheet 'Other' at Sheet!A1".into()).code(),
            "formula_unsupported"
        );
        assert_eq!(
            XlsxError(
                "unsupported_package: macro-free transitional workbook content type required"
                    .into()
            )
            .code(),
            "unsupported_package"
        );
        assert_eq!(
            XlsxError("invalid_reference: unknown worksheet filter".into()).code(),
            "invalid_reference"
        );
        assert_eq!(
            XlsxError("package_damaged: chartsheet relationships must be internal".into()).code(),
            "package_damaged"
        );
    }

    #[test]
    fn utf16_xml_parts_are_checked_and_malformed_ones_refused() {
        let utf16 = |text: &str, little: bool| {
            let mut out = if little {
                vec![0xFF, 0xFE]
            } else {
                vec![0xFE, 0xFF]
            };
            for unit in text.encode_utf16() {
                out.extend(if little {
                    unit.to_le_bytes()
                } else {
                    unit.to_be_bytes()
                });
            }
            out
        };
        let good = "<?xml version=\"1.0\" encoding=\"utf-16\"?><DataMashup xmlns=\"urn:x\">QQ==</DataMashup>";
        assert!(check_xml_part(&utf16(good, true)).is_ok());
        assert!(check_xml_part(&utf16(good, false)).is_ok());
        assert!(check_xml_part(&utf16("<a><b></a>", true)).is_err());
        assert!(check_xml_part(&[0xFF, 0xFE, 0x3C]).is_err());
        // Without a byte-order mark a UTF-16 declaration is still refused.
        assert!(check_xml_part(good.as_bytes()).is_err());
    }
}
