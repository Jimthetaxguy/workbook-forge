//! A deliberately bounded Excel formula evaluator and programmable workbook toolkit.
//!
//! This crate focuses on scalar values, A1 references/ranges, common operators,
//! and a small set of frequently used worksheet functions. Unsupported syntax
//! is reported rather than guessed.

pub mod agent;
pub mod browser_contract;
pub mod convert;
pub mod delimited;
pub mod envelope;
pub mod event_log;
pub mod evidence;
pub mod extraction;
pub mod lookup_index;
pub mod model;
pub mod names;
pub mod primitives;
pub mod session;
pub mod toolkit;
pub mod volatile;
#[cfg(target_arch = "wasm32")]
pub mod wasm;
mod worksheet_functions;
pub mod xlsx;
pub mod xml_patterns;
pub use names::{DefinedName, DefinedNames, defined_name_error_code};
pub use toolkit::{
    CalculationReport, CellAddress, CellValue, Edit, InputBinding, Session, Sheet, Style,
    ToolkitError, WorkbookModel, analyze_formula, calculate, copy_formula, inspect,
    operating_scenario, validate_inputs,
};
pub use volatile::CalcContext;

use std::cell::{Cell, RefCell};
use std::collections::{HashMap, HashSet};
use std::fmt;

use lookup_index::LookupCaches;

const MAX_EXCEL_DATE_SERIAL: i64 = 2_958_465;
const MAX_EXACT_INTEGER: f64 = 9_007_199_254_740_992.0;
const MAX_EXACT_INTEGER_U64: u64 = 9_007_199_254_740_992;
const MAX_ARRAY_CELLS: usize = 100_000;
const MAX_TEXT_LENGTH_UNITS: usize = 32_767;
const MAX_FORMULA_LENGTH_UNITS: usize = 8_192;
const MAX_FUNCTION_NESTING: usize = 64;
const MAX_EXPRESSION_NESTING: usize = 96;
const MAX_WILDCARD_WORK: usize = 5_000_000;

#[derive(Clone, Debug, PartialEq)]
pub enum Value {
    Number(f64),
    Text(String),
    Bool(bool),
    Blank,
    Error(FormulaError),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum FormulaError {
    Value,
    Div0,
    Ref,
    Name,
    Num,
    NA,
    Calc,
    Null,
    Spill,
    Unsupported(String),
    Parse(String),
}

impl FormulaError {
    pub fn excel_code(&self) -> Option<&'static str> {
        match self {
            Self::Value => Some("#VALUE!"),
            Self::Div0 => Some("#DIV/0!"),
            Self::Ref => Some("#REF!"),
            Self::Name => Some("#NAME?"),
            Self::Num => Some("#NUM!"),
            Self::NA => Some("#N/A"),
            Self::Calc => Some("#CALC!"),
            Self::Null => Some("#NULL!"),
            Self::Spill => Some("#SPILL!"),
            Self::Unsupported(_) | Self::Parse(_) => None,
        }
    }
}

impl fmt::Display for FormulaError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Value => write!(f, "#VALUE!"),
            Self::Div0 => write!(f, "#DIV/0!"),
            Self::Ref => write!(f, "#REF!"),
            Self::Name => write!(f, "#NAME?"),
            Self::Num => write!(f, "#NUM!"),
            Self::NA => write!(f, "#N/A"),
            Self::Calc => write!(f, "#CALC!"),
            Self::Null => write!(f, "#NULL!"),
            Self::Spill => write!(f, "#SPILL!"),
            Self::Unsupported(reason) => write!(f, "unsupported formula: {reason}"),
            Self::Parse(reason) => write!(f, "formula parse error: {reason}"),
        }
    }
}

impl std::error::Error for FormulaError {}

/// A bounded, rectangular result produced by a formula or materialized range.
#[derive(Clone, Debug, PartialEq)]
pub struct ArrayValue {
    rows: Vec<Vec<Value>>,
    columns: usize,
}

impl ArrayValue {
    fn new(rows: Vec<Vec<Value>>) -> Result<Self, FormulaError> {
        let Some(first_row) = rows.first() else {
            return Err(FormulaError::Value);
        };
        let columns = first_row.len();
        if columns == 0 || rows.iter().any(|row| row.len() != columns) {
            return Err(FormulaError::Value);
        }
        if rows.len().saturating_mul(columns) > MAX_ARRAY_CELLS {
            return Err(FormulaError::Num);
        }
        Ok(Self { rows, columns })
    }

    pub fn rows(&self) -> &[Vec<Value>] {
        &self.rows
    }

    pub fn row_count(&self) -> usize {
        self.rows.len()
    }

    pub fn column_count(&self) -> usize {
        self.columns
    }
}

/// A scalar or shaped formula result. Array values do not imply worksheet spills.
#[derive(Clone, Debug, PartialEq)]
pub enum FormulaResult {
    Scalar(Value),
    Array(ArrayValue),
}

/// Evaluate an Excel-style formula and preserve any rectangular result shape.
///
/// `cells` uses `A1` keys for the current sheet and `Sheet!A1` keys for
/// explicitly qualified references. Missing cells evaluate as blank. Function
/// names and sheet matching are case-insensitive. This returns formula values;
/// it does not project dynamic arrays into worksheet spill cells.
pub fn evaluate_result(
    formula: &str,
    cells: &HashMap<String, Value>,
    sheet_name: &str,
) -> Result<FormulaResult, FormulaError> {
    evaluate_result_in(formula, cells, sheet_name, None, "")
}

/// [`evaluate_result`] inside one recalculation's [`CalcContext`].
///
/// `cell_key` (canonical `Sheet!A1`) keys the random streams of the formula's
/// RAND-family call sites. Without a context, a volatile function captures one
/// on first use with [`CalcContext::capture`] at UTC.
pub fn evaluate_result_in(
    formula: &str,
    cells: &HashMap<String, Value>,
    sheet_name: &str,
    context: Option<&CalcContext>,
    cell_key: &str,
) -> Result<FormulaResult, FormulaError> {
    evaluate_result_with_names(formula, cells, sheet_name, context, cell_key, None)
}

/// [`evaluate_result_in`] with the workbook's defined names: each name in the
/// formula is replaced by what it refers to. Without `names` a name is refused
/// as unsupported.
pub fn evaluate_result_with_names(
    formula: &str,
    cells: &HashMap<String, Value>,
    sheet_name: &str,
    context: Option<&CalcContext>,
    cell_key: &str,
    names: Option<&DefinedNames>,
) -> Result<FormulaResult, FormulaError> {
    evaluate_result_with_caches(formula, cells, sheet_name, context, cell_key, names, None)
}

/// [`evaluate_result_with_names`] with a shared pass-level lookup/range cache.
pub fn evaluate_result_with_caches(
    formula: &str,
    cells: &HashMap<String, Value>,
    sheet_name: &str,
    context: Option<&CalcContext>,
    cell_key: &str,
    names: Option<&DefinedNames>,
    lookup_caches: Option<&LookupCaches>,
) -> Result<FormulaResult, FormulaError> {
    evaluate_result_with_workbook_meta(
        formula,
        cells,
        sheet_name,
        context,
        cell_key,
        names,
        lookup_caches,
        None,
        None,
    )
}

/// [`evaluate_result_with_caches`] with authored formula text and sheet order
/// for FORMULATEXT / ISFORMULA / SHEET / SHEETS.
#[allow(clippy::too_many_arguments)]
pub fn evaluate_result_with_workbook_meta(
    formula: &str,
    cells: &HashMap<String, Value>,
    sheet_name: &str,
    context: Option<&CalcContext>,
    cell_key: &str,
    names: Option<&DefinedNames>,
    lookup_caches: Option<&LookupCaches>,
    cell_formulas: Option<&HashMap<String, String>>,
    sheet_names: Option<&[String]>,
) -> Result<FormulaResult, FormulaError> {
    let mut parser = Parser::with_names(formula, names.map(|names| names.scope(sheet_name)))?;
    let expression = parser.parse_expression(0)?;
    if parser.peek().is_some() {
        return Err(FormulaError::Parse("unexpected trailing input".into()));
    }
    let mut random_sites = HashMap::new();
    number_random_sites(&expression, &mut random_sites);
    // A private cache still helps multiple lookups inside one formula when the
    // caller did not supply a shared pass-level store.
    let local_caches = LookupCaches::default();
    let caches = lookup_caches.unwrap_or(&local_caches);
    let formula_source = if formula.trim_start().starts_with('=') {
        formula
    } else {
        // Keep a leading "=" available for FORMULATEXT self-reference without
        // allocating when the caller already supplied one.
        formula
    };
    let env = Environment {
        cells,
        sheet_name,
        wildcard_work_remaining: Cell::new(MAX_WILDCARD_WORK),
        primitive_value_profile: false,
        context: Cell::new(context.copied()),
        cell_key,
        random_sites,
        lookup_caches: Some(caches),
        let_bindings: RefCell::new(HashMap::new()),
        cell_formulas,
        sheet_names,
        formula_source,
    };
    match eval(&expression, &env)? {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => {
            validate_text_value(&value)?;
            match value {
                Value::Error(error) => Err(error),
                value => Ok(FormulaResult::Scalar(unsigned_zero(value))),
            }
        }
        CalcValue::Range(rows) => {
            for value in rows.iter().flatten() {
                validate_text_value(value)?;
            }
            Ok(FormulaResult::Array(ArrayValue::new(unsigned_zero_rows(
                rows,
            ))?))
        }
        CalcValue::Array(value) => {
            for item in value.rows().iter().flatten() {
                validate_text_value(item)?;
            }
            Ok(FormulaResult::Array(ArrayValue {
                rows: unsigned_zero_rows(value.rows),
                columns: value.columns,
            }))
        }
    }
}

/// Excel has no negative zero, so a result never carries one: binary64
/// gives -0 for `=0*-1`, `=-A1` over a blank cell and similar formulas.
pub(crate) fn unsigned_zero(value: Value) -> Value {
    if let Value::Number(number) = value
        && number == 0.0
    {
        return Value::Number(0.0);
    }
    value
}

fn unsigned_zero_rows(rows: Vec<Vec<Value>>) -> Vec<Vec<Value>> {
    rows.into_iter()
        .map(|row| row.into_iter().map(unsigned_zero).collect())
        .collect()
}

/// Evaluate a scalar formula; use [`evaluate_result`] to preserve array shape.
pub fn evaluate(
    formula: &str,
    cells: &HashMap<String, Value>,
    sheet_name: &str,
) -> Result<Value, FormulaError> {
    match evaluate_result(formula, cells, sheet_name)? {
        FormulaResult::Scalar(value) => Ok(value),
        FormulaResult::Array(_) => Err(FormulaError::Value),
    }
}

#[derive(Clone, Debug, PartialEq)]
enum Expr {
    Number(f64, String), // parsed binary64 value and original numeric token
    Text(String),
    Bool(bool),
    Error(FormulaError),
    Missing,
    Native(CalcValue), // typed primitive values; never emitted by the formula parser
    /// A LET-bound name (uppercase). Only emitted inside LET value/calc parse.
    Ident(String),
    Ref(String, String),           // sheet, A1
    Range(String, String, String), // sheet, start, end
    Unary(char, Box<Expr>),
    Binary(String, Box<Expr>, Box<Expr>),
    Call(String, Vec<Expr>),
    /// An array constant: its column count and its items in row-major order.
    Array(usize, Vec<Expr>),
}

#[derive(Clone, Debug, PartialEq)]
enum CalcValue {
    Scalar(Value),
    /// A scalar kept as a one-cell reference.
    ///
    /// SUM, AVERAGE and COUNT read only numbers inside a reference, so text
    /// and logicals are ignored. AND and OR ignore text and blanks but still
    /// test logicals. Value contexts unwrap it. A scalar XLOOKUP
    /// `if_not_found` literal is never this variant.
    Referenced(Value),
    Range(Vec<Vec<Value>>),
    Array(ArrayValue),
}

fn dereference(value: CalcValue) -> CalcValue {
    match value {
        CalcValue::Referenced(value) => CalcValue::Scalar(value),
        other => other,
    }
}

struct Environment<'a> {
    cells: &'a HashMap<String, Value>,
    sheet_name: &'a str,
    wildcard_work_remaining: Cell<usize>,
    primitive_value_profile: bool,
    /// The pass's clock and seed; captured on first use when absent.
    context: Cell<Option<CalcContext>>,
    /// Canonical `Sheet!A1` of the formula, keying its random streams.
    cell_key: &'a str,
    /// RAND-family call node address -> its source-order ordinal.
    random_sites: HashMap<usize, u64>,
    /// Pass-level range and exact-match caches; shared across formulas when set.
    lookup_caches: Option<&'a LookupCaches>,
    /// Runtime bindings for LET name/value pairs (uppercase keys).
    let_bindings: RefCell<HashMap<String, CalcValue>>,
    /// Authored formula text for FORMULATEXT / ISFORMULA (`Sheet!A1` / `A1`).
    cell_formulas: Option<&'a HashMap<String, String>>,
    /// Workbook sheet order for SHEET / SHEETS; absent means only `sheet_name`.
    sheet_names: Option<&'a [String]>,
    /// Formula text under evaluation (may lack a leading `=`).
    formula_source: &'a str,
}

impl Environment<'_> {
    fn random_site(&self, expr: &Expr) -> u64 {
        self.random_sites
            .get(&(expr as *const Expr as usize))
            .copied()
            .unwrap_or(0)
    }
    /// The `draw`-th uniform value of the RAND-family call `expr`.
    fn uniform(&self, expr: &Expr, draw: u64) -> f64 {
        self.calc_context()
            .uniform(self.cell_key, self.random_site(expr), draw)
    }
    fn calc_context(&self) -> CalcContext {
        if let Some(context) = self.context.get() {
            return context;
        }
        let context = CalcContext::capture(0);
        self.context.set(Some(context));
        context
    }
}

/// Number RAND-family calls in source order (pre-order is source order for a
/// parse tree), so a draw does not depend on which branches were evaluated.
fn number_random_sites(root: &Expr, sites: &mut HashMap<usize, u64>) {
    // Iterative: a flat operator chain is a deep tree.
    let mut pending = vec![root];
    while let Some(expr) = pending.pop() {
        match expr {
            Expr::Unary(_, inner) => pending.push(inner),
            Expr::Binary(_, left, right) => {
                pending.push(right);
                pending.push(left);
            }
            Expr::Call(name, args) => {
                if volatile::RANDOM_FUNCTIONS.contains(&canonical_function_name(name)) {
                    let next = sites.len() as u64;
                    sites.insert(expr as *const Expr as usize, next);
                }
                pending.extend(args.iter().rev());
            }
            _ => {}
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
enum Token {
    Number(f64, String), // parsed binary64 value and original numeric token
    Text(String),
    Error(FormulaError),
    Ident(String),
    QuotedSheet(String),
    Operator(String),
    LParen,
    RParen,
    Comma,
    Colon,
    Bang,
    LBrace,
    RBrace,
    Semicolon,
    Eof,
}

struct Lexer<'a> {
    chars: Vec<char>,
    pos: usize,
    in_array: bool,
    _source: &'a str,
}

impl<'a> Lexer<'a> {
    fn new(source: &'a str) -> Self {
        Self {
            chars: source.chars().collect(),
            pos: 0,
            in_array: false,
            _source: source,
        }
    }

    fn next(&mut self) -> Result<Token, FormulaError> {
        while self.peek_char().is_some_and(char::is_whitespace) {
            self.pos += 1;
        }
        let Some(ch) = self.peek_char() else {
            return Ok(Token::Eof);
        };
        if ch == '"' {
            return self.read_string();
        }
        if ch == '\'' {
            return self.read_quoted_sheet();
        }
        if ch == '#' {
            for (literal, error) in [
                ("#DIV/0!", FormulaError::Div0),
                ("#VALUE!", FormulaError::Value),
                ("#REF!", FormulaError::Ref),
                ("#NAME?", FormulaError::Name),
                ("#NUM!", FormulaError::Num),
                ("#N/A", FormulaError::NA),
                ("#CALC!", FormulaError::Calc),
                ("#NULL!", FormulaError::Null),
                ("#SPILL!", FormulaError::Spill),
            ] {
                let found: String = self.chars[self.pos..].iter().take(literal.len()).collect();
                if found.eq_ignore_ascii_case(literal) {
                    self.pos += literal.len();
                    return Ok(Token::Error(error));
                }
            }
            // The spill-range operator after a reference or call (`A1#`) is
            // syntax Workbook Forge reads but does not calculate; so is any
            // other stray `#`. Python's `_stray_hash_message` says the same.
            let before = self.chars[..self.pos]
                .iter()
                .rev()
                .find(|c| !c.is_whitespace());
            if before.is_some_and(|c| c.is_alphanumeric() || matches!(c, ')' | '$' | '_' | '.')) {
                return Err(FormulaError::Unsupported(
                    "spill range operator # is not supported".into(),
                ));
            }
            return Err(FormulaError::Unsupported(
                "unknown or unsupported error literal".into(),
            ));
        }
        if ch.is_ascii_digit() || (ch == '.' && self.peek_n(1).is_some_and(|c| c.is_ascii_digit()))
        {
            return self.read_number();
        }
        if ch.is_ascii_alphabetic() || ch == '_' || ch == '$' {
            return Ok(Token::Ident(self.read_ident()));
        }
        self.pos += 1;
        match ch {
            '(' => Ok(Token::LParen),
            ')' => Ok(Token::RParen),
            ',' => Ok(Token::Comma),
            ':' => Ok(Token::Colon),
            '!' => Ok(Token::Bang),
            '{' => {
                self.in_array = true;
                Ok(Token::LBrace)
            }
            '}' if self.in_array => {
                self.in_array = false;
                Ok(Token::RBrace)
            }
            ';' if self.in_array => Ok(Token::Semicolon),
            '+' | '-' | '*' | '/' | '^' | '&' | '=' | '<' | '>' => {
                let mut op = ch.to_string();
                if matches!(ch, '<' | '>')
                    && self.peek_char().is_some_and(|c| matches!(c, '=' | '>'))
                {
                    op.push(self.peek_char().unwrap());
                    self.pos += 1;
                }
                Ok(Token::Operator(op))
            }
            '%' => Ok(Token::Operator("%".into())),
            _ => Err(FormulaError::Unsupported(format!("character {ch:?}"))),
        }
    }

    fn peek_char(&self) -> Option<char> {
        self.chars.get(self.pos).copied()
    }
    fn peek_n(&self, n: usize) -> Option<char> {
        self.chars.get(self.pos + n).copied()
    }

    fn read_string(&mut self) -> Result<Token, FormulaError> {
        self.pos += 1;
        let mut out = String::new();
        while let Some(ch) = self.peek_char() {
            self.pos += 1;
            if ch == '"' {
                if self.peek_char() == Some('"') {
                    out.push('"');
                    self.pos += 1;
                } else {
                    return Ok(Token::Text(out));
                }
            } else {
                out.push(ch);
            }
        }
        Err(FormulaError::Parse("unterminated string literal".into()))
    }

    fn read_quoted_sheet(&mut self) -> Result<Token, FormulaError> {
        self.pos += 1;
        let mut out = String::new();
        while let Some(ch) = self.peek_char() {
            self.pos += 1;
            if ch == '\'' {
                if self.peek_char() == Some('\'') {
                    out.push('\'');
                    self.pos += 1;
                } else {
                    return Ok(Token::QuotedSheet(out));
                }
            } else {
                out.push(ch);
            }
        }
        Err(FormulaError::Parse("unterminated sheet name".into()))
    }

    fn read_number(&mut self) -> Result<Token, FormulaError> {
        let start = self.pos;
        while self
            .peek_char()
            .is_some_and(|c| c.is_ascii_digit() || c == '.')
        {
            self.pos += 1;
        }
        if self.peek_char().is_some_and(|c| c == 'e' || c == 'E') {
            self.pos += 1;
            if self.peek_char().is_some_and(|c| c == '+' || c == '-') {
                self.pos += 1;
            }
            while self.peek_char().is_some_and(|c| c.is_ascii_digit()) {
                self.pos += 1;
            }
        }
        let text: String = self.chars[start..self.pos].iter().collect();
        let plain_integer = text.bytes().all(|byte| byte.is_ascii_digit());
        let value = match text.parse::<f64>() {
            Ok(value) => value,
            Err(_) if plain_integer => f64::INFINITY,
            Err(_) => return Err(FormulaError::Parse(format!("invalid number {text}"))),
        };
        Ok(Token::Number(value, text))
    }

    fn read_ident(&mut self) -> String {
        let start = self.pos;
        while self
            .peek_char()
            .is_some_and(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '$'))
        {
            self.pos += 1;
        }
        self.chars[start..self.pos].iter().collect()
    }
}

struct Parser<'n> {
    tokens: Vec<Token>,
    pos: usize,
    names: Option<names::NameScope<'n>>,
    /// Uppercase names bound by an enclosing LET during value/calc parse.
    let_names: HashSet<String>,
}

impl<'n> Parser<'n> {
    fn with_names(
        formula: &str,
        names: Option<names::NameScope<'n>>,
    ) -> Result<Self, FormulaError> {
        let source = formula.trim().strip_prefix('=').unwrap_or(formula.trim());
        if source
            .encode_utf16()
            .take(MAX_FORMULA_LENGTH_UNITS + 1)
            .count()
            > MAX_FORMULA_LENGTH_UNITS
        {
            return Err(FormulaError::Value);
        }
        if let Some(message) = in_cell_array_syntax(source) {
            return Err(FormulaError::Unsupported(message));
        }
        let mut lexer = Lexer::new(source);
        let mut tokens = Vec::new();
        loop {
            let token = lexer.next()?;
            let done = token == Token::Eof;
            tokens.push(token);
            if done {
                break;
            }
        }
        let parser = Self {
            tokens,
            pos: 0,
            names,
            let_names: HashSet::new(),
        };
        parser.validate_nesting()?;
        Ok(parser)
    }

    fn validate_nesting(&self) -> Result<(), FormulaError> {
        let mut stack = Vec::new();
        let mut function_depth = 0;
        for (index, token) in self.tokens.iter().enumerate() {
            match token {
                Token::LParen => {
                    if stack.len() >= MAX_EXPRESSION_NESTING {
                        return Err(FormulaError::Value);
                    }
                    let is_function =
                        index > 0 && matches!(&self.tokens[index - 1], Token::Ident(_));
                    if is_function {
                        function_depth += 1;
                        if function_depth > MAX_FUNCTION_NESTING {
                            return Err(FormulaError::Value);
                        }
                    }
                    stack.push(is_function);
                }
                Token::RParen => {
                    if let Some(is_function) = stack.pop()
                        && is_function
                    {
                        function_depth -= 1;
                    }
                }
                _ => {}
            }
        }
        Ok(())
    }

    fn peek(&self) -> Option<&Token> {
        self.tokens.get(self.pos).filter(|t| **t != Token::Eof)
    }
    fn take(&mut self) -> Token {
        let t = self.tokens.get(self.pos).cloned().unwrap_or(Token::Eof);
        self.pos += 1;
        t
    }

    fn names_seen(&self) -> usize {
        self.names.as_ref().map_or(0, names::NameScope::seen)
    }

    fn parse_expression(&mut self, min_bp: u8) -> Result<Expr, FormulaError> {
        let names_before = self.names_seen();
        let mut lhs = match self.take() {
            Token::Number(n, source) => Expr::Number(n, source),
            Token::Text(s) => Expr::Text(s),
            Token::Error(error) => Expr::Error(error),
            Token::Operator(op) if op == "+" || op == "-" => {
                let mut operators = vec![op.chars().next().unwrap()];
                while matches!(self.peek(), Some(Token::Operator(next)) if next == "+" || next == "-")
                {
                    let Token::Operator(next) = self.take() else {
                        unreachable!();
                    };
                    operators.push(next.chars().next().unwrap());
                }
                let mut operand = self.parse_expression(27)?;
                for operator in operators.into_iter().rev() {
                    operand = Expr::Unary(operator, Box::new(operand));
                }
                operand
            }
            Token::LParen => {
                let e = self.parse_expression(0)?;
                self.expect(Token::RParen)?;
                e
            }
            Token::LBrace => self.parse_array_constant()?,
            // TRUE and FALSE are logical constants; TRUE() and FALSE() are the
            // zero-argument functions that return them.
            Token::Ident(name)
                if name.eq_ignore_ascii_case("TRUE") && self.peek() != Some(&Token::LParen) =>
            {
                Expr::Bool(true)
            }
            Token::Ident(name)
                if name.eq_ignore_ascii_case("FALSE") && self.peek() != Some(&Token::LParen) =>
            {
                Expr::Bool(false)
            }
            Token::Ident(name) => self.parse_name_or_call(name, false)?,
            Token::QuotedSheet(name) => self.parse_name_or_call(name, true)?,
            other => {
                return Err(FormulaError::Parse(format!(
                    "expected value, found {other:?}"
                )));
            }
        };

        loop {
            if self.peek() == Some(&Token::Operator("%".into())) {
                if 30 < min_bp {
                    break;
                }
                self.take();
                lhs = Expr::Unary('%', Box::new(lhs));
                continue;
            }
            let Some((op, left_bp, right_bp)) = self.infix_binding() else {
                break;
            };
            if left_bp < min_bp {
                break;
            }
            self.take();
            let rhs = self.parse_expression(right_bp)?;
            if op == ":" {
                // A defined name is not a range endpoint here, as in Python's
                // parser, which reads only cells on either side of ':'.
                if self.names_seen() != names_before {
                    return Err(FormulaError::Parse(
                        "range endpoint must be a cell reference".into(),
                    ));
                }
                lhs = match (lhs, rhs) {
                    (Expr::Ref(s1, a), Expr::Ref(s2, b)) => {
                        if !s1.is_empty() && !s2.is_empty() && !s1.eq_ignore_ascii_case(&s2) {
                            return Err(FormulaError::Unsupported(
                                "range endpoints must refer to the same worksheet".into(),
                            ));
                        }
                        let sheet = if s1.is_empty() { s2 } else { s1 };
                        Expr::Range(sheet, a, b)
                    }
                    _ => {
                        return Err(FormulaError::Unsupported(
                            "range endpoints must be A1 references on one sheet".into(),
                        ));
                    }
                };
            } else {
                lhs = Expr::Binary(op, Box::new(lhs), Box::new(rhs));
            }
        }
        Ok(lhs)
    }

    /// An array constant (ECMA-376 Part 1, 18.17.2.1): rows of equal length
    /// separated by semicolons, each a comma-separated list of numbers, text,
    /// logical values and error values. A number may carry one sign.
    fn parse_array_constant(&mut self) -> Result<Expr, FormulaError> {
        let mut rows: Vec<Vec<Expr>> = vec![Vec::new()];
        loop {
            let sign = match self.peek() {
                Some(Token::Operator(op)) if op == "+" || op == "-" => {
                    let sign = op.chars().next();
                    self.take();
                    sign
                }
                _ => None,
            };
            let item = match (self.take(), sign) {
                (Token::Number(n, source), None) => Expr::Number(n, source),
                (Token::Number(n, source), Some(sign)) => {
                    Expr::Unary(sign, Box::new(Expr::Number(n, source)))
                }
                (Token::Text(text), None) => Expr::Text(text),
                (Token::Error(error), None) => Expr::Error(error),
                (Token::Ident(name), None) if name.eq_ignore_ascii_case("TRUE") => Expr::Bool(true),
                (Token::Ident(name), None) if name.eq_ignore_ascii_case("FALSE") => {
                    Expr::Bool(false)
                }
                (other, _) => {
                    return Err(FormulaError::Parse(format!(
                        "expected array constant item, found {other:?}"
                    )));
                }
            };
            rows.last_mut().expect("a row").push(item);
            match self.take() {
                Token::Comma => {}
                Token::Semicolon => rows.push(Vec::new()),
                Token::RBrace => break,
                other => {
                    return Err(FormulaError::Parse(format!(
                        "unexpected {other:?} in array constant"
                    )));
                }
            }
        }
        let columns = rows[0].len();
        if rows.iter().any(|row| row.len() != columns) {
            return Err(FormulaError::Parse(
                "array constant rows must have equal length".into(),
            ));
        }
        Ok(Expr::Array(columns, rows.into_iter().flatten().collect()))
    }

    fn infix_binding(&self) -> Option<(String, u8, u8)> {
        match self.peek()? {
            Token::Colon => Some((":".into(), 35, 36)),
            Token::Operator(op) => match op.as_str() {
                "=" | "<>" | "<" | "<=" | ">" | ">=" => Some((op.clone(), 5, 6)),
                "&" => Some((op.clone(), 10, 11)),
                "+" | "-" => Some((op.clone(), 15, 16)),
                "*" | "/" => Some((op.clone(), 20, 21)),
                // Excel treats negation as higher precedence than exponentiation,
                // and groups repeated exponent operators left-to-right.
                "^" => Some((op.clone(), 26, 27)),
                _ => None,
            },
            _ => None,
        }
    }

    fn parse_name_or_call(&mut self, name: String, quoted: bool) -> Result<Expr, FormulaError> {
        // A 3D reference spans a run of sheets: `Jan:Mar!B2` lexes as
        // name, colon, name, bang; `'Q2 Apr:Q2 May'!B2` as one quoted name
        // holding the colon (Excel forbids ':' in a sheet name).
        let span = if name.contains(':') && self.peek() == Some(&Token::Bang) {
            Some(name.clone())
        } else if self.peek() == Some(&Token::Colon)
            && self.tokens.get(self.pos + 2) == Some(&Token::Bang)
            // `A1:Data!A2` is a range whose end is sheet-qualified; Excel
            // quotes sheet names shaped like cells, so only a non-cell name
            // can open an unquoted sheet span.
            && validate_cell_ref(&name).is_err()
        {
            match self.tokens.get(self.pos + 1) {
                Some(Token::Ident(last) | Token::QuotedSheet(last)) => {
                    Some(format!("{name}:{last}"))
                }
                _ => None,
            }
        } else {
            None
        };
        if let Some(span) = span {
            return Err(FormulaError::Unsupported(three_d_reference_message(&span)));
        }
        let sheet_qualifier = if self.peek() == Some(&Token::Bang) {
            self.take();
            Some(name.clone())
        } else {
            None
        };
        if let Some(sheet) = sheet_qualifier {
            let address = match self.take() {
                Token::Ident(s) => s,
                other => {
                    return Err(FormulaError::Parse(format!(
                        "expected cell reference after !, found {other:?}"
                    )));
                }
            };
            validate_cell_ref(&address)?;
            return Ok(Expr::Ref(sheet, address));
        }
        if self.peek() == Some(&Token::LParen) {
            let upper = name.to_ascii_uppercase();
            if upper == "LET" {
                return self.parse_let_call();
            }
            self.take();
            let mut args = Vec::new();
            if self.peek() != Some(&Token::RParen) {
                loop {
                    if matches!(self.peek(), Some(Token::Comma | Token::RParen)) {
                        args.push(Expr::Missing);
                    } else {
                        args.push(self.parse_expression(0)?);
                    }
                    if self.peek() != Some(&Token::Comma) {
                        break;
                    }
                    self.take();
                    if self.peek() == Some(&Token::RParen) {
                        args.push(Expr::Missing);
                        break;
                    }
                }
            }
            self.expect(Token::RParen)?;
            return Ok(Expr::Call(upper, args));
        }
        let upper = name.to_ascii_uppercase();
        if self.let_names.contains(&upper) {
            return Ok(Expr::Ident(upper));
        }
        // An unqualified identifier is an A1 reference if it has the expected
        // shape; anything else (R1C1Total, C3PO, RC_Rate) is a name, reported
        // with the same words as Python.
        if validate_cell_ref(&name).is_err() {
            if !quoted && let Some(scope) = &self.names {
                return scope.resolve(&name);
            }
            return Err(FormulaError::Unsupported(format!(
                "unsupported name '{name}'"
            )));
        }
        Ok(Expr::Ref(String::new(), upper))
    }

    fn parse_let_call(&mut self) -> Result<Expr, FormulaError> {
        // Caller already saw LET + '(' peek; consume '('.
        self.take();
        let saved_names = self.let_names.clone();
        let mut args = Vec::new();
        let result = (|| {
            loop {
                match self.peek().cloned() {
                    Some(Token::Ident(raw))
                        if self.tokens.get(self.pos + 1) != Some(&Token::LParen)
                            && self.tokens.get(self.pos + 1) != Some(&Token::Bang) =>
                    {
                        let name_upper = raw.to_ascii_uppercase();
                        let next = self.tokens.get(self.pos + 1).cloned();
                        if next == Some(Token::RParen) {
                            self.take();
                            if name_upper == "TRUE" {
                                args.push(Expr::Bool(true));
                            } else if name_upper == "FALSE" {
                                args.push(Expr::Bool(false));
                            } else if self.let_names.contains(&name_upper) {
                                args.push(Expr::Ident(name_upper));
                            } else if validate_cell_ref(&raw).is_ok() {
                                args.push(Expr::Ref(String::new(), name_upper));
                            } else if let Some(scope) = &self.names {
                                args.push(scope.resolve(&raw)?);
                            } else {
                                return Err(FormulaError::Unsupported(format!(
                                    "unsupported name '{raw}'"
                                )));
                            }
                            self.expect(Token::RParen)?;
                            break;
                        }
                        if next == Some(Token::Comma) {
                            if name_upper == "TRUE" || name_upper == "FALSE" {
                                return Err(FormulaError::Parse(
                                    "LET name cannot be TRUE or FALSE".into(),
                                ));
                            }
                            if validate_cell_ref(&raw).is_ok() {
                                // Cell-shaped tokens cannot be LET names (Excel
                                // range-syntax rule); treat as a calculation.
                                args.push(self.parse_expression(0)?);
                                self.expect(Token::RParen)?;
                                break;
                            }
                            self.take();
                            self.take(); // comma
                            let value = self.parse_expression(0)?;
                            args.push(Expr::Ident(name_upper.clone()));
                            args.push(value);
                            self.let_names.insert(name_upper);
                            if self.peek() == Some(&Token::RParen) {
                                return Err(FormulaError::Parse(
                                    "LET requires a calculation as the final argument".into(),
                                ));
                            }
                            self.expect(Token::Comma)?;
                            continue;
                        }
                        // Ident starts a calculation expression.
                        args.push(self.parse_expression(0)?);
                        self.expect(Token::RParen)?;
                        break;
                    }
                    _ => {
                        args.push(self.parse_expression(0)?);
                        self.expect(Token::RParen)?;
                        break;
                    }
                }
            }
            if args.len() < 3 || args.len() % 2 == 0 {
                return Err(FormulaError::Parse(
                    "LET requires one or more name/value pairs and a final calculation".into(),
                ));
            }
            Ok(Expr::Call("LET".into(), args))
        })();
        self.let_names = saved_names;
        result
    }

    fn expect(&mut self, expected: Token) -> Result<(), FormulaError> {
        let actual = self.take();
        if actual == expected {
            Ok(())
        } else {
            Err(FormulaError::Parse(format!(
                "expected {expected:?}, found {actual:?}"
            )))
        }
    }
}

/// Shared with Python (`workbook_forge._three_d_reference_message`).
fn three_d_reference_message(span: &str) -> String {
    format!("3D reference {span}: a reference across a range of sheets is not calculated")
}

/// Excel's in-cell array functions (Excel Beta, September 2026).
pub const IN_CELL_ARRAY_FUNCTIONS: [&str; 4] = ["FLATTEN", "HAS", "HASANY", "HASALL"];
const IN_CELL_ARRAY_SPAN_LIMIT: usize = 40;

/// Shared with Python (`workbook_forge._in_cell_array_braces_message`).
fn in_cell_array_braces_message(span: &[char]) -> String {
    let mut text: String = span.iter().take(IN_CELL_ARRAY_SPAN_LIMIT).collect();
    if span.len() > IN_CELL_ARRAY_SPAN_LIMIT {
        text.push_str("...");
    }
    format!(
        "in-cell array {text}: braces around a formula or an array keep an array in one cell (Excel arrays in cells), which is not calculated"
    )
}

/// Shared with Python (`workbook_forge._in_cell_array_function_message`).
fn in_cell_array_function_message(name: &str) -> String {
    format!(
        "in-cell array function {name}: FLATTEN, HAS, HASANY and HASALL work on Excel arrays in cells and are not calculated"
    )
}

/// Index just past the quoted run opening at `index` (doubled quotes escape).
fn skip_quoted(source: &[char], mut index: usize, quote: char) -> usize {
    index += 1;
    while index < source.len() {
        if source[index] == quote {
            if source.get(index + 1) == Some(&quote) {
                index += 2;
                continue;
            }
            return index + 1;
        }
        index += 1;
    }
    index
}

/// One classic array-constant item: a number, text, TRUE/FALSE or an error.
fn is_array_constant_item(item: &[char]) -> bool {
    let text: String = item.iter().collect();
    let text = text.trim();
    if text.is_empty() {
        return true;
    }
    if text.eq_ignore_ascii_case("TRUE") || text.eq_ignore_ascii_case("FALSE") {
        return true;
    }
    let chars: Vec<char> = text.chars().collect();
    if chars[0] == '"' {
        // A whole quoted text: "" escapes, and the closing quote is last.
        let mut i = 1;
        while i < chars.len() {
            if chars[i] == '"' {
                if chars.get(i + 1) == Some(&'"') {
                    i += 2;
                    continue;
                }
                return i == chars.len() - 1;
            }
            i += 1;
        }
        return false;
    }
    if chars[0] == '#' {
        let body = &chars[1..];
        let core = match body.last() {
            Some('!' | '?') => &body[..body.len() - 1],
            _ => body,
        };
        return !core.is_empty()
            && core
                .iter()
                .all(|c| c.is_ascii_alphanumeric() || *c == '/' || *c == '_');
    }
    // [+-]? (digits [. digits*] | . digits) ([eE] [+-]? digits)?
    let mut i = 0;
    if matches!(chars.get(i), Some('+' | '-')) {
        i += 1;
    }
    let start = i;
    while chars.get(i).is_some_and(char::is_ascii_digit) {
        i += 1;
    }
    let integer = i > start;
    if chars.get(i) == Some(&'.') {
        i += 1;
        let fraction = i;
        while chars.get(i).is_some_and(char::is_ascii_digit) {
            i += 1;
        }
        if !integer && i == fraction {
            return false;
        }
    } else if !integer {
        return false;
    }
    if matches!(chars.get(i), Some('e' | 'E')) {
        i += 1;
        if matches!(chars.get(i), Some('+' | '-')) {
            i += 1;
        }
        let exponent = i;
        while chars.get(i).is_some_and(char::is_ascii_digit) {
            i += 1;
        }
        if i == exponent {
            return false;
        }
    }
    i == chars.len()
}

fn is_array_constant(content: &[char]) -> bool {
    let mut start = 0;
    let mut index = 0;
    while index < content.len() {
        if content[index] == '"' {
            index = skip_quoted(content, index, '"');
            continue;
        }
        if matches!(content[index], ',' | ';') {
            if !is_array_constant_item(&content[start..index]) {
                return false;
            }
            start = index + 1;
        }
        index += 1;
    }
    is_array_constant_item(&content[start.min(content.len())..])
}

/// The message for the first in-cell array construct in a formula, or `None`.
/// Shared with Python (`workbook_forge._in_cell_array_syntax`): braces whose
/// contents are not a classic array constant (`{{1,2,3};{4,5,6}}`,
/// `{SEQUENCE(3)}`), and calls to FLATTEN, HAS, HASANY or HASALL with or
/// without the `_xlfn.`/`_xlws.` prefixes, outside text and quoted sheet names.
pub fn in_cell_array_syntax(source: &str) -> Option<String> {
    let source: Vec<char> = source.chars().collect();
    let mut index = 0;
    while index < source.len() {
        let ch = source[index];
        if ch == '"' || ch == '\'' {
            index = skip_quoted(&source, index, ch);
            continue;
        }
        if ch == '{' {
            let mut depth = 0usize;
            let mut end = index;
            while end < source.len() {
                if source[end] == '"' {
                    end = skip_quoted(&source, end, '"');
                    continue;
                }
                if source[end] == '{' {
                    depth += 1;
                } else if source[end] == '}' {
                    depth -= 1;
                    if depth == 0 {
                        break;
                    }
                }
                end += 1;
            }
            if end >= source.len() {
                return None;
            }
            if !is_array_constant(&source[index + 1..end]) {
                return Some(in_cell_array_braces_message(&source[index..=end]));
            }
            index = end + 1;
            continue;
        }
        if ch.is_ascii_alphabetic() || ch == '_' {
            let mut end = index;
            while end < source.len()
                && (source[end].is_ascii_alphanumeric() || matches!(source[end], '_' | '.'))
            {
                end += 1;
            }
            let upper: String = source[index..end]
                .iter()
                .collect::<String>()
                .to_ascii_uppercase();
            let name = upper
                .strip_prefix("_XLFN._XLWS.")
                .or_else(|| upper.strip_prefix("_XLFN."))
                .or_else(|| upper.strip_prefix("_XLWS."))
                .unwrap_or(&upper);
            if IN_CELL_ARRAY_FUNCTIONS.contains(&name) && source.get(end) == Some(&'(') {
                return Some(in_cell_array_function_message(name));
            }
            index = end;
            continue;
        }
        index += 1;
    }
    None
}

fn validate_cell_ref(address: &str) -> Result<(), FormulaError> {
    let clean = address.replace('$', "");
    let split = clean
        .find(|c: char| c.is_ascii_digit())
        .ok_or_else(|| FormulaError::Unsupported(format!("name/reference {address}")))?;
    let (col, row) = clean.split_at(split);
    // The shape Python's lexer reads as a cell: one to three column letters
    // and a row without a leading zero. `RATE2` or `Tax2026` cannot be a cell
    // in any grid, so it is a name (as `XFE1`, three letters, is not).
    if col.is_empty()
        || col.len() > 3
        || !col.chars().all(|c| c.is_ascii_alphabetic())
        || row.is_empty()
        || !row.chars().all(|c| c.is_ascii_digit())
        || row.starts_with('0')
    {
        return Err(FormulaError::Unsupported(format!(
            "only A1 cell references are supported: {address}"
        )));
    }
    Ok(())
}

/// Excel compatibility prefixes affect dispatch, not the original formula or
/// copied expression text. Only recognized prefix forms and inventory names
/// normalize; unknown/repeated/reversed prefixes remain unsupported.
fn canonical_function_name(name: &str) -> &str {
    let suffix = name
        .strip_prefix("_XLFN._XLWS.")
        .or_else(|| name.strip_prefix("_XLFN."))
        .or_else(|| name.strip_prefix("_XLWS."));
    let Some(suffix) = suffix else {
        return name;
    };
    static INVENTORY: std::sync::OnceLock<HashSet<String>> = std::sync::OnceLock::new();
    let inventory = INVENTORY.get_or_init(|| {
        crate::extraction::pattern_catalog()["functions"]
            .as_object()
            .expect("function inventory")
            .keys()
            .cloned()
            .collect()
    });
    if inventory.contains(suffix) {
        suffix
    } else {
        name
    }
}

fn eval(expr: &Expr, env: &Environment<'_>) -> Result<CalcValue, FormulaError> {
    match expr {
        Expr::Number(n, _) if n.is_finite() => Ok(scalar(Value::Number(*n))),
        Expr::Number(_, _) => Err(FormulaError::Num),
        Expr::Text(s) => Ok(scalar(Value::Text(s.clone()))),
        Expr::Bool(b) => Ok(scalar(Value::Bool(*b))),
        Expr::Error(error) => Ok(scalar(Value::Error(error.clone()))),
        Expr::Missing => Err(FormulaError::Value),
        Expr::Native(value) => Ok(value.clone()),
        Expr::Ident(name) => env
            .let_bindings
            .borrow()
            .get(name)
            .cloned()
            .ok_or(FormulaError::Name),
        Expr::Array(columns, items) => {
            let items: Vec<Value> = items
                .iter()
                .map(|item| eval_scalar(item, env).unwrap_or_else(Value::Error))
                .collect();
            Ok(CalcValue::Array(ArrayValue::new(
                items.chunks(*columns).map(<[Value]>::to_vec).collect(),
            )?))
        }
        Expr::Ref(sheet, addr) => Ok(scalar(read_cell(env, sheet, addr))),
        Expr::Range(sheet, start, end) => Ok(CalcValue::Range(read_range(env, sheet, start, end)?)),
        Expr::Unary(_, _) => {
            let mut operations = Vec::new();
            let mut current = expr;
            while let Expr::Unary(operator, inner) = current {
                operations.push(*operator);
                current = inner;
            }
            let value = eval_scalar(current, env)?;
            let mut number = to_number(&value)?;
            for operator in operations.into_iter().rev() {
                number = match operator {
                    '+' => number,
                    '-' => -number,
                    '%' => number / 100.0,
                    _ => {
                        return Err(FormulaError::Unsupported(format!(
                            "unary operator {operator}"
                        )));
                    }
                };
            }
            Ok(scalar(Value::Number(number)))
        }
        Expr::Binary(_, _, _) => {
            let mut chain = Vec::new();
            let mut current = expr;
            while let Expr::Binary(operator, left, right) = current {
                chain.push((operator.as_str(), right.as_ref()));
                current = left;
            }
            let mut value = eval(current, env);
            for (operator, right) in chain.into_iter().rev() {
                let right_value = eval(right, env);
                value = apply_binary_results(
                    operator,
                    value,
                    right_value,
                    !env.primitive_value_profile,
                );
            }
            value
        }
        Expr::Call(source_name, args) => {
            let name = canonical_function_name(source_name);
            match name {
                "SEQUENCE" => sequence_call(args, env).map(CalcValue::Array),
                "RAND" | "RANDBETWEEN" => random_call(name, expr, args, env).map(scalar),
                "RANDARRAY" => randarray_call(expr, args, env).map(CalcValue::Array),
                "FILTER" => filter_call(args, env),
                "SORT" => sort_call(args, env),
                "UNIQUE" => unique_call(args, env),
                "TEXTSPLIT" => textsplit_call(args, env),
                "TRANSPOSE" | "TOCOL" | "TOROW" | "HSTACK" | "VSTACK" | "CHOOSECOLS"
                | "CHOOSEROWS" | "TAKE" | "DROP" | "EXPAND" | "WRAPCOLS" | "WRAPROWS"
                | "SORTBY" | "TRIMRANGE" => {
                    worksheet_functions::array_shaping_call(name, args, env)
                }
                "LET" => let_call(args, env),
                "IF" | "IFERROR" | "IFNA" | "IFS" | "SWITCH" => selection_call(name, args, env),
                "XLOOKUP" | "XMATCH" => xlookup_family(name, args, env),
                "INDEX" => index_call(name, args, env),
                "OFFSET" => worksheet_functions::offset_call(args, env),
                "CHOOSE" => worksheet_functions::choose_call(args, env),
                "FISHER" | "FISHERINV" | "TRIMMEAN" | "MODE.MULT" => {
                    worksheet_functions::fisher_trimmean_mode_mult_call(name, args, env)
                }
                "FREQUENCY" => worksheet_functions::frequency_call(args, env),
                _ if worksheet_functions::is_regression_array_function(name) => {
                    worksheet_functions::regression_array_call(name, args, env)
                }
                _ if worksheet_functions::is_matrix_function(name) => {
                    worksheet_functions::matrix_call(name, args, env)
                }
                _ => eval_call(name, args, env).map(scalar),
            }
        }
    }
}

fn apply_binary_results(
    op: &str,
    left_value: Result<CalcValue, FormulaError>,
    right_value: Result<CalcValue, FormulaError>,
    worksheet: bool,
) -> Result<CalcValue, FormulaError> {
    match (left_value, right_value) {
        (Ok(CalcValue::Scalar(Value::Error(error))), Ok(right))
            if calc_value_shape(&right).is_none() =>
        {
            Ok(scalar(Value::Error(error)))
        }
        (Ok(CalcValue::Scalar(Value::Error(error))), Err(_)) => Ok(scalar(Value::Error(error))),
        (Ok(left), Ok(CalcValue::Scalar(Value::Error(error))))
            if calc_value_shape(&left).is_none()
                && !matches!(op, "=" | "<>" | "<" | "<=" | ">" | ">=") =>
        {
            Ok(scalar(Value::Error(error)))
        }
        (Ok(left), Ok(right)) => apply_binary_values(op, left, right, worksheet),
        (Err(error), Ok(right @ (CalcValue::Range(_) | CalcValue::Array(_)))) => {
            apply_binary_values(op, scalar(Value::Error(error)), right, worksheet)
        }
        (Ok(left @ (CalcValue::Range(_) | CalcValue::Array(_))), Err(error)) => {
            apply_binary_values(op, left, scalar(Value::Error(error)), worksheet)
        }
        (Err(error), _) => Err(error),
        (_, Err(error)) => Err(error),
    }
}

fn scalar(value: Value) -> CalcValue {
    CalcValue::Scalar(value)
}

fn calc_value_shape(value: &CalcValue) -> Option<(usize, usize)> {
    match value {
        CalcValue::Scalar(_) | CalcValue::Referenced(_) => None,
        CalcValue::Range(rows) => Some((rows.len(), rows.first().map_or(0, Vec::len))),
        CalcValue::Array(array) => Some((array.row_count(), array.column_count())),
    }
}

fn calc_value_matrix(value: CalcValue) -> Vec<Vec<Value>> {
    match value {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => vec![vec![value]],
        CalcValue::Range(rows) => rows,
        CalcValue::Array(array) => array.rows,
    }
}

fn result_matrix(value: CalcValue) -> Result<Vec<Vec<Value>>, FormulaError> {
    if let CalcValue::Scalar(Value::Error(error)) = &value {
        return Err(error.clone());
    }
    Ok(calc_value_matrix(value))
}

fn validate_finite_array_numbers(rows: &[Vec<Value>]) -> Result<(), FormulaError> {
    if rows
        .iter()
        .flatten()
        .any(|value| matches!(value, Value::Number(number) if !number.is_finite()))
    {
        return Err(FormulaError::Num);
    }
    Ok(())
}

fn optional_scalar_argument(
    expression: Option<&Expr>,
    env: &Environment<'_>,
) -> Result<Option<Value>, FormulaError> {
    let Some(expression) = expression else {
        return Ok(None);
    };
    if matches!(expression, Expr::Missing) {
        return Ok(None);
    }
    match eval(expression, env)? {
        CalcValue::Scalar(Value::Error(error)) | CalcValue::Referenced(Value::Error(error)) => {
            Err(error)
        }
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => Ok(Some(value)),
        CalcValue::Range(_) | CalcValue::Array(_) => Err(FormulaError::Value),
    }
}

fn integer_selector(value: &Value) -> Result<i64, FormulaError> {
    let Value::Number(number) = value else {
        return Err(FormulaError::Value);
    };
    if !number.is_finite()
        || number.fract() != 0.0
        || *number < i64::MIN as f64
        || *number > i64::MAX as f64
    {
        return Err(FormulaError::Value);
    }
    Ok(*number as i64)
}

#[derive(Clone, Debug)]
enum SortKey {
    Number(f64),
    Text(String),
}

fn sort_key(value: &Value) -> Result<SortKey, FormulaError> {
    match value {
        Value::Number(number) if number.is_finite() => Ok(SortKey::Number(*number)),
        Value::Number(_) => Err(FormulaError::Num),
        Value::Text(text) => Ok(SortKey::Text(text.to_ascii_lowercase())),
        Value::Bool(_) | Value::Blank | Value::Error(_) => Err(FormulaError::Value),
    }
}

fn compare_sort_keys(left: &SortKey, right: &SortKey) -> std::cmp::Ordering {
    match (left, right) {
        (SortKey::Number(left), SortKey::Number(right)) => left
            .partial_cmp(right)
            .expect("SORT rejects non-finite numbers before comparison"),
        (SortKey::Text(left), SortKey::Text(right)) => left.cmp(right),
        _ => unreachable!("SORT validates one key type before comparison"),
    }
}

fn sort_call(args: &[Expr], env: &Environment<'_>) -> Result<CalcValue, FormulaError> {
    arity("SORT", args, 1, 4)?;
    let matrix = result_matrix(eval(&args[0], env)?)?;
    let sort_index = optional_scalar_argument(args.get(1), env)?.unwrap_or(Value::Number(1.0));
    let sort_order = optional_scalar_argument(args.get(2), env)?.unwrap_or(Value::Number(1.0));
    let by_col = optional_scalar_argument(args.get(3), env)?.unwrap_or(Value::Bool(false));
    let sort_index = integer_selector(&sort_index)?;
    let sort_order = integer_selector(&sort_order)?;
    if !matches!(sort_order, 1 | -1) {
        return Err(FormulaError::Value);
    }
    let by_col = match by_col {
        Value::Bool(value) => value,
        _ => return Err(FormulaError::Value),
    };

    let rows = matrix.len();
    let columns = matrix.first().map_or(0, Vec::len);
    let key_limit = if by_col { rows } else { columns };
    if sort_index < 1 || sort_index as usize > key_limit {
        return Err(FormulaError::Value);
    }
    let keys: Vec<&Value> = if by_col {
        matrix[sort_index as usize - 1].iter().collect()
    } else {
        matrix
            .iter()
            .map(|row| &row[sort_index as usize - 1])
            .collect()
    };
    if let Some(Value::Error(error)) = keys
        .iter()
        .copied()
        .find(|value| matches!(value, Value::Error(_)))
    {
        return Err(error.clone());
    }
    let mut parsed_keys = Vec::with_capacity(keys.len());
    let mut key_kind = None;
    for value in keys {
        let key = sort_key(value)?;
        let is_number = matches!(key, SortKey::Number(_));
        if key_kind.is_some_and(|previous_kind| previous_kind != is_number) {
            return Err(FormulaError::Value);
        }
        key_kind = Some(is_number);
        parsed_keys.push(key);
    }
    let keys = parsed_keys;

    let mut order: Vec<usize> = (0..keys.len()).collect();
    order.sort_by(|left, right| {
        let ordering = compare_sort_keys(&keys[*left], &keys[*right]);
        if sort_order == -1 {
            ordering.reverse()
        } else {
            ordering
        }
    });
    let result: Vec<Vec<Value>> = if by_col {
        matrix
            .iter()
            .map(|row| order.iter().map(|index| row[*index].clone()).collect())
            .collect()
    } else {
        order
            .into_iter()
            .map(|index| matrix[index].clone())
            .collect()
    };
    validate_finite_array_numbers(&result)?;
    ArrayValue::new(result).map(CalcValue::Array)
}

#[derive(Clone, Debug, Eq, Hash, PartialEq)]
enum UniqueCellKey {
    Number(u64),
    AsciiText(String),
    UnicodeText(String),
    Bool(bool),
    Blank,
}

fn unique_cell_key(value: &Value) -> Result<UniqueCellKey, FormulaError> {
    match value {
        Value::Number(number) if number.is_finite() => {
            let canonical = if *number == 0.0 { 0.0 } else { *number };
            Ok(UniqueCellKey::Number(canonical.to_bits()))
        }
        Value::Number(_) => Err(FormulaError::Num),
        Value::Text(text) if text.is_ascii() => {
            Ok(UniqueCellKey::AsciiText(text.to_ascii_lowercase()))
        }
        Value::Text(text) => Ok(UniqueCellKey::UnicodeText(text.clone())),
        Value::Bool(value) => Ok(UniqueCellKey::Bool(*value)),
        Value::Blank => Ok(UniqueCellKey::Blank),
        Value::Error(error) => Err(error.clone()),
    }
}

fn unique_call(args: &[Expr], env: &Environment<'_>) -> Result<CalcValue, FormulaError> {
    arity("UNIQUE", args, 1, 3)?;
    let matrix = result_matrix(eval(&args[0], env)?)?;
    let by_col = optional_scalar_argument(args.get(1), env)?.unwrap_or(Value::Bool(false));
    let exactly_once = optional_scalar_argument(args.get(2), env)?.unwrap_or(Value::Bool(false));
    let by_col = match by_col {
        Value::Bool(value) => value,
        _ => return Err(FormulaError::Value),
    };
    let exactly_once = match exactly_once {
        Value::Bool(value) => value,
        _ => return Err(FormulaError::Value),
    };
    for row in &matrix {
        for value in row {
            if let Value::Error(error) = value {
                return Err(error.clone());
            }
        }
    }

    let record_count = if by_col {
        matrix.first().map_or(0, Vec::len)
    } else {
        matrix.len()
    };
    let mut record_keys: Vec<Vec<UniqueCellKey>> = Vec::with_capacity(record_count);
    let mut counts: HashMap<Vec<UniqueCellKey>, usize> = HashMap::new();
    for record_index in 0..record_count {
        let record = if by_col {
            matrix
                .iter()
                .map(|row| &row[record_index])
                .collect::<Vec<_>>()
        } else {
            matrix[record_index].iter().collect::<Vec<_>>()
        };
        let key = record
            .into_iter()
            .map(unique_cell_key)
            .collect::<Result<Vec<_>, _>>()?;
        *counts.entry(key.clone()).or_default() += 1;
        record_keys.push(key);
    }
    let mut seen: HashSet<Vec<UniqueCellKey>> = HashSet::new();
    let selected: Vec<usize> = record_keys
        .iter()
        .enumerate()
        .filter_map(|(index, key)| {
            if exactly_once {
                (counts.get(key) == Some(&1)).then_some(index)
            } else {
                seen.insert(key.clone()).then_some(index)
            }
        })
        .collect();
    if selected.is_empty() {
        return Err(FormulaError::Calc);
    }
    let result: Vec<Vec<Value>> = if by_col {
        matrix
            .iter()
            .map(|row| selected.iter().map(|index| row[*index].clone()).collect())
            .collect()
    } else {
        selected
            .into_iter()
            .map(|index| matrix[index].clone())
            .collect()
    };
    validate_finite_array_numbers(&result)?;
    ArrayValue::new(result).map(CalcValue::Array)
}

fn apply_binary_values(
    op: &str,
    left: CalcValue,
    right: CalcValue,
    worksheet: bool,
) -> Result<CalcValue, FormulaError> {
    let left = dereference(left);
    let right = dereference(right);
    let left_shape = calc_value_shape(&left);
    let right_shape = calc_value_shape(&right);
    if left_shape.is_none() && right_shape.is_none() {
        let (CalcValue::Scalar(left), CalcValue::Scalar(right)) = (left, right) else {
            unreachable!();
        };
        return eval_binary(op, left, right, worksheet).map(scalar);
    }
    if left_shape.is_some() && right_shape.is_some() && left_shape != right_shape {
        return Err(FormulaError::Value);
    }

    let (rows, columns) = left_shape.or(right_shape).unwrap();
    let left_scalar = matches!(&left, CalcValue::Scalar(_));
    let right_scalar = matches!(&right, CalcValue::Scalar(_));
    let left_matrix = calc_value_matrix(left);
    let right_matrix = calc_value_matrix(right);
    let left_broadcast = left_scalar.then(|| left_matrix[0][0].clone());
    let right_broadcast = right_scalar.then(|| right_matrix[0][0].clone());

    let mut result = Vec::with_capacity(rows);
    for row in 0..rows {
        let mut output_row = Vec::with_capacity(columns);
        for column in 0..columns {
            let left_value = left_broadcast
                .as_ref()
                .cloned()
                .unwrap_or_else(|| left_matrix[row][column].clone());
            let right_value = right_broadcast
                .as_ref()
                .cloned()
                .unwrap_or_else(|| right_matrix[row][column].clone());
            // A worksheet error is an element; a refusal of the formula itself
            // (unsupported operator, parse) is raised, as it is for a scalar.
            output_row.push(match eval_binary(op, left_value, right_value, worksheet) {
                Ok(value) => value,
                Err(refusal @ (FormulaError::Unsupported(_) | FormulaError::Parse(_))) => {
                    return Err(refusal);
                }
                Err(error) => Value::Error(error),
            });
        }
        result.push(output_row);
    }
    ArrayValue::new(result).map(CalcValue::Array)
}

fn filter_call(args: &[Expr], env: &Environment<'_>) -> Result<CalcValue, FormulaError> {
    arity("FILTER", args, 2, 3)?;
    let source = eval(&args[0], env)?;
    if let CalcValue::Scalar(Value::Error(error)) = &source {
        return Err(error.clone());
    }
    let include = eval(&args[1], env)?;
    if let CalcValue::Scalar(Value::Error(error)) = &include {
        return Err(error.clone());
    }

    let source = calc_value_matrix(source);
    let include = calc_value_matrix(include);
    let row_count = source.len();
    let column_count = source.first().map_or(0, Vec::len);
    let include_height = include.len();
    let include_width = include.first().map_or(0, Vec::len);

    let (filter_rows, mask): (bool, Vec<&Value>) =
        if include_height == row_count && include_width == 1 {
            (true, include.iter().map(|row| &row[0]).collect())
        } else if include_height == 1 && include_width == column_count {
            (false, include[0].iter().collect())
        } else {
            return Err(FormulaError::Value);
        };

    let mut selected = Vec::with_capacity(mask.len());
    for (index, value) in mask.into_iter().enumerate() {
        if truthy(value)? {
            selected.push(index);
        }
    }
    if selected.is_empty() {
        if args.len() == 2 {
            return Err(FormulaError::Calc);
        }
        if matches!(&args[2], Expr::Missing) {
            return Ok(scalar(Value::Blank));
        }
        return eval(&args[2], env);
    }

    let filtered = if filter_rows {
        selected
            .into_iter()
            .map(|index| source[index].clone())
            .collect()
    } else {
        source
            .iter()
            .map(|row| selected.iter().map(|index| row[*index].clone()).collect())
            .collect()
    };
    ArrayValue::new(filtered).map(CalcValue::Array)
}

fn eval_scalar(expr: &Expr, env: &Environment<'_>) -> Result<Value, FormulaError> {
    match eval(expr, env)? {
        CalcValue::Scalar(v) | CalcValue::Referenced(v) => Ok(v),
        CalcValue::Range(_) | CalcValue::Array(_) => Err(FormulaError::Value),
    }
}

fn sequence_call(args: &[Expr], env: &Environment<'_>) -> Result<ArrayValue, FormulaError> {
    arity("SEQUENCE", args, 1, 4)?;
    if matches!(args.first(), Some(Expr::Missing))
        && !args[1..]
            .iter()
            .any(|argument| !matches!(argument, Expr::Missing))
    {
        return Err(FormulaError::Value);
    }

    let mut evaluated = Vec::with_capacity(args.len());
    for argument in args {
        if matches!(argument, Expr::Missing) {
            evaluated.push(None);
            continue;
        }
        let value = eval(argument, env)?;
        if let CalcValue::Scalar(Value::Error(error)) = &value {
            return Err(error.clone());
        }
        evaluated.push(Some(value));
    }
    if evaluated
        .iter()
        .flatten()
        .any(|value| matches!(value, CalcValue::Range(_) | CalcValue::Array(_)))
    {
        return Err(FormulaError::Value);
    }

    let mut numbers = Vec::with_capacity(args.len());
    for value in evaluated {
        let number = match value {
            None => None,
            Some(CalcValue::Scalar(value) | CalcValue::Referenced(value)) => {
                Some(to_number(&value)?)
            }
            Some(CalcValue::Range(_) | CalcValue::Array(_)) => unreachable!(),
        };
        if number.is_some_and(|number| !number.is_finite()) {
            return Err(FormulaError::Num);
        }
        numbers.push(number);
    }

    let rows_number = numbers.first().copied().flatten().unwrap_or(1.0);
    let columns_number = numbers.get(1).copied().flatten().unwrap_or(1.0);
    let start = numbers.get(2).copied().flatten().unwrap_or(1.0);
    let step = numbers.get(3).copied().flatten().unwrap_or(1.0);
    let rows_truncated = rows_number.trunc();
    let columns_truncated = columns_number.trunc();
    if rows_truncated <= 0.0 || columns_truncated <= 0.0 {
        return Err(FormulaError::Num);
    }
    if rows_truncated > MAX_ARRAY_CELLS as f64 || columns_truncated > MAX_ARRAY_CELLS as f64 {
        return Err(FormulaError::Num);
    }
    let rows = rows_truncated as usize;
    let columns = columns_truncated as usize;
    let count = rows.checked_mul(columns).ok_or(FormulaError::Num)?;
    if count > MAX_ARRAY_CELLS {
        return Err(FormulaError::Num);
    }

    let mut result = Vec::with_capacity(rows);
    for row_index in 0..rows {
        let mut row = Vec::with_capacity(columns);
        for column_index in 0..columns {
            let index = row_index * columns + column_index;
            let value = start + index as f64 * step;
            if !value.is_finite() {
                return Err(FormulaError::Num);
            }
            row.push(Value::Number(value));
        }
        result.push(row);
    }
    ArrayValue::new(result)
}

/// A scalar numeric argument: errors propagate, ranges and arrays are #VALUE!.
fn random_number_argument(arg: &Expr, env: &Environment<'_>) -> Result<f64, FormulaError> {
    let value = match eval(arg, env)? {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => value,
        CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
    };
    let number = to_number(&value)?;
    if number.is_finite() {
        Ok(number)
    } else {
        Err(FormulaError::Num)
    }
}

/// RAND() and RANDBETWEEN(bottom, top). RANDBETWEEN rounds bottom up and top
/// down to integers; an empty integer range is #NUM!.
fn random_call(
    name: &str,
    expr: &Expr,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    if name == "RAND" {
        arity(name, args, 0, 0)?;
        return Ok(Value::Number(env.uniform(expr, 0)));
    }
    arity(name, args, 2, 2)?;
    if args.iter().any(|arg| matches!(arg, Expr::Missing)) {
        return Err(FormulaError::Value);
    }
    let bottom = random_number_argument(&args[0], env)?.ceil();
    let top = random_number_argument(&args[1], env)?.floor();
    if bottom > top {
        return Err(FormulaError::Num);
    }
    let span = top - bottom + 1.0;
    let value = (bottom + (env.uniform(expr, 0) * span).floor()).min(top);
    Ok(Value::Number(value))
}

/// RANDARRAY([rows], [columns], [min], [max], [whole_number]) with the
/// SEQUENCE shape rules: dimensions truncate, must be positive and stay within
/// the array cell cap. min > max is #VALUE!, and so is a fractional bound with
/// whole_number TRUE. Values fill row-major, one draw per cell.
fn randarray_call(
    expr: &Expr,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<ArrayValue, FormulaError> {
    arity("RANDARRAY", args, 0, 5)?;
    let mut numbers = [None; 4];
    for (slot, arg) in numbers.iter_mut().zip(args) {
        if !matches!(arg, Expr::Missing) {
            *slot = Some(random_number_argument(arg, env)?);
        }
    }
    let whole = match args.get(4) {
        None | Some(Expr::Missing) => false,
        Some(arg) => match eval(arg, env)? {
            CalcValue::Scalar(value) | CalcValue::Referenced(value) => truthy(&value)?,
            CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
        },
    };
    let rows_number = numbers[0].unwrap_or(1.0).trunc();
    let columns_number = numbers[1].unwrap_or(1.0).trunc();
    let min = numbers[2].unwrap_or(0.0);
    let max = numbers[3].unwrap_or(1.0);
    if rows_number <= 0.0 || columns_number <= 0.0 {
        return Err(FormulaError::Num);
    }
    if rows_number > MAX_ARRAY_CELLS as f64 || columns_number > MAX_ARRAY_CELLS as f64 {
        return Err(FormulaError::Num);
    }
    let rows = rows_number as usize;
    let columns = columns_number as usize;
    if rows
        .checked_mul(columns)
        .is_none_or(|count| count > MAX_ARRAY_CELLS)
    {
        return Err(FormulaError::Num);
    }
    if min > max || (whole && (min.fract() != 0.0 || max.fract() != 0.0)) {
        return Err(FormulaError::Value);
    }
    let mut result = Vec::with_capacity(rows);
    for row in 0..rows {
        let mut values = Vec::with_capacity(columns);
        for column in 0..columns {
            let u = env.uniform(expr, (row * columns + column) as u64);
            let value = if whole {
                (min + (u * (max - min + 1.0)).floor()).min(max)
            } else {
                min + u * (max - min)
            };
            if !value.is_finite() {
                return Err(FormulaError::Num);
            }
            values.push(Value::Number(value));
        }
        result.push(values);
    }
    ArrayValue::new(result)
}

const MONTH_NAMES: &[(&str, i32)] = &[
    ("january", 1),
    ("jan", 1),
    ("february", 2),
    ("feb", 2),
    ("march", 3),
    ("mar", 3),
    ("april", 4),
    ("apr", 4),
    ("may", 5),
    ("june", 6),
    ("jun", 6),
    ("july", 7),
    ("jul", 7),
    ("august", 8),
    ("aug", 8),
    ("september", 9),
    ("sep", 9),
    ("sept", 9),
    ("october", 10),
    ("oct", 10),
    ("november", 11),
    ("nov", 11),
    ("december", 12),
    ("dec", 12),
];

fn month_number(word: &str) -> Option<i32> {
    MONTH_NAMES
        .iter()
        .find(|(name, _)| *name == word)
        .map(|(_, month)| *month)
}

fn ascii_digits(text: &str, low: usize, high: usize) -> bool {
    (low..=high).contains(&text.len()) && text.bytes().all(|b| b.is_ascii_digit())
}

/// Milliseconds of day for `H[:MM[:SS[.fff]]]` (+ AM/PM), or `None`.
fn text_time(token: &str, meridiem: Option<&str>) -> Option<i64> {
    let mut parts: Vec<&str> = token.split(':').collect();
    if parts.len() > 3 || (meridiem.is_none() && parts.len() < 2) {
        return None;
    }
    let mut fraction = 0i64;
    let last = parts.len() - 1;
    if let Some((whole, digits)) = parts[last].split_once('.') {
        if parts.len() != 3 || !ascii_digits(digits, 1, 3) {
            return None;
        }
        let padded: String = digits.chars().chain("00".chars()).take(3).collect();
        fraction = padded.parse().ok()?;
        parts[last] = whole;
    }
    if !ascii_digits(parts[0], 1, 2) || !parts[1..].iter().all(|part| ascii_digits(part, 2, 2)) {
        return None;
    }
    let mut hour: i64 = parts[0].parse().ok()?;
    let minute: i64 = parts.get(1).map_or(Some(0), |part| part.parse().ok())?;
    let second: i64 = parts.get(2).map_or(Some(0), |part| part.parse().ok())?;
    match meridiem {
        None if hour > 23 => return None,
        None => {}
        Some(_) if !(1..=12).contains(&hour) => return None,
        Some(half) => hour = hour % 12 + if half == "pm" { 12 } else { 0 },
    }
    if minute > 59 || second > 59 {
        return None;
    }
    Some(((hour * 60 + minute) * 60 + second) * 1000 + fraction)
}

/// Split trimmed text into its date part and optional time of day (ms).
/// `None` means the text is not an accepted date/time form.
fn split_date_time(text: &str) -> Option<(&str, Option<i64>)> {
    let mut rest = text;
    let mut meridiem = None;
    if rest.len() >= 2 && rest.is_char_boundary(rest.len() - 2) {
        let tail = rest[rest.len() - 2..].to_ascii_lowercase();
        if tail == "am" || tail == "pm" {
            meridiem = Some(if tail == "am" { "am" } else { "pm" });
            rest = &rest[..rest.len() - 2];
            rest = rest.strip_suffix(' ').unwrap_or(rest);
        }
    }
    let start = rest
        .char_indices()
        .rev()
        .take_while(|(_, c)| c.is_ascii_digit() || *c == ':' || *c == '.')
        .last()
        .map_or(rest.len(), |(index, _)| index);
    let token = &rest[start..];
    if meridiem.is_none() && !token.contains(':') {
        return Some((text, None));
    }
    if token.is_empty() {
        return None;
    }
    let milliseconds = text_time(token, meridiem)?;
    let mut date = &rest[..start];
    if !date.is_empty() {
        date = date
            .strip_suffix(' ')
            .or_else(|| date.strip_suffix('T'))
            .or_else(|| date.strip_suffix('t'))?;
        if date.is_empty() {
            return None;
        }
    }
    Some((date, Some(milliseconds)))
}

/// The 1900-system serial of an accepted date form, or `None`.
fn text_date_serial(text: &str) -> Option<i64> {
    let lowered = text.to_ascii_lowercase();
    let mut ymd = None;
    for separator in ['-', '/'] {
        let parts: Vec<&str> = lowered.split(separator).collect();
        if parts.len() == 3 && parts.iter().all(|part| ascii_digits(part, 1, 4)) {
            let (first, second, third) = (parts[0], parts[1], parts[2]);
            if first.len() == 4 && ascii_digits(second, 1, 2) && ascii_digits(third, 1, 2) {
                ymd = Some((
                    first.parse().ok()?,
                    second.parse().ok()?,
                    third.parse().ok()?,
                ));
            } else if separator == '/'
                && third.len() == 4
                && ascii_digits(first, 1, 2)
                && ascii_digits(second, 1, 2)
            {
                // en-US month/day/year, accepted only when no day/month
                // reading exists: the day is above 12 or equals the month.
                let (month, day): (i32, i32) = (first.parse().ok()?, second.parse().ok()?);
                if !(day > 12 || day == month) {
                    return None;
                }
                ymd = Some((third.parse().ok()?, month, day));
            } else {
                return None;
            }
            break;
        }
    }
    let (year, month, day): (i32, i32, i32) = match ymd {
        Some(ymd) => ymd,
        None => {
            let words: Vec<&str> = if lowered.matches('-').count() == 2 {
                lowered.split('-').collect()
            } else {
                lowered.split(' ').collect()
            };
            if words.len() != 3 {
                return None;
            }
            if ascii_digits(words[0], 1, 2)
                && month_number(words[1]).is_some()
                && ascii_digits(words[2], 4, 4)
            {
                (
                    words[2].parse().ok()?,
                    month_number(words[1])?,
                    words[0].parse().ok()?,
                )
            } else {
                let day_word = words[1].strip_suffix(',').unwrap_or(words[1]);
                if !lowered.contains('-')
                    && month_number(words[0]).is_some()
                    && ascii_digits(day_word, 1, 2)
                    && ascii_digits(words[2], 4, 4)
                {
                    (
                        words[2].parse().ok()?,
                        month_number(words[0])?,
                        day_word.parse().ok()?,
                    )
                } else {
                    return None;
                }
            }
        }
    };
    if !(1900..=9999).contains(&year) {
        return None;
    }
    excel_ymd_to_serial(year, month, day).ok()
}

/// DATEVALUE and TIMEVALUE over the documented unambiguous text forms.
fn date_time_text(name: &str, value: &Value) -> Result<Value, FormulaError> {
    let text = match value {
        Value::Error(error) => return Err(error.clone()),
        Value::Text(text) => text.trim_matches(|c| c == ' ' || c == '\t'),
        _ => return Err(FormulaError::Value),
    };
    if text.is_empty() || text.chars().count() > 255 {
        return Err(FormulaError::Value);
    }
    let (date, milliseconds) = split_date_time(text).ok_or(FormulaError::Value)?;
    let serial = if date.is_empty() {
        None
    } else {
        Some(text_date_serial(date).ok_or(FormulaError::Value)?)
    };
    if name == "DATEVALUE" {
        return serial
            .map(|serial| Value::Number(serial as f64))
            .ok_or(FormulaError::Value);
    }
    Ok(Value::Number(
        milliseconds.unwrap_or(0) as f64 / 86_400_000.0,
    ))
}

fn datedif_serial(value: &Value) -> Result<i64, FormulaError> {
    if let Value::Error(error) = value {
        return Err(error.clone());
    }
    if let Value::Text(text) = value {
        let text = text.trim_matches(|c| c == ' ' || c == '\t');
        if let Some((date, _)) = split_date_time(text).filter(|(date, _)| !date.is_empty())
            && let Some(serial) = text_date_serial(date)
        {
            return Ok(serial);
        }
    }
    let number = to_number(value)?;
    if !number.is_finite() {
        return Err(FormulaError::Num);
    }
    let day = number.floor();
    if day < 0.0 || day > MAX_EXCEL_DATE_SERIAL as f64 {
        return Err(FormulaError::Num);
    }
    Ok(day as i64)
}

fn date_serial(year: i32, month: i32, day: i32) -> Result<i64, FormulaError> {
    match date_value(year, month, day)? {
        Value::Number(serial) => Ok(serial as i64),
        _ => Err(FormulaError::Num),
    }
}

/// DATEDIF(start, end, unit). The MD and YD anchors are a Workbook Forge profile.
fn datedif_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("DATEDIF", args, 3, 3)?;
    let start = eval_scalar(&args[0], env)?;
    let end = eval_scalar(&args[1], env)?;
    let unit = eval_scalar(&args[2], env)?;
    let start = datedif_serial(&start)?;
    let end = datedif_serial(&end)?;
    let unit = match unit {
        Value::Error(error) => return Err(error),
        Value::Text(text) => text.to_ascii_uppercase(),
        _ => return Err(FormulaError::Num),
    };
    if !["Y", "M", "D", "MD", "YM", "YD"].contains(&unit.as_str()) {
        return Err(FormulaError::Num);
    }
    if start > end {
        return Err(FormulaError::Num);
    }
    if unit == "D" {
        return Ok(Value::Number((end - start) as f64));
    }
    let (y1, m1, d1) = serial_to_date(start)?;
    let (y2, m2, d2) = serial_to_date(end)?;
    let months = (y2 - y1) * 12 + (m2 - m1) - i32::from(d2 < d1);
    let result = match unit.as_str() {
        "M" => i64::from(months),
        "Y" => i64::from(months.div_euclid(12)),
        "YM" => i64::from(months.rem_euclid(12)),
        "MD" if d2 >= d1 => i64::from(d2 - d1),
        "MD" => {
            // Workbook Forge profile: count from the start day in the month
            // before the end month, letting DATE roll an invalid day forward.
            // The result can be negative. This is not an Excel observation.
            if y2 < 1900 || (y2, m2) == (1900, 1) {
                return Err(FormulaError::Num);
            }
            end - date_serial(y2, m2 - 1, d1)?
        }
        _ => {
            if y2 < 1900 {
                return Err(FormulaError::Num);
            }
            let mut anchor = date_serial(y2, m1, d1)?;
            if anchor > end {
                if y2 - 1 < 1900 {
                    return Err(FormulaError::Num);
                }
                anchor = date_serial(y2 - 1, m1, d1)?;
            }
            end - anchor
        }
    };
    Ok(Value::Number(result as f64))
}

fn read_cell(env: &Environment<'_>, sheet: &str, address: &str) -> Value {
    let actual_sheet = if sheet.is_empty() {
        env.sheet_name
    } else {
        sheet
    };
    let bare = address.replace('$', "");
    let key = format!("{actual_sheet}!{bare}");
    // Fast path: callers normally key cells exactly as `Sheet!A1` (or bare
    // `A1` for unqualified fixtures), so an exact hit avoids scanning every
    // cell. Range reads call this once per cell, so the scan below made a
    // K-cell range O(K * cells). The case-insensitive scan stays as the
    // fallback for differently-cased keys and for misses.
    if let Some(value) = env.cells.get(&key) {
        return value.clone();
    }
    if sheet.is_empty()
        && let Some(value) = env.cells.get(&bare)
    {
        return value.clone();
    }
    env.cells
        .iter()
        .find(|(k, _)| {
            k.eq_ignore_ascii_case(&key) || (sheet.is_empty() && k.eq_ignore_ascii_case(&bare))
        })
        .map(|(_, v)| v.clone())
        .unwrap_or(Value::Blank)
}

fn read_range(
    env: &Environment<'_>,
    sheet: &str,
    start: &str,
    end: &str,
) -> Result<Vec<Vec<Value>>, FormulaError> {
    let sheet_name = if sheet.is_empty() {
        env.sheet_name
    } else {
        sheet
    };
    let (c1, r1) = decode_ref(start)?;
    let (c2, r2) = decode_ref(end)?;
    let row_lo = r1.min(r2);
    let row_hi = r1.max(r2);
    let col_lo = c1.min(c2);
    let col_hi = c1.max(c2);
    let origin_start = encode_ref(col_lo, row_lo);
    let origin_end = encode_ref(col_hi, row_hi);
    if let Some(caches) = env.lookup_caches
        && let Some(cached) = caches.get_range(sheet_name, &origin_start, &origin_end)
    {
        return Ok(cached);
    }
    let rows = row_lo..=row_hi;
    let cols = col_lo..=col_hi;
    let count = (rows.end() - rows.start() + 1).saturating_mul(cols.end() - cols.start() + 1);
    if count > 1_000_000 {
        return Err(FormulaError::Num);
    }
    let materialised: Vec<Vec<Value>> = rows
        .map(|r| {
            cols.clone()
                .map(|c| read_cell(env, sheet, &encode_ref(c, r)))
                .collect()
        })
        .collect();
    if let Some(caches) = env.lookup_caches {
        caches.put_range(sheet_name, &origin_start, &origin_end, materialised.clone());
    }
    Ok(materialised)
}

fn decode_ref(address: &str) -> Result<(usize, usize), FormulaError> {
    let clean = address.replace('$', "");
    let split = clean
        .find(|c: char| c.is_ascii_digit())
        .ok_or(FormulaError::Ref)?;
    let (col, row) = clean.split_at(split);
    let mut col_num = 0usize;
    for ch in col.chars() {
        col_num = col_num
            .checked_mul(26)
            .and_then(|n| n.checked_add(ch.to_ascii_uppercase() as usize - 'A' as usize + 1))
            .ok_or(FormulaError::Ref)?;
    }
    let row_num = row.parse::<usize>().map_err(|_| FormulaError::Ref)?;
    if col_num == 0 || row_num == 0 {
        return Err(FormulaError::Ref);
    }
    Ok((col_num, row_num))
}
fn encode_ref(mut col: usize, row: usize) -> String {
    let mut letters = String::new();
    while col > 0 {
        let rem = (col - 1) % 26;
        letters.insert(0, (b'A' + rem as u8) as char);
        col = (col - 1) / 26;
    }
    format!("{letters}{row}")
}

fn eval_binary(op: &str, a: Value, b: Value, worksheet: bool) -> Result<Value, FormulaError> {
    if matches!(op, "=" | "<>" | "<" | "<=" | ">" | ">=") {
        if let Value::Error(error) = &a {
            return Err(error.clone());
        }
        return Ok(Value::Bool(if worksheet {
            worksheet_comparison(&a, &b, op)?
        } else {
            compare_operator(&a, &b, op)?
        }));
    }
    if let Value::Error(e) = a {
        return Err(e);
    }
    if let Value::Error(e) = b {
        return Err(e);
    }
    match op {
        "&" => join_values_bounded(&[&a, &b], &[""], false, MAX_TEXT_LENGTH_UNITS).map(Value::Text),
        // Every arithmetic operator returns #NUM! when its binary64 result is
        // not finite, so an overflow never reaches a result as a null number.
        "+" => finite_arithmetic(to_number(&a)? + to_number(&b)?),
        "-" => finite_arithmetic(to_number(&a)? - to_number(&b)?),
        "*" => finite_arithmetic(to_number(&a)? * to_number(&b)?),
        "/" => {
            // Both operands are converted before the divisor is checked, so
            // ="a"/0 is #VALUE!, not #DIV/0!.
            let n = to_number(&a)?;
            let d = to_number(&b)?;
            if d == 0.0 {
                Err(FormulaError::Div0)
            } else {
                finite_arithmetic(n / d)
            }
        }
        "^" => {
            let result = to_number(&a)?.powf(to_number(&b)?);
            if result.is_finite() {
                Ok(Value::Number(result))
            } else {
                Err(FormulaError::Num)
            }
        }
        _ => Err(FormulaError::Unsupported(format!("operator {op}"))),
    }
}

fn worksheet_comparison(a: &Value, b: &Value, op: &str) -> Result<bool, FormulaError> {
    use std::cmp::Ordering;
    for value in [a, b] {
        if let Value::Error(error) = value {
            return Err(error.clone());
        }
        if let Value::Number(number) = value
            && !number.is_finite()
        {
            return Err(FormulaError::Num);
        }
    }
    fn empty(other: &Value) -> Value {
        match other {
            Value::Text(_) => Value::Text(String::new()),
            Value::Bool(_) => Value::Bool(false),
            _ => Value::Number(0.0),
        }
    }
    let left = if matches!(a, Value::Blank) {
        empty(b)
    } else {
        a.clone()
    };
    let right = if matches!(b, Value::Blank) {
        empty(&left)
    } else {
        b.clone()
    };
    fn rank(value: &Value) -> u8 {
        match value {
            Value::Number(_) => 0,
            Value::Text(_) => 1,
            Value::Bool(_) => 2,
            _ => unreachable!(),
        }
    }
    let order = match (&left, &right) {
        (Value::Number(a), Value::Number(b)) => a.partial_cmp(b).ok_or(FormulaError::Num)?,
        (Value::Bool(a), Value::Bool(b)) => a.cmp(b),
        (Value::Text(a), Value::Text(b)) => {
            if a.is_ascii() && b.is_ascii() {
                a.to_ascii_lowercase().cmp(&b.to_ascii_lowercase())
            } else {
                a.as_bytes().cmp(b.as_bytes())
            }
        }
        _ => rank(&left).cmp(&rank(&right)),
    };
    Ok(match op {
        "=" => order == Ordering::Equal,
        "<>" => order != Ordering::Equal,
        "<" => order == Ordering::Less,
        "<=" => order != Ordering::Greater,
        ">" => order == Ordering::Greater,
        ">=" => order != Ordering::Less,
        _ => unreachable!(),
    })
}

fn compare_operator(a: &Value, b: &Value, op: &str) -> Result<bool, FormulaError> {
    let left_number = finite_comparison_number(a)?;
    let right_number = finite_comparison_number(b)?;
    let order = match (a, b) {
        (Value::Text(left), Value::Text(right)) => {
            if left.is_ascii() && right.is_ascii() {
                left.to_ascii_lowercase().cmp(&right.to_ascii_lowercase())
            } else {
                left.cmp(right)
            }
        }
        (Value::Text(_), _) | (_, Value::Text(_)) => {
            return match op {
                "=" => Ok(false),
                "<>" => Ok(true),
                _ => Err(FormulaError::Value),
            };
        }
        _ => left_number
            .expect("non-text values have a finite numeric comparison value")
            .partial_cmp(
                &right_number.expect("non-text values have a finite numeric comparison value"),
            )
            .ok_or(FormulaError::Value)?,
    };

    Ok(match op {
        "=" => order == std::cmp::Ordering::Equal,
        "<>" => order != std::cmp::Ordering::Equal,
        "<" => order == std::cmp::Ordering::Less,
        "<=" => order != std::cmp::Ordering::Greater,
        ">" => order == std::cmp::Ordering::Greater,
        ">=" => order != std::cmp::Ordering::Less,
        _ => false,
    })
}

fn finite_comparison_number(value: &Value) -> Result<Option<f64>, FormulaError> {
    if matches!(value, Value::Text(_)) {
        return Ok(None);
    }
    let number = to_number(value)?;
    if !number.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(Some(number))
}

fn compare(a: &Value, b: &Value) -> Result<i8, FormulaError> {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => Ok(if x < y {
            -1
        } else if x > y {
            1
        } else {
            0
        }),
        (Value::Text(x), Value::Text(y)) => Ok(match x.to_lowercase().cmp(&y.to_lowercase()) {
            std::cmp::Ordering::Less => -1,
            std::cmp::Ordering::Equal => 0,
            std::cmp::Ordering::Greater => 1,
        }),
        (Value::Bool(x), Value::Bool(y)) => Ok(match x.cmp(y) {
            std::cmp::Ordering::Less => -1,
            std::cmp::Ordering::Equal => 0,
            std::cmp::Ordering::Greater => 1,
        }),
        _ => Err(FormulaError::Value),
    }
}
fn finite_arithmetic(result: f64) -> Result<Value, FormulaError> {
    if result.is_finite() {
        Ok(Value::Number(result))
    } else {
        Err(FormulaError::Num)
    }
}

fn to_number(v: &Value) -> Result<f64, FormulaError> {
    match v {
        Value::Number(n) => Ok(*n),
        Value::Bool(b) => Ok(if *b { 1.0 } else { 0.0 }),
        Value::Blank => Ok(0.0),
        Value::Text(s) if s.trim().is_empty() => Ok(0.0),
        // Rust's float parser accepts "inf", "infinity" and "nan". Those
        // spellings stay non-numeric text: a non-finite parse is rejected
        // (docs/behavior-profiles.md). Not checked against Excel.
        Value::Text(s) => s
            .trim()
            .parse::<f64>()
            .ok()
            .filter(|number| number.is_finite())
            .ok_or(FormulaError::Value),
        Value::Error(e) => Err(e.clone()),
    }
}

/// Character-count, position and occurrence arguments that expect a whole
/// number. A whole binary64 value is that integer; a fraction is `#VALUE!`.
/// Microsoft documents an integer for these slots and does not define a
/// fraction, so the engines refuse rather than guess (same profile as
/// `LARGE`/`SMALL` k). `REPT`, `REPLACE` and `INDEX` truncate where Microsoft
/// or an Excel observation already settles that rule.
fn to_whole_number(v: &Value) -> Result<i64, FormulaError> {
    let number = to_number(v)?;
    if !number.is_finite() || number.fract() != 0.0 {
        return Err(FormulaError::Value);
    }
    if number < i64::MIN as f64 || number > i64::MAX as f64 {
        return Err(FormulaError::Value);
    }
    Ok(number as i64)
}

const MAX_BINOMIAL_STEPS: u64 = 1024;
const MAX_EXACT_EXPRESSION_BITS: usize = 65_536;
const MAX_FINITE_BINARY64_INTEGER_BITS: usize = 1024;

#[derive(Clone, Debug)]
struct ExactNatural {
    // Little-endian base-2^32 limbs keep multiplication and division by the
    // small factors in the binomial recurrence simple and overflow-safe.
    limbs: Vec<u32>,
}

impl ExactNatural {
    fn one() -> Self {
        Self { limbs: vec![1] }
    }

    fn from_decimal(source: &str) -> Option<Self> {
        let mut value = Self { limbs: vec![0] };
        for digit in source.bytes() {
            if !digit.is_ascii_digit() {
                return None;
            }
            value.multiply_small(10);
            value.add_small(u64::from(digit - b'0'));
        }
        Some(value)
    }

    fn add_small(&mut self, value: u64) {
        let mut carry = u128::from(value);
        for limb in &mut self.limbs {
            if carry == 0 {
                return;
            }
            let sum = u128::from(*limb) + carry;
            *limb = sum as u32;
            carry = sum >> 32;
        }
        while carry != 0 {
            self.limbs.push(carry as u32);
            carry >>= 32;
        }
    }

    fn compare(&self, other: &Self) -> std::cmp::Ordering {
        self.limbs
            .len()
            .cmp(&other.limbs.len())
            .then_with(|| self.limbs.iter().rev().cmp(other.limbs.iter().rev()))
    }

    fn add_assign(&mut self, other: &Self) {
        let mut carry = 0_u64;
        let width = self.limbs.len().max(other.limbs.len());
        self.limbs.resize(width, 0);
        for (index, limb) in self.limbs.iter_mut().enumerate() {
            let sum = u64::from(*limb) + u64::from(*other.limbs.get(index).unwrap_or(&0)) + carry;
            *limb = sum as u32;
            carry = sum >> 32;
        }
        if carry != 0 {
            self.limbs.push(carry as u32);
        }
    }

    // The caller establishes self >= other.
    fn subtract_assign(&mut self, other: &Self) {
        let mut borrow = 0_u64;
        for index in 0..self.limbs.len() {
            let left = u64::from(self.limbs[index]);
            let right = u64::from(*other.limbs.get(index).unwrap_or(&0)) + borrow;
            if left >= right {
                self.limbs[index] = (left - right) as u32;
                borrow = 0;
            } else {
                self.limbs[index] = ((1_u64 << 32) + left - right) as u32;
                borrow = 1;
            }
        }
        debug_assert_eq!(borrow, 0);
        self.normalize();
    }

    fn multiply_assign(&mut self, other: &Self) {
        if self.is_zero() || other.is_zero() {
            self.limbs = vec![0];
            return;
        }
        let mut product = vec![0_u32; self.limbs.len() + other.limbs.len()];
        for (left_index, left) in self.limbs.iter().copied().enumerate() {
            let mut carry = 0_u64;
            for (right_index, right) in other.limbs.iter().copied().enumerate() {
                let index = left_index + right_index;
                let current =
                    u64::from(left) * u64::from(right) + u64::from(product[index]) + carry;
                product[index] = current as u32;
                carry = current >> 32;
            }
            product[left_index + other.limbs.len()] = carry as u32;
        }
        self.limbs = product;
        self.normalize();
    }

    fn power(&self, mut exponent: u64) -> Option<Self> {
        let mut result = Self::one();
        let mut factor = self.clone();
        while exponent != 0 {
            if exponent & 1 != 0 {
                result.multiply_assign(&factor);
                if result.bit_length() > MAX_EXACT_EXPRESSION_BITS {
                    return None;
                }
            }
            exponent >>= 1;
            if exponent != 0 {
                factor.multiply_assign(&factor.clone());
                if factor.bit_length() > MAX_EXACT_EXPRESSION_BITS {
                    return None;
                }
            }
        }
        Some(result)
    }

    fn is_zero(&self) -> bool {
        self.limbs.iter().all(|limb| *limb == 0)
    }

    fn to_u64(&self) -> Option<u64> {
        match self.limbs.as_slice() {
            [low] => Some(u64::from(*low)),
            [low, high] => Some(u64::from(*low) | (u64::from(*high) << 32)),
            _ => None,
        }
    }

    fn is_one(&self) -> bool {
        self.limbs.as_slice() == [1]
    }

    fn is_odd(&self) -> bool {
        self.limbs.first().is_some_and(|limb| limb & 1 != 0)
    }

    fn shift_left(&self, bits: usize) -> Self {
        if self.is_zero() || bits == 0 {
            return self.clone();
        }
        let limb_shift = bits / 32;
        let bit_shift = bits % 32;
        let mut limbs = vec![0; limb_shift];
        let mut carry = 0_u64;
        for limb in &self.limbs {
            let shifted = (u64::from(*limb) << bit_shift) | carry;
            limbs.push(shifted as u32);
            carry = shifted >> 32;
        }
        if carry != 0 {
            limbs.push(carry as u32);
        }
        Self { limbs }
    }

    fn shift_right_one(&mut self) {
        let mut carry = 0_u32;
        for limb in self.limbs.iter_mut().rev() {
            let next = *limb & 1;
            *limb = (*limb >> 1) | (carry << 31);
            carry = next;
        }
        self.normalize();
    }

    fn set_bit(&mut self, index: usize) {
        self.limbs.resize(self.limbs.len().max(index / 32 + 1), 0);
        self.limbs[index / 32] |= 1 << (index % 32);
    }

    fn divide_remainder(&self, divisor: &Self) -> Option<(Self, Self)> {
        if divisor.is_zero() {
            return None;
        }
        if self.compare(divisor) == std::cmp::Ordering::Less {
            return Some((Self { limbs: vec![0] }, self.clone()));
        }
        let shift = self.bit_length() - divisor.bit_length();
        let mut shifted_divisor = divisor.shift_left(shift);
        let mut remainder = self.clone();
        let mut quotient = Self { limbs: vec![0] };
        for bit in (0..=shift).rev() {
            if remainder.compare(&shifted_divisor) != std::cmp::Ordering::Less {
                remainder.subtract_assign(&shifted_divisor);
                quotient.set_bit(bit);
            }
            shifted_divisor.shift_right_one();
        }
        Some((quotient, remainder))
    }

    fn normalize(&mut self) {
        while self.limbs.len() > 1 && self.limbs.last() == Some(&0) {
            self.limbs.pop();
        }
    }

    fn multiply_small(&mut self, factor: u64) {
        let mut carry = 0_u128;
        for limb in &mut self.limbs {
            let product = u128::from(*limb) * u128::from(factor) + carry;
            *limb = product as u32;
            carry = product >> 32;
        }
        while carry != 0 {
            self.limbs.push(carry as u32);
            carry >>= 32;
        }
    }

    fn divide_small(&mut self, divisor: u64) -> bool {
        let mut remainder = 0_u64;
        for limb in self.limbs.iter_mut().rev() {
            let current = (u128::from(remainder) << 32) | u128::from(*limb);
            *limb = (current / u128::from(divisor)) as u32;
            remainder = (current % u128::from(divisor)) as u64;
        }
        while self.limbs.len() > 1 && self.limbs.last() == Some(&0) {
            self.limbs.pop();
        }
        remainder == 0
    }

    fn bit_length(&self) -> usize {
        let Some(last) = self.limbs.last() else {
            return 0;
        };
        (self.limbs.len() - 1) * 32 + (32 - last.leading_zeros() as usize)
    }

    fn bit(&self, index: usize) -> bool {
        self.limbs
            .get(index / 32)
            .is_some_and(|limb| (limb & (1 << (index % 32))) != 0)
    }

    fn any_bits_below(&self, limit: usize) -> bool {
        let full_limbs = limit / 32;
        if self.limbs.iter().take(full_limbs).any(|limb| *limb != 0) {
            return true;
        }
        let remaining_bits = limit % 32;
        remaining_bits != 0
            && self
                .limbs
                .get(full_limbs)
                .is_some_and(|limb| (limb & ((1_u32 << remaining_bits) - 1)) != 0)
    }

    fn rounded_f64(&self) -> Option<f64> {
        let bit_length = self.bit_length();
        if bit_length == 0 {
            return Some(0.0);
        }

        let shift = bit_length.saturating_sub(53);
        let mut significand = 0_u64;
        for bit_index in (shift..bit_length).rev() {
            significand = (significand << 1) | u64::from(self.bit(bit_index));
        }

        if shift != 0 {
            let guard = self.bit(shift - 1);
            let sticky = self.any_bits_below(shift - 1);
            if guard && (sticky || significand & 1 != 0) {
                significand += 1;
            }
        }

        let mut exponent = bit_length as i32 - 1;
        if significand == (1_u64 << 53) {
            significand >>= 1;
            exponent += 1;
        }
        if exponent > 1023 {
            return None;
        }
        if exponent < 52 {
            return Some(significand as f64);
        }

        let exponent_bits = (exponent + 1023) as u64;
        let fraction_bits = significand - (1_u64 << 52);
        Some(f64::from_bits((exponent_bits << 52) | fraction_bits))
    }
}

fn rounded_ratio_f64(numerator: &ExactNatural, denominator: &ExactNatural) -> Option<f64> {
    if denominator.is_zero() {
        return None;
    }
    if numerator.is_zero() {
        return Some(0.0);
    }

    let mut exponent = numerator.bit_length() as i64 - denominator.bit_length() as i64;
    let below_candidate = if exponent >= 0 {
        numerator.compare(&denominator.shift_left(exponent as usize)) == std::cmp::Ordering::Less
    } else {
        numerator
            .shift_left((-exponent) as usize)
            .compare(denominator)
            == std::cmp::Ordering::Less
    };
    if below_candidate {
        exponent -= 1;
    }
    if exponent > 1023 {
        return None;
    }
    if exponent < -1075 {
        return Some(0.0);
    }

    let normal = exponent >= -1022;
    let (scaled_numerator, scaled_denominator) = if normal {
        let shift = 52 - exponent;
        if shift >= 0 {
            (numerator.shift_left(shift as usize), denominator.clone())
        } else {
            (numerator.clone(), denominator.shift_left((-shift) as usize))
        }
    } else {
        (numerator.shift_left(1074), denominator.clone())
    };
    let (quotient, remainder) = scaled_numerator.divide_remainder(&scaled_denominator)?;
    let mut significand = quotient.to_u64()?;
    let mut complement = scaled_denominator.clone();
    complement.subtract_assign(&remainder);
    let halfway = remainder.compare(&complement);
    if halfway == std::cmp::Ordering::Greater
        || (halfway == std::cmp::Ordering::Equal && significand & 1 != 0)
    {
        significand += 1;
    }

    if normal {
        if significand == 1_u64 << 53 {
            significand >>= 1;
            exponent += 1;
        }
        if exponent > 1023 {
            return None;
        }
        let fraction = significand.checked_sub(1_u64 << 52)?;
        let exponent_bits = (exponent + 1023) as u64;
        Some(f64::from_bits((exponent_bits << 52) | fraction))
    } else {
        Some(f64::from_bits(significand))
    }
}

#[derive(Clone, Debug)]
struct ExactSignedInteger {
    negative: bool,
    magnitude: ExactNatural,
}

impl ExactSignedInteger {
    fn from_decimal(source: &str) -> Option<Self> {
        Some(Self {
            negative: false,
            magnitude: ExactNatural::from_decimal(source)?,
        })
    }

    fn zero() -> Self {
        Self {
            negative: false,
            magnitude: ExactNatural { limbs: vec![0] },
        }
    }

    fn negated(&self) -> Self {
        let mut value = self.clone();
        if !value.magnitude.is_zero() {
            value.negative = !value.negative;
        }
        value
    }

    fn add(&self, other: &Self) -> Self {
        if self.negative == other.negative {
            let mut magnitude = self.magnitude.clone();
            magnitude.add_assign(&other.magnitude);
            return Self {
                negative: self.negative,
                magnitude,
            };
        }
        match self.magnitude.compare(&other.magnitude) {
            std::cmp::Ordering::Greater => {
                let mut magnitude = self.magnitude.clone();
                magnitude.subtract_assign(&other.magnitude);
                Self {
                    negative: self.negative,
                    magnitude,
                }
            }
            std::cmp::Ordering::Less => {
                let mut magnitude = other.magnitude.clone();
                magnitude.subtract_assign(&self.magnitude);
                Self {
                    negative: other.negative,
                    magnitude,
                }
            }
            std::cmp::Ordering::Equal => Self::zero(),
        }
    }

    fn multiply(&self, other: &Self) -> Self {
        let mut magnitude = self.magnitude.clone();
        magnitude.multiply_assign(&other.magnitude);
        Self {
            negative: self.negative != other.negative && !magnitude.is_zero(),
            magnitude,
        }
    }

    fn power_with_exponent(&self, exponent: &Self) -> Option<Self> {
        if self.magnitude.is_one() {
            return Some(Self {
                negative: self.negative && exponent.magnitude.is_odd(),
                magnitude: ExactNatural::one(),
            });
        }
        if exponent.negative {
            return None;
        }
        if let Some(exponent) = exponent.magnitude.to_u64() {
            return self.magnitude.power(exponent).map(|magnitude| Self {
                negative: self.negative && exponent % 2 == 1 && !magnitude.is_zero(),
                magnitude,
            });
        }
        if self.magnitude.is_zero() {
            return Some(Self::zero());
        }
        None
    }

    fn divide_to_f64(&self, denominator: &Self) -> Option<f64> {
        let mut quotient = rounded_ratio_f64(&self.magnitude, &denominator.magnitude)?;
        if self.negative != denominator.negative {
            quotient = -quotient;
        }
        Some(quotient)
    }

    fn rounded_f64(&self) -> Option<f64> {
        let magnitude = self.magnitude.rounded_f64()?;
        Some(if self.negative { -magnitude } else { magnitude })
    }

    fn within_exact_input_boundary(&self) -> bool {
        self.magnitude
            .to_u64()
            .is_some_and(|value| value <= MAX_EXACT_INTEGER as u64)
    }

    fn to_f64(&self) -> f64 {
        let magnitude = self.magnitude.to_u64().unwrap_or(0) as f64;
        if self.negative { -magnitude } else { magnitude }
    }
}

#[derive(Clone, Debug)]
enum ExactIntegerExpression {
    Exact(ExactSignedInteger),
    Number(f64),
    Error(FormulaError),
    NotExact,
}

fn exact_integer_expression(expression: &Expr) -> ExactIntegerExpression {
    match expression {
        Expr::Number(number, source) => {
            if source.chars().all(|ch| ch.is_ascii_digit()) {
                if source.len() > 19_729 {
                    ExactIntegerExpression::Error(FormulaError::Num)
                } else {
                    ExactSignedInteger::from_decimal(source)
                        .map(|value| {
                            if value.magnitude.bit_length() > MAX_EXACT_EXPRESSION_BITS {
                                ExactIntegerExpression::Error(FormulaError::Num)
                            } else {
                                ExactIntegerExpression::Exact(value)
                            }
                        })
                        .unwrap_or(ExactIntegerExpression::NotExact)
                }
            } else {
                ExactIntegerExpression::Number(*number)
            }
        }
        Expr::Unary('+', inner) => exact_integer_expression(inner),
        Expr::Unary('-', inner) => match exact_integer_expression(inner) {
            ExactIntegerExpression::Exact(value) => ExactIntegerExpression::Exact(value.negated()),
            ExactIntegerExpression::Number(value) => ExactIntegerExpression::Number(-value),
            result => result,
        },
        Expr::Binary(operator, left, right) => {
            let left = exact_integer_expression(left);
            let right = exact_integer_expression(right);
            match (operator.as_str(), left, right) {
                ("+", ExactIntegerExpression::Exact(a), ExactIntegerExpression::Exact(b)) => {
                    bounded_exact_integer(a.add(&b))
                }
                ("-", ExactIntegerExpression::Exact(a), ExactIntegerExpression::Exact(b)) => {
                    bounded_exact_integer(a.add(&b.negated()))
                }
                ("*", ExactIntegerExpression::Exact(a), ExactIntegerExpression::Exact(b)) => {
                    bounded_exact_integer(a.multiply(&b))
                }
                ("^", ExactIntegerExpression::Exact(a), ExactIntegerExpression::Exact(b)) => {
                    match a.power_with_exponent(&b) {
                        Some(value) => ExactIntegerExpression::Exact(value),
                        None => match (a.rounded_f64(), b.rounded_f64()) {
                            (Some(base), Some(exponent)) => {
                                let result = base.powf(exponent);
                                if result.is_finite() {
                                    ExactIntegerExpression::Number(result)
                                } else {
                                    ExactIntegerExpression::Error(FormulaError::Num)
                                }
                            }
                            _ => ExactIntegerExpression::Error(FormulaError::Num),
                        },
                    }
                }
                ("/", ExactIntegerExpression::Exact(a), ExactIntegerExpression::Exact(b)) => {
                    if b.magnitude.is_zero() {
                        ExactIntegerExpression::Error(FormulaError::Div0)
                    } else {
                        a.divide_to_f64(&b)
                            .map(ExactIntegerExpression::Number)
                            .unwrap_or(ExactIntegerExpression::Error(FormulaError::Num))
                    }
                }
                (op, a, b) if is_numeric_expression(&a) && is_numeric_expression(&b) => {
                    let Some(a) = numeric_expression_to_f64(a) else {
                        return ExactIntegerExpression::Error(FormulaError::Num);
                    };
                    let Some(b) = numeric_expression_to_f64(b) else {
                        return ExactIntegerExpression::Error(FormulaError::Num);
                    };
                    match op {
                        "+" => ExactIntegerExpression::Number(a + b),
                        "-" => ExactIntegerExpression::Number(a - b),
                        "*" => ExactIntegerExpression::Number(a * b),
                        "/" if b == 0.0 => ExactIntegerExpression::Error(FormulaError::Div0),
                        "/" => ExactIntegerExpression::Number(a / b),
                        "^" => {
                            let result = a.powf(b);
                            if result.is_finite() {
                                ExactIntegerExpression::Number(result)
                            } else {
                                ExactIntegerExpression::Error(FormulaError::Num)
                            }
                        }
                        _ => ExactIntegerExpression::NotExact,
                    }
                }
                (_, ExactIntegerExpression::NotExact, _)
                | (_, _, ExactIntegerExpression::NotExact) => ExactIntegerExpression::NotExact,
                (_, ExactIntegerExpression::Error(error), _) => {
                    ExactIntegerExpression::Error(error)
                }
                (_, _, ExactIntegerExpression::Error(error)) => {
                    ExactIntegerExpression::Error(error)
                }
                _ => ExactIntegerExpression::NotExact,
            }
        }
        _ => ExactIntegerExpression::NotExact,
    }
}

fn is_numeric_expression(expression: &ExactIntegerExpression) -> bool {
    matches!(
        expression,
        ExactIntegerExpression::Exact(_) | ExactIntegerExpression::Number(_)
    )
}

fn bounded_exact_integer(value: ExactSignedInteger) -> ExactIntegerExpression {
    if value.magnitude.bit_length() > MAX_EXACT_EXPRESSION_BITS {
        ExactIntegerExpression::Error(FormulaError::Num)
    } else {
        ExactIntegerExpression::Exact(value)
    }
}

fn numeric_expression_to_f64(expression: ExactIntegerExpression) -> Option<f64> {
    match expression {
        ExactIntegerExpression::Exact(value) => value.rounded_f64(),
        ExactIntegerExpression::Number(value) => Some(value),
        ExactIntegerExpression::Error(_) | ExactIntegerExpression::NotExact => None,
    }
}

fn integer_formula_argument(value: &Value) -> Result<i64, FormulaError> {
    let number = to_number(value)?;
    if !number.is_finite() || number.trunc().abs() > MAX_EXACT_INTEGER {
        return Err(FormulaError::Num);
    }
    let truncated = number.trunc();
    // Keep the sign until every argument has been coerced. Function-domain
    // validation happens afterward, matching Python's shared call order.
    Ok(truncated as i64)
}

fn binomial_float(number: u64, chosen: u64) -> Result<f64, FormulaError> {
    if chosen > number {
        return Err(FormulaError::Num);
    }
    let reduced = chosen.min(number - chosen);
    if reduced > MAX_BINOMIAL_STEPS {
        return Err(FormulaError::Num);
    }
    let mut result = ExactNatural::one();
    for step in 1..=reduced {
        result.multiply_small(number - reduced + step);
        if !result.divide_small(step) {
            return Err(FormulaError::Num);
        }
        // Coefficients grow monotonically after symmetry reduction, so a
        // value above this size cannot return to binary64's finite range.
        if result.bit_length() > 1024 {
            return Err(FormulaError::Num);
        }
    }
    result.rounded_f64().ok_or(FormulaError::Num)
}

fn factorial_float(number: u64) -> Result<f64, FormulaError> {
    if number > 170 {
        return Err(FormulaError::Num);
    }
    let mut result = ExactNatural::one();
    for factor in 2..=number {
        result.multiply_small(factor);
    }
    result.rounded_f64().ok_or(FormulaError::Num)
}

fn double_factorial_float(number: u64) -> Result<f64, FormulaError> {
    if number > 300 {
        return Err(FormulaError::Num);
    }
    let mut result = ExactNatural::one();
    let mut factor = number;
    while factor >= 2 {
        result.multiply_small(factor);
        if result.bit_length() > MAX_FINITE_BINARY64_INTEGER_BITS {
            return Err(FormulaError::Num);
        }
        factor -= 2;
    }
    result.rounded_f64().ok_or(FormulaError::Num)
}

fn permutation_float(number: u64, chosen: u64) -> Result<f64, FormulaError> {
    if chosen == 0 {
        return Ok(1.0);
    }
    // For any n >= r, nPr >= r!; 171! exceeds finite binary64.
    if chosen > 170 {
        return Err(FormulaError::Num);
    }
    let mut result = ExactNatural::one();
    let mut factor = number;
    for _ in 0..chosen {
        result.multiply_small(factor);
        if result.bit_length() > MAX_FINITE_BINARY64_INTEGER_BITS {
            return Err(FormulaError::Num);
        }
        factor -= 1;
    }
    result.rounded_f64().ok_or(FormulaError::Num)
}

fn permutationa_float(number: u64, chosen: u64) -> Result<f64, FormulaError> {
    if chosen == 0 || number == 1 {
        // Includes the evaluator's explicit, unverified 0^0 identity profile.
        return Ok(1.0);
    }
    if number == 0 {
        return Err(FormulaError::Num);
    }
    // For n >= 2, 2^1024 is outside finite binary64.
    if chosen > 1023 {
        return Err(FormulaError::Num);
    }

    let mut result = ExactNatural::one();
    let mut factor = ExactNatural::one();
    factor.multiply_small(number);
    let mut exponent = chosen;
    while exponent != 0 {
        if exponent & 1 != 0 {
            result.multiply_assign(&factor);
            if result.bit_length() > MAX_FINITE_BINARY64_INTEGER_BITS {
                return Err(FormulaError::Num);
            }
        }
        exponent >>= 1;
        if exponent != 0 {
            let previous_factor = factor.clone();
            factor.multiply_assign(&previous_factor);
            if factor.bit_length() > MAX_FINITE_BINARY64_INTEGER_BITS {
                return Err(FormulaError::Num);
            }
        }
    }
    result.rounded_f64().ok_or(FormulaError::Num)
}

fn integer_formula_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let expected_arity = match name {
        "GCD" | "LCM" => (1, 255),
        "FACT" | "FACTDOUBLE" => (1, 1),
        _ => (2, 2),
    };
    arity(name, args, expected_arity.0, expected_arity.1)?;

    let exact_arguments: Vec<_> = args.iter().map(exact_integer_expression).collect();
    let mut values = Vec::with_capacity(args.len());
    let mut has_range = false;
    for (argument, exact_argument) in args.iter().zip(&exact_arguments) {
        match exact_argument {
            ExactIntegerExpression::Exact(_) | ExactIntegerExpression::Number(_) => {
                // Exact integer expressions may have intermediates outside binary64's
                // range and still cancel back into this formula's integer input domain.
                values.push(Value::Blank);
                continue;
            }
            ExactIntegerExpression::Error(error) => {
                values.push(Value::Error(error.clone()));
                continue;
            }
            ExactIntegerExpression::NotExact => {}
        }
        let evaluated = match eval(argument, env) {
            Ok(value) => value,
            Err(error) if is_excel_value_error(&error) => CalcValue::Scalar(Value::Error(error)),
            Err(error) => return Err(error),
        };
        match evaluated {
            CalcValue::Scalar(value) | CalcValue::Referenced(value) => values.push(value),
            CalcValue::Range(_) | CalcValue::Array(_) => has_range = true,
        }
    }
    if has_range {
        return Err(FormulaError::Value);
    }
    if let Some(error) = values.iter().find_map(|value| match value {
        Value::Error(error) => Some(error.clone()),
        _ => None,
    }) {
        return Err(error);
    }
    let integers: Vec<i64> = values
        .iter()
        .zip(exact_arguments)
        .map(|(value, exact_argument)| {
            let exact_value = match exact_argument {
                ExactIntegerExpression::Exact(number) if !number.within_exact_input_boundary() => {
                    return Err(FormulaError::Num);
                }
                ExactIntegerExpression::Exact(number) => Value::Number(number.to_f64()),
                ExactIntegerExpression::Number(number) => Value::Number(number),
                ExactIntegerExpression::Error(error) => return Err(error),
                ExactIntegerExpression::NotExact => value.clone(),
            };
            integer_formula_argument(&exact_value)
        })
        .collect::<Result<_, _>>()?;
    if name == "GCD" {
        if integers.iter().any(|number| *number < 0) {
            return Err(FormulaError::Num);
        }
        if integers
            .iter()
            .any(|number| *number as u64 >= MAX_EXACT_INTEGER_U64)
        {
            return Err(FormulaError::Num);
        }
        let result = integers.iter().fold(0_u64, |mut result, number| {
            let mut remainder = *number as u64;
            while remainder != 0 {
                let next = result % remainder;
                result = remainder;
                remainder = next;
            }
            result
        });
        return Ok(Value::Number(result as f64));
    }
    if name == "LCM" {
        if integers.iter().any(|number| *number < 0) {
            return Err(FormulaError::Num);
        }
        // Microsoft does not document LCM's zero behavior. Workbook Forge uses
        // the conventional zero-absorbing identity as a local evaluator profile.
        if integers.contains(&0) {
            return Ok(Value::Number(0.0));
        }
        let largest_allowed = MAX_EXACT_INTEGER_U64 - 1;
        let mut result = 1_u64;
        for number in integers.iter().map(|number| *number as u64) {
            let mut left = result;
            let mut right = number;
            while right != 0 {
                let remainder = left % right;
                left = right;
                right = remainder;
            }
            let reduced = result / left;
            if reduced > largest_allowed / number {
                return Err(FormulaError::Num);
            }
            result = reduced * number;
        }
        return Ok(Value::Number(result as f64));
    }
    if name == "FACTDOUBLE" {
        let number = integers[0];
        if number < 0 {
            return Err(FormulaError::Num);
        }
        return Ok(Value::Number(double_factorial_float(number as u64)?));
    }
    if name == "FACT" {
        let number = integers[0];
        if number < 0 {
            return Err(FormulaError::Num);
        }
        return Ok(Value::Number(factorial_float(number as u64)?));
    }

    let number = integers[0];
    let chosen = integers[1];
    if name == "PERMUT" {
        if number <= 0 || chosen < 0 || chosen > number {
            return Err(FormulaError::Num);
        }
        return Ok(Value::Number(permutation_float(
            number as u64,
            chosen as u64,
        )?));
    }
    if name == "PERMUTATIONA" {
        if number < 0 || chosen < 0 {
            return Err(FormulaError::Num);
        }
        if number == 0 && chosen > 0 {
            return Err(FormulaError::Num);
        }
        return Ok(Value::Number(permutationa_float(
            number as u64,
            chosen as u64,
        )?));
    }
    if number < 0 || chosen < 0 || chosen > number {
        return Err(FormulaError::Num);
    }
    if name == "COMBIN" {
        return Ok(Value::Number(binomial_float(number as u64, chosen as u64)?));
    }

    // COMBINA counts selections with repetition: C(number + chosen - 1, chosen).
    // Handle its zero/zero identity before forming the transformed top index.
    if number == 0 {
        return Ok(Value::Number(1.0));
    }
    let transformed_top = number as u64 + chosen as u64 - 1;
    Ok(Value::Number(binomial_float(
        transformed_top,
        chosen as u64,
    )?))
}

fn decimal_digits(value: &Value) -> Result<i32, FormulaError> {
    let number = to_number(value)?;
    if !number.is_finite() || number.trunc().abs() > 308.0 {
        return Err(FormulaError::Num);
    }
    Ok(number.trunc() as i32)
}
/// A binary64 value written exactly in decimal has at most 767 digits.
const EXACT_FRACTION_DIGITS: usize = 800;

/// How many binary64 values away from a rounding boundary a number may be and
/// still be taken as lying on it. Writing a decimal number costs up to half a
/// step and one operation on written numbers about one more.
const BOUNDARY_STEPS: u64 = 2;

/// Decimal digits, most significant first, as text for the number parser.
fn digits_text(digits: &[u8]) -> String {
    if digits.is_empty() {
        return "0".into();
    }
    digits
        .iter()
        .map(|digit| char::from(b'0' + digit))
        .collect()
}

/// The digits of `digits` plus one, as a whole number.
fn digits_plus_one(digits: &[u8]) -> Vec<u8> {
    let mut raised = digits.to_vec();
    for digit in raised.iter_mut().rev() {
        if *digit == 9 {
            *digit = 0;
        } else {
            *digit += 1;
            return raised;
        }
    }
    raised.insert(0, 1);
    raised
}

/// How many binary64 values lie between a positive number and a boundary,
/// given as decimal text.
fn steps_to(magnitude: f64, boundary: &str) -> u64 {
    match boundary.parse::<f64>() {
        // Closeness is relative, so nothing but zero is close to zero.
        Ok(nearest) if nearest != 0.0 && nearest.is_finite() => {
            // Positive binary64 values stand in the order of their bits.
            magnitude.to_bits().abs_diff(nearest.to_bits())
        }
        _ => BOUNDARY_STEPS + 1,
    }
}

/// Round at a power-of-ten place using Excel's directed modes.
///
/// The stored binary value is rounded exactly, with one exception. A number
/// within `BOUNDARY_STEPS` binary64 values of a boundary is taken as lying on
/// that boundary. The boundaries are the multiples of the place and, for
/// rounding to nearest, the halves between them. When more than one is that
/// close, the one fewest steps away is taken, and a multiple before a half.
/// A whole number below 2^53 is stored exactly and is always rounded exactly.
///
/// 19.99 is stored as 19.989999999999998..., which is the binary64 value
/// nearest to 19.99. Without the exception TRUNC(19.99,2) would be 19.98.
fn round_to_precision(number: f64, digits: i32, mode: &str) -> Result<f64, FormulaError> {
    if !number.is_finite() {
        return Err(FormulaError::Num);
    }
    if number == 0.0 {
        return Ok(0.0);
    }
    let place = -digits;
    let magnitude = number.abs();

    // The stored value, written out exactly.
    let text = format!("{magnitude:.EXACT_FRACTION_DIGITS$e}");
    let (mantissa, exponent) = text.split_once('e').ok_or(FormulaError::Num)?;
    let first_place: i32 = exponent.parse().map_err(|_| FormulaError::Num)?;
    let mut written: Vec<u8> = mantissa
        .bytes()
        .filter(u8::is_ascii_digit)
        .map(|byte| byte - b'0')
        .collect();
    while written.len() > 1 && written.last() == Some(&0) {
        written.pop();
    }
    let length = i32::try_from(written.len()).map_err(|_| FormulaError::Num)?;
    if first_place - length + 1 >= place {
        // Nothing is stored below the requested place.
        return Ok(number);
    }

    // `kept` counts whole units of the place. `below` is what lies under it,
    // starting with the digit just below the place.
    let kept_length = usize::try_from(first_place - place + 1).unwrap_or(0);
    let (kept, dropped) = written.split_at(kept_length);
    let below: &[u8] = if first_place >= place - 1 {
        dropped
    } else {
        // The number starts further down, so that digit is zero.
        &[0]
    };
    let at_least_half = below[0] >= 5;
    let more_than_half = at_least_half && (below[0] > 5 || below[1..].iter().any(|d| *d != 0));

    let lower = format!("{}e{place}", digits_text(kept));
    let upper = format!("{}e{place}", digits_text(&digits_plus_one(kept)));
    let half = format!("{}5e{}", digits_text(kept), place - 1);

    let (to_lower, to_upper, to_half) = if magnitude < MAX_EXACT_INTEGER && magnitude.fract() == 0.0
    {
        // A whole number below 2^53 is stored exactly, so it is rounded exactly.
        (BOUNDARY_STEPS + 1, BOUNDARY_STEPS + 1, BOUNDARY_STEPS + 1)
    } else {
        (
            steps_to(magnitude, &lower),
            steps_to(magnitude, &upper),
            steps_to(magnitude, &half),
        )
    };
    // On equal steps, the multiple nearer to the exact value.
    let upper_is_nearer = to_upper < to_lower || (to_upper == to_lower && more_than_half);
    let to_multiple = if upper_is_nearer { to_upper } else { to_lower };
    let up = if mode == "nearest" && to_half < to_multiple.min(BOUNDARY_STEPS + 1) {
        true
    } else if to_multiple <= BOUNDARY_STEPS {
        upper_is_nearer
    } else if mode == "nearest" {
        at_least_half
    } else {
        mode == "away-from-zero"
    };

    let result: f64 = (if up { upper } else { lower })
        .parse()
        .map_err(|_| FormulaError::Num)?;
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    // A result of zero carries no sign.
    Ok(if result == 0.0 {
        0.0
    } else {
        result.copysign(number)
    })
}

/// Round a finite number to a whole number by the same rule.
fn round_to_whole(number: f64, mode: &str) -> f64 {
    round_to_precision(number, 0, mode).unwrap_or(number)
}
fn round_to_parity(number: f64, odd: bool) -> Result<f64, FormulaError> {
    if !number.is_finite() {
        return Err(FormulaError::Num);
    }
    let magnitude = number.abs();
    if magnitude >= MAX_EXACT_INTEGER {
        return if odd {
            Err(FormulaError::Num)
        } else {
            // Binary64 values at this magnitude are already even integers.
            Ok(number)
        };
    }
    let mut rounded = round_to_whole(magnitude, "away-from-zero");
    let requested_parity = if odd { 1.0 } else { 0.0 };
    if rounded.rem_euclid(2.0) != requested_parity {
        rounded += 1.0;
    }
    let result = if number < 0.0 { -rounded } else { rounded };
    if result.is_finite() {
        Ok(result)
    } else {
        Err(FormulaError::Num)
    }
}

fn test_integer_parity(number: f64, odd: bool) -> Result<bool, FormulaError> {
    if !number.is_finite() {
        return Err(FormulaError::Num);
    }
    let is_odd = number.trunc().rem_euclid(2.0) == 1.0;
    Ok(if odd { is_odd } else { !is_odd })
}
fn number_text(number: f64) -> String {
    if number == 0.0 {
        return "0".into();
    }
    if number.fract() == 0.0 {
        return format!("{number:.0}");
    }
    let shortest = format!("{number:?}");
    if let Some((significand, exponent)) = shortest.split_once('e') {
        let exponent: i32 = exponent
            .parse()
            .expect("Rust's floating-point formatter emits a numeric exponent");
        format!("{significand}e{exponent:+03}")
    } else {
        shortest
    }
}

/// Text coercion for function arguments. An error value is never rendered as
/// the text of its name; it propagates, so `LEN(NA())` is `#N/A`, not 4.
fn to_text(v: &Value) -> Result<String, FormulaError> {
    match v {
        Value::Number(n) => Ok(number_text(*n)),
        Value::Text(s) => Ok(s.clone()),
        Value::Bool(true) => Ok("TRUE".into()),
        Value::Bool(false) => Ok("FALSE".into()),
        Value::Blank => Ok(String::new()),
        Value::Error(e) => Err(e.clone()),
    }
}

fn utf16_text_units(text: &str) -> usize {
    text.encode_utf16().count()
}

fn check_text_units(units: usize, limit: usize) -> Result<(), FormulaError> {
    if units > limit {
        Err(FormulaError::Value)
    } else {
        Ok(())
    }
}

fn validate_text_value(value: &Value) -> Result<(), FormulaError> {
    if let Value::Text(text) = value {
        check_text_units(utf16_text_units(text), MAX_TEXT_LENGTH_UNITS)?;
    }
    Ok(())
}

fn value_text_units(value: &Value) -> usize {
    match value {
        Value::Text(text) => utf16_text_units(text),
        Value::Number(number) => utf16_text_units(&number_text(*number)),
        Value::Bool(true) => 4,
        Value::Bool(false) => 5,
        Value::Blank => 0,
        Value::Error(error) => error.to_string().encode_utf16().count(),
    }
}

fn value_is_empty_text(value: &Value) -> bool {
    match value {
        Value::Blank => true,
        Value::Text(text) => text.is_empty(),
        _ => false,
    }
}

fn push_value_text(output: &mut String, value: &Value) -> Result<(), FormulaError> {
    if let Value::Text(text) = value {
        output.push_str(text);
    } else {
        output.push_str(&to_text(value)?);
    }
    Ok(())
}

/// Joins `values` with `delimiters` used in order, one per gap, starting
/// again at the first when they run out.
fn join_values_bounded(
    values: &[&Value],
    delimiters: &[&str],
    ignore_empty: bool,
    limit: usize,
) -> Result<String, FormulaError> {
    let delimiters = if delimiters.is_empty() {
        &[""][..]
    } else {
        delimiters
    };
    let delimiter_units: Vec<usize> = delimiters
        .iter()
        .map(|delimiter| utf16_text_units(delimiter))
        .collect();
    let mut units = 0usize;
    let mut included = 0usize;
    for value in values {
        if ignore_empty && value_is_empty_text(value) {
            continue;
        }
        if included > 0 {
            units = units.saturating_add(delimiter_units[(included - 1) % delimiters.len()]);
        }
        units = units.saturating_add(value_text_units(value));
        check_text_units(units, limit)?;
        included += 1;
    }

    let mut output = String::new();
    let mut written = 0usize;
    for value in values {
        if ignore_empty && value_is_empty_text(value) {
            continue;
        }
        if written > 0 {
            output.push_str(delimiters[(written - 1) % delimiters.len()]);
        }
        push_value_text(&mut output, value)?;
        written += 1;
    }
    Ok(output)
}

fn substitute_all_bounded(
    text: &str,
    old: &str,
    new: &str,
    limit: usize,
) -> Result<String, FormulaError> {
    if old.is_empty() {
        return Err(FormulaError::Value);
    }
    let occurrences = text.matches(old).count();
    let result_units = utf16_text_units(text)
        .saturating_sub(occurrences.saturating_mul(utf16_text_units(old)))
        .saturating_add(occurrences.saturating_mul(utf16_text_units(new)));
    check_text_units(result_units, limit)?;
    Ok(text.replace(old, new))
}
/// Whether this expression always carries reference provenance.
///
/// A cell reference and INDEX over a range do. XLOOKUP and the IF family do
/// not: a hit or a selected reference does, and a scalar fallback does not.
/// That distinction travels on the value as [`CalcValue::Referenced`].
/// See docs/behavior-profiles.md ("Selected references in SUM and AVERAGE").
/// Nothing there was observed in Excel.
fn returns_reference(expr: &Expr) -> bool {
    match expr {
        Expr::Ref(_, _) => true,
        Expr::Call(name, _) => matches!(canonical_function_name(name), "INDEX" | "OFFSET"),
        _ => false,
    }
}

/// Marks the value of a selected cell reference as [`CalcValue::Referenced`].
///
/// A selected empty cell keeps the marker like any other cell, so AVERAGE
/// ignores it as it ignores the same cell named directly. An error value
/// passes through unmarked, as it did before.
fn retain_reference(expr: &Expr, value: CalcValue) -> CalcValue {
    match value {
        CalcValue::Referenced(_) | CalcValue::Range(_) | CalcValue::Array(_) => value,
        CalcValue::Scalar(Value::Error(_)) => value,
        CalcValue::Scalar(scalar) if returns_reference(expr) => CalcValue::Referenced(scalar),
        other => other,
    }
}

fn keeps_reference(expr: &Expr, evaluated: &CalcValue) -> bool {
    returns_reference(expr)
        || matches!(
            evaluated,
            CalcValue::Referenced(_) | CalcValue::Range(_) | CalcValue::Array(_)
        )
}

// The helpers below sit outside `eval` and `eval_call` and are never inlined,
// so their locals do not enlarge the frames of that recursive pair. Deeply
// nested formulas recurse through those frames.

#[inline(never)]
fn index_call(name: &str, args: &[Expr], env: &Environment<'_>) -> Result<CalcValue, FormulaError> {
    let values = eval_index_arguments(args, env)?;
    index_fn(args, &values, name)
}

/// Evaluates INDEX's arguments and returns the first error among those that
/// are one value, in argument order. A computed error such as 1/0 is an
/// argument value like an error read from a cell, so INDEX(A1:A2,A5,1/0)
/// returns A5's error. Errors inside a range are left for INDEX to select.
fn eval_index_arguments(
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Vec<CalcValue>, FormulaError> {
    let mut values = Vec::with_capacity(args.len());
    for (index, argument) in args.iter().enumerate() {
        // A blank row_num, column_num or area_num is the omission Microsoft's
        // INDEX page describes. It is not an argument error; index_fn decides
        // whether that position may be blank.
        if index >= 1 && matches!(argument, Expr::Missing) {
            values.push(CalcValue::Scalar(Value::Blank));
            continue;
        }
        values.push(match eval(argument, env) {
            Ok(value) => value,
            Err(error) if error.excel_code().is_some() => CalcValue::Scalar(Value::Error(error)),
            Err(refusal) => return Err(refusal),
        });
    }
    // The first argument is what INDEX selects from: an error held by a cell
    // named there is a selected value, not an argument error. A computed
    // error there is an argument error, and errors are returned in argument
    // order.
    if let Some(CalcValue::Scalar(Value::Error(error))) = values.first()
        && !matches!(args.first(), Some(Expr::Ref(_, _)))
    {
        return Err(error.clone());
    }
    for (index, value) in values.iter().enumerate().skip(1) {
        if matches!(args.get(index), Some(Expr::Missing)) {
            continue;
        }
        if let CalcValue::Scalar(Value::Error(error)) | CalcValue::Referenced(Value::Error(error)) =
            value
        {
            return Err(error.clone());
        }
    }
    Ok(values)
}

/// Evaluates one SUM or AVERAGE argument and reports whether it is read as a
/// reference.
///
/// A cell, a range, an array and a reference selected by IF, IFERROR, IFNA,
/// IFS, SWITCH, CHOOSE or XLOOKUP are references. INDEX is a reference only
/// when its first argument is a cell or evaluated to a range, or when INDEX
/// itself returns a range for row or column 0. INDEX here also accepts a typed
/// value as its first argument, and that result stays what it was before
/// INDEX: SUM(INDEX(TRUE,1)) is 1, like SUM(TRUE). COUNT, AND, OR and the other
/// marker readers use `keeps_reference` and treat every INDEX as a reference.
#[inline(never)]
fn eval_sum_argument(
    argument: &Expr,
    env: &Environment<'_>,
) -> Result<(CalcValue, bool), FormulaError> {
    if let Expr::Call(source_name, index_args) = argument
        && canonical_function_name(source_name) == "INDEX"
    {
        let values = eval_index_arguments(index_args, env)?;
        // A cell named or selected as the array is a reference of one cell.
        let from_range = matches!(
            values.first(),
            Some(CalcValue::Range(_) | CalcValue::Referenced(_))
        ) || matches!(index_args.first(), Some(Expr::Ref(_, _)));
        let evaluated = index_fn(index_args, &values, source_name)?;
        let referenced = from_range
            || matches!(
                evaluated,
                CalcValue::Referenced(_) | CalcValue::Range(_) | CalcValue::Array(_)
            );
        return Ok((evaluated, referenced));
    }
    let evaluated = eval(argument, env)?;
    let referenced = keeps_reference(argument, &evaluated);
    Ok((evaluated, referenced))
}

fn truthy(v: &Value) -> Result<bool, FormulaError> {
    match v {
        Value::Bool(b) => Ok(*b),
        Value::Number(n) => Ok(*n != 0.0),
        Value::Text(s) if s.is_empty() => Ok(false),
        Value::Text(_) => Err(FormulaError::Value),
        Value::Blank => Ok(false),
        Value::Error(e) => Err(e.clone()),
    }
}

#[allow(clippy::needless_return)]
fn eval_call(name: &str, args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    match name {
        "NOW" => {
            arity(name, args, 0, 0)?;
            let serial = env.calc_context().now_serial();
            if !(0.0..(MAX_EXCEL_DATE_SERIAL + 1) as f64).contains(&serial) {
                return Err(FormulaError::Num);
            }
            return Ok(Value::Number(serial));
        }
        "TODAY" => {
            arity(name, args, 0, 0)?;
            let serial = env.calc_context().today_serial();
            if !(0..=MAX_EXCEL_DATE_SERIAL).contains(&serial) {
                return Err(FormulaError::Num);
            }
            return Ok(Value::Number(serial as f64));
        }
        "SUM" => return worksheet_functions::sum_call(args, env),
        "AVERAGE" => return worksheet_functions::average_call(args, env),
        "WEEKDAY" | "WEEKNUM" | "ISOWEEKNUM" => return week_call(name, args, env),
        "DAYS360" | "YEARFRAC" => return day_count_call(name, args, env),
        "FV" | "PV" | "PMT" => return worksheet_functions::tvm_call(name, args, env),
        "NPER" => return nper_call(args, env),
        "SLN" | "SYD" | "DB" | "DDB" => return depreciation_call(name, args, env),
        "VDB" => return vdb_call(args, env),
        "AMORLINC" | "AMORDEGRC" => return amortization_call(name, args, env),
        "IPMT" | "PPMT" => return worksheet_functions::payment_component_call(name, args, env),
        "CUMIPMT" | "CUMPRINC" => {
            return worksheet_functions::cumulative_payment_call(name, args, env);
        }
        "COUPDAYBS" | "COUPDAYS" | "COUPDAYSNC" | "COUPNCD" | "COUPNUM" | "COUPPCD" => {
            return coupon_call(name, args, env);
        }
        "WORKDAY" | "NETWORKDAYS" | "WORKDAY.INTL" | "NETWORKDAYS.INTL" => {
            return working_day_call(name, args, env);
        }
        "GCD" | "LCM" | "FACT" | "FACTDOUBLE" | "COMBIN" | "COMBINA" | "PERMUT"
        | "PERMUTATIONA" => {
            return integer_formula_call(name, args, env);
        }
        "NA" => {
            arity(name, args, 0, 0)?;
            return Ok(Value::Error(FormulaError::NA));
        }
        "SQRT" | "POWER" | "EXP" | "LN" | "LOG" | "LOG10" | "PI" | "SIGN" | "SIN" | "COS"
        | "TAN" | "ASIN" | "ACOS" | "ATAN" | "SINH" | "COSH" | "TANH" | "ASINH" | "ACOSH"
        | "ATANH" | "COT" | "CSC" | "SEC" | "ACOT" | "COTH" | "CSCH" | "SECH" | "ACOTH"
        | "ATAN2" | "DEGREES" | "RADIANS" | "CEILING" | "FLOOR" | "CEILING.MATH" | "FLOOR.MATH"
        | "CEILING.PRECISE" | "FLOOR.PRECISE" | "ISO.CEILING" | "MROUND" | "TRUE" | "FALSE" => {
            return worksheet_functions::scalar_math_call(name, args, env);
        }
        "BITAND" | "BITOR" | "BITXOR" | "BITLSHIFT" | "BITRSHIFT" | "BASE" | "DECIMAL" => {
            return worksheet_functions::bit_base_call(name, args, env);
        }
        "XOR" => return worksheet_functions::xor_call(args, env),
        "PRODUCT" | "SUMSQ" | "MEDIAN" | "MODE.SNGL" | "MODE" | "STDEV.S" | "STDEV.P" | "STDEV"
        | "STDEVP" | "VAR.S" | "VAR.P" | "VAR" | "VARP" | "DEVSQ" | "AVEDEV" | "GEOMEAN"
        | "HARMEAN" | "SKEW" | "SKEW.P" | "KURT" => {
            return worksheet_functions::aggregate_call(name, args, env);
        }
        "LARGE" | "SMALL" => return worksheet_functions::order_statistic_call(name, args, env),
        "RANK.EQ" | "RANK" | "RANK.AVG" => return worksheet_functions::rank_call(name, args, env),
        _ if worksheet_functions::is_percentile_function(name) => {
            return worksheet_functions::percentile_call(name, args, env);
        }
        _ if worksheet_functions::is_regression_function(name) => {
            return worksheet_functions::regression_call(name, args, env);
        }
        _ if worksheet_functions::is_database_function(name) => {
            return worksheet_functions::database_call(name, args, env);
        }
        _ if worksheet_functions::is_hypothesis_function(name) => {
            return worksheet_functions::hypothesis_call(name, args, env);
        }
        "AVERAGEA" => return worksheet_functions::averagea_call(args, env),
        "MAXA" | "MINA" | "STDEVA" | "STDEVPA" | "VARA" | "VARPA" => {
            return worksheet_functions::a_aggregate_call(name, args, env);
        }
        "PROB" => return worksheet_functions::prob_call(args, env),
        "SUMPRODUCT" => return worksheet_functions::sumproduct_call(args, env),
        "CONCATENATE" | "EXACT" | "PROPER" | "REPT" | "REPLACE" | "VALUE" | "CHAR" | "CLEAN"
        | "CODE" | "UNICHAR" | "UNICODE" => {
            return worksheet_functions::text_call(name, args, env);
        }
        "FIXED" | "DOLLAR" | "NUMBERVALUE" | "TEXT" | "VALUETOTEXT" => {
            return worksheet_functions::text_format_call(name, args, env);
        }
        "ROWS" | "COLUMNS" => return worksheet_functions::dimension_call(name, args, env),
        "ROW" | "COLUMN" => return worksheet_functions::row_column_call(name, args, env),
        "ADDRESS" => return worksheet_functions::address_call(args, env),
        "AREAS" => return worksheet_functions::areas_call(args, env),
        "ISREF" => return worksheet_functions::isref_call(args, env),
        "FORMULATEXT" => return worksheet_functions::formulatext_call(args, env),
        "ISFORMULA" => return worksheet_functions::isformula_call(args, env),
        "SHEET" => return worksheet_functions::sheet_call(args, env),
        "SHEETS" => return worksheet_functions::sheets_call(args, env),
        "HLOOKUP" => return worksheet_functions::hlookup_call(args, env),
        "LOOKUP" => return worksheet_functions::lookup_call(args, env),
        "PERCENTOF" => return worksheet_functions::percentof_call(args, env),
        "NPV" | "IRR" | "XNPV" | "XIRR" | "RATE" | "MIRR" => {
            return worksheet_functions::cash_flow_call(name, args, env);
        }
        "EFFECT" | "NOMINAL" | "RRI" | "PDURATION" | "FVSCHEDULE" | "DOLLARDE" | "DOLLARFR"
        | "ISPMT" => {
            return worksheet_functions::simple_financial_call(name, args, env);
        }
        "TBILLPRICE" | "TBILLYIELD" | "TBILLEQ" | "DISC" | "INTRATE" | "RECEIVED" | "PRICEDISC"
        | "YIELDDISC" | "PRICEMAT" | "YIELDMAT" => {
            return worksheet_functions::discount_maturity_call(name, args, env);
        }
        "PRICE" | "YIELD" | "DURATION" | "MDURATION" | "ACCRINTM" | "ACCRINT" => {
            return worksheet_functions::coupon_bond_call(name, args, env);
        }
        _ if worksheet_functions::is_odd_coupon_function(name) => {
            return worksheet_functions::odd_coupon_call(name, args, env);
        }
        "SQRTPI" | "ARABIC" | "ROMAN" | "MULTINOMIAL" | "SERIESSUM" | "SUMX2MY2" | "SUMX2PY2"
        | "SUMXMY2" | "DELTA" | "GESTEP" => {
            return worksheet_functions::math_engineering_call(name, args, env);
        }
        "BIN2DEC" | "BIN2HEX" | "BIN2OCT" | "DEC2BIN" | "DEC2HEX" | "DEC2OCT" | "HEX2BIN"
        | "HEX2DEC" | "HEX2OCT" | "OCT2BIN" | "OCT2DEC" | "OCT2HEX" => {
            return worksheet_functions::base_conversion_call(name, args, env);
        }
        "COMPLEX" | "IMABS" | "IMAGINARY" | "IMARGUMENT" | "IMCONJUGATE" | "IMCOS" | "IMCOSH"
        | "IMCOT" | "IMCSC" | "IMCSCH" | "IMDIV" | "IMEXP" | "IMLN" | "IMLOG10" | "IMLOG2"
        | "IMPOWER" | "IMPRODUCT" | "IMREAL" | "IMSEC" | "IMSECH" | "IMSIN" | "IMSINH"
        | "IMSQRT" | "IMSUB" | "IMSUM" | "IMTAN" => {
            return worksheet_functions::complex_call(name, args, env);
        }
        "CONVERT" => return worksheet_functions::convert_call(name, args, env),
        _ if worksheet_functions::is_distribution_function(name) => {
            return worksheet_functions::distribution_call(name, args, env);
        }
        "SUBTOTAL" => return worksheet_functions::subtotal_call(args, env),
        "AGGREGATE" => return worksheet_functions::aggregate_excel_call(args, env),
        "HOUR" | "MINUTE" | "SECOND" | "TIME" => {
            return worksheet_functions::clock_call(name, args, env);
        }
        "TRUNC" | "EVEN" | "ODD" | "ISEVEN" | "ISODD" => {
            return worksheet_functions::trunc_parity_call(name, args, env);
        }
        "TEXTBEFORE" | "TEXTAFTER" => return text_extract(name, args, env),
        "ISBLANK" | "ISNUMBER" | "ISNONTEXT" | "ISTEXT" | "ISLOGICAL" | "ISERR" | "ISERROR"
        | "ISNA" | "TYPE" | "ERROR.TYPE" | "N" | "T" => {
            return worksheet_functions::type_info_call(name, args, env);
        }
        "COUNTBLANK" => return worksheet_functions::countblank_call(args, env),
        "AND" | "OR" => return worksheet_functions::and_or_call(name, args, env),
        "COUNT" => return worksheet_functions::count_call(name, args, env),
        "DATEDIF" => return datedif_call(args, env),
        _ => {}
    }
    let mut values = Vec::with_capacity(args.len());
    for argument in args {
        // A computed Excel error, such as 1/0, is an argument value like an
        // error read from a cell: COUNTA counts it and the first error in
        // argument order is the one returned.
        values.push(match eval(argument, env) {
            Ok(value) => value,
            Err(error) if error.excel_code().is_some() => CalcValue::Scalar(Value::Error(error)),
            Err(refusal) => return Err(refusal),
        });
    }
    // These functions read their arguments by position from `flat`, so a
    // range would shift every later argument. As in the Python engine, a
    // range or array is refused first, then the first error value in
    // argument order is returned, and only then are arguments converted.
    let positional = matches!(
        name,
        "NOT"
            | "ABS"
            | "ROUND"
            | "ROUNDUP"
            | "ROUNDDOWN"
            | "INT"
            | "MOD"
            | "QUOTIENT"
            | "LEFT"
            | "RIGHT"
            | "MID"
            | "LEN"
            | "UPPER"
            | "LOWER"
            | "TRIM"
            | "SUBSTITUTE"
            | "FIND"
            | "SEARCH"
            | "DATE"
            | "MONTH"
            | "DAY"
            | "YEAR"
            | "DAYS"
            | "EDATE"
            | "EOMONTH"
    );
    if positional {
        if values
            .iter()
            .any(|value| matches!(value, CalcValue::Range(_) | CalcValue::Array(_)))
        {
            return Err(FormulaError::Value);
        }
        if let Some(error) = values.iter().find_map(|value| match value {
            CalcValue::Scalar(Value::Error(error)) | CalcValue::Referenced(Value::Error(error)) => {
                Some(error.clone())
            }
            _ => None,
        }) {
            return Err(error);
        }
    }
    if values
        .iter()
        .any(|value| matches!(value, CalcValue::Array(_)))
        && !matches!(
            name,
            "SUM"
                | "AVERAGE"
                | "COUNT"
                | "COUNTA"
                | "MIN"
                | "MAX"
                | "CONCAT"
                | "TEXTJOIN"
                | "MATCH"
                | "VLOOKUP"
        )
    {
        return Err(FormulaError::Value);
    }
    let flat: Vec<Value> = values.iter().cloned().flat_map(flatten).collect();
    match name {
        "COUNTA" | "MIN" | "MAX" => {
            arity(name, args, 1, 255)?;
            let nums: Vec<f64> = flat
                .iter()
                .filter_map(|v| match v {
                    Value::Number(n) => Some(*n),
                    Value::Error(_) => None,
                    _ => None,
                })
                .collect();
            // COUNTA counts an error as information and does not propagate
            // it. MIN and MAX return the first error.
            if name == "COUNTA" {
                let count = flat.iter().filter(|v| !matches!(v, Value::Blank)).count();
                return Ok(Value::Number(count as f64));
            }
            if let Some(Value::Error(e)) = flat.iter().find(|v| matches!(v, Value::Error(_))) {
                return Err(e.clone());
            }
            let n = match name {
                "MIN" if nums.is_empty() => 0.0,
                "MIN" => nums.iter().copied().fold(f64::INFINITY, f64::min),
                "MAX" if nums.is_empty() => 0.0,
                "MAX" => nums.iter().copied().fold(f64::NEG_INFINITY, f64::max),
                _ => unreachable!(),
            };
            return Ok(Value::Number(n));
        }
        "NOT" => {
            arity(name, args, 1, 1)?;
            return Ok(Value::Bool(!truthy(&one(name, &flat)?)?));
        }
        "ABS" => {
            arity(name, args, 1, 1)?;
            return Ok(Value::Number(to_number(&one(name, &flat)?)?.abs()));
        }
        "ROUND" => {
            arity(name, args, 2, 2)?;
            let number = to_number(&flat[0])?;
            let digits = decimal_digits(&flat[1])?;
            return Ok(Value::Number(round_to_precision(
                number, digits, "nearest",
            )?));
        }
        "ROUNDUP" | "ROUNDDOWN" => {
            arity(name, args, 2, 2)?;
            let number = to_number(&flat[0])?;
            let digits = decimal_digits(&flat[1])?;
            let mode = if name == "ROUNDUP" {
                "away-from-zero"
            } else {
                "toward-zero"
            };
            return Ok(Value::Number(round_to_precision(number, digits, mode)?));
        }
        "INT" => {
            arity(name, args, 1, 1)?;
            let number = to_number(&flat[0])?;
            return if number.is_finite() {
                // Toward negative infinity.
                Ok(Value::Number(round_to_whole(
                    number,
                    if number >= 0.0 {
                        "toward-zero"
                    } else {
                        "away-from-zero"
                    },
                )))
            } else {
                Err(FormulaError::Num)
            };
        }
        "MOD" => {
            arity(name, args, 2, 2)?;
            let number = to_number(&flat[0])?;
            let divisor = to_number(&flat[1])?;
            if !number.is_finite() || !divisor.is_finite() {
                return Err(FormulaError::Num);
            }
            if divisor == 0.0 {
                return Err(FormulaError::Div0);
            }
            let quotient = number / divisor;
            if !quotient.is_finite() {
                return Err(FormulaError::Num);
            }
            let result = number - divisor * quotient.floor();
            return if result.is_finite() {
                Ok(Value::Number(result))
            } else {
                Err(FormulaError::Num)
            };
        }
        "QUOTIENT" => {
            arity(name, args, 2, 2)?;
            let number = to_number(&flat[0])?;
            let divisor = to_number(&flat[1])?;
            if !number.is_finite() || !divisor.is_finite() {
                return Err(FormulaError::Num);
            }
            if divisor == 0.0 {
                return Err(FormulaError::Div0);
            }
            let quotient = number / divisor;
            if quotient.is_finite() {
                return Ok(Value::Number(round_to_whole(quotient, "toward-zero")));
            }
            return Err(FormulaError::Num);
        }
        "LEFT" | "RIGHT" => {
            arity(name, args, 1, 2)?;
            let text = to_text(&flat[0])?;
            let count = if flat.len() == 1 {
                1
            } else {
                to_whole_number(&flat[1])?
            };
            if count < 0 {
                return Err(FormulaError::Value);
            }
            let chars: Vec<char> = text.chars().collect();
            let count = (count as usize).min(chars.len());
            let out: String = if name == "LEFT" {
                chars[..count].iter().collect()
            } else {
                chars[chars.len() - count..].iter().collect()
            };
            return Ok(Value::Text(out));
        }
        "MID" => {
            arity(name, args, 3, 3)?;
            let chars: Vec<char> = to_text(&flat[0])?.chars().collect();
            let start = to_whole_number(&flat[1])?;
            let count = to_whole_number(&flat[2])?;
            if start < 1 || count < 0 {
                return Err(FormulaError::Value);
            }
            let begin = ((start - 1) as usize).min(chars.len());
            let end = (begin + count as usize).min(chars.len());
            return Ok(Value::Text(chars[begin..end].iter().collect()));
        }
        "LEN" => {
            arity(name, args, 1, 1)?;
            return Ok(Value::Number(
                to_text(&one(name, &flat)?)?.chars().count() as f64
            ));
        }
        "ISBLANK" | "ISNUMBER" | "ISNONTEXT" | "ISTEXT" | "ISLOGICAL" | "ISERR" | "ISERROR"
        | "ISNA" | "TYPE" | "ERROR.TYPE" | "N" | "T" => {
            unreachable!("type predicates are handled before eager argument evaluation: {name}");
        }
        "UPPER" | "LOWER" => {
            arity(name, args, 1, 1)?;
            let value = one(name, &flat)?;
            propagate_value_error(&value)?;
            let text = to_text(&value)?;
            return Ok(Value::Text(if name == "UPPER" {
                text.to_uppercase()
            } else {
                text.to_lowercase()
            }));
        }
        "TRIM" => {
            arity(name, args, 1, 1)?;
            let value = one(name, &flat)?;
            propagate_value_error(&value)?;
            let text = to_text(&value)?;
            let normalized = text
                .split(' ')
                .filter(|part| !part.is_empty())
                .collect::<Vec<_>>()
                .join(" ");
            return Ok(Value::Text(normalized));
        }
        "SUBSTITUTE" => {
            arity(name, args, 3, 4)?;
            for value in flat.iter().take(4) {
                propagate_value_error(value)?;
            }
            let text = to_text(&flat[0])?;
            let old = to_text(&flat[1])?;
            let new = to_text(&flat[2])?;
            if old.is_empty() {
                return Err(FormulaError::Value);
            }
            let Some(occurrence) = flat.get(3) else {
                return substitute_all_bounded(&text, &old, &new, MAX_TEXT_LENGTH_UNITS)
                    .map(Value::Text);
            };
            let ordinal = to_number(occurrence)?;
            if ordinal < 1.0 || ordinal.fract() != 0.0 || ordinal > usize::MAX as f64 {
                return Err(FormulaError::Value);
            }
            let Some((start, _)) = text.match_indices(&old).nth(ordinal as usize - 1) else {
                return Ok(Value::Text(text));
            };
            let result_units = utf16_text_units(&text)
                .saturating_sub(utf16_text_units(&old))
                .saturating_add(utf16_text_units(&new));
            check_text_units(result_units, MAX_TEXT_LENGTH_UNITS)?;
            let mut output = String::with_capacity(
                text.len()
                    .saturating_sub(old.len())
                    .saturating_add(new.len()),
            );
            output.push_str(&text[..start]);
            output.push_str(&new);
            output.push_str(&text[start + old.len()..]);
            return Ok(Value::Text(output));
        }
        "FIND" | "SEARCH" => {
            arity(name, args, 2, 3)?;
            for value in flat.iter().take(3) {
                propagate_value_error(value)?;
            }
            let needle = to_text(&flat[0])?;
            let text = to_text(&flat[1])?;
            let start = if flat.len() == 3 {
                to_number(&flat[2])?
            } else {
                1.0
            };
            if start < 1.0 || start.fract() != 0.0 || start > usize::MAX as f64 {
                return Err(FormulaError::Value);
            }
            let start = start as usize;
            let text_chars: Vec<char> = text.chars().collect();
            if start > text_chars.len() + 1 {
                return Err(FormulaError::Value);
            }
            let byte_offset = text_chars
                .iter()
                .take(start - 1)
                .map(|ch| ch.len_utf8())
                .sum::<usize>();
            let haystack = &text[byte_offset..];
            let matched_char_index = if name == "FIND" {
                haystack
                    .find(&needle)
                    .map(|offset| haystack[..offset].chars().count())
            } else if needle.contains(['*', '?', '~']) {
                // Microsoft: SEARCH accepts ? (one character), * (any run) and
                // ~ to escape either; the result is where the earliest match
                // starts.
                let pattern = WildcardPattern::new(&needle)?;
                wildcard_search(&pattern, haystack, &env.wildcard_work_remaining)?
            } else {
                let folded_needle = excel_casefold(&needle);
                haystack
                    .char_indices()
                    .find_map(|(offset, _)| {
                        excel_casefold(&haystack[offset..])
                            .starts_with(&folded_needle)
                            .then(|| haystack[..offset].chars().count())
                    })
                    .or_else(|| needle.is_empty().then_some(0))
            };
            let Some(matched_char_index) = matched_char_index else {
                return Err(FormulaError::Value);
            };
            let position = start + matched_char_index;
            return Ok(Value::Number(position as f64));
        }
        "TEXTJOIN" => {
            arity(name, args, 3, 254)?;
            if let Some(Value::Error(error)) =
                flat.iter().find(|value| matches!(value, Value::Error(_)))
            {
                return Err(error.clone());
            }
            // Microsoft's example 3 joins with a range of delimiters, used in
            // order and started again at the first when they run out.
            let delimiters = flatten(values[0].clone())
                .iter()
                .map(to_text)
                .collect::<Result<Vec<_>, _>>()?;
            let delimiters: Vec<&str> = delimiters.iter().map(String::as_str).collect();
            let ignore_empty = match &values[1] {
                CalcValue::Scalar(value) | CalcValue::Referenced(value) => truthy(value)?,
                CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
            };
            let parts: Vec<Value> = values[2..].iter().cloned().flat_map(flatten).collect();
            let parts: Vec<&Value> = parts.iter().collect();
            let result =
                join_values_bounded(&parts, &delimiters, ignore_empty, MAX_TEXT_LENGTH_UNITS)?;
            return Ok(Value::Text(result));
        }
        "CONCAT" => {
            arity(name, args, 1, 253)?;
            if let Some(Value::Error(error)) =
                flat.iter().find(|value| matches!(value, Value::Error(_)))
            {
                return Err(error.clone());
            }
            let values: Vec<&Value> = flat.iter().collect();
            return join_values_bounded(&values, &[""], false, MAX_TEXT_LENGTH_UNITS)
                .map(Value::Text);
        }
        "DATEVALUE" | "TIMEVALUE" => {
            arity(name, args, 1, 1)?;
            if matches!(values[0], CalcValue::Range(_)) {
                return Err(FormulaError::Value);
            }
            return date_time_text(name, &flat[0]);
        }
        "DATE" => {
            arity(name, args, 3, 3)?;
            return date_value(
                to_number(&flat[0])? as i32,
                to_number(&flat[1])? as i32,
                to_number(&flat[2])? as i32,
            );
        }
        "MONTH" | "DAY" | "YEAR" => {
            arity(name, args, 1, 1)?;
            let serial = to_number(&one(name, &flat)?)?;
            let floored = serial.floor();
            // Serial 0 is an engine profile: MONTH is 1, DAY is 0, YEAR is 1900.
            if floored == 0.0 {
                let value = match name {
                    "MONTH" => 1,
                    "DAY" => 0,
                    _ => 1900,
                };
                return Ok(Value::Number(value as f64));
            }
            let date = excel_serial_ymd(serial)?;
            let value = match name {
                "MONTH" => date.1,
                "DAY" => date.2,
                _ => date.0,
            };
            return Ok(Value::Number(value as f64));
        }
        "DAYS" => {
            arity(name, args, 2, 2)?;
            let end_date = to_number(&flat[0])?;
            let start_date = to_number(&flat[1])?;
            excel_serial_ymd(end_date)?;
            excel_serial_ymd(start_date)?;
            let difference = end_date - start_date;
            return if difference.is_finite() {
                Ok(Value::Number(difference))
            } else {
                Err(FormulaError::Num)
            };
        }
        "EDATE" | "EOMONTH" => {
            arity(name, args, 2, 2)?;
            let start_serial = to_number(&flat[0])?;
            let months = to_number(&flat[1])?;
            if !months.is_finite() {
                return Err(FormulaError::Num);
            }
            let (year, month, day) = match excel_serial_ymd(start_serial) {
                Ok(date) => date,
                Err(error) if name == "EDATE" && error == FormulaError::Num => {
                    if !start_serial.is_finite() {
                        return Err(FormulaError::Num);
                    }
                    return Err(FormulaError::Value);
                }
                Err(error) => return Err(error),
            };
            let month_offset = months.trunc();
            // Any offset outside this bound must leave Excel's supported date range.
            if month_offset.abs() > 120_000.0 {
                return Err(FormulaError::Num);
            }
            let target_index = year as i64 * 12 + month as i64 - 1 + month_offset as i64;
            let target_year = target_index.div_euclid(12) as i32;
            let target_month = (target_index.rem_euclid(12) + 1) as i32;
            if !(1..=9999).contains(&target_year) {
                return Err(FormulaError::Num);
            }
            let target_day = if name == "EDATE" {
                day.min(days_in_month(target_year, target_month))
            } else {
                days_in_month(target_year, target_month)
            };
            return Ok(Value::Number(
                excel_ymd_to_serial(target_year, target_month, target_day)? as f64,
            ));
        }
        "MATCH" => return match_fn(args, &values, name, env),
        "VLOOKUP" => return vlookup_fn(args, &values, name, env),
        "COUNTIF" | "COUNTIFS" | "SUMIF" | "SUMIFS" | "AVERAGEIF" | "AVERAGEIFS" | "MINIFS"
        | "MAXIFS" => {
            return criteria_function(name, args, &values, env);
        }
        other => Err(FormulaError::Unsupported(format!("function {other}"))),
    }
}

fn week_call(name: &str, args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    if name == "ISOWEEKNUM" {
        arity(name, args, 1, 1)?;
    } else {
        arity(name, args, 1, 2)?;
    }
    let serial = to_number(&eval_scalar(&args[0], env)?)?;
    let (year, month, day) = excel_serial_ymd(serial)?;
    let serial_day = serial.floor() as i64;
    let day_of_year = excel_day_of_year(serial_day, year, month, day);
    let weekday_sunday_zero = excel_weekday_sunday_zero(serial_day);
    if name == "ISOWEEKNUM" {
        return Ok(Value::Number(
            excel_iso_week_number(year, day_of_year, weekday_sunday_zero) as f64,
        ));
    }

    let selector = match args.get(1) {
        None | Some(Expr::Missing) => 1,
        Some(argument) => {
            let value = to_number(&eval_scalar(argument, env)?)?;
            if !value.is_finite() {
                return Err(FormulaError::Num);
            }
            value.trunc() as i64
        }
    };
    if name == "WEEKDAY" {
        let week_start = match selector {
            1 | 17 => 0,
            2 | 3 | 11 => 1,
            12 => 2,
            13 => 3,
            14 => 4,
            15 => 5,
            16 => 6,
            _ => return Err(FormulaError::Num),
        };
        let offset = (weekday_sunday_zero - week_start).rem_euclid(7);
        let result = if selector == 3 { offset } else { offset + 1 };
        return Ok(Value::Number(result as f64));
    }

    if selector == 21 {
        return Ok(Value::Number(
            excel_iso_week_number(year, day_of_year, weekday_sunday_zero) as f64,
        ));
    }
    let week_start = match selector {
        1 | 17 => 0,
        2 | 11 => 1,
        12 => 2,
        13 => 3,
        14 => 4,
        15 => 5,
        16 => 6,
        _ => return Err(FormulaError::Num),
    };
    let jan1_position = (excel_jan1_sunday_zero(year) - week_start).rem_euclid(7);
    let result = (jan1_position + day_of_year - 1).div_euclid(7) + 1;
    Ok(Value::Number(result as f64))
}

fn day_count_call(name: &str, args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity(name, args, 2, 3)?;
    let start = day_count_serial(
        &eval_scalar(&args[0], env)?,
        if name == "DAYS360" {
            FormulaError::Num
        } else {
            FormulaError::Value
        },
    )?;
    let end = day_count_serial(
        &eval_scalar(&args[1], env)?,
        if name == "DAYS360" {
            FormulaError::Num
        } else {
            FormulaError::Value
        },
    )?;

    if name == "DAYS360" {
        let european = match args.get(2) {
            None | Some(Expr::Missing) => false,
            Some(expression) => match eval_scalar(expression, env)? {
                Value::Bool(value) => value,
                Value::Error(error) => return Err(error),
                Value::Blank => false,
                Value::Number(0.0) => false,
                Value::Number(1.0) => true,
                _ => return Err(FormulaError::Value),
            },
        };
        return Ok(Value::Number(days_360_between(start, end, european) as f64));
    }

    let basis = match args.get(2) {
        None | Some(Expr::Missing) => 0,
        Some(expression) => {
            let value = to_number(&eval_scalar(expression, env)?)?;
            if !value.is_finite() {
                return Err(FormulaError::Num);
            }
            let truncated = value.trunc();
            if !(0.0..=4.0).contains(&truncated) {
                return Err(FormulaError::Num);
            }
            truncated as i32
        }
    };
    let year_fraction = match basis {
        0 => days_360_between(start, end, false) as f64 / 360.0,
        1 => actual_actual_fraction(start, end),
        2 => (end - start) as f64 / 360.0,
        3 => (end - start) as f64 / 365.0,
        4 => days_360_between(start, end, true) as f64 / 360.0,
        _ => unreachable!("basis was checked above"),
    };
    Ok(Value::Number(year_fraction))
}

#[derive(Clone, Copy, Debug)]
struct CouponSchedule {
    previous: i64,
    previous_strict: i64,
    next: i64,
    coupons_remaining: i64,
}

fn coupon_call(name: &str, args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity(name, args, 3, 4)?;
    // Shared left-to-right precedence: formula errors before domain checks.
    let values = worksheet_functions::scalar_arguments_with_omitted(args, env, |index| index == 3)?;
    let settlement = day_count_serial(&values[0], FormulaError::Value)?;
    let maturity = day_count_serial(&values[1], FormulaError::Value)?;
    let frequency = coupon_integer(&values[2])?;
    if ![1, 2, 4].contains(&frequency) {
        return Err(FormulaError::Num);
    }
    let basis = if values.len() < 4 {
        0
    } else {
        coupon_integer(&values[3])?
    };
    if !(0..=4).contains(&basis) {
        return Err(FormulaError::Num);
    }
    if settlement >= maturity {
        return Err(FormulaError::Num);
    }

    let schedule = coupon_schedule(settlement, maturity, frequency)?;
    let days_bs = if basis == 0 || basis == 4 {
        days_360_between(schedule.previous, settlement, basis == 4)
    } else {
        settlement - schedule.previous
    };
    let result = match name {
        "COUPDAYBS" => days_bs as f64,
        "COUPDAYS" => {
            if basis == 1 {
                (schedule.next - schedule.previous) as f64
            } else if basis == 3 {
                365.0 / frequency as f64
            } else {
                (360 / frequency) as f64
            }
        }
        "COUPDAYSNC" => {
            if basis == 0 {
                (360 / frequency - days_bs) as f64
            } else if basis == 4 {
                days_360_between(settlement, schedule.next, true) as f64
            } else {
                (schedule.next - settlement) as f64
            }
        }
        "COUPNCD" => schedule.next as f64,
        "COUPNUM" => schedule.coupons_remaining as f64,
        "COUPPCD" => schedule.previous_strict as f64,
        _ => return Err(FormulaError::Name),
    };
    Ok(Value::Number(result))
}

fn nper_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("NPER", args, 3, 5)?;
    let mut values =
        worksheet_functions::number_arguments_with_omitted(args, env, |index| index >= 3)?;
    if values.iter().any(|number| !number.is_finite()) {
        return Err(FormulaError::Num);
    }
    values.resize(5, 0.0);
    let [rate, payment, present_value, future_value, payment_type]: [f64; 5] =
        values.try_into().expect("NPER arity was checked above");
    if rate <= -1.0 {
        return Err(FormulaError::Num);
    }
    if payment_type != 0.0 && payment_type != 1.0 {
        return Err(FormulaError::Num);
    }

    let scale = payment
        .abs()
        .max(present_value.abs())
        .max(future_value.abs());
    if scale == 0.0 {
        return Err(FormulaError::Num);
    }
    let scaled_payment = payment / scale;
    let scaled_present = present_value / scale;
    let scaled_future = future_value / scale;

    let result = if rate == 0.0 {
        let total_value = scaled_present + scaled_future;
        if payment == 0.0 {
            return Err(FormulaError::Num);
        }
        if total_value == 0.0 {
            0.0
        } else if scaled_payment == 0.0 {
            return Err(FormulaError::Num);
        } else {
            -total_value / scaled_payment
        }
    } else {
        let rate_scale = 1.0_f64.max(rate.abs());
        let scaled_rate = rate / rate_scale;
        let payment_factor = (1.0 + rate * payment_type) / rate_scale;
        let numerator = scaled_payment * payment_factor - scaled_future * scaled_rate;
        let denominator = scaled_payment * payment_factor + scaled_present * scaled_rate;
        if !numerator.is_finite() || !denominator.is_finite() {
            return Err(FormulaError::Num);
        }
        if numerator == 0.0 || denominator == 0.0 {
            return Err(FormulaError::Num);
        }
        if numerator.is_sign_negative() != denominator.is_sign_negative() {
            return Err(FormulaError::Num);
        }

        // Preserve tiny rate effects before rounding the numerator/denominator ratio.
        let ratio_delta = -(scaled_rate * (scaled_present + scaled_future) / denominator);
        let log_ratio = if ratio_delta.is_finite() && ratio_delta > -1.0 {
            ratio_delta.ln_1p()
        } else {
            // A log difference avoids overflow in the raw ratio.
            numerator.abs().ln() - denominator.abs().ln()
        };
        log_ratio / rate.ln_1p()
    };
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(Value::Number(result))
}

fn depreciation_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let expected_arity = match name {
        "SLN" => (3, 3),
        "SYD" => (4, 4),
        "DB" | "DDB" => (4, 5),
        _ => unreachable!("depreciation_call is only used for depreciation functions"),
    };
    arity(name, args, expected_arity.0, expected_arity.1)?;

    let values = worksheet_functions::number_arguments(args, env)?;
    if values.iter().any(|number| !number.is_finite()) {
        return Err(FormulaError::Num);
    }

    let cost = values[0];
    let salvage = values[1];
    let life = values[2];
    if name == "DB" {
        let month = if values.len() == 4 { 12.0 } else { values[4] };
        return db_depreciation(cost, salvage, life, values[3], month);
    }
    if name == "DDB" {
        let factor = if values.len() == 4 { 2.0 } else { values[4] };
        return ddb_depreciation(cost, salvage, life, values[3], factor);
    }
    if cost < 0.0 || salvage < 0.0 || life <= 0.0 {
        return Err(FormulaError::Num);
    }

    let depreciable_basis = cost - salvage;
    let result = if name == "SLN" {
        depreciable_basis / life
    } else {
        let period = values[3];
        if period <= 0.0 || period > life {
            return Err(FormulaError::Num);
        }
        // The weight stays below 2 across the accepted period range. Scale
        // the basis by life first so tiny fractional lives do not overflow
        // the intermediate 2/life when the final result is still finite.
        let period_weight = 2.0 * ((life - period + 1.0) / (life + 1.0));
        (depreciable_basis / life) * period_weight
    };
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(Value::Number(result))
}

fn amortization_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 6, 7)?;

    // Evaluate every slot first (holding Excel errors as values) so a later
    // formula error wins over an earlier omitted required argument.
    let mut raw_values = Vec::with_capacity(args.len());
    let mut missing_required = false;
    let mut has_range = false;
    for (index, expression) in args.iter().enumerate() {
        match expression {
            Expr::Missing if index == 6 => raw_values.push(Some(Value::Blank)),
            Expr::Missing => {
                raw_values.push(None);
                missing_required = true;
            }
            _ => match worksheet_functions::argument(expression, env)? {
                CalcValue::Scalar(value) | CalcValue::Referenced(value) => {
                    raw_values.push(Some(value));
                }
                CalcValue::Range(_) | CalcValue::Array(_) => {
                    has_range = true;
                    raw_values.push(None);
                }
            },
        }
    }
    if has_range {
        return Err(FormulaError::Value);
    }
    if let Some(error) =
        raw_values
            .iter()
            .filter_map(Option::as_ref)
            .find_map(|value| match value {
                Value::Error(error) => Some(error.clone()),
                _ => None,
            })
    {
        return Err(error);
    }
    if missing_required {
        return Err(FormulaError::Value);
    }
    let value_at = |index: usize| {
        raw_values[index]
            .as_ref()
            .expect("required amortization argument was checked above")
    };

    let cost = to_number(value_at(0))?;
    let purchase = day_count_serial(value_at(1), FormulaError::Value)?;
    let first_period = day_count_serial(value_at(2), FormulaError::Value)?;
    let salvage = to_number(value_at(3))?;
    let period_value = to_number(value_at(4))?;
    let rate = to_number(value_at(5))?;
    let basis_value = if args.len() == 7 {
        to_number(value_at(6))?
    } else {
        0.0
    };
    if [cost, salvage, rate, period_value, basis_value]
        .iter()
        .any(|value| !value.is_finite())
    {
        return Err(FormulaError::Num);
    }

    if cost <= 0.0 || salvage < 0.0 || salvage >= cost || rate <= 0.0 || purchase >= first_period {
        return Err(FormulaError::Num);
    }
    let period = period_value.trunc();
    if !(0.0..=100_000.0).contains(&period) {
        return Err(FormulaError::Num);
    }
    let period = period as i64;

    let basis_value = basis_value.trunc();
    if basis_value != 0.0 && basis_value != 1.0 && basis_value != 3.0 && basis_value != 4.0 {
        return Err(FormulaError::Num);
    }
    let basis = basis_value as i32;

    let depreciable_basis = cost - salvage;
    let stub_fraction = amortization_stub_fraction(purchase, first_period, basis)?;
    let result = match name {
        "AMORLINC" => amorlinc_amount(cost, depreciable_basis, rate, period, stub_fraction)?,
        "AMORDEGRC" => amordegrc_amount(
            cost,
            salvage,
            depreciable_basis,
            rate,
            period,
            stub_fraction,
        )?,
        _ => return Err(FormulaError::Name),
    };
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(Value::Number(result))
}

fn amortization_stub_fraction(
    purchase: i64,
    first_period: i64,
    basis: i32,
) -> Result<f64, FormulaError> {
    let fraction = match basis {
        0 | 4 => days_360_between(purchase, first_period, basis == 4) as f64 / 360.0,
        1 => {
            let year_days = if amortization_interval_contains_february_29(purchase, first_period)? {
                366.0
            } else {
                365.0
            };
            (first_period - purchase) as f64 / year_days
        }
        3 => (first_period - purchase) as f64 / 365.0,
        _ => return Err(FormulaError::Num),
    };
    if !fraction.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(fraction)
}

fn amortization_interval_contains_february_29(
    purchase: i64,
    first_period: i64,
) -> Result<bool, FormulaError> {
    let (purchase_year, _, _) = serial_to_date(purchase)?;
    let (first_period_year, _, _) = serial_to_date(first_period)?;
    for year in purchase_year..=first_period_year {
        // The shared date profile explicitly preserves Excel's serial-60
        // compatibility date as the fictional 1900-02-29.
        let leap_day = if year == 1900 {
            Some(60)
        } else if is_gregorian_leap_year(year) {
            Some(excel_ymd_to_serial(year, 2, 29)?)
        } else {
            None
        };
        if leap_day.is_some_and(|serial| (purchase..=first_period).contains(&serial)) {
            return Ok(true);
        }
    }
    Ok(false)
}

fn capped_positive_product(limit: f64, factors: [f64; 3]) -> f64 {
    if limit <= 0.0 || factors.contains(&0.0) {
        return 0.0;
    }

    let mut product = 1.0;
    for factor in factors {
        product *= factor;
        if product.is_infinite() {
            let log_product = factors.iter().map(|factor| factor.ln()).sum::<f64>();
            if log_product >= limit.ln() {
                return limit;
            }
            return log_product.exp().min(limit);
        }
        if product == 0.0 {
            return 0.0;
        }
    }
    product.min(limit)
}

fn amorlinc_amount(
    cost: f64,
    depreciable_basis: f64,
    rate: f64,
    period: i64,
    stub_fraction: f64,
) -> Result<f64, FormulaError> {
    let raw_life = 1.0 / rate;
    if !raw_life.is_finite() {
        return Err(FormulaError::Num);
    }
    let effective_life = raw_life.ceil();
    if !effective_life.is_finite() || effective_life > MAX_EXACT_DEPRECIATION_PERIOD {
        return Err(FormulaError::Num);
    }
    if period as f64 > effective_life {
        return Ok(0.0);
    }

    let prorated_stub = capped_positive_product(depreciable_basis, [cost, rate, stub_fraction]);
    let stub = if prorated_stub == 0.0 {
        capped_positive_product(depreciable_basis, [cost, rate, 1.0])
    } else {
        prorated_stub
    };
    if period == 0 {
        return Ok(stub);
    }

    let first_period_basis = (depreciable_basis - stub).max(0.0);
    let amount_per_period = capped_positive_product(depreciable_basis, [cost, rate, 1.0]);
    let prior_amount = capped_positive_product(
        first_period_basis,
        [amount_per_period, (period - 1) as f64, 1.0],
    );
    let remaining = (first_period_basis - prior_amount).max(0.0);
    let result = amount_per_period.min(remaining);
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(result)
}

fn amordegrc_amount(
    cost: f64,
    salvage: f64,
    depreciable_basis: f64,
    rate: f64,
    period: i64,
    stub_fraction: f64,
) -> Result<f64, FormulaError> {
    let raw_life = 1.0 / rate;
    if !raw_life.is_finite() || raw_life <= 3.0 || (4.0..=5.0).contains(&raw_life) {
        return Err(FormulaError::Num);
    }
    let effective_life = raw_life.ceil();
    if !effective_life.is_finite() || effective_life > MAX_EXACT_DEPRECIATION_PERIOD {
        return Err(FormulaError::Num);
    }
    let coefficient = if (3.0..=4.0).contains(&effective_life) {
        1.5
    } else if (5.0..=6.0).contains(&effective_life) {
        2.0
    } else if effective_life > 6.0 {
        2.5
    } else {
        1.0
    };
    let effective_rate = rate * coefficient;
    if !effective_rate.is_finite() {
        return Err(FormulaError::Num);
    }
    if period as f64 > effective_life {
        return Ok(0.0);
    }

    let prorated_stub =
        capped_positive_product(depreciable_basis, [cost, effective_rate, stub_fraction]);
    let stub_unrounded = if prorated_stub == 0.0 {
        capped_positive_product(depreciable_basis, [cost, effective_rate, 1.0])
    } else {
        prorated_stub
    };
    let rounded_stub = if stub_unrounded >= depreciable_basis {
        depreciable_basis
    } else {
        stub_unrounded.round().min(depreciable_basis)
    };
    if period == 0 {
        return Ok(rounded_stub);
    }

    let mut remaining = cost - rounded_stub;
    let mut depreciation_rate = effective_rate;
    let mut requested_amount = 0.0;
    let schedule_life = effective_life + f64::from(prorated_stub > 0.0);
    for counted_period in 2..=(period + 1) {
        let calc_t = schedule_life - counted_period as f64;
        let mut amount = if calc_t == 2.0 {
            depreciation_rate = 1.0;
            remaining * 0.5
        } else {
            remaining * depreciation_rate
        };
        if !amount.is_finite() {
            return Err(FormulaError::Num);
        }
        if remaining < salvage {
            amount = amount.min((remaining - salvage).max(0.0));
        }
        amount = amount.round();
        if !amount.is_finite() {
            return Err(FormulaError::Num);
        }
        remaining -= amount;
        if !remaining.is_finite() {
            return Err(FormulaError::Num);
        }
        requested_amount = amount;
    }
    Ok(requested_amount)
}

const MAX_EXACT_DEPRECIATION_PERIOD: f64 = 9_007_199_254_740_991.0;

fn depreciation_period(value: f64) -> Result<i64, FormulaError> {
    if value.abs() > MAX_EXACT_DEPRECIATION_PERIOD {
        return Err(FormulaError::Num);
    }
    Ok(value.trunc() as i64)
}

fn db_rate(cost: f64, salvage: f64, life: i64) -> f64 {
    if salvage == 0.0 {
        return 1.0;
    }
    let ratio = salvage / cost;
    let log_ratio = if ratio > 0.5 {
        ((salvage - cost) / cost).ln_1p()
    } else {
        salvage.ln() - cost.ln()
    };
    let raw_rate = -(log_ratio / life as f64).exp_m1();
    round_to_precision(raw_rate, 3, "nearest").unwrap_or(raw_rate)
}

fn db_depreciation(
    cost: f64,
    salvage: f64,
    life: f64,
    period: f64,
    month: f64,
) -> Result<Value, FormulaError> {
    if cost <= 0.0 || salvage < 0.0 || salvage > cost {
        return Err(FormulaError::Num);
    }
    let life = depreciation_period(life)?;
    let period = depreciation_period(period)?;
    let month = depreciation_period(month)?;
    if life < 1 || period < 1 || period > life + 1 || !(1..=12).contains(&month) {
        return Err(FormulaError::Num);
    }

    let rate = db_rate(cost, salvage, life);
    let first = cost * rate * (month as f64 / 12.0);
    let remaining_after_first = cost - first;
    let result = if period == 1 {
        first
    } else if period == life + 1 {
        let remaining = remaining_after_first * (1.0 - rate).powf((life - 1) as f64);
        remaining * rate * ((12 - month) as f64 / 12.0)
    } else {
        let remaining = remaining_after_first * (1.0 - rate).powf((period - 2) as f64);
        remaining * rate
    };
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(Value::Number(result))
}

fn ddb_depreciation(
    cost: f64,
    salvage: f64,
    life: f64,
    period: f64,
    factor: f64,
) -> Result<Value, FormulaError> {
    if cost < 0.0 || salvage < 0.0 || salvage > cost || factor <= 0.0 {
        return Err(FormulaError::Num);
    }
    let life = depreciation_period(life)?;
    let period = depreciation_period(period)?;
    if life < 1 || period < 1 || period > life {
        return Err(FormulaError::Num);
    }

    let rate = factor / life as f64;
    let basis = cost - salvage;
    if period == 1 && rate >= 1.0 {
        return Ok(Value::Number(basis));
    }
    if rate == 0.0 {
        if cost == 0.0 {
            return Ok(Value::Number(0.0));
        }
        // A positive factor divided by a large life can underflow to zero
        // even when cost*factor/life is representable. Compute that amount
        // in log space; the omitted geometric decay is below binary64
        // precision throughout the accepted period range for this branch.
        let amount = (cost.ln() + factor.ln() - (life as f64).ln()).exp();
        let result = amount.min(basis);
        if !result.is_finite() {
            return Err(FormulaError::Num);
        }
        return Ok(Value::Number(result));
    }
    if rate >= 1.0 {
        return Ok(Value::Number(0.0));
    }
    let book = cost * (1.0 - rate).powf((period - 1) as f64);
    let available = (book - salvage).max(0.0);
    let result = (book * rate).min(available);
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(Value::Number(result))
}

fn vdb_switches_at(
    cost: f64,
    salvage: f64,
    life: f64,
    factor: f64,
    rate: f64,
    log_q: f64,
    period: i64,
) -> bool {
    let remaining_life = life - period as f64;
    if remaining_life <= 0.0 || cost <= salvage {
        return false;
    }
    if rate >= 1.0 {
        return period == 0 && life < 1.0;
    }

    let log_book = cost.ln() + period as f64 * log_q;
    if salvage > 0.0 && log_book <= salvage.ln() {
        return false;
    }
    if remaining_life < 1.0 {
        // The DDB amount is capped at remaining basis, while SLN spreads
        // that basis across a sub-period. The reference behavior switches.
        return true;
    }

    let log_available = if salvage == 0.0 {
        log_book
    } else {
        let delta = salvage.ln() - log_book;
        log_book + (-delta.exp_m1()).ln()
    };
    let log_ddb = log_book + factor.ln() - life.ln();
    let log_sln = log_available - remaining_life.ln();
    log_ddb < log_sln
}

fn vdb_switch_period(
    cost: f64,
    salvage: f64,
    life: f64,
    factor: f64,
    rate: f64,
    log_q: f64,
) -> Option<i64> {
    if cost <= salvage {
        return None;
    }
    let period_count = life.ceil() as i64;
    let last = period_count - 1;
    if !vdb_switches_at(cost, salvage, life, factor, rate, log_q, last) {
        return None;
    }
    let mut low = 0_i64;
    let mut high = last;
    while low < high {
        let middle = low + (high - low) / 2;
        if vdb_switches_at(cost, salvage, life, factor, rate, log_q, middle) {
            high = middle;
        } else {
            low = middle + 1;
        }
    }
    Some(low)
}

fn vdb_cap_period(cost: f64, salvage: f64, life: f64, rate: f64, log_q: f64) -> Option<i64> {
    if salvage <= 0.0 || cost <= salvage || rate == 0.0 {
        return None;
    }
    if rate >= 1.0 {
        return Some(0);
    }

    let period_count = life.ceil() as i64;
    let last = period_count - 1;
    let log_cost = cost.ln();
    let log_salvage = salvage.ln();
    let capped_after = |period: i64| log_cost + (period + 1) as f64 * log_q <= log_salvage;
    if !capped_after(last) {
        return None;
    }
    let mut low = 0_i64;
    let mut high = last;
    while low < high {
        let middle = low + (high - low) / 2;
        if capped_after(middle) {
            high = middle;
        } else {
            low = middle + 1;
        }
    }
    Some(low)
}

#[derive(Clone, Copy)]
struct VdbKernel {
    cost: f64,
    salvage: f64,
    basis: f64,
    factor: f64,
    life: f64,
    rate: f64,
    log_q: f64,
    cap_period: Option<i64>,
}

fn vdb_period_amount(kernel: &VdbKernel, period: i64) -> f64 {
    if kernel.basis <= 0.0 {
        return 0.0;
    }
    if kernel.rate >= 1.0 {
        return if period == 0 { kernel.basis } else { 0.0 };
    }
    if kernel.rate == 0.0 {
        let amount = (kernel.cost.ln() + kernel.factor.ln() - kernel.life.ln()).exp();
        let prior = amount * period as f64;
        let remaining = (kernel.basis - prior.min(kernel.basis)).max(0.0);
        return amount.min(remaining);
    }

    let log_book = kernel.cost.ln() + period as f64 * kernel.log_q;
    let book = log_book.exp();
    let available = (book - kernel.salvage).max(0.0);
    (book * kernel.rate).min(available)
}

fn vdb_geometric_sum(kernel: &VdbKernel, start: i64, count: i64) -> f64 {
    if count <= 0 {
        return 0.0;
    }
    let log_first_book = kernel.cost.ln() + start as f64 * kernel.log_q;
    let first_book = log_first_book.exp();
    let fraction_depreciated = -((count as f64 * kernel.log_q).exp_m1());
    (first_book * fraction_depreciated).max(0.0)
}

fn vdb_declining_sum(kernel: &VdbKernel, start: i64, count: i64) -> f64 {
    if count <= 0 || kernel.basis <= 0.0 {
        return 0.0;
    }
    if kernel.rate >= 1.0 {
        return if start == 0 { kernel.basis } else { 0.0 };
    }
    if kernel.rate == 0.0 {
        let amount = (kernel.cost.ln() + kernel.factor.ln() - kernel.life.ln()).exp();
        let prior = amount * start as f64;
        let already_depreciated = prior.min(kernel.basis);
        let available = (kernel.basis - already_depreciated).max(0.0);
        return (amount * count as f64).min(available);
    }

    let uncapped_count = kernel
        .cap_period
        .map_or(count, |cap| count.min((cap - start).max(0)));
    let mut total = vdb_geometric_sum(kernel, start, uncapped_count);
    if let Some(cap) = kernel.cap_period
        && start <= cap
        && cap < start + count
    {
        let log_cap_book = kernel.cost.ln() + cap as f64 * kernel.log_q;
        total += (log_cap_book.exp() - kernel.salvage).max(0.0);
    }
    total.clamp(0.0, kernel.basis)
}

fn vdb_declining_interval(kernel: &VdbKernel, start: f64, end: f64) -> f64 {
    let first_period = start.floor() as i64;
    let last_period = end.floor() as i64;
    if first_period == last_period {
        let amount = vdb_period_amount(kernel, first_period);
        return amount * (end - start);
    }

    let first_amount = vdb_period_amount(kernel, first_period);
    let mut total = first_amount * (first_period as f64 + 1.0 - start);
    let interior_start = first_period + 1;
    let interior_count = (last_period - interior_start).max(0);
    total += vdb_declining_sum(kernel, interior_start, interior_count);
    if end > last_period as f64 {
        let last_amount = vdb_period_amount(kernel, last_period);
        total += last_amount * (end - last_period as f64);
    }
    total.clamp(0.0, kernel.basis)
}

fn vdb_depreciation(
    cost: f64,
    salvage: f64,
    life: f64,
    start: f64,
    end: f64,
    factor: f64,
    no_switch: bool,
) -> Result<Value, FormulaError> {
    if [cost, salvage, life, start, end, factor]
        .iter()
        .any(|value| !value.is_finite())
    {
        return Err(FormulaError::Num);
    }
    if cost <= 0.0 || salvage < 0.0 || salvage > cost || life <= 0.0 || factor <= 0.0 {
        return Err(FormulaError::Num);
    }
    if life > MAX_EXACT_DEPRECIATION_PERIOD {
        return Err(FormulaError::Num);
    }
    if start < 0.0 || end < start || end > life {
        return Err(FormulaError::Num);
    }

    let basis = cost - salvage;
    if basis == 0.0 || start == end {
        return Ok(Value::Number(0.0));
    }

    let rate = if factor >= life { 1.0 } else { factor / life };
    let log_q = if rate < 1.0 { (-rate).ln_1p() } else { 0.0 };
    let cap_period = vdb_cap_period(cost, salvage, life, rate, log_q);
    let kernel = VdbKernel {
        cost,
        salvage,
        basis,
        factor,
        life,
        rate,
        log_q,
        cap_period,
    };
    let switch_period = if no_switch {
        None
    } else {
        vdb_switch_period(cost, salvage, life, factor, rate, log_q)
    };
    let result = if switch_period.is_none_or(|period| end <= period as f64) {
        vdb_declining_interval(&kernel, start, end)
    } else {
        let switch = switch_period.expect("checked above");
        let mut total = 0.0;
        if start < switch as f64 {
            total += vdb_declining_interval(&kernel, start, switch as f64);
        }
        let straight_start = start.max(switch as f64);
        let log_book = if rate < 1.0 {
            cost.ln() + switch as f64 * log_q
        } else {
            cost.ln()
        };
        let remaining_basis = (log_book.exp() - salvage).max(0.0);
        let remaining_life = life - switch as f64;
        total += remaining_basis * ((end - straight_start) / remaining_life);
        total.min(basis)
    };
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(Value::Number(result))
}

fn vdb_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("VDB", args, 5, 7)?;
    let raw_values =
        worksheet_functions::scalar_arguments_with_omitted(args, env, |index| index >= 5)?;

    let mut values = Vec::with_capacity(5);
    for value in raw_values.iter().take(5) {
        let number = to_number(value)?;
        if !number.is_finite() {
            return Err(FormulaError::Num);
        }
        values.push(number);
    }
    let factor = if args.len() < 6 || matches!(args[5], Expr::Missing) {
        2.0
    } else {
        let number = to_number(&raw_values[5])?;
        if !number.is_finite() {
            return Err(FormulaError::Num);
        }
        number
    };
    let no_switch = if args.len() < 7 || matches!(args[6], Expr::Missing) {
        false
    } else {
        if matches!(raw_values[6], Value::Number(number) if !number.is_finite()) {
            return Err(FormulaError::Num);
        }
        truthy(&raw_values[6])?
    };
    vdb_depreciation(
        values[0], values[1], values[2], values[3], values[4], factor, no_switch,
    )
}

fn coupon_integer(value: &Value) -> Result<i64, FormulaError> {
    let number = to_number(value)?;
    let truncated = number.trunc();
    if !number.is_finite() || truncated < i64::MIN as f64 || truncated > i64::MAX as f64 {
        return Err(FormulaError::Num);
    }
    Ok(truncated as i64)
}

fn coupon_schedule(
    settlement: i64,
    maturity: i64,
    frequency: i64,
) -> Result<CouponSchedule, FormulaError> {
    let (settlement_year, settlement_month, _) = coupon_serial_to_date(settlement)?;
    let (maturity_year, maturity_month, maturity_day) = coupon_serial_to_date(maturity)?;
    let period_months = 12 / frequency;
    let maturity_month_index = maturity_year as i64 * 12 + maturity_month as i64 - 1;
    let settlement_month_index = settlement_year as i64 * 12 + settlement_month as i64 - 1;
    let maturity_is_month_end = maturity_day == days_in_month(maturity_year, maturity_month);

    let coupon_date = |periods_back: i64| -> Result<i64, FormulaError> {
        let month_index = maturity_month_index - periods_back * period_months;
        let year = month_index.div_euclid(12) as i32;
        let month = month_index.rem_euclid(12) as i32 + 1;
        let last_day = days_in_month(year, month);
        let day = if maturity_is_month_end {
            last_day
        } else {
            maturity_day.min(last_day)
        };
        coupon_ymd_to_serial(year, month, day)
    };

    let mut periods_back =
        (maturity_month_index - settlement_month_index).div_euclid(period_months);
    if coupon_date(periods_back)? > settlement {
        periods_back += 1;
    }
    let previous = coupon_date(periods_back)?;
    Ok(CouponSchedule {
        previous,
        previous_strict: if previous == settlement {
            coupon_date(periods_back + 1)?
        } else {
            previous
        },
        next: coupon_date(periods_back - 1)?,
        coupons_remaining: periods_back,
    })
}

fn coupon_serial_to_date(serial: i64) -> Result<(i32, i32, i32), FormulaError> {
    if (0..=MAX_EXCEL_DATE_SERIAL).contains(&serial) {
        return serial_to_date(serial);
    }
    if serial == 60 {
        return Ok((1900, 2, 29));
    }
    let gregorian_offset = serial + i64::from(serial < 60);
    let (year, month, day) = civil_from_days(days_from_civil(1899, 12, 30) + gregorian_offset);
    Ok((year, month as i32, day as i32))
}

fn coupon_ymd_to_serial(year: i32, month: i32, day: i32) -> Result<i64, FormulaError> {
    if (year, month, day) == (1900, 2, 29) {
        return Ok(60);
    }
    if !(1..=days_in_month(year, month)).contains(&day) {
        return Err(FormulaError::Num);
    }
    let serial = days_from_civil(year, month as u32, day as u32)
        - days_from_civil(1899, 12, 30)
        - i64::from((year, month, day) < (1900, 3, 1));
    Ok(serial)
}

fn day_count_serial(value: &Value, invalid_date: FormulaError) -> Result<i64, FormulaError> {
    let serial = to_number(value)?;
    if !serial.is_finite() {
        return Err(invalid_date);
    }
    let day = serial.trunc();
    if day < 0.0 || day > MAX_EXCEL_DATE_SERIAL as f64 {
        return Err(invalid_date);
    }
    Ok(day as i64)
}

fn days_360_between(start: i64, end: i64, european: bool) -> i64 {
    let (mut start_year, mut start_month, mut start_day) =
        coupon_serial_to_date(start).expect("coupon date serial is representable");
    let (mut end_year, mut end_month, mut end_day) =
        coupon_serial_to_date(end).expect("coupon date serial is representable");
    let sign = if end < start { -1 } else { 1 };
    if sign < 0 {
        std::mem::swap(&mut start_year, &mut end_year);
        std::mem::swap(&mut start_month, &mut end_month);
        std::mem::swap(&mut start_day, &mut end_day);
    }

    if european {
        if start_day == 31 {
            start_day = 30;
        }
        if end_day == 31 {
            end_day = 30;
        }
    } else {
        let start_is_month_end = start_day == days_in_month(start_year, start_month);
        if start_day == 31 || (start_month == 2 && start_is_month_end) {
            start_day = 30;
        }

        let end_is_month_end = end_day == days_in_month(end_year, end_month);
        if end_is_month_end {
            if start_day < 30 {
                if end_month == 12 {
                    end_year += 1;
                    end_month = 1;
                } else {
                    end_month += 1;
                }
                end_day = 1;
            } else {
                end_day = 30;
            }
        }
    }

    sign * ((end_year as i64 - start_year as i64) * 360
        + (end_month as i64 - start_month as i64) * 30
        + end_day as i64
        - start_day as i64)
}

fn actual_actual_fraction(start: i64, end: i64) -> f64 {
    let sign = if end < start { -1.0 } else { 1.0 };
    let (mut cursor, finish) = if start <= end {
        (start, end)
    } else {
        (end, start)
    };
    let mut fraction = 0.0;
    while cursor < finish {
        let (year, _, _) =
            serial_to_date(cursor).expect("day_count_serial validates the start date serial");
        let year_length = if year == 1900 || is_gregorian_leap_year(year) {
            366.0
        } else {
            365.0
        };
        let next_year = if year == 1899 {
            1
        } else if year == 9999 {
            MAX_EXCEL_DATE_SERIAL + 1
        } else {
            excel_ymd_to_serial(year + 1, 1, 1)
                .expect("next calendar-year boundary is in Excel's serial range")
        };
        let segment_end = finish.min(next_year);
        fraction += (segment_end - cursor) as f64 / year_length;
        cursor = segment_end;
    }
    sign * fraction
}

fn is_gregorian_leap_year(year: i32) -> bool {
    year % 400 == 0 || (year % 4 == 0 && year % 100 != 0)
}

#[inline(never)]
fn let_call(args: &[Expr], env: &Environment<'_>) -> Result<CalcValue, FormulaError> {
    if args.len() < 3 || args.len() % 2 == 0 {
        return Err(FormulaError::Value);
    }
    let saved = env.let_bindings.borrow().clone();
    let result = (|| {
        let mut index = 0;
        while index + 1 < args.len() - 1 {
            let Expr::Ident(name) = &args[index] else {
                return Err(FormulaError::Value);
            };
            // Bind Excel errors as values so later pairs / the calculation can
            // catch them with IFERROR/IFNA (Microsoft LET stores intermediate
            // results, including errors). Match the IFERROR / array paths.
            let value = match eval(&args[index + 1], env) {
                Ok(value) => value,
                Err(error) if error.excel_code().is_some() => {
                    CalcValue::Scalar(Value::Error(error))
                }
                Err(error) => return Err(error),
            };
            env.let_bindings.borrow_mut().insert(name.clone(), value);
            index += 2;
        }
        eval(&args[args.len() - 1], env)
    })();
    *env.let_bindings.borrow_mut() = saved;
    result
}

fn selection_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<CalcValue, FormulaError> {
    match name {
        "IF" => {
            arity(name, args, 2, 3)?;
            let condition = truthy(&eval_scalar(&args[0], env)?)?;
            if condition {
                eval(&args[1], env).map(|value| retain_reference(&args[1], value))
            } else if args.len() == 3 {
                eval(&args[2], env).map(|value| retain_reference(&args[2], value))
            } else {
                Ok(scalar(Value::Bool(false)))
            }
        }
        "IFERROR" => {
            arity(name, args, 2, 2)?;
            let (chosen, value) = match eval(&args[0], env) {
                Ok(CalcValue::Scalar(Value::Error(error))) if error.excel_code().is_some() => {
                    (1, eval(&args[1], env)?)
                }
                Err(error) if error.excel_code().is_some() => (1, eval(&args[1], env)?),
                Err(error) => return Err(error),
                Ok(value) => (0, value),
            };
            let value = retain_reference(&args[chosen], value);
            // A blank result is an empty string in this evaluator's IFERROR
            // profile. That replacement is a direct value, not a reference.
            Ok(match value {
                CalcValue::Scalar(Value::Blank) | CalcValue::Referenced(Value::Blank)
                    if !env.primitive_value_profile =>
                {
                    scalar(Value::Text(String::new()))
                }
                value => value,
            })
        }
        "IFNA" => {
            arity(name, args, 2, 2)?;
            match eval(&args[0], env) {
                Ok(CalcValue::Scalar(Value::Error(FormulaError::NA))) | Err(FormulaError::NA) => {
                    eval(&args[1], env).map(|value| retain_reference(&args[1], value))
                }
                Ok(value) => Ok(retain_reference(&args[0], value)),
                Err(error) => Err(error),
            }
        }
        "IFS" => ifs_call(args, env),
        "SWITCH" => switch_call(args, env),
        _ => unreachable!("selection_call only handles selection functions"),
    }
}

fn ifs_call(args: &[Expr], env: &Environment<'_>) -> Result<CalcValue, FormulaError> {
    arity("IFS", args, 2, 254)?;
    let (pairs, remainder) = args.as_chunks::<2>();
    if !remainder.is_empty() {
        return Err(FormulaError::Value);
    }
    for pair in pairs {
        match eval_scalar(&pair[0], env)? {
            Value::Bool(true) => {
                return eval_selected_result(&pair[1], env)
                    .map(|value| retain_reference(&pair[1], value));
            }
            Value::Bool(false) => {}
            Value::Error(error) => return Err(error),
            _ => return Err(FormulaError::Value),
        }
    }
    Ok(scalar(Value::Error(FormulaError::NA)))
}

fn switch_call(args: &[Expr], env: &Environment<'_>) -> Result<CalcValue, FormulaError> {
    arity("SWITCH", args, 3, 254)?;
    let expression = eval_scalar(&args[0], env)?;
    let remaining = args.len() - 1;
    let has_default = remaining & 1 == 1;
    let pair_argument_count = remaining - usize::from(has_default);
    for offset in (0..pair_argument_count).step_by(2) {
        let match_value = eval_scalar(&args[1 + offset], env)?;
        if switch_equal(&expression, &match_value)? {
            return eval_selected_result(&args[2 + offset], env)
                .map(|value| retain_reference(&args[2 + offset], value));
        }
    }
    if has_default {
        let default = args.last().expect("default is the final argument");
        return eval_selected_result(default, env).map(|value| retain_reference(default, value));
    }
    Ok(scalar(Value::Error(FormulaError::NA)))
}

fn eval_selected_result(
    expression: &Expr,
    env: &Environment<'_>,
) -> Result<CalcValue, FormulaError> {
    if matches!(expression, Expr::Missing) {
        Ok(scalar(Value::Number(0.0)))
    } else {
        eval(expression, env)
    }
}

fn switch_equal(left: &Value, right: &Value) -> Result<bool, FormulaError> {
    propagate_value_error(left)?;
    propagate_value_error(right)?;
    match (left, right) {
        (Value::Bool(a), Value::Bool(b)) => Ok(a == b),
        (Value::Number(a), Value::Number(b)) => Ok(a == b),
        (Value::Text(a), Value::Text(b)) => Ok(if a.is_ascii() && b.is_ascii() {
            a.eq_ignore_ascii_case(b)
        } else {
            a == b
        }),
        (Value::Blank, Value::Blank) => Ok(true),
        _ => Ok(false),
    }
}

fn textsplit_call(args: &[Expr], env: &Environment<'_>) -> Result<CalcValue, FormulaError> {
    arity("TEXTSPLIT", args, 2, 6)?;

    let text_value = match args.first() {
        None | Some(Expr::Missing) => Value::Blank,
        Some(expression) => eval_scalar(expression, env)?,
    };
    propagate_value_error(&text_value)?;
    let text = to_text(&text_value)?;

    let col_delimiters = textsplit_delimiter_list(args, 1, env)?;
    let row_delimiters = textsplit_delimiter_list(args, 2, env)?;
    if col_delimiters.is_empty() && row_delimiters.is_empty() {
        return Err(FormulaError::Value);
    }

    let ignore_empty = match optional_scalar(args, 3, env)? {
        None => false,
        Some(value) => truthy(&value)?,
    };
    let match_mode = match optional_scalar(args, 4, env)? {
        None => 0,
        Some(value) => match to_number(&value)? {
            0.0 => 0,
            1.0 => 1,
            _ => return Err(FormulaError::Value),
        },
    };
    let pad = match args.get(5) {
        None | Some(Expr::Missing) => Value::Error(FormulaError::NA),
        Some(expression) => {
            // Evaluated Excel errors become pad *values* (same as EXPAND).
            match eval(expression, env) {
                Ok(CalcValue::Scalar(value) | CalcValue::Referenced(value)) => value,
                Ok(CalcValue::Range(_)) | Ok(CalcValue::Array(_)) => {
                    return Err(FormulaError::Value);
                }
                Err(error) if error.excel_code().is_some() => Value::Error(error),
                Err(error) => return Err(error),
            }
        }
    };

    let case_insensitive = match_mode == 1;
    let row_parts = if row_delimiters.is_empty() {
        vec![text.clone()]
    } else {
        textsplit_parts(&text, &row_delimiters, case_insensitive, ignore_empty)
    };

    let mut rows: Vec<Vec<Value>> = Vec::with_capacity(row_parts.len());
    for row_text in &row_parts {
        let cells = if col_delimiters.is_empty() {
            vec![row_text.clone()]
        } else {
            textsplit_parts(row_text, &col_delimiters, case_insensitive, ignore_empty)
        };
        rows.push(cells.into_iter().map(Value::Text).collect());
    }

    if rows.is_empty() || rows.iter().all(|row| row.is_empty()) {
        return Err(FormulaError::Calc);
    }
    let width = rows.iter().map(Vec::len).max().unwrap_or(0);
    if width == 0 {
        return Err(FormulaError::Calc);
    }
    if rows.len().saturating_mul(width) > MAX_ARRAY_CELLS {
        return Err(FormulaError::Num);
    }
    for row in &mut rows {
        while row.len() < width {
            row.push(pad.clone());
        }
    }
    ArrayValue::new(rows).map(CalcValue::Array)
}

fn textsplit_delimiter_list(
    args: &[Expr],
    index: usize,
    env: &Environment<'_>,
) -> Result<Vec<String>, FormulaError> {
    match args.get(index) {
        None | Some(Expr::Missing) => Ok(Vec::new()),
        Some(expression) => {
            let value = eval(expression, env)?;
            let items: Vec<Value> = match value {
                CalcValue::Scalar(Value::Error(error))
                | CalcValue::Referenced(Value::Error(error)) => return Err(error),
                CalcValue::Scalar(value) | CalcValue::Referenced(value) => vec![value],
                CalcValue::Array(array) => array
                    .rows()
                    .iter()
                    .flat_map(|row| row.iter().cloned())
                    .collect(),
                CalcValue::Range(rows) => rows.into_iter().flatten().collect(),
            };
            if items.is_empty() {
                return Err(FormulaError::Value);
            }
            let mut delimiters = Vec::with_capacity(items.len());
            for item in items {
                propagate_value_error(&item)?;
                let text = to_text(&item)?;
                if text.is_empty() {
                    return Err(FormulaError::Value);
                }
                delimiters.push(text);
            }
            Ok(delimiters)
        }
    }
}

fn textsplit_parts(
    text: &str,
    delimiters: &[String],
    case_insensitive: bool,
    ignore_empty: bool,
) -> Vec<String> {
    let chars: Vec<char> = text.chars().collect();
    let mut parts: Vec<String> = Vec::new();
    let mut cursor = 0usize;
    loop {
        match textsplit_next_delimiter(text, cursor, delimiters, case_insensitive) {
            None => {
                parts.push(chars[cursor..].iter().collect());
                break;
            }
            Some((start, end)) => {
                parts.push(chars[cursor..start].iter().collect());
                cursor = end;
            }
        }
    }
    if ignore_empty {
        parts.into_iter().filter(|part| !part.is_empty()).collect()
    } else {
        parts
    }
}

fn textsplit_next_delimiter(
    text: &str,
    cursor: usize,
    delimiters: &[String],
    case_insensitive: bool,
) -> Option<(usize, usize)> {
    let mut best: Option<(usize, usize)> = None;
    for delimiter in delimiters {
        for (start, end) in text_delimiter_matches(text, delimiter, case_insensitive) {
            if start < cursor {
                continue;
            }
            if best.is_none_or(|(best_start, _)| start < best_start) {
                best = Some((start, end));
            }
            break;
        }
    }
    best
}

fn text_extract(name: &str, args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity(name, args, 2, 6)?;
    // An omitted text or delimiter argument is blank, which converts to empty
    // text (catalog empty_text / empty_delimiter profiles). A missing optional
    // later argument stays optional; only these two required slots use blank.
    let text_value = match &args[0] {
        Expr::Missing => Value::Blank,
        expression => eval_scalar(expression, env)?,
    };
    let delimiter_value = match &args[1] {
        Expr::Missing => Value::Blank,
        expression => eval_scalar(expression, env)?,
    };
    propagate_value_error(&text_value)?;
    propagate_value_error(&delimiter_value)?;
    let text = to_text(&text_value)?;
    let delimiter = to_text(&delimiter_value)?;

    let instance_value = optional_scalar(args, 2, env)?;
    let instance = match instance_value {
        None => 1.0,
        Some(value) => to_number(&value)?,
    };
    if !instance.is_finite() || instance.fract() != 0.0 || instance == 0.0 {
        return Err(FormulaError::Value);
    }

    let match_mode_value = optional_scalar(args, 3, env)?;
    let match_mode = match match_mode_value {
        None => 0,
        Some(value) => match to_number(&value)? {
            0.0 => 0,
            1.0 => 1,
            _ => return Err(FormulaError::Value),
        },
    };
    let match_end_value = optional_scalar(args, 4, env)?;
    let match_end = match match_end_value {
        None => false,
        Some(value) => match to_number(&value)? {
            0.0 => false,
            1.0 => true,
            _ => return Err(FormulaError::Value),
        },
    };

    let text_chars: Vec<char> = text.chars().collect();
    if text_chars.is_empty() {
        return Ok(Value::Text(String::new()));
    }
    if instance.abs() > text_chars.len() as f64 {
        return Err(FormulaError::Value);
    }

    if delimiter.is_empty() {
        if instance.abs() != 1.0 {
            return text_extract_fallback(args, env);
        }
        return Ok(Value::Text(match (name, instance.is_sign_positive()) {
            ("TEXTBEFORE", true) | ("TEXTAFTER", false) => String::new(),
            _ => text,
        }));
    }

    let mut matches = text_delimiter_matches(&text, &delimiter, match_mode == 1);
    if match_end && !matches.iter().any(|(_, end)| *end == text_chars.len()) {
        matches.push((text_chars.len(), text_chars.len()));
    }
    let occurrence = instance.abs() as usize;
    let match_index = if instance > 0.0 {
        occurrence.checked_sub(1)
    } else {
        matches.len().checked_sub(occurrence)
    };
    let Some((start, end)) = match_index.and_then(|index| matches.get(index)).copied() else {
        return text_extract_fallback(args, env);
    };
    let result = if name == "TEXTBEFORE" {
        text_chars[..start].iter().collect()
    } else {
        text_chars[end..].iter().collect()
    };
    Ok(Value::Text(result))
}

fn optional_scalar(
    args: &[Expr],
    index: usize,
    env: &Environment<'_>,
) -> Result<Option<Value>, FormulaError> {
    match args.get(index) {
        None | Some(Expr::Missing) => Ok(None),
        Some(expression) => Ok(Some(eval_scalar(expression, env)?)),
    }
}

fn text_extract_fallback(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    match args.get(5) {
        None | Some(Expr::Missing) => Ok(Value::Error(FormulaError::NA)),
        Some(expression) => eval_scalar(expression, env),
    }
}

fn text_delimiter_matches(
    text: &str,
    delimiter: &str,
    case_insensitive: bool,
) -> Vec<(usize, usize)> {
    let source_chars: Vec<char> = text.chars().collect();
    let delimiter_chars: Vec<char> = if case_insensitive {
        excel_casefold(delimiter).chars().collect()
    } else {
        delimiter.chars().collect()
    };
    if !case_insensitive {
        let mut matches = Vec::new();
        let mut start = 0;
        while start + delimiter_chars.len() <= source_chars.len() {
            if source_chars[start..].starts_with(&delimiter_chars) {
                let end = start + delimiter_chars.len();
                matches.push((start, end));
                start = end;
            } else {
                start += 1;
            }
        }
        return matches;
    }

    let mut folded_chars = Vec::new();
    let mut source_starts = Vec::new();
    let mut source_ends = Vec::new();
    for (source_index, character) in source_chars.iter().enumerate() {
        let folded: Vec<char> = excel_casefold(&character.to_string()).chars().collect();
        folded_chars.extend(folded.iter().copied());
        source_starts.extend(std::iter::repeat_n(source_index, folded.len()));
        source_ends.extend(std::iter::repeat_n(source_index + 1, folded.len()));
    }
    let mut matches = Vec::new();
    let mut cursor = 0;
    while cursor + delimiter_chars.len() <= folded_chars.len() {
        if folded_chars[cursor..].starts_with(&delimiter_chars) {
            let folded_end = cursor + delimiter_chars.len();
            let starts_at_boundary =
                cursor == 0 || source_starts[cursor] != source_starts[cursor - 1];
            let ends_at_boundary = folded_end == source_starts.len()
                || source_starts[folded_end - 1] != source_starts[folded_end];
            if starts_at_boundary && ends_at_boundary {
                matches.push((source_starts[cursor], source_ends[folded_end - 1]));
                cursor = folded_end;
            } else {
                cursor += 1;
            }
        } else {
            cursor += 1;
        }
    }
    matches
}

fn arity(name: &str, args: &[Expr], min: usize, max: usize) -> Result<(), FormulaError> {
    if args.len() < min || args.len() > max {
        Err(FormulaError::Value)
    } else {
        let _ = name;
        Ok(())
    }
}

fn range_origin(expr: &Expr, sheet_name: &str) -> Option<(String, String, String)> {
    match expr {
        Expr::Range(sheet, start, end) => {
            let sheet = if sheet.is_empty() {
                sheet_name
            } else {
                sheet.as_str()
            };
            let (c1, r1) = decode_ref(start).ok()?;
            let (c2, r2) = decode_ref(end).ok()?;
            Some((
                sheet.to_ascii_lowercase(),
                encode_ref(c1.min(c2), r1.min(r2)),
                encode_ref(c1.max(c2), r1.max(r2)),
            ))
        }
        _ => None,
    }
}

#[inline(never)]
fn xlookup_family(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<CalcValue, FormulaError> {
    let (min, max) = if name == "XLOOKUP" { (3, 6) } else { (2, 4) };
    arity(name, args, min, max)?;

    // Microsoft documents lookup_value as optionally omittable: an empty
    // first argument searches for a blank cell in lookup_array.
    let lookup = if matches!(args.first(), Some(Expr::Missing)) {
        Value::Blank
    } else {
        eval_scalar(&args[0], env)?
    };
    propagate_value_error(&lookup)?;
    let lookup_grid = as_grid(eval(&args[1], env)?)?;
    let lookup_rows = lookup_grid.len();
    let lookup_cols = lookup_grid[0].len();
    let lookup_values = grid_as_lookup_vector(&lookup_grid)?;

    let (return_grid, return_is_reference) = if name == "XLOOKUP" {
        let evaluated = eval(&args[2], env)?;
        // A range, a cell, INDEX, or a value that already came from a reference
        // makes a scalar hit a reference. A multi-cell return is an ArrayValue.
        let is_reference = returns_reference(&args[2])
            || matches!(evaluated, CalcValue::Range(_) | CalcValue::Referenced(_));
        let grid = as_grid(evaluated)?;
        xlookup_check_return_shape(&grid, lookup_rows, lookup_cols)?;
        (Some(grid), is_reference)
    } else {
        (None, false)
    };

    let (match_index, search_index) = if name == "XLOOKUP" { (4, 5) } else { (2, 3) };
    let match_mode = match args.get(match_index) {
        None | Some(Expr::Missing) => 0,
        Some(expression) => mode_argument(name, "match_mode", expression, env)?,
    };
    if !matches!(match_mode, -1..=2) {
        return Err(FormulaError::Value);
    }
    let search_mode = match args.get(search_index) {
        None | Some(Expr::Missing) => 1,
        Some(expression) => mode_argument(name, "search_mode", expression, env)?,
    };
    if matches!(search_mode, 2 | -2) {
        return Err(FormulaError::Unsupported(format!(
            "{name} binary search_mode is unsupported"
        )));
    }
    if !matches!(search_mode, 1 | -1) {
        return Err(FormulaError::Value);
    }

    let found = xlookup_match_index(
        &lookup,
        &lookup_values,
        match_mode,
        search_mode,
        env,
        &args[1],
    )?;

    if let Some(index) = found {
        return if name == "XMATCH" {
            Ok(scalar(Value::Number((index + 1) as f64)))
        } else {
            let grid = return_grid.expect("XLOOKUP return array was validated");
            xlookup_take_return(&grid, lookup_rows, lookup_cols, index, return_is_reference)
        };
    }

    if name == "XLOOKUP"
        && let Some(argument) = args.get(3)
        && !matches!(argument, Expr::Missing)
    {
        // The fallback keeps its own provenance. A scalar literal stays a
        // direct value; a cell or INDEX fallback stays a reference.
        return match eval(argument, env)? {
            CalcValue::Referenced(value) => {
                propagate_value_error(&value)?;
                Ok(CalcValue::Referenced(value))
            }
            CalcValue::Scalar(value) => {
                propagate_value_error(&value)?;
                Ok(retain_reference(argument, scalar(value)))
            }
            CalcValue::Range(_) | CalcValue::Array(_) => Err(FormulaError::Value),
        };
    }
    Err(FormulaError::NA)
}

fn xlookup_match_index(
    lookup: &Value,
    lookup_values: &[Value],
    match_mode: i32,
    search_mode: i32,
    env: &Environment<'_>,
    lookup_expr: &Expr,
) -> Result<Option<usize>, FormulaError> {
    if match_mode == 0 {
        let mut indexed_resolved = false;
        let mut found = None;
        if let (Some(caches), Some((sheet, start, end))) =
            (env.lookup_caches, range_origin(lookup_expr, env.sheet_name))
            && let Some(indexed) = caches.exact_position(
                &sheet,
                &start,
                &end,
                "",
                lookup_values,
                lookup,
                search_mode == -1,
            )
        {
            indexed_resolved = true;
            match indexed {
                Ok(index) => found = Some(index),
                Err(FormulaError::NA) => {}
                Err(error) => return Err(error),
            }
        }
        if !indexed_resolved {
            let indices: Box<dyn Iterator<Item = usize>> = if search_mode == 1 {
                Box::new(0..lookup_values.len())
            } else {
                Box::new((0..lookup_values.len()).rev())
            };
            for index in indices {
                let candidate = &lookup_values[index];
                if let Value::Error(error) = candidate {
                    return Err(error.clone());
                }
                let matches = match (lookup, candidate) {
                    (Value::Blank, Value::Blank) => true,
                    (Value::Number(_), Value::Number(_))
                    | (Value::Text(_), Value::Text(_))
                    | (Value::Bool(_), Value::Bool(_)) => compare(candidate, lookup)? == 0,
                    _ => false,
                };
                if matches {
                    found = Some(index);
                    break;
                }
            }
        }
        return Ok(found);
    }
    if match_mode == 2 {
        let mut wildcard_pattern = None;
        let indices: Box<dyn Iterator<Item = usize>> = if search_mode == 1 {
            Box::new(0..lookup_values.len())
        } else {
            Box::new((0..lookup_values.len()).rev())
        };
        for index in indices {
            let candidate = &lookup_values[index];
            if let Value::Error(error) = candidate {
                return Err(error.clone());
            }
            if exact_lookup_equal(
                candidate,
                lookup,
                &mut wildcard_pattern,
                &env.wildcard_work_remaining,
            )? {
                return Ok(Some(index));
            }
        }
        return Ok(None);
    }
    // Approximate: next larger (1) or next smaller (-1). Ties follow search_mode.
    // Error cells and mixed types are skipped (Workbook Forge profile).
    let mut best_index = None;
    let mut best_value: Option<&Value> = None;
    for (index, candidate) in lookup_values.iter().enumerate() {
        if matches!(candidate, Value::Error(_)) {
            continue;
        }
        let order = match compare(candidate, lookup) {
            Ok(order) => order,
            Err(FormulaError::Value) => continue,
            Err(error) => return Err(error),
        };
        if match_mode == 1 {
            if order < 0 {
                continue;
            }
            match best_value {
                None => {
                    best_index = Some(index);
                    best_value = Some(candidate);
                }
                Some(best) => match compare(candidate, best)? {
                    x if x < 0 => {
                        best_index = Some(index);
                        best_value = Some(candidate);
                    }
                    0 if search_mode == -1 => best_index = Some(index),
                    0 if search_mode == 1 => {
                        best_index = Some(best_index.unwrap().min(index));
                    }
                    _ => {}
                },
            }
        } else if order <= 0 {
            match best_value {
                None => {
                    best_index = Some(index);
                    best_value = Some(candidate);
                }
                Some(best) => match compare(candidate, best)? {
                    x if x > 0 => {
                        best_index = Some(index);
                        best_value = Some(candidate);
                    }
                    0 if search_mode == -1 => best_index = Some(index),
                    0 if search_mode == 1 => {
                        best_index = Some(best_index.unwrap().min(index));
                    }
                    _ => {}
                },
            }
        }
    }
    Ok(best_index)
}

fn xlookup_check_return_shape(
    return_grid: &[Vec<Value>],
    lookup_rows: usize,
    lookup_cols: usize,
) -> Result<(), FormulaError> {
    let return_rows = return_grid.len();
    let return_cols = return_grid[0].len();
    let lookup_len = if lookup_rows == 1 {
        lookup_cols
    } else if lookup_cols == 1 {
        lookup_rows
    } else {
        return Err(FormulaError::Value);
    };
    if return_rows == 1 || return_cols == 1 {
        let flat_len = if return_rows == 1 {
            return_cols
        } else {
            return_rows
        };
        return if flat_len == lookup_len {
            Ok(())
        } else {
            Err(FormulaError::Value)
        };
    }
    if lookup_cols == 1 && return_rows == lookup_rows {
        return Ok(());
    }
    if lookup_rows == 1 && return_cols == lookup_cols {
        return Ok(());
    }
    Err(FormulaError::Value)
}

fn xlookup_take_return(
    return_grid: &[Vec<Value>],
    lookup_rows: usize,
    lookup_cols: usize,
    index: usize,
    return_is_reference: bool,
) -> Result<CalcValue, FormulaError> {
    let return_rows = return_grid.len();
    let return_cols = return_grid[0].len();
    // Shape already validated by xlookup_check_return_shape.
    if return_rows == 1 || return_cols == 1 {
        let flat: Vec<Value> = if return_rows == 1 {
            return_grid[0].clone()
        } else {
            return_grid.iter().map(|row| row[0].clone()).collect()
        };
        let value = flat[index].clone();
        propagate_value_error(&value)?;
        return Ok(if return_is_reference {
            CalcValue::Referenced(value)
        } else {
            scalar(value)
        });
    }
    if lookup_cols == 1 && return_rows == lookup_rows {
        let row = return_grid[index].clone();
        if row.len() == 1 {
            let value = row.into_iter().next().unwrap();
            propagate_value_error(&value)?;
            return Ok(if return_is_reference {
                CalcValue::Referenced(value)
            } else {
                scalar(value)
            });
        }
        for value in &row {
            propagate_value_error(value)?;
        }
        return Ok(CalcValue::Array(ArrayValue::new(vec![row])?));
    }
    if lookup_rows == 1 && return_cols == lookup_cols {
        let column: Vec<Value> = return_grid.iter().map(|row| row[index].clone()).collect();
        if column.len() == 1 {
            let value = column.into_iter().next().unwrap();
            propagate_value_error(&value)?;
            return Ok(if return_is_reference {
                CalcValue::Referenced(value)
            } else {
                scalar(value)
            });
        }
        for value in &column {
            propagate_value_error(value)?;
        }
        return Ok(CalcValue::Array(ArrayValue::new(
            column.into_iter().map(|value| vec![value]).collect(),
        )?));
    }
    Err(FormulaError::Value)
}

fn as_grid(value: CalcValue) -> Result<Vec<Vec<Value>>, FormulaError> {
    let rows = match value {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => return Ok(vec![vec![value]]),
        CalcValue::Range(rows) | CalcValue::Array(ArrayValue { rows, .. }) => rows,
    };
    if rows.is_empty() || rows.iter().any(|row| row.is_empty()) {
        return Err(FormulaError::Value);
    }
    let width = rows[0].len();
    if rows.iter().any(|row| row.len() != width) {
        return Err(FormulaError::Value);
    }
    Ok(rows)
}

fn grid_as_lookup_vector(rows: &[Vec<Value>]) -> Result<Vec<Value>, FormulaError> {
    // Microsoft's XLOOKUP page: lookup_array is a one-dimensional array or range.
    if rows.len() == 1 {
        return Ok(rows[0].clone());
    }
    if rows.iter().all(|row| row.len() == 1) {
        return Ok(rows.iter().map(|row| row[0].clone()).collect());
    }
    Err(FormulaError::Value)
}

fn mode_argument(
    function: &str,
    argument: &str,
    expression: &Expr,
    env: &Environment<'_>,
) -> Result<i32, FormulaError> {
    let value = eval_scalar(expression, env)?;
    propagate_value_error(&value)?;
    let number = to_number(&value)?;
    if !number.is_finite()
        || number.fract() != 0.0
        || number < i32::MIN as f64
        || number > i32::MAX as f64
    {
        return Err(FormulaError::Value);
    }
    let _ = (function, argument);
    Ok(number as i32)
}
fn one(_name: &str, flat: &[Value]) -> Result<Value, FormulaError> {
    flat.first().cloned().ok_or(FormulaError::Value)
}
fn propagate_value_error(value: &Value) -> Result<(), FormulaError> {
    if let Value::Error(error) = value {
        Err(error.clone())
    } else {
        Ok(())
    }
}
fn is_excel_value_error(error: &FormulaError) -> bool {
    matches!(
        error,
        FormulaError::Value
            | FormulaError::Div0
            | FormulaError::Ref
            | FormulaError::Name
            | FormulaError::Num
            | FormulaError::NA
    )
}
fn error_predicate_matches(name: &str, error: &FormulaError) -> bool {
    match name {
        "ISERROR" => error.excel_code().is_some(),
        "ISERR" => error.excel_code().is_some() && !matches!(error, FormulaError::NA),
        "ISNA" => matches!(error, FormulaError::NA),
        _ => false,
    }
}

fn type_code(value: &Value) -> f64 {
    // Microsoft TYPE: number 1, text 2, logical 4, error 16, array 64.
    // Blank returns 1 as a Workbook Forge profile; Microsoft's table omits blank.
    match value {
        Value::Error(_) => 16.0,
        Value::Bool(_) => 4.0,
        Value::Text(_) => 2.0,
        Value::Number(_) | Value::Blank => 1.0,
    }
}

fn error_type_code(error: &FormulaError) -> Result<Value, FormulaError> {
    // Microsoft ERROR.TYPE codes. #CALC! and #SPILL! are not on that table, so
    // they follow the documented "anything else" row and return #N/A.
    let code = match error {
        FormulaError::Null => 1.0,
        FormulaError::Div0 => 2.0,
        FormulaError::Value => 3.0,
        FormulaError::Ref => 4.0,
        FormulaError::Name => 5.0,
        FormulaError::Num => 6.0,
        FormulaError::NA => 7.0,
        _ => return Err(FormulaError::NA),
    };
    Ok(Value::Number(code))
}

fn n_value(value: &Value) -> f64 {
    // Microsoft N: number unchanged, TRUE→1, FALSE→0, anything else→0.
    match value {
        Value::Bool(true) => 1.0,
        Value::Bool(false) => 0.0,
        Value::Number(number) => *number,
        _ => 0.0,
    }
}
fn excel_casefold(text: &str) -> String {
    text.chars()
        .flat_map(|ch| match ch {
            'ß' | 'ẞ' => "ss".chars().collect::<Vec<_>>(),
            'ς' => vec!['σ'],
            _ => ch.to_lowercase().collect(),
        })
        .collect()
}
fn flatten(v: CalcValue) -> Vec<Value> {
    match v {
        CalcValue::Scalar(v) | CalcValue::Referenced(v) => vec![v],
        CalcValue::Range(rows) => rows.into_iter().flatten().collect(),
        CalcValue::Array(array) => array.rows.into_iter().flatten().collect(),
    }
}

#[derive(Clone)]
struct CriteriaGrid {
    rows: usize,
    columns: usize,
    cells: Vec<Value>,
    /// Worksheet corners when this grid came from `Expr::Range`.
    origin: Option<(String, String, String)>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum CriteriaOperator {
    Equal,
    NotEqual,
    Less,
    LessEqual,
    Greater,
    GreaterEqual,
}

#[derive(Clone)]
struct Criteria {
    operator: CriteriaOperator,
    operand: Value,
    wildcard_pattern: Option<WildcardPattern>,
}

/// The error codes both engines can hold in a cell. Criterion text spelling
/// one of them selects cells holding that error.
fn error_from_excel_code(code: &str) -> Option<FormulaError> {
    Some(match code.to_ascii_uppercase().as_str() {
        "#VALUE!" => FormulaError::Value,
        "#DIV/0!" => FormulaError::Div0,
        "#REF!" => FormulaError::Ref,
        "#NAME?" => FormulaError::Name,
        "#NUM!" => FormulaError::Num,
        "#N/A" => FormulaError::NA,
        "#CALC!" => FormulaError::Calc,
        "#NULL!" => FormulaError::Null,
        "#SPILL!" => FormulaError::Spill,
        _ => return None,
    })
}

fn criteria_function(
    name: &str,
    args: &[Expr],
    values: &[CalcValue],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let sheet = env.sheet_name;
    let wildcard_work_remaining = &env.wildcard_work_remaining;
    // Each range and its criterion are read in argument order, so the first
    // failing argument decides the error, as in the Python engine.
    let (criteria_ranges, parsed_criteria, result_range) = match name {
        "COUNTIF" => {
            arity(name, args, 2, 2)?;
            (
                vec![criteria_grid(&values[0], &args[0], sheet)?],
                vec![parse_criteria(&values[1])?],
                None,
            )
        }
        "SUMIF" | "AVERAGEIF" => {
            arity(name, args, 2, 3)?;
            let criteria = criteria_grid(&values[0], &args[0], sheet)?;
            let criterion = parse_criteria(&values[1])?;
            let result = if values.len() == 3 {
                criteria_grid(&values[2], &args[2], sheet)?
            } else {
                criteria.clone()
            };
            ensure_same_shape(&criteria, &result)?;
            (vec![criteria], vec![criterion], Some(result))
        }
        "COUNTIFS" => {
            arity(name, args, 2, 254)?;
            if !args.len().is_multiple_of(2) {
                return Err(FormulaError::Value);
            }
            let mut ranges = Vec::new();
            let mut criteria = Vec::new();
            for i in (0..values.len()).step_by(2) {
                let range = criteria_grid(&values[i], &args[i], sheet)?;
                criteria.push(parse_criteria(&values[i + 1])?);
                if let Some(first) = ranges.first() {
                    ensure_same_shape(first, &range)?;
                }
                ranges.push(range);
            }
            (ranges, criteria, None)
        }
        "SUMIFS" | "AVERAGEIFS" => {
            arity(name, args, 3, 255)?;
            if args.len().is_multiple_of(2) {
                return Err(FormulaError::Value);
            }
            let result = criteria_grid(&values[0], &args[0], sheet)?;
            let mut ranges = Vec::new();
            let mut criteria = Vec::new();
            for i in (1..values.len()).step_by(2) {
                let range = criteria_grid(&values[i], &args[i], sheet)?;
                criteria.push(parse_criteria(&values[i + 1])?);
                if let Some(first) = ranges.first() {
                    ensure_same_shape(first, &range)?;
                }
                ensure_same_shape(&result, &range)?;
                ranges.push(range);
            }
            (ranges, criteria, Some(result))
        }
        "MINIFS" | "MAXIFS" => {
            arity(name, args, 3, 255)?;
            if args.len().is_multiple_of(2) {
                return Err(FormulaError::Value);
            }
            let result = criteria_grid(&values[0], &args[0], sheet)?;
            let mut ranges = Vec::new();
            let mut criteria = Vec::new();
            for i in (1..values.len()).step_by(2) {
                let range = criteria_grid(&values[i], &args[i], sheet)?;
                criteria.push(parse_criteria(&values[i + 1])?);
                if let Some(first) = ranges.first() {
                    ensure_same_shape(first, &range)?;
                }
                ensure_same_shape(&result, &range)?;
                ranges.push(range);
            }
            (ranges, criteria, Some(result))
        }
        _ => unreachable!(),
    };

    let base = &criteria_ranges[0];
    for range in criteria_ranges.iter().skip(1) {
        ensure_same_shape(base, range)?;
    }

    let positions = equality_candidate_positions(&criteria_ranges, &parsed_criteria, env);
    let mut count = 0usize;
    let mut sum = 0.0;
    let mut numeric_count = 0usize;
    let mut minimum = f64::INFINITY;
    let mut maximum = f64::NEG_INFINITY;
    let full: Vec<usize> = (0..base.cells.len()).collect();
    let iter = positions.as_ref().unwrap_or(&full);
    for &index in iter {
        let mut matches = true;
        for (range, criterion) in criteria_ranges.iter().zip(parsed_criteria.iter()) {
            if !criterion_matches(&range.cells[index], criterion, wildcard_work_remaining)? {
                matches = false;
                break;
            }
        }
        if !matches {
            continue;
        }
        if name.starts_with("COUNT") {
            count += 1;
            continue;
        }
        let value = &result_range.as_ref().ok_or(FormulaError::Value)?.cells[index];
        match value {
            Value::Number(number) => {
                sum += number;
                numeric_count += 1;
                minimum = minimum.min(*number);
                maximum = maximum.max(*number);
            }
            Value::Bool(value) if name.starts_with("SUM") || name == "AVERAGEIFS" => {
                sum += if *value { 1.0 } else { 0.0 };
                if name == "AVERAGEIFS" {
                    numeric_count += 1;
                }
            }
            Value::Error(error) => return Err(error.clone()),
            _ => {}
        }
    }
    match name {
        "COUNTIF" | "COUNTIFS" => Ok(Value::Number(count as f64)),
        "SUMIF" | "SUMIFS" => Ok(Value::Number(sum)),
        "AVERAGEIF" | "AVERAGEIFS" if numeric_count == 0 => Err(FormulaError::Div0),
        "AVERAGEIF" | "AVERAGEIFS" => Ok(Value::Number(sum / numeric_count as f64)),
        "MINIFS" if numeric_count == 0 => Ok(Value::Number(0.0)),
        "MINIFS" => Ok(Value::Number(minimum)),
        "MAXIFS" if numeric_count == 0 => Ok(Value::Number(0.0)),
        "MAXIFS" => Ok(Value::Number(maximum)),
        _ => unreachable!(),
    }
}

fn equality_candidate_positions(
    ranges: &[CriteriaGrid],
    criteria: &[Criteria],
    env: &Environment<'_>,
) -> Option<Vec<usize>> {
    let caches = env.lookup_caches?;
    let mut best: Option<Vec<usize>> = None;
    for (range, criterion) in ranges.iter().zip(criteria.iter()) {
        if criterion.operator != CriteriaOperator::Equal
            || criterion.wildcard_pattern.is_some()
            || matches!(criterion.operand, Value::Error(_))
        {
            continue;
        }
        let blank_operand = matches!(criterion.operand, Value::Blank)
            || matches!(&criterion.operand, Value::Text(text) if text.is_empty());
        if blank_operand {
            continue;
        }
        let key = lookup_index::index_key(&criterion.operand)?;
        let (sheet, start, end) = range.origin.as_ref()?;
        let hits = caches.equality_hits(sheet, start, end, &range.cells)?;
        let positions = hits.get(&key).cloned().unwrap_or_default();
        if best
            .as_ref()
            .is_none_or(|current| positions.len() < current.len())
        {
            best = Some(positions);
        }
    }
    best
}

fn criteria_grid(
    value: &CalcValue,
    expression: &Expr,
    sheet_name: &str,
) -> Result<CriteriaGrid, FormulaError> {
    let origin = range_origin(expression, sheet_name);
    let rows = match value {
        CalcValue::Range(rows) => rows,
        CalcValue::Array(_) => return Err(FormulaError::Value),
        CalcValue::Scalar(_) => {
            return match (value, expression) {
                // A cell named where a range belongs is a one-cell criteria
                // range, including when that cell holds an error (matched
                // against the criterion rather than returned as the call).
                (CalcValue::Scalar(value), Expr::Ref(_, _)) => Ok(CriteriaGrid {
                    rows: 1,
                    columns: 1,
                    cells: vec![value.clone()],
                    origin: None,
                }),
                // A computed error where a range belongs is returned, as an
                // error in any other argument is. INDEX/OFFSET that select an
                // error cell evaluate to that error before criteria wrapping
                // (Python `_as_range` propagates ErrorValue the same way).
                (CalcValue::Scalar(Value::Error(error)), _) => Err(error.clone()),
                // INDEX or OFFSET that select a non-error cell are a one-cell
                // criteria range (Microsoft INDEX reference form; Python
                // `_as_range` wraps those scalars). Typed literals stay
                // `#VALUE!`.
                (CalcValue::Scalar(value), expr) if returns_reference(expr) => Ok(CriteriaGrid {
                    rows: 1,
                    columns: 1,
                    cells: vec![value.clone()],
                    origin: None,
                }),
                _ => Err(FormulaError::Value),
            };
        }
        CalcValue::Referenced(value) => {
            return Ok(CriteriaGrid {
                rows: 1,
                columns: 1,
                cells: vec![value.clone()],
                origin: None,
            });
        }
    };
    if rows.is_empty() || rows[0].is_empty() || rows.iter().any(|row| row.len() != rows[0].len()) {
        return Err(FormulaError::Value);
    }
    let row_count = rows.len();
    let column_count = rows[0].len();
    Ok(CriteriaGrid {
        rows: row_count,
        columns: column_count,
        cells: rows.iter().flatten().cloned().collect(),
        origin,
    })
}

fn ensure_same_shape(a: &CriteriaGrid, b: &CriteriaGrid) -> Result<(), FormulaError> {
    if a.rows == b.rows && a.columns == b.columns {
        Ok(())
    } else {
        Err(FormulaError::Value)
    }
}

fn parse_criteria(value: &CalcValue) -> Result<Criteria, FormulaError> {
    let value = match value {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => value,
        CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
    };
    if let Value::Error(error) = value {
        // An error as the criterion selects cells holding that error; it is
        // not a failure of the call.
        return Ok(Criteria {
            operator: CriteriaOperator::Equal,
            operand: Value::Error(error.clone()),
            wildcard_pattern: None,
        });
    }
    let (operator, operand) = match value {
        Value::Text(text) => {
            let (operator, rest) = if let Some(rest) = text.strip_prefix("<=") {
                (CriteriaOperator::LessEqual, rest)
            } else if let Some(rest) = text.strip_prefix(">=") {
                (CriteriaOperator::GreaterEqual, rest)
            } else if let Some(rest) = text.strip_prefix("<>") {
                (CriteriaOperator::NotEqual, rest)
            } else if let Some(rest) = text.strip_prefix('=') {
                (CriteriaOperator::Equal, rest)
            } else if let Some(rest) = text.strip_prefix('<') {
                (CriteriaOperator::Less, rest)
            } else if let Some(rest) = text.strip_prefix('>') {
                (CriteriaOperator::Greater, rest)
            } else {
                (CriteriaOperator::Equal, text.as_str())
            };
            if rest.is_empty()
                && !matches!(
                    operator,
                    CriteriaOperator::Equal | CriteriaOperator::NotEqual
                )
            {
                return Err(FormulaError::Value);
            }
            if let Some(error) = error_from_excel_code(rest) {
                // Checked before wildcards so that the ? in #NAME? is not a
                // pattern.
                return Ok(Criteria {
                    operator,
                    operand: Value::Error(error),
                    wildcard_pattern: None,
                });
            }
            let mut escaped = false;
            let mut has_wildcard = false;
            for ch in rest.chars() {
                if escaped {
                    escaped = false;
                } else if ch == '~' {
                    escaped = true;
                } else if matches!(ch, '*' | '?') {
                    has_wildcard = true;
                }
            }
            if has_wildcard
                && !matches!(
                    operator,
                    CriteriaOperator::Equal | CriteriaOperator::NotEqual
                )
            {
                return Err(FormulaError::Value);
            }
            // The operand takes the type its text spells, as the Python
            // engine does: TRUE and FALSE are logical, numeric text is a
            // number, and anything else stays text. A cell then compares
            // only against an operand of its own type.
            let operand = match rest.to_ascii_uppercase().as_str() {
                "TRUE" => Value::Bool(true),
                "FALSE" => Value::Bool(false),
                _ => match rest.trim().parse::<f64>() {
                    Ok(number) if !has_wildcard => Value::Number(number),
                    _ => Value::Text(rest.to_string()),
                },
            };
            (operator, operand)
        }
        scalar => (CriteriaOperator::Equal, scalar.clone()),
    };
    let wildcard_pattern = match &operand {
        Value::Text(pattern) if pattern.contains(['*', '?', '~']) => {
            Some(WildcardPattern::new(pattern)?)
        }
        _ => None,
    };
    Ok(Criteria {
        operator,
        operand,
        wildcard_pattern,
    })
}

fn criterion_matches(
    candidate: &Value,
    criteria: &Criteria,
    wildcard_work_remaining: &Cell<usize>,
) -> Result<bool, FormulaError> {
    use std::cmp::Ordering;
    let negated = criteria.operator == CriteriaOperator::NotEqual;
    if let Value::Error(error) = candidate {
        // An error cell never propagates out of a criteria range. It equals
        // an error criterion with the same code and nothing else; errors have
        // no order, so relational operators never select them.
        return Ok(match (&criteria.operand, criteria.operator) {
            (Value::Error(expected), CriteriaOperator::Equal) => expected == error,
            (Value::Error(expected), CriteriaOperator::NotEqual) => expected != error,
            (Value::Error(_), _) => false,
            _ => negated,
        });
    }
    let blank_operand = matches!(criteria.operand, Value::Blank)
        || matches!(&criteria.operand, Value::Text(text) if text.is_empty());
    if blank_operand
        && matches!(
            criteria.operator,
            CriteriaOperator::Equal | CriteriaOperator::NotEqual
        )
    {
        let is_blank = matches!(candidate, Value::Blank)
            || matches!(candidate, Value::Text(text) if text.is_empty());
        return Ok(is_blank != negated);
    }
    if matches!(criteria.operand, Value::Error(_)) {
        return Ok(negated);
    }
    if let Some(pattern) = &criteria.wildcard_pattern {
        let matched = match candidate {
            Value::Text(text) => wildcard_match(pattern, text, wildcard_work_remaining)?,
            _ => false,
        };
        return Ok(matched != negated);
    }
    // A cell compares only against an operand of its own type; any other
    // cell is unequal, so <> selects it and every other operator skips it.
    let ordering = match (candidate, &criteria.operand) {
        (Value::Text(text), Value::Text(expected)) => {
            text.to_lowercase().cmp(&expected.to_lowercase())
        }
        (Value::Bool(value), Value::Bool(expected)) => value.cmp(expected),
        (Value::Number(number), Value::Number(expected)) => match number.partial_cmp(expected) {
            Some(ordering) => ordering,
            None => return Ok(negated),
        },
        _ => return Ok(negated),
    };
    Ok(match criteria.operator {
        CriteriaOperator::Equal => ordering == Ordering::Equal,
        CriteriaOperator::NotEqual => ordering != Ordering::Equal,
        CriteriaOperator::Less => ordering == Ordering::Less,
        CriteriaOperator::LessEqual => ordering != Ordering::Greater,
        CriteriaOperator::Greater => ordering == Ordering::Greater,
        CriteriaOperator::GreaterEqual => ordering != Ordering::Less,
    })
}

#[derive(Clone)]
enum WildcardToken {
    AnyMany,
    AnyOne,
    Literal(String),
}

#[derive(Clone)]
struct WildcardPattern {
    tokens: Vec<WildcardToken>,
}

impl WildcardPattern {
    fn new(pattern: &str) -> Result<Self, FormulaError> {
        if pattern
            .encode_utf16()
            .take(MAX_TEXT_LENGTH_UNITS + 1)
            .count()
            > MAX_TEXT_LENGTH_UNITS
        {
            return Err(FormulaError::Value);
        }
        let mut tokens = Vec::new();
        let mut chars = pattern.chars();
        while let Some(ch) = chars.next() {
            match ch {
                '~' => {
                    let literal = chars.next().unwrap_or('~');
                    tokens.push(WildcardToken::Literal(literal.to_lowercase().collect()));
                }
                '*' => {
                    if !matches!(tokens.last(), Some(WildcardToken::AnyMany)) {
                        tokens.push(WildcardToken::AnyMany);
                    }
                }
                '?' => {
                    tokens.push(WildcardToken::AnyOne);
                }
                literal => tokens.push(WildcardToken::Literal(literal.to_lowercase().collect())),
            }
        }
        Ok(Self { tokens })
    }
}

fn wildcard_match(
    pattern: &WildcardPattern,
    text: &str,
    wildcard_work_remaining: &Cell<usize>,
) -> Result<bool, FormulaError> {
    if text.len() > MAX_WILDCARD_WORK {
        return Err(FormulaError::Value);
    }
    let width = text.chars().count();
    let has_wildcard = pattern
        .tokens
        .iter()
        .any(|token| matches!(token, WildcardToken::AnyMany | WildcardToken::AnyOne));

    if !has_wildcard {
        let cost = pattern.tokens.len().saturating_add(width);
        if cost > wildcard_work_remaining.get() {
            return Err(FormulaError::Value);
        }
        wildcard_work_remaining.set(wildcard_work_remaining.get() - cost);
        return Ok(pattern.tokens.len() == width
            && pattern.tokens.iter().zip(text.chars()).all(|(token, character)| {
                matches!(token, WildcardToken::Literal(expected) if expected.chars().eq(character.to_lowercase()))
            }));
    }

    let cost = pattern
        .tokens
        .len()
        .saturating_add(1)
        .saturating_mul(width.saturating_add(1));
    if cost > wildcard_work_remaining.get() {
        return Err(FormulaError::Value);
    }
    wildcard_work_remaining.set(wildcard_work_remaining.get() - cost);

    let characters: Vec<char> = text.chars().collect();
    let mut previous = vec![false; width + 1];
    previous[0] = true;
    for token in &pattern.tokens {
        let mut current = vec![false; width + 1];
        match token {
            WildcardToken::AnyMany => {
                current[0] = previous[0];
                for offset in 1..=width {
                    current[offset] = previous[offset] || current[offset - 1];
                }
            }
            WildcardToken::AnyOne => {
                current[1..].copy_from_slice(&previous[..width]);
            }
            WildcardToken::Literal(expected) => {
                for offset in 1..=width {
                    current[offset] = previous[offset - 1]
                        && expected.chars().eq(characters[offset - 1].to_lowercase());
                }
            }
        }
        previous = current;
    }
    Ok(previous[width])
}

/// Earliest character offset in `text` where `pattern` matches a prefix of
/// the rest of the text.
fn wildcard_search(
    pattern: &WildcardPattern,
    text: &str,
    wildcard_work_remaining: &Cell<usize>,
) -> Result<Option<usize>, FormulaError> {
    if text.len() > MAX_WILDCARD_WORK {
        return Err(FormulaError::Value);
    }
    let characters: Vec<char> = text.chars().collect();
    let width = characters.len();
    let cost = pattern
        .tokens
        .len()
        .saturating_add(1)
        .saturating_mul(width.saturating_add(1));
    if cost > wildcard_work_remaining.get() {
        return Err(FormulaError::Value);
    }
    wildcard_work_remaining.set(wildcard_work_remaining.get() - cost);

    // previous[offset] is the earliest start whose match of the tokens so far
    // ends at offset.
    let mut previous: Vec<Option<usize>> = (0..=width).map(Some).collect();
    for token in &pattern.tokens {
        let mut current: Vec<Option<usize>> = vec![None; width + 1];
        match token {
            WildcardToken::AnyMany => {
                current[0] = previous[0];
                for offset in 1..=width {
                    current[offset] = match (previous[offset], current[offset - 1]) {
                        (Some(a), Some(b)) => Some(a.min(b)),
                        (a, b) => a.or(b),
                    };
                }
            }
            WildcardToken::AnyOne => {
                current[1..].copy_from_slice(&previous[..width]);
            }
            WildcardToken::Literal(expected) => {
                for offset in 1..=width {
                    if expected.chars().eq(characters[offset - 1].to_lowercase()) {
                        current[offset] = previous[offset - 1];
                    }
                }
            }
        }
        previous = current;
    }
    Ok(previous.into_iter().flatten().min())
}

fn match_fn(
    args: &[Expr],
    values: &[CalcValue],
    name: &str,
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 2, 3)?;
    // A computed array is accepted only as lookup_array. One in another
    // argument stays #VALUE!, which is what every computed array returned
    // before lookup_array was accepted.
    if matches!(values.first(), Some(CalcValue::Array(_)))
        || matches!(values.get(2), Some(CalcValue::Array(_)))
    {
        return Err(FormulaError::Value);
    }
    let lookup = flatten(values[0].clone())
        .into_iter()
        .next()
        .ok_or(FormulaError::Value)?;
    propagate_value_error(&lookup)?;
    // lookup_array is a vector: one row or one column. A computed array
    // already had that limit. A range has it too. An error value in
    // match_type is returned before either shape is refused, as an error in
    // lookup_value already is.
    let two_dimensional = match &values[1] {
        CalcValue::Array(array) => array.row_count() != 1 && array.column_count() != 1,
        CalcValue::Range(rows) => rows.len() != 1 && rows.first().is_none_or(|row| row.len() != 1),
        _ => false,
    };
    if two_dimensional {
        if let Some(
            CalcValue::Scalar(Value::Error(error)) | CalcValue::Referenced(Value::Error(error)),
        ) = values.get(2)
        {
            return Err(error.clone());
        }
        return Err(FormulaError::Value);
    }
    let list = flatten(values[1].clone());
    let match_type = if values.len() > 2 {
        to_number(&flatten(values[2].clone())[0])? as i32
    } else {
        1
    };
    let found = if match_type == 0 {
        let mut found = None;
        let mut indexed_resolved = false;
        if let (Some(caches), Some((sheet, start, end))) =
            (env.lookup_caches, range_origin(&args[1], env.sheet_name))
            && let Some(indexed) =
                caches.exact_position(&sheet, &start, &end, "", &list, &lookup, false)
        {
            indexed_resolved = true;
            match indexed {
                Ok(index) => found = Some(index),
                Err(FormulaError::NA) => {}
                Err(error) => return Err(error),
            }
        }
        if !indexed_resolved {
            let mut wildcard_pattern = None;
            for (index, candidate) in list.iter().enumerate() {
                if exact_lookup_equal(
                    candidate,
                    &lookup,
                    &mut wildcard_pattern,
                    &env.wildcard_work_remaining,
                )? {
                    found = Some(index);
                    break;
                }
            }
        }
        found
    } else if match_type == 1 || match_type == -1 {
        // Microsoft: type 1 needs ascending order, type -1 descending. Scan
        // left to right and stop at the first out-of-order value (Python and
        // the MATCH page's #N/A example on an ascending range with -1). Taking
        // the last qualifying value without that stop disagrees on unsorted
        // and wrong-order ranges.
        approximate_match_index(&list, &lookup, match_type == 1)?
    } else {
        return Err(FormulaError::Value);
    };
    found
        .map(|i| Value::Number((i + 1) as f64))
        .ok_or(FormulaError::NA)
}

/// Approximate MATCH/VLOOKUP position: last in-order qualifying index.
///
/// `ascending` is MATCH type 1 / VLOOKUP TRUE (largest value ≤ lookup).
/// `!ascending` is MATCH type -1 (smallest value ≥ lookup). Error cells and
/// other-type values are skipped; the first same-type value that breaks the
/// required order ends the scan.
fn approximate_match_index(
    list: &[Value],
    lookup: &Value,
    ascending: bool,
) -> Result<Option<usize>, FormulaError> {
    let mut candidate = None;
    for (index, value) in list.iter().enumerate() {
        if matches!(value, Value::Error(_)) {
            continue;
        }
        match compare(value, lookup) {
            Ok(order) => {
                let qualifies = if ascending { order <= 0 } else { order >= 0 };
                if qualifies {
                    candidate = Some(index);
                } else {
                    break;
                }
            }
            Err(FormulaError::Value) => continue,
            Err(error) => return Err(error),
        }
    }
    Ok(candidate)
}

fn index_fn(args: &[Expr], values: &[CalcValue], name: &str) -> Result<CalcValue, FormulaError> {
    arity(name, args, 2, 4)?;
    // row_num, column_num and area_num are single values. A computed array
    // in any of them is #VALUE!. An error value in those arguments is
    // returned first, in argument order, including when another of them is
    // a computed array. A range used as a position is left for the numeric
    // read below.
    let mut computed_array_position = false;
    for (index, value) in values.iter().enumerate().skip(1) {
        if matches!(args.get(index), Some(Expr::Missing)) {
            continue;
        }
        match value {
            CalcValue::Scalar(Value::Error(error)) | CalcValue::Referenced(Value::Error(error)) => {
                return Err(error.clone());
            }
            CalcValue::Array(_) => computed_array_position = true,
            _ => {}
        }
    }
    if computed_array_position {
        return Err(FormulaError::Value);
    }
    if values.len() == 4 && !matches!(args.get(3), Some(Expr::Missing)) {
        let area = to_number(&flatten(values[3].clone())[0])?;
        if !area.is_finite() || area.fract() != 0.0 || area < 0.0 {
            return Err(FormulaError::Value);
        }
        if area == 0.0 {
            return Err(FormulaError::Unsupported(
                "INDEX area_num=0 can return an array, which this scalar evaluator does not support".into(),
            ));
        }
        if area != 1.0 {
            return Err(FormulaError::Ref);
        }
    }
    let (rows, from_array) = match &values[0] {
        CalcValue::Range(rows) => (rows.clone(), false),
        CalcValue::Array(array) => (array.rows.clone(), true),
        CalcValue::Scalar(v) | CalcValue::Referenced(v) => (vec![vec![v.clone()]], false),
    };
    let position = |value: &CalcValue| -> Result<usize, FormulaError> {
        let number = to_number(&flatten(value.clone())[0])?;
        if !number.is_finite() || number < 0.0 {
            return Err(FormulaError::Value);
        }
        Ok(number.trunc() as usize)
    };
    let height = rows.len();
    let width = rows.first().map_or(0, Vec::len);
    // Microsoft: row_num is optional for a one-row reference, written
    // INDEX(reference,,column_num) or INDEX(reference,column_num), and
    // column_num is optional for a one-column reference. Omitting both
    // returns the area. With one row and no column_num, the single position
    // is the column, so INDEX(A1:C1,2) is B1 and INDEX({1,2},2) is 2, as in
    // Excel.
    let row_omitted = matches!(args.get(1), Some(Expr::Missing));
    let col_absent = values.len() < 3;
    let col_omitted = !col_absent && matches!(args.get(2), Some(Expr::Missing));
    if row_omitted && (col_absent || col_omitted) {
        return Ok(match &values[0] {
            CalcValue::Range(_) => CalcValue::Range(rows),
            other => other.clone(),
        });
    }
    let row = if row_omitted {
        if height != 1 {
            return Err(FormulaError::Value);
        }
        1
    } else {
        position(&values[1])?
    };
    let (row, col) = if col_absent && height == 1 {
        (1, row)
    } else if col_absent {
        (row, 1)
    } else if col_omitted {
        if width != 1 {
            return Err(FormulaError::Value);
        }
        (row, 1)
    } else {
        (row, position(&values[2])?)
    };
    if row > height || col > width {
        return Err(FormulaError::Ref);
    }
    // Microsoft: row_num 0 returns the whole column and column_num 0 the
    // whole row; both 0 return the whole reference.
    if row == 0 || col == 0 {
        let picked: Vec<Vec<Value>> = rows
            .into_iter()
            .enumerate()
            .filter(|(index, _)| row == 0 || *index == row - 1)
            .map(|(_, cells)| {
                cells
                    .into_iter()
                    .enumerate()
                    .filter(|(index, _)| col == 0 || *index == col - 1)
                    .map(|(_, value)| value)
                    .collect()
            })
            .collect();
        if from_array {
            return Ok(CalcValue::Array(ArrayValue::new(picked)?));
        }
        return Ok(CalcValue::Range(picked));
    }
    rows.get(row - 1)
        .and_then(|r| r.get(col - 1))
        .cloned()
        .map(CalcValue::Scalar)
        .ok_or(FormulaError::Ref)
}

fn vlookup_fn(
    args: &[Expr],
    values: &[CalcValue],
    name: &str,
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 3, 4)?;
    // A computed array is accepted only as table_array.
    if matches!(values.first(), Some(CalcValue::Array(_)))
        || matches!(values.get(2), Some(CalcValue::Array(_)))
        || matches!(values.get(3), Some(CalcValue::Array(_)))
    {
        return Err(FormulaError::Value);
    }
    let lookup = flatten(values[0].clone())
        .into_iter()
        .next()
        .ok_or(FormulaError::Value)?;
    propagate_value_error(&lookup)?;
    let table = match &values[1] {
        CalcValue::Range(rows) => rows.clone(),
        CalcValue::Array(array) => array.rows.clone(),
        CalcValue::Scalar(v) | CalcValue::Referenced(v) => vec![vec![v.clone()]],
    };
    let col_number = to_whole_number(&flatten(values[2].clone())[0])?;
    if col_number < 1 {
        return Err(FormulaError::Value);
    }
    let col = col_number as usize;
    let exact = values.len() == 4 && !truthy(&flatten(values[3].clone())[0])?;
    let found = if exact {
        let mut found = None;
        let mut indexed_resolved = false;
        let first_column: Vec<Value> = table
            .iter()
            .map(|row| row.first().cloned().unwrap_or(Value::Blank))
            .collect();
        if let (Some(caches), Some((sheet, start, end))) =
            (env.lookup_caches, range_origin(&args[1], env.sheet_name))
            && let Some(indexed) =
                caches.exact_position(&sheet, &start, &end, "col0", &first_column, &lookup, false)
        {
            indexed_resolved = true;
            match indexed {
                Ok(index) => found = Some(index),
                Err(FormulaError::NA) => {}
                Err(error) => return Err(error),
            }
        }
        if !indexed_resolved {
            let mut wildcard_pattern = None;
            for (index, row) in table.iter().enumerate() {
                if let Some(candidate) = row.first()
                    && exact_lookup_equal(
                        candidate,
                        &lookup,
                        &mut wildcard_pattern,
                        &env.wildcard_work_remaining,
                    )?
                {
                    found = Some(index);
                    break;
                }
            }
        }
        found
    } else {
        // Same ascending scan-and-break as MATCH type 1 (Microsoft VLOOKUP
        // approximate requires an ascending first column).
        let first_column: Vec<Value> = table
            .iter()
            .map(|row| row.first().cloned().unwrap_or(Value::Blank))
            .collect();
        approximate_match_index(&first_column, &lookup, true)?
    }
    .ok_or(FormulaError::NA)?;
    table
        .get(found)
        .and_then(|row| row.get(col - 1))
        .cloned()
        .ok_or(FormulaError::Ref)
}

fn exact_lookup_equal(
    candidate: &Value,
    lookup: &Value,
    wildcard_pattern: &mut Option<Option<WildcardPattern>>,
    wildcard_work_remaining: &Cell<usize>,
) -> Result<bool, FormulaError> {
    propagate_value_error(candidate)?;
    propagate_value_error(lookup)?;
    match (candidate, lookup) {
        // Same as XLOOKUP exact match: blanks equal blanks, never empty text.
        (Value::Blank, Value::Blank) => Ok(true),
        (Value::Text(candidate), Value::Text(pattern)) => {
            if wildcard_pattern.is_none() {
                let compiled = if pattern.chars().any(|ch| matches!(ch, '*' | '?' | '~')) {
                    Some(WildcardPattern::new(pattern)?)
                } else {
                    None
                };
                *wildcard_pattern = Some(compiled);
            }
            match wildcard_pattern.as_ref().and_then(Option::as_ref) {
                Some(compiled) => wildcard_match(compiled, candidate, wildcard_work_remaining),
                None => Ok(candidate.to_lowercase() == pattern.to_lowercase()),
            }
        }
        _ => match compare(candidate, lookup) {
            Ok(ordering) => Ok(ordering == 0),
            Err(FormulaError::Value) => Ok(false),
            Err(error) => Err(error),
        },
    }
}

// Excel's 1900 date system is used for DATE/DAY/YEAR. Serial 60 is exposed as
// the historical fictitious 1900-02-29 even though Gregorian date arithmetic
// cannot represent that calendar date.
fn date_value(mut year: i32, month: i32, day: i32) -> Result<Value, FormulaError> {
    if !(0..=9999).contains(&year) {
        return Err(FormulaError::Num);
    }
    if year < 1900 {
        year += 1900;
    }
    let month0 = month.checked_sub(1).ok_or(FormulaError::Num)?;
    year = year
        .checked_add(month0.div_euclid(12))
        .ok_or(FormulaError::Num)?;
    let month = month0.rem_euclid(12) + 1;
    if !(1..=9999).contains(&year) {
        return Err(FormulaError::Num);
    }
    // Serial 0 is 1899-12-31 (the day before Microsoft's serial 1 =
    // 1900-01-01). The Dec-30 epoch difference is one high for every date
    // before March 1900, including month-zero rolls into December 1899;
    // from March 1900 the fictitious leap day has been inserted.
    let mut serial_month_first =
        days_from_civil(year, month as u32, 1) - days_from_civil(1899, 12, 30);
    if (year, month) < (1900, 3) {
        serial_month_first -= 1;
    }
    let serial = serial_month_first + day as i64 - 1;
    if !(0..=MAX_EXCEL_DATE_SERIAL).contains(&serial) {
        return Err(FormulaError::Num);
    }
    Ok(Value::Number(serial as f64))
}
fn serial_to_date(serial: i64) -> Result<(i32, i32, i32), FormulaError> {
    if !(0..=MAX_EXCEL_DATE_SERIAL).contains(&serial) {
        return Err(FormulaError::Num);
    }
    if serial == 60 {
        return Ok((1900, 2, 29));
    }
    let gregorian_offset = serial + i64::from(serial < 60);
    let (y, m, d) = civil_from_days(days_from_civil(1899, 12, 30) + gregorian_offset);
    Ok((y, m as i32, d as i32))
}
fn excel_serial_ymd(serial: f64) -> Result<(i32, i32, i32), FormulaError> {
    if !serial.is_finite() {
        return Err(FormulaError::Num);
    }
    let day = serial.floor();
    if day < 0.0 || day > MAX_EXCEL_DATE_SERIAL as f64 {
        return Err(FormulaError::Num);
    }
    serial_to_date(day as i64)
}
fn excel_weekday_sunday_zero(serial_day: i64) -> i32 {
    (serial_day - 1).rem_euclid(7) as i32
}
fn excel_day_of_year(serial_day: i64, year: i32, month: i32, day: i32) -> i32 {
    if year == 1900 {
        // Preserve serial 60 as the fictional leap day in the year sequence.
        return serial_day as i32;
    }
    (days_from_civil(year, month as u32, day as u32) - days_from_civil(year, 1, 1) + 1) as i32
}
fn excel_jan1_sunday_zero(year: i32) -> i32 {
    if year == 1900 {
        return 0; // Serial 1, under Excel's historical weekday sequence.
    }
    if year >= 1901 {
        let serial = days_from_civil(year, 1, 1) - days_from_civil(1899, 12, 31) + 1;
        return (serial - 1).rem_euclid(7) as i32;
    }
    (days_from_civil(year, 1, 1) + 4).rem_euclid(7) as i32
}
fn excel_iso_weeks_in_year(year: i32) -> i32 {
    let jan1_monday_zero = (excel_jan1_sunday_zero(year) + 6).rem_euclid(7);
    let leap_year = year == 1900 || year % 400 == 0 || (year % 4 == 0 && year % 100 != 0);
    if jan1_monday_zero == 3 || (jan1_monday_zero == 2 && leap_year) {
        53
    } else {
        52
    }
}
fn excel_iso_week_number(year: i32, day_of_year: i32, weekday_sunday_zero: i32) -> i32 {
    let weekday_monday_zero = (weekday_sunday_zero + 6).rem_euclid(7);
    let week = (day_of_year - weekday_monday_zero + 9).div_euclid(7);
    if week < 1 {
        return excel_iso_weeks_in_year(year - 1);
    }
    if week > excel_iso_weeks_in_year(year) {
        return 1;
    }
    week
}
const STANDARD_WEEKEND_MASK: [bool; 7] = [false, false, false, false, false, true, true];

fn workday_date_serial(value: &Value, international: bool) -> Result<i64, FormulaError> {
    let serial = to_number(value)?;
    if !serial.is_finite() {
        return Err(FormulaError::Num);
    }
    let day = serial.floor();
    if day < 0.0 || day > MAX_EXCEL_DATE_SERIAL as f64 {
        return Err(if international {
            FormulaError::Num
        } else {
            FormulaError::Value
        });
    }
    Ok(day as i64)
}
fn is_nonworking_day(serial_day: i64, weekend: &[bool; 7]) -> bool {
    let monday_first_weekday = (excel_weekday_sunday_zero(serial_day) + 6).rem_euclid(7) as usize;
    weekend[monday_first_weekday]
}
fn weekend_mask(value: &Value) -> Result<[bool; 7], FormulaError> {
    if let Value::Text(text) = value {
        let characters = text.chars().collect::<Vec<_>>();
        if characters.len() != 7
            || characters
                .iter()
                .any(|character| !matches!(character, '0' | '1'))
        {
            return Err(FormulaError::Value);
        }
        let mut mask = [false; 7];
        for (index, character) in characters.iter().enumerate() {
            mask[index] = *character == '1';
        }
        return Ok(mask);
    }
    let code = to_number(value)?;
    if !code.is_finite() || code.fract() != 0.0 || !(1.0..=17.0).contains(&code) {
        return Err(FormulaError::Num);
    }
    let code = code as i64;
    let mut mask = [false; 7];
    if (1..=7).contains(&code) {
        let first_day = (code - 3).rem_euclid(7) as usize;
        mask[first_day] = true;
        mask[(first_day + 1) % 7] = true;
        return Ok(mask);
    }
    if (11..=17).contains(&code) {
        mask[(code - 12).rem_euclid(7) as usize] = true;
        return Ok(mask);
    }
    Err(FormulaError::Num)
}
fn workday_holidays_from_value(
    evaluated: CalcValue,
    international: bool,
) -> Result<HashSet<i64>, FormulaError> {
    let (values, is_range) = match evaluated {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => (vec![value], false),
        CalcValue::Range(rows) => (rows.into_iter().flatten().collect(), true),
        // An array constant is a list of values, not a cell range, so text in
        // it is not the ignored text cell of a holiday range.
        CalcValue::Array(array) => (array.rows.into_iter().flatten().collect(), false),
    };
    let mut holidays = HashSet::new();
    for value in values {
        if matches!(value, Value::Blank) || matches!(&value, Value::Text(text) if text.is_empty()) {
            continue;
        }
        // Text cells in a referenced holidays range are treated as non-date cells.
        if is_range && matches!(value, Value::Text(_)) {
            continue;
        }
        holidays.insert(workday_date_serial(&value, international)?);
    }
    Ok(holidays)
}
fn business_days_in_range(
    first_day: i64,
    last_day: i64,
    holidays: &[i64],
    weekend: &[bool; 7],
) -> i64 {
    if first_day > last_day {
        return 0;
    }
    let length = last_day - first_day + 1;
    let full_weeks = length / 7;
    let remainder = length % 7;
    let workdays_per_week = 7 - weekend.iter().filter(|is_weekend| **is_weekend).count() as i64;
    let mut count = full_weeks * workdays_per_week;
    let first_remainder_day = first_day + full_weeks * 7;
    for offset in 0..remainder {
        if !is_nonworking_day(first_remainder_day + offset, weekend) {
            count += 1;
        }
    }
    let first_holiday = holidays.partition_point(|holiday| *holiday < first_day);
    let after_last_holiday = holidays.partition_point(|holiday| *holiday <= last_day);
    count - (after_last_holiday - first_holiday) as i64
}
fn weekday_holidays(holidays: &HashSet<i64>, weekend: &[bool; 7]) -> Vec<i64> {
    let mut days = holidays
        .iter()
        .copied()
        .filter(|holiday| !is_nonworking_day(*holiday, weekend))
        .collect::<Vec<_>>();
    days.sort_unstable();
    days
}
fn networkdays_count(
    start_day: i64,
    end_day: i64,
    holidays: &HashSet<i64>,
    weekend: &[bool; 7],
) -> i64 {
    let (first_day, last_day, direction) = if start_day <= end_day {
        (start_day, end_day, 1)
    } else {
        (end_day, start_day, -1)
    };
    direction
        * business_days_in_range(
            first_day,
            last_day,
            &weekday_holidays(holidays, weekend),
            weekend,
        )
}
fn workday_result(
    start_day: i64,
    offset: i64,
    holidays: &HashSet<i64>,
    weekend: &[bool; 7],
) -> Result<i64, FormulaError> {
    if offset == 0 {
        return Ok(start_day);
    }
    let direction = if offset > 0 { 1 } else { -1 };
    let maximum_distance = if direction > 0 {
        MAX_EXCEL_DATE_SERIAL - start_day
    } else {
        start_day
    };
    if maximum_distance == 0 {
        return Err(FormulaError::Num);
    }
    let holiday_days = weekday_holidays(holidays, weekend);
    let count_at_distance = |distance: i64| {
        if direction > 0 {
            business_days_in_range(start_day + 1, start_day + distance, &holiday_days, weekend)
        } else {
            business_days_in_range(start_day - distance, start_day - 1, &holiday_days, weekend)
        }
    };
    let target = offset.unsigned_abs() as i64;
    if count_at_distance(maximum_distance) < target {
        return Err(FormulaError::Num);
    }
    let mut low = 1;
    let mut high = maximum_distance;
    while low < high {
        let middle = (low + high) / 2;
        if count_at_distance(middle) >= target {
            high = middle;
        } else {
            low = middle + 1;
        }
    }
    Ok(start_day + direction * low)
}
fn working_day_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let international = name.ends_with(".INTL");
    let is_workday = name.starts_with("WORKDAY");
    arity(name, args, 2, if international { 4 } else { 3 })?;
    let holiday_index = if international { 3 } else { 2 };

    // Shared precedence: evaluate scalar slots (and a scalar holiday) while
    // holding Excel errors as values, then first error before domain checks.
    let start = worksheet_functions::argument(&args[0], env)?;
    let second = worksheet_functions::argument(&args[1], env)?;
    let weekend_arg = if international {
        match args.get(2) {
            None | Some(Expr::Missing) => None,
            Some(expression) => Some(worksheet_functions::argument(expression, env)?),
        }
    } else {
        None
    };
    let holiday_arg = match args.get(holiday_index) {
        None | Some(Expr::Missing) => None,
        Some(expression) => Some(worksheet_functions::argument(expression, env)?),
    };

    let mut has_range = false;
    let mut scalar_errors: Vec<&Value> = Vec::new();
    for value in [&start, &second] {
        match value {
            CalcValue::Scalar(v) | CalcValue::Referenced(v) => scalar_errors.push(v),
            CalcValue::Range(_) | CalcValue::Array(_) => has_range = true,
        }
    }
    if let Some(weekend) = &weekend_arg {
        match weekend {
            CalcValue::Scalar(v) | CalcValue::Referenced(v) => scalar_errors.push(v),
            CalcValue::Range(_) | CalcValue::Array(_) => has_range = true,
        }
    }
    if let Some(CalcValue::Scalar(v) | CalcValue::Referenced(v)) = &holiday_arg {
        scalar_errors.push(v);
    }
    if has_range {
        return Err(FormulaError::Value);
    }
    for value in scalar_errors {
        propagate_value_error(value)?;
    }

    let start = match start {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => value,
        _ => return Err(FormulaError::Value),
    };
    let second = match second {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => value,
        _ => return Err(FormulaError::Value),
    };
    let start_day = workday_date_serial(&start, international)?;

    let offset = if is_workday {
        let days = to_number(&second)?;
        if !days.is_finite() || days.abs() > (MAX_EXCEL_DATE_SERIAL + 1) as f64 {
            return Err(FormulaError::Num);
        }
        days.trunc() as i64
    } else {
        0
    };
    let end_day = if !is_workday {
        Some(workday_date_serial(&second, international)?)
    } else {
        None
    };

    let weekend = match weekend_arg {
        None => STANDARD_WEEKEND_MASK,
        Some(CalcValue::Scalar(value) | CalcValue::Referenced(value)) => weekend_mask(&value)?,
        Some(_) => return Err(FormulaError::Value),
    };
    if name == "WORKDAY.INTL" && weekend.iter().all(|is_weekend| *is_weekend) {
        return Err(FormulaError::Value);
    }

    let holidays = match holiday_arg {
        None => HashSet::new(),
        Some(evaluated) => workday_holidays_from_value(evaluated, international)?,
    };
    if let Some(end_day) = end_day {
        return Ok(Value::Number(
            networkdays_count(start_day, end_day, &holidays, &weekend) as f64,
        ));
    }
    Ok(Value::Number(
        workday_result(start_day, offset, &holidays, &weekend)? as f64,
    ))
}
fn excel_time_hms(serial: f64) -> Result<(i64, i64, i64), FormulaError> {
    excel_serial_ymd(serial)?;
    let mut elapsed_seconds = (serial - serial.floor()) * 86_400.0;
    let nearest_second = elapsed_seconds.round();
    let magnitude = serial.abs();
    let next = f64::from_bits(magnitude.to_bits() + 1);
    let half_ulp_seconds = (next - magnitude) * 43_200.0;
    // Correct at most half a representable serial step before truncating seconds.
    if (elapsed_seconds - nearest_second).abs() <= half_ulp_seconds {
        elapsed_seconds = nearest_second;
    }
    let second_of_day = (elapsed_seconds.floor() as i64).rem_euclid(86_400);
    Ok((
        second_of_day / 3_600,
        (second_of_day / 60) % 60,
        second_of_day % 60,
    ))
}
fn days_in_month(year: i32, month: i32) -> i32 {
    if year == 1900 && month == 2 {
        return 29;
    }
    match month {
        4 | 6 | 9 | 11 => 30,
        2 if year % 400 == 0 || (year % 4 == 0 && year % 100 != 0) => 29,
        2 => 28,
        _ => 31,
    }
}
fn excel_ymd_to_serial(year: i32, month: i32, day: i32) -> Result<i64, FormulaError> {
    if !(1..=9999).contains(&year) || !(1..=12).contains(&month) {
        return Err(FormulaError::Num);
    }
    if day < 1 || day > days_in_month(year, month) {
        return Err(FormulaError::Num);
    }
    if (year, month, day) == (1900, 2, 29) {
        return Ok(60);
    }
    let mut serial =
        days_from_civil(year, month as u32, day as u32) - days_from_civil(1899, 12, 31);
    if year > 1900 || (year == 1900 && month >= 3) {
        serial += 1;
    }
    if !(0..=MAX_EXCEL_DATE_SERIAL).contains(&serial) {
        return Err(FormulaError::Num);
    }
    Ok(serial)
}
fn days_from_civil(y: i32, m: u32, d: u32) -> i64 {
    let y = y - i32::from(m <= 2);
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let mp = m as i32 + if m > 2 { -3 } else { 9 };
    let doy = (153 * mp + 2) / 5 + d as i32 - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    (era * 146097 + doe - 719468) as i64
}
fn civil_from_days(z: i64) -> (i32, u32, u32) {
    let z = z + 719468;
    let era = z.div_euclid(146097);
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let mut y = yoe as i32 + era as i32 * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = mp + if mp < 10 { 3 } else { -9 };
    y += i32::from(m <= 2);
    (y, m as u32, d as u32)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parity_lifting_refuses_an_unsupported_xlookup_mode_across_an_array() {
        // An unsupported XLOOKUP mode is a formula-level refusal. Adding it to
        // an array must not store that refusal as array elements.
        let cells = cells(&[("B1", Value::Number(1.0)), ("C1", Value::Number(2.0))]);
        assert_eq!(
            evaluate_result("=SEQUENCE(2)+XLOOKUP(1,B1:B1,C1:C1,,0,2)", &cells, "Sheet1"),
            Err(FormulaError::Unsupported(
                "XLOOKUP binary search_mode is unsupported".into(),
            ))
        );
    }
    #[test]
    fn exact_natural_addition_carries_across_limbs_of_either_width() {
        let limbs = |mut value: u128| {
            let mut limbs = vec![value as u32];
            value >>= 32;
            while value != 0 {
                limbs.push(value as u32);
                value >>= 32;
            }
            limbs
        };
        let max_u64 = u128::from(u64::MAX);
        let max_u32 = u128::from(u32::MAX);
        for (left, right) in [
            (max_u64, 1),
            (1, max_u64),
            (max_u32, (1 << 64) + max_u32),
            ((1 << 96) - 1, (1 << 96) - 1),
            (0, 0),
        ] {
            let mut sum = ExactNatural::from_decimal(&left.to_string()).unwrap();
            sum.add_assign(&ExactNatural::from_decimal(&right.to_string()).unwrap());
            assert_eq!(sum.limbs, limbs(left + right), "{left} + {right}");
        }
    }
    #[test]
    fn parity_oversize_array_is_a_num_error() {
        let rows = vec![vec![Value::Number(1.0)]; MAX_ARRAY_CELLS + 1];
        assert!(matches!(ArrayValue::new(rows), Err(FormulaError::Num)));
    }

    #[derive(Debug, PartialEq)]
    enum JsonValue {
        Object(HashMap<String, JsonValue>),
        Array(Vec<JsonValue>),
        String(String),
        Number(f64),
        Bool(bool),
        Null,
    }

    impl JsonValue {
        fn get(&self, key: &str) -> Option<&Self> {
            self.as_object()?.get(key)
        }

        fn as_object(&self) -> Option<&HashMap<String, JsonValue>> {
            match self {
                Self::Object(object) => Some(object),
                _ => None,
            }
        }

        fn as_array(&self) -> Option<&Vec<JsonValue>> {
            match self {
                Self::Array(values) => Some(values),
                _ => None,
            }
        }

        fn as_str(&self) -> Option<&str> {
            match self {
                Self::String(value) => Some(value),
                _ => None,
            }
        }

        fn as_f64(&self) -> Option<f64> {
            match self {
                Self::Number(value) => Some(*value),
                _ => None,
            }
        }

        fn as_bool(&self) -> Option<bool> {
            match self {
                Self::Bool(value) => Some(*value),
                _ => None,
            }
        }
    }

    struct JsonParser {
        chars: Vec<char>,
        position: usize,
    }

    impl JsonParser {
        fn parse(source: &str) -> Result<JsonValue, String> {
            let mut parser = Self {
                chars: source.chars().collect(),
                position: 0,
            };
            let value = parser.parse_value()?;
            parser.skip_whitespace();
            if parser.peek().is_some() {
                return Err(parser.error("trailing characters"));
            }
            Ok(value)
        }

        fn parse_value(&mut self) -> Result<JsonValue, String> {
            self.skip_whitespace();
            match self.peek() {
                Some('{') => self.parse_object(),
                Some('[') => self.parse_array(),
                Some('"') => self.parse_string().map(JsonValue::String),
                Some('t') => {
                    self.parse_literal("true")?;
                    Ok(JsonValue::Bool(true))
                }
                Some('f') => {
                    self.parse_literal("false")?;
                    Ok(JsonValue::Bool(false))
                }
                Some('n') => {
                    self.parse_literal("null")?;
                    Ok(JsonValue::Null)
                }
                Some('-' | '0'..='9') => self.parse_number(),
                _ => Err(self.error("expected a JSON value")),
            }
        }

        fn parse_object(&mut self) -> Result<JsonValue, String> {
            self.expect('{')?;
            self.skip_whitespace();
            let mut object = HashMap::new();
            if self.consume('}') {
                return Ok(JsonValue::Object(object));
            }
            loop {
                self.skip_whitespace();
                if self.peek() != Some('"') {
                    return Err(self.error("expected an object key"));
                }
                let key = self.parse_string()?;
                self.skip_whitespace();
                self.expect(':')?;
                let value = self.parse_value()?;
                object.insert(key, value);
                self.skip_whitespace();
                if self.consume('}') {
                    return Ok(JsonValue::Object(object));
                }
                self.expect(',')?;
            }
        }

        fn parse_array(&mut self) -> Result<JsonValue, String> {
            self.expect('[')?;
            self.skip_whitespace();
            let mut array = Vec::new();
            if self.consume(']') {
                return Ok(JsonValue::Array(array));
            }
            loop {
                array.push(self.parse_value()?);
                self.skip_whitespace();
                if self.consume(']') {
                    return Ok(JsonValue::Array(array));
                }
                self.expect(',')?;
            }
        }

        fn parse_string(&mut self) -> Result<String, String> {
            self.expect('"')?;
            let mut value = String::new();
            loop {
                match self.next() {
                    Some('"') => return Ok(value),
                    Some('\\') => match self.next() {
                        Some('"') => value.push('"'),
                        Some('\\') => value.push('\\'),
                        Some('/') => value.push('/'),
                        Some('b') => value.push('\u{0008}'),
                        Some('f') => value.push('\u{000c}'),
                        Some('n') => value.push('\n'),
                        Some('r') => value.push('\r'),
                        Some('t') => value.push('\t'),
                        Some('u') => {
                            let first = self.parse_hex_quad()?;
                            let codepoint = match first {
                                0xD800..=0xDBFF => {
                                    if self.next() != Some('\\') || self.next() != Some('u') {
                                        return Err(self.error(
                                            "high surrogate must be followed by a low surrogate",
                                        ));
                                    }
                                    let second = self.parse_hex_quad()?;
                                    if !(0xDC00..=0xDFFF).contains(&second) {
                                        return Err(self.error("invalid low surrogate"));
                                    }
                                    0x10000
                                        + (((first as u32 - 0xD800) << 10)
                                            | (second as u32 - 0xDC00))
                                }
                                0xDC00..=0xDFFF => {
                                    return Err(self.error("unexpected low surrogate"));
                                }
                                _ => first as u32,
                            };
                            value.push(
                                char::from_u32(codepoint)
                                    .ok_or_else(|| self.error("invalid Unicode code point"))?,
                            );
                        }
                        Some(_) => return Err(self.error("invalid string escape")),
                        None => return Err(self.error("unterminated string escape")),
                    },
                    Some(ch) if (ch as u32) < 0x20 => {
                        return Err(self.error("unescaped control character in string"));
                    }
                    Some(ch) => value.push(ch),
                    None => return Err(self.error("unterminated string")),
                }
            }
        }

        fn parse_hex_quad(&mut self) -> Result<u16, String> {
            let mut value = 0_u16;
            for _ in 0..4 {
                let digit = self
                    .next()
                    .and_then(|ch| ch.to_digit(16))
                    .ok_or_else(|| self.error("expected four hexadecimal digits"))?;
                value = (value << 4) | digit as u16;
            }
            Ok(value)
        }

        fn parse_number(&mut self) -> Result<JsonValue, String> {
            let start = self.position;
            self.consume('-');
            match self.peek() {
                Some('0') => {
                    self.position += 1;
                    if self.peek().is_some_and(|ch| ch.is_ascii_digit()) {
                        return Err(self.error("leading zero in number"));
                    }
                }
                Some('1'..='9') => {
                    self.position += 1;
                    while self.peek().is_some_and(|ch| ch.is_ascii_digit()) {
                        self.position += 1;
                    }
                }
                _ => return Err(self.error("expected integer digits")),
            }
            if self.consume('.') {
                let fraction_start = self.position;
                while self.peek().is_some_and(|ch| ch.is_ascii_digit()) {
                    self.position += 1;
                }
                if self.position == fraction_start {
                    return Err(self.error("expected digits after decimal point"));
                }
            }
            if self.peek().is_some_and(|ch| matches!(ch, 'e' | 'E')) {
                self.position += 1;
                if self.peek().is_some_and(|ch| matches!(ch, '+' | '-')) {
                    self.position += 1;
                }
                let exponent_start = self.position;
                while self.peek().is_some_and(|ch| ch.is_ascii_digit()) {
                    self.position += 1;
                }
                if self.position == exponent_start {
                    return Err(self.error("expected exponent digits"));
                }
            }
            let text: String = self.chars[start..self.position].iter().collect();
            let number = text
                .parse::<f64>()
                .map_err(|_| self.error("invalid JSON number"))?;
            if !number.is_finite() {
                return Err(self.error("number is outside the supported finite range"));
            }
            Ok(JsonValue::Number(number))
        }

        fn parse_literal(&mut self, literal: &str) -> Result<(), String> {
            for expected in literal.chars() {
                if self.next() != Some(expected) {
                    return Err(self.error("invalid JSON literal"));
                }
            }
            Ok(())
        }

        fn skip_whitespace(&mut self) {
            while self
                .peek()
                .is_some_and(|ch| matches!(ch, ' ' | '\t' | '\r' | '\n'))
            {
                self.position += 1;
            }
        }

        fn expect(&mut self, expected: char) -> Result<(), String> {
            if self.consume(expected) {
                Ok(())
            } else {
                Err(self.error(&format!("expected {expected:?}")))
            }
        }

        fn consume(&mut self, expected: char) -> bool {
            if self.peek() == Some(expected) {
                self.position += 1;
                true
            } else {
                false
            }
        }

        fn peek(&self) -> Option<char> {
            self.chars.get(self.position).copied()
        }

        fn next(&mut self) -> Option<char> {
            let ch = self.peek()?;
            self.position += 1;
            Some(ch)
        }

        fn error(&self, message: &str) -> String {
            format!("{message} at character {}", self.position)
        }
    }

    fn cells(pairs: &[(&str, Value)]) -> HashMap<String, Value> {
        pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.clone()))
            .collect()
    }
    fn number(formula: &str) -> f64 {
        match evaluate(formula, &HashMap::new(), "Sheet1").unwrap() {
            Value::Number(n) => n,
            v => panic!("expected number, got {v:?}"),
        }
    }

    fn number_in(formula: &str, cells: &HashMap<String, Value>) -> f64 {
        match evaluate(formula, cells, "Sheet1").unwrap() {
            Value::Number(n) => n,
            value => panic!("expected number, got {value:?}"),
        }
    }

    #[test]
    fn iferror_catches_excel_values_but_not_engine_diagnostics() {
        let cells = HashMap::new();
        assert_eq!(
            evaluate("=IFERROR(#NULL!,7)", &cells, "S"),
            Ok(Value::Number(7.0))
        );
        assert_eq!(
            evaluate("=IFERROR(#SPILL!,8)", &cells, "S"),
            Ok(Value::Number(8.0))
        );
        assert!(matches!(
            evaluate("=IFERROR(CUBEVALUE(1),7)", &cells, "S"),
            Err(FormulaError::Unsupported(_))
        ));
        assert_eq!(
            evaluate("=IFERROR(IF(TRUE,9,1/0),1/0)", &cells, "S"),
            Ok(Value::Number(9.0))
        );
    }

    #[test]
    fn sort_key_errors_follow_source_order_for_nonfinite_inputs() {
        let mixed_before_nonfinite = cells(&[
            ("A1", Value::Number(1.0)),
            ("A2", Value::Text("x".into())),
            ("A3", Value::Number(f64::INFINITY)),
        ]);
        assert_eq!(
            evaluate_result("=SORT(A1:A3)", &mixed_before_nonfinite, "Sheet1"),
            Err(FormulaError::Value)
        );

        let nonfinite_before_mixed = cells(&[
            ("A1", Value::Number(f64::INFINITY)),
            ("A2", Value::Text("x".into())),
            ("A3", Value::Number(1.0)),
        ]);
        assert_eq!(
            evaluate_result("=SORT(A1:A3)", &nonfinite_before_mixed, "Sheet1"),
            Err(FormulaError::Num)
        );
    }

    #[test]
    fn sort_and_unique_numeric_payloads_are_binary64_values() {
        let source = cells(&[
            ("A1", Value::Number(9_007_199_254_740_992.0)),
            ("A2", Value::Number(9_007_199_254_740_992.0)),
        ]);
        let sorted = evaluate_result("=SORT(A1:A2)", &source, "Sheet1").unwrap();
        let FormulaResult::Array(sorted) = sorted else {
            panic!("SORT must preserve its array result");
        };
        assert_eq!(sorted.rows()[0][0], Value::Number(9_007_199_254_740_992.0));
        assert_eq!(sorted.rows()[1][0], Value::Number(9_007_199_254_740_992.0));

        let unique = evaluate_result("=UNIQUE(A1:A2)", &source, "Sheet1").unwrap();
        let FormulaResult::Array(unique) = unique else {
            panic!("UNIQUE must preserve its array result");
        };
        assert_eq!(unique.rows()[0][0], Value::Number(9_007_199_254_740_992.0));
    }

    #[test]
    fn sort_rejects_nonfinite_numeric_payloads_outside_the_key_axis() {
        let source = cells(&[
            ("A1", Value::Number(1.0)),
            ("B1", Value::Number(f64::INFINITY)),
            ("A2", Value::Number(2.0)),
            ("B2", Value::Text("x".into())),
        ]);
        assert_eq!(
            evaluate_result("=SORT(A1:B2)", &source, "Sheet1"),
            Err(FormulaError::Num)
        );
    }

    #[test]
    fn combinatorics_rounds_exact_integer_results_once_to_binary64() {
        assert_eq!(number("=COMBIN(54,23)"), 1_085_929_983_159_840.0);
        assert_eq!(number("=COMBIN(60,19)"), 2_044_802_197_953_900.0);
        assert_eq!(
            number("=COMBIN(1029,514)").to_bits(),
            1.429820686498904e308_f64.to_bits()
        );
        assert_eq!(
            number("=FACT(170)").to_bits(),
            7.257415615307999e306_f64.to_bits()
        );
    }

    #[test]
    fn combinatorics_rejects_integer_literal_above_exact_boundary() {
        assert_eq!(
            evaluate("=COMBIN(9007199254740993,0)", &HashMap::new(), "Sheet1"),
            Err(FormulaError::Num)
        );
        assert_eq!(
            evaluate("=FACT(9007199254740993)", &HashMap::new(), "Sheet1"),
            Err(FormulaError::Num)
        );
    }

    fn json_value(value: &JsonValue) -> Value {
        match value {
            JsonValue::Null => Value::Blank,
            JsonValue::Bool(value) => Value::Bool(*value),
            JsonValue::Number(value) => Value::Number(*value),
            JsonValue::String(value) => Value::Text(value.clone()),
            JsonValue::Object(object) => {
                let Some(code) = object.get("error").and_then(JsonValue::as_str) else {
                    panic!("unsupported shared fixture cell value {value:?}");
                };
                Value::Error(match code {
                    "#VALUE!" => FormulaError::Value,
                    "#DIV/0!" => FormulaError::Div0,
                    "#REF!" => FormulaError::Ref,
                    "#NAME?" => FormulaError::Name,
                    "#NUM!" => FormulaError::Num,
                    "#N/A" => FormulaError::NA,
                    "#CALC!" => FormulaError::Calc,
                    "#NULL!" => FormulaError::Null,
                    "#SPILL!" => FormulaError::Spill,
                    _ => panic!("unsupported shared fixture error code {code:?}"),
                })
            }
            _ => panic!("unsupported shared fixture cell value {value:?}"),
        }
    }

    fn matches_expected(actual: Result<FormulaResult, FormulaError>, expected: &JsonValue) -> bool {
        let Some(object) = expected.as_object() else {
            return false;
        };
        if let Some(JsonValue::Array(expected_rows)) = object.get("array") {
            let Ok(FormulaResult::Array(array)) = actual else {
                return false;
            };
            if array.row_count() != expected_rows.len() {
                return false;
            }
            for (actual_row, expected_row) in array.rows().iter().zip(expected_rows) {
                let JsonValue::Array(expected_cells) = expected_row else {
                    return false;
                };
                if actual_row.len() != expected_cells.len() {
                    return false;
                }
                for (actual_cell, expected_cell) in actual_row.iter().zip(expected_cells) {
                    let expected_value = json_value(expected_cell);
                    let matches = match (&expected_value, actual_cell) {
                        (Value::Number(expected), Value::Number(actual)) => {
                            (actual - expected).abs() <= 1e-12 * expected.abs().max(1.0)
                        }
                        _ => expected_value == *actual_cell,
                    };
                    if !matches {
                        return false;
                    }
                }
            }
            return true;
        }
        if let Some(integer) = object
            .get("exact_number")
            .and_then(JsonValue::as_str)
            .and_then(|value| value.parse::<u64>().ok())
        {
            return matches!(actual, Ok(FormulaResult::Scalar(Value::Number(number))) if number == integer as f64);
        }
        if let Some(number) = object.get("number").and_then(JsonValue::as_f64) {
            return matches!(actual, Ok(FormulaResult::Scalar(Value::Number(n))) if (n - number).abs() <= 1e-12 * number.abs().max(1.0));
        }
        if let Some(text) = object.get("text").and_then(JsonValue::as_str) {
            return actual == Ok(FormulaResult::Scalar(Value::Text(text.into())));
        }
        if let Some(boolean) = object.get("bool").and_then(JsonValue::as_bool) {
            return actual == Ok(FormulaResult::Scalar(Value::Bool(boolean)));
        }
        if object.get("blank").and_then(JsonValue::as_bool) == Some(true) {
            return actual == Ok(FormulaResult::Scalar(Value::Blank));
        }
        if let Some(code) = object.get("error").and_then(JsonValue::as_str) {
            return matches!(actual, Err(ref error) if error.excel_code() == Some(code));
        }
        false
    }

    #[test]
    fn shared_golden_formula_cases() {
        let mut cases = 0;
        for (line_number, line) in include_str!("../../fixtures/formula-cases.jsonl")
            .lines()
            .enumerate()
        {
            if line.trim().is_empty() {
                continue;
            }
            let case = JsonParser::parse(line).unwrap_or_else(|error| {
                panic!("fixture line {} is invalid JSON: {error}", line_number + 1)
            });
            let formula = case
                .get("formula")
                .and_then(JsonValue::as_str)
                .expect("fixture formula string");
            let sheet_name = case
                .get("sheet_name")
                .and_then(JsonValue::as_str)
                .unwrap_or("Sheet1");
            let cells: HashMap<String, Value> = case
                .get("cells")
                .expect("fixture cells object")
                .as_object()
                .expect("fixture cells object")
                .iter()
                .map(|(key, value)| (key.clone(), json_value(value)))
                .collect();
            let cell_formulas: Option<HashMap<String, String>> =
                case.get("formulas").map(|value| {
                    value
                        .as_object()
                        .expect("fixture formulas object")
                        .iter()
                        .map(|(key, text)| {
                            (
                                key.clone(),
                                text.as_str().expect("fixture formula text").to_string(),
                            )
                        })
                        .collect()
                });
            let sheet_names: Option<Vec<String>> = case.get("sheet_names").map(|value| {
                value
                    .as_array()
                    .expect("fixture sheet_names array")
                    .iter()
                    .map(|item| item.as_str().expect("fixture sheet name").to_string())
                    .collect()
            });
            let expected = case.get("expected").expect("fixture expected result");
            // A volatile case pins its clock and seed; `cell` keys its streams.
            let context = case.get("context").map(|context| {
                let number = |key: &str| {
                    context
                        .get(key)
                        .and_then(JsonValue::as_f64)
                        .unwrap_or_else(|| panic!("fixture context {key}"))
                };
                CalcContext::new(
                    number("now_ms") as i64,
                    number("utc_offset_minutes") as i32,
                    context
                        .get("seed")
                        .and_then(JsonValue::as_str)
                        .and_then(|seed| volatile::parse_seed(seed).ok())
                        .expect("fixture context seed"),
                )
            });
            let cell_key = case
                .get("context")
                .and_then(|context| context.get("cell"))
                .and_then(JsonValue::as_str)
                .unwrap_or("");
            let actual = evaluate_result_with_workbook_meta(
                formula,
                &cells,
                sheet_name,
                context.as_ref(),
                cell_key,
                None,
                None,
                cell_formulas.as_ref(),
                sheet_names.as_deref(),
            );
            let actual = if expected.get("array").is_some() {
                actual
            } else {
                actual.and_then(|result| match result {
                    FormulaResult::Scalar(value) => Ok(FormulaResult::Scalar(value)),
                    FormulaResult::Array(_) => Err(FormulaError::Value),
                })
            };
            assert!(
                matches_expected(actual.clone(), expected),
                "case {} (line {}): formula {formula:?}; expected {expected:?}; got {actual:?}",
                case.get("id")
                    .and_then(JsonValue::as_str)
                    .unwrap_or("unnamed"),
                line_number + 1
            );
            cases += 1;
        }
        assert!(cases > 0, "shared fixture file contains no cases");
    }

    // ECMA-376 Part 1 18.17.2.1: every item is one constant, rows have equal
    // length, and only a number may carry a sign.
    #[test]
    fn malformed_array_constants_are_rejected() {
        for formula in [
            "={1,2;3}",
            "={1,,2}",
            "={}",
            "={1,2",
            "={1;}",
            "={TRUE()}",
            "={(1)}",
            "=1;2",
            "=1}",
        ] {
            assert!(
                evaluate_result(formula, &HashMap::new(), "S").is_err(),
                "{formula}"
            );
        }
    }

    #[test]
    fn parser_and_evaluator_bound_nesting_without_rejecting_flat_chains() {
        let nested_64 = format!("=ABS({}1{}", "ABS(".repeat(63), ")".repeat(64));
        let nested_65 = format!("=ABS({}1{}", "ABS(".repeat(64), ")".repeat(65));
        assert_eq!(
            evaluate(&nested_64, &HashMap::new(), "S"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            evaluate(&nested_65, &HashMap::new(), "S"),
            Err(FormulaError::Value)
        );

        let grouped_over_profile = format!("{}1{}", "(".repeat(97), ")".repeat(97));
        assert_eq!(
            evaluate(&grouped_over_profile, &HashMap::new(), "S"),
            Err(FormulaError::Value)
        );

        let long_sum = format!("=1{}", "+1".repeat(1_000));
        assert_eq!(
            evaluate(&long_sum, &HashMap::new(), "S"),
            Ok(Value::Number(1_001.0))
        );
        let long_unary = format!("={}1", "+".repeat(4_096));
        assert_eq!(
            evaluate(&long_unary, &HashMap::new(), "S"),
            Ok(Value::Number(1.0))
        );
        let long_postfix = format!("=1{}", "%".repeat(1_000));
        assert_eq!(
            evaluate(&long_postfix, &HashMap::new(), "S"),
            Ok(Value::Number(0.0))
        );

        let too_long = "1".repeat(MAX_FORMULA_LENGTH_UNITS + 1);
        assert_eq!(
            evaluate(&too_long, &HashMap::new(), "S"),
            Err(FormulaError::Value)
        );
    }

    #[test]
    fn the_formula_length_limit_counts_spaces_after_equals() {
        // Python counts the same way: only the leading '=' is not counted.
        let body = |units: usize| format!("LEN(\"{}\")", "x".repeat(units - 7));
        assert_eq!(
            evaluate(&format!("= {}", body(8191)), &HashMap::new(), "S"),
            Ok(Value::Number(8184.0))
        );
        assert_eq!(
            evaluate(&format!("= {}", body(8192)), &HashMap::new(), "S"),
            Err(FormulaError::Value)
        );
    }

    #[test]
    fn wildcard_matching_stops_at_the_formula_work_budget() {
        let formula = format!("=COUNTIF(A1,\"{}\")", "a*".repeat(2_000));
        let input = cells(&[("A1", Value::Text("a".repeat(2_000)))]);
        assert_eq!(evaluate(&formula, &input, "S"), Err(FormulaError::Value));
    }

    #[test]
    fn result_api_preserves_array_shape_and_scalar_api_stays_scalar() {
        let result = evaluate_result("=SEQUENCE(2,3,10,10)", &HashMap::new(), "Sheet1").unwrap();
        let FormulaResult::Array(array) = result else {
            panic!("expected a shaped result array");
        };
        assert_eq!(array.row_count(), 2);
        assert_eq!(array.column_count(), 3);
        assert_eq!(
            array.rows(),
            &[
                vec![
                    Value::Number(10.0),
                    Value::Number(20.0),
                    Value::Number(30.0)
                ],
                vec![
                    Value::Number(40.0),
                    Value::Number(50.0),
                    Value::Number(60.0)
                ],
            ]
        );
        assert!(matches!(
            evaluate("=SEQUENCE(2,3,10,10)", &HashMap::new(), "Sheet1"),
            Err(FormulaError::Value)
        ));
        assert_eq!(number("=SUM(SEQUENCE(3,2))"), 21.0);
    }

    #[test]
    fn result_api_materializes_a_range_without_exposing_internal_calc_values() {
        let cell_values = cells(&[
            ("A1", Value::Number(1.0)),
            ("B1", Value::Number(2.0)),
            ("A2", Value::Number(3.0)),
            ("B2", Value::Number(4.0)),
        ]);
        let result = evaluate_result("=A1:B2", &cell_values, "Sheet1").unwrap();
        let FormulaResult::Array(array) = result else {
            panic!("expected a shaped range result");
        };
        assert_eq!(array.row_count(), 2);
        assert_eq!(array.column_count(), 2);
        assert_eq!(
            array.rows(),
            &[
                vec![Value::Number(1.0), Value::Number(2.0)],
                vec![Value::Number(3.0), Value::Number(4.0)],
            ]
        );
    }

    #[test]
    fn amortization_zero_prorated_stub_uses_full_year_amount() {
        assert_eq!(number("=AMORLINC(1000,43860,43861,100,0,0.2,0)"), 200.0);
        assert_eq!(number("=AMORLINC(1000,43860,43861,100,1,0.2,0)"), 200.0);
        assert_eq!(number("=AMORDEGRC(1000,43860,43861,100,0,2/7,0)"), 429.0);
        assert_eq!(number("=AMORDEGRC(1000,43860,43861,100,1,2/7,0)"), 286.0);
    }

    #[test]
    fn fixture_json_parser_handles_string_escapes_and_surrogate_pairs() {
        let parsed = JsonParser::parse(
            r#"{"value":"quote: \" slash: \\ snowman: \u2603 g-clef: \uD834\uDD1E"}"#,
        )
        .unwrap();
        assert_eq!(
            parsed.get("value").and_then(JsonValue::as_str),
            Some("quote: \" slash: \\ snowman: ☃ g-clef: 𝄞")
        );
        assert!(JsonParser::parse(r#""\uD800""#).is_err());
    }

    #[test]
    fn arithmetic_precedence_and_excel_power_unary() {
        assert_eq!(number("=2+3*4"), 14.0);
        assert_eq!(number("=(2+3)*4"), 20.0);
        assert_eq!(number("=-2^2"), 4.0);
        assert_eq!(number("=2^3^2"), 64.0);
    }

    #[test]
    fn ifna_catches_only_na_and_does_not_evaluate_unused_fallback() {
        let c = cells(&[("A1", Value::Error(FormulaError::NA))]);
        assert_eq!(
            evaluate("=IFNA(A1,42)", &c, "Sheet1"),
            Ok(Value::Number(42.0))
        );
        assert_eq!(
            evaluate("=IFNA(7,1/0)", &c, "Sheet1"),
            Ok(Value::Number(7.0))
        );
        assert_eq!(
            evaluate("=IFNA(1/0,42)", &c, "Sheet1"),
            Err(FormulaError::Div0)
        );
        assert_eq!(
            evaluate("=IFNA(A1,1/0)", &c, "Sheet1"),
            Err(FormulaError::Div0)
        );
        assert_eq!(
            evaluate("=IFNA(#N/A,\"literal fallback\")", &c, "Sheet1"),
            Ok(Value::Text("literal fallback".into()))
        );
        assert_eq!(
            evaluate("=IFERROR(#N/A,\"error fallback\")", &c, "Sheet1"),
            Ok(Value::Text("error fallback".into()))
        );
        assert_eq!(evaluate("=#N/A", &c, "Sheet1"), Err(FormulaError::NA));
        assert_eq!(
            evaluate("=IFERROR(#DIV/0!,0)", &c, "Sheet1"),
            Ok(Value::Number(0.0))
        );
        assert_eq!(
            evaluate("=IFNA(#DIV/0!,0)", &c, "Sheet1"),
            Err(FormulaError::Div0)
        );
        assert!(matches!(
            evaluate("=#NOT_AN_ERROR!", &c, "Sheet1"),
            Err(FormulaError::Unsupported(_))
        ));
    }

    #[test]
    fn information_functions_check_value_types() {
        let c = cells(&[
            ("A1", Value::Blank),
            ("A2", Value::Number(2.0)),
            ("A3", Value::Text(String::new())),
            ("A4", Value::Bool(true)),
            ("A5", Value::Error(FormulaError::NA)),
        ]);
        for (formula, expected) in [
            ("=ISBLANK(A1)", true),
            ("=ISNUMBER(A2)", true),
            ("=ISTEXT(A3)", true),
            ("=ISLOGICAL(A4)", true),
            ("=ISNUMBER(A5)", false),
            ("=ISNUMBER(1/0)", false),
            ("=ISBLANK(\"\")", false),
        ] {
            assert_eq!(
                evaluate(formula, &c, "Sheet1"),
                Ok(Value::Bool(expected)),
                "{formula}"
            );
        }
    }

    #[test]
    fn text_case_trim_substitute_find_and_search() {
        assert_eq!(
            evaluate("=UPPER(\"Abc ß\")", &HashMap::new(), "s"),
            Ok(Value::Text("ABC SS".into()))
        );
        assert_eq!(
            evaluate("=LOWER(\"AbC\")", &HashMap::new(), "s"),
            Ok(Value::Text("abc".into()))
        );
        assert_eq!(
            evaluate("=TRIM(\"  one   two  \")", &HashMap::new(), "s"),
            Ok(Value::Text("one two".into()))
        );
        assert_eq!(
            evaluate("=SUBSTITUTE(\"abab\",\"ab\",\"x\")", &HashMap::new(), "s"),
            Ok(Value::Text("xx".into()))
        );
        assert_eq!(
            evaluate("=SUBSTITUTE(\"abab\",\"ab\",\"x\",2)", &HashMap::new(), "s"),
            Ok(Value::Text("abx".into()))
        );
        assert_eq!(number("=FIND(\"B\",\"abcB\")"), 4.0);
        assert_eq!(number("=SEARCH(\"b\",\"aBc\")"), 2.0);
        assert_eq!(number("=FIND(\"b\",\"abc\",2)"), 2.0);
        assert_eq!(
            evaluate("=FIND(\"z\",\"abc\")", &HashMap::new(), "s"),
            Err(FormulaError::Value)
        );
        assert_eq!(number("=SEARCH(\"ss\",\"ß\")"), 1.0);
        assert_eq!(
            evaluate("=UPPER(A1:A2)", &HashMap::new(), "s"),
            Err(FormulaError::Value)
        );
        assert_eq!(
            evaluate("=SUBSTITUTE(\"abc\",\"\",\"x\",1)", &HashMap::new(), "s"),
            Err(FormulaError::Value)
        );
    }

    #[test]
    fn textjoin_flattens_ranges_and_obeys_ignore_empty() {
        let c = cells(&[
            ("A1", Value::Text("one".into())),
            ("A2", Value::Blank),
            ("A3", Value::Text("two".into())),
            ("A4", Value::Text(String::new())),
        ]);
        assert_eq!(
            evaluate("=TEXTJOIN(\",\",TRUE,A1:A4)", &c, "Sheet1"),
            Ok(Value::Text("one,two".into()))
        );
        assert_eq!(
            evaluate("=TEXTJOIN(\",\",FALSE,A1:A4)", &c, "Sheet1"),
            Ok(Value::Text("one,,two,".into()))
        );
    }

    #[test]
    fn text_builders_preflight_the_utf16_cell_limit() {
        assert_eq!(utf16_text_units("😀"), 2);
        let first = Value::Text("12345".into());
        let second = Value::Text("67890".into());
        assert_eq!(
            join_values_bounded(&[&first, &second], &[""], false, 8),
            Err(FormulaError::Value)
        );
        assert_eq!(
            substitute_all_bounded("aaaa", "a", "123", 8),
            Err(FormulaError::Value)
        );

        let oversized = "😀".repeat(16_384);
        assert_eq!(
            evaluate(&format!("=\"{oversized}\""), &HashMap::new(), "Sheet1"),
            Err(FormulaError::Value)
        );

        let large = "x".repeat(16_384);
        let cells = cells(&[
            ("A1", Value::Text(large.clone())),
            ("A2", Value::Text(large)),
            ("A3", Value::Text("a".repeat(16_384))),
            ("B1", Value::Text("xx".into())),
        ]);
        for formula in [
            "=A1&A2",
            "=CONCAT(A1:A2)",
            "=TEXTJOIN(\"-\",FALSE,A1:A2)",
            "=SUBSTITUTE(A3,\"a\",B1)",
        ] {
            assert_eq!(
                evaluate(formula, &cells, "Sheet1"),
                Err(FormulaError::Value),
                "{formula}"
            );
        }
    }

    #[test]
    fn comparisons_and_concat() {
        assert_eq!(
            evaluate("=\"A\"&\"B\"", &HashMap::new(), "s"),
            Ok(Value::Text("AB".into()))
        );
        assert_eq!(
            evaluate("=2>=2", &HashMap::new(), "s"),
            Ok(Value::Bool(true))
        );
    }
    #[test]
    fn ranges_aggregates_and_references() {
        let c = cells(&[
            ("A1", Value::Number(2.0)),
            ("A2", Value::Number(3.0)),
            ("A3", Value::Number(4.0)),
            ("B1", Value::Text("x".into())),
        ]);
        assert_eq!(
            evaluate("=SUM(A1:A3)", &c, "Sheet1"),
            Ok(Value::Number(9.0))
        );
        assert_eq!(
            evaluate("=COUNT(A1:B1)", &c, "Sheet1"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            evaluate("=COUNTA(A1:B1)", &c, "Sheet1"),
            Ok(Value::Number(2.0))
        );
        assert_eq!(
            evaluate("=MIN(A1:A3)", &c, "Sheet1"),
            Ok(Value::Number(2.0))
        );
        assert_eq!(
            evaluate("=MAX(A1:A3)", &c, "Sheet1"),
            Ok(Value::Number(4.0))
        );
    }
    #[test]
    fn index_in_sum_and_average_is_a_reference_only_over_a_range() {
        // Microsoft, "Use the SUM function to sum numbers in a range":
        // =SUM("5", 15, TRUE) is 21, because typed text "5" counts as 5 and a
        // typed TRUE as 1, while =SUM(A5,A6, 2) is 2, because text and
        // logical values in references are ignored. This evaluator's INDEX
        // also accepts a typed value as its array, and that value stays typed.
        let none = HashMap::new();
        for (formula, expected) in [
            ("=SUM(INDEX(TRUE,1))", 1.0),
            ("=SUM(INDEX(\"5\",1))", 5.0),
            ("=AVERAGE(INDEX(TRUE,1),10)", 5.5),
            ("=AVERAGE(INDEX(\"5\",1),10)", 7.5),
            ("=SUM(INDEX(IF(TRUE,TRUE),1))", 1.0),
        ] {
            assert_eq!(
                evaluate(formula, &none, "Sheet1"),
                Ok(Value::Number(expected)),
                "{formula}"
            );
        }
        // INDEX over a range returns a reference, so a logical value or text
        // in the cell it returns is ignored and only the typed 2 is summed.
        let c = cells(&[("A1", Value::Bool(true)), ("B1", Value::Text("5".into()))]);
        for formula in [
            "=SUM(INDEX(A1:A2,1),2)",
            "=SUM(INDEX(IF(TRUE,A1:A2),1),2)",
            "=SUM(INDEX(CHOOSE(1,A1:A2,B1:B2),1),2)",
            "=SUM(INDEX(A1:B2,1,0),2)",
        ] {
            assert_eq!(
                evaluate(formula, &c, "Sheet1"),
                Ok(Value::Number(2.0)),
                "{formula}"
            );
        }
    }

    #[test]
    fn index_one_cell_is_a_criteria_range() {
        // Microsoft INDEX reference form returns the selected cell's reference.
        // COUNTIF/SUMIF criteria ranges already accept a one-cell Ref; INDEX
        // and OFFSET that select one cell must do the same. Expected counts
        // and sums are independent arithmetic on the named cells (A1 holds 1
        // and matches criterion 1 → count 1; B1 holds 10 → sum 10), not engine
        // outputs. Typed literals where a range belongs stay `#VALUE!`.
        let c = cells(&[
            ("A1", Value::Number(1.0)),
            ("A2", Value::Number(2.0)),
            ("B1", Value::Number(10.0)),
            ("C1", Value::Error(FormulaError::NA)),
        ]);
        assert_eq!(
            evaluate("=COUNTIF(INDEX(A1:A2,1),1)", &c, "Sheet1"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            evaluate("=COUNTIF(INDEX(A1:A2,2),2)", &c, "Sheet1"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            evaluate("=SUMIF(INDEX(A1:A2,1),1,B1)", &c, "Sheet1"),
            Ok(Value::Number(10.0))
        );
        // INDEX of an error cell evaluates to that error before criteria
        // wrapping; a direct error cell still matches (existing profile).
        assert_eq!(
            evaluate("=COUNTIF(INDEX(C1,1),NA())", &c, "Sheet1"),
            Err(FormulaError::NA)
        );
        assert_eq!(
            evaluate("=COUNTIF(C1,NA())", &c, "Sheet1"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            evaluate("=COUNTIF(1,1)", &HashMap::new(), "Sheet1"),
            Err(FormulaError::Value)
        );
        // HLOOKUP still refuses a one-cell INDEX as table_array (both engines).
        assert_eq!(
            evaluate("=HLOOKUP(1,INDEX(A1:A2,1),1)", &c, "Sheet1"),
            Err(FormulaError::Value)
        );
    }

    #[test]
    fn approximate_match_stops_on_unsorted_or_wrong_order() {
        // Microsoft MATCH page: match_type -1 needs descending order; the
        // published example MATCH(40,B2:B5,-1) on ascending 25/38/40/41 is
        // #N/A. Type 1 needs ascending; an out-of-order later value must not
        // replace an earlier qualifying position. Expected positions come
        // from that page and independent order arithmetic, not either engine.
        let ascending = cells(&[
            ("B2", Value::Number(25.0)),
            ("B3", Value::Number(38.0)),
            ("B4", Value::Number(40.0)),
            ("B5", Value::Number(41.0)),
        ]);
        assert_eq!(
            evaluate("=MATCH(40,B2:B5,-1)", &ascending, "Sheet1"),
            Err(FormulaError::NA)
        );
        assert_eq!(
            evaluate("=MATCH(39,B2:B5,1)", &ascending, "Sheet1"),
            Ok(Value::Number(2.0))
        );
        assert_eq!(
            evaluate("=MATCH(40,B2:B5,1)", &ascending, "Sheet1"),
            Ok(Value::Number(3.0))
        );
        let descending = cells(&[
            ("B2", Value::Number(41.0)),
            ("B3", Value::Number(40.0)),
            ("B4", Value::Number(38.0)),
            ("B5", Value::Number(25.0)),
        ]);
        assert_eq!(
            evaluate("=MATCH(40,B2:B5,-1)", &descending, "Sheet1"),
            Ok(Value::Number(2.0))
        );
        assert_eq!(
            evaluate("=MATCH(39,B2:B5,-1)", &descending, "Sheet1"),
            Ok(Value::Number(2.0))
        );
        let unsorted = cells(&[
            ("B2", Value::Number(25.0)),
            ("B3", Value::Number(40.0)),
            ("B4", Value::Number(30.0)),
            ("B5", Value::Number(20.0)),
        ]);
        assert_eq!(
            evaluate("=MATCH(35,B2:B5,1)", &unsorted, "Sheet1"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            evaluate("=MATCH(25,B2:B5,1)", &unsorted, "Sheet1"),
            Ok(Value::Number(1.0))
        );
        // VLOOKUP TRUE uses the same ascending scan-and-break.
        let table = cells(&[
            ("A1", Value::Number(25.0)),
            ("B1", Value::Number(1.0)),
            ("A2", Value::Number(40.0)),
            ("B2", Value::Number(2.0)),
            ("A3", Value::Number(30.0)),
            ("B3", Value::Number(3.0)),
            ("A4", Value::Number(20.0)),
            ("B4", Value::Number(4.0)),
        ]);
        assert_eq!(
            evaluate("=VLOOKUP(35,A1:B4,2,TRUE)", &table, "Sheet1"),
            Ok(Value::Number(1.0))
        );
        // Exact hit continues: later values still ≤ lookup update the candidate.
        assert_eq!(
            evaluate("=VLOOKUP(40,A1:B4,2,TRUE)", &table, "Sheet1"),
            Ok(Value::Number(4.0))
        );
    }

    #[test]
    fn typed_scalars_are_one_element_lookup_arrays() {
        // Microsoft's MATCH/XMATCH/VLOOKUP/XLOOKUP pages describe the search
        // argument as an array or range. One typed value is a one-element
        // array: match position 1, VLOOKUP/XLOOKUP return that scalar.
        // Expected values are that identity, not engine outputs. HLOOKUP
        // still refuses a typed scalar table. COUNTIF typed literals stay
        // `#VALUE!` in both engines (criteria ranges need a reference).
        let empty = HashMap::new();
        assert_eq!(
            evaluate("=MATCH(1,1,0)", &empty, "Sheet1"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            evaluate("=XMATCH(1,1)", &empty, "Sheet1"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            evaluate("=VLOOKUP(1,1,1,FALSE)", &empty, "Sheet1"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            evaluate("=XLOOKUP(1,1,10)", &empty, "Sheet1"),
            Ok(Value::Number(10.0))
        );
        assert_eq!(
            evaluate("=MATCH(\"a\",\"a\",0)", &empty, "Sheet1"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            evaluate("=MATCH(1,TRUE,0)", &empty, "Sheet1"),
            Err(FormulaError::NA)
        );
        assert_eq!(
            evaluate("=VLOOKUP(1,1,2,FALSE)", &empty, "Sheet1"),
            Err(FormulaError::Ref)
        );
        assert_eq!(
            evaluate("=HLOOKUP(1,1,1)", &empty, "Sheet1"),
            Err(FormulaError::Value)
        );
        assert_eq!(
            evaluate("=COUNTIF(1,1)", &empty, "Sheet1"),
            Err(FormulaError::Value)
        );
    }

    #[test]
    fn let_binds_names_for_calculation() {
        // Microsoft LET page: LET(x, 5, SUM(x, 1)) = 6.
        assert_eq!(
            evaluate("=LET(x, 5, SUM(x, 1))", &HashMap::new(), "Sheet1"),
            Ok(Value::Number(6.0))
        );
        assert_eq!(
            evaluate("=LET(x, 1, LET(y, x+1, y*2))", &HashMap::new(), "Sheet1"),
            Ok(Value::Number(4.0))
        );
        assert_eq!(
            evaluate("=LET(x, 1, LET(x, 2, x))", &HashMap::new(), "Sheet1"),
            Ok(Value::Number(2.0))
        );
    }

    #[test]
    fn lazy_conditionals_and_errors() {
        assert_eq!(
            evaluate(
                "=IF(A1>2,\"yes\",1/0)",
                &cells(&[("A1", Value::Number(3.0))]),
                "S"
            ),
            Ok(Value::Text("yes".into()))
        );
        assert_eq!(
            evaluate("=IFERROR(1/0,7)", &HashMap::new(), "S"),
            Ok(Value::Number(7.0))
        );
        assert_eq!(
            evaluate("=1/0", &HashMap::new(), "S"),
            Err(FormulaError::Div0)
        );
    }
    #[test]
    fn text_functions() {
        assert_eq!(
            evaluate("=LEFT(\"atlas\",2)", &HashMap::new(), "S"),
            Ok(Value::Text("at".into()))
        );
        assert_eq!(
            evaluate("=RIGHT(\"atlas\",2)", &HashMap::new(), "S"),
            Ok(Value::Text("as".into()))
        );
        assert_eq!(
            evaluate("=MID(\"atlas\",2,3)", &HashMap::new(), "S"),
            Ok(Value::Text("tla".into()))
        );
        assert_eq!(
            evaluate("=LEN(\"atlas\")", &HashMap::new(), "S"),
            Ok(Value::Number(5.0))
        );
    }
    #[test]
    fn lookup_functions() {
        let c = cells(&[
            ("A1", Value::Number(10.0)),
            ("B1", Value::Text("ten".into())),
            ("A2", Value::Number(20.0)),
            ("B2", Value::Text("twenty".into())),
        ]);
        assert_eq!(
            evaluate("=VLOOKUP(20,A1:B2,2,FALSE)", &c, "S"),
            Ok(Value::Text("twenty".into()))
        );
        assert_eq!(
            evaluate("=MATCH(20,A1:A2,0)", &c, "S"),
            Ok(Value::Number(2.0))
        );
        assert_eq!(
            evaluate("=INDEX(A1:B2,2,2)", &c, "S"),
            Ok(Value::Text("twenty".into()))
        );
        assert_eq!(
            evaluate("=INDEX(A1:B2,2,2,1)", &c, "S"),
            Ok(Value::Text("twenty".into()))
        );
        assert_eq!(
            evaluate("=INDEX(A1:B2,2,2,2)", &c, "S"),
            Err(FormulaError::Ref)
        );
        assert!(matches!(
            evaluate("=INDEX(A1:B2,2,2,0)", &c, "S"),
            Err(FormulaError::Unsupported(_))
        ));
        assert_eq!(
            evaluate("=INDEX(A1:B2,2,2,1.5)", &c, "S"),
            Err(FormulaError::Value)
        );
    }

    /// Indexed exact match must mirror linear compare for blank vs "", ±0.0, and
    /// Unicode case folding (independent expected values, not either engine).
    #[test]
    fn lookup_index_parity_blank_signed_zero_and_non_ascii() {
        let mut c: HashMap<String, Value> = HashMap::new();
        for i in 1..=80 {
            c.insert(format!("A{i}"), Value::Text(format!("K-{i}")));
            c.insert(format!("B{i}"), Value::Number(i as f64 + 0.5));
        }
        c.insert("A12".into(), Value::Blank);
        c.insert("A13".into(), Value::Text(String::new()));
        c.insert("A25".into(), Value::Text("CAFÉ".into()));
        c.insert("A40".into(), Value::Number(-0.0));
        c.insert("Z1".into(), Value::Blank);

        let on = LookupCaches::new(true);
        let off = LookupCaches::new(false);
        let cases: &[(&str, Value)] = &[
            ("=VLOOKUP(\"\",A1:B80,2,FALSE)", Value::Number(13.5)),
            ("=VLOOKUP(Z1,A1:B80,2,FALSE)", Value::Number(12.5)),
            ("=MATCH(\"\",A1:A80,0)", Value::Number(13.0)),
            ("=MATCH(Z1,A1:A80,0)", Value::Number(12.0)),
            ("=XLOOKUP(\"\",A1:A80,B1:B80)", Value::Number(13.5)),
            ("=XLOOKUP(Z1,A1:A80,B1:B80)", Value::Number(12.5)),
            ("=VLOOKUP(0,A1:B80,2,FALSE)", Value::Number(40.5)),
            ("=MATCH(0,A1:A80,0)", Value::Number(40.0)),
            ("=XLOOKUP(0,A1:A80,B1:B80)", Value::Number(40.5)),
            ("=VLOOKUP(\"café\",A1:B80,2,FALSE)", Value::Number(25.5)),
            ("=MATCH(\"café\",A1:A80,0)", Value::Number(25.0)),
            ("=XLOOKUP(\"café\",A1:A80,B1:B80)", Value::Number(25.5)),
        ];
        for (formula, want) in cases {
            let got_on = evaluate_result_with_caches(formula, &c, "S", None, "", None, Some(&on));
            let got_off = evaluate_result_with_caches(formula, &c, "S", None, "", None, Some(&off));
            assert_eq!(got_on, got_off, "{formula}");
            assert_eq!(got_on, Ok(FormulaResult::Scalar(want.clone())), "{formula}");
        }
    }

    /// The shared cases in `fixtures/formula-cases.jsonl` are the contract.
    /// This test reports every shape case at once, because the golden runner
    /// stops at the first mismatch.
    #[test]
    fn index_and_match_refuse_computed_positions_and_two_dimensional_ranges() {
        let column = cells(&[
            ("A1", Value::Number(1.0)),
            ("A2", Value::Number(3.0)),
            ("A3", Value::Number(30.0)),
        ]);
        let one = cells(&[("A1", Value::Number(10.0))]);
        let area = cells(&[("A1", Value::Number(10.0)), ("A2", Value::Number(20.0))]);
        let grid = cells(&[
            ("A1", Value::Number(1.0)),
            ("B1", Value::Number(2.0)),
            ("A2", Value::Number(3.0)),
            ("B2", Value::Number(4.0)),
        ]);
        let row = cells(&[("A1", Value::Number(1.0)), ("B1", Value::Number(2.0))]);
        let empty = HashMap::new();
        let cases = [
            ("=INDEX({10;20;30},{2})", &empty, Err(FormulaError::Value)),
            ("=INDEX(A1:A3,{2})", &column, Err(FormulaError::Value)),
            ("=INDEX({10,20,30},1,{2})", &empty, Err(FormulaError::Value)),
            ("=INDEX(A1:A2,2,1,{1})", &area, Err(FormulaError::Value)),
            ("=INDEX(A1,{2},1,2)", &one, Err(FormulaError::Value)),
            ("=INDEX(A1,1,1,{2})", &one, Err(FormulaError::Value)),
            ("=INDEX(A1,1/0,1,2)", &one, Err(FormulaError::Div0)),
            ("=INDEX(A1:A3,{2},1/0)", &column, Err(FormulaError::Div0)),
            ("=MATCH(2,A1:B2,0)", &grid, Err(FormulaError::Value)),
            ("=MATCH(2,A1:B2,1/0)", &grid, Err(FormulaError::Div0)),
            ("=MATCH(2,A1:B1,0)", &row, Ok(Value::Number(2.0))),
        ];
        let mut mismatches = Vec::new();
        for (formula, cells, expected) in cases {
            let actual = evaluate(formula, cells, "S");
            if actual != expected {
                mismatches.push(format!("{formula}: expected {expected:?}, got {actual:?}"));
            }
        }
        assert!(
            mismatches.is_empty(),
            "{} formula(s) disagreed:\n{}",
            mismatches.len(),
            mismatches.join("\n")
        );
    }

    /// Dual-engine agreement with the Python evaluator: `match_type` is
    /// checked before a two-dimensional array constant is refused. Not an
    /// Excel observation.
    #[test]
    fn match_array_constant_returns_match_type_error_before_two_dimensional_refusal() {
        assert_eq!(
            evaluate("=MATCH(2,{1,2;3,4},1/0)", &HashMap::new(), "S"),
            Err(FormulaError::Div0)
        );
    }

    #[test]
    fn match_and_exact_vlookup_support_case_insensitive_wildcards() {
        let c = cells(&[
            ("A1", Value::Text("Alpha".into())),
            ("B1", Value::Text("first".into())),
            ("A2", Value::Text("Alpine".into())),
            ("B2", Value::Text("second".into())),
            ("A3", Value::Text("A*".into())),
            ("B3", Value::Text("literal star".into())),
        ]);
        for formula in [
            "=MATCH(\"alpha\",A1:A3,0)",
            "=MATCH(\"a*\",A1:A3,0)",
            "=MATCH(\"AL?HA\",A1:A3,0)",
        ] {
            assert_eq!(
                evaluate(formula, &c, "S"),
                Ok(Value::Number(1.0)),
                "{formula}"
            );
        }
        assert_eq!(
            evaluate("=MATCH(\"A~*\",A1:A3,0)", &c, "S"),
            Ok(Value::Number(3.0))
        );
        assert_eq!(
            evaluate("=VLOOKUP(\"al?ha\",A1:B3,2,FALSE)", &c, "S"),
            Ok(Value::Text("first".into()))
        );
        assert_eq!(
            evaluate("=VLOOKUP(\"A~*\",A1:B3,2,FALSE)", &c, "S"),
            Ok(Value::Text("literal star".into()))
        );
    }

    #[test]
    fn xlookup_and_xmatch_support_exact_forward_and_reverse_search() {
        let c = cells(&[
            ("A1", Value::Number(1.0)),
            ("A2", Value::Number(2.0)),
            ("A3", Value::Number(2.0)),
            ("B1", Value::Text("one".into())),
            ("B2", Value::Text("first two".into())),
            ("B3", Value::Text("last two".into())),
        ]);

        assert_eq!(
            evaluate("=XLOOKUP(2,A1:A3,B1:B3)", &c, "S"),
            Ok(Value::Text("first two".into()))
        );
        assert_eq!(
            evaluate("=XLOOKUP(2,A1:A3,B1:B3,1/0)", &c, "S"),
            Ok(Value::Text("first two".into()))
        );
        assert_eq!(
            evaluate("=XLOOKUP(2,A1:A3,B1:B3,\"missing\",0,-1)", &c, "S"),
            Ok(Value::Text("last two".into()))
        );
        assert_eq!(
            evaluate("=XLOOKUP(2,A1:A3,B1:B3,,0,-1)", &c, "S"),
            Ok(Value::Text("last two".into()))
        );
        assert_eq!(
            evaluate("=XLOOKUP(2,A1:A3,B1:B3,,,-1)", &c, "S"),
            Ok(Value::Text("last two".into()))
        );
        assert_eq!(
            evaluate("=XMATCH(2,A1:A3)", &c, "S"),
            Ok(Value::Number(2.0))
        );
        assert_eq!(
            evaluate("=XMATCH(2,A1:A3,0,-1)", &c, "S"),
            Ok(Value::Number(3.0))
        );
    }

    #[test]
    fn xlookup_not_found_modes_shapes_and_errors_are_explicit() {
        let c = cells(&[
            ("A1", Value::Number(1.0)),
            ("A2", Value::Number(2.0)),
            ("B1", Value::Text("one".into())),
            ("B2", Value::Text("two".into())),
            ("C1", Value::Text("top-left".into())),
            ("C2", Value::Text("bottom-left".into())),
            ("D1", Value::Text("top-right".into())),
            ("D2", Value::Text("bottom-right".into())),
            ("E1", Value::Error(FormulaError::NA)),
            ("F1", Value::Number(1.0)),
            ("G1", Value::Number(2.0)),
            ("F2", Value::Number(10.0)),
            ("G2", Value::Number(20.0)),
            ("H1", Value::Text("not blank".into())),
            ("H2", Value::Blank),
            ("I1", Value::Text("text key".into())),
            ("I2", Value::Text("blank key".into())),
        ]);
        assert_eq!(
            evaluate("=XLOOKUP(9,A1:A2,B1:B2)", &c, "S"),
            Err(FormulaError::NA)
        );
        assert_eq!(
            evaluate("=XLOOKUP(9,A1:A2,B1:B2,\"missing\")", &c, "S"),
            Ok(Value::Text("missing".into()))
        );
        assert_eq!(
            evaluate("=XLOOKUP(9,A1:A2,B1:B2,,0,-1)", &c, "S"),
            Err(FormulaError::NA)
        );
        assert_eq!(
            evaluate("=XLOOKUP(9,A1:A2,B1:B2,,,-1)", &c, "S"),
            Err(FormulaError::NA)
        );
        assert_eq!(
            evaluate("=XLOOKUP(,H1:H2,I1:I2)", &c, "S"),
            Ok(Value::Text("blank key".into()))
        );
        assert_eq!(
            evaluate("=XLOOKUP(2,F1:G1,F2:G2)", &c, "S"),
            Ok(Value::Number(20.0))
        );
        // Multi-column return is a formula array (no spill). The scalar
        // evaluate API keeps its local #VALUE! boundary for top-level arrays.
        assert_eq!(
            evaluate("=XLOOKUP(1,A1:A2,C1:D2)", &c, "S"),
            Err(FormulaError::Value)
        );
        assert_eq!(
            evaluate_result("=XLOOKUP(1,A1:A2,C1:D2)", &c, "S"),
            Ok(FormulaResult::Array(
                ArrayValue::new(vec![vec![
                    Value::Text("top-left".into()),
                    Value::Text("top-right".into()),
                ]])
                .unwrap()
            ))
        );
        assert_eq!(
            evaluate("=XLOOKUP(9,A1:A2,B1:B2,1/0)", &c, "S"),
            Err(FormulaError::Div0)
        );
        assert_eq!(
            evaluate("=XLOOKUP(1,A1:A2,B1:B1)", &c, "S"),
            Err(FormulaError::Value)
        );
        assert_eq!(
            evaluate("=XMATCH(1,C1:D2)", &c, "S"),
            Err(FormulaError::Value)
        );
        // Approximate match_mode 1 finds the exact hit here.
        assert_eq!(
            evaluate("=XLOOKUP(1,A1:A2,B1:B2,\"missing\",1)", &c, "S"),
            Ok(Value::Text("one".into()))
        );
        assert!(matches!(
            evaluate("=XMATCH(1,A1:A2,0,2)", &c, "S"),
            Err(FormulaError::Unsupported(_))
        ));
        assert_eq!(
            evaluate("=XLOOKUP(1,A1:A2,B1:B2,,-1)", &c, "S"),
            Ok(Value::Text("one".into()))
        );
        assert_eq!(
            evaluate("=XLOOKUP(\"o*\",B1:B2,A1:A2,,2)", &c, "S"),
            Ok(Value::Number(1.0))
        );
        for mode in [2, -2] {
            assert!(matches!(
                evaluate(
                    &format!("=XLOOKUP(1,A1:A2,B1:B2,\"missing\",0,{mode})"),
                    &c,
                    "S"
                ),
                Err(FormulaError::Unsupported(_))
            ));
        }
        assert_eq!(
            evaluate("=XLOOKUP(E1,A1:A2,B1:B2)", &c, "S"),
            Err(FormulaError::NA)
        );
    }
    #[test]
    fn criteria_functions_support_operators_wildcards_and_blanks() {
        let c = cells(&[
            ("A1", Value::Text("apple".into())),
            ("A2", Value::Text("apricot".into())),
            ("A3", Value::Text("banana".into())),
            ("A4", Value::Blank),
            ("A5", Value::Text(String::new())),
            ("A6", Value::Number(5.0)),
            ("A7", Value::Number(10.0)),
            ("A8", Value::Text("A*".into())),
            ("B1", Value::Number(10.0)),
            ("B2", Value::Number(20.0)),
            ("B3", Value::Number(30.0)),
            ("B4", Value::Number(40.0)),
            ("B5", Value::Number(50.0)),
            ("B6", Value::Number(5.0)),
            ("B7", Value::Number(10.0)),
            ("B8", Value::Number(80.0)),
        ]);
        for (formula, expected) in [
            ("=COUNTIF(A1:A3,\"a*\")", 2.0),
            ("=COUNTIF(A1:A8,\"A~*\")", 1.0),
            ("=COUNTIF(A1:A8,\"\")", 2.0),
            ("=COUNTIF(A6:A7,\">5\")", 1.0),
            ("=COUNTIF(A6:A7,\"=5\")", 1.0),
            ("=SUMIF(A1:A3,\"a*\",B1:B3)", 30.0),
            ("=SUMIF(A6:A7,\">5\")", 10.0),
            ("=AVERAGEIF(A6:A7,\">0\")", 7.5),
        ] {
            assert_eq!(number_in(formula, &c), expected, "{formula}");
        }
        assert_eq!(
            evaluate("=COUNTIF(A1:A8,\">=\")", &c, "S"),
            Err(FormulaError::Value)
        );
        assert_eq!(
            evaluate("=COUNTIF(A1:A8,\">*x\")", &c, "S"),
            Err(FormulaError::Value)
        );
        assert_eq!(
            evaluate("=COUNTIF(A1,\"apple\")", &c, "S"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(evaluate("=COUNTIF(1,1)", &c, "S"), Err(FormulaError::Value));
    }

    #[test]
    fn criteria_multi_functions_match_all_pairs_and_validate_shapes() {
        let c = cells(&[
            ("A1", Value::Text("north".into())),
            ("A2", Value::Text("north".into())),
            ("A3", Value::Text("south".into())),
            ("A4", Value::Text("south".into())),
            ("B1", Value::Number(1.0)),
            ("B2", Value::Number(2.0)),
            ("B3", Value::Number(3.0)),
            ("B4", Value::Number(4.0)),
            ("C1", Value::Text("paid".into())),
            ("C2", Value::Text("unpaid".into())),
            ("C3", Value::Text("paid".into())),
            ("C4", Value::Text("paid".into())),
        ]);
        assert_eq!(
            number_in("=COUNTIFS(A1:A4,\"north\",C1:C4,\"paid\")", &c),
            1.0
        );
        assert_eq!(
            number_in("=SUMIFS(B1:B4,A1:A4,\"south\",C1:C4,\"paid\")", &c),
            7.0
        );
        assert_eq!(
            number_in("=AVERAGEIFS(B1:B4,A1:A4,\"south\",C1:C4,\"paid\")", &c),
            3.5
        );
        assert_eq!(
            evaluate("=COUNTIFS(A1:A4,\"north\",C1:C3,\"paid\")", &c, "S"),
            Err(FormulaError::Value)
        );
        assert_eq!(
            evaluate("=COUNTIFS(A1:A4,\"north\",C1:C4)", &c, "S"),
            Err(FormulaError::Value)
        );
        assert_eq!(
            evaluate("=SUMIF(A1:A4,\"north\",B1:B3)", &c, "S"),
            Err(FormulaError::Value)
        );
        assert_eq!(
            evaluate("=AVERAGEIF(A1:A4,\"missing\",B1:B4)", &c, "S"),
            Err(FormulaError::Div0)
        );
    }

    #[test]
    fn countblank_and_minifs_handle_error_cells_by_range_role() {
        let c = cells(&[
            ("A1", Value::Text("skip".into())),
            ("A2", Value::Text("match".into())),
            ("B1", Value::Error(FormulaError::NA)),
            ("B2", Value::Number(7.0)),
        ]);
        assert_eq!(
            evaluate("=COUNTBLANK(A1:B2)", &c, "S"),
            Ok(Value::Number(0.0))
        );
        assert_eq!(
            evaluate("=MINIFS(B1:B2,A1:A2,\"match\")", &c, "S"),
            Ok(Value::Number(7.0))
        );
        assert_eq!(
            evaluate("=MINIFS(B1:B2,A1:A2,\"skip\")", &c, "S"),
            Err(FormulaError::NA)
        );
    }

    #[test]
    fn count_and_counta_ignore_error_cells_but_other_aggregates_propagate() {
        // Values from Microsoft's COUNT and COUNTA examples: a date serial,
        // 19, 22.24, TRUE, #DIV/0! and a blank in A2:A7.
        let c = cells(&[
            ("A2", Value::Number(39790.0)),
            ("A3", Value::Number(19.0)),
            ("A4", Value::Number(22.24)),
            ("A5", Value::Bool(true)),
            ("A6", Value::Error(FormulaError::Div0)),
        ]);
        for (formula, expected) in [
            ("=COUNT(A2:A7)", 3.0),
            ("=COUNT(A5:A7)", 0.0),
            ("=COUNT(A2:A7,2)", 4.0),
            ("=COUNTA(A2:A7)", 5.0),
            ("=COUNT(1,NA(),2)", 2.0),
            ("=COUNTA(1,NA())", 2.0),
        ] {
            assert_eq!(number_in(formula, &c), expected, "{formula}");
        }
        for formula in [
            "=SUM(A2:A7)",
            "=AVERAGE(A2:A7)",
            "=MIN(A2:A7)",
            "=MAX(A2:A7)",
        ] {
            assert_eq!(
                evaluate(formula, &c, "S"),
                Err(FormulaError::Div0),
                "{formula}"
            );
        }
    }

    #[test]
    fn criteria_functions_skip_error_cells_unless_the_criterion_is_that_error() {
        let c = cells(&[
            ("A1", Value::Text("x".into())),
            ("A2", Value::Error(FormulaError::NA)),
            ("A3", Value::Text("x".into())),
            ("A4", Value::Number(1.0)),
            ("B1", Value::Number(1.0)),
            ("B2", Value::Number(2.0)),
            ("B3", Value::Number(3.0)),
            ("B4", Value::Number(4.0)),
        ]);
        for (formula, expected) in [
            ("=COUNTIF(A1:A4,\"x\")", 2.0),
            ("=COUNTIF(A1:A4,\">0\")", 1.0),
            ("=COUNTIF(A1:A4,\"<>x\")", 2.0),
            ("=COUNTIF(A1:A4,\"#N/A\")", 1.0),
            ("=COUNTIF(A1:A4,\"#n/a\")", 1.0),
            ("=COUNTIF(A1:A4,NA())", 1.0),
            ("=COUNTIF(A1:A4,\"<>#N/A\")", 3.0),
            ("=COUNTIF(A1:A4,\"#DIV/0!\")", 0.0),
            ("=COUNTIF(A1:A4,\">#N/A\")", 0.0),
            ("=SUMIF(A1:A4,\"x\",B1:B4)", 4.0),
            ("=SUMIF(A1:A4,\"#N/A\",B1:B4)", 2.0),
            ("=SUMIFS(B1:B4,A1:A4,\"x\")", 4.0),
            ("=COUNTIFS(A1:A4,\"x\",B1:B4,\">1\")", 1.0),
            ("=AVERAGEIF(A1:A4,\"x\",B1:B4)", 2.0),
            ("=AVERAGEIFS(B1:B4,A1:A4,\"x\")", 2.0),
            ("=MAXIFS(B1:B4,A1:A4,\"x\")", 3.0),
            ("=MINIFS(B1:B4,A1:A4,\"x\")", 1.0),
        ] {
            assert_eq!(number_in(formula, &c), expected, "{formula}");
        }
        // A matched error in the summed range is still part of the result.
        let mut summed = c.clone();
        summed.insert("B2".into(), Value::Error(FormulaError::Div0));
        assert_eq!(
            evaluate("=SUMIF(A1:A4,\"<>x\",B1:B4)", &summed, "S"),
            Err(FormulaError::Div0)
        );
    }

    #[test]
    fn criteria_operands_compare_within_one_type_only() {
        let c = cells(&[
            ("A1", Value::Number(5.0)),
            ("A2", Value::Number(7.0)),
            ("A3", Value::Text("fig".into())),
            ("A4", Value::Text("kiwi".into())),
            ("A5", Value::Bool(true)),
            ("A6", Value::Text("TRUE".into())),
            ("A7", Value::Text("2".into())),
        ]);
        for (formula, expected) in [
            ("=COUNTIF(A1:A7,\"<>fig\")", 6.0),
            ("=COUNTIF(A1:A7,\">1\")", 2.0),
            ("=COUNTIF(A1:A7,\"<>5\")", 6.0),
            ("=COUNTIF(A7,2)", 0.0),
            ("=COUNTIF(A1:A7,\"TRUE\")", 1.0),
            ("=COUNTIF(A1:A7,TRUE)", 1.0),
            ("=COUNTIF(A1:A7,\">g\")", 2.0),
            ("=COUNTIF(A1:A7,\"<>~x\")", 7.0),
            ("=SUMIF(A3:A4,\">0\",A1:A2)", 0.0),
            ("=MAXIFS(A1:A2,A1:A2,\"<>fig\")", 7.0),
        ] {
            assert_eq!(number_in(formula, &c), expected, "{formula}");
        }
    }

    #[test]
    fn dates_and_sheet_qualified_refs() {
        assert_eq!(
            evaluate("=DATE(2024,1,1)", &HashMap::new(), "S"),
            Ok(Value::Number(45292.0))
        );
        assert_eq!(
            evaluate("=YEAR(DATE(2024,1,1))", &HashMap::new(), "S"),
            Ok(Value::Number(2024.0))
        );
        for (formula, expected) in [
            ("=DATE(1900,1,1)", 1.0),
            ("=DATE(1900,2,28)", 59.0),
            ("=DATE(1900,1,60)", 60.0),
            ("=DATE(1900,3,1)", 61.0),
            ("=DATE(0,1,1)", 1.0),
            ("=DAY(59)", 28.0),
            ("=DAY(60)", 29.0),
            ("=DAY(61)", 1.0),
            ("=YEAR(60)", 1900.0),
        ] {
            assert_eq!(number(formula), expected, "{formula}");
        }
        let c = cells(&[("Other!A1", Value::Number(9.0))]);
        assert_eq!(evaluate("=Other!A1+1", &c, "S"), Ok(Value::Number(10.0)));
        let c = cells(&[
            ("Data!A1", Value::Number(1.0)),
            ("Data!A2", Value::Number(2.0)),
            ("Other!A2", Value::Number(9.0)),
        ]);
        assert_eq!(
            evaluate("=SUM(Data!A1:A2)", &c, "S"),
            Ok(Value::Number(3.0))
        );
        assert_eq!(
            evaluate("=SUM(A1:Data!A2)", &c, "Data"),
            Ok(Value::Number(3.0))
        );
        assert!(matches!(
            evaluate("=SUM(Data!A1:Other!A2)", &c, "S"),
            Err(FormulaError::Unsupported(_))
        ));
    }
    #[test]
    fn array_functions_return_shaped_results() {
        let mut cells = HashMap::new();
        cells.insert("A1".into(), Value::Number(1.0));
        cells.insert("A2".into(), Value::Number(0.0));
        assert!(matches!(
            evaluate_result("=FILTER(A1:A2,A1:A2)", &cells, "S"),
            Ok(FormulaResult::Array(_))
        ));
        assert!(matches!(
            evaluate_result("=SORT(A1:A2)", &cells, "S"),
            Ok(FormulaResult::Array(_))
        ));
        assert!(matches!(
            evaluate_result("=UNIQUE(A1:A2)", &cells, "S"),
            Ok(FormulaResult::Array(_))
        ));
        assert_eq!(
            evaluate("=SORT(A1:A2)", &cells, "S"),
            Err(FormulaError::Value)
        );
    }

    // Excel has no negative zero, so neither the product nor the sum carries a sign.
    #[test]
    fn zero_product_and_its_sum_are_positive() {
        assert_eq!(number("=SUM(0*-1)").to_bits(), 0.0_f64.to_bits());
        assert_eq!(number("=0*-1").to_bits(), 0.0_f64.to_bits());
    }

    // Excel oracle findings of 2026-10-25 (COUNT typed values, AND/OR text in
    // references, SEARCH wildcards, INDEX 0, XLOOKUP #N/A) plus doc-derived
    // cases. Only those five findings were observed in Excel; the provenance
    // and extra cases are expected values from Microsoft's documentation.
    #[test]
    fn excel_oracle_findings_2026_10_25() {
        let c = cells(&[
            ("A1", Value::Number(1.0)),
            ("A2", Value::Bool(true)),
            ("A3", Value::Text("text".into())),
            ("B1", Value::Text("2".into())),
            ("D1", Value::Number(10.0)),
            ("D2", Value::Number(20.0)),
            ("E1", Value::Number(30.0)),
            ("E2", Value::Number(40.0)),
            ("F1", Value::Text(String::new())),
            ("F2", Value::Text("x".into())),
        ]);
        let eval = |formula: &str| evaluate(formula, &c, "S");
        // COUNT counts typed logicals and numeric text, not referenced ones.
        assert_eq!(eval("=COUNT(1,TRUE)"), Ok(Value::Number(2.0)));
        assert_eq!(eval("=COUNT(1,\"2\",\"x\",\"\")"), Ok(Value::Number(2.0)));
        assert_eq!(eval("=COUNT(A1:A3)"), Ok(Value::Number(1.0)));
        assert_eq!(eval("=COUNT(A2)"), Ok(Value::Number(0.0)));
        assert_eq!(eval("=COUNT(B1)"), Ok(Value::Number(0.0)));
        // INDEX over a range returns a reference, so its cell is not typed.
        assert_eq!(eval("=COUNT(INDEX(A1:A2,2,1))"), Ok(Value::Number(0.0)));
        assert_eq!(eval("=COUNT(INDEX(B1:B1,1,1))"), Ok(Value::Number(0.0)));
        assert_eq!(eval("=OR(TRUE,INDEX(A1:A3,3,1))"), Ok(Value::Bool(true)));
        // AND/OR ignore text and blanks inside references.
        assert_eq!(eval("=OR(A2:A3)"), Ok(Value::Bool(true)));
        assert_eq!(eval("=AND(A1:A3)"), Ok(Value::Bool(true)));
        assert_eq!(eval("=OR(FALSE,A3:A3)"), Ok(Value::Bool(false)));
        assert_eq!(eval("=AND(TRUE,A3)"), Ok(Value::Bool(true)));
        assert_eq!(eval("=OR(A3:A3)"), Err(FormulaError::Value));
        assert_eq!(eval("=OR(\"text\")"), Err(FormulaError::Value));
        // SEARCH wildcards.
        assert_eq!(eval("=SEARCH(\"*\",\"a*b\")"), Ok(Value::Number(1.0)));
        assert_eq!(eval("=SEARCH(\"b?d\",\"abcd\")"), Ok(Value::Number(2.0)));
        assert_eq!(eval("=SEARCH(\"C*E\",\"abcde\")"), Ok(Value::Number(3.0)));
        assert_eq!(eval("=SEARCH(\"~*\",\"a*b\")"), Ok(Value::Number(2.0)));
        assert_eq!(eval("=SEARCH(\"?\",\"abc\",2)"), Ok(Value::Number(2.0)));
        assert_eq!(eval("=SEARCH(\"a*\",\"xxabc\")"), Ok(Value::Number(3.0)));
        assert_eq!(eval("=SEARCH(\"x*\",\"abc\")"), Err(FormulaError::Value));
        // INDEX with 0 returns a whole column or row.
        assert_eq!(eval("=SUM(INDEX(D1:E2,0,2))"), Ok(Value::Number(70.0)));
        assert_eq!(eval("=SUM(INDEX(D1:E2,2,0))"), Ok(Value::Number(60.0)));
        assert_eq!(eval("=SUM(INDEX(D1:E2,0,0))"), Ok(Value::Number(100.0)));
        assert_eq!(eval("=INDEX(D1:E2,2,2)"), Ok(Value::Number(40.0)));
        assert_eq!(eval("=INDEX(D1:E2,-1,1)"), Err(FormulaError::Value));
        // A successful XLOOKUP over a referenced return array is a reference.
        // A scalar if_not_found fallback stays a direct value.
        assert_eq!(
            eval("=COUNT(XLOOKUP(1,A1:A1,A2:A2))"),
            Ok(Value::Number(0.0))
        );
        assert_eq!(
            eval("=COUNT(XLOOKUP(1,A1:A1,B1:B1))"),
            Ok(Value::Number(0.0))
        );
        assert_eq!(
            eval("=COUNT(XLOOKUP(1,A1:A1,D1:D1))"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            eval("=COUNT(XLOOKUP(9,A1:A1,A2:A2,TRUE))"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            eval("=COUNT(XLOOKUP(9,A1:A1,B1:B1,\"2\"))"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(
            eval("=COUNT(XLOOKUP(9,A1:A1,D1:D1,A2))"),
            Ok(Value::Number(0.0))
        );
        assert_eq!(eval("=XLOOKUP(1,A1:A1,A2:A2)"), Ok(Value::Bool(true)));
        assert_eq!(eval("=XLOOKUP(9,A1:A1,A2:A2,TRUE)"), Ok(Value::Bool(true)));
        assert_eq!(eval("=XLOOKUP(1,A1:A1,D1:D1)+1"), Ok(Value::Number(11.0)));
        assert_eq!(
            eval("=AND(XLOOKUP(1,A1:A1,A3:A3))"),
            Err(FormulaError::Value)
        );
        assert_eq!(
            eval("=OR(XLOOKUP(1,A1:A1,A3:A3))"),
            Err(FormulaError::Value)
        );
        assert_eq!(
            eval("=AND(TRUE,XLOOKUP(1,A1:A1,A3:A3))"),
            Ok(Value::Bool(true))
        );
        assert_eq!(
            eval("=OR(TRUE,XLOOKUP(1,A1:A1,A3:A3))"),
            Ok(Value::Bool(true))
        );
        assert_eq!(
            eval("=OR(FALSE,XLOOKUP(1,A1:A1,A3:A3))"),
            Ok(Value::Bool(false))
        );
        // IF and the other selection functions pass the chosen branch's
        // reference through. A scalar branch stays a direct value.
        assert_eq!(eval("=COUNT(IF(TRUE,A2))"), Ok(Value::Number(0.0)));
        assert_eq!(eval("=COUNT(IF(FALSE,A2,TRUE))"), Ok(Value::Number(1.0)));
        assert_eq!(eval("=COUNT(IF(TRUE,A1:A3))"), Ok(Value::Number(1.0)));
        assert_eq!(
            eval("=COUNT(IF(TRUE,XLOOKUP(1,A1:A1,A2:A2)))"),
            Ok(Value::Number(0.0))
        );
        assert_eq!(
            eval("=COUNT(IF(FALSE,XLOOKUP(1,A1:A1,A2:A2),TRUE))"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(eval("=COUNT(IFERROR(A2,0))"), Ok(Value::Number(0.0)));
        assert_eq!(eval("=COUNT(IFERROR(1/0,TRUE))"), Ok(Value::Number(1.0)));
        assert_eq!(
            eval("=COUNT(IFERROR(XLOOKUP(1,A1:A1,B1:B1),0))"),
            Ok(Value::Number(0.0))
        );
        assert_eq!(eval("=COUNT(IFNA(A2,0))"), Ok(Value::Number(0.0)));
        assert_eq!(eval("=COUNT(IFNA(NA(),TRUE))"), Ok(Value::Number(1.0)));
        assert_eq!(eval("=COUNT(IFS(TRUE,A2))"), Ok(Value::Number(0.0)));
        assert_eq!(
            eval("=COUNT(IFS(FALSE,A2,TRUE,TRUE))"),
            Ok(Value::Number(1.0))
        );
        assert_eq!(eval("=COUNT(SWITCH(1,1,A2))"), Ok(Value::Number(0.0)));
        assert_eq!(eval("=COUNT(SWITCH(1,2,A2,TRUE))"), Ok(Value::Number(1.0)));
        assert_eq!(eval("=AND(TRUE,IF(TRUE,A3))"), Ok(Value::Bool(true)));
        assert_eq!(eval("=OR(IF(TRUE,A3))"), Err(FormulaError::Value));
        // XLOOKUP over an empty or text-only lookup range is #N/A.
        assert_eq!(eval("=XLOOKUP(1,F1:F2,D1:D2)"), Err(FormulaError::NA));
        assert_eq!(eval("=XLOOKUP(1,G1:G2,D1:D2)"), Err(FormulaError::NA));
        assert_eq!(eval("=XMATCH(1,F1:F2)"), Err(FormulaError::NA));
        // Review parity cases: every AND/OR argument is evaluated, and COUNT
        // skips an error argument instead of returning it.
        assert_eq!(eval("=OR(A1:A3,\"x\")"), Err(FormulaError::Value));
        assert_eq!(eval("=OR(TRUE,1/0)"), Err(FormulaError::Div0));
        assert_eq!(eval("=AND(FALSE,1/0)"), Err(FormulaError::Div0));
        assert_eq!(eval("=COUNT(1,1/0)"), Ok(Value::Number(1.0)));
        assert_eq!(eval("=INDEX(D1:E2,1.9,1)"), Ok(Value::Number(10.0)));
        assert_eq!(eval("=SUM(INDEX(D1:E2,0.5,1))"), Ok(Value::Number(30.0)));
        assert_eq!(eval("=XLOOKUP(TRUE,A1:A2,D1:D2)"), Ok(Value::Number(20.0)));
        assert_eq!(eval("=MATCH(1,A2:A3,0)"), Err(FormulaError::NA));
        // Specialized readers see the plain value of a selected reference.
        let masked = cells(&[
            ("A1", Value::Number(1.0)),
            ("A2", Value::Bool(true)),
            ("C1", Value::Text("0000011".into())),
            ("D1", Value::Number(10.0)),
            ("D2", Value::Number(20.0)),
        ]);
        let eval_masked = |formula: &str| evaluate(formula, &masked, "S");
        assert_eq!(
            eval_masked("=WORKDAY.INTL(45002,1,IF(TRUE,C1))"),
            Ok(Value::Number(45005.0))
        );
        assert_eq!(
            eval_masked("=WORKDAY.INTL(45002,1,XLOOKUP(1,A1:A1,C1:C1))"),
            Ok(Value::Number(45005.0))
        );
        assert_eq!(
            eval_masked("=SUM(UNIQUE(D1:D2,IF(TRUE,A2)))"),
            Ok(Value::Number(30.0))
        );
    }

    // Workbook Forge profile: ROWS and COLUMNS measure a reference from its
    // addresses and still apply the 100,000-cell range limit. Rows 1..10000
    // by columns A..J are exactly 100,000 cells; one more row is over it.
    #[test]
    fn dimension_functions_apply_the_range_evaluation_limit() {
        let empty = cells(&[]);
        assert_eq!(
            evaluate("=ROWS(A1:J10000)", &empty, "Sheet1"),
            Ok(Value::Number(10000.0))
        );
        assert_eq!(
            evaluate("=COLUMNS(A1:J10000)", &empty, "Sheet1"),
            Ok(Value::Number(10.0))
        );
        assert_eq!(
            evaluate("=ROWS(A1:J10001)", &empty, "Sheet1"),
            Err(FormulaError::Num)
        );
        assert_eq!(
            evaluate("=COLUMNS(A1:J10001)", &empty, "Sheet1"),
            Err(FormulaError::Num)
        );
    }

    // Excel has no negative zero (Microsoft, "Floating-point arithmetic may
    // give inaccurate results in Excel"), so every zero result is positive.
    #[test]
    fn zero_results_are_never_negative() {
        let empty = HashMap::new();
        for formula in [
            "=-0",
            "=0*-1",
            "=0/-1",
            "=-1E-300*1E-300",
            "=-A1",
            "=MIN(-0,0)",
            "=MOD(-0,1)",
            "=--\"-0\"",
            "=IF(TRUE,-0)",
            "=PV(0,1,0,0)",
        ] {
            match evaluate(formula, &empty, "Sheet1") {
                Ok(Value::Number(value)) => {
                    assert!(value == 0.0 && value.is_sign_positive(), "{formula}")
                }
                result => panic!("{formula}: {result:?}"),
            }
        }
        match evaluate_result("=SEQUENCE(2)*-0", &empty, "Sheet1") {
            Ok(FormulaResult::Array(array)) => {
                assert!(
                    array.rows().iter().flatten().all(
                        |cell| matches!(cell, Value::Number(value) if value.is_sign_positive())
                    )
                )
            }
            result => panic!("{result:?}"),
        }
    }
}
