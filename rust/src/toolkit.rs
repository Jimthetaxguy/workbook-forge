//! Typed authoring, bounded dependency calculation, and transient editing sessions.
//!
//! Formulas retain their source text. This module reuses the independent evaluator
//! and never substitutes an imported cached value for a calculated dependency.
use crate::lookup_index::LookupCaches;
use crate::volatile::{CalcContext, VOLATILE_FUNCTIONS};
use crate::{
    ARRAY_VALUE_JSON_BYTES, DefinedNames, Expr, FormulaError, FormulaResult, Parser, Value,
    array_value_json_bytes_message, defined_name_error_code, evaluate_result_with_workbook_meta,
};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Value as JsonValue, json};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fmt;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};

pub const MAX_WORKBOOK_CELLS: usize = 1_000_000;
pub const MAX_DEPENDENCIES: usize = 100_000;
pub const MAX_EDIT_BATCH: usize = 10_000;
pub const MAX_WORKERS: usize = 8;
/// Scalar cells and array elements in each of the values and output maps.
/// Output aliases share a separate equal budget, so total retained elements are
/// bounded by twice this value; at most MAX_WORKERS arrays are in flight.
pub const MAX_RESULT_CELLS: usize = 100_000;
/// Rectangular formula ranges stay compact in the graph; evaluation still
/// materializes them. Cap matches ``MAX_WORKBOOK_CELLS``.
pub const MAX_RANGE_EVAL_CELLS: usize = 1_000_000;

/// Spec 03 pinned phrase for the workbook-wide populated-cell budget.
pub fn workbook_populated_cells_message(observed: usize) -> String {
    format!("workbook_populated_cells exceeded: observed {observed} (limit {MAX_WORKBOOK_CELLS})")
}

/// Refuse when ``observed`` is past ``MAX_WORKBOOK_CELLS`` (synthetic tests call this).
pub fn check_workbook_populated_cells(observed: usize) -> Result<(), ToolkitError> {
    if observed > MAX_WORKBOOK_CELLS {
        return Err(ToolkitError::new(
            "resource_limit",
            workbook_populated_cells_message(observed),
        ));
    }
    Ok(())
}

/// UTF-8 length of compact JSON (serde default; no pretty-print whitespace).
///
/// Full count for independent arithmetic on bounded fixtures (~1 MiB). Admit
/// paths use [`admit_array_wire`], which early-exits past the budget.
pub fn compact_json_utf8_bytes<T: Serialize>(value: &T) -> Result<usize, ToolkitError> {
    struct Counter {
        bytes: usize,
    }
    impl std::io::Write for Counter {
        fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
            self.bytes = self.bytes.saturating_add(buf.len());
            Ok(buf.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }
    let mut counter = Counter { bytes: 0 };
    serde_json::to_writer(&mut counter, value).map_err(|error| {
        ToolkitError::new(
            "invalid_value",
            format!("array wire is not valid JSON: {error}"),
        )
    })?;
    Ok(counter.bytes)
}

/// Refuse when compact UTF-8 JSON for an array wire value exceeds Spec 03.
pub fn check_array_value_json_bytes(observed: usize) -> Result<(), ToolkitError> {
    if observed > ARRAY_VALUE_JSON_BYTES {
        return Err(ToolkitError::new(
            "resource_limit",
            array_value_json_bytes_message(observed),
        ));
    }
    Ok(())
}

/// Admit an ArrayValue wire object ``{"rows": ...}`` under Spec 03 JSON bytes.
///
/// Early-exit streaming: stop as soon as compact UTF-8 crosses 1 MiB so a
/// text-heavy under-element-cap array is not fully re-encoded when rejected.
pub fn admit_array_wire(wire: &CalculatedValue) -> Result<(), ToolkitError> {
    match wire {
        CalculatedValue::Array { .. } => {
            struct Counter {
                bytes: usize,
                exceeded: bool,
            }
            impl std::io::Write for Counter {
                fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
                    self.bytes = self.bytes.saturating_add(buf.len());
                    if self.bytes > ARRAY_VALUE_JSON_BYTES {
                        self.exceeded = true;
                        return Err(std::io::Error::other("array JSON byte limit"));
                    }
                    Ok(buf.len())
                }
                fn flush(&mut self) -> std::io::Result<()> {
                    Ok(())
                }
            }
            let mut counter = Counter {
                bytes: 0,
                exceeded: false,
            };
            if let Err(error) = serde_json::to_writer(&mut counter, wire) {
                if counter.exceeded {
                    return Err(ToolkitError::new(
                        "resource_limit",
                        array_value_json_bytes_message(counter.bytes),
                    ));
                }
                return Err(ToolkitError::new(
                    "invalid_value",
                    format!("array wire is not valid JSON: {error}"),
                ));
            }
            Ok(())
        }
        CalculatedValue::Scalar(_) => Ok(()),
    }
}
/// Catalog parity is checked by the regression suite.
pub const SUPPORTED_FUNCTIONS: &[&str] = &[
    "ABS",
    "ACCRINT",
    "ACCRINTM",
    "ACOS",
    "ACOSH",
    "ACOT",
    "ACOTH",
    "ADDRESS",
    "AGGREGATE",
    "AMORDEGRC",
    "AMORLINC",
    "AND",
    "ARABIC",
    "AREAS",
    "ASIN",
    "ASINH",
    "ATAN",
    "ATAN2",
    "ATANH",
    "AVEDEV",
    "AVERAGE",
    "AVERAGEA",
    "AVERAGEIF",
    "AVERAGEIFS",
    "BASE",
    "BESSELI",
    "BESSELK",
    "BESSELY",
    "BETA.DIST",
    "BETADIST",
    "BETAINV",
    "BIN2DEC",
    "BIN2HEX",
    "BIN2OCT",
    "BINOM.DIST",
    "BINOM.DIST.RANGE",
    "BINOM.INV",
    "BINOMDIST",
    "BITAND",
    "BITLSHIFT",
    "BITOR",
    "BITRSHIFT",
    "BITXOR",
    "CEILING",
    "CEILING.MATH",
    "CEILING.PRECISE",
    "CHAR",
    "CHIDIST",
    "CHIINV",
    "CHISQ.DIST",
    "CHISQ.DIST.RT",
    "CHISQ.INV",
    "CHISQ.INV.RT",
    "CHISQ.TEST",
    "CHITEST",
    "CHOOSE",
    "CHOOSECOLS",
    "CHOOSEROWS",
    "CLEAN",
    "CODE",
    "COLUMN",
    "COLUMNS",
    "COMBIN",
    "COMBINA",
    "COMPLEX",
    "CONCAT",
    "CONCATENATE",
    "CONFIDENCE",
    "CONFIDENCE.NORM",
    "CONFIDENCE.T",
    "CONVERT",
    "CORREL",
    "COS",
    "COSH",
    "COT",
    "COTH",
    "COUNT",
    "COUNTA",
    "COUNTBLANK",
    "COUNTIF",
    "COUNTIFS",
    "COUPDAYBS",
    "COUPDAYS",
    "COUPDAYSNC",
    "COUPNCD",
    "COUPNUM",
    "COUPPCD",
    "COVAR",
    "COVARIANCE.P",
    "COVARIANCE.S",
    "CRITBINOM",
    "CSC",
    "CSCH",
    "CUMIPMT",
    "CUMPRINC",
    "DATE",
    "DATEDIF",
    "DATEVALUE",
    "DAVERAGE",
    "DAY",
    "DAYS",
    "DAYS360",
    "DB",
    "DCOUNT",
    "DCOUNTA",
    "DDB",
    "DEC2BIN",
    "DEC2HEX",
    "DEC2OCT",
    "DECIMAL",
    "DEGREES",
    "DELTA",
    "DEVSQ",
    "DGET",
    "DISC",
    "DMAX",
    "DMIN",
    "DOLLAR",
    "DOLLARDE",
    "DOLLARFR",
    "DPRODUCT",
    "DROP",
    "DSTDEV",
    "DSTDEVP",
    "DSUM",
    "DURATION",
    "DVAR",
    "DVARP",
    "EDATE",
    "EFFECT",
    "ENCODEURL",
    "EOMONTH",
    "ERF",
    "ERF.PRECISE",
    "ERFC",
    "ERFC.PRECISE",
    "ERROR.TYPE",
    "EVEN",
    "EXACT",
    "EXP",
    "EXPAND",
    "EXPON.DIST",
    "EXPONDIST",
    "F.DIST",
    "F.DIST.RT",
    "F.INV",
    "F.INV.RT",
    "F.TEST",
    "FACT",
    "FACTDOUBLE",
    "FALSE",
    "FDIST",
    "FILTER",
    "FILTERXML",
    "FIND",
    "FINV",
    "FISHER",
    "FISHERINV",
    "FIXED",
    "FLOOR",
    "FLOOR.MATH",
    "FLOOR.PRECISE",
    "FORECAST",
    "FORECAST.LINEAR",
    "FORMULATEXT",
    "FREQUENCY",
    "FTEST",
    "FV",
    "FVSCHEDULE",
    "GAMMA",
    "GAMMA.DIST",
    "GAMMA.INV",
    "GAMMADIST",
    "GAMMAINV",
    "GAMMALN",
    "GAMMALN.PRECISE",
    "GAUSS",
    "GCD",
    "GEOMEAN",
    "GESTEP",
    "GROWTH",
    "HARMEAN",
    "HEX2BIN",
    "HEX2DEC",
    "HEX2OCT",
    "HLOOKUP",
    "HOUR",
    "HSTACK",
    "HYPGEOM.DIST",
    "HYPGEOMDIST",
    "IF",
    "IFERROR",
    "IFNA",
    "IFS",
    "IMABS",
    "IMAGINARY",
    "IMARGUMENT",
    "IMCONJUGATE",
    "IMCOS",
    "IMCOSH",
    "IMCOT",
    "IMCSC",
    "IMCSCH",
    "IMDIV",
    "IMEXP",
    "IMLN",
    "IMLOG10",
    "IMLOG2",
    "IMPOWER",
    "IMPRODUCT",
    "IMREAL",
    "IMSEC",
    "IMSECH",
    "IMSIN",
    "IMSINH",
    "IMSQRT",
    "IMSUB",
    "IMSUM",
    "IMTAN",
    "INDEX",
    "INT",
    "INTERCEPT",
    "INTRATE",
    "IPMT",
    "IRR",
    "ISBLANK",
    "ISERR",
    "ISERROR",
    "ISEVEN",
    "ISFORMULA",
    "ISLOGICAL",
    "ISNA",
    "ISNONTEXT",
    "ISNUMBER",
    "ISO.CEILING",
    "ISODD",
    "ISOWEEKNUM",
    "ISPMT",
    "ISREF",
    "ISTEXT",
    "KURT",
    "LARGE",
    "LCM",
    "LEFT",
    "LEN",
    "LET",
    "LINEST",
    "LN",
    "LOG",
    "LOG10",
    "LOGEST",
    "LOGINV",
    "LOGNORM.DIST",
    "LOGNORM.INV",
    "LOGNORMDIST",
    "LOOKUP",
    "LOWER",
    "MATCH",
    "MAX",
    "MAXA",
    "MAXIFS",
    "MDETERM",
    "MDURATION",
    "MEDIAN",
    "MID",
    "MIN",
    "MINA",
    "MINIFS",
    "MINVERSE",
    "MINUTE",
    "MIRR",
    "MMULT",
    "MOD",
    "MODE",
    "MODE.MULT",
    "MODE.SNGL",
    "MONTH",
    "MROUND",
    "MULTINOMIAL",
    "MUNIT",
    "N",
    "NA",
    "NEGBINOM.DIST",
    "NEGBINOMDIST",
    "NETWORKDAYS",
    "NETWORKDAYS.INTL",
    "NOMINAL",
    "NORM.DIST",
    "NORM.INV",
    "NORM.S.DIST",
    "NORM.S.INV",
    "NORMDIST",
    "NORMINV",
    "NORMSDIST",
    "NORMSINV",
    "NOT",
    "NOW",
    "NPER",
    "NPV",
    "NUMBERVALUE",
    "OCT2BIN",
    "OCT2DEC",
    "OCT2HEX",
    "ODD",
    "ODDFPRICE",
    "ODDFYIELD",
    "ODDLPRICE",
    "ODDLYIELD",
    "OFFSET",
    "OR",
    "PDURATION",
    "PEARSON",
    "PERCENTILE",
    "PERCENTILE.EXC",
    "PERCENTILE.INC",
    "PERCENTOF",
    "PERCENTRANK",
    "PERCENTRANK.EXC",
    "PERCENTRANK.INC",
    "PERMUT",
    "PERMUTATIONA",
    "PHI",
    "PI",
    "PMT",
    "POISSON",
    "POISSON.DIST",
    "POWER",
    "PPMT",
    "PRICE",
    "PRICEDISC",
    "PRICEMAT",
    "PROB",
    "PRODUCT",
    "PROPER",
    "PV",
    "QUARTILE",
    "QUARTILE.EXC",
    "QUARTILE.INC",
    "QUOTIENT",
    "RADIANS",
    "RAND",
    "RANDARRAY",
    "RANDBETWEEN",
    "RANK",
    "RANK.AVG",
    "RANK.EQ",
    "RATE",
    "RECEIVED",
    "REGEXEXTRACT",
    "REGEXREPLACE",
    "REGEXTEST",
    "REPLACE",
    "REPT",
    "RIGHT",
    "ROMAN",
    "ROUND",
    "ROUNDDOWN",
    "ROUNDUP",
    "ROW",
    "ROWS",
    "RRI",
    "RSQ",
    "SEARCH",
    "SEC",
    "SECH",
    "SECOND",
    "SEQUENCE",
    "SERIESSUM",
    "SHEET",
    "SHEETS",
    "SIGN",
    "SIN",
    "SINH",
    "SKEW",
    "SKEW.P",
    "SLN",
    "SLOPE",
    "SMALL",
    "SORT",
    "SORTBY",
    "SQRT",
    "SQRTPI",
    "STANDARDIZE",
    "STDEV",
    "STDEV.P",
    "STDEV.S",
    "STDEVA",
    "STDEVP",
    "STDEVPA",
    "STEYX",
    "SUBSTITUTE",
    "SUBTOTAL",
    "SUM",
    "SUMIF",
    "SUMIFS",
    "SUMPRODUCT",
    "SUMSQ",
    "SUMX2MY2",
    "SUMX2PY2",
    "SUMXMY2",
    "SWITCH",
    "SYD",
    "T",
    "T.DIST",
    "T.DIST.2T",
    "T.DIST.RT",
    "T.INV",
    "T.INV.2T",
    "T.TEST",
    "TAKE",
    "TAN",
    "TANH",
    "TBILLEQ",
    "TBILLPRICE",
    "TBILLYIELD",
    "TDIST",
    "TEXT",
    "TEXTAFTER",
    "TEXTBEFORE",
    "TEXTJOIN",
    "TEXTSPLIT",
    "TIME",
    "TIMEVALUE",
    "TINV",
    "TOCOL",
    "TODAY",
    "TOROW",
    "TRANSPOSE",
    "TREND",
    "TRIM",
    "TRIMMEAN",
    "TRIMRANGE",
    "TRUE",
    "TRUNC",
    "TTEST",
    "TYPE",
    "UNICHAR",
    "UNICODE",
    "UNIQUE",
    "UPPER",
    "VALUE",
    "VALUETOTEXT",
    "VAR",
    "VAR.P",
    "VAR.S",
    "VARA",
    "VARP",
    "VARPA",
    "VDB",
    "VLOOKUP",
    "VSTACK",
    "WEEKDAY",
    "WEEKNUM",
    "WEIBULL",
    "WEIBULL.DIST",
    "WORKDAY",
    "WORKDAY.INTL",
    "WRAPCOLS",
    "WRAPROWS",
    "XIRR",
    "XLOOKUP",
    "XMATCH",
    "XNPV",
    "XOR",
    "YEAR",
    "YEARFRAC",
    "YIELD",
    "YIELDDISC",
    "YIELDMAT",
    "Z.TEST",
    "ZTEST",
];

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum CellValue {
    Number(f64),
    Text(String),
    Boolean(bool),
    Error {
        error: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        message: Option<String>,
    },
    #[default]
    Blank,
}
impl CellValue {
    fn validate(&self) -> Result<(), ToolkitError> {
        match self {
            Self::Number(n) if !n.is_finite() => {
                Err(ToolkitError::new("invalid_value", "numbers must be finite"))
            }
            Self::Text(text) if text.encode_utf16().count() > crate::MAX_TEXT_LENGTH_UNITS => {
                Err(ToolkitError::new(
                    "resource_limit",
                    "cell text exceeds 32767 UTF-16 code units",
                ))
            }
            Self::Error { error, .. }
                if !matches!(
                    error.as_str(),
                    "#VALUE!"
                        | "#DIV/0!"
                        | "#REF!"
                        | "#NAME?"
                        | "#NUM!"
                        | "#N/A"
                        | "#N/A!"
                        | "#CALC!"
                        | "#NULL!"
                        | "#SPILL!"
                ) =>
            {
                Err(ToolkitError::new(
                    "invalid_value",
                    "unknown Excel error code",
                ))
            }
            _ => Ok(()),
        }
    }
    fn to_engine(&self) -> Value {
        match self {
            Self::Number(n) => Value::Number(*n),
            Self::Text(s) => Value::Text(s.clone()),
            Self::Boolean(b) => Value::Bool(*b),
            Self::Blank => Value::Blank,
            Self::Error { error, .. } => Value::Error(match error.as_str() {
                "#DIV/0!" => FormulaError::Div0,
                "#REF!" => FormulaError::Ref,
                "#NAME?" => FormulaError::Name,
                "#NUM!" => FormulaError::Num,
                "#N/A" | "#N/A!" => FormulaError::NA,
                "#CALC!" => FormulaError::Calc,
                "#NULL!" => FormulaError::Null,
                "#SPILL!" => FormulaError::Spill,
                _ => FormulaError::Value,
            }),
        }
    }
    fn from_engine(value: &Value) -> Self {
        match value {
            Value::Number(n) => Self::Number(*n),
            Value::Text(s) => Self::Text(s.clone()),
            Value::Bool(b) => Self::Boolean(*b),
            Value::Blank => Self::Blank,
            Value::Error(error) => Self::Error {
                error: error.to_string(),
                message: None,
            },
        }
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum CalculatedValue {
    Scalar(CellValue),
    Array { rows: Vec<Vec<CellValue>> },
}
impl CalculatedValue {
    fn from_result(value: FormulaResult) -> Result<Self, ToolkitError> {
        let calculated = match value {
            FormulaResult::Scalar(value) => Self::Scalar(CellValue::from_engine(&value)),
            FormulaResult::Array(array) => Self::Array {
                rows: array
                    .rows()
                    .iter()
                    .map(|row| row.iter().map(CellValue::from_engine).collect())
                    .collect(),
            },
        };
        admit_array_wire(&calculated)?;
        Ok(calculated)
    }
}
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CellAddress {
    pub sheet: String,
    pub address: String,
}
impl CellAddress {
    pub fn new(sheet: impl Into<String>, address: impl Into<String>) -> Self {
        Self {
            sheet: sheet.into(),
            address: address.into(),
        }
    }
}
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Style {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub number_format: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bold: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub font_color: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub fill_color: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub horizontal: Option<String>,
}
impl Style {
    fn validate(&self) -> Result<(), ToolkitError> {
        if self
            .horizontal
            .as_deref()
            .is_some_and(|a| !matches!(a, "left" | "center" | "right"))
        {
            return Err(ToolkitError::new(
                "invalid_style",
                "horizontal alignment must be left, center or right",
            ));
        }
        for color in [&self.font_color, &self.fill_color].into_iter().flatten() {
            if !matches!(color.len(), 6 | 8) || !color.bytes().all(|b| b.is_ascii_hexdigit()) {
                return Err(ToolkitError::new(
                    "invalid_style",
                    "colors must be six- or eight-digit hex",
                ));
            }
        }
        if self.number_format.as_ref().is_some_and(|s| s.len() > 1024) {
            return Err(ToolkitError::new(
                "resource_limit",
                "number format exceeds 1024 bytes",
            ));
        }
        Ok(())
    }
}
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Cell {
    pub value: CellValue,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub formula: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cached_value: Option<CellValue>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub style: Option<Style>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub blocked_reason: Option<String>,
}
impl Cell {
    pub fn value(value: CellValue) -> Self {
        Self {
            value,
            ..Self::default()
        }
    }
    pub fn formula(formula: impl Into<String>) -> Self {
        Self {
            formula: Some(formula.into()),
            ..Self::default()
        }
    }
}
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Sheet {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub cells: BTreeMap<String, Cell>,
    #[serde(default)]
    pub column_widths: BTreeMap<String, f64>,
}
impl Sheet {
    pub fn new(name: impl Into<String>) -> Self {
        let name = name.into();
        Self {
            id: name.clone(),
            name,
            cells: BTreeMap::new(),
            column_widths: BTreeMap::new(),
        }
    }
}
fn default_true() -> bool {
    true
}
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InputBinding {
    pub sheet: String,
    pub address: String,
    pub kind: String,
    #[serde(default = "default_true")]
    pub required: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub min: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub choices: Option<Vec<CellValue>>,
}
impl InputBinding {
    pub fn number(
        sheet: impl Into<String>,
        address: impl Into<String>,
        min: Option<f64>,
        max: Option<f64>,
    ) -> Self {
        Self {
            sheet: sheet.into(),
            address: address.into(),
            kind: "number".into(),
            required: true,
            min,
            max,
            choices: None,
        }
    }
}
/// A document with no `schema_version` is not a version 1 document, and there
/// is no compatibility window that reads it as one (docs/specs/model-versioning.md).
/// Serde fills the field with a value `validate` refuses, so every entry point
/// reports the typed `schema_version` diagnostic instead of a serde message.
fn missing_schema_version() -> u32 {
    0
}
/// The toolkit workbook document. It holds no revision: the revision is
/// session state (spec 09 step 1). A v1 document may still carry a root
/// `revision` key; the reader checks it and does not store it here.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(from = "WorkbookDocumentV1")]
pub struct WorkbookModel {
    pub schema_version: u32,
    pub sheets: Vec<Sheet>,
    pub inputs: BTreeMap<String, InputBinding>,
    pub outputs: BTreeMap<String, CellAddress>,
}
/// The v1 document as it is read. `WorkbookModel` deserialises through this,
/// so unknown keys are refused here and no writer can emit `revision`.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct WorkbookDocumentV1 {
    #[serde(default = "missing_schema_version")]
    schema_version: u32,
    /// Accepted so a v1 document written before spec 09 step 1 still loads.
    /// It must be an unsigned 64-bit integer (`null` is refused: the type is
    /// not optional). It is never stored in the model; [`read_document`]
    /// returns it beside the model so a session can be seeded from it.
    #[serde(default)]
    revision: u64,
    sheets: Vec<Sheet>,
    #[serde(default)]
    inputs: BTreeMap<String, InputBinding>,
    #[serde(default)]
    outputs: BTreeMap<String, CellAddress>,
}
impl WorkbookDocumentV1 {
    fn split(self) -> (WorkbookModel, u64) {
        (
            WorkbookModel {
                schema_version: self.schema_version,
                sheets: self.sheets,
                inputs: self.inputs,
                outputs: self.outputs,
            },
            self.revision,
        )
    }
}
impl From<WorkbookDocumentV1> for WorkbookModel {
    fn from(document: WorkbookDocumentV1) -> Self {
        document.split().0
    }
}
/// Read a v1 toolkit document and the legacy `revision` it carried (0 when
/// the key is absent). The model never holds the revision; a caller that
/// builds an engine session from document text passes the second value to
/// [`Session::with_names_at`] so a document that answered revision N before
/// still does. Plain `serde_json::from_*::<WorkbookModel>` accepts the same
/// documents and drops the key.
pub fn read_document(document: &[u8]) -> Result<(WorkbookModel, u64), serde_json::Error> {
    serde_json::from_slice::<WorkbookDocumentV1>(document).map(WorkbookDocumentV1::split)
}
impl Default for WorkbookModel {
    fn default() -> Self {
        Self {
            schema_version: 1,
            sheets: Vec::new(),
            inputs: BTreeMap::new(),
            outputs: BTreeMap::new(),
        }
    }
}
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ToolkitError {
    pub code: String,
    pub message: String,
}
impl ToolkitError {
    pub fn new(code: impl Into<String>, message: impl Into<String>) -> Self {
        Self {
            code: code.into(),
            message: message.into(),
        }
    }
}
impl fmt::Display for ToolkitError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.code, self.message)
    }
}
impl std::error::Error for ToolkitError {}
impl From<FormulaError> for ToolkitError {
    fn from(error: FormulaError) -> Self {
        let code = match &error {
            FormulaError::Parse(_) => "parse_error",
            FormulaError::ResourceLimit(_) => "resource_limit",
            FormulaError::Unsupported(reason) => {
                defined_name_error_code(reason).unwrap_or("unsupported_formula")
            }
            _ => "invalid_formula",
        };
        // `Display` prefixes an unsupported formula with "unsupported formula: ".
        // The diagnostic keeps that code and stores the reason itself.
        let message = match error {
            FormulaError::Unsupported(reason) => reason,
            FormulaError::ResourceLimit(message) => message,
            other => other.to_string(),
        };
        Self::new(code, message)
    }
}

/// A parsed A1 reference; one-based coordinates keep Excel boundaries explicit.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct CellReference {
    pub sheet: Option<String>,
    pub row: u32,
    pub column: u32,
    pub absolute_row: bool,
    pub absolute_column: bool,
}
impl CellReference {
    pub fn parse(sheet: Option<String>, address: &str) -> Result<Self, ToolkitError> {
        let mut chars = address.chars().peekable();
        let absolute_column = chars.next_if_eq(&'$').is_some();
        let mut column = String::new();
        while chars.peek().is_some_and(char::is_ascii_alphabetic) {
            column.push(chars.next().unwrap().to_ascii_uppercase());
        }
        let absolute_row = chars.next_if_eq(&'$').is_some();
        let row: String = chars.collect();
        if column.is_empty()
            || row.is_empty()
            || !row.bytes().all(|c| c.is_ascii_digit())
            || row.starts_with('0')
        {
            return Err(ToolkitError::new(
                "invalid_reference",
                format!("invalid A1 reference: {address}"),
            ));
        }
        let (c, r) = crate::decode_ref(&format!("{column}{row}"))
            .map_err(|_| ToolkitError::new("invalid_reference", address))?;
        if c > 16384 || r > 1_048_576 {
            return Err(ToolkitError::new(
                "invalid_reference",
                format!("reference outside Excel grid: {address}"),
            ));
        }
        Ok(Self {
            sheet,
            row: r as u32,
            column: c as u32,
            absolute_row,
            absolute_column,
        })
    }
    fn address(&self) -> String {
        let base = crate::encode_ref(self.column as usize, self.row as usize);
        let split = base.find(|c: char| c.is_ascii_digit()).unwrap();
        format!(
            "{}{}{}{}",
            if self.absolute_column { "$" } else { "" },
            &base[..split],
            if self.absolute_row { "$" } else { "" },
            self.row
        )
    }
    pub fn render(&self) -> String {
        match &self.sheet {
            Some(sheet) => format!("{}!{}", quote_sheet(sheet), self.address()),
            None => self.address(),
        }
    }
    pub(crate) fn shifted(&self, row_delta: i32, column_delta: i32) -> Result<Self, ToolkitError> {
        let mut result = self.clone();
        let row = i64::from(self.row)
            + if self.absolute_row {
                0
            } else {
                i64::from(row_delta)
            };
        let col = i64::from(self.column)
            + if self.absolute_column {
                0
            } else {
                i64::from(column_delta)
            };
        if !(1..=1_048_576).contains(&row) || !(1..=16384).contains(&col) {
            return Err(ToolkitError::new(
                "invalid_reference",
                "formula copy would leave the Excel grid",
            ));
        }
        result.row = row as u32;
        result.column = col as u32;
        Ok(result)
    }
}
fn quote_sheet(sheet: &str) -> String {
    format!("'{}'", sheet.replace('\'', "''"))
}
fn parse_expr(formula: &str) -> Result<Expr, ToolkitError> {
    parse_expr_named(formula, None, "").map(|(expr, _)| expr)
}
/// Parse with defined names expanded for a formula on `sheet`; the flag says
/// whether the formula named anything (known or not).
fn parse_expr_named(
    formula: &str,
    names: Option<&DefinedNames>,
    sheet: &str,
) -> Result<(Expr, bool), ToolkitError> {
    let mut parser = Parser::with_names(formula, names.map(|names| names.scope(sheet)))?;
    let expr = parser.parse_expression(0)?;
    if parser.peek().is_some() {
        return Err(ToolkitError::new(
            "parse_error",
            "unexpected trailing formula input",
        ));
    }
    validate_expression_depth(&expr)?;
    Ok((expr, parser.names_seen() > 0))
}
fn validate_expression_depth(expr: &Expr) -> Result<(), ToolkitError> {
    // The root is level 1, as in the Python expression validator, so a
    // 96-term chain is the deepest tree either engine accepts.
    let mut pending = vec![(expr, 1)];
    while let Some((e, depth)) = pending.pop() {
        if depth > crate::MAX_EXPRESSION_NESTING {
            return Err(ToolkitError::new(
                "resource_limit",
                "toolkit expression tree exceeds 96 levels",
            ));
        }
        match e {
            Expr::Unary(_, child) => pending.push((child, depth + 1)),
            Expr::Binary(_, left, right) | Expr::Intersect(left, right) => {
                pending.push((left, depth + 1));
                pending.push((right, depth + 1));
            }
            Expr::Union(items) => pending.extend(items.iter().map(|item| (item, depth + 1))),
            Expr::Call(_, args) => pending.extend(args.iter().map(|arg| (arg, depth + 1))),
            _ => {}
        }
    }
    Ok(())
}
/// A typed expression uses the same parser as the independent evaluator.
#[derive(Clone, Debug, PartialEq)]
pub struct Expression {
    pub(crate) inner: Expr,
}
impl Expression {
    pub fn parse(formula: &str) -> Result<Self, ToolkitError> {
        Ok(Self {
            inner: parse_expr(formula)?,
        })
    }
    /// Parse a formula on `sheet`, replacing each defined name with what it
    /// refers to, so references and functions include the targets.
    pub fn parse_with_names(
        formula: &str,
        names: Option<&DefinedNames>,
        sheet: &str,
    ) -> Result<Self, ToolkitError> {
        Ok(Self {
            inner: parse_expr_named(formula, names, sheet)?.0,
        })
    }
    pub fn number(value: f64) -> Result<Self, ToolkitError> {
        if !value.is_finite() {
            return Err(ToolkitError::new(
                "invalid_value",
                "expression numbers must be finite",
            ));
        }
        Ok(Self {
            inner: Expr::Number(value, value.to_string()),
        })
    }
    pub fn text(value: impl Into<String>) -> Self {
        Self {
            inner: Expr::Text(value.into()),
        }
    }
    pub fn boolean(value: bool) -> Self {
        Self {
            inner: Expr::Bool(value),
        }
    }
    pub fn missing() -> Self {
        Self {
            inner: Expr::Missing,
        }
    }
    pub fn reference(reference: CellReference) -> Result<Self, ToolkitError> {
        Self::parse(&reference.render())
    }
    pub fn range(start: CellReference, end: CellReference) -> Result<Self, ToolkitError> {
        Self::parse(&format!("{}:{}", start.render(), end.render()))
    }
    pub fn binary(operator: &str, left: Self, right: Self) -> Result<Self, ToolkitError> {
        if !matches!(
            operator,
            "+" | "-" | "*" | "/" | "^" | "&" | "=" | "<>" | "<" | "<=" | ">" | ">="
        ) {
            return Err(ToolkitError::new(
                "invalid_expression",
                "unknown binary operator",
            ));
        }
        let expression = Self {
            inner: Expr::Binary(operator.into(), Box::new(left.inner), Box::new(right.inner)),
        };
        validate_expression_depth(&expression.inner)?;
        Ok(expression)
    }
    pub fn call(name: &str, arguments: Vec<Self>) -> Result<Self, ToolkitError> {
        if name.is_empty()
            || !name
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'.'))
            || name.starts_with(|c: char| c.is_ascii_digit())
        {
            return Err(ToolkitError::new(
                "invalid_expression",
                "invalid function name",
            ));
        }
        let expression = Self {
            inner: Expr::Call(
                name.to_ascii_uppercase(),
                arguments.into_iter().map(|arg| arg.inner).collect(),
            ),
        };
        validate_expression_depth(&expression.inner)?;
        Ok(expression)
    }
    pub fn render(&self) -> Result<String, ToolkitError> {
        let rendered = format!("={}", render_expr(&self.inner, 0, 0)?);
        if rendered.encode_utf16().count() > crate::MAX_FORMULA_LENGTH_UNITS + 1 {
            return Err(ToolkitError::new(
                "resource_limit",
                "rendered formula exceeds 8192 UTF-16 code units",
            ));
        }
        Ok(rendered)
    }
    pub fn functions(&self) -> BTreeSet<String> {
        let mut pending = vec![&self.inner];
        let mut functions = BTreeSet::new();
        while let Some(expr) = pending.pop() {
            match expr {
                Expr::Call(name, args) => {
                    functions.insert(crate::canonical_function_name(name).to_string());
                    pending.extend(args);
                }
                Expr::Unary(_, e) => pending.push(e),
                Expr::Binary(_, a, b) => {
                    pending.push(a);
                    pending.push(b);
                }
                _ => {}
            }
        }
        functions
    }
    pub fn references(&self) -> Result<Vec<FormulaReference>, ToolkitError> {
        references(&self.inner)
    }
    pub fn copied(&self, row_delta: i32, column_delta: i32) -> Result<Self, ToolkitError> {
        Self::parse(&format!(
            "={}",
            render_expr(&self.inner, row_delta, column_delta)?
        ))
    }
}
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct FormulaReference {
    pub start: CellReference,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub end: Option<CellReference>,
}
pub(crate) fn render_expr(expr: &Expr, dr: i32, dc: i32) -> Result<String, ToolkitError> {
    Ok(match expr {
        Expr::Number(_, token) => token.clone(),
        Expr::Text(s) => format!("\"{}\"", s.replace('"', "\"\"")),
        Expr::Bool(b) => if *b { "TRUE" } else { "FALSE" }.into(),
        Expr::Error(error) => error.to_string(),
        Expr::Missing => String::new(),
        Expr::Ident(name) => name.clone(),
        Expr::Native(_) => {
            return Err(ToolkitError::new(
                "unsupported_operation",
                "native primitive values cannot be rendered as worksheet formulas",
            ));
        }
        Expr::Ref(sheet, address) => CellReference::parse(
            if sheet.is_empty() {
                None
            } else {
                Some(sheet.clone())
            },
            address,
        )?
        .shifted(dr, dc)?
        .render(),
        Expr::Range(sheet, start, end) => {
            let s = CellReference::parse(
                if sheet.is_empty() {
                    None
                } else {
                    Some(sheet.clone())
                },
                start,
            )?
            .shifted(dr, dc)?;
            let e = CellReference::parse(None, end)?.shifted(dr, dc)?;
            format!("{}:{}", s.render(), e.render())
        }
        Expr::Unary('%', e) => format!("({})%", render_expr(e, dr, dc)?),
        Expr::Unary(op, e) => format!("{op}({})", render_expr(e, dr, dc)?),
        Expr::Binary(op, a, b) => format!(
            "({}{}{})",
            render_expr(a, dr, dc)?,
            op,
            render_expr(b, dr, dc)?
        ),
        Expr::Call(name, args) => format!(
            "{}({})",
            name,
            args.iter()
                .map(|arg| render_expr(arg, dr, dc))
                .collect::<Result<Vec<_>, _>>()?
                .join(",")
        ),
        Expr::Array(columns, items) => {
            let items = items
                .iter()
                .map(|item| match item {
                    Expr::Unary(sign, number) => {
                        Ok(format!("{sign}{}", render_expr(number, 0, 0)?))
                    }
                    item => render_expr(item, 0, 0),
                })
                .collect::<Result<Vec<_>, _>>()?;
            let rows: Vec<String> = items.chunks(*columns).map(|row| row.join(",")).collect();
            format!("{{{}}}", rows.join(";"))
        }
        // Excel's intersection operator is a space between references.
        Expr::Intersect(left, right) => format!(
            "{} {}",
            render_expr(left, dr, dc)?,
            render_expr(right, dr, dc)?
        ),
        Expr::Union(items) => format!(
            "({})",
            items
                .iter()
                .map(|item| render_expr(item, dr, dc))
                .collect::<Result<Vec<_>, _>>()?
                .join(",")
        ),
    })
}
fn static_trunc_int(expr: &Expr) -> Option<i64> {
    match expr {
        Expr::Number(value, _) if value.is_finite() => Some(*value as i64),
        Expr::Unary('-', inner) => Some(-static_trunc_int(inner)?),
        Expr::Unary('+', inner) => static_trunc_int(inner),
        _ => None,
    }
}

fn offset_static_target(args: &[Expr]) -> Option<FormulaReference> {
    if !(3..=5).contains(&args.len()) {
        return None;
    }
    // OFFSET(A1:C3 B2,5,0) reads B7: the origin is the cell the
    // intersection names, not either operand.
    let resolved;
    let origin = if matches!(args[0], Expr::Intersect(_, _)) {
        resolved = crate::intersection_target(&args[0]);
        &resolved
    } else {
        &args[0]
    };
    let (sheet, row, column, mut height, mut width) = match origin {
        Expr::Ref(sheet, address) => {
            let (c, r) = crate::decode_ref(address).ok()?;
            (sheet.clone(), r as i64, c as i64, 1_i64, 1_i64)
        }
        Expr::Range(sheet, start, end) => {
            let (c1, r1) = crate::decode_ref(start).ok()?;
            let (c2, r2) = crate::decode_ref(end).ok()?;
            (
                sheet.clone(),
                r1.min(r2) as i64,
                c1.min(c2) as i64,
                r1.abs_diff(r2) as i64 + 1,
                c1.abs_diff(c2) as i64 + 1,
            )
        }
        _ => return None,
    };
    if matches!(args[1], Expr::Missing) || matches!(args[2], Expr::Missing) {
        return None;
    }
    let rows = static_trunc_int(&args[1])?;
    let cols = static_trunc_int(&args[2])?;
    if let Some(argument) = args.get(3)
        && !matches!(argument, Expr::Missing)
    {
        let size = static_trunc_int(argument)?;
        if size < 1 {
            return None;
        }
        height = size;
    }
    if let Some(argument) = args.get(4)
        && !matches!(argument, Expr::Missing)
    {
        let size = static_trunc_int(argument)?;
        if size < 1 {
            return None;
        }
        width = size;
    }
    let start_row = row + rows;
    let start_column = column + cols;
    let end_row = start_row.saturating_add(height).saturating_sub(1);
    let end_column = start_column.saturating_add(width).saturating_sub(1);
    if !(1..=1_048_576).contains(&start_row)
        || !(1..=16_384).contains(&start_column)
        || end_row > 1_048_576
        || end_column > 16_384
    {
        return None;
    }
    let sheet = if sheet.is_empty() { None } else { Some(sheet) };
    let start = CellReference::parse(
        sheet.clone(),
        &crate::encode_ref(start_column as usize, start_row as usize),
    )
    .ok()?;
    if height == 1 && width == 1 {
        Some(FormulaReference { start, end: None })
    } else {
        let end = CellReference::parse(
            sheet,
            &crate::encode_ref(end_column as usize, end_row as usize),
        )
        .ok()?;
        Some(FormulaReference {
            start,
            end: Some(end),
        })
    }
}

fn references(expr: &Expr) -> Result<Vec<FormulaReference>, ToolkitError> {
    let mut pending = vec![expr];
    let mut result = Vec::new();
    while let Some(expr) = pending.pop() {
        match expr {
            Expr::Ref(sheet, address) => result.push(FormulaReference {
                start: CellReference::parse(
                    if sheet.is_empty() {
                        None
                    } else {
                        Some(sheet.clone())
                    },
                    address,
                )?,
                end: None,
            }),
            Expr::Range(sheet, start, end) => result.push(FormulaReference {
                start: CellReference::parse(
                    if sheet.is_empty() {
                        None
                    } else {
                        Some(sheet.clone())
                    },
                    start,
                )?,
                end: Some(CellReference::parse(
                    if sheet.is_empty() {
                        None
                    } else {
                        Some(sheet.clone())
                    },
                    end,
                )?),
            }),
            Expr::Unary(_, e) => pending.push(e),
            Expr::Binary(_, left, right) => {
                pending.push(right);
                pending.push(left);
            }
            // An intersection contributes the rectangle it reads, not its
            // operands, so `C3: =SUM(A1:C3 B2:B3)` depends on B2:B3 only and
            // is not circular. One with no overlap (`#NULL!`) reads nothing.
            Expr::Intersect(_, _) => {
                let target = crate::intersection_target(expr);
                if matches!(target, Expr::Ref(..) | Expr::Range(..)) {
                    result.extend(references(&target)?);
                }
            }
            // Every reference a union joins is a dependency.
            Expr::Union(items) => pending.extend(items.iter().rev()),
            Expr::Call(name, args) => {
                if crate::canonical_function_name(name) == "OFFSET"
                    && let Some(target) = offset_static_target(args)
                {
                    result.push(target);
                }
                pending.extend(args.iter().rev());
            }
            _ => {}
        }
    }
    Ok(result)
}
pub fn copy_formula(
    formula: &str,
    row_delta: i32,
    column_delta: i32,
) -> Result<String, ToolkitError> {
    Expression::parse(formula)?
        .copied(row_delta, column_delta)?
        .render()
}
pub fn analyze_formula(formula: &str) -> Result<JsonValue, ToolkitError> {
    let expression = Expression::parse(formula)?;
    Ok(
        json!({"formula":formula,"rendered":expression.render()?,"references":expression.references()?,"functions":expression.functions()}),
    )
}
fn canonical_address(address: &str) -> Result<String, ToolkitError> {
    let reference = CellReference::parse(None, address)?;
    Ok(crate::encode_ref(
        reference.column as usize,
        reference.row as usize,
    ))
}
pub(crate) fn key(sheet: &str, address: &str) -> String {
    format!("{sheet}!{address}")
}
impl WorkbookModel {
    pub fn validate(&self) -> Result<(), ToolkitError> {
        if self.schema_version == 0 {
            return Err(ToolkitError::new(
                "schema_version",
                "schema_version is required",
            ));
        }
        if self.schema_version != 1 {
            return Err(ToolkitError::new(
                "schema_version",
                "expected workbook schema version 1",
            ));
        }
        if self.sheets.len() > 1024 {
            return Err(ToolkitError::new(
                "resource_limit",
                "at most 1024 worksheets",
            ));
        }
        let mut names = BTreeSet::new();
        let mut ids = BTreeSet::new();
        let mut count = 0usize;
        for sheet in &self.sheets {
            if sheet.id.is_empty()
                || !ids.insert(&sheet.id)
                || sheet.name.is_empty()
                || sheet.name.encode_utf16().count() > 31
                || sheet
                    .name
                    .chars()
                    .any(|c| c.is_control() || "[]:*?/\\".contains(c))
                || sheet.name.starts_with('\'')
                || sheet.name.ends_with('\'')
                || !names.insert(sheet.name.to_ascii_lowercase())
            {
                return Err(ToolkitError::new(
                    "invalid_sheet",
                    "sheet names and IDs must be valid and unique",
                ));
            }
            count = count.saturating_add(sheet.cells.len());
            check_workbook_populated_cells(count)?;
            for (address, cell) in &sheet.cells {
                if canonical_address(address)? != *address {
                    return Err(ToolkitError::new(
                        "invalid_reference",
                        "cell map keys must be canonical uppercase unanchored A1 addresses",
                    ));
                }
                cell.value.validate()?;
                if let Some(value) = &cell.cached_value {
                    value.validate()?;
                }
                if let Some(style) = &cell.style {
                    style.validate()?;
                }
                if let Some(formula) = &cell.formula {
                    if !matches!(cell.value, CellValue::Blank) {
                        return Err(ToolkitError::new(
                            "invalid_cell",
                            "a formula cell cannot also contain an authored value",
                        ));
                    }
                    // The limit is on the formula body; the leading '=' is
                    // optional here, so count without it (Python does the same).
                    let body = formula.strip_prefix('=').unwrap_or(formula);
                    if body.encode_utf16().count() > crate::MAX_FORMULA_LENGTH_UNITS {
                        return Err(ToolkitError::new(
                            "resource_limit",
                            "formula exceeds 8192 UTF-16 code units",
                        ));
                    }
                }
            }
            for (column, width) in &sheet.column_widths {
                if !column.bytes().all(|c| c.is_ascii_uppercase())
                    || canonical_address(&format!("{column}1")).is_err()
                    || !width.is_finite()
                    || *width <= 0.0
                    || *width > 255.0
                {
                    return Err(ToolkitError::new(
                        "invalid_layout",
                        "column widths require A-XFD keys and finite widths in (0,255]",
                    ));
                }
            }
        }
        if self.inputs.len() > MAX_WORKBOOK_CELLS || self.outputs.len() > MAX_WORKBOOK_CELLS {
            return Err(ToolkitError::new(
                "resource_limit",
                format!("input and output counts are capped at {MAX_WORKBOOK_CELLS} each"),
            ));
        }
        let mut bound = BTreeSet::new();
        for (name, input) in &self.inputs {
            if name.is_empty() || !matches!(input.kind.as_str(), "number" | "text" | "boolean") {
                return Err(ToolkitError::new(
                    "invalid_input",
                    "inputs require nonempty names and number, text or boolean kinds",
                ));
            }
            let address = self.resolve(&input.sheet, &input.address)?;
            if !bound.insert(address.clone()) {
                return Err(ToolkitError::new(
                    "invalid_input",
                    "multiple inputs cannot bind the same cell",
                ));
            }
            if self
                .get_cell(&address)
                .is_some_and(|cell| cell.formula.is_some() || cell.blocked_reason.is_some())
            {
                return Err(ToolkitError::new(
                    "invalid_input",
                    "input cannot bind a formula or unsupported cell",
                ));
            }
            if input.min.is_some_and(|n| !n.is_finite())
                || input.max.is_some_and(|n| !n.is_finite())
                || input.min.zip(input.max).is_some_and(|(a, b)| a > b)
                || ((input.min.is_some() || input.max.is_some()) && input.kind != "number")
            {
                return Err(ToolkitError::new(
                    "invalid_input",
                    "numeric bounds must be finite, ordered, and used only with numeric inputs",
                ));
            }
            if let Some(choices) = &input.choices {
                if choices.is_empty() || choices.len() > 32 {
                    return Err(ToolkitError::new(
                        "invalid_input",
                        "choice lists must contain 1 to 32 values",
                    ));
                }
                for choice in choices {
                    validate_input_value(input, choice)?;
                }
            }
        }
        for (name, address) in &self.outputs {
            if name.is_empty() {
                return Err(ToolkitError::new(
                    "invalid_output",
                    "outputs require nonempty names",
                ));
            }
            self.resolve(&address.sheet, &address.address)?;
        }
        Ok(())
    }
    pub(crate) fn resolve(&self, sheet: &str, address: &str) -> Result<String, ToolkitError> {
        let actual = self
            .sheets
            .iter()
            .find(|item| item.name.eq_ignore_ascii_case(sheet))
            .ok_or_else(|| {
                ToolkitError::new("invalid_reference", format!("unknown worksheet {sheet}"))
            })?;
        Ok(key(&actual.name, &canonical_address(address)?))
    }
    pub(crate) fn get_cell(&self, key: &str) -> Option<&Cell> {
        let (sheet, address) = key.rsplit_once('!')?;
        self.sheets
            .iter()
            .find(|s| s.name == sheet)?
            .cells
            .get(address)
    }
}
fn validate_input_value(input: &InputBinding, value: &CellValue) -> Result<(), ToolkitError> {
    value.validate()?;
    if matches!(value, CellValue::Blank) {
        return if input.required {
            Err(ToolkitError::new(
                "invalid_input",
                "required input is blank",
            ))
        } else {
            Ok(())
        };
    }
    if !matches!(
        (&*input.kind, value),
        ("number", CellValue::Number(_))
            | ("text", CellValue::Text(_))
            | ("boolean", CellValue::Boolean(_))
    ) {
        return Err(ToolkitError::new(
            "invalid_input",
            format!("input expects {}", input.kind),
        ));
    }
    if let CellValue::Number(n) = value
        && (input.min.is_some_and(|min| *n < min) || input.max.is_some_and(|max| *n > max))
    {
        return Err(ToolkitError::new(
            "invalid_input",
            "input is outside its numeric bounds",
        ));
    }
    if input
        .choices
        .as_ref()
        .is_some_and(|choices| !choices.contains(value))
    {
        return Err(ToolkitError::new(
            "invalid_input",
            "input is not an allowed choice",
        ));
    }
    Ok(())
}
/// Inputs are overrides; omitted bindings use authored workbook defaults, which
/// are validated too. This gives a scenario a useful no-argument execution path.
pub fn validate_inputs(
    model: &WorkbookModel,
    values: &BTreeMap<String, CellValue>,
) -> Result<Vec<Edit>, ToolkitError> {
    model.validate()?;
    for name in values.keys() {
        if !model.inputs.contains_key(name) {
            return Err(ToolkitError::new(
                "unknown_input",
                format!("unknown input {name}"),
            ));
        }
    }
    let mut edits = Vec::new();
    for (name, input) in &model.inputs {
        let key = model.resolve(&input.sheet, &input.address)?;
        let blank = CellValue::Blank;
        let value = values.get(name).unwrap_or_else(|| {
            model
                .get_cell(&key)
                .map(|cell| &cell.value)
                .unwrap_or(&blank)
        });
        validate_input_value(input, value)
            .map_err(|error| ToolkitError::new(error.code, format!("{name}: {}", error.message)))?;
        if values.contains_key(name) {
            edits.push(Edit {
                sheet: input.sheet.clone(),
                address: canonical_address(&input.address)?,
                value: Some(value.clone()),
                formula: None,
                style: None,
                restore_absent: false,
            });
        }
    }
    Ok(edits)
}
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Edit {
    pub sheet: String,
    pub address: String,
    #[serde(
        default,
        deserialize_with = "present_value",
        skip_serializing_if = "Option::is_none"
    )]
    pub value: Option<CellValue>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub formula: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub style: Option<Style>,
    /// Remove the cell so it is absent again (no value, formula or style).
    ///
    /// Internal only: never read from or written to the wire. The event log
    /// uses it to undo an edit whose target cell was absent before, which is
    /// different from clearing a cell to blank (`value: null`).
    #[serde(skip)]
    pub restore_absent: bool,
}
fn present_value<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<CellValue>, D::Error> {
    CellValue::deserialize(deserializer).map(Some)
}
impl Edit {
    pub fn value(sheet: impl Into<String>, address: impl Into<String>, value: CellValue) -> Self {
        Self {
            sheet: sheet.into(),
            address: address.into(),
            value: Some(value),
            formula: None,
            style: None,
            restore_absent: false,
        }
    }
    /// An edit that makes the cell absent again (see [`Edit::restore_absent`]).
    pub fn absent(sheet: impl Into<String>, address: impl Into<String>) -> Self {
        Self {
            sheet: sheet.into(),
            address: address.into(),
            value: None,
            formula: None,
            style: None,
            restore_absent: true,
        }
    }
    pub fn formula(
        sheet: impl Into<String>,
        address: impl Into<String>,
        formula: impl Into<String>,
    ) -> Self {
        Self {
            sheet: sheet.into(),
            address: address.into(),
            value: None,
            formula: Some(formula.into()),
            style: None,
            restore_absent: false,
        }
    }
}
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Diagnostic {
    pub code: String,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sheet: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub address: Option<String>,
}
impl Diagnostic {
    fn for_key(error: ToolkitError, key: Option<&str>) -> Self {
        let parts = key.and_then(|k| k.rsplit_once('!'));
        Self {
            code: error.code,
            message: error.message,
            sheet: parts.map(|p| p.0.into()),
            address: parts.map(|p| p.1.into()),
        }
    }
}
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct CalculationReport {
    pub revision: u64,
    pub outputs: BTreeMap<String, CalculatedValue>,
    pub values: BTreeMap<String, CalculatedValue>,
    pub diagnostics: Vec<Diagnostic>,
    pub evaluated_cells: Vec<String>,
    pub stale: bool,
    /// The clock and seed of this pass, present when it evaluated a volatile
    /// function (NOW, TODAY, the RAND family).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub calc: Option<CalcContext>,
}

/// Compact multi-cell range: sheet name plus inclusive row/column bounds.
type RangePrecedent = (String, u32, u32, u32, u32);

#[derive(Clone, Debug, Default, PartialEq)]
pub(crate) struct Graph {
    volatile: BTreeSet<String>,
    dependencies: BTreeMap<String, BTreeSet<String>>,
    pub(crate) errors: BTreeMap<String, ToolkitError>,
    dependents: BTreeMap<String, BTreeSet<String>>,
    /// Compact multi-cell ranges: formula → (sheet, row1, col1, row2, col2).
    range_precedents: BTreeMap<String, Vec<RangePrecedent>>,
    /// Expanded reference cells per formula, before de-duplication. Only
    /// nonzero counts are stored.
    expanded: BTreeMap<String, u64>,
    expanded_total: u64,
    edge_total: usize,
}
struct CellPrecedents {
    volatile: bool,
    deps: BTreeSet<String>,
    ranges: Vec<RangePrecedent>,
    error: Option<ToolkitError>,
    expanded: u64,
}
fn cell_precedents(
    model: &WorkbookModel,
    sheet_name: &str,
    cell: &Cell,
    names: Option<&DefinedNames>,
) -> CellPrecedents {
    let mut result = CellPrecedents {
        volatile: false,
        deps: BTreeSet::new(),
        ranges: Vec::new(),
        error: None,
        expanded: 0,
    };
    if let Some(reason) = &cell.blocked_reason {
        result.error = Some(ToolkitError::new("unsupported_cell", reason));
        return result;
    }
    let Some(formula) = &cell.formula else {
        return result;
    };
    let parsed = Expression::parse_with_names(formula, names, sheet_name).and_then(|expression| {
        let functions = expression.functions();
        if let Some(name) = functions
            .iter()
            .find(|name| !SUPPORTED_FUNCTIONS.contains(&name.as_str()))
        {
            return Err(ToolkitError::new(
                "unsupported_formula",
                format!("unsupported function {name}"),
            ));
        }
        result.volatile = functions
            .iter()
            .any(|name| VOLATILE_FUNCTIONS.contains(&name.as_str()));
        expression.references()
    });
    let refs = match parsed {
        Ok(refs) => refs,
        Err(error) => {
            result.error = Some(error);
            return result;
        }
    };
    for reference in refs {
        let ref_sheet = reference.start.sheet.as_deref().unwrap_or(sheet_name);
        let end = reference.end.as_ref().unwrap_or(&reference.start);
        let row_lo = reference.start.row.min(end.row);
        let row_hi = reference.start.row.max(end.row);
        let col_lo = reference.start.column.min(end.column);
        let col_hi = reference.start.column.max(end.column);
        let count = u64::from(row_hi - row_lo + 1) * u64::from(col_hi - col_lo + 1);
        if count > MAX_RANGE_EVAL_CELLS as u64 {
            result.error = Some(ToolkitError::new(
                "resource_limit",
                format!("reference range exceeds {MAX_RANGE_EVAL_CELLS} cells"),
            ));
            break;
        }
        result.expanded = result.expanded.saturating_add(count);
        if result.expanded > MAX_RANGE_EVAL_CELLS as u64 {
            break;
        }
        let Some(actual) = model
            .sheets
            .iter()
            .find(|s| s.name.eq_ignore_ascii_case(ref_sheet))
            .map(|s| &s.name)
        else {
            result.error = Some(ToolkitError::new(
                "invalid_reference",
                format!("unknown worksheet {ref_sheet}"),
            ));
            break;
        };
        if count == 1 {
            result.deps.insert(key(
                actual,
                &crate::encode_ref(col_lo as usize, row_lo as usize),
            ));
            continue;
        }
        result
            .ranges
            .push((actual.clone(), row_lo, col_lo, row_hi, col_hi));
        // Formula cells inside the rectangle stay as ordinary precedents.
        for row in row_lo..=row_hi {
            for col in col_lo..=col_hi {
                let address = crate::encode_ref(col as usize, row as usize);
                if model
                    .get_cell(&key(actual, &address))
                    .is_some_and(|other| other.formula.is_some())
                {
                    result.deps.insert(key(actual, &address));
                }
            }
        }
        if result.deps.len() > MAX_DEPENDENCIES {
            result.error = Some(ToolkitError::new(
                "resource_limit",
                format!("formula dependencies exceed {MAX_DEPENDENCIES} cells"),
            ));
            break;
        }
    }
    result
}
impl Graph {
    pub(crate) fn build(
        model: &WorkbookModel,
        names: Option<&DefinedNames>,
    ) -> Result<Self, ToolkitError> {
        let mut graph = Self::default();
        for sheet in &model.sheets {
            for (address, cell) in &sheet.cells {
                if cell.formula.is_none() && cell.blocked_reason.is_none() {
                    continue;
                }
                graph.set_cell(
                    key(&sheet.name, address),
                    cell_precedents(model, &sheet.name, cell, names),
                );
                graph.check_reference_limits()?;
            }
        }
        graph.check_cell_limit()?;
        Ok(graph)
    }
    /// Update a private copy. Remove all replaced edges before charging
    /// new references so swaps at the budget limit remain valid.
    fn update(
        &mut self,
        model: &WorkbookModel,
        changed: &BTreeSet<String>,
        names: Option<&DefinedNames>,
    ) -> Result<(), ToolkitError> {
        let mut released = BTreeSet::new();
        for current in changed {
            released.extend(self.clear_cell(current));
            if model.get_cell(current).is_none() {
                released.insert(current.clone());
            }
        }
        for current in changed {
            if let Some(cell) = model.get_cell(current) {
                let (sheet, _) = current.rsplit_once('!').unwrap();
                let precedents = cell_precedents(model, sheet, cell, names);
                // Literals are not graph nodes after a full rebuild; drop the
                // empty entry clear_cell left behind instead of re-inserting.
                if cell.formula.is_none()
                    && cell.blocked_reason.is_none()
                    && precedents.error.is_none()
                {
                    self.dependencies.remove(current);
                    continue;
                }
                self.set_cell(current.clone(), precedents);
                self.check_reference_limits()?;
            } else {
                self.dependencies.remove(current);
            }
        }
        // Compact ranges only record formula cells inside the rectangle as
        // single-cell edges. When a cell inside a range becomes / stops being
        // a formula, rewire those edges so incremental graphs match rebuild.
        for current in changed {
            let is_formula = model
                .get_cell(current)
                .is_some_and(|cell| cell.formula.is_some());
            for formula in self.formulas_covering(current) {
                if formula == *current {
                    continue;
                }
                match is_formula {
                    true => {
                        if self
                            .dependencies
                            .entry(formula.clone())
                            .or_default()
                            .insert(current.clone())
                        {
                            self.edge_total = self.edge_total.saturating_add(1);
                            self.dependents
                                .entry(current.clone())
                                .or_default()
                                .insert(formula);
                        }
                    }
                    false => {
                        if let Some(deps) = self.dependencies.get_mut(&formula)
                            && deps.remove(current)
                        {
                            self.edge_total = self.edge_total.saturating_sub(1);
                            if let Some(dependents) = self.dependents.get_mut(current) {
                                dependents.remove(&formula);
                                if dependents.is_empty() {
                                    self.dependents.remove(current);
                                }
                            }
                        }
                    }
                }
            }
        }
        for dep in &released {
            let referenced = self.dependents.contains_key(dep);
            if referenced || !self.dependencies.get(dep).is_some_and(BTreeSet::is_empty) {
                continue;
            }
            // Drop missing blanks and unreferenced literals so incremental
            // graphs match a full rebuild (literals are not graph nodes).
            // Formula / blocked cells keep their nodes via set_cell / build.
            let keep = model
                .get_cell(dep)
                .is_some_and(|cell| cell.formula.is_some() || cell.blocked_reason.is_some());
            if !keep {
                self.dependencies.remove(dep);
            }
        }
        // Rebuild includes every formula / blocked cell even with no edges.
        // Re-seed any that incremental removal dropped while dependents linger.
        for sheet in &model.sheets {
            for (address, cell) in &sheet.cells {
                if cell.formula.is_none() && cell.blocked_reason.is_none() {
                    continue;
                }
                let current = key(&sheet.name, address);
                if !self.dependencies.contains_key(&current) {
                    self.set_cell(current, cell_precedents(model, &sheet.name, cell, names));
                    self.check_reference_limits()?;
                }
            }
        }
        for dep in self
            .dependencies
            .values()
            .flat_map(|deps| deps.iter().cloned())
            .collect::<BTreeSet<_>>()
        {
            self.dependencies.entry(dep).or_default();
        }
        self.check_cell_limit()
    }
    /// Removes a cell's own edges and returns the precedents it released.
    fn clear_cell(&mut self, current: &str) -> BTreeSet<String> {
        self.volatile.remove(current);
        self.errors.remove(current);
        self.range_precedents.remove(current);
        self.expanded_total -= self.expanded.remove(current).unwrap_or(0);
        let deps = self
            .dependencies
            .get_mut(current)
            .map(std::mem::take)
            .unwrap_or_default();
        self.edge_total -= deps.len();
        for dep in &deps {
            if let Some(dependents) = self.dependents.get_mut(dep) {
                dependents.remove(current);
                if dependents.is_empty() {
                    self.dependents.remove(dep);
                }
            }
        }
        deps
    }
    fn set_cell(&mut self, current: String, precedents: CellPrecedents) {
        if let Some(error) = precedents.error {
            self.errors.insert(current.clone(), error);
        } else if precedents.volatile {
            self.volatile.insert(current.clone());
        }
        if precedents.expanded > 0 {
            self.expanded.insert(current.clone(), precedents.expanded);
            self.expanded_total = self.expanded_total.saturating_add(precedents.expanded);
        }
        if !precedents.ranges.is_empty() {
            self.range_precedents
                .insert(current.clone(), precedents.ranges);
        }
        self.edge_total = self.edge_total.saturating_add(precedents.deps.len());
        for dep in &precedents.deps {
            self.dependents
                .entry(dep.clone())
                .or_default()
                .insert(current.clone());
            // Single-cell precedents get placeholder nodes for closure walks.
            self.dependencies.entry(dep.clone()).or_default();
        }
        self.dependencies.insert(current, precedents.deps);
    }
    fn check_reference_limits(&self) -> Result<(), ToolkitError> {
        if self.expanded_total > MAX_RANGE_EVAL_CELLS as u64 {
            return Err(ToolkitError::new(
                "resource_limit",
                format!("expanded workbook references exceed {MAX_RANGE_EVAL_CELLS} cells"),
            ));
        }
        if self.edge_total > MAX_DEPENDENCIES {
            return Err(ToolkitError::new(
                "resource_limit",
                format!("workbook exceeds {MAX_DEPENDENCIES} dependency edges"),
            ));
        }
        Ok(())
    }
    fn check_cell_limit(&self) -> Result<(), ToolkitError> {
        if self.dependencies.len() > MAX_WORKBOOK_CELLS {
            return Err(ToolkitError::new(
                "resource_limit",
                format!("populated and referenced workbook cells exceed {MAX_WORKBOOK_CELLS}"),
            ));
        }
        Ok(())
    }
    pub(crate) fn expanded_deps(&self, current: &str) -> BTreeSet<String> {
        let mut deps = self.dependencies.get(current).cloned().unwrap_or_default();
        if let Some(ranges) = self.range_precedents.get(current) {
            for (sheet, row_lo, col_lo, row_hi, col_hi) in ranges {
                for row in *row_lo..=*row_hi {
                    for col in *col_lo..=*col_hi {
                        deps.insert(key(sheet, &crate::encode_ref(col as usize, row as usize)));
                    }
                }
            }
        }
        deps
    }
    fn closure(&self, model: &WorkbookModel) -> Result<BTreeSet<String>, ToolkitError> {
        let (mut pending, expand_ranges) = if model.outputs.is_empty() {
            (
                self.dependencies
                    .keys()
                    .filter(|key| {
                        self.errors.contains_key(*key)
                            || model
                                .get_cell(key)
                                .is_some_and(|cell| cell.formula.is_some())
                    })
                    .cloned()
                    .collect::<Vec<_>>(),
                false,
            )
        } else {
            (
                model
                    .outputs
                    .values()
                    .map(|address| model.resolve(&address.sheet, &address.address))
                    .collect::<Result<Vec<_>, _>>()?,
                true,
            )
        };
        let mut selected = BTreeSet::new();
        while let Some(current) = pending.pop() {
            if selected.insert(current.clone()) {
                if expand_ranges {
                    pending.extend(self.expanded_deps(&current));
                } else if let Some(deps) = self.dependencies.get(&current) {
                    pending.extend(deps.iter().cloned());
                }
            }
        }
        Ok(selected)
    }
    fn formulas_covering(&self, cell_key: &str) -> Vec<String> {
        let Some((sheet, address)) = cell_key.rsplit_once('!') else {
            return Vec::new();
        };
        let Ok((column, row)) = crate::decode_ref(address) else {
            return Vec::new();
        };
        let row = row as u32;
        let column = column as u32;
        let mut hits = Vec::new();
        for (formula, ranges) in &self.range_precedents {
            for (range_sheet, r1, c1, r2, c2) in ranges {
                if range_sheet == sheet
                    && *r1 <= row
                    && row <= *r2
                    && *c1 <= column
                    && column <= *c2
                {
                    hits.push(formula.clone());
                    break;
                }
            }
        }
        hits
    }
    fn invalidated(&self, dirty: &BTreeSet<String>) -> BTreeSet<String> {
        let mut invalidated = dirty.clone();
        let mut pending = dirty.iter().cloned().collect::<Vec<_>>();
        while let Some(current) = pending.pop() {
            if let Some(dependents) = self.dependents.get(&current) {
                for dependent in dependents {
                    if invalidated.insert(dependent.clone()) {
                        pending.push(dependent.clone());
                    }
                }
            }
            for dependent in self.formulas_covering(&current) {
                if invalidated.insert(dependent.clone()) {
                    pending.push(dependent);
                }
            }
        }
        invalidated
    }
}
/// Inspect all formulas, including formulas outside the selected output closure.
pub fn inspect(model: &WorkbookModel) -> JsonValue {
    inspect_with_names(model, None)
}
/// [`inspect`] with the workbook's defined names expanded.
pub fn inspect_with_names(model: &WorkbookModel, names: Option<&DefinedNames>) -> JsonValue {
    inspect_with_names_at(model, names, 0)
}
/// [`inspect_with_names`] reporting `revision`. A model holds no revision, so
/// a stateless inspection reports 0 unless the caller read a legacy value
/// with [`read_document`] or holds a session's revision.
pub fn inspect_with_names_at(
    model: &WorkbookModel,
    names: Option<&DefinedNames>,
    revision: u64,
) -> JsonValue {
    if let Err(error) = model.validate() {
        return json!({"revision":revision,"diagnostics":[Diagnostic::for_key(error,None)]});
    }
    match Graph::build(model, names) {
        Err(error) => {
            json!({"revision":revision,"diagnostics":[Diagnostic::for_key(error,None)]})
        }
        Ok(graph) => {
            let mut reported: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
            for current in graph.dependencies.keys() {
                reported.insert(current.clone(), graph.expanded_deps(current));
            }
            for deps in reported.values().cloned().collect::<Vec<_>>() {
                for dep in deps {
                    reported.entry(dep).or_default();
                }
            }
            json!({"revision":revision,"sheets":model.sheets.iter().map(|sheet|json!({"id":sheet.id,"name":sheet.name,"populated_cells":sheet.cells.len()})).collect::<Vec<_>>(),"dependencies":reported,"diagnostics":graph.errors.into_iter().map(|(key,error)|Diagnostic::for_key(error,Some(&key))).collect::<Vec<_>>(),"inputs":model.inputs,"outputs":model.outputs})
        }
    }
}
fn seed_environment_value<'a>(
    model: &WorkbookModel,
    graph: &Graph,
    lookup: &impl Fn(&str) -> Option<&'a CalculatedValue>,
    key: &str,
    environment: &mut HashMap<String, crate::Value>,
) -> Result<(), ToolkitError> {
    if environment.contains_key(key) {
        return Ok(());
    }
    // A dependency with its own graph error was never calculated for this
    // caller; surface unsupported_dependency rather than the child's code.
    if graph.errors.contains_key(key) {
        return Err(ToolkitError::new(
            "unsupported_dependency",
            format!("dependency {key} could not be calculated"),
        ));
    }
    match lookup(key) {
        Some(CalculatedValue::Scalar(value)) => {
            environment.insert(key.to_owned(), value.to_engine());
            Ok(())
        }
        Some(CalculatedValue::Array { .. }) => Err(ToolkitError::new(
            "unsupported_array_reference",
            format!("worksheet dependency {key} is an array; spill projection is unsupported"),
        )),
        None => {
            if model
                .get_cell(key)
                .is_some_and(|cell| cell.formula.is_some())
            {
                return Err(ToolkitError::new(
                    "unsupported_dependency",
                    format!("dependency {key} could not be calculated"),
                ));
            }
            let value = model
                .get_cell(key)
                .map(|cell| cell.value.to_engine())
                .unwrap_or(crate::Value::Blank);
            environment.insert(key.to_owned(), value);
            Ok(())
        }
    }
}

fn evaluate_node<'a>(
    model: &WorkbookModel,
    graph: &Graph,
    current: &str,
    lookup: impl Fn(&str) -> Option<&'a CalculatedValue>,
    context: &CalcContext,
    names: Option<&DefinedNames>,
    lookup_caches: Option<&LookupCaches>,
) -> Result<CalculatedValue, ToolkitError> {
    if let Some(error) = graph.errors.get(current) {
        return Err(error.clone());
    }
    let Some(cell) = model.get_cell(current) else {
        return Ok(CalculatedValue::Scalar(CellValue::Blank));
    };
    let Some(formula) = &cell.formula else {
        return Ok(CalculatedValue::Scalar(cell.value.clone()));
    };
    let mut environment = HashMap::new();
    if let Some(deps) = graph.dependencies.get(current) {
        for dep in deps {
            seed_environment_value(model, graph, &lookup, dep, &mut environment)?;
        }
    }
    if let Some(ranges) = graph.range_precedents.get(current) {
        for (sheet, row_lo, col_lo, row_hi, col_hi) in ranges {
            for row in *row_lo..=*row_hi {
                for col in *col_lo..=*col_hi {
                    let dep = key(sheet, &crate::encode_ref(col as usize, row as usize));
                    seed_environment_value(model, graph, &lookup, &dep, &mut environment)?;
                }
            }
        }
    }
    let sheet = current.rsplit_once('!').unwrap().0;
    let mut cell_formulas = HashMap::new();
    for workbook_sheet in &model.sheets {
        for (address, cell) in &workbook_sheet.cells {
            if let Some(text) = &cell.formula {
                cell_formulas.insert(key(&workbook_sheet.name, address), text.clone());
            }
        }
    }
    let sheet_names: Vec<String> = model
        .sheets
        .iter()
        .map(|sheet| sheet.name.clone())
        .collect();
    match evaluate_result_with_workbook_meta(
        formula,
        &environment,
        sheet,
        Some(context),
        current,
        names,
        lookup_caches,
        Some(&cell_formulas),
        Some(sheet_names.as_slice()),
    ) {
        // Excel stores a scalar formula referring to an empty cell as numeric
        // zero. Authored blanks and array blanks remain distinct in the model.
        Ok(FormulaResult::Scalar(Value::Blank)) => {
            Ok(CalculatedValue::Scalar(CellValue::Number(0.0)))
        }
        Ok(value) => CalculatedValue::from_result(value),
        Err(error) => match error.excel_code() {
            Some(code) => Ok(CalculatedValue::Scalar(CellValue::Error {
                error: code.into(),
                message: None,
            })),
            None => Err(error.into()),
        },
    }
}
fn reserve_result(
    value: &CalculatedValue,
    materialized: &AtomicUsize,
    exhausted: &AtomicBool,
) -> Result<(), ToolkitError> {
    let cells = match value {
        CalculatedValue::Scalar(_) => 1,
        CalculatedValue::Array { rows } => rows.iter().map(Vec::len).sum(),
    };
    // Stable rustc deprecates fetch_update in favor of try_update, which is
    // still unstable on rust-version 1.88 (feature atomic_try_update).
    #[allow(deprecated)]
    let updated = materialized.fetch_update(Ordering::Relaxed, Ordering::Relaxed, |used| {
        used.checked_add(cells)
            .filter(|total| *total <= MAX_RESULT_CELLS)
    });
    if updated.is_err() {
        exhausted.store(true, Ordering::Relaxed);
        return Err(ToolkitError::new(
            "resource_limit",
            "calculation exceeds 100000 materialized result cells",
        ));
    }
    Ok(())
}
pub fn calculate(model: &WorkbookModel, workers: usize) -> CalculationReport {
    calculate_with(model, workers, &CalcContext::capture(0))
}
/// [`calculate`] with a pinned clock and seed for volatile functions.
pub fn calculate_with(
    model: &WorkbookModel,
    workers: usize,
    context: &CalcContext,
) -> CalculationReport {
    calculate_inner(
        model,
        0,
        workers,
        (None, None),
        &BTreeSet::new(),
        context,
        None,
    )
    .report
}
/// One pass: the report both report shapes share, and what the session needs
/// beside it. None of this is written into either report.
struct PassOutcome {
    report: CalculationReport,
    /// The pass returned before every cell of its closure was evaluated,
    /// reused from the base or given its own diagnostic: the whole graph was
    /// refused, the result budget ran out, or a worker failed. Such a pass is
    /// returned to the caller and never published (spec 05, "a failure
    /// publishes nothing").
    ended_early: bool,
    /// Formula cells in the pass's closure with a key in `report.values`.
    calculated_formulas: u64,
    /// Formula cells in the pass's closure without one. A pass refused before
    /// its closure was known counts every formula cell in the workbook here,
    /// as the Python engine does.
    unresolved_formulas: u64,
}
impl PassOutcome {
    /// Every exit of a pass comes through here, so every report, completed
    /// or ended early, has its evaluated cells sorted and unique and its
    /// diagnostics in (sheet, address, code, message) order.
    fn close(
        mut report: CalculationReport,
        model: &WorkbookModel,
        closure: Option<&BTreeSet<String>>,
        ended_early: bool,
    ) -> Self {
        report.evaluated_cells.sort();
        report.evaluated_cells.dedup();
        report.diagnostics.sort_by(|a, b| {
            (&a.sheet, &a.address, &a.code, &a.message)
                .cmp(&(&b.sheet, &b.address, &b.code, &b.message))
        });
        let (mut calculated_formulas, mut unresolved_formulas) = (0, 0);
        let mut count = |current: &str| {
            if report.values.contains_key(current) {
                calculated_formulas += 1;
            } else {
                unresolved_formulas += 1;
            }
        };
        match closure {
            Some(closure) => closure
                .iter()
                .filter(|current| {
                    model
                        .get_cell(current)
                        .is_some_and(|cell| cell.formula.is_some())
                })
                .for_each(|current| count(current)),
            None => {
                for sheet in &model.sheets {
                    for (address, cell) in &sheet.cells {
                        if cell.formula.is_some() {
                            count(&key(&sheet.name, address));
                        }
                    }
                }
            }
        }
        Self {
            report,
            ended_early,
            calculated_formulas,
            unresolved_formulas,
        }
    }
}
/// `revision` is the session revision the pass read (0 for a stateless call);
/// the model holds none.
fn calculate_inner(
    model: &WorkbookModel,
    revision: u64,
    workers: usize,
    basis: (Option<&CalculationReport>, Option<&Graph>),
    dirty: &BTreeSet<String>,
    context: &CalcContext,
    names: Option<&DefinedNames>,
) -> PassOutcome {
    let mut report = CalculationReport {
        revision,
        ..CalculationReport::default()
    };
    let (previous, cached) = basis;
    let built;
    let graph = if let Some(graph) = cached {
        graph
    } else {
        built = match validate_inputs(model, &BTreeMap::new())
            .and_then(|_| Graph::build(model, names))
        {
            Ok(graph) => graph,
            Err(error) => {
                report.diagnostics.push(Diagnostic::for_key(error, None));
                return PassOutcome::close(report, model, None, true);
            }
        };
        &built
    };
    let selected = match graph.closure(model) {
        Ok(selected) => selected,
        Err(error) => {
            report.diagnostics.push(Diagnostic::for_key(error, None));
            return PassOutcome::close(report, model, None, true);
        }
    };
    // A volatile formula is dirty on every pass; one context serves the pass.
    if graph
        .volatile
        .iter()
        .any(|current| selected.contains(current))
    {
        report.calc = Some(*context);
    }
    let mut dirty = dirty.clone();
    dirty.extend(graph.volatile.iter().cloned());
    let invalidated = graph.invalidated(&dirty);
    let reverse = &graph.dependents;
    let mut remaining: BTreeMap<&str, usize> = selected
        .iter()
        .map(|current| {
            (
                current.as_str(),
                graph.dependencies.get(current).map_or(0, BTreeSet::len),
            )
        })
        .collect();
    let mut ready = remaining
        .iter()
        .filter(|(_, count)| **count == 0)
        .map(|(key, _)| *key)
        .collect::<Vec<_>>();
    let worker_count = workers.clamp(1, MAX_WORKERS);
    let materialized = AtomicUsize::new(0);
    let exhausted = AtomicBool::new(false);
    let lookup_caches = LookupCaches::default();
    let mut worker_failed = false;
    while !ready.is_empty() {
        ready.sort();
        let mut evaluate = Vec::new();
        for &current in &ready {
            if let Some(value) = previous
                .filter(|_| !invalidated.contains(current))
                .and_then(|old| old.values.get(current))
            {
                if let Err(error) = reserve_result(value, &materialized, &exhausted) {
                    report
                        .diagnostics
                        .push(Diagnostic::for_key(error, Some(current)));
                    return PassOutcome::close(report, model, Some(&selected), true);
                }
                report.values.insert(current.to_owned(), value.clone());
            } else if model
                .get_cell(current)
                .is_some_and(|cell| cell.formula.is_some())
                && !graph.errors.contains_key(current)
            {
                evaluate.push(current);
            } else {
                match evaluate_node(
                    model,
                    graph,
                    current,
                    |key| report.values.get(key),
                    context,
                    names,
                    Some(&lookup_caches),
                ) {
                    Ok(value) => {
                        if let Err(error) = reserve_result(&value, &materialized, &exhausted) {
                            report
                                .diagnostics
                                .push(Diagnostic::for_key(error, Some(current)));
                            return PassOutcome::close(report, model, Some(&selected), true);
                        }
                        report.values.insert(current.to_owned(), value);
                    }
                    Err(error) => report
                        .diagnostics
                        .push(Diagnostic::for_key(error, Some(current))),
                }
            }
        }
        let execute_chunk = |chunk: &[&str]| {
            let mut results = Vec::new();
            for &current in chunk {
                if exhausted.load(Ordering::Relaxed) {
                    break;
                }
                let result = evaluate_node(
                    model,
                    graph,
                    current,
                    |key| report.values.get(key),
                    context,
                    names,
                    Some(&lookup_caches),
                )
                .and_then(|value| {
                    reserve_result(&value, &materialized, &exhausted)?;
                    Ok(value)
                });
                results.push((current.to_owned(), result));
            }
            results
        };
        let results = if worker_count == 1 || evaluate.len() < 2 {
            execute_chunk(&evaluate)
        } else {
            std::thread::scope(|scope| {
                let chunk_size = evaluate.len().div_ceil(worker_count);
                let handles = evaluate
                    .chunks(chunk_size)
                    .map(|chunk| scope.spawn(|| execute_chunk(chunk)))
                    .collect::<Vec<_>>();
                let mut results = Vec::new();
                for handle in handles {
                    match handle.join() {
                        Ok(mut chunk) => results.append(&mut chunk),
                        Err(_) => results.push((
                            String::new(),
                            Err(ToolkitError::new(
                                "worker_failure",
                                "calculation worker failed",
                            )),
                        )),
                    }
                }
                results
            })
        };
        for (current, result) in results {
            if current.is_empty() {
                // A failed worker: its cells have neither a value nor a
                // diagnostic of their own.
                worker_failed = true;
            } else {
                report.evaluated_cells.push(current.clone());
            }
            match result {
                Ok(value) => {
                    report.values.insert(current, value);
                }
                Err(error) => report
                    .diagnostics
                    .push(Diagnostic::for_key(error, Some(&current))),
            }
        }
        if exhausted.load(Ordering::Relaxed) {
            return PassOutcome::close(report, model, Some(&selected), true);
        }
        let mut next = Vec::new();
        for current in ready {
            if let Some(dependents) = reverse.get(current) {
                for dependent in dependents {
                    if let Some(count) = remaining.get_mut(dependent.as_str()) {
                        *count -= 1;
                        if *count == 0 {
                            next.push(dependent.as_str());
                        }
                    }
                }
            }
        }
        ready = next;
    }
    // A positive count after draining every ready layer identifies a cycle
    // or a cell blocked by one. No second set of all finished keys is needed.
    for (current, count) in remaining {
        if count == 0 {
            continue;
        }
        report.diagnostics.push(Diagnostic::for_key(
            ToolkitError::new(
                "dependency_cycle",
                "cell is part of, or depends on, a circular reference",
            ),
            Some(current),
        ));
    }
    let output_materialized = AtomicUsize::new(0);
    for (name, address) in &model.outputs {
        if let Ok(current) = model.resolve(&address.sheet, &address.address)
            && let Some(value) = report.values.get(&current)
        {
            if let Err(error) = reserve_result(value, &output_materialized, &exhausted) {
                report
                    .diagnostics
                    .push(Diagnostic::for_key(error, Some(&current)));
                break;
            }
            report.outputs.insert(name.clone(), value.clone());
        }
    }
    PassOutcome::close(report, model, Some(&selected), worker_failed)
}

struct SessionState {
    model: Arc<WorkbookModel>,
    graph: Option<Arc<Graph>>,
    /// The session revision: 0 or the constructor's seed, plus one per
    /// committed non-empty edit batch. The model document holds none.
    revision: u64,
    published: Option<Arc<CalculationReport>>,
    /// The most recent batch changed only existing literals.
    literal_edit: bool,
    /// A complete scalar baseline needs exactly one result slot per node.
    scalar_baseline: bool,
    dirty: BTreeSet<String>,
    /// `Sheet!A1` keys whose value or formula this session (or the session it
    /// was forked from) wrote.
    authored: BTreeSet<String>,
    /// Offset from UTC, in minutes, for NOW and TODAY (default 0: UTC).
    utc_offset_minutes: i32,
    /// The imported workbook's defined names: read-only, never edited.
    names: Option<Arc<DefinedNames>>,
    /// The revision the session opened at: the version of every cell no
    /// edit has written since.
    opened_revision: u64,
    /// Per-cell version index: canonical `Sheet!A1` key -> the revision of
    /// the last applied edit batch that wrote the cell (value, formula,
    /// style or removal). Maintained by `apply` under this lock, so a lookup
    /// is O(1) and always agrees with the session revision. Calculation never
    /// touches it: a recalculated value (TODAY, RAND, a changed precedent)
    /// does not bump its cell's version.
    cell_revisions: HashMap<String, u64>,
}
/// What a pass read under the session lock before calculating outside it.
pub(crate) struct PassInput {
    scalar_edit: bool,
    model: Arc<WorkbookModel>,
    graph: Option<Arc<Graph>>,
    revision: u64,
    previous: Option<Arc<CalculationReport>>,
    dirty: BTreeSet<String>,
    names: Option<Arc<DefinedNames>>,
    authored: BTreeSet<String>,
}
impl PassInput {
    fn evaluate(&self, workers: usize, context: &CalcContext) -> PassOutcome {
        calculate_inner(
            &self.model,
            self.revision,
            workers,
            (self.previous.as_deref(), self.graph.as_deref()),
            &self.dirty,
            context,
            self.names.as_deref(),
        )
    }
}
/// One calculation pass with what it read, for a report builder that needs
/// more than the legacy report (`session::report_v2`).
#[derive(Clone, Debug, PartialEq)]
pub struct CalculationPass {
    /// The legacy report, as `calculate_with` returns it.
    pub report: CalculationReport,
    /// The model the pass read.
    pub model: WorkbookModel,
    /// Revision of the published report the pass used as its incremental
    /// base, or `None` on a full pass.
    pub base_revision: Option<u64>,
    pub context: CalcContext,
    /// `Sheet!A1` keys this session had written when the pass read the model.
    pub authored: BTreeSet<String>,
    /// Formula cells in the pass's closure that have a value.
    pub calculated_formulas: u64,
    /// Formula cells in the pass's closure that have none.
    pub unresolved_formulas: u64,
    /// The pass returned before covering its closure and was not published.
    pub ended_early: bool,
}
/// Clones share one synchronized transient session. Calculation holds no write
/// lock while evaluating; publication checks the source revision again.
#[derive(Clone)]
pub struct Session {
    state: Arc<Mutex<SessionState>>,
}
impl Session {
    /// Locks the shared state, recovering it if a panic poisoned the mutex.
    /// Recovery is sound because every fallible step under the lock works on
    /// a private copy (`apply` builds and validates a candidate model,
    /// `publish` clones the report) and only infallible field moves follow,
    /// so an unwinding thread cannot leave the model, its revision, the
    /// published report and the dirty set half-updated. Without this, one
    /// panic would turn every later call on any clone into a panic through
    /// PyO3.
    fn state(&self) -> MutexGuard<'_, SessionState> {
        self.state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }
    pub fn new(model: WorkbookModel) -> Result<Self, ToolkitError> {
        Self::with_names_at(model, None, 0)
    }
    /// A session whose formulas may use the workbook's defined names. The
    /// names are read-only: no edit adds, changes or removes one.
    pub fn with_names(
        model: WorkbookModel,
        names: Option<DefinedNames>,
    ) -> Result<Self, ToolkitError> {
        Self::with_names_at(model, names, 0)
    }
    /// [`Session::with_names`] starting at `revision` instead of 0: for a
    /// detached copy of a session that must answer at its revision, and for
    /// a v1 document that carried a legacy `revision` (see [`read_document`]).
    pub fn with_names_at(
        model: WorkbookModel,
        names: Option<DefinedNames>,
        revision: u64,
    ) -> Result<Self, ToolkitError> {
        model.validate()?;
        Ok(Self {
            state: Arc::new(Mutex::new(SessionState {
                model: Arc::new(model),
                graph: None,
                revision,
                published: None,
                literal_edit: false,
                scalar_baseline: false,
                dirty: BTreeSet::new(),
                authored: BTreeSet::new(),
                utc_offset_minutes: 0,
                names: names.map(Arc::new),
                opened_revision: revision,
                cell_revisions: HashMap::new(),
            })),
        })
    }
    /// A detached copy: the same model, names, offset, revision and authored
    /// cells in new state, with nothing published. Unlike `clone`, which
    /// shares one session, an edit on the fork never reaches this session.
    pub fn fork(&self) -> Session {
        let state = self.state();
        Session {
            state: Arc::new(Mutex::new(SessionState {
                model: state.model.clone(),
                graph: state.graph.clone(),
                revision: state.revision,
                published: None,
                literal_edit: false,
                scalar_baseline: false,
                dirty: BTreeSet::new(),
                authored: state.authored.clone(),
                utc_offset_minutes: state.utc_offset_minutes,
                names: state.names.clone(),
                opened_revision: state.opened_revision,
                cell_revisions: state.cell_revisions.clone(),
            })),
        }
    }
    /// The session's defined names, if it has any table.
    pub fn names(&self) -> Option<DefinedNames> {
        self.state().names.as_deref().cloned()
    }
    pub fn snapshot(&self) -> WorkbookModel {
        self.snapshot_with_revision().0
    }
    /// The model and the revision it is at, read under one lock. The model
    /// holds no revision, so two separate reads could pair a model with the
    /// revision of a later edit.
    pub fn snapshot_with_revision(&self) -> (WorkbookModel, u64) {
        let (model, revision) = self.shared_snapshot();
        (Arc::unwrap_or_clone(model), revision)
    }
    /// A read-only snapshot that shares storage until the next edit.
    pub(crate) fn shared_snapshot(&self) -> (Arc<WorkbookModel>, u64) {
        let state = self.state();
        (state.model.clone(), state.revision)
    }
    /// The current revision, read under the lock without cloning the model.
    pub fn revision(&self) -> u64 {
        self.state().revision
    }
    /// Resolve a sheet name (case-insensitive) and A1 address to the canonical
    /// `Sheet!A1` key the calculation report uses.
    pub fn resolve_key(&self, sheet: &str, address: &str) -> Result<String, ToolkitError> {
        self.state().model.resolve(sheet, address)
    }
    /// Copy only the named cells (canonical `Sheet!A1` keys), not the model.
    pub fn read_cells(&self, keys: &[String]) -> Vec<Option<Cell>> {
        let state = self.state();
        keys.iter()
            .map(|key| state.model.get_cell(key).cloned())
            .collect()
    }
    /// The revision the session opened at. A cell no edit has written since
    /// has this version.
    pub fn opened_revision(&self) -> u64 {
        self.state().opened_revision
    }
    /// The current revision and each named cell's version (canonical
    /// `Sheet!A1` keys), read under one lock so a later
    /// `apply(.., Some(revision))` either sees exactly these versions or is
    /// refused with `revision_conflict`. A cell's version is the revision of
    /// the last applied edit that wrote it, or the opening revision.
    pub fn cell_revisions(&self, keys: &[String]) -> (u64, Vec<u64>) {
        let state = self.state();
        let versions = keys
            .iter()
            .map(|key| {
                state
                    .cell_revisions
                    .get(key)
                    .copied()
                    .unwrap_or(state.opened_revision)
            })
            .collect();
        (state.revision, versions)
    }
    /// Every cell an edit has written in this session, with its version.
    /// Cells absent from the map have the opening revision.
    pub fn written_cell_revisions(&self) -> BTreeMap<String, u64> {
        self.state()
            .cell_revisions
            .iter()
            .map(|(key, revision)| (key.clone(), *revision))
            .collect()
    }
    pub fn published(&self) -> Option<CalculationReport> {
        let state = self.state();
        state
            .published
            .as_deref()
            .filter(|report| report.revision == state.revision)
            .cloned()
    }
    pub fn apply(
        &self,
        edits: Vec<Edit>,
        expected_revision: Option<u64>,
    ) -> Result<u64, ToolkitError> {
        Self::apply_locked(&mut self.state(), edits, expected_revision)
    }
    /// Validate named input values against their bindings and commit them as
    /// one batch. The revision check, the validation and the commit share one
    /// lock, so no other edit can land between them.
    pub fn set_inputs(
        &self,
        values: &BTreeMap<String, CellValue>,
        expected_revision: Option<u64>,
    ) -> Result<u64, ToolkitError> {
        let mut state = self.state();
        if expected_revision.is_some_and(|expected| expected != state.revision) {
            return Err(ToolkitError::new(
                "revision_conflict",
                "model revision conflict",
            ));
        }
        let edits = validate_inputs(&state.model, values)?;
        let revision = state.revision;
        Self::apply_locked(&mut state, edits, Some(revision))
    }
    /// Existing literals in a validated unbound model cannot change any
    /// graph edge. Defer all other cases to the general validator so mixed
    /// batches retain their error ordering and atomicity.
    fn literal_batch<'a>(
        state: &SessionState,
        edits: &'a [Edit],
    ) -> Option<BTreeMap<String, &'a CellValue>> {
        if state.graph.is_none() || !state.model.inputs.is_empty() {
            return None;
        }
        let mut batch = BTreeMap::new();
        for edit in edits {
            let value = edit.value.as_ref()?;
            if edit.formula.is_some() || edit.style.is_some() || edit.restore_absent {
                return None;
            }
            let target = state.model.resolve(&edit.sheet, &edit.address).ok()?;
            let cell = state.model.get_cell(&target)?;
            if cell.formula.is_some() || cell.blocked_reason.is_some() {
                return None;
            }
            value.validate().ok()?;
            if batch.insert(target, value).is_some() {
                return None;
            }
        }
        Some(batch)
    }
    /// The body of `apply`, on state the caller has locked.
    fn apply_locked(
        state: &mut SessionState,
        edits: Vec<Edit>,
        expected_revision: Option<u64>,
    ) -> Result<u64, ToolkitError> {
        if edits.len() > MAX_EDIT_BATCH {
            return Err(ToolkitError::new(
                "resource_limit",
                "edit batch exceeds 10000 edits",
            ));
        }
        if expected_revision.is_some_and(|expected| expected != state.revision) {
            return Err(ToolkitError::new(
                "revision_conflict",
                format!("expected revision does not match {}", state.revision),
            ));
        }
        if edits.is_empty() {
            return Ok(state.revision);
        }
        if let Some(batch) = Self::literal_batch(state, &edits) {
            let next = state
                .revision
                .checked_add(1)
                .ok_or_else(|| ToolkitError::new("resource_limit", "revision counter exhausted"))?;
            let model = Arc::make_mut(&mut state.model);
            for (target, value) in batch {
                let (name, addr) = target.rsplit_once('!').unwrap();
                let sheet = model.sheets.iter_mut().find(|s| s.name == name).unwrap();
                let cell = sheet.cells.get_mut(addr).unwrap();
                cell.value = value.clone();
                cell.cached_value = None;
                state.cell_revisions.insert(target.clone(), next);
                state.dirty.insert(target.clone());
                state.authored.insert(target);
            }
            state.literal_edit = true;
            state.revision = next;
            return Ok(next);
        }
        let mut candidate = state.model.as_ref().clone();
        let mut changed = BTreeSet::new();
        // Keys this batch gives a value or formula, and keys it makes absent.
        let mut written = BTreeSet::new();
        let mut removed = BTreeSet::new();
        for edit in edits {
            let empty = edit.value.is_none() && edit.formula.is_none() && edit.style.is_none();
            if edit.restore_absent && !empty {
                return Err(ToolkitError::new(
                    "invalid_edit",
                    "an absent-restoring edit cannot also set a value, formula or style",
                ));
            }
            if (edit.value.is_some() && edit.formula.is_some()) || (empty && !edit.restore_absent) {
                return Err(ToolkitError::new(
                    "invalid_edit",
                    "edit requires one value or formula, optionally a style, or a style alone",
                ));
            }
            let target = candidate.resolve(&edit.sheet, &edit.address)?;
            if !changed.insert(target.clone()) {
                return Err(ToolkitError::new(
                    "invalid_edit",
                    "a batch may edit each cell only once",
                ));
            }
            let (sheet_name, address) = target.rsplit_once('!').unwrap();
            let sheet = candidate
                .sheets
                .iter_mut()
                .find(|sheet| sheet.name == sheet_name)
                .unwrap();
            if edit.restore_absent {
                if let Some(cell) = sheet.cells.get(address)
                    && cell.blocked_reason.is_some()
                {
                    return Err(ToolkitError::new(
                        "unsupported_edit",
                        format!("{target} contains preserved-only content"),
                    ));
                }
                sheet.cells.remove(address);
                removed.insert(target.clone());
                continue;
            }
            let cell = sheet.cells.entry(address.into()).or_default();
            if cell.blocked_reason.is_some() {
                return Err(ToolkitError::new(
                    "unsupported_edit",
                    format!("{target} contains preserved-only content"),
                ));
            }
            if edit.value.is_some() || edit.formula.is_some() {
                written.insert(target.clone());
            }
            if let Some(value) = edit.value {
                cell.value = value;
                cell.formula = None;
                cell.cached_value = None;
            }
            if let Some(formula) = edit.formula {
                Expression::parse_with_names(&formula, state.names.as_deref(), sheet_name)?;
                cell.value = CellValue::Blank;
                cell.formula = Some(formula);
                cell.cached_value = None;
            }
            if let Some(style) = edit.style {
                cell.style = Some(style);
            }
        }
        validate_inputs(&candidate, &BTreeMap::new())?;
        let graph = if let Some(cached) = state.graph.as_deref() {
            let mut graph = cached.clone();
            graph.update(&candidate, &changed, state.names.as_deref())?;
            graph
        } else {
            Graph::build(&candidate, state.names.as_deref())?
        };
        let next = state
            .revision
            .checked_add(1)
            .ok_or_else(|| ToolkitError::new("resource_limit", "revision counter exhausted"))?;
        state.literal_edit = false;
        state.model = Arc::new(candidate);
        state.graph = Some(Arc::new(graph));
        state.revision = next;
        for key in &changed {
            state.cell_revisions.insert(key.clone(), next);
        }
        state.dirty.extend(changed);
        for target in &removed {
            state.authored.remove(target);
        }
        state.authored.extend(written);
        Ok(next)
    }
    /// The session's offset from UTC in minutes (east positive).
    pub fn utc_offset_minutes(&self) -> i32 {
        self.state().utc_offset_minutes
    }
    /// Set the offset NOW and TODAY read the clock at, within +/-14:00.
    pub fn set_utc_offset_minutes(&self, minutes: i32) -> Result<(), ToolkitError> {
        crate::volatile::check_offset(minutes)
            .map_err(|message| ToolkitError::new("invalid_request", message))?;
        self.state().utc_offset_minutes = minutes;
        Ok(())
    }
    /// Capture a context at the session offset and calculate.
    pub fn calculate(&self, workers: usize) -> CalculationReport {
        let context = CalcContext::capture(self.utc_offset_minutes());
        self.calculate_with(workers, &context)
    }
    /// Calculate with a pinned clock and seed (replay, undo, tests).
    pub fn calculate_with(&self, workers: usize, context: &CalcContext) -> CalculationReport {
        self.finish_report(self.capture_pass(false), workers, context)
    }
    fn finish_report(
        &self,
        mut input: PassInput,
        workers: usize,
        context: &CalcContext,
    ) -> CalculationReport {
        if workers <= 1
            && let Some((_, published)) = self.patch_scalars(&mut input, None, context)
        {
            return Arc::unwrap_or_clone(published);
        }
        // Keep the original snapshot if an edit overtook the scalar pass.
        // The caller must see its own values and stale flag on every path.
        let outcome = input.evaluate(workers, context);
        self.publish(outcome.report, outcome.ended_early)
    }
    /// Recalculate only the dirty subgraph of a complete scalar baseline.
    /// Read precedents from the session's last immutable published report.
    /// On a changed shape, diagnostic, array, volatile formula or concurrent
    /// publication, fall back to the regular pass before changing any value.
    pub(crate) fn scalar_update(
        &self,
        revision: u64,
        baseline_len: usize,
        context: &CalcContext,
    ) -> Option<CalculationReport> {
        self.patch_scalars(
            &mut self.capture_pass(false),
            Some((revision, baseline_len)),
            context,
        )
        .map(|(delta, _)| delta)
    }
    /// The browser only needs the delta. A regular session caller needs the
    /// entire immutable result from this same publication, even if a later
    /// edit lands before the caller finishes copying the values.
    fn patch_scalars(
        &self,
        input: &mut PassInput,
        expected: Option<(u64, usize)>,
        context: &CalcContext,
    ) -> Option<(CalculationReport, Arc<CalculationReport>)> {
        let revision = input.revision;
        let graph = input.graph.as_deref()?;
        let previous = input.previous.as_ref()?;
        let model = input.model.as_ref();
        if expected.is_some_and(|pair| pair != (revision, graph.dependencies.len()))
            || previous.revision.checked_add(1) != Some(revision)
            || !input.scalar_edit
            || !model.outputs.is_empty()
            || !graph.volatile.is_empty()
            || previous.values.len() != graph.dependencies.len()
            || input.dirty.is_empty()
        {
            return None;
        }
        let pending = graph.invalidated(&input.dirty);
        // Single-cell edges plus dirty compact-range members (mirror Python
        // `_refresh_scalars.pending_deps`) so SUM(A1:A3) cannot evaluate in the
        // same wave as a dirty A2 that is also published in previous.values.
        let pending_deps = |cell_key: &str| -> BTreeSet<String> {
            let mut deps = graph
                .dependencies
                .get(cell_key)
                .into_iter()
                .flatten()
                .filter(|dep| pending.contains(*dep))
                .cloned()
                .collect::<BTreeSet<_>>();
            if let Some(ranges) = graph.range_precedents.get(cell_key) {
                for (sheet, row_lo, col_lo, row_hi, col_hi) in ranges {
                    for row in *row_lo..=*row_hi {
                        for col in *col_lo..=*col_hi {
                            let member = key(sheet, &crate::encode_ref(col as usize, row as usize));
                            if pending.contains(&member) {
                                deps.insert(member);
                            }
                        }
                    }
                }
            }
            deps
        };
        let mut remaining = BTreeMap::new();
        let mut ready = Vec::new();
        for cell in &pending {
            let count = pending_deps(cell).len();
            if count == 0 {
                ready.push(cell.clone());
            }
            remaining.insert(cell.clone(), count);
        }
        let mut update = CalculationReport {
            revision,
            ..Default::default()
        };
        let lookup_caches = LookupCaches::default();
        while let Some(current) = ready.pop() {
            let value = evaluate_node(
                model,
                graph,
                &current,
                |key| update.values.get(key).or_else(|| previous.values.get(key)),
                context,
                input.names.as_deref(),
                Some(&lookup_caches),
            )
            .ok()?;
            if !matches!(value, CalculatedValue::Scalar(_)) {
                return None;
            }
            if model
                .get_cell(&current)
                .is_some_and(|cell| cell.formula.is_some())
            {
                update.evaluated_cells.push(current.clone());
            }
            update.values.insert(current.clone(), value);
            let mut woken = BTreeSet::new();
            if let Some(dependents) = graph.dependents.get(&current) {
                woken.extend(dependents.iter().cloned());
            }
            woken.extend(graph.formulas_covering(&current));
            for dependent in woken {
                let Some(count) = remaining.get_mut(&dependent) else {
                    continue;
                };
                *count -= 1;
                if *count == 0 {
                    ready.push(dependent);
                }
            }
        }
        if update.values.len() != pending.len() {
            return None;
        }
        update.evaluated_cells.sort();
        let mut state = self.state();
        if state.revision != revision {
            return None;
        }
        let published = state.published.as_mut()?;
        if published.revision.checked_add(1) != Some(revision) {
            return None;
        }
        // Release our reader only after the last possible fallback.
        input.previous = None;
        let report = Arc::make_mut(published);
        report.values.extend(update.values.clone());
        report.evaluated_cells.clone_from(&update.evaluated_cells);
        report.revision = revision;
        let complete = published.clone();
        state.dirty.clear();
        Some((update, complete))
    }
    /// One pass, published like `calculate_with`, returned with what it read.
    pub fn calculate_pass(&self, workers: usize, context: &CalcContext) -> CalculationPass {
        self.finish_pass(self.begin_pass(), workers, context)
    }
    /// Read what a pass needs under the lock. Split from `finish_pass` so a
    /// test can commit an edit between the read and the publication.
    pub(crate) fn begin_pass(&self) -> PassInput {
        self.capture_pass(true)
    }
    fn capture_pass(&self, include_provenance: bool) -> PassInput {
        let mut state = self.state();
        // A graph is cached only for a fully valid pass input. Invalid
        // models follow the ordinary diagnostic path and stay repairable.
        if state.graph.is_none()
            && validate_inputs(&state.model, &BTreeMap::new()).is_ok()
            && let Ok(graph) = Graph::build(&state.model, state.names.as_deref())
        {
            state.graph = Some(Arc::new(graph));
        }
        PassInput {
            scalar_edit: state.literal_edit && state.scalar_baseline,
            model: state.model.clone(),
            graph: state.graph.clone(),
            revision: state.revision,
            previous: state.published.clone(),
            dirty: state.dirty.clone(),
            names: state.names.clone(),
            authored: if include_provenance {
                state.authored.clone()
            } else {
                BTreeSet::new()
            },
        }
    }
    /// Calculate outside the lock, then publish under it.
    pub(crate) fn finish_pass(
        &self,
        input: PassInput,
        workers: usize,
        context: &CalcContext,
    ) -> CalculationPass {
        let outcome = input.evaluate(workers, context);
        let ended_early = outcome.ended_early;
        CalculationPass {
            report: self.publish(outcome.report, ended_early),
            model: Arc::unwrap_or_clone(input.model),
            base_revision: input.previous.map(|report| report.revision),
            context: *context,
            authored: input.authored,
            calculated_formulas: outcome.calculated_formulas,
            unresolved_formulas: outcome.unresolved_formulas,
            ended_early,
        }
    }
    /// A pass at an older revision is marked stale. A pass that ended early
    /// is returned as it is. Neither replaces the published report or clears
    /// the dirty set.
    fn publish(&self, mut report: CalculationReport, ended_early: bool) -> CalculationReport {
        let mut state = self.state();
        if state.revision != report.revision {
            report.stale = true;
        } else if !ended_early {
            state.scalar_baseline = report.diagnostics.is_empty()
                && report
                    .values
                    .values()
                    .all(|v| matches!(v, CalculatedValue::Scalar(_)));
            state.published = Some(Arc::new(report.clone()));
            state.dirty.clear();
        }
        report
    }
}

/// Public-safe operating model: each forecast row incurs the same fixed cost.
/// Break-even is #N/A when the contribution margin is not positive; zero units
/// would incorrectly claim the operation can cover its fixed costs.
pub fn operating_scenario() -> WorkbookModel {
    let mut assumptions = Sheet::new("Assumptions");
    let mut forecast = Sheet::new("Forecast");
    let header = Style {
        bold: Some(true),
        font_color: Some("FFFFFF".into()),
        fill_color: Some("19324D".into()),
        ..Style::default()
    };
    let money = Style {
        number_format: Some("$#,##0.00;[Red]($#,##0.00)".into()),
        ..Style::default()
    };
    for (row, label, value) in [
        (1, "Unit price", 20.0),
        (2, "Unit variable cost", 8.0),
        (3, "Fixed cost per period", 1000.0),
    ] {
        assumptions.cells.insert(
            format!("A{row}"),
            Cell::value(CellValue::Text(label.into())),
        );
        assumptions.cells.insert(
            format!("B{row}"),
            Cell {
                style: Some(Style {
                    fill_color: Some("E8F2FF".into()),
                    ..money.clone()
                }),
                ..Cell::value(CellValue::Number(value))
            },
        );
    }
    for (column, label) in [
        ("A", "Period"),
        ("B", "Quantity"),
        ("C", "Revenue"),
        ("D", "Variable costs"),
        ("E", "Profit"),
        ("F", "Summary outputs"),
    ] {
        forecast.cells.insert(
            format!("{column}1"),
            Cell {
                style: Some(header.clone()),
                ..Cell::value(CellValue::Text(label.into()))
            },
        );
    }
    for (row, quantity) in [(2, 100.0), (3, 120.0), (4, 150.0)] {
        forecast.cells.insert(
            format!("A{row}"),
            Cell::value(CellValue::Text(format!("Period {}", row - 1))),
        );
        forecast
            .cells
            .insert(format!("B{row}"), Cell::value(CellValue::Number(quantity)));
        for (column, source) in [
            ("C", "=B2*Assumptions!$B$1"),
            ("D", "=B2*Assumptions!$B$2"),
            ("E", "=C2-D2-Assumptions!$B$3"),
        ] {
            forecast.cells.insert(
                format!("{column}{row}"),
                Cell {
                    style: Some(money.clone()),
                    ..Cell::formula(
                        copy_formula(source, row - 2, 0).expect("scenario references are valid"),
                    )
                },
            );
        }
    }
    forecast.cells.insert(
        "F2".into(),
        Cell {
            style: Some(money.clone()),
            ..Cell::formula("=SUM(C2:C4)")
        },
    );
    forecast.cells.insert(
        "F3".into(),
        Cell {
            style: Some(money),
            ..Cell::formula("=SUM(E2:E4)")
        },
    );
    forecast.cells.insert("F4".into(),Cell{style:Some(Style{number_format:Some("0.00".into()),..Style::default()}),..Cell::formula("=IF(Assumptions!B1>Assumptions!B2,Assumptions!B3/(Assumptions!B1-Assumptions!B2),NA())")});
    for (address, label) in [
        ("G2", "Total revenue"),
        ("G3", "Total profit"),
        ("G4", "Break-even units per period"),
    ] {
        forecast
            .cells
            .insert(address.into(), Cell::value(CellValue::Text(label.into())));
    }
    assumptions
        .column_widths
        .extend([("A".into(), 26.0), ("B".into(), 18.0)]);
    for col in ["A", "B", "C", "D", "E", "F"] {
        forecast.column_widths.insert(col.into(), 20.0);
    }
    forecast.column_widths.insert("G".into(), 32.0);
    WorkbookModel {
        schema_version: 1,
        sheets: vec![assumptions, forecast],
        inputs: [
            (
                "unit_price".into(),
                InputBinding::number("Assumptions", "B1", Some(0.0), None),
            ),
            (
                "unit_cost".into(),
                InputBinding::number("Assumptions", "B2", Some(0.0), None),
            ),
            (
                "fixed_cost".into(),
                InputBinding::number("Assumptions", "B3", Some(0.0), None),
            ),
        ]
        .into(),
        outputs: [
            ("revenue".into(), CellAddress::new("Forecast", "F2")),
            ("profit".into(), CellAddress::new("Forecast", "F3")),
            (
                "break_even_units".into(),
                CellAddress::new("Forecast", "F4"),
            ),
        ]
        .into(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::DefinedName;
    fn model(cells: &[(&str, Cell)], outputs: &[(&str, &str)]) -> WorkbookModel {
        let mut sheet = Sheet::new("Data");
        sheet.cells = cells
            .iter()
            .map(|(address, cell)| (address.to_string(), cell.clone()))
            .collect();
        WorkbookModel {
            sheets: vec![sheet],
            outputs: outputs
                .iter()
                .map(|(name, address)| (name.to_string(), CellAddress::new("Data", *address)))
                .collect(),
            ..WorkbookModel::default()
        }
    }
    fn number(n: f64) -> Cell {
        Cell::value(CellValue::Number(n))
    }
    fn scalar(n: f64) -> CalculatedValue {
        CalculatedValue::Scalar(CellValue::Number(n))
    }
    #[test]
    fn literal_batch_reuses_edges_and_publishes_a_complete_owned_report() {
        let session = Session::new(model(
            &[
                ("A1", number(2.0)),
                ("B1", number(3.0)),
                ("C1", Cell::formula("=A1+B1")),
                ("D1", Cell::formula("=C1*2")),
                ("E1", Cell::formula("=B1+C1+D1")),
                ("F1", Cell::formula("=1+1")),
            ],
            &[],
        ))
        .unwrap();
        let first = session.calculate(1);
        let (snapshot, revision) = session.shared_snapshot();
        let graph = session.state().graph.clone().unwrap();
        session
            .apply(
                vec![
                    Edit::value("data", "a1", CellValue::Number(5.0)),
                    Edit::value("Data", "B1", CellValue::Number(7.0)),
                ],
                Some(revision),
            )
            .unwrap();
        assert!(Arc::ptr_eq(&graph, session.state().graph.as_ref().unwrap()));
        assert_eq!(
            snapshot.get_cell("Data!A1").unwrap().value,
            CellValue::Number(2.0)
        );
        assert_eq!(
            session.cell_revisions(&["Data!A1".into(), "Data!B1".into(), "Data!E1".into()]),
            (1, vec![1, 1, 0])
        );
        let mut updated = session.calculate(1);
        assert_eq!(updated.evaluated_cells, ["Data!C1", "Data!D1", "Data!E1"]);
        assert_eq!(updated.values["Data!E1"], scalar(43.0));
        assert_eq!(updated.values["Data!F1"], scalar(2.0));
        assert_eq!(updated.values, calculate(&session.snapshot(), 1).values);
        assert_eq!(session.published().as_ref(), Some(&updated));
        updated.values.clear();
        assert_eq!(session.published().unwrap().values.len(), 6);
        assert_eq!(first.values["Data!E1"], scalar(18.0));
    }
    #[test]
    fn failed_literal_batches_preserve_the_published_baseline() {
        let session = Session::new(model(
            &[
                ("A1", number(2.0)),
                ("B1", number(3.0)),
                ("C1", Cell::formula("=A1+B1")),
            ],
            &[],
        ))
        .unwrap();
        let baseline = session.calculate(1);
        let (before, _) = session.shared_snapshot();
        for (invalid, code) in [
            (
                Edit::value("data", "a1", CellValue::Number(2.0)),
                "invalid_edit",
            ),
            (
                Edit::value("Data", "B1", CellValue::Number(f64::NAN)),
                "invalid_value",
            ),
        ] {
            let result = session.apply(
                vec![Edit::value("Data", "A1", CellValue::Number(5.0)), invalid],
                Some(0),
            );
            assert_eq!(result.unwrap_err().code, code);
            assert_eq!(session.revision(), 0);
            assert!(Arc::ptr_eq(&before, &session.shared_snapshot().0));
            assert_eq!(session.published().as_ref(), Some(&baseline));
            assert!(session.written_cell_revisions().is_empty());
        }
    }
    #[test]
    fn literal_edit_that_produces_an_array_retries_as_a_complete_pass() {
        let session = Session::new(model(
            &[
                ("A1", number(0.0)),
                ("B1", Cell::formula("=IF(A1=0,1,SEQUENCE(2))")),
            ],
            &[],
        ))
        .unwrap();
        assert_eq!(session.calculate(1).values["Data!B1"], scalar(1.0));
        session
            .apply(
                vec![Edit::value("Data", "A1", CellValue::Number(1.0))],
                Some(0),
            )
            .unwrap();
        let updated = session.calculate(1);
        assert!(matches!(
            updated.values["Data!B1"],
            CalculatedValue::Array { .. }
        ));
        assert_eq!(updated.values, calculate(&session.snapshot(), 1).values);
        assert_eq!(session.published().as_ref(), Some(&updated));
    }
    #[test]
    fn overtaken_scalar_pass_returns_its_own_revision_without_publishing() {
        let session = Session::new(model(
            &[("A1", number(2.0)), ("B1", Cell::formula("=A1*2"))],
            &[],
        ))
        .unwrap();
        let baseline = session.calculate(1);
        let edit = |n| {
            session
                .apply(vec![Edit::value("Data", "A1", CellValue::Number(n))], None)
                .unwrap()
        };
        edit(3.0);
        let reader = session.capture_pass(false);
        assert!(reader.scalar_edit);
        edit(5.0);
        let report = session.finish_report(reader, 1, &CalcContext::capture(0));
        assert!(report.stale);
        assert_eq!(report.revision, 1);
        assert_eq!(report.values["Data!B1"], scalar(6.0));
        assert_eq!(session.published(), None);
        assert_eq!(session.state().published.as_deref(), Some(&baseline));
        assert_eq!(session.calculate(1).values["Data!B1"], scalar(10.0));
    }
    #[test]
    fn scalar_patch_publishes_only_changed_closure_and_preserves_forks() {
        let session = Session::new(model(
            &[
                ("A1", number(2.0)),
                ("B1", Cell::formula("=A1+C1")),
                ("C1", number(8.0)),
                ("D1", Cell::formula("=C1*2")),
            ],
            &[],
        ))
        .unwrap();
        let context = CalcContext::capture(0);
        let first = session.calculate_with(1, &context);
        let fork = session.fork();
        let reader = session.begin_pass();
        session
            .apply(
                vec![Edit::value("Data", "A1", CellValue::Number(4.0))],
                Some(0),
            )
            .unwrap();
        let patch = session
            .scalar_update(1, first.values.len(), &context)
            .unwrap();
        assert_eq!(patch.evaluated_cells, ["Data!B1"]);
        assert_eq!(patch.values.len(), 2);
        assert_eq!(patch.values["Data!B1"], scalar(12.0));
        let published = session.published().unwrap();
        assert_eq!(published.values, calculate(&session.snapshot(), 1).values);
        assert_eq!(first.values, fork.calculate(1).values);
        assert!(session.finish_pass(reader, 1, &context).report.stale);
        assert_eq!(session.published(), Some(published));
    }
    #[test]
    fn graph_updates_track_volatile_formulas_and_missing_references() {
        let session = Session::new(model(
            &[("A1", number(2.0)), ("B1", Cell::formula("=A1+Z9"))],
            &[],
        ))
        .unwrap();
        let context = CalcContext::capture(0);
        session.calculate_with(1, &context);
        for formula in ["=RAND()", "=A1+Y8", "=B1", "=A1*2"] {
            session
                .apply(vec![Edit::formula("Data", "B1", formula)], None)
                .unwrap();
            let state = session.state();
            let rebuilt = Graph::build(&state.model, None).unwrap();
            assert_eq!(state.graph.as_deref(), Some(&rebuilt));
            drop(state);
            let report = session.calculate_with(1, &context);
            let full = calculate_with(&session.snapshot(), 1, &context);
            assert_eq!(report.values, full.values);
            assert_eq!(report.diagnostics, full.diagnostics);
            assert_eq!(report.calc, full.calc);
        }
    }
    #[test]
    fn a_document_without_a_version_is_refused_with_a_typed_diagnostic() {
        let mut document: JsonValue = serde_json::to_value(operating_scenario()).unwrap();
        document.as_object_mut().unwrap().remove("schema_version");
        let model: WorkbookModel = serde_json::from_value(document.clone()).unwrap();
        let error = model.validate().unwrap_err();
        assert_eq!(error.code, "schema_version");
        assert_eq!(error.message, "schema_version is required");
        assert!(Session::new(model.clone()).is_err());
        assert_eq!(
            inspect(&model)["diagnostics"][0]["code"],
            JsonValue::from("schema_version")
        );
        document["schema_version"] = JsonValue::from(2);
        let unsupported: WorkbookModel = serde_json::from_value(document).unwrap();
        assert_eq!(unsupported.validate().unwrap_err().code, "schema_version");
    }
    #[test]
    fn scenario_json_roundtrip_and_reference_results() {
        let model = operating_scenario();
        model.validate().unwrap();
        let json = serde_json::to_string(&model).unwrap();
        assert_eq!(serde_json::from_str::<WorkbookModel>(&json).unwrap(), model);
        let result = calculate(&model, 1);
        assert!(result.diagnostics.is_empty(), "{:?}", result.diagnostics);
        assert_eq!(result.outputs["revenue"], scalar(7400.0));
        assert_eq!(result.outputs["profit"], scalar(1440.0));
        assert_eq!(result.outputs["break_even_units"], scalar(1000.0 / 12.0));
        assert_eq!(result, calculate(&model, 8));
    }
    #[test]
    fn no_finite_break_even_is_an_excel_error() {
        let session = Session::new(operating_scenario()).unwrap();
        for price in [8.0, 7.0, 0.0] {
            session
                .apply(
                    vec![Edit::value("Assumptions", "B1", CellValue::Number(price))],
                    None,
                )
                .unwrap();
            let report = session.calculate(1);
            assert!(report.diagnostics.is_empty());
            assert_eq!(
                report.outputs["break_even_units"],
                CalculatedValue::Scalar(CellValue::Error {
                    error: "#N/A".into(),
                    message: None
                })
            );
        }
    }
    #[test]
    fn worksheet_formula_blank_is_zero_but_authored_blank_remains_blank() {
        let workbook = model(
            &[
                ("A1", Cell::value(CellValue::Blank)),
                ("B1", Cell::formula("=A1")),
                ("C1", Cell::formula("=B1+1")),
            ],
            &[("blank", "A1"), ("reference", "B1"), ("derived", "C1")],
        );
        let report = calculate(&workbook, 1);
        assert!(report.diagnostics.is_empty());
        assert_eq!(
            report.outputs["blank"],
            CalculatedValue::Scalar(CellValue::Blank)
        );
        assert_eq!(report.outputs["reference"], scalar(0.0));
        assert_eq!(report.outputs["derived"], scalar(1.0));
        assert_eq!(
            crate::evaluate("=A1", &HashMap::new(), "Data").unwrap(),
            Value::Blank
        );
    }
    #[test]
    fn oversized_unselected_formula_is_preserved_without_blocking_safe_output() {
        let mut workbook = model(
            &[
                ("A1", number(1.0)),
                ("B1", Cell::formula("=SUM(A1:XFD1048576)")),
            ],
            &[("safe", "A1")],
        );
        let report = calculate(&workbook, 1);
        assert!(report.diagnostics.is_empty());
        assert_eq!(report.outputs["safe"], scalar(1.0));
        assert_eq!(
            inspect(&workbook)["diagnostics"][0]["code"],
            "resource_limit"
        );
        workbook
            .outputs
            .insert("unsafe".into(), CellAddress::new("Data", "B1"));
        assert!(
            calculate(&workbook, 1)
                .diagnostics
                .iter()
                .any(|d| d.code == "resource_limit")
        );
    }
    #[test]
    fn copies_mixed_anchors_and_quoted_sheets_without_touching_strings() {
        let formula = "='Bob''s data'!A1+$B2+C$3+$D$4+SUM(E1:F2)+IF(TRUE,\"A1\",0)";
        let copied = copy_formula(formula, 2, 3).unwrap();
        let analysis = analyze_formula(&copied).unwrap();
        let refs = analysis["references"].as_array().unwrap();
        assert_eq!(refs[0]["start"]["sheet"], "Bob's data");
        assert_eq!(refs[0]["start"]["row"], 3);
        assert_eq!(refs[0]["start"]["column"], 4);
        assert_eq!(refs[1]["start"]["column"], 2);
        assert_eq!(refs[1]["start"]["row"], 4);
        assert_eq!(refs[2]["start"]["column"], 6);
        assert_eq!(refs[2]["start"]["row"], 3);
        assert_eq!(refs[3]["start"]["row"], 4);
        assert_eq!(refs[3]["start"]["column"], 4);
        assert!(copied.contains("\"A1\""));
        assert!(copied.contains("'Bob''s data'!D3"));
        assert!(copy_formula("=A1", -1, 0).is_err());
        assert!(copy_formula("=XFD1048576", 1, 0).is_err());
        assert!(copy_formula("=$A$1", -500, -500).is_ok());
        assert_eq!(
            copy_formula("=SUM(A1*{1,-2.5;\"a\"\"b\",#N/A})", 1, 0).unwrap(),
            "=SUM((A2*{1,-2.5;\"a\"\"b\",#N/A}))"
        );
    }
    #[test]
    fn typed_expression_uses_evaluator_precedence_and_missing_arguments() {
        let expr = Expression::binary(
            "*",
            Expression::binary(
                "+",
                Expression::number(2.0).unwrap(),
                Expression::number(3.0).unwrap(),
            )
            .unwrap(),
            Expression::number(4.0).unwrap(),
        )
        .unwrap();
        assert_eq!(
            crate::evaluate(&expr.render().unwrap(), &HashMap::new(), "Data").unwrap(),
            Value::Number(20.0)
        );
        let expr = Expression::call(
            "IF",
            vec![
                Expression::boolean(true),
                Expression::missing(),
                Expression::number(3.0).unwrap(),
            ],
        )
        .unwrap();
        assert_eq!(expr.render().unwrap(), "=IF(TRUE,,3)");
        assert_eq!(
            crate::evaluate(&expr.render().unwrap(), &HashMap::new(), "Data"),
            Err(FormulaError::Value)
        );
    }
    #[test]
    fn cross_sheet_chain_uses_fresh_results_and_actual_errors() {
        let mut workbook = model(
            &[
                ("A1", number(4.0)),
                (
                    "B1",
                    Cell {
                        cached_value: Some(CellValue::Number(999.0)),
                        ..Cell::formula("=A1*2")
                    },
                ),
            ],
            &[],
        );
        let mut second = Sheet::new("Other sheet");
        second
            .cells
            .insert("A1".into(), Cell::formula("=Data!B1+1"));
        second.cells.insert("B1".into(), Cell::formula("=A1/0"));
        workbook.sheets.push(second);
        workbook
            .outputs
            .insert("result".into(), CellAddress::new("Other sheet", "A1"));
        workbook
            .outputs
            .insert("error".into(), CellAddress::new("Other sheet", "B1"));
        let report = calculate(&workbook, 1);
        assert!(report.diagnostics.is_empty());
        assert_eq!(report.outputs["result"], scalar(9.0));
        assert_eq!(
            report.outputs["error"],
            CalculatedValue::Scalar(CellValue::Error {
                error: "#DIV/0!".into(),
                message: None
            })
        );
    }
    #[test]
    fn unsupported_formula_only_blocks_its_requested_closure() {
        let mut workbook = model(
            &[
                ("A1", number(3.0)),
                ("B1", Cell::formula("=A1+1")),
                (
                    "C1",
                    Cell {
                        cached_value: Some(CellValue::Number(20.0)),
                        ..Cell::formula("=NOT_A_FUNCTION(A1)")
                    },
                ),
                ("D1", Cell::formula("=C1+1")),
            ],
            &[("safe", "B1")],
        );
        assert!(calculate(&workbook, 1).diagnostics.is_empty());
        workbook
            .outputs
            .insert("unsafe".into(), CellAddress::new("Data", "D1"));
        let report = calculate(&workbook, 1);
        assert_eq!(report.outputs["safe"], scalar(4.0));
        assert!(!report.outputs.contains_key("unsafe"));
        assert!(
            report
                .diagnostics
                .iter()
                .any(|d| d.code == "unsupported_formula")
        );
        assert!(
            report
                .diagnostics
                .iter()
                .any(|d| d.code == "unsupported_dependency")
        );
        assert!(!report.values.contains_key("Data!C1"));
    }
    #[test]
    fn imported_error_codes_are_preserved_and_unsupported_values_are_local() {
        let mut workbook = model(
            &[
                ("A1", number(1.0)),
                (
                    "B1",
                    Cell::value(CellValue::Error {
                        error: "#SPILL!".into(),
                        message: None,
                    }),
                ),
                (
                    "C1",
                    Cell::value(CellValue::Error {
                        error: "#NULL!".into(),
                        message: None,
                    }),
                ),
                (
                    "D1",
                    Cell::value(CellValue::Error {
                        error: "#N/A!".into(),
                        message: None,
                    }),
                ),
                ("E1", Cell::formula("=IFNA(D1,7)")),
            ],
            &[("safe", "A1"), ("alias", "E1")],
        );
        workbook.validate().unwrap();
        let serialized = serde_json::to_string(&workbook).unwrap();
        assert!(serialized.contains("#SPILL!"));
        assert!(serialized.contains("#NULL!"));
        assert!(serialized.contains("#N/A!"));
        let report = calculate(&workbook, 1);
        assert!(report.diagnostics.is_empty());
        assert_eq!(report.outputs["alias"], scalar(7.0));
        workbook
            .outputs
            .insert("unsupported".into(), CellAddress::new("Data", "B1"));
        let report = calculate(&workbook, 1);
        assert!(report.diagnostics.is_empty());
        assert_eq!(
            report.outputs["unsupported"],
            CalculatedValue::Scalar(CellValue::Error {
                error: "#SPILL!".into(),
                message: None
            })
        );
    }
    #[test]
    fn preserved_only_nonformula_cells_block_dependents_and_edits() {
        let workbook = model(
            &[
                (
                    "A1",
                    Cell {
                        blocked_reason: Some("table formula region".into()),
                        ..number(2.0)
                    },
                ),
                ("B1", Cell::formula("=A1+1")),
            ],
            &[("output", "B1")],
        );
        let session = Session::new(workbook).unwrap();
        let report = session.calculate(1);
        assert!(report.outputs.is_empty());
        assert!(
            report
                .diagnostics
                .iter()
                .any(|d| d.code == "unsupported_cell")
        );
        assert_eq!(
            session
                .apply(
                    vec![Edit::value("Data", "A1", CellValue::Number(9.0))],
                    None
                )
                .unwrap_err()
                .code,
            "unsupported_edit"
        );
    }
    #[test]
    fn cycles_and_missing_sheets_never_reuse_imported_caches() {
        let workbook = model(
            &[
                ("A1", Cell::formula("=B1")),
                ("B1", Cell::formula("=A1")),
                ("C1", Cell::formula("=Missing!A1")),
            ],
            &[],
        );
        let report = calculate(&workbook, 1);
        assert_eq!(
            report
                .diagnostics
                .iter()
                .filter(|d| d.code == "dependency_cycle")
                .count(),
            2
        );
        assert!(
            report
                .diagnostics
                .iter()
                .any(|d| d.code == "invalid_reference")
        );
        assert!(report.values.is_empty());
    }
    #[test]
    fn parity_spill_range_operator_is_refused_as_unsupported_formula() {
        let workbook = model(
            &[
                ("A1", Cell::formula("=SEQUENCE(3)")),
                ("B1", Cell::formula("=A1#")),
            ],
            &[("out", "B1")],
        );
        let report = calculate(&workbook, 1);
        assert!(
            report.diagnostics.iter().any(|d| {
                d.code == "unsupported_formula"
                    && d.message == "spill range operator # is not supported"
            }),
            "{:?}",
            report.diagnostics
        );
    }
    /// Excel's reference operators (Microsoft, "Calculation operators and
    /// precedence in Excel"); expected values from Microsoft's AREAS and
    /// ERROR.TYPE examples and hand arithmetic. Python:
    /// `python/tests/test_reference_operators.py`.
    fn reference_operator_workbook() -> WorkbookModel {
        model(
            &[
                ("A1", number(1.0)),
                ("A2", number(2.0)),
                ("C1", number(3.0)),
                ("C2", number(4.0)),
                ("B2", number(5.0)),
                ("B3", number(7.0)),
                ("K1", Cell::formula("=AREAS((B2:D4,E5,F6:I9))")),
                ("K2", Cell::formula("=AREAS(B2:D4 B2)")),
                ("K3", Cell::formula("=ERROR.TYPE(A1:A2 C1:C2)")),
                ("K4", Cell::formula("=SUM(A1:C3 B2:B5)")),
                ("K5", Cell::formula("=A1:A2 C1:C2")),
                ("K6", Cell::formula("=SUM((A1,C1))")),
                ("K7", Cell::formula("=-A1:C3 B2%")),
                ("K8", Cell::formula("=ROW(A1:C3 B2:B5)")),
            ],
            &[],
        )
    }
    #[test]
    fn reference_union_and_intersection_follow_microsoft_examples() {
        let report = calculate(&reference_operator_workbook(), 1);
        assert_eq!(report.values["Data!K1"], scalar(3.0));
        assert_eq!(report.values["Data!K2"], scalar(1.0));
        assert_eq!(report.values["Data!K3"], scalar(1.0));
        // B2:B3, the overlap of A1:C3 and B2:B5: 5 + 7.
        assert_eq!(report.values["Data!K4"], scalar(12.0));
        assert!(
            matches!(
                &report.values["Data!K5"],
                CalculatedValue::Scalar(CellValue::Error { error, .. }) if error == "#NULL!"
            ),
            "{:?}",
            report.values["Data!K5"]
        );
        // Intersection binds tighter than negation and percent: -(B2)%.
        assert_eq!(report.values["Data!K7"], scalar(-0.05));
        assert_eq!(report.values["Data!K8"], scalar(2.0));
        assert!(
            report.diagnostics.iter().any(|d| {
                d.address.as_deref() == Some("K6")
                    && d.code == "unsupported_formula"
                    && d.message == "reference union (A1,C1) is only calculated by AREAS"
            }),
            "{:?}",
            report.diagnostics
        );
    }
    #[test]
    fn grouped_intersection_operands_and_prefixed_areas_calculate() {
        let cases = [
            // Redundant parentheses keep the intersection B2:B3: 5 + 7.
            ("=SUM((A1:C3) (B2:B3))", 12.0),
            ("=SUM(A1:C3 (B2:B3))", 12.0),
            ("=SUM((A1:C3) B2:B3)", 12.0),
            // The compatibility prefix names the same AREAS function.
            ("=_xlfn.AREAS((B2:D4,E5,F6:I9))", 3.0),
            ("=AREAS((A1,B2))", 2.0),
            ("=_xlfn.AREAS((A1,B2))", 2.0),
            // A listed function name shaped like a cell is still a call.
            ("=LOG10 (100)", 2.0),
        ];
        for (formula, expected) in cases {
            let workbook = model(
                &[
                    ("A1", number(1.0)),
                    ("C1", number(3.0)),
                    ("B2", number(5.0)),
                    ("B3", number(7.0)),
                    ("K1", Cell::formula(formula)),
                ],
                &[],
            );
            let report = calculate(&workbook, 1);
            assert_eq!(
                report.values.get("Data!K1"),
                Some(&scalar(expected)),
                "{formula}: {:?}",
                report.diagnostics
            );
        }
    }
    #[test]
    fn reference_operators_refuse_what_they_do_not_calculate() {
        let cases = [
            (
                "=AREAS((A1,B1)+1)",
                "reference union (A1,B1) is only calculated by AREAS",
            ),
            (
                "=AREAS((A1,B1) C1)",
                "reference union (A1,B1) is only calculated by AREAS",
            ),
            (
                "=ISREF((A1,B1))",
                "reference union (A1,B1) is only calculated by AREAS",
            ),
            (
                "=AREAS(SUM((A1:A2,B1:B2,C1:C2,D1:D2,E1:E2,F1:F2,G1:G2)))",
                // The span is cut at 40 characters, as in Python.
                "reference union (A1:A2,B1:B2,C1:C2,D1:D2,E1:E2,F1:F2,G1:... is only calculated by AREAS",
            ),
            (
                "=A1 Other!A1",
                "reference intersection across worksheets is not calculated",
            ),
        ];
        for (formula, message) in cases {
            let report = calculate(&model(&[("A1", Cell::formula(formula))], &[]), 1);
            assert!(
                report
                    .diagnostics
                    .iter()
                    .any(|d| d.code == "unsupported_formula" && d.message == message),
                "{formula}: {:?}",
                report.diagnostics
            );
        }
        for formula in ["=1 A1", "=SUM((A1,1))", "=(1,2)"] {
            let report = calculate(&model(&[("A1", Cell::formula(formula))], &[]), 1);
            assert!(
                report.diagnostics.iter().any(|d| d.code == "parse_error"),
                "{formula}: {:?}",
                report.diagnostics
            );
        }
        // Spaces elsewhere keep their meaning.
        let report = calculate(
            &model(
                &[
                    ("A1", number(1.0)),
                    ("A2", number(2.0)),
                    ("B1", Cell::formula("= 1 + 2")),
                    ("B2", Cell::formula("=SUM( A1 , A2 )")),
                    ("B3", Cell::formula("=SUM (A1:A2) * 2")),
                ],
                &[],
            ),
            1,
        );
        assert!(report.diagnostics.is_empty(), "{:?}", report.diagnostics);
        assert_eq!(report.values["Data!B1"], scalar(3.0));
        assert_eq!(report.values["Data!B2"], scalar(3.0));
        assert_eq!(report.values["Data!B3"], scalar(6.0));
    }
    #[test]
    fn intersection_reads_are_dependencies_and_recalculate() {
        let session = Session::new(reference_operator_workbook()).unwrap();
        let context = CalcContext::capture(0);
        assert_eq!(
            session.calculate_with(1, &context).values["Data!K4"],
            scalar(12.0)
        );
        session
            .apply(
                vec![Edit::value("Data", "B3", CellValue::Number(100.0))],
                None,
            )
            .unwrap();
        let report = session.calculate_with(1, &context);
        assert_eq!(report.values["Data!K4"], scalar(105.0));
        assert_eq!(
            report.values,
            calculate_with(&session.snapshot(), 1, &context).values
        );
        // An intersection depends on the rectangle it reads: B2:B3.
        let references = Expression::parse("=SUM(A1:C3 B2:B5)")
            .unwrap()
            .references()
            .unwrap();
        assert_eq!(references.len(), 1);
        let end = references[0].end.as_ref().unwrap();
        assert_eq!(
            (references[0].start.column, references[0].start.row),
            (2, 2)
        );
        assert_eq!((end.column, end.row), (2, 3));
        assert!(
            Expression::parse("=SUM(A1:A2 C1:C2)")
                .unwrap()
                .references()
                .unwrap()
                .is_empty()
        );
        // The intersection reads B2:B3, so a formula in C3 is not circular.
        let inside = Session::new(model(
            &[
                ("B2", number(5.0)),
                ("B3", number(7.0)),
                ("C3", Cell::formula("=SUM(A1:C3 B2:B3)")),
            ],
            &[],
        ))
        .unwrap();
        let report = inside.calculate_with(1, &context);
        assert_eq!(report.values["Data!C3"], scalar(12.0));
        assert!(report.diagnostics.is_empty(), "{:?}", report.diagnostics);
        // The intersection of A1:C3 and B2 is B2; five rows down is B7.
        let offset = Session::new(model(
            &[
                ("B7", number(4.0)),
                ("K1", Cell::formula("=OFFSET(A1:C3 B2,5,0)")),
            ],
            &[],
        ))
        .unwrap();
        assert_eq!(
            offset.calculate_with(1, &context).values["Data!K1"],
            scalar(4.0)
        );
        offset
            .apply(
                vec![Edit::value("Data", "B7", CellValue::Number(9.0))],
                None,
            )
            .unwrap();
        assert_eq!(
            offset.calculate_with(1, &context).values["Data!K1"],
            scalar(9.0)
        );
        // Normalized equality compares the operators' operands in order.
        use crate::compositions::formulas_equal_under_n as equal;
        assert!(equal("=SUM(A1:C3 B2)", "=SUM(A1:C3 B2)").unwrap());
        assert!(equal("=AREAS((A1,B2))", "=AREAS((A1,B2))").unwrap());
        assert!(!equal("=SUM(A1:C3 B2)", "=SUM(A1:C3 B3)").unwrap());
        assert!(!equal("=AREAS((A1,B2))", "=AREAS((A1,B3))").unwrap());
        assert!(!equal("=AREAS((A1,B2))", "=AREAS((A1,B2,C3))").unwrap());
        let union = Expression::parse("=AREAS((A1,B2:C3))").unwrap();
        assert_eq!(union.references().unwrap().len(), 2);
        assert_eq!(union.render().unwrap(), "=AREAS((A1,B2:C3))");
        assert_eq!(
            copy_formula("=SUM($A$1:$C$3 B2:B5)", 3, 0).unwrap(),
            "=SUM($A$1:$C$3 B5:B8)"
        );
    }
    #[test]
    fn parity_unknown_error_literal_is_refused_as_unsupported_formula() {
        let report = calculate(
            &model(&[("A1", Cell::formula("=#ZZ"))], &[("out", "A1")]),
            1,
        );
        assert!(
            report.diagnostics.iter().any(|d| {
                d.code == "unsupported_formula"
                    && d.message == "unknown or unsupported error literal"
            }),
            "{:?}",
            report.diagnostics
        );
    }
    #[test]
    fn parity_defined_name_keeps_spill_and_unknown_literal_messages() {
        let workbook = model(
            &[
                ("B1", Cell::formula("=Spill")),
                ("C1", Cell::formula("=Bad")),
            ],
            &[("spill", "B1"), ("bad", "C1")],
        );
        let names = DefinedNames::new(vec![
            DefinedName {
                name: "Spill".into(),
                sheet: None,
                formula: "=A1#".into(),
                hidden: false,
            },
            DefinedName {
                name: "Bad".into(),
                sheet: None,
                formula: "=#ZZ".into(),
                hidden: false,
            },
        ]);
        let report = Session::with_names(workbook, Some(names))
            .unwrap()
            .calculate(1);
        assert!(
            report.diagnostics.iter().any(|d| {
                d.sheet.as_deref() == Some("Data")
                    && d.address.as_deref() == Some("B1")
                    && d.code == "unsupported_formula"
                    && d.message == "spill range operator # is not supported"
            }),
            "{:?}",
            report.diagnostics
        );
        assert!(
            report.diagnostics.iter().any(|d| {
                d.sheet.as_deref() == Some("Data")
                    && d.address.as_deref() == Some("C1")
                    && d.code == "unsupported_formula"
                    && d.message == "unknown or unsupported error literal"
            }),
            "{:?}",
            report.diagnostics
        );
    }
    #[test]
    fn parity_na_bang_is_not_a_formula_literal() {
        let report = calculate(
            &model(&[("A1", Cell::formula("=#N/A!"))], &[("out", "A1")]),
            1,
        );
        let codes: Vec<&str> = report.diagnostics.iter().map(|d| d.code.as_str()).collect();
        assert_eq!(codes, vec!["parse_error"], "{:?}", report.diagnostics);
        let report = calculate(
            &model(
                &[
                    (
                        "A1",
                        Cell::value(CellValue::Error {
                            error: "#N/A!".into(),
                            message: None,
                        }),
                    ),
                    ("B1", Cell::formula("=A1")),
                ],
                &[("out", "B1")],
            ),
            1,
        );
        assert_eq!(
            report.outputs["out"],
            CalculatedValue::Scalar(CellValue::Error {
                error: "#N/A".into(),
                message: None
            })
        );
    }
    #[test]
    fn array_results_have_shape_without_implicit_spill_projection() {
        let mut workbook = model(
            &[
                ("A1", Cell::formula("=SEQUENCE(2,2)")),
                ("B1", Cell::formula("=A1+1")),
            ],
            &[("array", "A1")],
        );
        let report = calculate(&workbook, 1);
        assert_eq!(
            report.outputs["array"],
            CalculatedValue::Array {
                rows: vec![
                    vec![CellValue::Number(1.0), CellValue::Number(2.0)],
                    vec![CellValue::Number(3.0), CellValue::Number(4.0)]
                ]
            }
        );
        assert!(report.diagnostics.is_empty());
        workbook
            .outputs
            .insert("spill".into(), CellAddress::new("Data", "B1"));
        assert!(
            calculate(&workbook, 1)
                .diagnostics
                .iter()
                .any(|d| d.code == "unsupported_array_reference")
        );
    }
    #[test]
    fn invalid_batches_and_revision_conflicts_are_atomic() {
        let session = Session::new(operating_scenario()).unwrap();
        let before = session.snapshot();
        assert!(
            session
                .apply(
                    vec![
                        Edit::value("Assumptions", "B1", CellValue::Number(30.0)),
                        Edit::value("Assumptions", "B2", CellValue::Number(-1.0))
                    ],
                    Some(0)
                )
                .is_err()
        );
        assert_eq!(session.snapshot(), before);
        assert_eq!(
            session
                .apply(
                    vec![Edit::value("Assumptions", "B1", CellValue::Number(30.0))],
                    Some(0)
                )
                .unwrap(),
            1
        );
        assert_eq!(
            session
                .apply(
                    vec![Edit::value("Assumptions", "B1", CellValue::Number(35.0))],
                    Some(0)
                )
                .unwrap_err()
                .code,
            "revision_conflict"
        );
        assert_eq!(before.sheets[0].cells["B1"].value, CellValue::Number(20.0));
    }
    #[test]
    fn incremental_formula_replacement_updates_dependency_invalidation() {
        let workbook = model(
            &[
                ("A1", number(1.0)),
                ("A2", number(10.0)),
                ("B1", Cell::formula("=A1+1")),
                ("C1", Cell::formula("=B1*2")),
                ("D1", Cell::formula("=A2+1")),
            ],
            &[("main", "C1"), ("other", "D1")],
        );
        let session = Session::new(workbook).unwrap();
        assert_eq!(session.calculate(1).evaluated_cells.len(), 3);
        session
            .apply(
                vec![Edit::value("Data", "A1", CellValue::Number(2.0))],
                None,
            )
            .unwrap();
        let incremental = session.calculate(1);
        assert_eq!(incremental.evaluated_cells, vec!["Data!B1", "Data!C1"]);
        assert_eq!(
            incremental.outputs,
            calculate(&session.snapshot(), 1).outputs
        );
        assert!(session.calculate(1).evaluated_cells.is_empty());
        session
            .apply(vec![Edit::formula("Data", "B1", "=A2+1")], None)
            .unwrap();
        session.calculate(1);
        session
            .apply(
                vec![Edit::value("Data", "A1", CellValue::Number(3.0))],
                None,
            )
            .unwrap();
        let report = session.calculate(1);
        assert!(report.evaluated_cells.is_empty());
        assert_eq!(report.outputs["main"], scalar(22.0));
        session
            .apply(
                vec![Edit::value("Data", "A2", CellValue::Number(20.0))],
                None,
            )
            .unwrap();
        let report = session.calculate(1);
        assert_eq!(report.evaluated_cells.len(), 3);
        assert_eq!(report.outputs, calculate(&session.snapshot(), 1).outputs);
    }
    #[test]
    fn obsolete_calculation_cannot_publish_into_new_revision() {
        let session = Session::new(operating_scenario()).unwrap();
        let old = calculate(&session.snapshot(), 1);
        session
            .apply(
                vec![Edit::value("Assumptions", "B1", CellValue::Number(30.0))],
                None,
            )
            .unwrap();
        assert!(session.publish(old, false).stale);
        assert!(session.published().is_none());
        let current = session.calculate(2);
        assert!(!current.stale);
        assert_eq!(session.published().unwrap().revision, 1);
    }
    #[test]
    fn concurrent_readers_observe_immutable_snapshot_revisions() {
        let session = Session::new(operating_scenario()).unwrap();
        let original = session.snapshot();
        let copy = session.clone();
        let reader = std::thread::spawn(move || {
            for _ in 0..10 {
                let (snapshot, revision) = copy.snapshot_with_revision();
                assert!(revision <= 3);
                // A stateless pass has no session, so it reports revision 0.
                let report = calculate(&snapshot, 2);
                assert_eq!(report.revision, 0);
                assert!(report.diagnostics.is_empty());
            }
        });
        for price in [21.0, 22.0, 23.0] {
            session
                .apply(
                    vec![Edit::value("Assumptions", "B1", CellValue::Number(price))],
                    None,
                )
                .unwrap();
        }
        reader.join().unwrap();
        assert_eq!(original, operating_scenario());
        assert_eq!(session.revision(), 3);
    }
    #[test]
    fn wire_null_is_explicit_clear_and_invalid_fields_are_rejected() {
        let edit: Edit =
            serde_json::from_str(r#"{"sheet":"Data","address":"A1","value":null}"#).unwrap();
        assert_eq!(edit.value, Some(CellValue::Blank));
        let session = Session::new(model(&[("A1", number(3.0))], &[])).unwrap();
        session.apply(vec![edit], None).unwrap();
        assert_eq!(
            session.snapshot().sheets[0].cells["A1"].value,
            CellValue::Blank
        );
        assert!(
            serde_json::from_str::<Edit>(r#"{"sheet":"Data","address":"A1","valuer":7}"#).is_err()
        );
        // Restoring absence is internal (undo); the wire cannot ask for it.
        assert!(
            serde_json::from_str::<Edit>(
                r#"{"sheet":"Data","address":"A1","restore_absent":true}"#
            )
            .is_err()
        );
        let session = Session::new(model(&[("A1", number(3.0))], &[])).unwrap();
        session
            .apply(vec![Edit::absent("Data", "A1")], None)
            .unwrap();
        assert!(session.snapshot().sheets[0].cells.is_empty());
        assert!(
            session
                .apply(
                    vec![Edit {
                        value: Some(CellValue::Blank),
                        ..Edit::absent("Data", "A1")
                    }],
                    None
                )
                .is_err()
        );
    }
    #[test]
    fn constraints_validate_defaults_overrides_types_bounds_and_choices() {
        let mut workbook = operating_scenario();
        assert!(validate_inputs(&workbook, &BTreeMap::new()).is_ok());
        for value in [
            CellValue::Number(f64::NAN),
            CellValue::Number(f64::INFINITY),
            CellValue::Number(-1.0),
            CellValue::Text("20".into()),
            CellValue::Blank,
        ] {
            assert!(validate_inputs(&workbook, &[("unit_price".into(), value)].into()).is_err());
        }
        assert!(
            validate_inputs(
                &workbook,
                &[("unknown".into(), CellValue::Number(1.0))].into()
            )
            .is_err()
        );
        workbook.inputs.get_mut("unit_price").unwrap().choices =
            Some(vec![CellValue::Number(20.0), CellValue::Number(30.0)]);
        assert!(
            validate_inputs(
                &workbook,
                &[("unit_price".into(), CellValue::Number(21.0))].into()
            )
            .is_err()
        );
        assert!(
            validate_inputs(
                &workbook,
                &[("unit_price".into(), CellValue::Number(30.0))].into()
            )
            .is_ok()
        );
        workbook.sheets[0].cells.get_mut("B1").unwrap().value = CellValue::Number(21.0);
        assert!(
            calculate(&workbook, 1)
                .diagnostics
                .iter()
                .any(|d| d.code == "invalid_input")
        );
    }
    #[test]
    fn materialized_arrays_and_output_aliases_are_cumulatively_bounded() {
        let workbook = model(
            &[
                ("A1", Cell::formula("=SEQUENCE(60000)")),
                ("B1", Cell::formula("=SEQUENCE(60000)")),
                ("C1", Cell::formula("=SEQUENCE(60000)")),
            ],
            &[],
        );
        for workers in [1, 8] {
            let report = calculate(&workbook, workers);
            assert!(
                report
                    .diagnostics
                    .iter()
                    .any(|d| d.code == "resource_limit")
            );
            let retained: usize = report
                .values
                .values()
                .map(|v| match v {
                    CalculatedValue::Scalar(_) => 1,
                    CalculatedValue::Array { rows } => rows.iter().map(Vec::len).sum(),
                })
                .sum();
            assert!(retained <= MAX_RESULT_CELLS);
        }
        let workbook = model(
            &[("A1", Cell::formula("=SEQUENCE(60000)"))],
            &[("one", "A1"), ("two", "A1")],
        );
        let report = calculate(&workbook, 1);
        assert!(
            report
                .diagnostics
                .iter()
                .any(|d| d.code == "resource_limit")
        );
        assert_eq!(report.outputs.len(), 1);
    }
    #[test]
    fn inspect_reports_unknown_functions_without_calculating() {
        let workbook = model(
            &[
                ("A1", Cell::formula("=UNKNOWN(1)")),
                ("B1", Cell::formula("=1/0")),
            ],
            &[],
        );
        let inspection = inspect(&workbook);
        assert_eq!(inspection["diagnostics"].as_array().unwrap().len(), 1);
        assert_eq!(inspection["diagnostics"][0]["code"], "unsupported_formula");
        let catalog: JsonValue = serde_json::from_str(
            &std::fs::read_to_string(concat!(
                env!("CARGO_MANIFEST_DIR"),
                "/../catalog/formulas.json"
            ))
            .unwrap(),
        )
        .unwrap();
        let catalog_names: BTreeSet<_> = catalog["functions"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|f| {
                matches!(
                    f["status"]["rust"].as_str(),
                    Some("implemented" | "conformance-tested")
                )
            })
            .map(|f| f["name"].as_str().unwrap())
            .collect();
        assert_eq!(catalog_names, SUPPORTED_FUNCTIONS.iter().copied().collect());
    }
    #[test]
    fn expression_depth_limit_matches_python_from_the_root() {
        // A flat left-associative chain of n terms is a tree of depth n when
        // the root counts as level 1. Python accepts 96 terms and refuses 97;
        // Rust must draw the line at the same term.
        let chain = |terms: usize| format!("={}", vec!["1"; terms].join("+"));
        assert!(Expression::parse(&chain(96)).is_ok());
        assert_eq!(
            Expression::parse(&chain(97)).unwrap_err().code,
            "resource_limit"
        );
    }

    #[test]
    fn session_recovers_after_a_panic_under_its_lock() {
        let session = Session::new(operating_scenario()).unwrap();
        let revision = session.revision();
        let poisoner = session.clone();
        let outcome = std::thread::spawn(move || {
            let _guard = poisoner.state.lock().unwrap();
            panic!("deliberate panic while holding the session lock");
        })
        .join();
        assert!(outcome.is_err(), "the spawned thread must have panicked");
        assert!(session.state.is_poisoned());
        // Every entry point still works on the intact state.
        assert_eq!(session.revision(), revision);
        assert!(session.published().is_none());
        let next = session
            .apply(
                vec![Edit::value("Assumptions", "B1", CellValue::Number(20.0))],
                Some(revision),
            )
            .unwrap();
        assert_eq!(next, revision + 1);
        let report = session.calculate(1);
        assert!(!report.stale);
        assert_eq!(session.published().map(|r| r.revision), Some(next));
    }

    #[test]
    fn resource_limits_and_style_validation_are_predictable() {
        assert!(Expression::parse(&format!("={}", "1+".repeat(4200))).is_err());
        let expression = format!("={}1", "1+".repeat(150));
        assert_eq!(
            Expression::parse(&expression).unwrap_err().code,
            "resource_limit"
        );
        let workbook = model(&[("A1", Cell::formula("=SUM(A2:A1000002)"))], &[]);
        assert!(
            calculate(&workbook, 1)
                .diagnostics
                .iter()
                .any(|d| d.code == "resource_limit")
        );
        let mut workbook = operating_scenario();
        workbook.sheets[0].cells.get_mut("B1").unwrap().style = Some(Style {
            fill_color: Some("not a color".into()),
            ..Style::default()
        });
        assert_eq!(workbook.validate().unwrap_err().code, "invalid_style");
        let session = Session::new(operating_scenario()).unwrap();
        assert_eq!(
            session
                .apply(
                    vec![
                        Edit::value("Assumptions", "B1", CellValue::Number(20.0));
                        MAX_EDIT_BATCH + 1
                    ],
                    None
                )
                .unwrap_err()
                .code,
            "resource_limit"
        );
    }
    #[test]
    fn the_formula_length_limit_counts_the_body_with_or_without_equals() {
        // LEN("xxx...") with a body of exactly `units` UTF-16 code units.
        let body = |units: usize| format!("LEN(\"{}\")", "x".repeat(units - 7));
        for prefix in ["", "="] {
            let at_limit = model(
                &[("A1", Cell::formula(format!("{prefix}{}", body(8192))))],
                &[],
            );
            assert!(at_limit.validate().is_ok(), "{prefix:?} at 8192");
            let over = model(
                &[("A1", Cell::formula(format!("{prefix}{}", body(8193))))],
                &[],
            );
            let error = over.validate().unwrap_err();
            assert_eq!(error.code, "resource_limit", "{prefix:?} at 8193");
            assert_eq!(error.message, "formula exceeds 8192 UTF-16 code units");
        }
    }
    #[test]
    fn reversed_ranges_case_insensitivity_and_blank_dependencies() {
        let workbook = model(
            &[
                ("A1", number(1.0)),
                ("A2", number(2.0)),
                ("B1", Cell::formula("=SUM(data!A2:A1)+C1")),
            ],
            &[("out", "B1")],
        );
        let report = calculate(&workbook, 3);
        assert!(report.diagnostics.is_empty());
        assert_eq!(report.outputs["out"], scalar(3.0));
        assert_eq!(
            report.values["Data!C1"],
            CalculatedValue::Scalar(CellValue::Blank)
        );
    }
    #[test]
    fn three_d_reference_diagnostic_is_the_shared_sentence() {
        const SENTENCE: &str =
            "3D reference Jan:Mar: a reference across a range of sheets is not calculated";
        let parsed = Expression::parse("=SUM(Jan:Mar!B2)").unwrap_err();
        assert_eq!(parsed.code, "unsupported_formula");
        assert_eq!(parsed.message, SENTENCE);
        let report = calculate(&model(&[("A1", Cell::formula("=SUM(Jan:Mar!B2)"))], &[]), 1);
        let diagnostic = report
            .diagnostics
            .iter()
            .find(|item| item.address.as_deref() == Some("A1"))
            .expect("diagnostic for Data!A1");
        assert_eq!(diagnostic.code, "unsupported_formula");
        assert_eq!(diagnostic.message, SENTENCE);
        assert_eq!(diagnostic.sheet.as_deref(), Some("Data"));
    }

    #[cfg(test)]
    mod quoted_three_d_references {
        use super::*;

        #[test]
        fn quoted_sheet_spans_match_the_python_sentences() {
            for (formula, span) in [
                ("=SUM('Q1:Q4'!B2)", "Q1:Q4"),
                ("=SUM(Jan:'Mar 2026'!B2)", "Jan:Mar 2026"),
            ] {
                let sentence = format!(
                    "3D reference {span}: a reference across a range of sheets is not calculated"
                );
                let parsed = Expression::parse(formula).unwrap_err();
                assert_eq!(parsed.code, "unsupported_formula");
                assert_eq!(parsed.message, sentence);
                let report = calculate(&model(&[("A1", Cell::formula(formula))], &[]), 1);
                let diagnostic = report
                    .diagnostics
                    .iter()
                    .find(|item| item.address.as_deref() == Some("A1"))
                    .expect("diagnostic for Data!A1");
                assert_eq!(diagnostic.code, "unsupported_formula");
                assert_eq!(diagnostic.message, sentence);
                assert_eq!(diagnostic.sheet.as_deref(), Some("Data"));
            }
        }
    }

    const REVISION_DOCUMENT: &str = r#"{"schema_version":1,"revision":@,"sheets":[{"id":"s","name":"S","cells":{"A1":{"value":1}}}],"inputs":{},"outputs":{}}"#;

    #[test]
    fn document_revision_key_is_validated_then_dropped() {
        for accepted in ["0", "4", "18446744073709551615"] {
            let text = REVISION_DOCUMENT.replace('@', accepted);
            let model: WorkbookModel = serde_json::from_str(&text).unwrap();
            assert!(
                serde_json::to_value(&model)
                    .unwrap()
                    .get("revision")
                    .is_none(),
                "{accepted}"
            );
            let (paired, legacy) = read_document(text.as_bytes()).unwrap();
            assert_eq!(paired, model);
            assert_eq!(legacy.to_string(), accepted);
        }
        for refused in [
            "-1",
            "true",
            "false",
            "null",
            "1.5",
            "\"1\"",
            "18446744073709551616",
        ] {
            let text = REVISION_DOCUMENT.replace('@', refused);
            assert!(
                serde_json::from_str::<WorkbookModel>(&text).is_err(),
                "{refused}"
            );
            assert!(read_document(text.as_bytes()).is_err(), "{refused}");
        }
        // Without the key the legacy revision is 0, and an unknown root key
        // is still refused.
        let absent = REVISION_DOCUMENT.replace(r#""revision":@,"#, "");
        assert_eq!(read_document(absent.as_bytes()).unwrap().1, 0);
        let unknown = REVISION_DOCUMENT.replace(r#""revision":@"#, r#""revisions":0"#);
        assert!(serde_json::from_str::<WorkbookModel>(&unknown).is_err());
        // No writer emits the key.
        for written in [
            serde_json::to_value(operating_scenario()).unwrap(),
            serde_json::to_value(WorkbookModel::default()).unwrap(),
            serde_json::to_value(Session::new(operating_scenario()).unwrap().snapshot()).unwrap(),
        ] {
            assert!(written.get("revision").is_none());
        }
    }

    #[test]
    fn revision_is_session_state() {
        assert_eq!(Session::new(operating_scenario()).unwrap().revision(), 0);
        let session = Session::with_names_at(operating_scenario(), None, 5).unwrap();
        assert_eq!(session.revision(), 5);
        let next = session
            .apply(
                vec![Edit::value("Assumptions", "B1", CellValue::Number(21.0))],
                Some(5),
            )
            .unwrap();
        assert_eq!(next, 6);
        let (snapshot, revision) = session.snapshot_with_revision();
        assert_eq!(revision, 6);
        assert_eq!(snapshot, session.snapshot());
        assert_eq!(session.calculate(1).revision, 6);
        // A legacy key seeds an engine session through the paired reader.
        let text = REVISION_DOCUMENT.replace('@', "7");
        let (model, legacy) = read_document(text.as_bytes()).unwrap();
        let seeded = Session::with_names_at(model, None, legacy).unwrap();
        assert_eq!(seeded.revision(), 7);
        assert!(
            serde_json::to_value(seeded.snapshot())
                .unwrap()
                .get("revision")
                .is_none()
        );
        assert_eq!(
            inspect_with_names_at(&seeded.snapshot(), None, legacy)["revision"],
            7
        );
        assert_eq!(inspect(&seeded.snapshot())["revision"], 0);
    }

    #[test]
    fn fork_is_detached() {
        let parent = Session::with_names_at(operating_scenario(), None, 2).unwrap();
        parent
            .apply(
                vec![Edit::value("Assumptions", "B1", CellValue::Number(21.0))],
                Some(2),
            )
            .unwrap();
        parent.calculate(1);
        let before = parent.snapshot();
        let fork = parent.fork();
        assert_eq!(fork.revision(), 3);
        assert_eq!(fork.snapshot(), before);
        // The fork starts with nothing published and keeps the authored set.
        assert!(fork.published().is_none());
        assert!(parent.published().is_some());
        assert_eq!(
            fork.begin_pass().authored,
            BTreeSet::from(["Assumptions!B1".to_string()])
        );
        fork.apply(
            vec![Edit::value("Assumptions", "B2", CellValue::Number(9.0))],
            Some(3),
        )
        .unwrap();
        assert_eq!(fork.revision(), 4);
        assert_eq!(parent.revision(), 3);
        assert_eq!(parent.snapshot(), before);
        assert_eq!(parent.begin_pass().authored.len(), 1);
        assert_eq!(fork.begin_pass().authored.len(), 2);
    }

    #[test]
    fn authored_cells_follow_value_and_formula_edits_only() {
        let session = Session::new(operating_scenario()).unwrap();
        assert!(session.begin_pass().authored.is_empty());
        let style = Style {
            bold: Some(true),
            ..Style::default()
        };
        session
            .apply(
                vec![
                    Edit::value("Assumptions", "B1", CellValue::Number(21.0)),
                    Edit::formula("Assumptions", "D1", "=1+1"),
                    Edit {
                        sheet: "Assumptions".into(),
                        address: "B2".into(),
                        value: None,
                        formula: None,
                        style: Some(style),
                        restore_absent: false,
                    },
                ],
                None,
            )
            .unwrap();
        assert_eq!(
            session.begin_pass().authored,
            BTreeSet::from(["Assumptions!B1".to_string(), "Assumptions!D1".to_string()])
        );
        session
            .apply(vec![Edit::absent("Assumptions", "D1")], None)
            .unwrap();
        assert_eq!(
            session.begin_pass().authored,
            BTreeSet::from(["Assumptions!B1".to_string()])
        );
    }

    #[test]
    fn revision_counter_stops_at_its_last_value() {
        let session = Session::with_names_at(operating_scenario(), None, u64::MAX).unwrap();
        let before = session.snapshot();
        let error = session
            .apply(
                vec![Edit::value("Assumptions", "B1", CellValue::Number(21.0))],
                Some(u64::MAX),
            )
            .unwrap_err();
        assert_eq!(error.code, "resource_limit");
        assert_eq!(error.message, "revision counter exhausted");
        assert_eq!(session.revision(), u64::MAX);
        assert_eq!(session.snapshot(), before);
        let values = BTreeMap::from([("unit_price".to_string(), CellValue::Number(21.0))]);
        assert_eq!(
            session.set_inputs(&values, None).unwrap_err().code,
            "resource_limit"
        );
        assert_eq!(session.revision(), u64::MAX);
    }

    #[test]
    fn set_inputs_reports_a_coded_conflict() {
        let session = Session::new(operating_scenario()).unwrap();
        let before = session.snapshot();
        let values = BTreeMap::from([("unit_price".to_string(), CellValue::Number(25.0))]);
        let error = session.set_inputs(&values, Some(1)).unwrap_err();
        assert_eq!(error.code, "revision_conflict");
        assert_eq!(
            error.to_string(),
            "revision_conflict: model revision conflict"
        );
        assert_eq!(session.revision(), 0);
        assert_eq!(session.snapshot(), before);
        // An unknown name or a refused value commits nothing.
        let unknown = BTreeMap::from([
            ("unit_price".to_string(), CellValue::Number(25.0)),
            ("nope".to_string(), CellValue::Number(1.0)),
        ]);
        assert_eq!(
            session.set_inputs(&unknown, Some(0)).unwrap_err().code,
            "unknown_input"
        );
        let refused = BTreeMap::from([("unit_price".to_string(), CellValue::Text("x".into()))]);
        assert_eq!(
            session.set_inputs(&refused, Some(0)).unwrap_err().code,
            "invalid_input"
        );
        assert_eq!(session.snapshot(), before);
        assert_eq!(session.set_inputs(&BTreeMap::new(), Some(0)).unwrap(), 0);
        assert_eq!(session.set_inputs(&values, Some(0)).unwrap(), 1);
        assert_eq!(session.set_inputs(&values, None).unwrap(), 2);
    }

    /// Three formulas: a sum, a product no output need read, and one that
    /// does not parse.
    fn three_formula_cells() -> Vec<(&'static str, Cell)> {
        vec![
            ("A1", number(1.0)),
            ("A2", number(2.0)),
            ("A3", Cell::formula("=A1+A2")),
            ("B1", Cell::formula("=A1*10")),
            ("B2", Cell::formula("=1+")),
        ]
    }

    #[test]
    fn pass_counts_range_over_the_closure() {
        let context = CalcContext {
            now_ms: 0,
            utc_offset_minutes: 0,
            seed: 1,
        };
        // No outputs bound: the closure is every cell. A3 and B1 have values
        // (2 formulas); B2 does not parse (1 formula).
        let all = Session::new(model(&three_formula_cells(), &[])).unwrap();
        let pass = all.calculate_pass(1, &context);
        assert_eq!((pass.calculated_formulas, pass.unresolved_formulas), (2, 1));
        assert!(!pass.ended_early);
        assert_eq!(pass.base_revision, None);
        // One bound output, A3 = A1 + A2: the closure holds one formula.
        let bound = Session::new(model(&three_formula_cells(), &[("sum", "A3")])).unwrap();
        let pass = bound.calculate_pass(1, &context);
        assert_eq!((pass.calculated_formulas, pass.unresolved_formulas), (1, 0));
        assert_eq!(pass.report.values["Data!A3"], scalar(3.0));
        let again = bound.calculate_pass(1, &context);
        assert_eq!(again.base_revision, Some(0));
        assert!(again.report.evaluated_cells.is_empty());
        assert_eq!(
            (again.calculated_formulas, again.unresolved_formulas),
            (1, 0)
        );
    }

    #[test]
    fn a_pass_that_ends_early_is_not_published() {
        let context = CalcContext {
            now_ms: 0,
            utc_offset_minutes: 0,
            seed: 1,
        };
        // Two arrays of 60000 cells exceed the budget of 100000 materialized
        // result cells, so the pass stops part-way.
        let mut workbook = model(&[("A1", number(1.0)), ("B1", Cell::formula("=A1+1"))], &[]);
        let session = Session::new(workbook.clone()).unwrap();
        let first = session.calculate_pass(1, &context);
        assert!(!first.ended_early);
        assert_eq!(session.published().unwrap().revision, 0);
        session
            .apply(
                vec![
                    Edit::formula("Data", "C1", "=SEQUENCE(60000)"),
                    Edit::formula("Data", "D1", "=SEQUENCE(60000)"),
                    Edit::value("Data", "A1", CellValue::Number(5.0)),
                ],
                Some(0),
            )
            .unwrap();
        let failed = session.calculate_pass(1, &context);
        assert!(failed.ended_early);
        assert!(!failed.report.stale);
        assert_eq!(failed.report.revision, 1);
        assert!(
            failed
                .report
                .diagnostics
                .iter()
                .any(|diagnostic| diagnostic.code == "resource_limit")
        );
        // Nothing was published at revision 1, and the base is still the
        // completed pass at revision 0 with its dirty set intact.
        assert!(session.published().is_none());
        assert_eq!(session.state().published.as_ref().unwrap().revision, 0);
        assert_eq!(session.state().dirty.len(), 3);
        session
            .apply(
                vec![Edit::absent("Data", "C1"), Edit::absent("Data", "D1")],
                Some(1),
            )
            .unwrap();
        let fixed = session.calculate_pass(1, &context);
        assert!(!fixed.ended_early);
        assert_eq!(fixed.base_revision, Some(0));
        // B1 = A1 + 1 = 6 was recalculated: nothing came from the failed pass.
        assert_eq!(fixed.report.evaluated_cells, vec!["Data!B1".to_string()]);
        assert_eq!(fixed.report.values["Data!B1"], scalar(6.0));
        assert_eq!(session.published().unwrap().revision, 2);
        // A graph-level refusal ends early before any closure is known: the
        // one formula cell of the workbook (B1) is counted unresolved.
        workbook.schema_version = 2;
        let refused = calculate_inner(
            &workbook,
            0,
            1,
            (None, None),
            &BTreeSet::new(),
            &context,
            None,
        );
        assert!(refused.ended_early);
        assert!(refused.report.values.is_empty());
        assert_eq!(
            (refused.calculated_formulas, refused.unresolved_formulas),
            (0, 1)
        );
    }

    /// Deterministic generator so failures replay; no extra dev-dependency.
    struct Lcg(u64);
    impl Lcg {
        fn below(&mut self, n: usize) -> usize {
            self.0 = self
                .0
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            ((self.0 >> 33) as usize) % n
        }
    }
    fn random_edit(rng: &mut Lcg) -> Edit {
        let cell =
            |rng: &mut Lcg| format!("{}{}", ["A", "B", "C", "D"][rng.below(4)], 1 + rng.below(6));
        let (sheet, address) = if rng.below(5) == 0 {
            ("Other", cell(rng))
        } else {
            ("Data", cell(rng))
        };
        let (x, y) = (cell(rng), cell(rng));
        let formula = match rng.below(9) {
            0 => format!("={x}+1"),
            1 => format!("=SUM({x}:{y})"),
            2 => format!("={x}*{y}"),
            3 => format!("=other!{x}+{y}"),
            4 => format!("=Data!{x}-1"),
            5 => "=1/0".to_string(),
            6 => format!("=NOPE({x})"),
            7 => format!("=Missing!{x}"),
            _ => format!("=IF({x}>2,{y},0)"),
        };
        match rng.below(3) {
            0 => Edit::value(sheet, address, CellValue::Number(rng.below(10) as f64)),
            _ => Edit::formula(sheet, address, formula),
        }
    }
    fn assert_matches_full_rebuild(session: &Session) {
        let state = session.state();
        let graph = state.graph.as_ref().expect("session keeps its graph");
        assert_eq!(
            **graph,
            Graph::build(&state.model, state.names.as_deref()).unwrap()
        );
    }
    #[test]
    fn persistent_graph_and_incremental_reports_match_full_rebuilds() {
        let (mut accepted, mut cycles) = (0, 0);
        for seed in 0..40u64 {
            let mut rng = Lcg(seed);
            let mut workbook = model(
                &[("A1", number(1.0)), ("B1", Cell::formula("=A1+1"))],
                if seed % 2 == 0 {
                    &[("main", "B1")]
                } else {
                    &[]
                },
            );
            let mut other = Sheet::new("Other");
            other.cells.insert("A1".into(), number(5.0));
            workbook.sheets.push(other);
            let session = Session::new(workbook).unwrap();
            // Main caches the graph on the first pass, not at construction.
            session.calculate(1);
            for step in 0..60 {
                let edits = (0..1 + rng.below(3))
                    .map(|_| random_edit(&mut rng))
                    .collect::<Vec<_>>();
                // Batches that edit one cell twice are refused; skip them.
                accepted += usize::from(session.apply(edits, None).is_ok());
                assert_matches_full_rebuild(&session);
                if rng.below(3) > 0 {
                    let incremental = session.calculate(1 + rng.below(3));
                    let full = calculate(&session.snapshot(), 1);
                    assert_eq!(incremental.values, full.values, "seed {seed} step {step}");
                    assert_eq!(incremental.outputs, full.outputs, "seed {seed} step {step}");
                    assert_eq!(
                        incremental.diagnostics, full.diagnostics,
                        "seed {seed} step {step}"
                    );
                    cycles += usize::from(
                        full.diagnostics
                            .iter()
                            .any(|d| d.code == "dependency_cycle"),
                    );
                }
            }
        }
        // Guard against a generator that only produces rejected edits.
        assert!(
            accepted > 1500 && cycles > 50,
            "{accepted} accepted, {cycles} cyclic"
        );
    }
    #[test]
    fn rewriting_a_formula_releases_unreferenced_range_precedents() {
        let session = Session::new(model(&[("A1", Cell::formula("=SUM(B1:B3)"))], &[])).unwrap();
        session.calculate(1);
        let graph = session.state().graph.as_ref().unwrap().as_ref().clone();
        assert!(graph.range_precedents.contains_key("Data!A1"));
        assert_eq!(graph.range_precedents["Data!A1"].len(), 1);
        // Multi-cell ranges stay compact: B1:B3 is not expanded into nodes.
        assert!(!graph.dependencies.contains_key("Data!B3"));
        session
            .apply(
                vec![Edit::value("Data", "A1", CellValue::Number(1.0))],
                None,
            )
            .unwrap();
        let state = session.state();
        let graph = state.graph.as_ref().unwrap();
        // Literals are not graph nodes; rewriting the formula to a value clears
        // the compact range and leaves an empty graph (same as a full rebuild).
        assert!(graph.dependencies.is_empty());
        assert!(graph.range_precedents.is_empty());
        assert!(graph.dependents.is_empty());
        assert_eq!((graph.edge_total, graph.expanded_total), (0, 0));
    }
    #[test]
    fn an_edit_over_the_reference_limit_leaves_the_graph_unchanged() {
        let session =
            Session::new(model(&[("A1", Cell::formula("=SUM(B1:B600000)"))], &[])).unwrap();
        session.calculate(1);
        let before = session.state().graph.as_ref().unwrap().as_ref().clone();
        let error = session
            .apply(vec![Edit::formula("Data", "C1", "=SUM(D1:D600000)")], None)
            .unwrap_err();
        assert_eq!(
            error.message,
            format!("expanded workbook references exceed {MAX_RANGE_EVAL_CELLS} cells")
        );
        assert_eq!(**session.state().graph.as_ref().unwrap(), before);
        assert_eq!(session.revision(), 0);
    }
    #[test]
    fn apply_and_calculate_evaluates_only_the_dirty_subgraph() {
        let workbook = model(
            &[
                ("A1", number(1.0)),
                ("A2", number(10.0)),
                ("B1", Cell::formula("=A1+1")),
                ("B2", Cell::formula("=A2+1")),
            ],
            &[],
        );
        let session = Session::new(workbook).unwrap();
        session.calculate(1);
        // Main has no Session::apply_and_calculate; apply then calculate.
        session
            .apply(
                vec![Edit::value("Data", "A1", CellValue::Number(5.0))],
                None,
            )
            .unwrap();
        let report = session.calculate(1);
        assert_eq!(report.evaluated_cells, ["Data!B1"]);
        assert_eq!(report.values["Data!B1"], scalar(6.0));
        assert_eq!(report.values["Data!B2"], scalar(11.0));
        assert_eq!(session.published(), Some(report));
        session
            .apply(vec![Edit::formula("Data", "A1", "=B1")], None)
            .unwrap();
        let cycle = session.calculate(1);
        assert!(
            cycle
                .diagnostics
                .iter()
                .any(|d| d.code == "dependency_cycle")
        );
        session
            .apply(
                vec![Edit::value("Data", "A1", CellValue::Number(2.0))],
                None,
            )
            .unwrap();
        let broken = session.calculate(1);
        assert!(broken.diagnostics.is_empty());
        assert_eq!(broken.values["Data!B1"], scalar(3.0));
    }
}
