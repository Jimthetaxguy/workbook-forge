//! Everyday worksheet functions: scalar math, aggregates (including SUM,
//! AVERAGE, COUNT, AND/OR and COUNTBLANK), text, lookup, type/information
//! predicates, clock parts, cash-flow finance, TVM payment components
//! (FV/PV/PMT/IPMT/PPMT/CUMIPMT/CUMPRINC), NPER/depreciation/VDB,
//! WORKINGDAY*/NETWORKDAYS*, AMORLINC/AMORDEGRC, positional text/date
//! (LEFT…EOMONTH), TEXTBEFORE/TEXTAFTER (+ shared delimiter matches used by
//! TEXTSPLIT), MOD/QUOTIENT, coupon day-count (`DAYS360`/`YEARFRAC`/`COUP*` +
//! schedule/serial helpers), TEXTJOIN/CONCAT plus the shared bounded join
//! kernel, simple closed-form financial leftovers,
//! discount/maturity securities, coupon-bond pricing/duration/accrued
//! interest, and SUBTOTAL/AGGREGATE.
//!
//! Each function here states its Workbook Forge profile in the catalog's
//! semantic spec. The Python twin keeps matching helpers in
//! `python/workbook_forge/worksheet_functions.py`. Neither engine calls the
//! other.

use super::*;

use regex_syntax::ast::{self, Ast, ClassSetItem};
use std::collections::{HashMap, HashSet};
use std::sync::OnceLock;

/// Evaluate one argument. An Excel error becomes an error value so that the
/// caller decides which error comes first; a refusal still stops evaluation.
pub(super) fn argument(
    expression: &Expr,
    env: &Environment<'_>,
) -> Result<CalcValue, FormulaError> {
    match eval(expression, env) {
        Ok(value) => Ok(value),
        Err(error) if error.excel_code().is_some() => Ok(scalar(Value::Error(error))),
        Err(error) => Err(error),
    }
}

/// Left-to-right scalar argument precedence (Workbook Forge profile shared with
/// scalar math): evaluate every argument while holding Excel errors as values
/// (so a later `1/0` does not mask an earlier `#N/A`); refuse a range or array
/// as `#VALUE!`; then return the first error value in argument order.
pub(super) fn scalar_arguments(
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Vec<Value>, FormulaError> {
    scalar_arguments_with_omitted(args, env, |_| false)
}

/// Like [`scalar_arguments`], but `omitted_ok(index)` may treat `Missing` as blank.
pub(super) fn scalar_arguments_with_omitted(
    args: &[Expr],
    env: &Environment<'_>,
    mut omitted_ok: impl FnMut(usize) -> bool,
) -> Result<Vec<Value>, FormulaError> {
    let mut values = Vec::with_capacity(args.len());
    let mut has_range = false;
    for (index, expression) in args.iter().enumerate() {
        match expression {
            // Hold an omitted required slot as #VALUE! so argument order is
            // preserved against later formula errors (same as evaluating
            // Missing through `argument`).
            Expr::Missing if omitted_ok(index) => values.push(Value::Blank),
            Expr::Missing => values.push(Value::Error(FormulaError::Value)),
            _ => match argument(expression, env)? {
                CalcValue::Scalar(value) | CalcValue::Referenced(value) => values.push(value),
                CalcValue::Range(_) | CalcValue::Array(_) => has_range = true,
            },
        }
    }
    if has_range {
        return Err(FormulaError::Value);
    }
    for value in &values {
        propagate_value_error(value)?;
    }
    Ok(values)
}

/// Scalar arguments coerced to numbers left to right with the shared coercer.
pub(super) fn number_arguments(
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Vec<f64>, FormulaError> {
    number_arguments_with_omitted(args, env, |_| false)
}

/// Like [`number_arguments`], but `omitted_ok(index)` may treat `Missing` as blank.
pub(super) fn number_arguments_with_omitted(
    args: &[Expr],
    env: &Environment<'_>,
    omitted_ok: impl FnMut(usize) -> bool,
) -> Result<Vec<f64>, FormulaError> {
    scalar_arguments_with_omitted(args, env, omitted_ok)?
        .iter()
        .map(to_number)
        .collect()
}

/// A finite result; a zero result carries no sign.
/// Excel's power rule, shared by `POWER` and the `^` operator; `None` is `#NUM!`.
///
/// Excel for Mac 16.118 (observed 2026-12-20) returns `#NUM!` for
/// `POWER(0,0)`, and for a negative base returns the real odd root when the
/// exponent is the reciprocal of an odd integer: `POWER(-8,1/3)` is
/// `-1.9999999999999998`. That root is formed as `-exp(exponent * ln|base|)`,
/// which reproduces Excel's last digit where `powf` would give exactly 2. Any
/// other fractional exponent of a negative base, and any result that is not
/// finite, stays `#NUM!`. The `^` operator was not itself observed; it follows
/// POWER's observed results so the two stay equal.
pub(crate) fn excel_power(base: f64, exponent: f64) -> Option<f64> {
    if base == 0.0 && exponent == 0.0 {
        return None;
    }
    if base < 0.0 && exponent.is_finite() && exponent.fract() != 0.0 {
        // The exponent counts as 1/n when it is the binary64 nearest 1/n:
        // 1/(1/49) is 48.99999999999999, so test the round trip, not 1/exponent.
        let root = (1.0 / exponent).round();
        if root.is_finite() && root % 2.0 != 0.0 && 1.0 / root == exponent {
            let magnitude = (exponent * (-base).ln()).exp();
            return magnitude.is_finite().then_some(-magnitude);
        }
        return None;
    }
    let result = base.powf(exponent);
    result.is_finite().then_some(result)
}

fn finite_number(result: f64) -> Result<Value, FormulaError> {
    if !result.is_finite() {
        Err(FormulaError::Num)
    } else if result == 0.0 {
        Ok(Value::Number(0.0))
    } else {
        Ok(Value::Number(result))
    }
}

/// How many whole multiples of `significance` the rounded number holds.
///
/// The quotient is rounded to a whole number by the evaluator's directed
/// rounding rule, so a quotient within `BOUNDARY_STEPS` binary64 values of a
/// whole number is that whole number: 0.3/0.1 is three multiples, not 2.99.
fn multiple_count(number: f64, significance: f64, upward: bool) -> Result<f64, FormulaError> {
    let quotient = number / significance;
    if !quotient.is_finite() {
        return Err(FormulaError::Num);
    }
    let mode = if (quotient > 0.0) == upward {
        "away-from-zero"
    } else {
        "toward-zero"
    };
    round_to_precision(quotient, 0, mode)
}

/// `count` multiples of `significance` as one binary64 product.
///
/// A product that is not a whole number and lies within `BOUNDARY_STEPS`
/// binary64 values of its own 15-significant-digit decimal is returned as
/// that decimal, so 15 multiples of 0.1 are 1.5 and not 1.5000000000000002.
fn multiple_product(count: f64, significance: f64) -> Result<Value, FormulaError> {
    let product = count * significance;
    if !product.is_finite() {
        return Err(FormulaError::Num);
    }
    if product == 0.0 || product.fract() == 0.0 {
        return finite_number(product);
    }
    let magnitude = product.abs();
    let written = format!("{magnitude:.14e}");
    if steps_to(magnitude, &written) <= BOUNDARY_STEPS {
        let decimal: f64 = written.parse().map_err(|_| FormulaError::Num)?;
        return finite_number(decimal.copysign(product));
    }
    finite_number(product)
}

fn rounded_multiple(name: &str, numbers: &[f64]) -> Result<Value, FormulaError> {
    let number = numbers[0];
    match name {
        "CEILING" | "FLOOR" => {
            let significance = numbers[1];
            if significance == 0.0 {
                return if name == "CEILING" {
                    Ok(Value::Number(0.0))
                } else {
                    Err(FormulaError::Div0)
                };
            }
            if number > 0.0 && significance < 0.0 {
                return Err(FormulaError::Num);
            }
            let count = multiple_count(number, significance, name == "CEILING")?;
            multiple_product(count, significance)
        }
        "CEILING.MATH" | "FLOOR.MATH" | "CEILING.PRECISE" | "FLOOR.PRECISE" | "ISO.CEILING" => {
            let significance = numbers.get(1).copied().unwrap_or(1.0).abs();
            let mode = if matches!(name, "CEILING.MATH" | "FLOOR.MATH") {
                numbers.get(2).copied().unwrap_or(0.0)
            } else {
                0.0
            };
            if significance == 0.0 {
                return Ok(Value::Number(0.0));
            }
            // PRECISE / ISO.CEILING always use abs(significance) and no mode.
            // A nonzero MATH mode reverses the direction for negative numbers only.
            let reversed = number < 0.0 && mode != 0.0;
            let ceiling = matches!(name, "CEILING.MATH" | "CEILING.PRECISE" | "ISO.CEILING");
            let upward = ceiling != reversed;
            let count = multiple_count(number, significance, upward)?;
            multiple_product(count, significance)
        }
        _ => {
            // MROUND rounds the computed binary64 quotient half away from zero.
            let multiple = numbers[1];
            if (number > 0.0 && multiple < 0.0) || (number < 0.0 && multiple > 0.0) {
                return Err(FormulaError::Num);
            }
            if number == 0.0 || multiple == 0.0 {
                return Ok(Value::Number(0.0));
            }
            let quotient = number / multiple;
            if !quotient.is_finite() {
                return Err(FormulaError::Num);
            }
            let lower = quotient.floor();
            let count = if quotient - lower >= 0.5 {
                lower + 1.0
            } else {
                lower
            };
            multiple_product(count, multiple)
        }
    }
}

#[inline(never)]
pub(super) fn scalar_math_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let (min, max) = match name {
        "PI" | "TRUE" | "FALSE" => (0, 0),
        "SQRT" | "EXP" | "LN" | "LOG10" | "SIGN" | "SIN" | "COS" | "TAN" | "ASIN" | "ACOS"
        | "ATAN" | "SINH" | "COSH" | "TANH" | "ASINH" | "ACOSH" | "ATANH" | "COT" | "CSC"
        | "SEC" | "ACOT" | "COTH" | "CSCH" | "SECH" | "ACOTH" | "DEGREES" | "RADIANS" => (1, 1),
        "LOG" => (1, 2),
        "CEILING.MATH" | "FLOOR.MATH" => (1, 3),
        "CEILING.PRECISE" | "FLOOR.PRECISE" | "ISO.CEILING" => (1, 2),
        _ => (2, 2),
    };
    arity(name, args, min, max)?;
    let numbers = number_arguments(args, env)?;
    match name {
        "PI" => Ok(Value::Number(std::f64::consts::PI)),
        "TRUE" => Ok(Value::Bool(true)),
        "FALSE" => Ok(Value::Bool(false)),
        "SQRT" => {
            if numbers[0] < 0.0 {
                return Err(FormulaError::Num);
            }
            finite_number(numbers[0].sqrt())
        }
        "POWER" => excel_power(numbers[0], numbers[1])
            .ok_or(FormulaError::Num)
            .and_then(finite_number),
        "EXP" => finite_number(numbers[0].exp()),
        "LN" | "LOG10" => {
            if numbers[0] <= 0.0 {
                return Err(FormulaError::Num);
            }
            finite_number(if name == "LN" {
                numbers[0].ln()
            } else {
                numbers[0].log10()
            })
        }
        "LOG" => {
            let number = numbers[0];
            let base = numbers.get(1).copied().unwrap_or(10.0);
            if number <= 0.0 || base <= 0.0 {
                return Err(FormulaError::Num);
            }
            if base == 1.0 {
                return Err(FormulaError::Div0);
            }
            finite_number(if base == 10.0 {
                number.log10()
            } else if base == 2.0 {
                number.log2()
            } else {
                number.ln() / base.ln()
            })
        }
        "SIN" | "COS" | "TAN" | "ASIN" | "ACOS" | "ATAN" | "SINH" | "COSH" | "TANH" | "ASINH"
        | "ACOSH" | "ATANH" | "COT" | "CSC" | "SEC" | "ACOT" | "COTH" | "CSCH" | "SECH"
        | "ACOTH" | "ATAN2" | "DEGREES" | "RADIANS" => trig_call(name, &numbers),
        "SIGN" => Ok(Value::Number(if numbers[0] > 0.0 {
            1.0
        } else if numbers[0] < 0.0 {
            -1.0
        } else {
            0.0
        })),
        _ => rounded_multiple(name, &numbers),
    }
}

/// Magnitude bound Microsoft documents for the circular reciprocal pages
/// (COT, CSC, SEC): `|number|` must be less than `2^27`. Excel does not apply
/// it to COTH, CSCH or SECH (observed in Excel for Mac 16.118, 2026-12-20).
const TRIG_MAGNITUDE_LIMIT: f64 = (1u64 << 27) as f64;

/// Circular, hyperbolic and reciprocal trigonometry and degree/radian conversion.
///
/// `ASIN` and `ACOS` reject an argument outside -1 to 1 with `#NUM!`. `ACOSH`
/// rejects a number below 1, and `ATANH` rejects a number outside the open
/// interval (-1, 1). `ACOTH` rejects when the absolute value is not greater
/// than 1. Microsoft states those domains and does not always name the errors.
/// `ATAN2(0, 0)` and `COT(0)` are `#DIV/0!`, which Microsoft documents.
/// The circular reciprocals `COT`, `CSC` and `SEC` keep the `|number| < 2^27`
/// bound Microsoft documents. Excel for Mac 16.118 applies no such bound to
/// `COTH`, `CSCH` and `SECH` (observed 2026-12-20): where `sinh` or `cosh`
/// overflows, `COTH` returns the sign of the number and `CSCH` and `SECH`
/// return 0, their limits. `DEGREES` and `RADIANS` use the same pi as `PI()`. `ATAN2` takes Excel's
/// order, x then y. `ACOT` returns an angle in `[0, pi]` as `pi/2 - atan(number)`.
fn trig_call(name: &str, numbers: &[f64]) -> Result<Value, FormulaError> {
    if matches!(name, "ASIN" | "ACOS") && !(-1.0..=1.0).contains(&numbers[0]) {
        return Err(FormulaError::Num);
    }
    if name == "ACOSH" && numbers[0] < 1.0 {
        return Err(FormulaError::Num);
    }
    if name == "ATANH" && !(numbers[0] > -1.0 && numbers[0] < 1.0) {
        return Err(FormulaError::Num);
    }
    if name == "ACOTH" && numbers[0].abs() <= 1.0 {
        return Err(FormulaError::Num);
    }
    if matches!(name, "COT" | "CSC" | "SEC") && numbers[0].abs() >= TRIG_MAGNITUDE_LIMIT {
        return Err(FormulaError::Num);
    }
    if name == "ATAN2" && numbers[0] == 0.0 && numbers[1] == 0.0 {
        return Err(FormulaError::Div0);
    }
    if matches!(name, "COT" | "CSC" | "COTH" | "CSCH") && numbers[0] == 0.0 {
        return Err(FormulaError::Div0);
    }
    let result = match name {
        "SIN" => numbers[0].sin(),
        "COS" => numbers[0].cos(),
        "TAN" => numbers[0].tan(),
        "ASIN" => numbers[0].asin(),
        "ACOS" => numbers[0].acos(),
        "ATAN" => numbers[0].atan(),
        "SINH" => numbers[0].sinh(),
        "COSH" => numbers[0].cosh(),
        "TANH" => numbers[0].tanh(),
        "ASINH" => numbers[0].asinh(),
        "ACOSH" => numbers[0].acosh(),
        "ATANH" => numbers[0].atanh(),
        "COT" => {
            let sine = numbers[0].sin();
            if sine == 0.0 {
                return Err(FormulaError::Div0);
            }
            numbers[0].cos() / sine
        }
        "CSC" => {
            let sine = numbers[0].sin();
            if sine == 0.0 {
                return Err(FormulaError::Div0);
            }
            1.0 / sine
        }
        "SEC" => {
            let cosine = numbers[0].cos();
            if cosine == 0.0 {
                return Err(FormulaError::Div0);
            }
            1.0 / cosine
        }
        // Microsoft: result in [0, pi]. pi/2 - atan(x) maps all reals into that range.
        "ACOT" => (std::f64::consts::PI / 2.0) - numbers[0].atan(),
        "COTH" => {
            let sinh = numbers[0].sinh();
            if sinh == 0.0 {
                return Err(FormulaError::Div0);
            }
            // Where sinh and cosh overflow, coth(x) has reached its limit,
            // the sign of x (Excel: COTH(2^27) = 1).
            let cosh = numbers[0].cosh();
            if !sinh.is_finite() || !cosh.is_finite() {
                numbers[0].signum()
            } else {
                cosh / sinh
            }
        }
        "CSCH" => {
            let sinh = numbers[0].sinh();
            if sinh == 0.0 {
                return Err(FormulaError::Div0);
            }
            // Where sinh overflows, csch(x) has reached its limit, 0
            // (Excel: CSCH(2^27) = 0).
            if !sinh.is_finite() { 0.0 } else { 1.0 / sinh }
        }
        "SECH" => {
            // Where cosh overflows, sech(x) has reached its limit, 0
            // (Excel: SECH(200000000) = 0).
            let cosh = numbers[0].cosh();
            if !cosh.is_finite() { 0.0 } else { 1.0 / cosh }
        }
        // 0.5 * ln((x+1)/(x-1)) for |x| > 1.
        "ACOTH" => 0.5 * ((numbers[0] + 1.0) / (numbers[0] - 1.0)).ln(),
        // Excel ATAN2(x_num, y_num); f64::atan2 takes y, then x.
        // A signed zero is the same coordinate as zero. Leaving the sign on
        // would make atan2 return -pi, which Microsoft's range excludes.
        "ATAN2" => {
            let x = if numbers[0] == 0.0 { 0.0 } else { numbers[0] };
            let y = if numbers[1] == 0.0 { 0.0 } else { numbers[1] };
            y.atan2(x)
        }
        // Form the factor first. angle * 180, or angle * pi, can overflow
        // when the converted value still fits in binary64.
        "DEGREES" => numbers[0] * (180.0 / std::f64::consts::PI),
        "RADIANS" => numbers[0] * (std::f64::consts::PI / 180.0),
        _ => unreachable!("trig_call name is a circular, hyperbolic or reciprocal function"),
    };
    finite_number(result)
}

/// XOR: TRUE when an odd number of logical values are TRUE.
///
/// Text and empty cells inside an array or reference are ignored, as for AND
/// and OR. Every argument is evaluated, in order.
#[inline(never)]
pub(super) fn xor_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("XOR", args, 1, 254)?;
    let mut tested = false;
    let mut result = false;
    for expression in args {
        let evaluated = argument(expression, env)?;
        let referenced = keeps_reference(expression, &evaluated);
        for value in flatten(evaluated) {
            if referenced && matches!(value, Value::Text(_) | Value::Blank) {
                continue;
            }
            tested = true;
            result ^= truthy(&value)?;
        }
    }
    if !tested {
        return Err(FormulaError::Value);
    }
    Ok(Value::Bool(result))
}

/// One scalar argument. A range or array is `#VALUE!`; an error is returned.
fn scalar_argument(expression: &Expr, env: &Environment<'_>) -> Result<Value, FormulaError> {
    match eval(expression, env)? {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => {
            propagate_value_error(&value)?;
            Ok(value)
        }
        CalcValue::Range(_) | CalcValue::Array(_) => Err(FormulaError::Value),
    }
}

/// One scalar argument coerced to a number with the shared coercer.
fn number_argument(expression: &Expr, env: &Environment<'_>) -> Result<f64, FormulaError> {
    to_number(&scalar_argument(expression, env)?)
}

/// Text that an aggregate reads as a number when it is typed directly as an
/// argument: an optional sign, digits with an optional decimal point, and an
/// optional exponent. Surrounding spaces, tabs and line breaks are ignored.
fn plain_number_text(text: &str) -> Option<f64> {
    let text = text.trim_matches([' ', '\t', '\r', '\n']);
    let bytes = text.as_bytes();
    let digits_from = |start: usize| {
        bytes[start..]
            .iter()
            .take_while(|byte| byte.is_ascii_digit())
            .count()
    };
    let mut index = usize::from(matches!(bytes.first(), Some(b'+' | b'-')));
    let whole = digits_from(index);
    index += whole;
    let mut fraction = 0;
    if bytes.get(index) == Some(&b'.') {
        index += 1;
        fraction = digits_from(index);
        index += fraction;
    }
    if whole == 0 && fraction == 0 {
        return None;
    }
    if matches!(bytes.get(index), Some(b'e' | b'E')) {
        index += 1;
        if matches!(bytes.get(index), Some(b'+' | b'-')) {
            index += 1;
        }
        let exponent = digits_from(index);
        if exponent == 0 {
            return None;
        }
        index += exponent;
    }
    if index != bytes.len() {
        return None;
    }
    text.parse::<f64>().ok().filter(|number| number.is_finite())
}

/// Append the numbers an aggregate reads from one argument.
///
/// Typed directly, numbers, logical values and plain numeric text count and
/// other text is `#VALUE!`. Inside a reference or array only numbers count.
/// An error value anywhere is returned, the first one in reading order.
fn collect_numbers(
    expression: &Expr,
    env: &Environment<'_>,
    numbers: &mut Vec<f64>,
) -> Result<(), FormulaError> {
    let evaluated = eval(expression, env)?;
    let referenced = keeps_reference(expression, &evaluated);
    for value in flatten(evaluated) {
        match value {
            Value::Error(error) => return Err(error),
            Value::Number(number) => numbers.push(number),
            Value::Bool(flag) if !referenced => numbers.push(if flag { 1.0 } else { 0.0 }),
            Value::Text(text) if !referenced => {
                numbers.push(plain_number_text(&text).ok_or(FormulaError::Value)?);
            }
            _ => {}
        }
    }
    Ok(())
}

/// The median of numbers already sorted in ascending order.
fn sorted_median(sorted: &[f64]) -> f64 {
    let middle = sorted.len() / 2;
    if sorted.len() % 2 == 1 {
        return sorted[middle];
    }
    let (low, high) = (sorted[middle - 1], sorted[middle]);
    let sum = low + high;
    if sum.is_finite() {
        sum / 2.0
    } else {
        low / 2.0 + high / 2.0
    }
}

/// The most frequent number; among equally frequent numbers, the one that
/// appears first. `None` when no number repeats.
fn first_mode(numbers: &[f64]) -> Option<f64> {
    let mut seen: HashMap<u64, (usize, usize)> = HashMap::new();
    for (index, number) in numbers.iter().enumerate() {
        // Negative zero and zero are one value.
        let key = if *number == 0.0 { 0.0_f64 } else { *number }.to_bits();
        seen.entry(key).or_insert((0, index)).0 += 1;
    }
    seen.values()
        .filter(|(count, _)| *count > 1)
        .max_by(|left, right| left.0.cmp(&right.0).then(right.1.cmp(&left.1)))
        .map(|(_, first)| numbers[*first])
}

/// AND / OR: TRUE when every / any logical value is TRUE.
#[inline(never)]
pub(super) fn and_or_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 1, 255)?;
    let want = name == "AND";
    // Microsoft: text and empty cells inside an array or reference are
    // ignored; with no logical value left the result is #VALUE!. Every
    // argument is evaluated, so a later error or a typed non-logical text
    // still decides the result after an earlier deciding value.
    let mut tested = false;
    let mut decided = false;
    for arg in args {
        let evaluated = eval(arg, env)?;
        let referenced = keeps_reference(arg, &evaluated);
        for value in flatten(evaluated) {
            if referenced && matches!(value, Value::Text(_) | Value::Blank) {
                continue;
            }
            tested = true;
            if truthy(&value)? != want {
                decided = true;
            }
        }
    }
    if !tested {
        return Err(FormulaError::Value);
    }
    Ok(Value::Bool(if decided { !want } else { want }))
}

/// COUNT: how many arguments are numbers under the shared reference rule.
#[inline(never)]
pub(super) fn count_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 1, 255)?;
    // Microsoft: error values and text that cannot be read as a number are
    // not counted. Inside a reference or array only numbers count; typed
    // directly, logical values and numeric text count too, so COUNT(1,TRUE)
    // is 2. The primitive profile keeps its documented legacy rule of
    // coercing every argument like a reference.
    let mut count = 0usize;
    for argument in args {
        let evaluated = match eval(argument, env) {
            Ok(evaluated) => evaluated,
            // An Excel error argument, such as 1/0, is not counted.
            Err(error) if error.excel_code().is_some() => continue,
            Err(error) => return Err(error),
        };
        let referenced = env.primitive_value_profile || keeps_reference(argument, &evaluated);
        for value in flatten(evaluated) {
            count += match value {
                Value::Number(_) => 1,
                Value::Bool(_) if !referenced => 1,
                Value::Text(text)
                    if !referenced
                        && !text.trim().is_empty()
                        && to_number(&Value::Text(text.clone())).is_ok() =>
                {
                    1
                }
                _ => 0,
            };
        }
    }
    Ok(Value::Number(count as f64))
}

/// SUM: add numbers with the shared reference rule used by AVERAGE.
#[inline(never)]
pub(super) fn sum_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("SUM", args, 1, 255)?;
    let mut numbers = Vec::new();
    for argument in args {
        // Microsoft: text and logical values typed directly are
        // converted; in a cell reference they are ignored. A cell,
        // INDEX over a range (second mark) and a one-cell reference
        // selected by IF, IFERROR, IFNA, IFS, SWITCH, CHOOSE or
        // XLOOKUP are references here. INDEX over a typed value stays
        // typed.
        let (evaluated, selected) = eval_sum_argument(argument, env)?;
        let referenced = env.primitive_value_profile || selected;
        for value in flatten(evaluated) {
            if let Value::Error(error) = value {
                return Err(error);
            }
            if referenced && !matches!(value, Value::Number(_)) {
                continue;
            }
            numbers.push(to_number(&value)?);
        }
    }
    Ok(Value::Number(
        numbers.iter().fold(0.0, |total, value| total + value),
    ))
}

/// AVERAGE: mean of numbers with the same reference rule as SUM.
#[inline(never)]
pub(super) fn average_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("AVERAGE", args, 1, 255)?;
    let mut total = 0.0;
    let mut count = 0usize;
    for argument in args {
        // The same reference rule as SUM, including a one-cell
        // reference selected by IF, CHOOSE or XLOOKUP and INDEX over
        // a range.
        let (evaluated, selected) = eval_sum_argument(argument, env)?;
        let referenced = env.primitive_value_profile || selected;
        for value in flatten(evaluated) {
            if let Value::Error(error) = value {
                return Err(error);
            }
            if referenced && !matches!(value, Value::Number(_)) {
                continue;
            }
            if let Value::Text(text) = &value {
                let text = text.trim_matches([' ', '\t', '\r', '\n']);
                if text.is_empty()
                    || !text
                        .bytes()
                        .all(|c| c.is_ascii_digit() || b".+-eE".contains(&c))
                {
                    return Err(FormulaError::Value);
                }
            }
            total += to_number(&value)?;
            count += 1;
        }
    }
    if count == 0 {
        return Err(FormulaError::Div0);
    }
    if !total.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(Value::Number(total / count as f64))
}

/// COUNTBLANK: count blank cells and empty text in a range, array or scalar.
#[inline(never)]
pub(super) fn countblank_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("COUNTBLANK", args, 1, 1)?;
    let evaluated = eval(&args[0], env)?;
    let cells = match evaluated {
        CalcValue::Range(rows) => rows.into_iter().flatten().collect::<Vec<_>>(),
        CalcValue::Array(array) => array.rows.into_iter().flatten().collect::<Vec<_>>(),
        CalcValue::Scalar(Value::Error(error)) | CalcValue::Referenced(Value::Error(error)) => {
            return Err(error);
        }
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => vec![value],
    };
    let count = cells
        .iter()
        .filter(|value| {
            matches!(value, Value::Blank) || matches!(value, Value::Text(text) if text.is_empty())
        })
        .count();
    Ok(Value::Number(count as f64))
}

/// PRODUCT, SUMSQ, MEDIAN, MODE*, STDEV*/VAR* aliases, DEVSQ, means, SKEW*, KURT.
#[inline(never)]
pub(super) fn aggregate_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let max = if matches!(
        name,
        "PRODUCT"
            | "SUMSQ"
            | "MEDIAN"
            | "DEVSQ"
            | "AVEDEV"
            | "GEOMEAN"
            | "HARMEAN"
            | "SKEW"
            | "SKEW.P"
            | "KURT"
    ) {
        255
    } else {
        254
    };
    arity(name, args, 1, max)?;
    let mut numbers = Vec::new();
    for expression in args {
        collect_numbers(expression, env, &mut numbers)?;
    }
    match name {
        "PRODUCT" => {
            if numbers.is_empty() {
                return Ok(Value::Number(0.0));
            }
            finite_number(numbers.iter().fold(1.0, |product, number| product * number))
        }
        "SUMSQ" => finite_number(
            numbers
                .iter()
                .fold(0.0, |total, number| total + number * number),
        ),
        "MEDIAN" => {
            if numbers.is_empty() {
                return Err(FormulaError::Num);
            }
            numbers.sort_by(f64::total_cmp);
            finite_number(sorted_median(&numbers))
        }
        "MODE.SNGL" | "MODE" => first_mode(&numbers)
            .ok_or(FormulaError::NA)
            .and_then(finite_number),
        "DEVSQ" => {
            if numbers.is_empty() {
                return Err(FormulaError::Num);
            }
            let mean = numbers.iter().sum::<f64>() / numbers.len() as f64;
            finite_number(
                numbers
                    .iter()
                    .map(|number| {
                        let deviation = number - mean;
                        deviation * deviation
                    })
                    .sum(),
            )
        }
        "AVEDEV" => {
            if numbers.is_empty() {
                return Err(FormulaError::Num);
            }
            let mean = numbers.iter().sum::<f64>() / numbers.len() as f64;
            finite_number(
                numbers
                    .iter()
                    .map(|number| (number - mean).abs())
                    .sum::<f64>()
                    / numbers.len() as f64,
            )
        }
        "GEOMEAN" => {
            if numbers.is_empty() || numbers.iter().any(|number| *number <= 0.0) {
                return Err(FormulaError::Num);
            }
            finite_number(
                (numbers.iter().map(|number| number.ln()).sum::<f64>() / numbers.len() as f64)
                    .exp(),
            )
        }
        "HARMEAN" => {
            if numbers.is_empty() || numbers.iter().any(|number| *number <= 0.0) {
                return Err(FormulaError::Num);
            }
            finite_number(
                numbers.len() as f64 / numbers.iter().map(|number| 1.0 / number).sum::<f64>(),
            )
        }
        "SKEW" | "SKEW.P" => {
            let count = numbers.len();
            if count < 3 {
                return Err(FormulaError::Div0);
            }
            let mean = numbers.iter().sum::<f64>() / count as f64;
            if name == "SKEW" {
                let sample_var = numbers
                    .iter()
                    .map(|number| {
                        let deviation = number - mean;
                        deviation * deviation
                    })
                    .sum::<f64>()
                    / (count - 1) as f64;
                if sample_var <= 0.0 {
                    return Err(FormulaError::Div0);
                }
                let stdev = sample_var.sqrt();
                let cubed = numbers
                    .iter()
                    .map(|number| ((number - mean) / stdev).powi(3))
                    .sum::<f64>();
                finite_number(count as f64 / ((count - 1) * (count - 2)) as f64 * cubed)
            } else {
                let pop_var = numbers
                    .iter()
                    .map(|number| {
                        let deviation = number - mean;
                        deviation * deviation
                    })
                    .sum::<f64>()
                    / count as f64;
                if pop_var <= 0.0 {
                    return Err(FormulaError::Div0);
                }
                let stdev = pop_var.sqrt();
                let cubed = numbers
                    .iter()
                    .map(|number| ((number - mean) / stdev).powi(3))
                    .sum::<f64>();
                finite_number(cubed / count as f64)
            }
        }
        "KURT" => {
            let count = numbers.len();
            if count < 4 {
                return Err(FormulaError::Div0);
            }
            let mean = numbers.iter().sum::<f64>() / count as f64;
            let sample_var = numbers
                .iter()
                .map(|number| {
                    let deviation = number - mean;
                    deviation * deviation
                })
                .sum::<f64>()
                / (count - 1) as f64;
            if sample_var <= 0.0 {
                return Err(FormulaError::Div0);
            }
            let stdev = sample_var.sqrt();
            let fourth = numbers
                .iter()
                .map(|number| ((number - mean) / stdev).powi(4))
                .sum::<f64>();
            let n = count as f64;
            finite_number(
                n * (n + 1.0) / ((n - 1.0) * (n - 2.0) * (n - 3.0)) * fourth
                    - 3.0 * (n - 1.0).powi(2) / ((n - 2.0) * (n - 3.0)),
            )
        }
        _ => variance_or_stdev(
            &numbers,
            matches!(name, "STDEV.S" | "VAR.S" | "STDEV" | "VAR"),
            name.starts_with("STDEV"),
        ),
    }
}

/// LARGE and SMALL: the k-th largest or smallest number.
#[inline(never)]
pub(super) fn order_statistic_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 2, 2)?;
    let mut numbers = Vec::new();
    collect_numbers(&args[0], env, &mut numbers)?;
    let position = number_argument(&args[1], env)?;
    if position.fract() != 0.0 || position < 1.0 || position > numbers.len() as f64 {
        return Err(FormulaError::Num);
    }
    numbers.sort_by(f64::total_cmp);
    let position = position as usize;
    let index = if name == "LARGE" {
        numbers.len() - position
    } else {
        position - 1
    };
    finite_number(numbers[index])
}

/// RANK.EQ, RANK and RANK.AVG over a reference or array of numbers.
#[inline(never)]
pub(super) fn rank_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 2, 3)?;
    let number = number_argument(&args[0], env)?;
    let evaluated = eval(&args[1], env)?;
    if !keeps_reference(&args[1], &evaluated) {
        // A value typed directly is not a list. An error value is returned
        // before that check, as HLOOKUP does for its table.
        if let CalcValue::Scalar(value) = &evaluated {
            propagate_value_error(value)?;
        }
        return Err(FormulaError::Value);
    }
    let mut numbers = Vec::new();
    for value in flatten(evaluated) {
        match value {
            Value::Error(error) => return Err(error),
            Value::Number(listed) => numbers.push(listed),
            _ => {}
        }
    }
    let ascending = match args.get(2) {
        Some(expression) => number_argument(expression, env)? != 0.0,
        None => false,
    };
    if !numbers.contains(&number) {
        return Err(FormulaError::NA);
    }
    let mut ahead = 0usize;
    let mut ties = 0usize;
    for listed in &numbers {
        if *listed == number {
            ties += 1;
        } else if if ascending {
            *listed < number
        } else {
            *listed > number
        } {
            ahead += 1;
        }
    }
    if name == "RANK.AVG" && ties > 1 {
        return Ok(Value::Number((ahead + 1) as f64 + (ties - 1) as f64 / 2.0));
    }
    Ok(Value::Number((ahead + 1) as f64))
}

/// AVERAGEA: like AVERAGE, but logical values and text in a reference count.
#[inline(never)]
pub(super) fn averagea_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("AVERAGEA", args, 1, 255)?;
    let mut numbers = Vec::new();
    for expression in args {
        collect_a_numbers(expression, env, &mut numbers, TextInRef::Zero)?;
    }
    if numbers.is_empty() {
        return Err(FormulaError::Div0);
    }
    let count = numbers.len();
    finite_number(numbers.into_iter().sum::<f64>() / count as f64)
}

#[derive(Clone, Copy)]
enum TextInRef {
    /// MAXA/MINA/STDEV*A/VAR*A: text in a referenced cell is ignored.
    Skip,
    /// AVERAGEA: text in a referenced cell counts as 0.
    Zero,
}

fn collect_a_numbers(
    expression: &Expr,
    env: &Environment<'_>,
    numbers: &mut Vec<f64>,
    text_in_ref: TextInRef,
) -> Result<(), FormulaError> {
    let evaluated = eval(expression, env)?;
    let referenced = keeps_reference(expression, &evaluated);
    for value in flatten(evaluated) {
        match value {
            Value::Error(error) => return Err(error),
            Value::Blank => {}
            Value::Number(number) => numbers.push(number),
            Value::Bool(flag) => numbers.push(if flag { 1.0 } else { 0.0 }),
            Value::Text(_) if referenced => match text_in_ref {
                TextInRef::Skip => {}
                TextInRef::Zero => numbers.push(0.0),
            },
            Value::Text(text) => {
                numbers.push(plain_number_text(&text).ok_or(FormulaError::Value)?);
            }
        }
    }
    Ok(())
}

/// MAXA, MINA, STDEVA, STDEVPA, VARA and VARPA.
#[inline(never)]
pub(super) fn a_aggregate_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 1, 255)?;
    let mut numbers = Vec::new();
    for expression in args {
        collect_a_numbers(expression, env, &mut numbers, TextInRef::Skip)?;
    }
    match name {
        "MAXA" | "MINA" => {
            if numbers.is_empty() {
                return Ok(Value::Number(0.0));
            }
            finite_number(if name == "MAXA" {
                numbers.into_iter().reduce(f64::max).expect("non-empty")
            } else {
                numbers.into_iter().reduce(f64::min).expect("non-empty")
            })
        }
        _ => variance_or_stdev(
            &numbers,
            matches!(name, "STDEVA" | "VARA"),
            name.starts_with("STDEV"),
        ),
    }
}

/// PROB: sum of probabilities for x values between the given limits.
#[inline(never)]
pub(super) fn prob_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("PROB", args, 3, 4)?;
    let mut xs = Vec::new();
    let mut probs = Vec::new();
    collect_numbers(&args[0], env, &mut xs)?;
    collect_numbers(&args[1], env, &mut probs)?;
    if xs.len() != probs.len() {
        return Err(FormulaError::NA);
    }
    // Excel for Mac 16.118 returns PROB(...,2) = 0.1 for the probabilities
    // 1.5, 0.3, 0.1, -0.9 (observed 2026-12-20): it does not reject a single
    // probability outside (0, 1] as long as the probabilities total 1.
    let total_prob: f64 = probs.iter().sum();
    if (total_prob - 1.0).abs() > 1.0e-9 {
        return Err(FormulaError::Num);
    }
    let lower = number_argument(&args[2], env)?;
    let upper = match args.get(3) {
        Some(expression) => number_argument(expression, env)?,
        None => lower,
    };
    let (low, high) = if lower <= upper {
        (lower, upper)
    } else {
        (upper, lower)
    };
    finite_number(
        xs.iter()
            .zip(probs.iter())
            .filter(|(x, _)| **x >= low && **x <= high)
            .map(|(_, prob)| *prob)
            .sum(),
    )
}

/// FREQUENCY: vertical counts of data_array values in bins_array intervals.
#[inline(never)]
pub(super) fn frequency_call(
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<CalcValue, FormulaError> {
    arity("FREQUENCY", args, 2, 2)?;
    let mut data = Vec::new();
    let mut bins = Vec::new();
    collect_numbers(&args[0], env, &mut data)?;
    collect_numbers(&args[1], env, &mut bins)?;
    if bins.is_empty() {
        return ArrayValue::new(vec![vec![Value::Number(data.len() as f64)]]).map(CalcValue::Array);
    }
    let mut ordered = bins;
    ordered.sort_by(f64::total_cmp);
    let mut counts = vec![0.0; ordered.len() + 1];
    for value in data {
        let mut placed = false;
        for (index, edge) in ordered.iter().enumerate() {
            if value <= *edge {
                counts[index] += 1.0;
                placed = true;
                break;
            }
        }
        if !placed {
            *counts.last_mut().expect("overflow bin") += 1.0;
        }
    }
    let rows = counts
        .into_iter()
        .map(|count| vec![Value::Number(count)])
        .collect();
    ArrayValue::new(rows).map(CalcValue::Array)
}

/// SUMPRODUCT: the sum of the products of corresponding entries.
#[inline(never)]
pub(super) fn sumproduct_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("SUMPRODUCT", args, 1, 255)?;
    let mut arrays = Vec::with_capacity(args.len());
    for expression in args {
        arrays.push(calc_value_matrix(argument(expression, env)?));
    }
    let rows = arrays[0].len();
    let columns = arrays[0].first().map_or(0, Vec::len);
    if arrays
        .iter()
        .any(|array| array.len() != rows || array.iter().any(|row| row.len() != columns))
    {
        return Err(FormulaError::Value);
    }
    for value in arrays.iter().flatten().flatten() {
        propagate_value_error(value)?;
    }
    let mut total = 0.0;
    for row in 0..rows {
        for column in 0..columns {
            // An entry that is not a number counts as zero.
            total += arrays.iter().fold(1.0, |product, array| {
                product
                    * match array[row][column] {
                        Value::Number(number) => number,
                        _ => 0.0,
                    }
            });
        }
    }
    finite_number(total)
}

/// A text result within the 32,767-unit cell text limit.
fn bounded_text(text: String) -> Result<Value, FormulaError> {
    check_text_units(utf16_text_units(&text), MAX_TEXT_LENGTH_UNITS)?;
    Ok(Value::Text(text))
}

/// PROPER: a cased letter that follows another cased letter is lowercased;
/// every other cased letter is uppercased. Each character is mapped alone.
fn proper_case(text: &str) -> String {
    let mut output = String::with_capacity(text.len());
    let mut after_letter = false;
    for character in text.chars() {
        let letter = character.is_lowercase() || character.is_uppercase();
        if !letter {
            output.push(character);
        } else if after_letter {
            output.extend(character.to_lowercase());
        } else {
            output.extend(character.to_uppercase());
        }
        after_letter = letter;
    }
    output
}

/// Text VALUE reads as a number: an optional sign, an optional dollar sign,
/// digits that may be grouped in threes by commas, an optional decimal part,
/// an optional exponent and an optional trailing percent sign.
fn formatted_number_text(text: &str) -> Option<f64> {
    let text = text.trim_matches([' ', '\t', '\r', '\n']);
    let bytes = text.as_bytes();
    let digits_from = |start: usize| {
        bytes
            .get(start..)
            .unwrap_or_default()
            .iter()
            .take_while(|byte| byte.is_ascii_digit())
            .count()
    };
    let mut index = usize::from(matches!(bytes.first(), Some(b'+' | b'-')));
    if bytes.get(index) == Some(&b'$') {
        index += 1;
    }
    let whole = digits_from(index);
    index += whole;
    while bytes.get(index) == Some(&b',') {
        // A grouped number starts with one to three digits, and every comma
        // is followed by exactly three.
        if !(1..=3).contains(&whole) || digits_from(index + 1) != 3 {
            return None;
        }
        index += 4;
    }
    let mut fraction = 0;
    if bytes.get(index) == Some(&b'.') {
        index += 1;
        fraction = digits_from(index);
        index += fraction;
    }
    if whole == 0 && fraction == 0 {
        return None;
    }
    if matches!(bytes.get(index), Some(b'e' | b'E')) {
        index += 1;
        if matches!(bytes.get(index), Some(b'+' | b'-')) {
            index += 1;
        }
        let exponent = digits_from(index);
        if exponent == 0 {
            return None;
        }
        index += exponent;
    }
    let percent = bytes.get(index) == Some(&b'%');
    if percent {
        index += 1;
    }
    if index != bytes.len() {
        return None;
    }
    let plain: String = text
        .chars()
        .filter(|character| !matches!(character, '$' | ',' | '%'))
        .collect();
    let number = plain.parse::<f64>().ok()?;
    let number = if percent { number / 100.0 } else { number };
    number.is_finite().then_some(number)
}

/// VALUE: a number is returned as it is, an empty cell is 0, and text is read
/// as a number or as one of the date and time forms DATEVALUE and TIMEVALUE
/// accept. Anything else is `#VALUE!`.
fn value_of(value: &Value) -> Result<Value, FormulaError> {
    match value {
        Value::Number(number) => finite_number(*number),
        Value::Blank => Ok(Value::Number(0.0)),
        Value::Bool(_) => Err(FormulaError::Value),
        Value::Error(error) => Err(error.clone()),
        Value::Text(text) => {
            if let Some(number) = formatted_number_text(text) {
                return finite_number(number);
            }
            let Value::Number(time) = date_time_text("TIMEVALUE", value)? else {
                return Err(FormulaError::Value);
            };
            // Text with a time and no date has no date serial to add.
            let date = match date_time_text("DATEVALUE", value) {
                Ok(Value::Number(serial)) => serial,
                _ => 0.0,
            };
            finite_number(date + time)
        }
    }
}

/// REPLACE: `count` characters of `old` from one-based `start` give way to
/// `new`. Positions count Unicode scalar values, as MID and LEN do here.
fn replace_text(old: &str, start: f64, count: f64, new: &str) -> Result<Value, FormulaError> {
    if start < 1.0 || count < 0.0 {
        return Err(FormulaError::Value);
    }
    let characters: Vec<char> = old.chars().collect();
    let length = characters.len();
    let begin = if start - 1.0 >= length as f64 {
        length
    } else {
        (start - 1.0) as usize
    };
    let end = if count >= (length - begin) as f64 {
        length
    } else {
        begin + count as usize
    };
    let mut output: String = characters[..begin].iter().collect();
    output.push_str(new);
    output.extend(&characters[end..]);
    bounded_text(output)
}

/// CONCATENATE, EXACT, PROPER, REPT, REPLACE, VALUE, CHAR, CLEAN, CODE, UNICHAR
/// and UNICODE.
#[inline(never)]
fn encode_url(text: &str) -> String {
    // RFC 3986 unreserved; Microsoft's printed ENCODEURL example matches
    // percent-encoding every other UTF-8 octet with uppercase hex.
    let mut out = String::with_capacity(text.len());
    for character in text.chars() {
        match character {
            'A'..='Z' | 'a'..='z' | '0'..='9' | '-' | '.' | '_' | '~' => out.push(character),
            _ => {
                let mut buf = [0u8; 4];
                for octet in character.encode_utf8(&mut buf).as_bytes() {
                    out.push('%');
                    out.push(char::from(b"0123456789ABCDEF"[(octet >> 4) as usize]));
                    out.push(char::from(b"0123456789ABCDEF"[(octet & 0x0f) as usize]));
                }
            }
        }
    }
    out
}

/// Joins `values` with `delimiters` used in order, one per gap, starting
/// again at the first when they run out.
pub(super) fn join_values_bounded(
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

// TEXTJOIN / CONCAT (peeled from lib.rs eval_call match arms). Caller keeps
// arity / flatten / first-error / range-array gates in lib.rs.

pub(super) fn textjoin_call(values: &[CalcValue]) -> Result<Value, FormulaError> {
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
    let result = join_values_bounded(&parts, &delimiters, ignore_empty, MAX_TEXT_LENGTH_UNITS)?;
    Ok(Value::Text(result))
}

pub(super) fn concat_call(flat: &[Value]) -> Result<Value, FormulaError> {
    let values: Vec<&Value> = flat.iter().collect();
    join_values_bounded(&values, &[""], false, MAX_TEXT_LENGTH_UNITS).map(Value::Text)
}

pub(super) fn text_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let (min, max) = match name {
        "CONCATENATE" => (1, 255),
        "EXACT" | "REPT" => (2, 2),
        "REPLACE" => (4, 4),
        _ => (1, 1),
    };
    arity(name, args, min, max)?;
    let values = scalar_arguments(args, env)?;
    match name {
        "CONCATENATE" => {
            let parts: Vec<&Value> = values.iter().collect();
            join_values_bounded(&parts, &[""], false, MAX_TEXT_LENGTH_UNITS).map(Value::Text)
        }
        "EXACT" => Ok(Value::Bool(to_text(&values[0])? == to_text(&values[1])?)),
        "PROPER" => bounded_text(proper_case(&to_text(&values[0])?)),
        "ENCODEURL" => bounded_text(encode_url(&to_text(&values[0])?)),
        "REPT" => {
            let text = to_text(&values[0])?;
            let times = to_number(&values[1])?.trunc();
            if times < 0.0 {
                return Err(FormulaError::Value);
            }
            if text.is_empty() {
                return Ok(Value::Text(text));
            }
            if utf16_text_units(&text) as f64 * times > MAX_TEXT_LENGTH_UNITS as f64 {
                return Err(FormulaError::Value);
            }
            Ok(Value::Text(text.repeat(times as usize)))
        }
        "REPLACE" => {
            let old = to_text(&values[0])?;
            let start = to_number(&values[1])?.trunc();
            let count = to_number(&values[2])?.trunc();
            let new = to_text(&values[3])?;
            replace_text(&old, start, count, &new)
        }
        "VALUE" => value_of(&values[0]),
        "CHAR" => {
            let code = to_number(&values[0])?.trunc();
            // Codes 128 to 255 depend on the computer's character set.
            if !(1.0..=127.0).contains(&code) {
                return Err(FormulaError::Value);
            }
            Ok(Value::Text(char::from(code as u8).to_string()))
        }
        "UNICHAR" => {
            let code = to_number(&values[0])?.trunc();
            if !(1.0..=1_114_111.0).contains(&code) {
                return Err(FormulaError::Value);
            }
            let point = code as u32;
            if (0xD800..=0xDFFF).contains(&point) {
                return Err(FormulaError::NA);
            }
            char::from_u32(point)
                .map(|character| Value::Text(character.to_string()))
                .ok_or(FormulaError::Value)
        }
        "CLEAN" => {
            let cleaned: String = to_text(&values[0])?
                .chars()
                .filter(|character| (*character as u32) >= 32)
                .collect();
            bounded_text(cleaned)
        }
        "UNICODE" => match to_text(&values[0])?.chars().next() {
            Some(first) => Ok(Value::Number(f64::from(u32::from(first)))),
            None => Err(FormulaError::Value),
        },
        _ => match to_text(&values[0])?.chars().next() {
            Some(first) if first.is_ascii() && first != '\0' => {
                Ok(Value::Number(f64::from(u32::from(first))))
            }
            _ => Err(FormulaError::Value),
        },
    }
}

/// Patterns outside the shared Workbook Forge Excel-regex profile (not full PCRE).
/// Escape- and character-class-aware; also refuses nested quantified groups so
/// Python's backtracking engine cannot stall on workbook-supplied patterns.
fn regex_profile_refused(pattern: &str) -> bool {
    regex_scan_profile(pattern).is_some()
}

fn regex_scan_profile(pattern: &str) -> Option<&'static str> {
    if pattern.is_empty() {
        return Some("empty");
    }
    let bytes = pattern.as_bytes();
    let length = bytes.len();
    let mut index = 0;
    let mut in_class = false;
    let mut group_has_quantifier: Vec<bool> = Vec::new();

    while index < length {
        let ch = bytes[index];
        if in_class {
            if ch == b'\\' && index + 1 < length {
                index += 2;
                continue;
            }
            if ch == b']' {
                in_class = false;
            }
            index += 1;
            continue;
        }

        if ch == b'\\' && index + 1 < length {
            let nxt = bytes[index + 1];
            if (b'1'..=b'9').contains(&nxt) {
                return Some("unsupported");
            }
            if nxt == b'g'
                && index + 2 < length
                && (bytes[index + 2] == b'<' || bytes[index + 2] == b'\'')
            {
                return Some("unsupported");
            }
            if (nxt == b'p' || nxt == b'P') && index + 2 < length && bytes[index + 2] == b'{' {
                return Some("unsupported");
            }
            if nxt == b'K' {
                return Some("unsupported");
            }
            index += 2;
            continue;
        }

        if ch == b'[' {
            // Leading ] after [ or [^ is a class member, not the closer.
            index += 1;
            if bytes.get(index) == Some(&b'^') {
                index += 1;
            }
            if bytes.get(index) == Some(&b']') {
                index += 1;
            }
            in_class = true;
            continue;
        }

        if ch == b'(' {
            if index + 1 < length && bytes[index + 1] == b'*' {
                return Some("unsupported");
            }
            if index + 1 < length && bytes[index + 1] == b'?' {
                let third = bytes.get(index + 2).copied();
                match third {
                    Some(b'=') | Some(b'!') | Some(b'<') | Some(b'>') | Some(b'(') | Some(b'R')
                    | Some(b'0') => return Some("unsupported"),
                    Some(b':') => {
                        // Non-capturing (?:…) — consume the prefix so '?' is not a quantifier.
                        group_has_quantifier.push(false);
                        index += 3;
                        continue;
                    }
                    Some(b'P') if bytes.get(index + 3) == Some(&b'<') => {
                        // (?P<name>…) — consume through the closing '>'.
                        let Some(rel) = bytes[index + 4..].iter().position(|b| *b == b'>') else {
                            return Some("unsupported");
                        };
                        group_has_quantifier.push(false);
                        index = index + 4 + rel + 1;
                        continue;
                    }
                    _ => return Some("unsupported"),
                }
            }
            group_has_quantifier.push(false);
            index += 1;
            continue;
        }

        if ch == b')' {
            let has_inner = group_has_quantifier.pop().unwrap_or(false);
            index += 1;
            if has_inner {
                if let Some(parent) = group_has_quantifier.last_mut() {
                    *parent = true;
                }
                if let Some(next) = bytes.get(index)
                    && matches!(*next, b'+' | b'*' | b'?' | b'{')
                {
                    return Some("nested");
                }
            }
            continue;
        }

        if matches!(ch, b'+' | b'*' | b'?') {
            if let Some(last) = group_has_quantifier.last_mut() {
                *last = true;
            }
            if matches!(bytes.get(index + 1), Some(b'+' | b'?')) {
                return Some("unsupported");
            }
            index += 1;
            continue;
        }

        if ch == b'{'
            && let Some(rel) = bytes[index + 1..].iter().position(|b| *b == b'}')
        {
            let close = index + 1 + rel;
            let body = &bytes[index + 1..close];
            if body.iter().any(|b| b.is_ascii_digit()) {
                if let Some(last) = group_has_quantifier.last_mut() {
                    *last = true;
                }
                if matches!(bytes.get(close + 1), Some(b'+' | b'?')) {
                    return Some("unsupported");
                }
                index = close + 1;
                continue;
            }
        }

        index += 1;
    }
    None
}

fn expand_excel_regex_replacement(template: &str, caps: &regex::Captures<'_>) -> String {
    // Excel-style `$n` / `$$` only (not `${n}` / named refs from `Captures::expand`).
    let mut out = String::new();
    let mut chars = template.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '$' {
            match chars.peek().copied() {
                Some('$') => {
                    chars.next();
                    out.push('$');
                    continue;
                }
                Some(digit) if digit.is_ascii_digit() => {
                    let mut number = String::new();
                    while let Some(digit) = chars.peek().copied() {
                        if digit.is_ascii_digit() {
                            number.push(chars.next().expect("digit"));
                        } else {
                            break;
                        }
                    }
                    let group_index: usize = number.parse().unwrap_or(usize::MAX);
                    if let Some(matched) = caps.get(group_index) {
                        out.push_str(matched.as_str());
                    }
                    continue;
                }
                _ => {}
            }
        }
        out.push(ch);
    }
    out
}

/// Rewrite `\w`/`\d`/`\s`/`\b` (and complements) to ASCII-explicit forms.
///
/// Keeps Unicode mode on for the compiled pattern so `.`, `[^…]`, and other
/// UTF-8-safe constructs still compile. Global `unicode(false)` rejects those
/// because they can match invalid UTF-8 in byte mode. Python uses `re.ASCII`
/// for the same shorthand/boundary semantics without disabling Unicode `.`.
fn rewrite_excel_regex_ascii_shorthands(pattern: &str) -> String {
    let bytes = pattern.as_bytes();
    let length = bytes.len();
    let mut index = 0;
    let mut in_class = false;
    let mut out = String::with_capacity(pattern.len());
    while index < length {
        let ch = bytes[index];
        if ch == b'\\' && index + 1 < length {
            // A backslash quotes a non-ASCII literal both inside and outside
            // classes. Always advance to the next UTF-8 character boundary.
            let nxt = bytes[index + 1];
            if !nxt.is_ascii() {
                let literal = pattern[index + 1..]
                    .chars()
                    .next()
                    .expect("nonempty escape");
                out.push(literal);
                index += 1 + literal.len_utf8();
                continue;
            }
            match nxt {
                b'w' => out.push_str("[A-Za-z0-9_]"),
                b'W' => out.push_str("[^A-Za-z0-9_]"),
                b'd' => out.push_str("[0-9]"),
                b'D' => out.push_str("[^0-9]"),
                b's' => out.push_str("[ \t\n\r\x0c\x0b]"),
                b'S' => out.push_str("[^ \t\n\r\x0c\x0b]"),
                // ASCII word boundaries without disabling Unicode for the rest.
                b'b' if !in_class => out.push_str("(?-u:\\b)"),
                b'B' if !in_class => out.push_str("(?-u:\\B)"),
                _ => {
                    out.push('\\');
                    out.push(char::from(nxt));
                }
            }
            index += 2;
            continue;
        }
        if in_class && ch == b']' {
            in_class = false;
        } else if !in_class && ch == b'[' {
            out.push('[');
            index += 1;
            if bytes.get(index) == Some(&b'^') {
                out.push('^');
                index += 1;
            }
            if bytes.get(index) == Some(&b']') {
                out.push(']');
                index += 1;
            }
            in_class = true;
            continue;
        }
        let scalar = pattern[index..]
            .chars()
            .next()
            .expect("pattern is valid UTF-8");
        out.push(scalar);
        index += scalar.len_utf8();
    }
    out
}

/// Expand ASCII letters only. Unicode case folding would make a Kelvin sign
/// match K and even the supposedly ASCII-only word class. Work on the parsed
/// literals so escapes, group names, class negation and ranges keep their roles.
fn ascii_case_pattern(pattern: &str) -> Result<String, FormulaError> {
    struct Fold<'a> {
        pattern: &'a str,
        out: String,
        pos: usize,
    }
    impl Fold<'_> {
        fn through(&mut self, end: usize) {
            self.out.push_str(&self.pattern[self.pos..end]);
            self.pos = end;
        }
        fn add_class_letters(&mut self, start: char, end: char, offset: usize) {
            for (lo, hi) in [('A', 'Z'), ('a', 'z')] {
                let a = start.max(lo);
                let b = end.min(hi);
                if a <= b {
                    self.through(offset);
                    let swap = |c: char| char::from((c as u8) ^ 0x20);
                    self.out.push(swap(a));
                    if a != b {
                        self.out.push('-');
                        self.out.push(swap(b));
                    }
                }
            }
        }
    }
    impl ast::Visitor for Fold<'_> {
        type Output = String;
        type Err = FormulaError;
        fn finish(mut self) -> Result<String, FormulaError> {
            self.through(self.pattern.len());
            Ok(self.out)
        }
        fn visit_pre(&mut self, node: &Ast) -> Result<(), FormulaError> {
            if let Ast::Literal(lit) = node
                && lit.c.is_ascii_alphabetic()
            {
                self.through(lit.span.start.offset);
                self.out.push('[');
                self.out.push(lit.c.to_ascii_lowercase());
                self.out.push(lit.c.to_ascii_uppercase());
                self.out.push(']');
                self.pos = lit.span.end.offset;
            }
            Ok(())
        }
        fn visit_class_set_item_pre(&mut self, item: &ClassSetItem) -> Result<(), FormulaError> {
            match item {
                ClassSetItem::Literal(lit) => {
                    self.add_class_letters(lit.c, lit.c, lit.span.end.offset)
                }
                ClassSetItem::Range(r) => {
                    self.add_class_letters(r.start.c, r.end.c, r.span.end.offset)
                }
                _ => {}
            }
            Ok(())
        }
    }
    let tree = ast::parse::Parser::new()
        .parse(pattern)
        .map_err(|_| FormulaError::Value)?;
    ast::visit(
        &tree,
        Fold {
            pattern,
            out: String::new(),
            pos: 0,
        },
    )
}

fn compile_excel_regex(
    pattern: &str,
    case_insensitive: bool,
) -> Result<regex::Regex, FormulaError> {
    if regex_profile_refused(pattern) {
        return Err(FormulaError::Value);
    }
    // ASCII-only \w/\d/\s/\b via rewrite (not global unicode(false)) so `.` /
    // negated classes / `\W` stay UTF-8-safe while matching Python re.ASCII.
    let rewritten = rewrite_excel_regex_ascii_shorthands(pattern);
    let pattern = if case_insensitive {
        ascii_case_pattern(&rewritten)?
    } else {
        rewritten
    };
    regex::Regex::new(&pattern).map_err(|_| FormulaError::Value)
}

/// Advance one Unicode scalar after an empty match (Python `finditer` style).
fn excel_regex_advance_past_empty(text: &str, end: usize) -> Option<usize> {
    if end >= text.len() {
        return None;
    }
    text[end..].chars().next().map(|ch| end + ch.len_utf8())
}

/// Match iteration that includes an empty match immediately after a nonempty
/// match (Python `re.finditer` / PCRE-like). Rust's default iterators suppress
/// that adjacent empty, which diverged REGEXREPLACE / REGEXEXTRACT widths.
fn excel_regex_captures<'t>(compiled: &regex::Regex, text: &'t str) -> Vec<regex::Captures<'t>> {
    let mut out = Vec::new();
    let mut pos = 0usize;
    while pos <= text.len() {
        let Some(caps) = compiled.captures_at(text, pos) else {
            break;
        };
        let matched = caps.get(0).expect("whole match");
        let start = matched.start();
        let end = matched.end();
        out.push(caps);
        if start == end {
            match excel_regex_advance_past_empty(text, end) {
                Some(next) => pos = next,
                None => break,
            }
        } else {
            pos = end;
        }
    }
    out
}

fn excel_regex_find_texts(compiled: &regex::Regex, text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut pos = 0usize;
    while pos <= text.len() {
        let Some(matched) = compiled.find_at(text, pos) else {
            break;
        };
        let start = matched.start();
        let end = matched.end();
        out.push(matched.as_str().to_string());
        if start == end {
            match excel_regex_advance_past_empty(text, end) {
                Some(next) => pos = next,
                None => break,
            }
        } else {
            pos = end;
        }
    }
    out
}

fn regex_optional_flag(
    args: &[Expr],
    index: usize,
    env: &Environment<'_>,
    allowed: &[i32],
) -> Result<i32, FormulaError> {
    if index >= args.len() || matches!(args[index], Expr::Missing) {
        return Ok(0);
    }
    let truncated = number_argument(&args[index], env)?.trunc() as i32;
    if !allowed.contains(&truncated) {
        return Err(FormulaError::Value);
    }
    Ok(truncated)
}

/// REGEXTEST / REGEXEXTRACT / REGEXREPLACE under the Excel-regex profile.
#[inline(never)]
pub(super) fn regex_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<CalcValue, FormulaError> {
    match name {
        "REGEXTEST" => {
            arity(name, args, 2, 3)?;
            let values = scalar_arguments(&args[..2], env)?;
            let case_sensitivity = regex_optional_flag(args, 2, env, &[0, 1])?;
            let text = to_text(&values[0])?;
            let pattern = to_text(&values[1])?;
            let compiled = compile_excel_regex(&pattern, case_sensitivity == 1)?;
            Ok(scalar(Value::Bool(compiled.is_match(&text))))
        }
        "REGEXEXTRACT" => {
            arity(name, args, 2, 4)?;
            let values = scalar_arguments(&args[..2], env)?;
            let return_mode = regex_optional_flag(args, 2, env, &[0, 1, 2])?;
            let case_sensitivity = regex_optional_flag(args, 3, env, &[0, 1])?;
            let text = to_text(&values[0])?;
            let pattern = to_text(&values[1])?;
            let compiled = compile_excel_regex(&pattern, case_sensitivity == 1)?;
            match return_mode {
                0 => {
                    let Some(matched) = compiled.find(&text) else {
                        return Err(FormulaError::NA);
                    };
                    Ok(scalar(bounded_text(matched.as_str().to_string())?))
                }
                1 => {
                    let matches = excel_regex_find_texts(&compiled, &text);
                    if matches.is_empty() {
                        return Err(FormulaError::NA);
                    }
                    if matches.len() > MAX_ARRAY_CELLS {
                        return Err(FormulaError::Num);
                    }
                    let mut row = Vec::with_capacity(matches.len());
                    for item in matches {
                        match bounded_text(item)? {
                            Value::Text(text_item) => row.push(Value::Text(text_item)),
                            other => row.push(other),
                        }
                    }
                    ArrayValue::new(vec![row]).map(CalcValue::Array)
                }
                _ => {
                    let Some(captures) = compiled.captures(&text) else {
                        return Err(FormulaError::NA);
                    };
                    if compiled.captures_len() <= 1 {
                        return Err(FormulaError::NA);
                    }
                    let mut row = Vec::with_capacity(compiled.captures_len() - 1);
                    for index in 1..compiled.captures_len() {
                        let text_item = captures
                            .get(index)
                            .map(|item| item.as_str().to_string())
                            .unwrap_or_default();
                        match bounded_text(text_item)? {
                            Value::Text(text_item) => row.push(Value::Text(text_item)),
                            other => row.push(other),
                        }
                    }
                    if row.len() > MAX_ARRAY_CELLS {
                        return Err(FormulaError::Num);
                    }
                    ArrayValue::new(vec![row]).map(CalcValue::Array)
                }
            }
        }
        "REGEXREPLACE" => {
            arity(name, args, 3, 5)?;
            let values = scalar_arguments(&args[..3], env)?;
            let occurrence = if args.len() >= 4 && !matches!(args[3], Expr::Missing) {
                number_argument(&args[3], env)?.trunc() as i32
            } else {
                0
            };
            let case_sensitivity = regex_optional_flag(args, 4, env, &[0, 1])?;
            let text = to_text(&values[0])?;
            let pattern = to_text(&values[1])?;
            let replacement = to_text(&values[2])?;
            let compiled = compile_excel_regex(&pattern, case_sensitivity == 1)?;
            let captures = excel_regex_captures(&compiled, &text);
            if captures.is_empty() {
                return Ok(scalar(bounded_text(text)?));
            }
            let selected: Vec<usize> = if occurrence == 0 {
                (0..captures.len()).collect()
            } else if occurrence > 0 {
                let index = occurrence as usize;
                if index > captures.len() {
                    return Ok(scalar(bounded_text(text)?));
                }
                vec![index - 1]
            } else {
                let index = captures.len() as i32 + occurrence;
                if index < 0 {
                    return Ok(scalar(bounded_text(text)?));
                }
                vec![index as usize]
            };
            let selected_set: HashSet<usize> = selected.into_iter().collect();
            let mut parts = String::new();
            let mut cursor = 0usize;
            let mut units = 0usize;
            for (index, caps) in captures.iter().enumerate() {
                if !selected_set.contains(&index) {
                    continue;
                }
                let matched = caps.get(0).expect("whole match");
                let prefix = &text[cursor..matched.start()];
                units = units.saturating_add(utf16_text_units(prefix));
                check_text_units(units, MAX_TEXT_LENGTH_UNITS)?;
                parts.push_str(prefix);
                let expanded = expand_excel_regex_replacement(&replacement, caps);
                units = units.saturating_add(utf16_text_units(&expanded));
                check_text_units(units, MAX_TEXT_LENGTH_UNITS)?;
                parts.push_str(&expanded);
                cursor = matched.end();
            }
            let suffix = &text[cursor..];
            units = units.saturating_add(utf16_text_units(suffix));
            check_text_units(units, MAX_TEXT_LENGTH_UNITS)?;
            parts.push_str(suffix);
            Ok(scalar(Value::Text(parts)))
        }
        _ => Err(FormulaError::Name),
    }
}

/// FILTERXML(xml, xpath) under the local XML + bounded XPath profile.
/// Twin of ``_filterxml_call`` in python/workbook_forge/worksheet_functions.py.
#[inline(never)]
pub(super) fn filterxml_call(
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<CalcValue, FormulaError> {
    arity("FILTERXML", args, 2, 2)?;
    let values = scalar_arguments(args, env)?;
    let xml_text = to_text(&values[0])?;
    let xpath_text = to_text(&values[1])?;
    let steps = filterxml_parse_xpath(&xpath_text)?;
    let root = filterxml_parse_xml(&xml_text)?;
    let matched = filterxml_eval(&root, &steps)?;
    if matched.is_empty() {
        return Err(FormulaError::Value);
    }
    let mut bounded = Vec::with_capacity(matched.len());
    for item in matched {
        match bounded_text(item)? {
            Value::Text(text_item) => bounded.push(text_item),
            other => {
                // bounded_text returns Text or propagates; keep the type closed.
                return Ok(scalar(other));
            }
        }
    }
    if bounded.len() == 1 {
        return Ok(scalar(Value::Text(bounded.remove(0))));
    }
    if bounded.len() > MAX_ARRAY_CELLS {
        return Err(FormulaError::Num);
    }
    let rows = bounded
        .into_iter()
        .map(|text| vec![Value::Text(text)])
        .collect();
    ArrayValue::new(rows).map(CalcValue::Array)
}

#[derive(Clone, Debug)]
struct FilterXmlStep {
    axis: FilterXmlAxis,
    kind: FilterXmlKind,
    name: String,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum FilterXmlAxis {
    Child,
    Descendant,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum FilterXmlKind {
    Elem,
    Attr,
}

#[derive(Clone, Debug)]
struct FilterXmlNode {
    name: String,
    attrs: Vec<(String, String)>,
    children: Vec<FilterXmlNode>,
    string_value: String,
}

fn filterxml_name_ok(name: &str) -> bool {
    let mut chars = name.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    if !(first.is_ascii_alphabetic() || first == '_') {
        return false;
    }
    chars.all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-'))
}

fn filterxml_parse_xpath(xpath: &str) -> Result<Vec<FilterXmlStep>, FormulaError> {
    if xpath.is_empty() {
        return Err(FormulaError::Value);
    }
    const REFUSED: &[&str] = &[
        "[", "]", "(", ")", "::", "*", "|", "'", "\"", "=", " ", "\t", "\n", "\r",
    ];
    if REFUSED.iter().any(|token| xpath.contains(token)) {
        return Err(FormulaError::Value);
    }
    let bytes = xpath.as_bytes();
    let mut index = 0;
    let mut steps = Vec::new();
    while index < bytes.len() {
        let axis = if xpath[index..].starts_with("//") {
            index += 2;
            FilterXmlAxis::Descendant
        } else if bytes[index] == b'/' {
            index += 1;
            FilterXmlAxis::Child
        } else if index == 0 {
            FilterXmlAxis::Child
        } else {
            return Err(FormulaError::Value);
        };
        if index >= bytes.len() {
            return Err(FormulaError::Value);
        }
        let kind = if bytes[index] == b'@' {
            index += 1;
            FilterXmlKind::Attr
        } else {
            FilterXmlKind::Elem
        };
        let start = index;
        while index < bytes.len() && bytes[index] != b'/' {
            index += 1;
        }
        let name = &xpath[start..index];
        if !filterxml_name_ok(name) {
            return Err(FormulaError::Value);
        }
        steps.push(FilterXmlStep {
            axis,
            kind,
            name: name.to_string(),
        });
    }
    if steps.is_empty() {
        return Err(FormulaError::Value);
    }
    Ok(steps)
}

fn filterxml_attach_child(
    stack: &mut [FilterXmlNode],
    root: &mut Option<FilterXmlNode>,
    node: FilterXmlNode,
) -> Result<(), FormulaError> {
    if let Some(parent) = stack.last_mut() {
        parent.string_value.push_str(&node.string_value);
        parent.children.push(node);
        Ok(())
    } else if root.is_some() {
        Err(FormulaError::Value)
    } else {
        *root = Some(node);
        Ok(())
    }
}

/// XML 1.0 Char production (excluding the surrogate range already refused by `char::from_u32`).
fn filterxml_char_ok(code: u32) -> bool {
    matches!(
        code,
        0x9 | 0xA | 0xD | 0x20..=0xD7FF | 0xE000..=0xFFFD | 0x10000..=0x10FFFF
    )
}

fn filterxml_is_xml_ws(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\r' | '\n')
}

fn filterxml_skip_xml_ws(input: &str) -> &str {
    input.trim_start_matches(filterxml_is_xml_ws)
}

fn filterxml_decode_entities(text: &str) -> Result<String, FormulaError> {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(amp) = rest.find('&') {
        out.push_str(&rest[..amp]);
        rest = &rest[amp + 1..];
        let Some(end) = rest.find(';') else {
            return Err(FormulaError::Value);
        };
        let entity = &rest[..end];
        rest = &rest[end + 1..];
        let decoded = match entity {
            "lt" => '<',
            "gt" => '>',
            "amp" => '&',
            "quot" => '"',
            "apos" => '\'',
            _ if entity.starts_with('#') => {
                let code = if let Some(hex) = entity
                    .strip_prefix("#x")
                    .or_else(|| entity.strip_prefix("#X"))
                {
                    u32::from_str_radix(hex, 16).map_err(|_| FormulaError::Value)?
                } else if let Some(dec) = entity.strip_prefix('#') {
                    dec.parse::<u32>().map_err(|_| FormulaError::Value)?
                } else {
                    return Err(FormulaError::Value);
                };
                // Being a Unicode scalar is not enough: XML forbids NUL, most
                // controls, and U+FFFE/U+FFFF (Python/ElementTree → #VALUE!).
                if !filterxml_char_ok(code) {
                    return Err(FormulaError::Value);
                }
                char::from_u32(code).ok_or(FormulaError::Value)?
            }
            _ => return Err(FormulaError::Value),
        };
        out.push(decoded);
    }
    out.push_str(rest);
    Ok(out)
}

fn filterxml_parse_name(input: &str) -> Result<(&str, &str), FormulaError> {
    let bytes = input.as_bytes();
    if bytes.is_empty() {
        return Err(FormulaError::Value);
    }
    let first = bytes[0];
    if !(first.is_ascii_alphabetic() || first == b'_') {
        return Err(FormulaError::Value);
    }
    let mut index = 1;
    while index < bytes.len()
        && (bytes[index].is_ascii_alphanumeric()
            || matches!(bytes[index], b'_' | b'.' | b'-' | b':'))
    {
        index += 1;
    }
    let name = &input[..index];
    if name.contains(':') || !filterxml_name_ok(name) {
        return Err(FormulaError::Value);
    }
    Ok((name, &input[index..]))
}

type FilterXmlAttrParse<'a> = Result<(Vec<(String, String)>, &'a str), FormulaError>;

fn filterxml_parse_attrs(mut rest: &str) -> FilterXmlAttrParse<'_> {
    let mut attrs = Vec::new();
    loop {
        let after_ws = filterxml_skip_xml_ws(rest);
        if after_ws.is_empty() || after_ws.starts_with('/') || after_ws.starts_with('>') {
            // `>` / `/>` may follow a name or value with no further whitespace.
            return Ok((attrs, after_ws));
        }
        // Each attribute (including the first after the element name) needs XML
        // whitespace; `<r a="1"b="2"/>` is malformed (Python → #VALUE!).
        if after_ws.len() == rest.len() {
            return Err(FormulaError::Value);
        }
        rest = after_ws;
        let (key, after_key) = filterxml_parse_name(rest)?;
        if key == "xmlns" || key.starts_with("xmlns") {
            return Err(FormulaError::Value);
        }
        rest = filterxml_skip_xml_ws(after_key);
        if !rest.starts_with('=') {
            return Err(FormulaError::Value);
        }
        rest = filterxml_skip_xml_ws(&rest[1..]);
        let quote = rest.chars().next().ok_or(FormulaError::Value)?;
        if quote != '"' && quote != '\'' {
            return Err(FormulaError::Value);
        }
        rest = &rest[quote.len_utf8()..];
        let Some(end) = rest.find(quote) else {
            return Err(FormulaError::Value);
        };
        let raw = &rest[..end];
        rest = &rest[end + quote.len_utf8()..];
        // Literal '<' in an attribute value is malformed XML (Python/ElementTree).
        if raw.contains('<') {
            return Err(FormulaError::Value);
        }
        if attrs.iter().any(|(existing, _)| existing == key) {
            return Err(FormulaError::Value);
        }
        // XML 1.0 attribute-value normalization: literal #x9/#xA/#xD → #x20
        // before entity expansion so character references keep their whitespace.
        let normalized: String = raw
            .chars()
            .map(|c| match c {
                '\t' | '\n' | '\r' => ' ',
                other => other,
            })
            .collect();
        attrs.push((key.to_string(), filterxml_decode_entities(&normalized)?));
    }
}

fn filterxml_skip_until<'a>(input: &'a str, marker: &str) -> Result<&'a str, FormulaError> {
    let Some(index) = input.find(marker) else {
        return Err(FormulaError::Value);
    };
    Ok(&input[index + marker.len()..])
}

/// Match Python `xml_patterns.MAX_XML_DEPTH` so deep nests refuse with `#VALUE!`
/// during construction instead of overflowing the host stack on traversal.
const FILTERXML_MAX_DEPTH: usize = 128;

/// Tiny DOM builder for FILTERXML (no XPath crate; evaluator must not call quick-xml).
fn filterxml_parse_xml(xml_text: &str) -> Result<FilterXmlNode, FormulaError> {
    let mut rest = xml_text;
    let mut stack: Vec<FilterXmlNode> = Vec::new();
    let mut root: Option<FilterXmlNode> = None;
    while !rest.is_empty() {
        if rest.starts_with("<?") {
            rest = filterxml_skip_until(rest, "?>")?;
            continue;
        }
        if rest.starts_with("<!--") {
            rest = filterxml_skip_until(rest, "-->")?;
            continue;
        }
        if rest.starts_with("<![CDATA[") {
            rest = &rest["<![CDATA[".len()..];
            let Some(end) = rest.find("]]>") else {
                return Err(FormulaError::Value);
            };
            let text = &rest[..end];
            rest = &rest[end + 3..];
            if let Some(parent) = stack.last_mut() {
                parent.string_value.push_str(text);
            } else if !text.trim().is_empty() {
                return Err(FormulaError::Value);
            }
            continue;
        }
        if rest.starts_with("<!DOCTYPE") || rest.starts_with("<!ENTITY") {
            return Err(FormulaError::Value);
        }
        if rest.starts_with("</") {
            rest = &rest[2..];
            let (name, after_name) = filterxml_parse_name(rest)?;
            rest = filterxml_skip_xml_ws(after_name);
            if !rest.starts_with('>') {
                return Err(FormulaError::Value);
            }
            rest = &rest[1..];
            let finished = stack.pop().ok_or(FormulaError::Value)?;
            if finished.name != name {
                return Err(FormulaError::Value);
            }
            filterxml_attach_child(&mut stack, &mut root, finished)?;
            continue;
        }
        if rest.starts_with('<') {
            rest = &rest[1..];
            let (name, after_name) = filterxml_parse_name(rest)?;
            let (attrs, after_attrs) = filterxml_parse_attrs(after_name)?;
            rest = after_attrs;
            let empty = if rest.starts_with("/>") {
                rest = &rest[2..];
                true
            } else if rest.starts_with('>') {
                rest = &rest[1..];
                false
            } else {
                return Err(FormulaError::Value);
            };
            // Depth of this element is open-parents + 1 (root counts as 1).
            if stack.len() + 1 > FILTERXML_MAX_DEPTH {
                return Err(FormulaError::Value);
            }
            let node = FilterXmlNode {
                name: name.to_string(),
                attrs,
                children: Vec::new(),
                string_value: String::new(),
            };
            if empty {
                filterxml_attach_child(&mut stack, &mut root, node)?;
            } else {
                stack.push(node);
            }
            continue;
        }
        let Some(next_tag) = rest.find('<') else {
            if !rest.trim().is_empty() {
                return Err(FormulaError::Value);
            }
            break;
        };
        let text = filterxml_decode_entities(&rest[..next_tag])?;
        rest = &rest[next_tag..];
        if let Some(parent) = stack.last_mut() {
            parent.string_value.push_str(&text);
        } else if !text.trim().is_empty() {
            return Err(FormulaError::Value);
        }
    }
    if !stack.is_empty() {
        return Err(FormulaError::Value);
    }
    root.ok_or(FormulaError::Value)
}

fn filterxml_attr<'a>(node: &'a FilterXmlNode, name: &str) -> Option<&'a str> {
    node.attrs
        .iter()
        .find(|(key, _)| key == name)
        .map(|(_, value)| value.as_str())
}

fn filterxml_descendants_or_self<'a>(node: &'a FilterXmlNode, out: &mut Vec<&'a FilterXmlNode>) {
    out.push(node);
    for child in &node.children {
        filterxml_descendants_or_self(child, out);
    }
}

fn filterxml_proper_descendants<'a>(node: &'a FilterXmlNode, out: &mut Vec<&'a FilterXmlNode>) {
    for child in &node.children {
        filterxml_descendants_or_self(child, out);
    }
}

fn filterxml_dedupe_elems(elements: Vec<&FilterXmlNode>) -> Vec<&FilterXmlNode> {
    let mut seen = HashSet::new();
    let mut unique = Vec::with_capacity(elements.len());
    for element in elements {
        let marker = element as *const FilterXmlNode;
        if !seen.insert(marker) {
            continue;
        }
        unique.push(element);
    }
    unique
}

enum FilterXmlCursor<'a> {
    Document,
    Elem(&'a FilterXmlNode),
    Attr(&'a str),
}

fn filterxml_eval(
    root: &FilterXmlNode,
    steps: &[FilterXmlStep],
) -> Result<Vec<String>, FormulaError> {
    let mut nodes = vec![FilterXmlCursor::Document];
    for step in steps {
        let mut next = Vec::new();
        for node in nodes {
            match node {
                FilterXmlCursor::Attr(_) => continue,
                FilterXmlCursor::Document => match step.kind {
                    FilterXmlKind::Attr => {
                        if step.axis == FilterXmlAxis::Descendant {
                            let mut elements = Vec::new();
                            filterxml_descendants_or_self(root, &mut elements);
                            for element in elements {
                                if let Some(value) = filterxml_attr(element, &step.name) {
                                    next.push(FilterXmlCursor::Attr(value));
                                }
                            }
                        }
                    }
                    FilterXmlKind::Elem => {
                        // From the document, //name includes the root element.
                        let sources: Vec<&FilterXmlNode> = match step.axis {
                            FilterXmlAxis::Child => vec![root],
                            FilterXmlAxis::Descendant => {
                                let mut elements = Vec::new();
                                filterxml_descendants_or_self(root, &mut elements);
                                elements
                            }
                        };
                        for element in sources {
                            if element.name == step.name {
                                next.push(FilterXmlCursor::Elem(element));
                            }
                        }
                    }
                },
                FilterXmlCursor::Elem(element) => match step.kind {
                    FilterXmlKind::Attr => {
                        if step.axis == FilterXmlAxis::Descendant {
                            let mut elements = Vec::new();
                            filterxml_descendants_or_self(element, &mut elements);
                            for candidate in elements {
                                if let Some(value) = filterxml_attr(candidate, &step.name) {
                                    next.push(FilterXmlCursor::Attr(value));
                                }
                            }
                        } else if let Some(value) = filterxml_attr(element, &step.name) {
                            next.push(FilterXmlCursor::Attr(value));
                        }
                    }
                    FilterXmlKind::Elem => {
                        // //name excludes the context element (XPath abbreviated).
                        let sources: Vec<&FilterXmlNode> = match step.axis {
                            FilterXmlAxis::Child => element.children.iter().collect(),
                            FilterXmlAxis::Descendant => {
                                let mut elements = Vec::new();
                                filterxml_proper_descendants(element, &mut elements);
                                elements
                            }
                        };
                        for candidate in sources {
                            if candidate.name == step.name {
                                next.push(FilterXmlCursor::Elem(candidate));
                            }
                        }
                    }
                },
            }
        }
        if step.kind == FilterXmlKind::Elem {
            let elems: Vec<&FilterXmlNode> = next
                .iter()
                .filter_map(|cursor| match cursor {
                    FilterXmlCursor::Elem(element) => Some(*element),
                    _ => None,
                })
                .collect();
            next = filterxml_dedupe_elems(elems)
                .into_iter()
                .map(FilterXmlCursor::Elem)
                .collect();
        }
        nodes = next;
    }
    let mut values = Vec::new();
    for node in nodes {
        match node {
            FilterXmlCursor::Attr(value) => values.push(value.to_string()),
            FilterXmlCursor::Elem(element) => values.push(element.string_value.clone()),
            FilterXmlCursor::Document => {}
        }
    }
    Ok(values)
}

/// CHOOSE: evaluate only the selected value and keep it a reference when it
/// is one, so `SUM(CHOOSE(2,A1:A3,B1:B3))` sums the second range.
#[inline(never)]
pub(super) fn choose_call(args: &[Expr], env: &Environment<'_>) -> Result<CalcValue, FormulaError> {
    arity("CHOOSE", args, 2, 255)?;
    let index = number_argument(&args[0], env)?.trunc();
    if index < 1.0 || index > (args.len() - 1) as f64 {
        return Err(FormulaError::Value);
    }
    let chosen = &args[index as usize];
    eval(chosen, env).map(|value| retain_reference(chosen, value))
}

/// ROWS and COLUMNS. A reference is measured from its addresses, so its cells
/// are not read and an error value in one of them does not matter. The
/// evaluator's limit on the size of a range still applies.
#[inline(never)]
pub(super) fn dimension_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 1, 1)?;
    let (rows, columns) = match &args[0] {
        Expr::Ref(_, _) => (1, 1),
        Expr::Range(_, start, end) => {
            let (first_column, first_row) = decode_ref(start)?;
            let (last_column, last_row) = decode_ref(end)?;
            let rows = first_row.abs_diff(last_row) + 1;
            let columns = first_column.abs_diff(last_column) + 1;
            if rows.saturating_mul(columns) > 100_000 {
                return Err(FormulaError::Num);
            }
            (rows, columns)
        }
        expression => match eval(expression, env)? {
            CalcValue::Scalar(value) | CalcValue::Referenced(value) => {
                propagate_value_error(&value)?;
                (1, 1)
            }
            CalcValue::Range(rows) => (rows.len(), rows.first().map_or(0, Vec::len)),
            CalcValue::Array(array) => (array.rows.len(), array.rows.first().map_or(0, Vec::len)),
        },
    };
    let count = if name == "ROWS" { rows } else { columns };
    Ok(Value::Number(count as f64))
}

const EXCEL_MAX_ROW: usize = 1_048_576;
const EXCEL_MAX_COLUMN: usize = 16_384;

/// Row and column of the formula cell from its canonical `Sheet!A1` key.
///
/// When no formula cell is supplied, the evaluator treats the formula as if it
/// sat on `A1` (row 1, column 1). That is a Workbook Forge profile; Microsoft
/// always has a worksheet cell.
fn formula_cell_row_column(cell_key: &str) -> Result<(usize, usize), FormulaError> {
    if cell_key.is_empty() {
        return Ok((1, 1));
    }
    let address = cell_key
        .rsplit_once('!')
        .map_or(cell_key, |(_, address)| address);
    let (column, row) = decode_ref(address)?;
    Ok((row, column))
}

/// ROW and COLUMN. A reference is read from its address, not its value.
///
/// Microsoft: an omitted reference is the cell that holds the formula. A range
/// that is not entered as an array returns the first row (ROW) or the leftmost
/// column (COLUMN), matching Microsoft's COLUMN non-array rule. Cells are not
/// read. A non-reference argument returns `#VALUE!`. Vertical or horizontal
/// array results for a multi-cell reference are outside this slice.
#[inline(never)]
pub(super) fn row_column_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 0, 1)?;
    let (row, column) = match args.first() {
        None => formula_cell_row_column(env.cell_key)?,
        Some(Expr::Missing) => return Err(FormulaError::Value),
        Some(Expr::Ref(_, address)) => {
            let (column, row) = decode_ref(address)?;
            (row, column)
        }
        Some(Expr::Range(_, start, end)) => {
            let (first_column, first_row) = decode_ref(start)?;
            let (last_column, last_row) = decode_ref(end)?;
            (first_row.min(last_row), first_column.min(last_column))
        }
        Some(expression) => match eval(expression, env)? {
            CalcValue::Scalar(Value::Error(error)) | CalcValue::Referenced(Value::Error(error)) => {
                return Err(error);
            }
            _ => return Err(FormulaError::Value),
        },
    };
    let value = if name == "ROW" { row } else { column };
    Ok(Value::Number(value as f64))
}

/// Sheet name for ADDRESS: quote when Excel would, leave simple names bare.
fn address_sheet_prefix(sheet_text: &str) -> String {
    let looks_like_cell = validate_cell_ref(sheet_text).is_ok();
    let simple = !sheet_text.is_empty()
        && sheet_text
            .chars()
            .all(|character| character.is_ascii_alphanumeric() || character == '_')
        && !sheet_text.as_bytes()[0].is_ascii_digit()
        && !looks_like_cell;
    if simple {
        format!("{sheet_text}!")
    } else {
        format!("'{}'!", sheet_text.replace('\'', "''"))
    }
}

fn column_letters(mut column: usize) -> String {
    let mut letters = String::new();
    while column > 0 {
        let rem = (column - 1) % 26;
        letters.insert(0, (b'A' + rem as u8) as char);
        column = (column - 1) / 26;
    }
    letters
}

/// ADDRESS from Microsoft's abs_num / A1 / sheet_text table.
#[inline(never)]
pub(super) fn address_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("ADDRESS", args, 2, 5)?;
    if matches!(args[0], Expr::Missing) || matches!(args[1], Expr::Missing) {
        return Err(FormulaError::Value);
    }
    let row_value = scalar_argument(&args[0], env)?;
    let column_value = scalar_argument(&args[1], env)?;
    let abs_num = if args.len() <= 2 || matches!(args[2], Expr::Missing) {
        1.0
    } else {
        number_argument(&args[2], env)?
    };
    let a1_style = if args.len() <= 3 || matches!(args[3], Expr::Missing) {
        true
    } else {
        truthy(&scalar_argument(&args[3], env)?)?
    };
    let sheet_text = if args.len() <= 4 || matches!(args[4], Expr::Missing) {
        None
    } else {
        Some(to_text(&scalar_argument(&args[4], env)?)?)
    };
    // Fractional row/column/abs_num are truncated toward zero as a Workbook
    // Forge profile; Microsoft's ADDRESS page does not define fractions.
    let row = to_number(&row_value)?.trunc() as i64;
    let column = to_number(&column_value)?.trunc() as i64;
    let abs_code = abs_num.trunc() as i64;
    if row < 1 || row as usize > EXCEL_MAX_ROW || column < 1 || column as usize > EXCEL_MAX_COLUMN {
        return Err(FormulaError::Value);
    }
    if !(1..=4).contains(&abs_code) {
        return Err(FormulaError::Value);
    }
    let row = row as usize;
    let column = column as usize;
    let cell = if a1_style {
        let letters = column_letters(column);
        let absolute_column = matches!(abs_code, 1 | 3);
        let absolute_row = matches!(abs_code, 1 | 2);
        format!(
            "{}{}{}{}",
            if absolute_column { "$" } else { "" },
            letters,
            if absolute_row { "$" } else { "" },
            row
        )
    } else {
        let row_part = if matches!(abs_code, 1 | 2) {
            format!("R{row}")
        } else {
            format!("R[{row}]")
        };
        let column_part = if matches!(abs_code, 1 | 3) {
            format!("C{column}")
        } else {
            format!("C[{column}]")
        };
        format!("{row_part}{column_part}")
    };
    let address = match sheet_text {
        None => cell,
        Some(sheet) => format!("{}{cell}", address_sheet_prefix(&sheet)),
    };
    Ok(Value::Text(address))
}

/// AREAS: how many contiguous blocks a reference names.
///
/// A cell or range written in the formula is one area and is not read. A
/// reference union in extra parentheses counts its references, so Microsoft's
/// `AREAS((B2:D4,E5,F6:I9))` is 3. An intersection is one area, or `#NULL!`
/// when its references do not overlap (`AREAS(B2:D4 B2)` is 1). A successful
/// INDEX or OFFSET result counts as one area. A typed value or computed array
/// is `#VALUE!`.
#[inline(never)]
pub(super) fn areas_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("AREAS", args, 1, 1)?;
    match &args[0] {
        // An item that resolved to an error (an intersection with no overlap
        // is #NULL!) is returned rather than counted; references are not read.
        Expr::Union(items) => match items.iter().find_map(|item| match item {
            Expr::Error(error) => Some(error.clone()),
            _ => None,
        }) {
            Some(error) => Err(error),
            None => Ok(Value::Number(items.len() as f64)),
        },
        Expr::Ref(_, _) | Expr::Range(_, _, _) => Ok(Value::Number(1.0)),
        expression => match eval(expression, env) {
            Ok(CalcValue::Range(_) | CalcValue::Referenced(_)) => Ok(Value::Number(1.0)),
            Ok(CalcValue::Array(_)) => Err(FormulaError::Value),
            Ok(CalcValue::Scalar(Value::Error(error))) => Err(error),
            Ok(CalcValue::Scalar(_)) if returns_reference(expression) => Ok(Value::Number(1.0)),
            Ok(CalcValue::Scalar(_)) => Err(FormulaError::Value),
            Err(error) => Err(error),
        },
    }
}

fn formula_bar_text(text: &str) -> String {
    let body = text.trim();
    if body.starts_with('=') {
        body.to_string()
    } else {
        format!("={body}")
    }
}

fn reference_within_grid(address: &str) -> bool {
    match decode_ref(address) {
        Ok((column, row)) => {
            (1..=EXCEL_MAX_ROW).contains(&row) && (1..=EXCEL_MAX_COLUMN).contains(&column)
        }
        Err(_) => false,
    }
}

fn reference_sheet_and_corner(expression: &Expr) -> Result<Option<(&str, String)>, FormulaError> {
    match expression {
        Expr::Ref(sheet, address) => {
            if !reference_within_grid(address) {
                return Err(FormulaError::Ref);
            }
            Ok(Some((sheet.as_str(), address.clone())))
        }
        Expr::Range(sheet, start, end) => {
            if !reference_within_grid(start) || !reference_within_grid(end) {
                return Err(FormulaError::Ref);
            }
            let (first_column, first_row) = decode_ref(start)?;
            let (last_column, last_row) = decode_ref(end)?;
            let corner = format!(
                "{}{}",
                column_letters(first_column.min(last_column)),
                first_row.min(last_row)
            );
            Ok(Some((sheet.as_str(), corner)))
        }
        _ => Ok(None),
    }
}

fn authored_formula(address: &str, sheet: &str, env: &Environment<'_>) -> Option<String> {
    let local = address.replace('$', "").to_ascii_uppercase();
    let origin = if sheet.is_empty() {
        env.sheet_name
    } else {
        sheet
    };
    let qualified = format!("{}!{local}", origin.to_ascii_lowercase());
    if let Some(formulas) = env.cell_formulas {
        for key in [&qualified, &local] {
            if let Some(text) = formulas.get(key)
                && !text.trim().is_empty()
            {
                return Some(formula_bar_text(text));
            }
        }
        // Toolkit keys keep the sheet's authored casing; try an exact Sheet!A1.
        let exact = format!("{origin}!{local}");
        if let Some(text) = formulas.get(&exact)
            && !text.trim().is_empty()
        {
            return Some(formula_bar_text(text));
        }
        // Case-insensitive scan for Sheet!A1 when casing differs.
        let folded_sheet = origin.to_ascii_lowercase();
        for (key, text) in formulas {
            if let Some((key_sheet, key_address)) = key.rsplit_once('!')
                && key_sheet.eq_ignore_ascii_case(&folded_sheet)
                && key_address.eq_ignore_ascii_case(&local)
                && !text.trim().is_empty()
            {
                return Some(formula_bar_text(text));
            }
        }
    }
    if !env.cell_key.is_empty() {
        if let Some((key_sheet, key_address)) = env.cell_key.rsplit_once('!') {
            if key_sheet.eq_ignore_ascii_case(origin)
                && key_address.replace('$', "").eq_ignore_ascii_case(&local)
                && !env.formula_source.trim().is_empty()
            {
                return Some(formula_bar_text(env.formula_source));
            }
        } else if env.cell_key.replace('$', "").eq_ignore_ascii_case(&local)
            && sheet.is_empty()
            && !env.formula_source.trim().is_empty()
        {
            return Some(formula_bar_text(env.formula_source));
        }
    }
    None
}

fn workbook_sheet_names<'a>(env: &'a Environment<'_>) -> Vec<&'a str> {
    if let Some(names) = env.sheet_names
        && !names.is_empty()
    {
        return names.iter().map(String::as_str).collect();
    }
    vec![env.sheet_name]
}

fn sheet_number(name: &str, env: &Environment<'_>) -> Result<Value, FormulaError> {
    for (index, candidate) in workbook_sheet_names(env).into_iter().enumerate() {
        if candidate.eq_ignore_ascii_case(name) {
            return Ok(Value::Number((index + 1) as f64));
        }
    }
    Err(FormulaError::NA)
}

/// ISREF: TRUE when the argument is a reference (Microsoft IS functions).
pub(super) fn isref_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("ISREF", args, 1, 1)?;
    match &args[0] {
        Expr::Missing => Err(FormulaError::Value),
        expression => match reference_sheet_and_corner(expression) {
            Err(FormulaError::Ref) => Ok(Value::Bool(false)),
            Err(error) => Err(error),
            Ok(Some(_)) => Ok(Value::Bool(true)),
            Ok(None) => match eval(expression, env) {
                Ok(CalcValue::Range(_) | CalcValue::Referenced(_)) => Ok(Value::Bool(true)),
                Ok(CalcValue::Array(_)) => Ok(Value::Bool(false)),
                Ok(CalcValue::Scalar(Value::Error(_))) => Ok(Value::Bool(false)),
                Ok(CalcValue::Scalar(_)) if returns_reference(expression) => Ok(Value::Bool(true)),
                Ok(CalcValue::Scalar(_)) => Ok(Value::Bool(false)),
                // Worksheet errors map to FALSE; Spec 03 refusals must propagate.
                Err(error) if error.excel_code().is_none() => Err(error),
                Err(_) => Ok(Value::Bool(false)),
            },
        },
    }
}

/// FORMULATEXT: formula-bar text of the referenced cell (Microsoft).
pub(super) fn formulatext_call(
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity("FORMULATEXT", args, 1, 1)?;
    match &args[0] {
        Expr::Missing => Err(FormulaError::Value),
        expression => match reference_sheet_and_corner(expression)? {
            Some((sheet, address)) => match authored_formula(&address, sheet, env) {
                Some(text) if text.chars().count() <= 8192 => Ok(Value::Text(text)),
                Some(_) => Err(FormulaError::NA),
                None => Err(FormulaError::NA),
            },
            None => match eval(expression, env) {
                Ok(CalcValue::Scalar(Value::Error(error))) => Err(error),
                Ok(CalcValue::Range(_) | CalcValue::Referenced(_)) => Err(FormulaError::NA),
                Ok(CalcValue::Scalar(_)) if returns_reference(expression) => Err(FormulaError::NA),
                Ok(_) => Err(FormulaError::Value),
                Err(error) => Err(error),
            },
        },
    }
}

/// ISFORMULA: TRUE when the referenced cell holds a formula (Microsoft).
pub(super) fn isformula_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("ISFORMULA", args, 1, 1)?;
    match &args[0] {
        Expr::Missing => Err(FormulaError::Value),
        expression => match reference_sheet_and_corner(expression) {
            Err(_) => Err(FormulaError::Value),
            Ok(Some((sheet, address))) => Ok(Value::Bool(
                authored_formula(&address, sheet, env).is_some(),
            )),
            Ok(None) => Err(FormulaError::Value),
        },
    }
}

/// SHEET: 1-based sheet number of a reference, name, or the formula cell.
pub(super) fn sheet_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("SHEET", args, 0, 1)?;
    match args.first() {
        None => sheet_number(env.sheet_name, env),
        Some(Expr::Missing) => Err(FormulaError::Value),
        Some(expression) => match reference_sheet_and_corner(expression)? {
            Some((sheet, _)) => {
                let name = if sheet.is_empty() {
                    env.sheet_name
                } else {
                    sheet
                };
                sheet_number(name, env)
            }
            None => match scalar_argument(expression, env)? {
                Value::Error(FormulaError::Ref) => Err(FormulaError::Ref),
                Value::Error(error) => Err(error),
                Value::Text(name) => sheet_number(&name, env),
                _ => Err(FormulaError::NA),
            },
        },
    }
}

/// SHEETS: workbook sheet count, or 1 for a single-sheet reference.
pub(super) fn sheets_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("SHEETS", args, 0, 1)?;
    match args.first() {
        None => Ok(Value::Number(workbook_sheet_names(env).len() as f64)),
        Some(Expr::Missing) => Err(FormulaError::Value),
        Some(expression) => match reference_sheet_and_corner(expression)? {
            Some(_) => Ok(Value::Number(1.0)),
            None => match eval(expression, env) {
                Ok(CalcValue::Range(_) | CalcValue::Referenced(_)) => Ok(Value::Number(1.0)),
                Ok(CalcValue::Scalar(_)) if returns_reference(expression) => Ok(Value::Number(1.0)),
                Ok(CalcValue::Scalar(Value::Error(_))) => Err(FormulaError::Ref),
                Ok(_) => Err(FormulaError::Ref),
                // Worksheet errors become #REF!; Spec 03 refusals must propagate
                // so IFERROR cannot swallow resource_limit.
                Err(error) if error.excel_code().is_none() => Err(error),
                Err(_) => Err(FormulaError::Ref),
            },
        },
    }
}

fn trunc_grid_offset(value: f64) -> Result<i64, FormulaError> {
    if !value.is_finite() {
        return Err(FormulaError::Num);
    }
    let truncated = value.trunc();
    if !(i64::MIN as f64..=i64::MAX as f64).contains(&truncated) {
        return Err(FormulaError::Ref);
    }
    Ok(truncated as i64)
}

fn trunc_positive_size(value: f64) -> Result<i64, FormulaError> {
    if !value.is_finite() {
        return Err(FormulaError::Num);
    }
    let truncated = value.trunc();
    if truncated < 1.0 {
        return Err(FormulaError::Value);
    }
    if truncated > i64::MAX as f64 {
        return Err(FormulaError::Ref);
    }
    Ok(truncated as i64)
}

/// OFFSET: a reference shifted by rows and columns.
///
/// The first argument must be a cell or range written in the formula. Height
/// and width omitted keep the reference size; after truncating toward zero
/// they must be at least 1. A result that leaves Excel's grid is `#REF!`. A
/// one-cell result is a selected cell; several cells are a range.
#[inline(never)]
pub(super) fn offset_call(args: &[Expr], env: &Environment<'_>) -> Result<CalcValue, FormulaError> {
    arity("OFFSET", args, 3, 5)?;
    let (sheet, origin_row, origin_column, mut height, mut width) = match &args[0] {
        Expr::Ref(sheet, address) => {
            let (column, row) = decode_ref(address)?;
            (sheet.as_str(), row as i64, column as i64, 1_i64, 1_i64)
        }
        Expr::Range(sheet, start, end) => {
            let (c1, r1) = decode_ref(start)?;
            let (c2, r2) = decode_ref(end)?;
            let row = r1.min(r2) as i64;
            let column = c1.min(c2) as i64;
            (
                sheet.as_str(),
                row,
                column,
                r1.abs_diff(r2) as i64 + 1,
                c1.abs_diff(c2) as i64 + 1,
            )
        }
        other => {
            eval(other, env)?;
            return Err(FormulaError::Value);
        }
    };
    if matches!(args[1], Expr::Missing) || matches!(args[2], Expr::Missing) {
        return Err(FormulaError::Value);
    }
    let rows = trunc_grid_offset(number_argument(&args[1], env)?)?;
    let cols = trunc_grid_offset(number_argument(&args[2], env)?)?;
    if let Some(argument) = args.get(3)
        && !matches!(argument, Expr::Missing)
    {
        height = trunc_positive_size(number_argument(argument, env)?)?;
    }
    if let Some(argument) = args.get(4)
        && !matches!(argument, Expr::Missing)
    {
        width = trunc_positive_size(number_argument(argument, env)?)?;
    }
    let start_row = origin_row + rows;
    let start_column = origin_column + cols;
    let end_row = start_row.saturating_add(height).saturating_sub(1);
    let end_column = start_column.saturating_add(width).saturating_sub(1);
    if start_row < 1
        || start_column < 1
        || end_row > EXCEL_MAX_ROW as i64
        || end_column > EXCEL_MAX_COLUMN as i64
    {
        return Err(FormulaError::Ref);
    }
    let start = encode_ref(start_column as usize, start_row as usize);
    let end = encode_ref(end_column as usize, end_row as usize);
    let values = read_range(env, sheet, &start, &end)?;
    if height == 1 && width == 1 {
        let value = values
            .into_iter()
            .next()
            .and_then(|row| row.into_iter().next())
            .unwrap_or(Value::Blank);
        return Ok(CalcValue::Scalar(value));
    }
    Ok(CalcValue::Range(values))
}

/// What a lookup compares: a number, text without case, or a logical value.
/// An empty cell and an error value have no key and never match.
#[derive(PartialEq, PartialOrd)]
enum LookupKey {
    Number(f64),
    Text(String),
    Logical(bool),
}

fn lookup_key(value: &Value) -> Option<LookupKey> {
    match value {
        Value::Number(number) => Some(LookupKey::Number(*number)),
        Value::Text(text) => Some(LookupKey::Text(
            text.chars().flat_map(char::to_lowercase).collect(),
        )),
        Value::Bool(flag) => Some(LookupKey::Logical(*flag)),
        Value::Blank | Value::Error(_) => None,
    }
}

/// The order of two keys of the same type; keys of different types have none.
fn key_order(left: &LookupKey, right: &LookupKey) -> Option<std::cmp::Ordering> {
    if std::mem::discriminant(left) == std::mem::discriminant(right) {
        left.partial_cmp(right)
    } else {
        None
    }
}

/// The position of the largest key of the lookup's type that is not above
/// the lookup; among equal keys, the last one.
fn approximate_position(keys: &[Value], lookup: &Value) -> Option<usize> {
    use std::cmp::Ordering::{Greater, Less};
    let lookup = lookup_key(lookup)?;
    let mut best: Option<(usize, LookupKey)> = None;
    for (index, value) in keys.iter().enumerate() {
        let Some(key) = lookup_key(value) else {
            continue;
        };
        if matches!(key_order(&key, &lookup), None | Some(Greater)) {
            continue;
        }
        if best
            .as_ref()
            .is_none_or(|(_, held)| key_order(&key, held) != Some(Less))
        {
            best = Some((index, key));
        }
    }
    best.map(|(index, _)| index)
}

/// The position of the first key equal to the lookup. A text lookup that
/// holds `?`, `*` or `~` is a wildcard pattern over text keys.
fn exact_position(
    keys: &[Value],
    lookup: &Value,
    env: &Environment<'_>,
) -> Result<Option<usize>, FormulaError> {
    let Some(lookup_key_value) = lookup_key(lookup) else {
        return Ok(None);
    };
    let pattern = match lookup {
        Value::Text(text) if text.chars().any(|ch| matches!(ch, '*' | '?' | '~')) => {
            Some(WildcardPattern::new(text)?)
        }
        _ => None,
    };
    for (index, value) in keys.iter().enumerate() {
        // Exact HLOOKUP reads first-row cells left to right, the same rule as
        // exact MATCH/VLOOKUP: an error cell reached before a match is the
        // result. Approximate search still skips error cells.
        if let Value::Error(error) = value {
            return Err(error.clone());
        }
        let matched = match (&pattern, value) {
            (Some(pattern), Value::Text(text)) => {
                wildcard_match(pattern, text, &env.wildcard_work_remaining)?
            }
            (Some(_), _) => false,
            (None, _) => lookup_key(value).is_some_and(|key| {
                key_order(&key, &lookup_key_value) == Some(std::cmp::Ordering::Equal)
            }),
        };
        if matched {
            return Ok(Some(index));
        }
    }
    Ok(None)
}

/// HLOOKUP: find a value in the first row of a table and return the value in
/// the same column from the requested row.
#[inline(never)]
pub(super) fn hlookup_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("HLOOKUP", args, 3, 4)?;
    let lookup = scalar_argument(&args[0], env)?;
    // The table is a range, a computed array, or one cell as a one-by-one
    // table. A value typed directly is not a table.
    let table = match eval(&args[1], env)? {
        CalcValue::Range(rows) => rows,
        CalcValue::Array(array) => array.rows,
        CalcValue::Referenced(value) => vec![vec![value]],
        CalcValue::Scalar(value) if matches!(args[1], Expr::Ref(_, _)) => vec![vec![value]],
        CalcValue::Scalar(value) => {
            propagate_value_error(&value)?;
            return Err(FormulaError::Value);
        }
    };
    let row = number_argument(&args[2], env)?.trunc();
    if row < 1.0 {
        return Err(FormulaError::Value);
    }
    if row > table.len() as f64 {
        return Err(FormulaError::Ref);
    }
    let approximate = match args.get(3) {
        Some(expression) => truthy(&scalar_argument(expression, env)?)?,
        None => true,
    };
    let keys = table.first().ok_or(FormulaError::NA)?;
    let found = if approximate {
        approximate_position(keys, &lookup)
    } else {
        exact_position(keys, &lookup, env)?
    };
    let column = found.ok_or(FormulaError::NA)?;
    Ok(table[row as usize - 1][column].clone())
}

/// Every entry of an XNPV or XIRR series, which must all be numbers.
fn numeric_series(expression: &Expr, env: &Environment<'_>) -> Result<Vec<f64>, FormulaError> {
    let mut numbers = Vec::new();
    for value in flatten(eval(expression, env)?) {
        match value {
            Value::Error(error) => return Err(error),
            Value::Number(number) if number.is_finite() => numbers.push(number),
            Value::Number(_) => return Err(FormulaError::Num),
            _ => return Err(FormulaError::Value),
        }
    }
    Ok(numbers)
}

/// The numbers a periodic cash-flow function reads from one argument, by the
/// aggregate rule: typed directly, numbers, logical values and plain numeric
/// text count; inside a reference or array only numbers count.
fn cash_flows(expression: &Expr, env: &Environment<'_>) -> Result<Vec<f64>, FormulaError> {
    let mut numbers = Vec::new();
    collect_numbers(expression, env, &mut numbers)?;
    if numbers.iter().any(|number| !number.is_finite()) {
        return Err(FormulaError::Num);
    }
    Ok(numbers)
}

/// Whether the flows hold at least one positive and one negative number.
fn has_both_signs(flows: &[f64]) -> bool {
    flows.iter().any(|flow| *flow > 0.0) && flows.iter().any(|flow| *flow < 0.0)
}

/// The time of each dated flow in 365-day years after the first date.
///
/// Dates are truncated to whole days. A date outside the serial range is
/// `#VALUE!`; a different number of values and dates, or a date before the
/// first one, is `#NUM!`.
fn schedule_years(values: &[f64], dates: &[f64]) -> Result<Vec<f64>, FormulaError> {
    let mut days = Vec::with_capacity(dates.len());
    for date in dates {
        let day = date.trunc();
        if !(0.0..=MAX_EXCEL_DATE_SERIAL as f64).contains(&day) {
            return Err(FormulaError::Value);
        }
        days.push(day);
    }
    if values.len() != days.len() {
        return Err(FormulaError::Num);
    }
    let first = days[0];
    if days.iter().any(|day| *day < first) {
        return Err(FormulaError::Num);
    }
    Ok(days.iter().map(|day| (day - first) / 365.0).collect())
}

/// The next Newton estimate of a rate from the equation's value and slope.
fn newton_step(rate: f64, value: f64, slope: f64) -> Result<f64, FormulaError> {
    if !value.is_finite() || !slope.is_finite() || slope == 0.0 {
        return Err(FormulaError::Num);
    }
    let next = rate - value / slope;
    if next.is_finite() {
        Ok(next)
    } else {
        Err(FormulaError::Num)
    }
}

/// Newton step for IRR: the flows are one period apart and the first is now.
fn periodic_rate_step(rate: f64, flows: &[f64]) -> Result<f64, FormulaError> {
    let base = 1.0 + rate;
    let mut discount = 1.0;
    let mut value = 0.0;
    let mut slope = 0.0;
    for (index, flow) in flows.iter().enumerate() {
        if discount == 0.0 {
            return Err(FormulaError::Num);
        }
        let term = flow / discount;
        value += term;
        slope -= index as f64 * term / base;
        discount *= base;
    }
    newton_step(rate, value, slope)
}

/// Newton step for XIRR: each flow is discounted over its 365-day years.
fn dated_rate_step(rate: f64, flows: &[f64], years: &[f64]) -> Result<f64, FormulaError> {
    let base = 1.0 + rate;
    let mut value = 0.0;
    let mut slope = 0.0;
    for (flow, year) in flows.iter().zip(years) {
        let discount = base.powf(*year);
        if discount == 0.0 {
            return Err(FormulaError::Num);
        }
        let term = flow / discount;
        value += term;
        slope -= year * term / base;
    }
    newton_step(rate, value, slope)
}

/// Value and slope of `pv*(1+r)^n + pmt*(1+r*type)*((1+r)^n-1)/r + fv` at a
/// rate; `None` when either is not finite.
fn annuity_value_slope(rate: f64, terms: &[f64; 5]) -> Option<(f64, f64)> {
    let [nper, payment, present, future, due] = *terms;
    let (value, slope) = if rate == 0.0 {
        (
            present + payment * nper + future,
            present * nper + payment * (due * nper + nper * (nper - 1.0) / 2.0),
        )
    } else {
        let exponent = nper * rate.ln_1p();
        let growth = exponent.exp();
        let growth_less_one = exponent.exp_m1();
        if !growth.is_finite() || !growth_less_one.is_finite() {
            return None;
        }
        let growth_slope = nper * growth / (1.0 + rate);
        let annuity = growth_less_one / rate;
        let annuity_slope = (growth_slope - annuity) / rate;
        let timing = 1.0 + rate * due;
        (
            present * growth + payment * timing * annuity + future,
            present * growth_slope + payment * (due * annuity + timing * annuity_slope),
        )
    };
    (value.is_finite() && slope.is_finite()).then_some((value, slope))
}

/// Newton step for RATE on
/// `pv*(1+r)^n + pmt*(1+r*type)*((1+r)^n-1)/r + fv = 0`.
fn annuity_rate_step(rate: f64, terms: &[f64; 5]) -> Result<f64, FormulaError> {
    let (value, slope) = annuity_value_slope(rate, terms).ok_or(FormulaError::Num)?;
    newton_step(rate, value, slope)
}

/// A safeguarded search for RATE when Newton's method from the guess fails.
///
/// Rates are tried outward from the guess on both sides, at steps that double
/// from 0.001 in `ln(1 + rate)`, so every rate stays above -100 percent and
/// the sign change nearest the guess brackets a root. Newton's method then
/// runs inside that bracket, and a step that would leave it bisects instead.
/// The rate is returned when a step moves it by no more than `tolerance`.
/// Each doubling and each step inside the bracket counts as one of `tries`;
/// no bracket, or no result within `tries`, is `#NUM!`.
fn bracketed_rate(
    guess: f64,
    tolerance: f64,
    tries: usize,
    value_slope: impl Fn(f64) -> Option<(f64, f64)>,
) -> Result<Value, FormulaError> {
    if guess.is_nan() || guess <= -1.0 {
        return Err(FormulaError::Num);
    }
    let origin = guess.ln_1p();
    let (first, _) = value_slope(guess).ok_or(FormulaError::Num)?;
    if first == 0.0 {
        return finite_number(guess);
    }
    let mut sides = [(guess, first), (guess, first)];
    let mut open_sides = [true, true];
    let mut bracket = None;
    let mut used = 0;
    while used < tries && bracket.is_none() && open_sides.iter().any(|open| *open) {
        let width = 0.001 * (1u64 << used) as f64;
        used += 1;
        for (side, direction) in [1.0, -1.0].into_iter().enumerate() {
            if !open_sides[side] {
                continue;
            }
            let rate = (origin + direction * width).exp_m1();
            let point = if rate > -1.0 && rate < f64::INFINITY {
                value_slope(rate)
            } else {
                None
            };
            let Some((value, _)) = point else {
                open_sides[side] = false;
                continue;
            };
            if value == 0.0 {
                return finite_number(rate);
            }
            let (previous_rate, previous_value) = sides[side];
            if (value < 0.0) != (previous_value < 0.0) {
                bracket = Some((previous_rate, rate, previous_value));
                break;
            }
            sides[side] = (rate, value);
        }
    }
    let (mut low, mut high, mut low_value) = bracket.ok_or(FormulaError::Num)?;
    if low > high {
        std::mem::swap(&mut low, &mut high);
        low_value = -low_value;
    }
    let mut rate = 0.5 * (low + high);
    for _ in used..tries {
        let (value, slope) = value_slope(rate).ok_or(FormulaError::Num)?;
        if value == 0.0 {
            return finite_number(rate);
        }
        if (value < 0.0) == (low_value < 0.0) {
            low = rate;
        } else {
            high = rate;
        }
        let mut next = if slope != 0.0 {
            rate - value / slope
        } else {
            f64::NAN
        };
        if !(low < next && next < high) {
            next = 0.5 * (low + high);
        }
        if (next - rate).abs() <= tolerance {
            return finite_number(next);
        }
        rate = next;
    }
    Err(FormulaError::Num)
}

/// Newton's method on the rate, starting from `guess`.
///
/// The rate is returned when a Newton step moves it by no more than
/// `tolerance`. A step that would put the rate at or below -100 percent moves
/// it halfway to -100 percent instead, and counts as a try. `tries` tries
/// without a result is `#NUM!`, as is a guess at or below -100 percent.
fn solve_rate(
    guess: f64,
    tolerance: f64,
    tries: usize,
    step: impl Fn(f64) -> Result<f64, FormulaError>,
) -> Result<Value, FormulaError> {
    let mut rate = guess;
    for _ in 0..tries {
        if rate <= -1.0 {
            return Err(FormulaError::Num);
        }
        let next = step(rate)?;
        if next <= -1.0 {
            rate = (rate - 1.0) / 2.0;
        } else if (next - rate).abs() <= tolerance {
            return finite_number(next);
        } else {
            rate = next;
        }
    }
    Err(FormulaError::Num)
}

/// An optional guess: 0.1 when the argument is left out.
fn rate_guess(expression: Option<&Expr>, env: &Environment<'_>) -> Result<f64, FormulaError> {
    match expression {
        Some(expression) => {
            let guess = number_argument(expression, env)?;
            if guess.is_finite() {
                Ok(guess)
            } else {
                Err(FormulaError::Num)
            }
        }
        None => Ok(0.1),
    }
}

/// One finite scalar rate argument.
fn rate_argument(expression: &Expr, env: &Environment<'_>) -> Result<f64, FormulaError> {
    let rate = number_argument(expression, env)?;
    if rate.is_finite() {
        Ok(rate)
    } else {
        Err(FormulaError::Num)
    }
}

/// The six RATE arguments as numbers: nper, pmt, pv, fv, type and guess.
fn rate_terms(args: &[Expr], env: &Environment<'_>) -> Result<[f64; 6], FormulaError> {
    let future_given = args
        .get(3)
        .is_some_and(|future| !matches!(future, Expr::Missing));
    let mut values = Vec::with_capacity(6);
    let mut has_range = false;
    for (index, expression) in args.iter().enumerate() {
        // An empty fv or type counts as zero, and so does an empty pmt when
        // fv is given. Any other empty argument is `#VALUE!`.
        let may_be_empty = matches!(index, 3 | 4) || (index == 1 && future_given);
        if may_be_empty && matches!(expression, Expr::Missing) {
            values.push(Value::Number(0.0));
            continue;
        }
        match argument(expression, env)? {
            CalcValue::Scalar(value) | CalcValue::Referenced(value) => values.push(value),
            CalcValue::Range(_) | CalcValue::Array(_) => has_range = true,
        }
    }
    if has_range {
        return Err(FormulaError::Value);
    }
    for value in &values {
        propagate_value_error(value)?;
    }
    let mut terms = [0.0, 0.0, 0.0, 0.0, 0.0, 0.1];
    for (term, value) in terms.iter_mut().zip(&values) {
        *term = to_number(value)?;
        if !term.is_finite() {
            return Err(FormulaError::Num);
        }
    }
    Ok(terms)
}

/// NPV, IRR, XNPV, XIRR, RATE and MIRR.
#[inline(never)]
pub(super) fn cash_flow_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    match name {
        "NPV" => {
            arity(name, args, 2, 255)?;
            let rate = rate_argument(&args[0], env)?;
            let mut flows = Vec::new();
            for expression in &args[1..] {
                flows.extend(cash_flows(expression, env)?);
            }
            let base = 1.0 + rate;
            if base == 0.0 {
                return Err(FormulaError::Div0);
            }
            let mut discount = 1.0;
            let mut total = 0.0;
            for flow in &flows {
                discount *= base;
                if discount == 0.0 {
                    return Err(FormulaError::Num);
                }
                total += flow / discount;
            }
            finite_number(total)
        }
        "IRR" => {
            arity(name, args, 1, 2)?;
            let flows = cash_flows(&args[0], env)?;
            let guess = rate_guess(args.get(1), env)?;
            if !has_both_signs(&flows) {
                return Err(FormulaError::Num);
            }
            solve_rate(guess, 1e-7, 20, |rate| periodic_rate_step(rate, &flows))
        }
        "XNPV" => {
            arity(name, args, 3, 3)?;
            let rate = rate_argument(&args[0], env)?;
            let flows = numeric_series(&args[1], env)?;
            let dates = numeric_series(&args[2], env)?;
            let years = schedule_years(&flows, &dates)?;
            if rate <= -1.0 {
                return Err(FormulaError::Num);
            }
            let base = 1.0 + rate;
            let mut total = 0.0;
            for (flow, year) in flows.iter().zip(&years) {
                let discount = base.powf(*year);
                if discount == 0.0 {
                    return Err(FormulaError::Num);
                }
                total += flow / discount;
            }
            finite_number(total)
        }
        "XIRR" => {
            arity(name, args, 2, 3)?;
            let flows = numeric_series(&args[0], env)?;
            let dates = numeric_series(&args[1], env)?;
            let guess = rate_guess(args.get(2), env)?;
            let years = schedule_years(&flows, &dates)?;
            if !has_both_signs(&flows) {
                return Err(FormulaError::Num);
            }
            solve_rate(guess, 1e-8, 100, |rate| {
                dated_rate_step(rate, &flows, &years)
            })
        }
        "RATE" => {
            arity(name, args, 3, 6)?;
            let [nper, payment, present, future, due, guess] = rate_terms(args, env)?;
            if nper <= 0.0 || (due != 0.0 && due != 1.0) {
                return Err(FormulaError::Num);
            }
            let terms = [nper, payment, present, future, due];
            // The annuity equation can hold at -100 percent itself, which is
            // not a rate RATE returns. A search that settles within the
            // accuracy of that boundary has found it, not a rate above it.
            // Excel for Mac 16.118 finds RATE(360,-1798.65,300000) near 0.005
            // (ROUND(...*12,4) = 0.06, observed 2026-12-20) where 20 Newton steps
            // from 0.1 do not settle, so a failed Newton search falls back to a
            // bracketed search.
            let found = solve_rate(guess, 1e-7, 20, |rate| annuity_rate_step(rate, &terms))
                .or_else(|_| {
                    bracketed_rate(guess, 1e-7, 20, |rate| annuity_value_slope(rate, &terms))
                })?;
            match found {
                Value::Number(rate) if rate + 1.0 <= 1e-7 => Err(FormulaError::Num),
                value => Ok(value),
            }
        }
        _ => {
            arity(name, args, 3, 3)?;
            let flows = cash_flows(&args[0], env)?;
            let finance = rate_argument(&args[1], env)?;
            let reinvest = rate_argument(&args[2], env)?;
            if finance <= -1.0 || reinvest <= -1.0 {
                return Err(FormulaError::Num);
            }
            if !has_both_signs(&flows) {
                return Err(FormulaError::Div0);
            }
            let finance_base = 1.0 + finance;
            let reinvest_base = 1.0 + reinvest;
            let mut discount = 1.0;
            let mut cost = 0.0;
            let mut income = 0.0;
            for flow in &flows {
                income = income * reinvest_base + flow.max(0.0);
                if *flow < 0.0 {
                    if discount == 0.0 {
                        return Err(FormulaError::Num);
                    }
                    cost += flow / discount;
                }
                discount *= finance_base;
            }
            if cost == 0.0 || !cost.is_finite() || !income.is_finite() {
                return Err(FormulaError::Num);
            }
            let periods = (flows.len() - 1) as f64;
            finite_number((-income / cost).powf(1.0 / periods) - 1.0)
        }
    }
}

const BIT_MAX: u64 = (1u64 << 48) - 1;
const BASE_NUM_MAX: u64 = 1u64 << 53;
const SHIFT_ABS_MAX: i64 = 53;
const BASE_DIGITS: &[u8] = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ";

fn bit_integer(value: &Value, allow_negative: bool, truncate: bool) -> Result<i64, FormulaError> {
    let numeric = to_number(value)?;
    if !numeric.is_finite() {
        return Err(FormulaError::Num);
    }
    // Microsoft requires these arguments to be at least 0, so a negative
    // fraction such as -0.5 is refused before truncation can turn it into 0.
    if !allow_negative && numeric < 0.0 {
        return Err(FormulaError::Num);
    }
    let whole = if truncate {
        numeric.trunc() as i64
    } else {
        if numeric != numeric.floor() {
            return Err(FormulaError::Num);
        }
        numeric as i64
    };
    if !allow_negative && whole < 0 {
        return Err(FormulaError::Num);
    }
    Ok(whole)
}

fn bit_operand(value: &Value) -> Result<u64, FormulaError> {
    let whole = bit_integer(value, false, false)?;
    if whole as u64 > BIT_MAX {
        return Err(FormulaError::Num);
    }
    Ok(whole as u64)
}

/// Bitwise operators and BASE/DECIMAL conversions from Microsoft's pages.
#[inline(never)]
pub(super) fn bit_base_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let (min, max) = match name {
        "BASE" => (2, 3),
        _ => (2, 2),
    };
    arity(name, args, min, max)?;
    let values = scalar_arguments(args, env)?;
    match name {
        "BITAND" | "BITOR" | "BITXOR" => {
            let left = bit_operand(&values[0])?;
            let right = bit_operand(&values[1])?;
            let result = match name {
                "BITAND" => left & right,
                "BITOR" => left | right,
                _ => left ^ right,
            };
            Ok(Value::Number(result as f64))
        }
        "BITLSHIFT" | "BITRSHIFT" => {
            let number = bit_operand(&values[0])?;
            let mut shift = bit_integer(&values[1], true, false)?;
            if shift.unsigned_abs() > SHIFT_ABS_MAX as u64 {
                return Err(FormulaError::Num);
            }
            if name == "BITRSHIFT" {
                shift = -shift;
            }
            let result = if shift >= 0 {
                let shift = shift as u32;
                if shift > 0 && number > (BIT_MAX >> shift) {
                    return Err(FormulaError::Num);
                }
                number << shift
            } else {
                number >> ((-shift) as u32)
            };
            Ok(Value::Number(result as f64))
        }
        "BASE" => {
            let number = bit_integer(&values[0], false, true)?;
            if number as u64 >= BASE_NUM_MAX {
                return Err(FormulaError::Num);
            }
            let radix = bit_integer(&values[1], false, true)?;
            if !(2..=36).contains(&radix) {
                return Err(FormulaError::Num);
            }
            let min_length = if values.len() == 3 {
                let length = bit_integer(&values[2], false, true)?;
                if length > 255 {
                    return Err(FormulaError::Num);
                }
                length as usize
            } else {
                0
            };
            let mut digits = if number == 0 {
                String::from("0")
            } else {
                let mut chars = Vec::new();
                let mut value = number as u64;
                let radix = radix as u64;
                while value > 0 {
                    let rem = (value % radix) as usize;
                    chars.push(BASE_DIGITS[rem] as char);
                    value /= radix;
                }
                chars.iter().rev().collect()
            };
            if digits.len() < min_length {
                digits = format!("{digits:0>min_length$}");
            }
            Ok(Value::Text(digits))
        }
        "DECIMAL" => {
            let text = match &values[0] {
                Value::Bool(flag) => {
                    if *flag {
                        "TRUE".to_string()
                    } else {
                        "FALSE".to_string()
                    }
                }
                Value::Number(number) => {
                    if !number.is_finite() || *number != number.floor() {
                        return Err(FormulaError::Num);
                    }
                    // Keep the full decimal spelling; casting through i64 saturates
                    // above i64::MAX (for example 1E20) and changes the digit string.
                    format!("{number:.0}")
                }
                Value::Blank => String::new(),
                Value::Text(text) => text.clone(),
                Value::Error(error) => return Err(error.clone()),
            };
            if text.encode_utf16().count() > 255 {
                return Err(FormulaError::Value);
            }
            let radix = bit_integer(&values[1], false, true)?;
            if !(2..=36).contains(&radix) {
                return Err(FormulaError::Num);
            }
            if text.is_empty() {
                return Err(FormulaError::Num);
            }
            let digits = &BASE_DIGITS[..radix as usize];
            let mut total: u64 = 0;
            for ch in text.chars() {
                let upper = ch.to_ascii_uppercase();
                if !upper.is_ascii() {
                    return Err(FormulaError::Num);
                }
                let upper = upper as u8;
                let index = match digits.iter().position(|&digit| digit == upper) {
                    Some(index) => index as u64,
                    None => return Err(FormulaError::Num),
                };
                total = total
                    .checked_mul(radix as u64)
                    .and_then(|value| value.checked_add(index))
                    .ok_or(FormulaError::Num)?;
                if total >= BASE_NUM_MAX {
                    return Err(FormulaError::Num);
                }
            }
            Ok(Value::Number(total as f64))
        }
        _ => unreachable!("bit_base_call name is one of the seven bitwise/base functions"),
    }
}

fn radix_bits(radix: u32) -> u32 {
    match radix {
        2 => 10,
        8 => 30,
        16 => 40,
        _ => unreachable!("engineering conversion radix is 2, 8, or 16"),
    }
}

fn radix_digits(radix: u32) -> &'static [u8] {
    match radix {
        2 => b"01",
        8 => b"01234567",
        16 => b"0123456789ABCDEF",
        _ => unreachable!("engineering conversion radix is 2, 8, or 16"),
    }
}

fn radix_digit_text(value: &Value) -> Result<String, FormulaError> {
    match value {
        Value::Error(error) => Err(error.clone()),
        Value::Bool(flag) => Ok(if *flag {
            "TRUE".to_string()
        } else {
            "FALSE".to_string()
        }),
        Value::Number(number) => {
            if !number.is_finite() || *number != number.floor() {
                return Err(FormulaError::Num);
            }
            Ok(format!("{number:.0}"))
        }
        Value::Blank => Ok(String::new()),
        Value::Text(text) => Ok(text.clone()),
    }
}

fn parse_twos_complement(text: &str, radix: u32) -> Result<i64, FormulaError> {
    let bits = radix_bits(radix);
    if text.is_empty() || text.chars().count() > 10 {
        return Err(FormulaError::Num);
    }
    let digits = radix_digits(radix);
    let mut total: u64 = 0;
    for ch in text.chars() {
        let upper = ch.to_ascii_uppercase();
        if !upper.is_ascii_alphanumeric() {
            return Err(FormulaError::Num);
        }
        let upper = upper as u8;
        let index = match digits.iter().position(|&digit| digit == upper) {
            Some(index) => index as u64,
            None => return Err(FormulaError::Num),
        };
        total = total
            .checked_mul(radix as u64)
            .and_then(|value| value.checked_add(index))
            .ok_or(FormulaError::Num)?;
    }
    let mask = (1u64 << bits) - 1;
    total &= mask;
    let sign_bit = 1u64 << (bits - 1);
    if total & sign_bit != 0 {
        Ok((total as i64) - (1i64 << bits))
    } else {
        Ok(total as i64)
    }
}

fn format_twos_complement(
    value: i64,
    radix: u32,
    places: Option<usize>,
) -> Result<String, FormulaError> {
    let bits = radix_bits(radix);
    let minimum = -(1i64 << (bits - 1));
    let maximum = (1i64 << (bits - 1)) - 1;
    if value < minimum || value > maximum {
        return Err(FormulaError::Num);
    }
    let mask = (1u64 << bits) - 1;
    let (unsigned, width) = if value < 0 {
        ((value as u64) & mask, 10usize)
    } else {
        let unsigned = value as u64;
        let width = match places {
            None => {
                if unsigned == 0 {
                    1
                } else {
                    let mut width = 0usize;
                    let mut probe = unsigned;
                    while probe > 0 {
                        probe /= radix as u64;
                        width += 1;
                    }
                    width
                }
            }
            Some(places) => places,
        };
        (unsigned, width)
    };
    let digits = radix_digits(radix);
    let mut chars = Vec::with_capacity(width);
    let mut remaining = unsigned;
    for _ in 0..width {
        let rem = (remaining % radix as u64) as usize;
        chars.push(digits[rem] as char);
        remaining /= radix as u64;
    }
    if remaining != 0 {
        return Err(FormulaError::Num);
    }
    Ok(chars.into_iter().rev().collect())
}

fn optional_places(value: Option<&Value>) -> Result<Option<usize>, FormulaError> {
    match value {
        None => Ok(None),
        Some(value) => {
            propagate_value_error(value)?;
            let number = to_number(value)?;
            if !number.is_finite() {
                return Err(FormulaError::Num);
            }
            let places = number.trunc() as i64;
            if !(1..=10).contains(&places) {
                return Err(FormulaError::Num);
            }
            Ok(Some(places as usize))
        }
    }
}

fn dec_source_integer(value: &Value) -> Result<i64, FormulaError> {
    propagate_value_error(value)?;
    let number = to_number(value)?;
    if !number.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(number.trunc() as i64)
}

fn conversion_source_radix(name: &str) -> Option<u32> {
    match name {
        "BIN2DEC" | "BIN2HEX" | "BIN2OCT" => Some(2),
        "HEX2BIN" | "HEX2DEC" | "HEX2OCT" => Some(16),
        "OCT2BIN" | "OCT2DEC" | "OCT2HEX" => Some(8),
        _ => None,
    }
}

fn conversion_dest_radix(name: &str) -> Option<u32> {
    match name {
        "BIN2HEX" | "DEC2HEX" | "OCT2HEX" => Some(16),
        "BIN2OCT" | "DEC2OCT" | "HEX2OCT" => Some(8),
        "DEC2BIN" | "HEX2BIN" | "OCT2BIN" => Some(2),
        _ => None,
    }
}

/// BIN2*/DEC2*/HEX2*/OCT2* conversions from Microsoft's engineering pages.
#[inline(never)]
pub(super) fn base_conversion_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let (min, max) = match name {
        "BIN2DEC" | "HEX2DEC" | "OCT2DEC" => (1, 1),
        _ => (1, 2),
    };
    arity(name, args, min, max)?;
    // Evaluate arguments left to right; omitted places stay absent.
    let first = match argument(&args[0], env)? {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => value,
        CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
    };
    propagate_value_error(&first)?;
    let places = if max == 2 {
        match args.get(1) {
            None | Some(Expr::Missing) => None,
            Some(expression) => match argument(expression, env)? {
                CalcValue::Scalar(value) | CalcValue::Referenced(value) => {
                    propagate_value_error(&value)?;
                    optional_places(Some(&value))?
                }
                CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
            },
        }
    } else {
        None
    };
    if let Some(dest) = conversion_dest_radix(name) {
        if name.starts_with("DEC2") {
            let number = dec_source_integer(&first)?;
            return Ok(Value::Text(format_twos_complement(number, dest, places)?));
        }
        let text = radix_digit_text(&first)?;
        let source = conversion_source_radix(name).expect("cross-base has a source radix");
        let signed = parse_twos_complement(&text, source)?;
        return Ok(Value::Text(format_twos_complement(signed, dest, places)?));
    }
    // *2DEC
    let text = radix_digit_text(&first)?;
    let source = conversion_source_radix(name).expect("*2DEC has a source radix");
    let signed = parse_twos_complement(&text, source)?;
    Ok(Value::Number(signed as f64))
}

/// Format a finite float like Excel General for complex text components.
/// Twin of Python `_excel_general_number` / `xlsx_features.general_text`.
fn excel_general_number(number: f64) -> String {
    if number == 0.0 {
        return "0".to_string();
    }
    if number.is_finite() && number == number.trunc() && number.abs() < 1e15 {
        return format!("{}", number as i64);
    }
    // Match Python `format(n, ".15g")` with `E` exponent (no Rust `g` fmt).
    let scientific = format!("{number:.14e}");
    let (mantissa, exponent) = scientific.split_once('e').expect("exponent");
    let exponent: i32 = exponent.parse().expect("exponent digits");
    let trim = |text: String| -> String {
        if text.contains('.') {
            text.trim_end_matches('0').trim_end_matches('.').to_string()
        } else {
            text
        }
    };
    if !(-4..15).contains(&exponent) {
        let sign = if exponent < 0 { '-' } else { '+' };
        return format!("{}E{sign}{:02}", trim(mantissa.to_string()), exponent.abs());
    }
    let text = trim(format!("{number:.*}", (14 - exponent).max(0) as usize));
    if text == "-0" { "0".to_string() } else { text }
}

fn format_complex(real: f64, imag: f64, suffix: &str) -> String {
    let mut real = real;
    let mut imag = imag;
    if real == 0.0 {
        real = 0.0;
    }
    if imag == 0.0 {
        imag = 0.0;
    }
    if real == 0.0 && imag == 0.0 {
        return "0".to_string();
    }
    if real == 0.0 {
        if imag == 1.0 {
            return suffix.to_string();
        }
        if imag == -1.0 {
            return format!("-{suffix}");
        }
        return format!("{}{suffix}", excel_general_number(imag));
    }
    if imag == 0.0 {
        return excel_general_number(real);
    }
    if imag == 1.0 {
        return format!("{}+{suffix}", excel_general_number(real));
    }
    if imag == -1.0 {
        return format!("{}-{suffix}", excel_general_number(real));
    }
    let imag_text = excel_general_number(imag);
    if imag_text.starts_with('-') {
        format!("{}{}{suffix}", excel_general_number(real), imag_text)
    } else {
        format!("{}+{}{suffix}", excel_general_number(real), imag_text)
    }
}

fn complex_out(real: f64, imag: f64, suffix: &str) -> Result<Value, FormulaError> {
    if !(real.is_finite() && imag.is_finite()) {
        return Err(FormulaError::Num);
    }
    Ok(Value::Text(format_complex(real, imag, suffix)))
}

fn parse_complex(value: &Value) -> Result<(f64, f64, Option<char>), FormulaError> {
    match value {
        Value::Error(error) => Err(error.clone()),
        Value::Bool(_) => Err(FormulaError::Value),
        Value::Blank => Ok((0.0, 0.0, None)),
        Value::Number(number) => {
            if !number.is_finite() {
                return Err(FormulaError::Num);
            }
            Ok((*number, 0.0, None))
        }
        Value::Text(text) => {
            let text = text.trim();
            if text.is_empty() {
                return Ok((0.0, 0.0, None));
            }
            if let Some(plain) = plain_number_text(text) {
                return Ok((plain, 0.0, None));
            }
            let suffix = match text.chars().last() {
                Some('i') | Some('j') => text.chars().last().unwrap(),
                _ => return Err(FormulaError::Num),
            };
            let body = &text[..text.len() - suffix.len_utf8()];
            if body.is_empty() || body == "+" {
                return Ok((0.0, 1.0, Some(suffix)));
            }
            if body == "-" {
                return Ok((0.0, -1.0, Some(suffix)));
            }
            let bytes = body.as_bytes();
            let mut split = None;
            for index in (1..bytes.len()).rev() {
                let ch = bytes[index] as char;
                if (ch == '+' || ch == '-') && !matches!(bytes[index - 1] as char, 'e' | 'E') {
                    split = Some(index);
                    break;
                }
            }
            let Some(split) = split else {
                let imag = plain_number_text(body).ok_or(FormulaError::Num)?;
                return Ok((0.0, imag, Some(suffix)));
            };
            let real_text = &body[..split];
            let imag_text = &body[split..];
            let real = if real_text.is_empty() {
                0.0
            } else {
                plain_number_text(real_text).ok_or(FormulaError::Num)?
            };
            let imag = if imag_text == "+" {
                1.0
            } else if imag_text == "-" {
                -1.0
            } else {
                plain_number_text(imag_text).ok_or(FormulaError::Num)?
            };
            Ok((real, imag, Some(suffix)))
        }
    }
}

fn resolve_suffix(items: &[(f64, f64, Option<char>)]) -> Result<char, FormulaError> {
    let mut suffix = None;
    for (_, _, item) in items {
        let Some(item) = *item else { continue };
        match suffix {
            None => suffix = Some(item),
            Some(existing) if existing != item => return Err(FormulaError::Value),
            _ => {}
        }
    }
    Ok(suffix.unwrap_or('i'))
}

fn complex_div(a: f64, b: f64, c: f64, d: f64) -> Result<(f64, f64), FormulaError> {
    let denom = c * c + d * d;
    if denom == 0.0 {
        return Err(FormulaError::Num);
    }
    Ok(((a * c + b * d) / denom, (b * c - a * d) / denom))
}

fn scalar_value(expression: &Expr, env: &Environment<'_>) -> Result<Value, FormulaError> {
    match argument(expression, env)? {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => Ok(value),
        CalcValue::Range(_) | CalcValue::Array(_) => Err(FormulaError::Value),
    }
}

/// COMPLEX and IM* engineering functions.
#[inline(never)]
pub(super) fn complex_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let (min, max) = match name {
        "COMPLEX" => (2, 3),
        "IMDIV" | "IMSUB" | "IMPOWER" => (2, 2),
        "IMSUM" | "IMPRODUCT" => (1, 255),
        _ => (1, 1),
    };
    arity(name, args, min, max)?;

    if name == "COMPLEX" {
        let numbers = number_arguments(&args[..2], env)?;
        let mut suffix = 'i';
        if let Some(expression) = args.get(2)
            && !matches!(expression, Expr::Missing)
        {
            match scalar_value(expression, env)? {
                Value::Error(error) => return Err(error),
                Value::Blank => suffix = 'i',
                Value::Text(text) => {
                    if text != "i" && text != "j" {
                        return Err(FormulaError::Value);
                    }
                    suffix = text.chars().next().unwrap();
                }
                _ => return Err(FormulaError::Value),
            }
        }
        return complex_out(numbers[0], numbers[1], &suffix.to_string());
    }

    if name == "IMPOWER" {
        let base = parse_complex(&scalar_value(&args[0], env)?)?;
        let power = to_number(&scalar_value(&args[1], env)?)?;
        let suffix = base.2.unwrap_or('i');
        if base.0 == 0.0 && base.1 == 0.0 {
            return if power > 0.0 {
                complex_out(0.0, 0.0, &suffix.to_string())
            } else {
                Err(FormulaError::Num)
            };
        }
        let modulus = base.0.hypot(base.1);
        let rooted = modulus.powf(power);
        if !rooted.is_finite() {
            return Err(FormulaError::Num);
        }
        let angle = base.1.atan2(base.0) * power;
        return complex_out(
            rooted * angle.cos(),
            rooted * angle.sin(),
            &suffix.to_string(),
        );
    }

    let mut items = Vec::with_capacity(args.len());
    // IMSUM / IMPRODUCT accept ranges and arrays (Microsoft multi-inumber form).
    // Other IM* functions stay on the scalar / one-cell boundary.
    if name == "IMSUM" || name == "IMPRODUCT" {
        for expression in args {
            let evaluated = argument(expression, env)?;
            for value in flatten(evaluated) {
                propagate_value_error(&value)?;
                items.push(parse_complex(&value)?);
            }
        }
        if items.is_empty() {
            return Err(FormulaError::Value);
        }
    } else {
        for expression in args {
            let value = scalar_value(expression, env)?;
            propagate_value_error(&value)?;
            items.push(parse_complex(&value)?);
        }
    }
    let suffix = resolve_suffix(&items)?;
    let suffix_text = suffix.to_string();

    match name {
        "IMREAL" => Ok(Value::Number(items[0].0)),
        "IMAGINARY" => Ok(Value::Number(items[0].1)),
        "IMABS" => finite_number(items[0].0.hypot(items[0].1)),
        "IMARGUMENT" => {
            if items[0].0 == 0.0 && items[0].1 == 0.0 {
                return Err(FormulaError::Div0);
            }
            finite_number(items[0].1.atan2(items[0].0))
        }
        "IMCONJUGATE" => complex_out(items[0].0, -items[0].1, &suffix_text),
        "IMSUM" => {
            let real: f64 = items.iter().map(|i| i.0).sum();
            let imag: f64 = items.iter().map(|i| i.1).sum();
            complex_out(real, imag, &suffix_text)
        }
        "IMSUB" => complex_out(
            items[0].0 - items[1].0,
            items[0].1 - items[1].1,
            &suffix_text,
        ),
        "IMPRODUCT" => {
            let mut total_r = 1.0;
            let mut total_i = 0.0;
            for item in &items {
                let next_r = total_r * item.0 - total_i * item.1;
                let next_i = total_r * item.1 + total_i * item.0;
                total_r = next_r;
                total_i = next_i;
            }
            complex_out(total_r, total_i, &suffix_text)
        }
        "IMDIV" => {
            let (real, imag) = complex_div(items[0].0, items[0].1, items[1].0, items[1].1)?;
            complex_out(real, imag, &suffix_text)
        }
        "IMSQRT" => {
            if items[0].0 == 0.0 && items[0].1 == 0.0 {
                return complex_out(0.0, 0.0, &suffix_text);
            }
            let root = items[0].0.hypot(items[0].1).sqrt();
            let theta = items[0].1.atan2(items[0].0) / 2.0;
            complex_out(root * theta.cos(), root * theta.sin(), &suffix_text)
        }
        "IMEXP" => {
            let scale = items[0].0.exp();
            complex_out(
                scale * items[0].1.cos(),
                scale * items[0].1.sin(),
                &suffix_text,
            )
        }
        "IMLN" | "IMLOG10" | "IMLOG2" => {
            if items[0].0 == 0.0 && items[0].1 == 0.0 {
                return Err(FormulaError::Num);
            }
            let ln_r = items[0].0.hypot(items[0].1).ln();
            let theta = items[0].1.atan2(items[0].0);
            if name == "IMLN" {
                complex_out(ln_r, theta, &suffix_text)
            } else {
                let base = if name == "IMLOG10" {
                    10.0_f64.ln()
                } else {
                    2.0_f64.ln()
                };
                complex_out(ln_r / base, theta / base, &suffix_text)
            }
        }
        "IMSIN" => complex_out(
            items[0].0.sin() * items[0].1.cosh(),
            items[0].0.cos() * items[0].1.sinh(),
            &suffix_text,
        ),
        "IMCOS" => complex_out(
            items[0].0.cos() * items[0].1.cosh(),
            -items[0].0.sin() * items[0].1.sinh(),
            &suffix_text,
        ),
        "IMSINH" => complex_out(
            items[0].0.sinh() * items[0].1.cos(),
            items[0].0.cosh() * items[0].1.sin(),
            &suffix_text,
        ),
        "IMCOSH" => complex_out(
            items[0].0.cosh() * items[0].1.cos(),
            items[0].0.sinh() * items[0].1.sin(),
            &suffix_text,
        ),
        "IMTAN" if items[0].1.abs() >= 1.0 && (2.0 * items[0].0).is_finite() => {
            // Scale the double-angle identity to avoid cancellation of the
            // small real part and overflow of the hyperbolic terms.
            let (x, y, _) = items[0];
            let q = (-2.0 * y.abs()).exp();
            let den = 1.0 + q * q + 2.0 * q * (2.0 * x).cos();
            complex_out(
                2.0 * q * (2.0 * x).sin() / den,
                ((1.0 - q * q) / den).copysign(y),
                &suffix_text,
            )
        }
        "IMTAN" | "IMCOT" | "IMSEC" | "IMCSC" => {
            let sin_r = items[0].0.sin() * items[0].1.cosh();
            let sin_i = items[0].0.cos() * items[0].1.sinh();
            let cos_r = items[0].0.cos() * items[0].1.cosh();
            let cos_i = -items[0].0.sin() * items[0].1.sinh();
            let (real, imag) = match name {
                "IMTAN" => complex_div(sin_r, sin_i, cos_r, cos_i)?,
                "IMCOT" => complex_div(cos_r, cos_i, sin_r, sin_i)?,
                "IMSEC" => complex_div(1.0, 0.0, cos_r, cos_i)?,
                _ => complex_div(1.0, 0.0, sin_r, sin_i)?,
            };
            complex_out(real, imag, &suffix_text)
        }
        "IMSECH" | "IMCSCH" => {
            let (den_r, den_i) = if name == "IMSECH" {
                (
                    items[0].0.cosh() * items[0].1.cos(),
                    items[0].0.sinh() * items[0].1.sin(),
                )
            } else {
                (
                    items[0].0.sinh() * items[0].1.cos(),
                    items[0].0.cosh() * items[0].1.sin(),
                )
            };
            let (real, imag) = complex_div(1.0, 0.0, den_r, den_i)?;
            complex_out(real, imag, &suffix_text)
        }
        _ => unreachable!("complex_call name is closed"),
    }
}

struct ConvertUnit {
    quantity: &'static str,
    ratio: f64,
    metric: bool,
}

fn convert_units() -> &'static HashMap<&'static str, ConvertUnit> {
    static UNITS: OnceLock<HashMap<&'static str, ConvertUnit>> = OnceLock::new();
    UNITS.get_or_init(|| {
        let mut map = HashMap::new();
        map.insert(
            "g",
            ConvertUnit {
                quantity: "mass",
                ratio: 0.001,
                metric: true,
            },
        );
        map.insert(
            "sg",
            ConvertUnit {
                quantity: "mass",
                ratio: 14.59390294,
                metric: false,
            },
        );
        map.insert(
            "lbm",
            ConvertUnit {
                quantity: "mass",
                ratio: 0.45359237,
                metric: false,
            },
        );
        map.insert(
            "u",
            ConvertUnit {
                quantity: "mass",
                ratio: 1.66053886e-27,
                metric: false,
            },
        );
        map.insert(
            "ozm",
            ConvertUnit {
                quantity: "mass",
                ratio: 0.028349523125,
                metric: false,
            },
        );
        map.insert(
            "grain",
            ConvertUnit {
                quantity: "mass",
                ratio: 6.479891e-05,
                metric: false,
            },
        );
        map.insert(
            "cwt",
            ConvertUnit {
                quantity: "mass",
                ratio: 45.359237,
                metric: false,
            },
        );
        map.insert(
            "shweight",
            ConvertUnit {
                quantity: "mass",
                ratio: 45.359237,
                metric: false,
            },
        );
        map.insert(
            "uk_cwt",
            ConvertUnit {
                quantity: "mass",
                ratio: 50.802345,
                metric: false,
            },
        );
        map.insert(
            "lcwt",
            ConvertUnit {
                quantity: "mass",
                ratio: 50.802345,
                metric: false,
            },
        );
        map.insert(
            "hweight",
            ConvertUnit {
                quantity: "mass",
                ratio: 50.802345,
                metric: false,
            },
        );
        map.insert(
            "stone",
            ConvertUnit {
                quantity: "mass",
                ratio: 6.35029318,
                metric: false,
            },
        );
        map.insert(
            "ton",
            ConvertUnit {
                quantity: "mass",
                ratio: 907.18474,
                metric: false,
            },
        );
        map.insert(
            "uk_ton",
            ConvertUnit {
                quantity: "mass",
                ratio: 1016.0469088,
                metric: false,
            },
        );
        map.insert(
            "LTON",
            ConvertUnit {
                quantity: "mass",
                ratio: 1016.0469088,
                metric: false,
            },
        );
        map.insert(
            "brton",
            ConvertUnit {
                quantity: "mass",
                ratio: 1016.0469088,
                metric: false,
            },
        );
        map.insert(
            "m",
            ConvertUnit {
                quantity: "length",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "mi",
            ConvertUnit {
                quantity: "length",
                ratio: 1609.344,
                metric: false,
            },
        );
        map.insert(
            "Nmi",
            ConvertUnit {
                quantity: "length",
                ratio: 1852.0,
                metric: false,
            },
        );
        map.insert(
            "in",
            ConvertUnit {
                quantity: "length",
                ratio: 0.0254,
                metric: false,
            },
        );
        map.insert(
            "ft",
            ConvertUnit {
                quantity: "length",
                ratio: 0.3048,
                metric: false,
            },
        );
        map.insert(
            "yd",
            ConvertUnit {
                quantity: "length",
                ratio: 0.9144,
                metric: false,
            },
        );
        map.insert(
            "ang",
            ConvertUnit {
                quantity: "length",
                ratio: 1e-10,
                metric: true,
            },
        );
        map.insert(
            "ell",
            ConvertUnit {
                quantity: "length",
                ratio: 1.143,
                metric: false,
            },
        );
        map.insert(
            "ly",
            ConvertUnit {
                quantity: "length",
                ratio: 9460730472580800.0,
                metric: false,
            },
        );
        map.insert(
            "parsec",
            ConvertUnit {
                quantity: "length",
                ratio: 3.085_677_581_467_191_6e16,
                metric: false,
            },
        );
        map.insert(
            "pc",
            ConvertUnit {
                quantity: "length",
                ratio: 3.085_677_581_467_191_6e16,
                metric: false,
            },
        );
        map.insert(
            "Picapt",
            ConvertUnit {
                quantity: "length",
                ratio: 0.004233333333333333,
                metric: false,
            },
        );
        map.insert(
            "Pica",
            ConvertUnit {
                quantity: "length",
                ratio: 0.004233333333333333,
                metric: false,
            },
        );
        map.insert(
            "pica",
            ConvertUnit {
                quantity: "length",
                ratio: 0.0003527777777777778,
                metric: false,
            },
        );
        map.insert(
            "survey_mi",
            ConvertUnit {
                quantity: "length",
                ratio: 1609.3472186944373,
                metric: false,
            },
        );
        map.insert(
            "yr",
            ConvertUnit {
                quantity: "time",
                ratio: 31557600.0,
                metric: false,
            },
        );
        map.insert(
            "day",
            ConvertUnit {
                quantity: "time",
                ratio: 86400.0,
                metric: false,
            },
        );
        map.insert(
            "d",
            ConvertUnit {
                quantity: "time",
                ratio: 86400.0,
                metric: false,
            },
        );
        map.insert(
            "hr",
            ConvertUnit {
                quantity: "time",
                ratio: 3600.0,
                metric: false,
            },
        );
        map.insert(
            "mn",
            ConvertUnit {
                quantity: "time",
                ratio: 60.0,
                metric: false,
            },
        );
        map.insert(
            "min",
            ConvertUnit {
                quantity: "time",
                ratio: 60.0,
                metric: false,
            },
        );
        map.insert(
            "sec",
            ConvertUnit {
                quantity: "time",
                ratio: 1.0,
                metric: false,
            },
        );
        map.insert(
            "s",
            ConvertUnit {
                quantity: "time",
                ratio: 1.0,
                metric: false,
            },
        );
        map.insert(
            "Pa",
            ConvertUnit {
                quantity: "pressure",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "p",
            ConvertUnit {
                quantity: "pressure",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "atm",
            ConvertUnit {
                quantity: "pressure",
                ratio: 101325.0,
                metric: false,
            },
        );
        map.insert(
            "at",
            ConvertUnit {
                quantity: "pressure",
                ratio: 101325.0,
                metric: false,
            },
        );
        map.insert(
            "mmHg",
            ConvertUnit {
                quantity: "pressure",
                ratio: 133.322,
                metric: false,
            },
        );
        map.insert(
            "psi",
            ConvertUnit {
                quantity: "pressure",
                ratio: 6894.757293168361,
                metric: false,
            },
        );
        map.insert(
            "Torr",
            ConvertUnit {
                quantity: "pressure",
                ratio: 133.322,
                metric: false,
            },
        );
        map.insert(
            "N",
            ConvertUnit {
                quantity: "force",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "dyn",
            ConvertUnit {
                quantity: "force",
                ratio: 1e-05,
                metric: false,
            },
        );
        map.insert(
            "dy",
            ConvertUnit {
                quantity: "force",
                ratio: 1e-05,
                metric: false,
            },
        );
        map.insert(
            "lbf",
            ConvertUnit {
                quantity: "force",
                ratio: 4.4482216152605,
                metric: false,
            },
        );
        map.insert(
            "J",
            ConvertUnit {
                quantity: "energy",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "e",
            ConvertUnit {
                quantity: "energy",
                ratio: 1e-07,
                metric: false,
            },
        );
        map.insert(
            "c",
            ConvertUnit {
                quantity: "energy",
                ratio: 4.184,
                metric: false,
            },
        );
        map.insert(
            "cal",
            ConvertUnit {
                quantity: "energy",
                ratio: 4.1868,
                metric: false,
            },
        );
        map.insert(
            "eV",
            ConvertUnit {
                quantity: "energy",
                ratio: 1.602176565e-19,
                metric: false,
            },
        );
        map.insert(
            "ev",
            ConvertUnit {
                quantity: "energy",
                ratio: 1.602176565e-19,
                metric: false,
            },
        );
        map.insert(
            "HPh",
            ConvertUnit {
                quantity: "energy",
                ratio: 2684519.538,
                metric: false,
            },
        );
        map.insert(
            "hh",
            ConvertUnit {
                quantity: "energy",
                ratio: 2684519.538,
                metric: false,
            },
        );
        map.insert(
            "Wh",
            ConvertUnit {
                quantity: "energy",
                ratio: 3600.0,
                metric: false,
            },
        );
        map.insert(
            "wh",
            ConvertUnit {
                quantity: "energy",
                ratio: 3600.0,
                metric: false,
            },
        );
        map.insert(
            "flb",
            ConvertUnit {
                quantity: "energy",
                ratio: 1.3558179483314003,
                metric: false,
            },
        );
        map.insert(
            "BTU",
            ConvertUnit {
                quantity: "energy",
                ratio: 1055.05585262,
                metric: false,
            },
        );
        map.insert(
            "btu",
            ConvertUnit {
                quantity: "energy",
                ratio: 1055.05585262,
                metric: false,
            },
        );
        map.insert(
            "HP",
            ConvertUnit {
                quantity: "power",
                ratio: 745.6998715822702,
                metric: false,
            },
        );
        map.insert(
            "h",
            ConvertUnit {
                quantity: "power",
                ratio: 745.6998715822702,
                metric: false,
            },
        );
        map.insert(
            "PS",
            ConvertUnit {
                quantity: "power",
                ratio: 735.49875,
                metric: false,
            },
        );
        map.insert(
            "W",
            ConvertUnit {
                quantity: "power",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "w",
            ConvertUnit {
                quantity: "power",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "T",
            ConvertUnit {
                quantity: "magnetism",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "ga",
            ConvertUnit {
                quantity: "magnetism",
                ratio: 0.0001,
                metric: false,
            },
        );
        map.insert(
            "tbs",
            ConvertUnit {
                quantity: "volume",
                ratio: 1.478676478125e-05,
                metric: false,
            },
        );
        map.insert(
            "tsp",
            ConvertUnit {
                quantity: "volume",
                ratio: 1.478_676_478_125e-5 / 3.0,
                metric: false,
            },
        );
        map.insert(
            "tspm",
            ConvertUnit {
                quantity: "volume",
                ratio: 5e-06,
                metric: false,
            },
        );
        map.insert(
            "oz",
            ConvertUnit {
                quantity: "volume",
                ratio: 2.95735295625e-05,
                metric: false,
            },
        );
        map.insert(
            "cup",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.0002365882365,
                metric: false,
            },
        );
        map.insert(
            "pt",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.000473176473,
                metric: false,
            },
        );
        map.insert(
            "us_pt",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.000473176473,
                metric: false,
            },
        );
        map.insert(
            "uk_pt",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.00056826125,
                metric: false,
            },
        );
        map.insert(
            "qt",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.000946352946,
                metric: false,
            },
        );
        map.insert(
            "uk_qt",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.0011365225,
                metric: false,
            },
        );
        map.insert(
            "gal",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.003785411784,
                metric: false,
            },
        );
        map.insert(
            "uk_gal",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.00454609,
                metric: false,
            },
        );
        map.insert(
            "l",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.001,
                metric: true,
            },
        );
        map.insert(
            "L",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.001,
                metric: true,
            },
        );
        map.insert(
            "lt",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.001,
                metric: true,
            },
        );
        map.insert(
            "ang3",
            ConvertUnit {
                quantity: "volume",
                ratio: 1e-30,
                metric: false,
            },
        );
        map.insert(
            "ang^3",
            ConvertUnit {
                quantity: "volume",
                ratio: 1e-30,
                metric: false,
            },
        );
        map.insert(
            "barrel",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.158987294928,
                metric: false,
            },
        );
        map.insert(
            "bushel",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.03523907016688,
                metric: false,
            },
        );
        map.insert(
            "ft3",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.028316846592,
                metric: false,
            },
        );
        map.insert(
            "ft^3",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.028316846592,
                metric: false,
            },
        );
        map.insert(
            "in3",
            ConvertUnit {
                quantity: "volume",
                ratio: 1.6387064e-05,
                metric: false,
            },
        );
        map.insert(
            "in^3",
            ConvertUnit {
                quantity: "volume",
                ratio: 1.6387064e-05,
                metric: false,
            },
        );
        map.insert(
            "ly3",
            ConvertUnit {
                quantity: "volume",
                ratio: 8.46786664623715e+47,
                metric: false,
            },
        );
        map.insert(
            "ly^3",
            ConvertUnit {
                quantity: "volume",
                ratio: 8.46786664623715e+47,
                metric: false,
            },
        );
        map.insert(
            "m3",
            ConvertUnit {
                quantity: "volume",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "m^3",
            ConvertUnit {
                quantity: "volume",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "mi3",
            ConvertUnit {
                quantity: "volume",
                ratio: 4168181825.4405794,
                metric: false,
            },
        );
        map.insert(
            "mi^3",
            ConvertUnit {
                quantity: "volume",
                ratio: 4168181825.4405794,
                metric: false,
            },
        );
        map.insert(
            "yd3",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.764554857984,
                metric: false,
            },
        );
        map.insert(
            "yd^3",
            ConvertUnit {
                quantity: "volume",
                ratio: 0.764554857984,
                metric: false,
            },
        );
        map.insert(
            "Nmi3",
            ConvertUnit {
                quantity: "volume",
                ratio: 6352182208.0,
                metric: false,
            },
        );
        map.insert(
            "Nmi^3",
            ConvertUnit {
                quantity: "volume",
                ratio: 6352182208.0,
                metric: false,
            },
        );
        map.insert(
            "Picapt3",
            ConvertUnit {
                quantity: "volume",
                ratio: 7.58660370370369e-08,
                metric: false,
            },
        );
        map.insert(
            "Picapt^3",
            ConvertUnit {
                quantity: "volume",
                ratio: 7.58660370370369e-08,
                metric: false,
            },
        );
        map.insert(
            "Pica3",
            ConvertUnit {
                quantity: "volume",
                ratio: 7.58660370370369e-08,
                metric: false,
            },
        );
        map.insert(
            "Pica^3",
            ConvertUnit {
                quantity: "volume",
                ratio: 7.58660370370369e-08,
                metric: false,
            },
        );
        map.insert(
            "GRT",
            ConvertUnit {
                quantity: "volume",
                ratio: 2.8316846592,
                metric: false,
            },
        );
        map.insert(
            "regton",
            ConvertUnit {
                quantity: "volume",
                ratio: 2.8316846592,
                metric: false,
            },
        );
        map.insert(
            "MTON",
            ConvertUnit {
                quantity: "volume",
                ratio: 1.13267386368,
                metric: false,
            },
        );
        map.insert(
            "uk_acre",
            ConvertUnit {
                quantity: "area",
                ratio: 4046.8564224,
                metric: false,
            },
        );
        map.insert(
            "us_acre",
            ConvertUnit {
                quantity: "area",
                ratio: 4046.872609874252,
                metric: false,
            },
        );
        map.insert(
            "ang2",
            ConvertUnit {
                quantity: "area",
                ratio: 1e-20,
                metric: false,
            },
        );
        map.insert(
            "ang^2",
            ConvertUnit {
                quantity: "area",
                ratio: 1e-20,
                metric: false,
            },
        );
        map.insert(
            "ar",
            ConvertUnit {
                quantity: "area",
                ratio: 100.0,
                metric: false,
            },
        );
        map.insert(
            "ft2",
            ConvertUnit {
                quantity: "area",
                ratio: 0.09290304,
                metric: false,
            },
        );
        map.insert(
            "ft^2",
            ConvertUnit {
                quantity: "area",
                ratio: 0.09290304,
                metric: false,
            },
        );
        map.insert(
            "ha",
            ConvertUnit {
                quantity: "area",
                ratio: 10000.0,
                metric: false,
            },
        );
        map.insert(
            "in2",
            ConvertUnit {
                quantity: "area",
                ratio: 0.00064516,
                metric: false,
            },
        );
        map.insert(
            "in^2",
            ConvertUnit {
                quantity: "area",
                ratio: 0.00064516,
                metric: false,
            },
        );
        map.insert(
            "ly2",
            ConvertUnit {
                quantity: "area",
                ratio: 8.95054210748189e+31,
                metric: false,
            },
        );
        map.insert(
            "ly^2",
            ConvertUnit {
                quantity: "area",
                ratio: 8.95054210748189e+31,
                metric: false,
            },
        );
        map.insert(
            "m2",
            ConvertUnit {
                quantity: "area",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "m^2",
            ConvertUnit {
                quantity: "area",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "Morgen",
            ConvertUnit {
                quantity: "area",
                ratio: 2500.0,
                metric: false,
            },
        );
        map.insert(
            "mi2",
            ConvertUnit {
                quantity: "area",
                ratio: 2589988.110336,
                metric: false,
            },
        );
        map.insert(
            "mi^2",
            ConvertUnit {
                quantity: "area",
                ratio: 2589988.110336,
                metric: false,
            },
        );
        map.insert(
            "Nmi2",
            ConvertUnit {
                quantity: "area",
                ratio: 3429904.0,
                metric: false,
            },
        );
        map.insert(
            "Nmi^2",
            ConvertUnit {
                quantity: "area",
                ratio: 3429904.0,
                metric: false,
            },
        );
        map.insert(
            "Picapt2",
            ConvertUnit {
                quantity: "area",
                ratio: 1.7921111111111e-05,
                metric: false,
            },
        );
        map.insert(
            "Pica2",
            ConvertUnit {
                quantity: "area",
                ratio: 1.7921111111111e-05,
                metric: false,
            },
        );
        map.insert(
            "Pica^2",
            ConvertUnit {
                quantity: "area",
                ratio: 1.7921111111111e-05,
                metric: false,
            },
        );
        map.insert(
            "Picapt^2",
            ConvertUnit {
                quantity: "area",
                ratio: 1.7921111111111e-05,
                metric: false,
            },
        );
        map.insert(
            "yd2",
            ConvertUnit {
                quantity: "area",
                ratio: 0.83612736,
                metric: false,
            },
        );
        map.insert(
            "yd^2",
            ConvertUnit {
                quantity: "area",
                ratio: 0.83612736,
                metric: false,
            },
        );
        map.insert(
            "bit",
            ConvertUnit {
                quantity: "information",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "byte",
            ConvertUnit {
                quantity: "information",
                ratio: 8.0,
                metric: true,
            },
        );
        map.insert(
            "admkn",
            ConvertUnit {
                quantity: "speed",
                ratio: 0.514773333,
                metric: false,
            },
        );
        map.insert(
            "kn",
            ConvertUnit {
                quantity: "speed",
                ratio: 0.514444444444444,
                metric: false,
            },
        );
        map.insert(
            "m/h",
            ConvertUnit {
                quantity: "speed",
                ratio: 0.0002777777777777778,
                metric: false,
            },
        );
        map.insert(
            "m/hr",
            ConvertUnit {
                quantity: "speed",
                ratio: 0.0002777777777777778,
                metric: false,
            },
        );
        map.insert(
            "m/s",
            ConvertUnit {
                quantity: "speed",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "m/sec",
            ConvertUnit {
                quantity: "speed",
                ratio: 1.0,
                metric: true,
            },
        );
        map.insert(
            "mph",
            ConvertUnit {
                quantity: "speed",
                ratio: 0.44704,
                metric: false,
            },
        );
        map.insert(
            "C",
            ConvertUnit {
                quantity: "temperature",
                ratio: 0.0,
                metric: false,
            },
        );
        map.insert(
            "cel",
            ConvertUnit {
                quantity: "temperature",
                ratio: 0.0,
                metric: false,
            },
        );
        map.insert(
            "F",
            ConvertUnit {
                quantity: "temperature",
                ratio: 0.0,
                metric: false,
            },
        );
        map.insert(
            "fah",
            ConvertUnit {
                quantity: "temperature",
                ratio: 0.0,
                metric: false,
            },
        );
        map.insert(
            "K",
            ConvertUnit {
                quantity: "temperature",
                ratio: 0.0,
                metric: false,
            },
        );
        map.insert(
            "kel",
            ConvertUnit {
                quantity: "temperature",
                ratio: 0.0,
                metric: false,
            },
        );
        map.insert(
            "Rank",
            ConvertUnit {
                quantity: "temperature",
                ratio: 0.0,
                metric: false,
            },
        );
        map.insert(
            "Reau",
            ConvertUnit {
                quantity: "temperature",
                ratio: 0.0,
                metric: false,
            },
        );
        map
    })
}

fn convert_prefix_multiplier(unit: &str) -> Option<(&str, f64, bool)> {
    // Returns (base_unit, multiplier, binary_prefix)
    const BINARY: &[(&str, f64)] = &[
        ("Yi", 1.2089258196146292e24), // 2^80
        ("Zi", 1.1805916207174113e21), // 2^70
        ("Ei", 1.152921504606847e18),  // 2^60
        ("Pi", 1.125899906842624e15),  // 2^50
        ("Ti", 1_099_511_627_776.0),   // 2^40
        ("Gi", 1_073_741_824.0),       // 2^30
        ("Mi", 1_048_576.0),           // 2^20
        ("ki", 1_024.0),               // 2^10
    ];
    for (prefix, mult) in BINARY {
        if let Some(base) = unit.strip_prefix(prefix) {
            return Some((base, *mult, true));
        }
    }
    const DECIMAL: &[(&str, f64)] = &[
        ("da", 1e1),
        ("Y", 1e24),
        ("Z", 1e21),
        ("E", 1e18),
        ("P", 1e15),
        ("T", 1e12),
        ("G", 1e9),
        ("M", 1e6),
        ("k", 1e3),
        ("h", 1e2),
        ("e", 1e1),
        ("d", 1e-1),
        ("c", 1e-2),
        ("m", 1e-3),
        ("u", 1e-6),
        ("n", 1e-9),
        ("p", 1e-12),
        ("f", 1e-15),
        ("a", 1e-18),
        ("z", 1e-21),
        ("y", 1e-24),
    ];
    for (prefix, mult) in DECIMAL {
        if let Some(base) = unit.strip_prefix(prefix)
            && !base.is_empty()
        {
            return Some((base, *mult, false));
        }
    }
    None
}

fn convert_lookup(unit: &str) -> Result<(&'static str, f64, f64), FormulaError> {
    let units = convert_units();
    if let Some(entry) = units.get(unit) {
        return Ok((entry.quantity, entry.ratio, 1.0));
    }
    let Some((base, mult, binary)) = convert_prefix_multiplier(unit) else {
        return Err(FormulaError::NA);
    };
    let Some(entry) = units.get(base) else {
        return Err(FormulaError::NA);
    };
    if binary {
        if entry.quantity != "information" {
            return Err(FormulaError::NA);
        }
    } else if !entry.metric {
        return Err(FormulaError::NA);
    }
    Ok((entry.quantity, entry.ratio, mult))
}

fn to_kelvin(value: f64, unit: &str) -> Result<f64, FormulaError> {
    Ok(match unit {
        "C" | "cel" => value + 273.15,
        "F" | "fah" => (value + 459.67) * (5.0 / 9.0),
        "K" | "kel" => value,
        "Rank" => value * (5.0 / 9.0),
        "Reau" => value * 1.25 + 273.15,
        _ => return Err(FormulaError::NA),
    })
}

fn from_kelvin(value: f64, unit: &str) -> Result<f64, FormulaError> {
    Ok(match unit {
        "C" | "cel" => value - 273.15,
        "F" | "fah" => value * (9.0 / 5.0) - 459.67,
        "K" | "kel" => value,
        "Rank" => value * (9.0 / 5.0),
        "Reau" => (value - 273.15) / 1.25,
        _ => return Err(FormulaError::NA),
    })
}

fn convert_unit_text(value: &Value) -> Result<String, FormulaError> {
    match value {
        Value::Error(error) => Err(error.clone()),
        Value::Blank => Ok(String::new()),
        Value::Text(text) => Ok(text.clone()),
        _ => Err(FormulaError::Value),
    }
}

/// CONVERT: Microsoft measurement-system conversion with prefixes.
#[inline(never)]
pub(super) fn convert_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let _ = name;
    arity("CONVERT", args, 3, 3)?;
    let number = to_number(&scalar_value(&args[0], env)?)?;
    let from_unit = convert_unit_text(&scalar_value(&args[1], env)?)?;
    let to_unit = convert_unit_text(&scalar_value(&args[2], env)?)?;
    let units = convert_units();
    if let Some(from_entry) = units.get(from_unit.as_str())
        && from_entry.quantity == "temperature"
    {
        let to_entry = units.get(to_unit.as_str()).ok_or(FormulaError::NA)?;
        if to_entry.quantity != "temperature" {
            return Err(FormulaError::NA);
        }
        let kelvin = to_kelvin(number, &from_unit)?;
        return finite_number(from_kelvin(kelvin, &to_unit)?);
    }
    let (from_q, from_r, from_m) = convert_lookup(&from_unit)?;
    let (to_q, to_r, to_m) = convert_lookup(&to_unit)?;
    if from_q != to_q {
        return Err(FormulaError::NA);
    }
    if from_q == "temperature" {
        return Err(FormulaError::NA);
    }
    finite_number(number * from_r * from_m / (to_r * to_m))
}

/// HOUR, MINUTE, SECOND and TIME.
///
/// Fractional serials keep the time-of-day fraction. TIME wraps by the day
/// length after truncating each unit toward zero.
pub(super) fn clock_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    match name {
        "HOUR" | "MINUTE" | "SECOND" => {
            arity(name, args, 1, 1)?;
            let serial = to_number(&eval_scalar(&args[0], env)?)?;
            let (hour, minute, second) = excel_time_hms(serial)?;
            let value = match name {
                "HOUR" => hour,
                "MINUTE" => minute,
                _ => second,
            };
            Ok(Value::Number(value as f64))
        }
        "TIME" => {
            arity(name, args, 3, 3)?;
            let mut units = [0_i64; 3];
            for (index, argument) in args.iter().enumerate() {
                let number = to_number(&eval_scalar(argument, env)?)?;
                if !number.is_finite() || !(0.0..=32_767.0).contains(&number) {
                    return Err(FormulaError::Num);
                }
                units[index] = number.trunc() as i64;
            }
            let total_seconds = units[0] * 3_600 + units[1] * 60 + units[2];
            Ok(Value::Number(
                total_seconds.rem_euclid(86_400) as f64 / 86_400.0,
            ))
        }
        _ => unreachable!("clock_call name is HOUR, MINUTE, SECOND or TIME"),
    }
}

/// TRUNC plus EVEN / ODD / ISEVEN / ISODD.
pub(super) fn trunc_parity_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    match name {
        "TRUNC" => {
            arity(name, args, 1, 2)?;
            let number = to_number(&eval_scalar(&args[0], env)?)?;
            let digits = match args.get(1) {
                None | Some(Expr::Missing) => 0,
                Some(expression) => decimal_digits(&eval_scalar(expression, env)?)?,
            };
            Ok(Value::Number(round_to_precision(
                number,
                digits,
                "toward-zero",
            )?))
        }
        "EVEN" | "ODD" | "ISEVEN" | "ISODD" => {
            arity(name, args, 1, 1)?;
            let evaluated = eval(&args[0], env)?;
            let value = match evaluated {
                CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
                CalcValue::Scalar(value) | CalcValue::Referenced(value) => value,
            };
            if matches!(name, "EVEN" | "ODD") {
                let number = to_number(&value)?;
                return Ok(Value::Number(round_to_parity(number, name == "ODD")?));
            }
            let number = match value {
                Value::Number(number) => number,
                Value::Error(error) => return Err(error),
                _ => return Err(FormulaError::Value),
            };
            Ok(Value::Bool(test_integer_parity(number, name == "ISODD")?))
        }
        _ => unreachable!("trunc_parity_call name is TRUNC or a parity function"),
    }
}

/// TYPE, ERROR.TYPE, N, T and the IS* information predicates.
///
/// TYPE / ERROR.TYPE / IS* inspect Excel error values instead of propagating
/// them. N and T still propagate. Ranges stay outside this slice except TYPE
/// of an array constant, which Microsoft documents as 64.
pub(super) fn type_info_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 1, 1)?;
    let evaluated = match eval(&args[0], env) {
        Ok(value) => value,
        Err(error) if error.excel_code().is_some() => {
            // TYPE, ERROR.TYPE and IS* inspect error values. N and T
            // propagate them. is_excel_value_error omits #NULL!,
            // #CALC! and #SPILL!, so this path uses excel_code.
            return match name {
                "TYPE" => Ok(Value::Number(16.0)),
                "ERROR.TYPE" => Ok(error_type_code(&error)?),
                "ISNONTEXT" => Ok(Value::Bool(true)),
                "N" | "T" => Err(error),
                "ISERR" | "ISERROR" | "ISNA" => {
                    Ok(Value::Bool(error_predicate_matches(name, &error)))
                }
                _ => Ok(Value::Bool(false)),
            };
        }
        Err(error) => return Err(error),
    };
    if name == "TYPE" && matches!(evaluated, CalcValue::Array(_)) {
        return Ok(Value::Number(64.0));
    }
    let value = match evaluated {
        CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => value,
    };
    match name {
        "TYPE" => Ok(Value::Number(type_code(&value))),
        "ERROR.TYPE" => match value {
            Value::Error(error) => Ok(error_type_code(&error)?),
            _ => Err(FormulaError::NA),
        },
        "N" => match value {
            Value::Error(error) => Err(error),
            other => Ok(Value::Number(n_value(&other))),
        },
        "T" => match value {
            Value::Error(error) => Err(error),
            Value::Text(text) => Ok(Value::Text(text)),
            _ => Ok(Value::Text(String::new())),
        },
        "ISERR" | "ISERROR" | "ISNA" => Ok(Value::Bool(match value {
            Value::Error(error) => error_predicate_matches(name, &error),
            _ => false,
        })),
        "ISBLANK" => Ok(Value::Bool(matches!(value, Value::Blank))),
        "ISNUMBER" => Ok(Value::Bool(matches!(value, Value::Number(_)))),
        "ISTEXT" => Ok(Value::Bool(matches!(value, Value::Text(_)))),
        "ISNONTEXT" => Ok(Value::Bool(!matches!(value, Value::Text(_)))),
        "ISLOGICAL" => Ok(Value::Bool(matches!(value, Value::Bool(_)))),
        _ => unreachable!("type_info_call name is a type or information function"),
    }
}

/// How many decimal digits DOLLARDE/DOLLARFR use for the fraction denominator.
fn fraction_denominator_digits(fraction: f64) -> u32 {
    let mut digits = 0u32;
    let mut magnitude = fraction;
    while magnitude >= 1.0 {
        magnitude /= 10.0;
        digits += 1;
    }
    digits
}

/// FVSCHEDULE rates: numbers or blanks (as zero); anything else is `#VALUE!`.
fn interest_schedule(expression: &Expr, env: &Environment<'_>) -> Result<Vec<f64>, FormulaError> {
    let mut rates = Vec::new();
    for value in flatten(eval(expression, env)?) {
        match value {
            Value::Error(error) => return Err(error),
            Value::Blank => rates.push(0.0),
            Value::Text(text) if text.is_empty() => rates.push(0.0),
            Value::Number(number) if number.is_finite() => rates.push(number),
            Value::Number(_) => return Err(FormulaError::Num),
            _ => return Err(FormulaError::Value),
        }
    }
    Ok(rates)
}

/// EFFECT, NOMINAL, RRI, PDURATION, FVSCHEDULE, DOLLARDE, DOLLARFR and ISPMT.
#[inline(never)]
pub(super) fn simple_financial_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    match name {
        "FVSCHEDULE" => {
            arity(name, args, 2, 2)?;
            let principal = number_argument(&args[0], env)?;
            let rates = interest_schedule(&args[1], env)?;
            let mut result = principal;
            for rate in rates {
                result *= 1.0 + rate;
                if !result.is_finite() {
                    return Err(FormulaError::Num);
                }
            }
            finite_number(result)
        }
        "EFFECT" | "NOMINAL" => {
            arity(name, args, 2, 2)?;
            let numbers = number_arguments(args, env)?;
            let rate = numbers[0];
            let npery = numbers[1].trunc();
            if rate <= 0.0 || npery < 1.0 {
                return Err(FormulaError::Num);
            }
            let result = if name == "EFFECT" {
                (1.0 + rate / npery).powf(npery) - 1.0
            } else {
                npery * ((1.0 + rate).powf(1.0 / npery) - 1.0)
            };
            finite_number(result)
        }
        "RRI" => {
            arity(name, args, 3, 3)?;
            let numbers = number_arguments(args, env)?;
            let (nper, present, future) = (numbers[0], numbers[1], numbers[2]);
            if nper <= 0.0 || present == 0.0 {
                return Err(FormulaError::Num);
            }
            let ratio = future / present;
            if ratio < 0.0 {
                return Err(FormulaError::Num);
            }
            finite_number(ratio.powf(1.0 / nper) - 1.0)
        }
        "PDURATION" => {
            arity(name, args, 3, 3)?;
            let numbers = number_arguments(args, env)?;
            let (rate, present, future) = (numbers[0], numbers[1], numbers[2]);
            if rate <= 0.0 || present <= 0.0 || future <= 0.0 {
                return Err(FormulaError::Num);
            }
            // log1p keeps tiny positive rates finite; (1+rate).ln() collapses to 0.
            let result = (future / present).ln() / rate.ln_1p();
            finite_number(result)
        }
        "DOLLARDE" | "DOLLARFR" => {
            arity(name, args, 2, 2)?;
            let numbers = number_arguments(args, env)?;
            let amount = numbers[0];
            let truncated = numbers[1].trunc();
            if truncated < 0.0 {
                return Err(FormulaError::Num);
            }
            if truncated < 1.0 {
                return Err(FormulaError::Div0);
            }
            let power = 10f64.powi(fraction_denominator_digits(truncated) as i32);
            let sign = if amount < 0.0 { -1.0 } else { 1.0 };
            let absolute = amount.abs();
            let integer_part = absolute.floor();
            let remainder = absolute - integer_part;
            let result = if name == "DOLLARDE" {
                let numerator = (remainder * power).round();
                integer_part + numerator / truncated
            } else {
                integer_part + remainder * truncated / power
            };
            finite_number(sign * result)
        }
        "ISPMT" => {
            arity(name, args, 4, 4)?;
            let numbers = number_arguments(args, env)?;
            let (rate, period, nper, present) = (numbers[0], numbers[1], numbers[2], numbers[3]);
            if nper == 0.0 {
                return Err(FormulaError::Div0);
            }
            finite_number(present * rate * (period / nper - 1.0))
        }
        _ => unreachable!("simple_financial_call name is a closed-form financial leftover"),
    }
}

#[derive(Clone, Copy, Debug)]
struct CouponSchedule {
    previous: i64,
    previous_strict: i64,
    next: i64,
    coupons_remaining: i64,
}

pub(super) fn day_count_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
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
    let year_fraction = if basis == 1 {
        actual_actual_fraction(start, end)
    } else {
        let (days, days_in_year) = security_day_count(start, end, basis)?;
        days / days_in_year
    };
    Ok(Value::Number(year_fraction))
}

pub(super) fn coupon_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 3, 4)?;
    // Shared left-to-right precedence: formula errors before domain checks.
    let values = scalar_arguments_with_omitted(args, env, |index| index == 3)?;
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
    let days_bs = coupon_days_bs(schedule.previous, settlement, basis as i32);
    let result = match name {
        "COUPDAYBS" => days_bs,
        "COUPDAYS" => coupon_period_days(schedule.previous, schedule.next, frequency, basis as i32),
        "COUPDAYSNC" => {
            if basis == 0 {
                (360 / frequency) as f64 - days_bs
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

/// DaysInYear for Actual/Actual security formulas (ExcelFinancialFunctions).
fn security_days_in_year(start: i64, end: i64) -> Result<f64, FormulaError> {
    let (sy, sm, sd) = excel_serial_ymd(start as f64)?;
    let (ey, em, ed) = excel_serial_ymd(end as f64)?;
    let within_one_year = sy == ey || (ey == sy + 1 && (sm > em || (sm == em && sd >= ed)));
    if within_one_year {
        let leap = if sy == ey {
            sy == 1900 || is_gregorian_leap_year(sy)
        } else if em == 2 && ed == 29 {
            true
        } else if ey != sy + 1 {
            false
        } else if sy == 1900 || is_gregorian_leap_year(sy) {
            sm <= 2
        } else if ey == 1900 || is_gregorian_leap_year(ey) {
            em > 2
        } else {
            false
        };
        return Ok(if leap { 366.0 } else { 365.0 });
    }
    let tot_years = (ey - sy) + 1;
    if tot_years <= 0 {
        return Ok(365.0);
    }
    let tot_days = excel_ymd_to_serial(ey + 1, 1, 1)? - excel_ymd_to_serial(sy, 1, 1)?;
    Ok(tot_days as f64 / tot_years as f64)
}

pub(super) fn security_day_count(
    start: i64,
    end: i64,
    basis: i32,
) -> Result<(f64, f64), FormulaError> {
    match basis {
        0 | 4 => Ok((days_360_between(start, end, basis == 4) as f64, 360.0)),
        1 => Ok(((end - start) as f64, security_days_in_year(start, end)?)),
        2 => Ok(((end - start) as f64, 360.0)),
        3 => Ok(((end - start) as f64, 365.0)),
        _ => Err(FormulaError::Num),
    }
}

fn maturity_day_count(
    settlement: i64,
    maturity: i64,
    issue: i64,
    basis: i32,
) -> Result<(f64, f64, f64, f64), FormulaError> {
    let (dim, _) = security_day_count(issue, maturity, basis)?;
    let (a, _) = security_day_count(issue, settlement, basis)?;
    let b = match basis {
        1 => security_days_in_year(issue, settlement)?,
        0 | 2 | 4 => 360.0,
        3 => 365.0,
        _ => return Err(FormulaError::Num),
    };
    Ok((b, dim, a, dim - a))
}

fn add_years_serial(serial: i64, years: i32) -> Result<i64, FormulaError> {
    let (year, month, day) = excel_serial_ymd(serial as f64)?;
    let target_year = year + years;
    if !(1..=9999).contains(&target_year) {
        return Err(FormulaError::Num);
    }
    let day = day.min(days_in_month(target_year, month));
    excel_ymd_to_serial(target_year, month, day)
}

fn discount_maturity_parts(
    args: &[Expr],
    env: &Environment<'_>,
    date_count: usize,
    number_count: usize,
    optional_basis: bool,
) -> Result<(Vec<i64>, Vec<f64>, i32), FormulaError> {
    let required = date_count + number_count;
    let mut values = Vec::with_capacity(args.len() + 1);
    for (index, expression) in args.iter().enumerate() {
        if optional_basis && index == required && matches!(expression, Expr::Missing) {
            values.push(Value::Number(0.0));
            continue;
        }
        if matches!(expression, Expr::Missing) {
            return Err(FormulaError::Value);
        }
        match argument(expression, env)? {
            CalcValue::Scalar(value) | CalcValue::Referenced(value) => values.push(value),
            CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
        }
    }
    if optional_basis && args.len() == required {
        values.push(Value::Number(0.0));
    }
    for value in &values {
        propagate_value_error(value)?;
    }
    let mut dates = Vec::with_capacity(date_count);
    for value in &values[..date_count] {
        dates.push(day_count_serial(value, FormulaError::Value)?);
    }
    let mut numbers = Vec::with_capacity(number_count);
    for value in &values[date_count..date_count + number_count] {
        let number = to_number(value)?;
        if !number.is_finite() {
            return Err(FormulaError::Num);
        }
        numbers.push(number);
    }
    if !optional_basis {
        return Ok((dates, numbers, 0));
    }
    Ok((
        dates,
        numbers,
        parse_basis(&values[date_count + number_count])?,
    ))
}

fn parse_basis(value: &Value) -> Result<i32, FormulaError> {
    let basis_number = to_number(value)?;
    if !basis_number.is_finite() {
        return Err(FormulaError::Num);
    }
    let basis = basis_number.trunc() as i32;
    if !(0..=4).contains(&basis) {
        return Err(FormulaError::Num);
    }
    Ok(basis)
}

/// TBILL*, DISC, INTRATE, RECEIVED, PRICEDISC, YIELDDISC, PRICEMAT and YIELDMAT.
#[inline(never)]
pub(super) fn discount_maturity_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    match name {
        "TBILLPRICE" | "TBILLYIELD" | "TBILLEQ" => {
            arity(name, args, 3, 3)?;
            let (dates, numbers, _) = discount_maturity_parts(args, env, 2, 1, false)?;
            let settlement = dates[0];
            let maturity = dates[1];
            let rate = numbers[0];
            if settlement >= maturity {
                return Err(FormulaError::Num);
            }
            let limit = add_years_serial(settlement, 1)?;
            if maturity > limit {
                return Err(FormulaError::Num);
            }
            if rate <= 0.0 {
                return Err(FormulaError::Num);
            }
            let dsm = (maturity - settlement) as f64;
            let result = match name {
                "TBILLPRICE" => {
                    let price = 100.0 * (1.0 - rate * dsm / 360.0);
                    if price <= 0.0 {
                        return Err(FormulaError::Num);
                    }
                    price
                }
                "TBILLYIELD" => (100.0 - rate) / rate * 360.0 / dsm,
                _ => {
                    if dsm > 182.0 {
                        let price = (100.0 - rate * 100.0 * dsm / 360.0) / 100.0;
                        let days = if dsm == 366.0 { 366.0 } else { 365.0 };
                        let term =
                            (dsm / days).powi(2) - (2.0 * dsm / days - 1.0) * (1.0 - 1.0 / price);
                        if term < 0.0 {
                            return Err(FormulaError::Num);
                        }
                        let denom = 2.0 * dsm / days - 1.0;
                        if denom == 0.0 {
                            return Err(FormulaError::Num);
                        }
                        2.0 * (term.sqrt() - dsm / days) / denom
                    } else {
                        let denom = 360.0 - rate * dsm;
                        if denom == 0.0 {
                            return Err(FormulaError::Num);
                        }
                        365.0 * rate / denom
                    }
                }
            };
            finite_number(result)
        }
        "PRICEMAT" | "YIELDMAT" => {
            arity(name, args, 5, 6)?;
            let (dates, numbers, basis) = discount_maturity_parts(args, env, 3, 2, true)?;
            let settlement = dates[0];
            let maturity = dates[1];
            let issue = dates[2];
            let rate = numbers[0];
            let second = numbers[1];
            if settlement >= maturity {
                return Err(FormulaError::Num);
            }
            if name == "PRICEMAT" {
                if rate < 0.0 || second < 0.0 {
                    return Err(FormulaError::Num);
                }
            } else if rate < 0.0 || second <= 0.0 {
                return Err(FormulaError::Num);
            }
            let (b, dim, a, dsm) = maturity_day_count(settlement, maturity, issue, basis)?;
            if dsm == 0.0 || b == 0.0 {
                return Err(FormulaError::Num);
            }
            let result = if name == "PRICEMAT" {
                (100.0 + (dim / b * rate * 100.0)) / (1.0 + (dsm / b * second))
                    - (a / b * rate * 100.0)
            } else {
                let term1 = dim / b * rate + 1.0 - second / 100.0 - a / b * rate;
                let term2 = second / 100.0 + a / b * rate;
                if term2 == 0.0 {
                    return Err(FormulaError::Num);
                }
                term1 / term2 * (b / dsm)
            };
            finite_number(result)
        }
        "DISC" | "INTRATE" | "RECEIVED" | "PRICEDISC" | "YIELDDISC" => {
            arity(name, args, 4, 5)?;
            let (dates, numbers, basis) = discount_maturity_parts(args, env, 2, 2, true)?;
            let settlement = dates[0];
            let maturity = dates[1];
            let first = numbers[0];
            let second = numbers[1];
            if settlement >= maturity {
                return Err(FormulaError::Num);
            }
            if first <= 0.0 || second <= 0.0 {
                return Err(FormulaError::Num);
            }
            let (dim, b) = security_day_count(settlement, maturity, basis)?;
            if dim == 0.0 || b == 0.0 {
                return Err(FormulaError::Num);
            }
            let result = match name {
                "DISC" => (1.0 - first / second) * b / dim,
                "INTRATE" => (second - first) / first * b / dim,
                "RECEIVED" => {
                    let discount_factor = second * dim / b;
                    if discount_factor >= 1.0 {
                        return Err(FormulaError::Num);
                    }
                    first / (1.0 - discount_factor)
                }
                "PRICEDISC" => second - first * second * dim / b,
                _ => (second - first) / first * b / dim,
            };
            finite_number(result)
        }
        _ => unreachable!("discount_maturity_call name is a closed discount/maturity security"),
    }
}

const YIELD_NEWTON_MAX_ITERATIONS: usize = 100;
const YIELD_NEWTON_TOLERANCE: f64 = 1e-10;

pub(super) fn coupon_period_days(
    previous: i64,
    next_coupon: i64,
    frequency: i64,
    basis: i32,
) -> f64 {
    if basis == 1 {
        (next_coupon - previous) as f64
    } else if basis == 3 {
        365.0 / frequency as f64
    } else {
        (360 / frequency) as f64
    }
}

pub(super) fn coupon_days_bs(previous: i64, settlement: i64, basis: i32) -> f64 {
    if basis == 0 || basis == 4 {
        days_360_between(previous, settlement, basis == 4) as f64
    } else {
        (settlement - previous) as f64
    }
}

fn coupon_bond_factors(
    settlement: i64,
    maturity: i64,
    frequency: i64,
    basis: i32,
) -> Result<(i64, f64, f64, f64), FormulaError> {
    let schedule = coupon_schedule(settlement, maturity, frequency)?;
    let n = schedule.coupons_remaining;
    if n < 1 {
        return Err(FormulaError::Num);
    }
    let e = coupon_period_days(schedule.previous, schedule.next, frequency, basis);
    if e == 0.0 {
        return Err(FormulaError::Num);
    }
    let a = coupon_days_bs(schedule.previous, settlement, basis);
    Ok((n, a, e, e - a))
}

#[allow(clippy::too_many_arguments)]
fn coupon_price_value(
    n: i64,
    a: f64,
    e: f64,
    dsc: f64,
    rate: f64,
    yld: f64,
    redemption: f64,
    frequency: i64,
) -> Result<f64, FormulaError> {
    let coupon = 100.0 * rate / frequency as f64;
    let accrued = coupon * a / e;
    if n == 1 {
        let denom = 1.0 + (dsc / e) * (yld / frequency as f64);
        if denom == 0.0 {
            return Err(FormulaError::Num);
        }
        let result = (redemption + coupon) / denom - accrued;
        if !result.is_finite() {
            return Err(FormulaError::Num);
        }
        return Ok(result);
    }
    let y = yld / frequency as f64;
    let mut price = redemption / (1.0 + y).powf((n - 1) as f64 + dsc / e);
    for k in 1..=n {
        price += coupon / (1.0 + y).powf((k - 1) as f64 + dsc / e);
    }
    let result = price - accrued;
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(result)
}

fn coupon_duration_value(
    n: i64,
    dsc: f64,
    e: f64,
    coupon_rate: f64,
    yld: f64,
    frequency: i64,
    modified: bool,
) -> Result<f64, FormulaError> {
    let x1 = dsc / e;
    let y = 1.0 + yld / frequency as f64;
    let coupon = 100.0 * coupon_rate / frequency as f64;
    let mut weighted = 0.0;
    let mut present = 0.0;
    for index in 1..=n {
        let t = (index - 1) as f64 + x1;
        let pv = coupon / y.powf(t);
        weighted += pv * t;
        present += pv;
    }
    let t_n = (n - 1) as f64 + x1;
    let redemption_pv = 100.0 / y.powf(t_n);
    weighted += redemption_pv * t_n;
    present += redemption_pv;
    if present == 0.0 {
        return Err(FormulaError::Num);
    }
    let mut mac = (weighted / present) / frequency as f64;
    if modified {
        if y == 0.0 {
            return Err(FormulaError::Num);
        }
        mac /= y;
    }
    if !mac.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(mac)
}

fn newton_yield<F>(mut price_at: F, price: f64, redemption: f64) -> Result<f64, FormulaError>
where
    F: FnMut(f64) -> Result<f64, FormulaError>,
{
    let mut yld = if price < redemption { 0.1 } else { 0.05 };
    for _ in 0..YIELD_NEWTON_MAX_ITERATIONS {
        let estimated = price_at(yld)?;
        let residual = estimated - price;
        if residual.abs() < YIELD_NEWTON_TOLERANCE {
            return Ok(yld);
        }
        let bump = (yld.abs() * 1e-6).max(1e-6);
        let up = price_at(yld + bump)?;
        let derivative = (up - estimated) / bump;
        if derivative == 0.0 || !derivative.is_finite() {
            return Err(FormulaError::Num);
        }
        yld -= residual / derivative;
        if !yld.is_finite() {
            return Err(FormulaError::Num);
        }
        if yld < -0.99 {
            yld = -0.99;
        }
    }
    Err(FormulaError::Num)
}

#[allow(clippy::too_many_arguments)]
fn yield_newton(
    n: i64,
    a: f64,
    e: f64,
    dsc: f64,
    rate: f64,
    price: f64,
    redemption: f64,
    frequency: i64,
) -> Result<f64, FormulaError> {
    newton_yield(
        |yld| coupon_price_value(n, a, e, dsc, rate, yld, redemption, frequency),
        price,
        redemption,
    )
}

#[allow(clippy::type_complexity)]
fn coupon_bond_parts(
    args: &[Expr],
    env: &Environment<'_>,
    date_count: usize,
    number_count: usize,
    optional_basis: bool,
    trailing_optional: usize,
) -> Result<(Vec<i64>, Vec<f64>, i32, Vec<Option<Value>>), FormulaError> {
    let required = date_count + number_count;
    let mut values: Vec<Option<Value>> = Vec::with_capacity(args.len() + 2);
    for (index, expression) in args.iter().enumerate() {
        let is_optional = (optional_basis && index == required)
            || (trailing_optional > 0 && index >= required + usize::from(optional_basis));
        if is_optional && matches!(expression, Expr::Missing) {
            values.push(None);
            continue;
        }
        if matches!(expression, Expr::Missing) {
            return Err(FormulaError::Value);
        }
        match argument(expression, env)? {
            CalcValue::Scalar(value) | CalcValue::Referenced(value) => values.push(Some(value)),
            CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
        }
    }
    while optional_basis && values.len() < required + 1 {
        values.push(None);
    }
    while values.len() < required + usize::from(optional_basis) + trailing_optional {
        values.push(None);
    }
    for value in values.iter().flatten() {
        propagate_value_error(value)?;
    }
    let mut dates = Vec::with_capacity(date_count);
    for value in values.iter().take(date_count) {
        dates.push(day_count_serial(
            value.as_ref().ok_or(FormulaError::Value)?,
            FormulaError::Value,
        )?);
    }
    let mut numbers = Vec::with_capacity(number_count);
    for value in values.iter().skip(date_count).take(number_count) {
        let number = to_number(value.as_ref().ok_or(FormulaError::Value)?)?;
        if !number.is_finite() {
            return Err(FormulaError::Num);
        }
        numbers.push(number);
    }
    let mut basis = 0;
    if optional_basis && let Some(value) = &values[date_count + number_count] {
        basis = parse_basis(value)?;
    }
    let trailing_start = date_count + number_count + usize::from(optional_basis);
    Ok((dates, numbers, basis, values[trailing_start..].to_vec()))
}

/// PRICE, YIELD, DURATION, MDURATION, ACCRINTM and ACCRINT.
#[inline(never)]
pub(super) fn coupon_bond_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    match name {
        "ACCRINTM" => {
            arity(name, args, 4, 5)?;
            let (dates, numbers, basis, _) = coupon_bond_parts(args, env, 2, 2, true, 0)?;
            let issue = dates[0];
            let settlement = dates[1];
            let rate = numbers[0];
            let par = numbers[1];
            if issue >= settlement || rate <= 0.0 || par <= 0.0 {
                return Err(FormulaError::Num);
            }
            let (days, days_in_year) = security_day_count(issue, settlement, basis)?;
            if days_in_year == 0.0 {
                return Err(FormulaError::Num);
            }
            finite_number(par * rate * days / days_in_year)
        }
        "ACCRINT" => {
            arity(name, args, 6, 8)?;
            let (dates, numbers, basis, trailing) = coupon_bond_parts(args, env, 3, 3, true, 1)?;
            let issue = dates[0];
            let first_interest = dates[1];
            let settlement = dates[2];
            let rate = numbers[0];
            let par = numbers[1];
            let frequency = numbers[2].trunc() as i64;
            if ![1, 2, 4].contains(&frequency) {
                return Err(FormulaError::Num);
            }
            if issue >= settlement || rate <= 0.0 || par <= 0.0 {
                return Err(FormulaError::Num);
            }
            if settlement > first_interest {
                return Err(FormulaError::Num);
            }
            if let Some(Some(flag)) = trailing.first() {
                let _ = truthy(flag)?;
            }
            let schedule = coupon_schedule(settlement, first_interest, frequency)?;
            let previous = schedule.previous;
            let next_coupon = schedule.next;
            let period_days = coupon_period_days(previous, next_coupon, frequency, basis);
            if period_days == 0.0 {
                return Err(FormulaError::Num);
            }
            if issue > previous {
                let accrued = coupon_days_bs(issue, settlement, basis);
                return finite_number(par * rate / frequency as f64 * accrued / period_days);
            }
            let mut accrued_fraction = coupon_days_bs(previous, settlement, basis) / period_days;
            let mut cursor_end = previous;
            let period_months = 12 / frequency;
            // Anchor every backward step on first_interest's day / EOM flag.
            let (fi_year, fi_month, fi_day) = excel_serial_ymd(first_interest as f64)?;
            let anchor_is_eom = fi_day == days_in_month(fi_year, fi_month);
            let mut walked = false;
            for _ in 0..512 {
                let (end_year, end_month, _end_day) = excel_serial_ymd(cursor_end as f64)?;
                let end_index = end_year as i64 * 12 + end_month as i64 - 1;
                let start_index = end_index - period_months;
                let start_year = start_index.div_euclid(12) as i32;
                let start_month = start_index.rem_euclid(12) as i32 + 1;
                let last = days_in_month(start_year, start_month);
                let start_day = if anchor_is_eom {
                    last
                } else {
                    fi_day.min(last)
                };
                let cursor_start = excel_ymd_to_serial(start_year, start_month, start_day)?;
                if issue > cursor_start {
                    let part_len = coupon_period_days(cursor_start, cursor_end, frequency, basis);
                    if part_len == 0.0 {
                        return Err(FormulaError::Num);
                    }
                    accrued_fraction += coupon_days_bs(issue, cursor_end, basis) / part_len;
                    walked = true;
                    break;
                }
                accrued_fraction += 1.0;
                if issue == cursor_start {
                    walked = true;
                    break;
                }
                cursor_end = cursor_start;
            }
            if !walked {
                return Err(FormulaError::Num);
            }
            finite_number(par * rate / frequency as f64 * accrued_fraction)
        }
        "DURATION" | "MDURATION" => {
            arity(name, args, 5, 6)?;
            let (dates, numbers, basis, _) = coupon_bond_parts(args, env, 2, 3, true, 0)?;
            let settlement = dates[0];
            let maturity = dates[1];
            let coupon_rate = numbers[0];
            let yld = numbers[1];
            let frequency = numbers[2].trunc() as i64;
            if ![1, 2, 4].contains(&frequency) {
                return Err(FormulaError::Num);
            }
            if settlement >= maturity || coupon_rate < 0.0 || yld < 0.0 {
                return Err(FormulaError::Num);
            }
            let (n, _a, e, dsc) = coupon_bond_factors(settlement, maturity, frequency, basis)?;
            let result =
                coupon_duration_value(n, dsc, e, coupon_rate, yld, frequency, name == "MDURATION")?;
            finite_number(result)
        }
        "PRICE" | "YIELD" => {
            arity(name, args, 6, 7)?;
            let (dates, numbers, basis, _) = coupon_bond_parts(args, env, 2, 4, true, 0)?;
            let settlement = dates[0];
            let maturity = dates[1];
            let rate = numbers[0];
            let second = numbers[1];
            let redemption = numbers[2];
            let frequency = numbers[3].trunc() as i64;
            if ![1, 2, 4].contains(&frequency) {
                return Err(FormulaError::Num);
            }
            if settlement >= maturity || rate < 0.0 || redemption <= 0.0 {
                return Err(FormulaError::Num);
            }
            if name == "PRICE" {
                if second < 0.0 {
                    return Err(FormulaError::Num);
                }
            } else if second <= 0.0 {
                return Err(FormulaError::Num);
            }
            let (n, a, e, dsc) = coupon_bond_factors(settlement, maturity, frequency, basis)?;
            if name == "PRICE" {
                return finite_number(coupon_price_value(
                    n, a, e, dsc, rate, second, redemption, frequency,
                )?);
            }
            if n == 1 {
                let left = redemption / 100.0 + rate / frequency as f64;
                let right = second / 100.0 + (a / e) * (rate / frequency as f64);
                if right == 0.0 || dsc == 0.0 {
                    return Err(FormulaError::Num);
                }
                return finite_number((left / right - 1.0) * frequency as f64 * e / dsc);
            }
            finite_number(yield_newton(
                n, a, e, dsc, rate, second, redemption, frequency,
            )?)
        }
        _ => unreachable!("coupon_bond_call name is a closed coupon-bond function"),
    }
}

// Production Excel-profile matrix bound. Under `cfg(test)` raise it so Spec 03
// can pin MMULT result-shape `resource_limit` with inputs that stay under the
// array element cap (317×317 result) without inventing a parallel limit.
#[cfg(not(test))]
const MATRIX_MAX_DIM: usize = 64;
#[cfg(test)]
const MATRIX_MAX_DIM: usize = 1_024;

fn coupon_date_by_periods(anchor: i64, periods: i64, frequency: i64) -> Result<i64, FormulaError> {
    let (year, month, day) = excel_serial_ymd(anchor as f64)?;
    let period_months = 12 / frequency;
    let month_index = year as i64 * 12 + month as i64 - 1 + periods * period_months;
    let out_year = month_index.div_euclid(12) as i32;
    let out_month = month_index.rem_euclid(12) as i32 + 1;
    let last = days_in_month(out_year, out_month);
    let anchor_eom = day == days_in_month(year, month);
    let out_day = if anchor_eom { last } else { day.min(last) };
    excel_ymd_to_serial(out_year, out_month, out_day)
}

#[allow(clippy::too_many_arguments)]
fn oddf_short_price(
    settlement: i64,
    maturity: i64,
    issue: i64,
    first_coupon: i64,
    rate: f64,
    yld: f64,
    redemption: f64,
    frequency: i64,
    basis: i32,
) -> Result<f64, FormulaError> {
    let schedule = coupon_schedule(settlement, maturity, frequency)?;
    let n = schedule.coupons_remaining;
    if n < 1 {
        return Err(FormulaError::Num);
    }
    let e = coupon_period_days(schedule.previous, schedule.next, frequency, basis);
    if e == 0.0 {
        return Err(FormulaError::Num);
    }
    let dfc = coupon_days_bs(issue, first_coupon, basis);
    let accrued = coupon_days_bs(issue, settlement, basis);
    let dsc = coupon_days_bs(settlement, first_coupon, basis);
    let coupon = 100.0 * rate / frequency as f64;
    let y = yld / frequency as f64;
    let mut price = redemption / (1.0 + y).powf((n - 1) as f64 + dsc / e);
    price += (coupon * dfc / e) / (1.0 + y).powf(dsc / e);
    for k in 2..=n {
        price += coupon / (1.0 + y).powf((k - 1) as f64 + dsc / e);
    }
    let result = price - coupon * accrued / e;
    if result.is_finite() {
        Ok(result)
    } else {
        Err(FormulaError::Num)
    }
}

#[allow(clippy::too_many_arguments)]
fn oddf_long_price(
    settlement: i64,
    maturity: i64,
    issue: i64,
    first_coupon: i64,
    rate: f64,
    yld: f64,
    redemption: f64,
    frequency: i64,
    basis: i32,
) -> Result<f64, FormulaError> {
    if first_coupon >= maturity {
        return Err(FormulaError::Num);
    }
    let late = coupon_schedule(first_coupon, maturity, frequency)?;
    let n = late.coupons_remaining;
    let mut dates = vec![first_coupon];
    for _ in 0..512 {
        let earlier = coupon_date_by_periods(first_coupon, -(dates.len() as i64), frequency)?;
        dates.push(earlier);
        if earlier <= issue {
            break;
        }
    }
    if dates[dates.len() - 1] > issue {
        return Err(FormulaError::Num);
    }
    dates.reverse();
    if dates.len() < 2 {
        return Err(FormulaError::Num);
    }
    let e = coupon_period_days(
        dates[dates.len() - 2],
        dates[dates.len() - 1],
        frequency,
        basis,
    );
    if e == 0.0 {
        return Err(FormulaError::Num);
    }
    let mut settle_index = None;
    for index in 1..dates.len() {
        if settlement < dates[index] {
            settle_index = Some(index);
            break;
        }
        if settlement == dates[index] && index + 1 < dates.len() {
            settle_index = Some(index + 1);
            break;
        }
    }
    let settle_index = settle_index.ok_or(FormulaError::Num)?;
    let next_coupon = dates[settle_index];
    let dsc = coupon_days_bs(settlement, next_coupon, basis);
    let nq = (dates.len() - 1 - settle_index) as i64;
    let mut dc_over_nl = 0.0;
    let mut a_over_nl = 0.0;
    for index in 1..dates.len() {
        let start = dates[index - 1];
        let end = dates[index];
        let nl = coupon_period_days(start, end, frequency, basis);
        if nl == 0.0 {
            return Err(FormulaError::Num);
        }
        let dc = if index == 1 && issue > start {
            coupon_days_bs(issue, end, basis)
        } else {
            coupon_days_bs(start, end, basis)
        };
        dc_over_nl += dc / nl;
        let accrued = if settlement <= start {
            0.0
        } else if settlement >= end {
            coupon_days_bs(start, end, basis)
        } else {
            coupon_days_bs(start, settlement, basis)
        };
        a_over_nl += accrued / nl;
    }
    let coupon = 100.0 * rate / frequency as f64;
    let y = yld / frequency as f64;
    let mut price = redemption / (1.0 + y).powf(n as f64 + nq as f64 + dsc / e);
    price += (coupon * dc_over_nl) / (1.0 + y).powf(nq as f64 + dsc / e);
    for k in 1..=n {
        price += coupon / (1.0 + y).powf(k as f64 + nq as f64 + dsc / e);
    }
    let result = price - coupon * a_over_nl;
    if result.is_finite() {
        Ok(result)
    } else {
        Err(FormulaError::Num)
    }
}

#[allow(clippy::too_many_arguments)]
fn oddf_price_value(
    settlement: i64,
    maturity: i64,
    issue: i64,
    first_coupon: i64,
    rate: f64,
    yld: f64,
    redemption: f64,
    frequency: i64,
    basis: i32,
) -> Result<f64, FormulaError> {
    let previous = coupon_date_by_periods(first_coupon, -1, frequency)?;
    if issue >= previous {
        oddf_short_price(
            settlement,
            maturity,
            issue,
            first_coupon,
            rate,
            yld,
            redemption,
            frequency,
            basis,
        )
    } else {
        oddf_long_price(
            settlement,
            maturity,
            issue,
            first_coupon,
            rate,
            yld,
            redemption,
            frequency,
            basis,
        )
    }
}

fn oddl_period_fractions(
    last_interest: i64,
    settlement: i64,
    maturity: i64,
    frequency: i64,
    basis: i32,
) -> Result<(f64, f64, f64), FormulaError> {
    let next_coupon = coupon_date_by_periods(last_interest, 1, frequency)?;
    let e = coupon_period_days(last_interest, next_coupon, frequency, basis);
    if e == 0.0 {
        return Err(FormulaError::Num);
    }
    let dsu = coupon_days_bs(last_interest, maturity, basis);
    let dsr = coupon_days_bs(settlement, maturity, basis);
    let accrued = coupon_days_bs(last_interest, settlement, basis);
    Ok((dsu / e, dsr / e, accrued / e))
}

#[allow(clippy::too_many_arguments)]
fn oddl_price_value(
    last_interest: i64,
    settlement: i64,
    maturity: i64,
    rate: f64,
    yld: f64,
    redemption: f64,
    frequency: i64,
    basis: i32,
) -> Result<f64, FormulaError> {
    let (dsu_e, dsr_e, a_e) =
        oddl_period_fractions(last_interest, settlement, maturity, frequency, basis)?;
    let coupon = 100.0 * rate / frequency as f64;
    let denom = 1.0 + (yld / frequency as f64) * dsr_e;
    if denom == 0.0 {
        return Err(FormulaError::Num);
    }
    let result = (redemption + coupon * dsu_e) / denom - coupon * a_e;
    if result.is_finite() {
        Ok(result)
    } else {
        Err(FormulaError::Num)
    }
}

#[allow(clippy::too_many_arguments)]
fn oddl_yield_value(
    last_interest: i64,
    settlement: i64,
    maturity: i64,
    rate: f64,
    price: f64,
    redemption: f64,
    frequency: i64,
    basis: i32,
) -> Result<f64, FormulaError> {
    let (dsu_e, dsr_e, a_e) =
        oddl_period_fractions(last_interest, settlement, maturity, frequency, basis)?;
    if dsr_e == 0.0 {
        return Err(FormulaError::Num);
    }
    let coupon = 100.0 * rate / frequency as f64;
    let accrued_value = price + coupon * a_e;
    if accrued_value == 0.0 {
        return Err(FormulaError::Num);
    }
    let result = ((redemption + coupon * dsu_e) - accrued_value) / accrued_value
        * (frequency as f64 / dsr_e);
    if result.is_finite() {
        Ok(result)
    } else {
        Err(FormulaError::Num)
    }
}

#[allow(clippy::too_many_arguments)]
fn oddf_yield_newton(
    settlement: i64,
    maturity: i64,
    issue: i64,
    first_coupon: i64,
    rate: f64,
    price: f64,
    redemption: f64,
    frequency: i64,
    basis: i32,
) -> Result<f64, FormulaError> {
    newton_yield(
        |yld| {
            oddf_price_value(
                settlement,
                maturity,
                issue,
                first_coupon,
                rate,
                yld,
                redemption,
                frequency,
                basis,
            )
        },
        price,
        redemption,
    )
}

pub(super) fn odd_coupon_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    match name {
        "ODDFPRICE" | "ODDFYIELD" => {
            arity(name, args, 8, 9)?;
            let (dates, numbers, basis, _) = coupon_bond_parts(args, env, 4, 4, true, 0)?;
            let settlement = dates[0];
            let maturity = dates[1];
            let issue = dates[2];
            let first_coupon = dates[3];
            let rate = numbers[0];
            let second = numbers[1];
            let redemption = numbers[2];
            let frequency = numbers[3].trunc() as i64;
            if ![1, 2, 4].contains(&frequency) {
                return Err(FormulaError::Num);
            }
            if !(maturity > first_coupon && first_coupon > settlement && settlement > issue) {
                return Err(FormulaError::Num);
            }
            if rate < 0.0 || redemption <= 0.0 {
                return Err(FormulaError::Num);
            }
            if name == "ODDFPRICE" {
                if second < 0.0 {
                    return Err(FormulaError::Num);
                }
                finite_number(oddf_price_value(
                    settlement,
                    maturity,
                    issue,
                    first_coupon,
                    rate,
                    second,
                    redemption,
                    frequency,
                    basis,
                )?)
            } else {
                if second <= 0.0 {
                    return Err(FormulaError::Num);
                }
                finite_number(oddf_yield_newton(
                    settlement,
                    maturity,
                    issue,
                    first_coupon,
                    rate,
                    second,
                    redemption,
                    frequency,
                    basis,
                )?)
            }
        }
        "ODDLPRICE" | "ODDLYIELD" => {
            arity(name, args, 7, 8)?;
            let (dates, numbers, basis, _) = coupon_bond_parts(args, env, 3, 4, true, 0)?;
            let settlement = dates[0];
            let maturity = dates[1];
            let last_interest = dates[2];
            let rate = numbers[0];
            let second = numbers[1];
            let redemption = numbers[2];
            let frequency = numbers[3].trunc() as i64;
            if ![1, 2, 4].contains(&frequency) {
                return Err(FormulaError::Num);
            }
            if !(maturity > settlement && settlement > last_interest) {
                return Err(FormulaError::Num);
            }
            if rate < 0.0 || redemption <= 0.0 {
                return Err(FormulaError::Num);
            }
            if name == "ODDLPRICE" {
                if second < 0.0 {
                    return Err(FormulaError::Num);
                }
                finite_number(oddl_price_value(
                    last_interest,
                    settlement,
                    maturity,
                    rate,
                    second,
                    redemption,
                    frequency,
                    basis,
                )?)
            } else {
                if second <= 0.0 {
                    return Err(FormulaError::Num);
                }
                finite_number(oddl_yield_value(
                    last_interest,
                    settlement,
                    maturity,
                    rate,
                    second,
                    redemption,
                    frequency,
                    basis,
                )?)
            }
        }
        _ => unreachable!("odd_coupon_call name is a closed odd-coupon function"),
    }
}

fn numeric_matrix(value: CalcValue, _name: &str) -> Result<Vec<Vec<f64>>, FormulaError> {
    let matrix = calc_value_matrix(value);
    let height = matrix.len();
    let width = matrix.first().map_or(0, Vec::len);
    if height == 0 || width == 0 {
        return Err(FormulaError::Value);
    }
    if height > MATRIX_MAX_DIM || width > MATRIX_MAX_DIM {
        return Err(FormulaError::Num);
    }
    let mut rows = Vec::with_capacity(height);
    for row in matrix {
        if row.len() != width {
            return Err(FormulaError::Value);
        }
        let mut out = Vec::with_capacity(width);
        for cell in row {
            match cell {
                Value::Error(error) => return Err(error),
                Value::Blank | Value::Text(_) | Value::Bool(_) => return Err(FormulaError::Value),
                Value::Number(number) if number.is_finite() => out.push(number),
                Value::Number(_) => return Err(FormulaError::Num),
            }
        }
        rows.push(out);
    }
    Ok(rows)
}

#[allow(clippy::needless_range_loop)] // in-place Gaussian elimination indexes the same matrix
fn matrix_determinant(matrix: &[Vec<f64>]) -> Result<f64, FormulaError> {
    let n = matrix.len();
    let mut work: Vec<Vec<f64>> = matrix.to_vec();
    let mut det = 1.0;
    for column in 0..n {
        let mut pivot = column;
        let mut best = work[column][column].abs();
        for row in (column + 1)..n {
            let candidate = work[row][column].abs();
            if candidate > best {
                best = candidate;
                pivot = row;
            }
        }
        if best == 0.0 {
            return Ok(0.0);
        }
        if pivot != column {
            work.swap(column, pivot);
            det = -det;
        }
        let pivot_value = work[column][column];
        det *= pivot_value;
        let inv = 1.0 / pivot_value;
        for row in (column + 1)..n {
            let factor = work[row][column] * inv;
            if factor == 0.0 {
                continue;
            }
            for col in column..n {
                work[row][col] -= factor * work[column][col];
            }
        }
    }
    if det.is_finite() {
        Ok(det)
    } else {
        Err(FormulaError::Num)
    }
}

#[allow(clippy::needless_range_loop)] // in-place Gauss-Jordan indexes the augmented matrix
fn matrix_inverse(matrix: &[Vec<f64>]) -> Result<Vec<Vec<f64>>, FormulaError> {
    matrix_inverse_with_pivot_floor(matrix, 0.0)
}

#[allow(clippy::needless_range_loop)] // in-place Gauss-Jordan indexes the augmented matrix
fn matrix_inverse_with_pivot_floor(
    matrix: &[Vec<f64>],
    pivot_floor: f64,
) -> Result<Vec<Vec<f64>>, FormulaError> {
    let n = matrix.len();
    let mut work = Vec::with_capacity(n);
    for (i, row) in matrix.iter().enumerate() {
        let mut extended = row.clone();
        extended.extend((0..n).map(|j| if i == j { 1.0 } else { 0.0 }));
        work.push(extended);
    }
    for column in 0..n {
        let mut pivot = column;
        let mut best = work[column][column].abs();
        for row in (column + 1)..n {
            let candidate = work[row][column].abs();
            if candidate > best {
                best = candidate;
                pivot = row;
            }
        }
        if best <= pivot_floor {
            return Err(FormulaError::Num);
        }
        if pivot != column {
            work.swap(column, pivot);
        }
        let pivot_value = work[column][column];
        let scale = 1.0 / pivot_value;
        for col in 0..(2 * n) {
            work[column][col] *= scale;
        }
        for row in 0..n {
            if row == column {
                continue;
            }
            let factor = work[row][column];
            if factor == 0.0 {
                continue;
            }
            for col in 0..(2 * n) {
                work[row][col] -= factor * work[column][col];
            }
        }
    }
    let mut inverse = Vec::with_capacity(n);
    for row in work {
        let slice = row[n..].to_vec();
        if slice.iter().any(|value| !value.is_finite()) {
            return Err(FormulaError::Num);
        }
        inverse.push(slice);
    }
    Ok(inverse)
}

fn linest_pivot_floor(matrix: &[Vec<f64>]) -> Result<f64, FormulaError> {
    // Scale-aware pivot floor for LINEST normal equations; singular → #NUM!.
    let scale = matrix
        .iter()
        .flat_map(|row| row.iter())
        .map(|value| value.abs())
        .fold(0.0_f64, f64::max);
    if scale == 0.0 {
        return Err(FormulaError::Num);
    }
    Ok(scale * (matrix.len().max(1) as f64) * 1e-12)
}

fn linest_matrix_inverse(matrix: &[Vec<f64>]) -> Result<Vec<Vec<f64>>, FormulaError> {
    // Scale-aware rank floor so centered collinear predictors → #NUM!.
    // Callers column-normalize predictors first so mixed units stay full-rank.
    let pivot_floor = linest_pivot_floor(matrix)?;
    matrix_inverse_with_pivot_floor(matrix, pivot_floor)
}

#[allow(clippy::needless_range_loop)] // in-place Gauss-Jordan indexes the augmented matrix
fn linest_solve(matrix: &[Vec<f64>], rhs: &[f64]) -> Result<Vec<f64>, FormulaError> {
    // Solve matrix · x = rhs with the same LINEST pivot floor as the inverse.
    // Direct elimination keeps exact zeros that inverse · rhs can turn into
    // ~1e-16 noise (later amplified by a huge response scale).
    let pivot_floor = linest_pivot_floor(matrix)?;
    let n = matrix.len();
    if n == 0 || rhs.len() != n || matrix.iter().any(|row| row.len() != n) {
        return Err(FormulaError::Num);
    }
    let mut work = Vec::with_capacity(n);
    for (index, row) in matrix.iter().enumerate() {
        let mut extended = row.clone();
        extended.push(rhs[index]);
        work.push(extended);
    }
    for column in 0..n {
        let mut pivot = column;
        let mut best = work[column][column].abs();
        for row in (column + 1)..n {
            let candidate = work[row][column].abs();
            if candidate > best {
                best = candidate;
                pivot = row;
            }
        }
        if best <= pivot_floor {
            return Err(FormulaError::Num);
        }
        if pivot != column {
            work.swap(column, pivot);
        }
        let pivot_value = work[column][column];
        let scale = 1.0 / pivot_value;
        for col in column..=n {
            work[column][col] *= scale;
        }
        for row in 0..n {
            if row == column {
                continue;
            }
            let factor = work[row][column];
            if factor == 0.0 {
                continue;
            }
            for col in column..=n {
                work[row][col] -= factor * work[column][col];
            }
        }
    }
    let mut solution = Vec::with_capacity(n);
    for row in work {
        let value = row[n];
        if !value.is_finite() {
            return Err(FormulaError::Num);
        }
        solution.push(value);
    }
    Ok(solution)
}

fn linest_compensated_sum(values: &[f64]) -> f64 {
    // Neumaier compensated sum so large opposite terms do not erase small ones
    // when reconstructing the multi-IV intercept from anchors/mean-shifts.
    let mut sum = 0.0;
    let mut correction = 0.0;
    for &value in values {
        let temporary = sum + value;
        if sum.abs() >= value.abs() {
            correction += (sum - temporary) + value;
        } else {
            correction += (value - temporary) + sum;
        }
        sum = temporary;
    }
    sum + correction
}

fn linest_frexp(value: f64) -> (f64, i32) {
    // Match libm/Python frexp: value = mantissa * 2^exp with |mantissa| in [0.5, 1).
    if value == 0.0 || !value.is_finite() {
        return (value, 0);
    }
    let bits = value.to_bits();
    let sign = bits & (1u64 << 63);
    let mut exp_bits = ((bits >> 52) & 0x7ff) as i32;
    let frac = bits & ((1u64 << 52) - 1);
    if exp_bits == 0 {
        // Subnormal: scale into the normal range, then adjust the exponent.
        let (mantissa, exponent) = linest_frexp(value * f64::from_bits(0x4350_0000_0000_0000));
        return (mantissa, exponent - 54);
    }
    // Encoded exponent 1022 ⇒ unbiased -1, so mantissa ∈ [0.5, 1).
    exp_bits -= 1022;
    let mantissa = f64::from_bits(sign | (0x3feu64 << 52) | frac);
    (mantissa, exp_bits)
}

fn linest_ldexp(mantissa: f64, exponent: i32) -> f64 {
    // Match libm/Python ldexp: mantissa * 2^exponent.
    if mantissa == 0.0 || !mantissa.is_finite() {
        return mantissa;
    }
    let bits = mantissa.to_bits();
    let sign = bits & (1u64 << 63);
    let exp_bits = ((bits >> 52) & 0x7ff) as i32;
    let frac = bits & ((1u64 << 52) - 1);
    if exp_bits == 0 {
        // Normalize exactly before moving the exponent, including upscales
        // where the power of two alone would overflow.
        let scaled = mantissa * f64::from_bits(0x4350_0000_0000_0000);
        return linest_ldexp(scaled, exponent.saturating_sub(54));
    }
    let new_exp = i64::from(exp_bits) + i64::from(exponent);
    if new_exp >= 0x7ff {
        return f64::copysign(f64::INFINITY, mantissa);
    }
    if new_exp <= 0 {
        if new_exp < -52 {
            return f64::from_bits(sign);
        }
        // Construct a normal value first, then round once to subnormal with 2^-54.
        let raised = f64::from_bits(sign | (((new_exp + 54) as u64) << 52) | frac);
        return raised * f64::from_bits(0x3c90_0000_0000_0000);
    }
    f64::from_bits(sign | ((new_exp as u64) << 52) | frac)
}

// Veltkamp split factor for binary64 Dekker two-product (2^27 + 1).
const LINEST_VELTKAMP_SPLIT: f64 = 134_217_729.0;

fn linest_two_product(left: f64, right: f64) -> (f64, f64) {
    // Error-free transformation: left*right = hi + lo in float arithmetic.
    let hi = left * right;
    let left_scaled = LINEST_VELTKAMP_SPLIT * left;
    let left_hi = left_scaled - (left_scaled - left);
    let left_lo = left - left_hi;
    let right_scaled = LINEST_VELTKAMP_SPLIT * right;
    let right_hi = right_scaled - (right_scaled - right);
    let right_lo = right - right_hi;
    let lo =
        ((left_hi * right_hi - hi) + left_hi * right_lo + left_lo * right_hi) + left_lo * right_lo;
    (hi, lo)
}

fn linest_mul_by_square(value: f64, scale: f64) -> f64 {
    // Return value * scale * scale without requiring scale*scale to fit.
    // Materializing scale² first overflows for scales near 1e154 even when
    // value * scale² is a representable finite sum of squares.
    if value == 0.0 || scale == 0.0 {
        return 0.0;
    }
    let mid = value * scale;
    if mid.is_finite() {
        let product = mid * scale;
        if product.is_finite() {
            return product;
        }
    }
    let (mantissa_value, exp_value) = linest_frexp(value);
    let (mantissa_scale, exp_scale) = linest_frexp(scale);
    linest_ldexp(
        mantissa_value * mantissa_scale * mantissa_scale,
        exp_value + 2 * exp_scale,
    )
}

fn linest_sum_of_products(factors: &[(f64, f64)]) -> f64 {
    // sum(a_i * b_i) via frexp alignment + Dekker product errors.
    linest_sum_of_products_divided(factors, 1.0)
}

fn linest_sum_of_products_divided(factors: &[(f64, f64)], divisor: f64) -> f64 {
    // sum(a_i * b_i / divisor) via frexp alignment + Dekker product errors.
    // Folding divisor into the shared exponent keeps results representable
    // when sum(a*b) overflows but sum(a*b)/divisor fits (and when a global
    // y/y_scale would underflow small responses before the sum).
    linest_sum_of_products_scaled(factors, divisor, 1.0)
}

fn linest_sum_of_products_scaled(factors: &[(f64, f64)], scale_left: f64, scale_right: f64) -> f64 {
    linest_scaled_dot(factors, scale_left, scale_right, 1.0)
}

fn linest_two_sum(left: f64, right: f64) -> (f64, f64) {
    // Knuth two-sum: exact left+right as (sum, residual) in binary64.
    let total = left + right;
    let residual_right = total - left;
    let residual = (left - (total - residual_right)) + (right - residual_right);
    (total, residual)
}

fn linest_grow_expansion_exp(
    expansion: &[(f64, i32)],
    mantissa: f64,
    exponent: i32,
) -> Vec<(f64, i32)> {
    // Add one frexp term into a non-overlapping (mantissa, exp) expansion.
    if mantissa == 0.0 {
        return expansion.to_vec();
    }
    let mut q_m = mantissa;
    let mut q_e = exponent;
    let mut out = Vec::new();
    for &(mut a_m, mut a_e) in expansion {
        if q_m == 0.0 {
            out.push((a_m, a_e));
            continue;
        }
        if a_e < q_e {
            std::mem::swap(&mut a_m, &mut q_m);
            std::mem::swap(&mut a_e, &mut q_e);
        }
        let gap = a_e - q_e;
        // A normalized mantissa shifted by 1022 can already lose low bits.
        if gap >= 1022 {
            out.push((a_m, a_e));
            continue;
        }
        let aligned = if gap == 0 {
            q_m
        } else {
            linest_ldexp(q_m, -gap)
        };
        if aligned == 0.0 && q_m != 0.0 {
            out.push((a_m, a_e));
            continue;
        }
        let (total, residual) = linest_two_sum(a_m, aligned);
        if total != 0.0 {
            let (total_m, total_adj) = linest_frexp(total);
            out.push((total_m, a_e + total_adj));
        }
        if residual != 0.0 {
            let (residual_m, residual_adj) = linest_frexp(residual);
            q_m = residual_m;
            q_e = a_e + residual_adj;
        } else {
            q_m = 0.0;
        }
    }
    if q_m != 0.0 {
        out.push((q_m, q_e));
    }
    out
}

fn linest_sum_finite_terms(values: &[f64]) -> f64 {
    // Compensated sum of finite floats. When canceling near-overflow terms
    // make a direct Neumaier sum overflow intermediates, scale by a power of
    // two, sum in unit range, then ldexp back.
    let direct = linest_compensated_sum(values);
    if direct.is_finite() {
        return direct;
    }
    let max_abs = values.iter().fold(0.0_f64, |acc, &v| acc.max(v.abs()));
    if max_abs == 0.0 {
        return 0.0;
    }
    let (_, exp) = linest_frexp(max_abs);
    let scaled: Vec<f64> = values
        .iter()
        .map(|&value| linest_ldexp(value, -exp))
        .collect();
    let folded = linest_compensated_sum(&scaled);
    linest_ldexp(folded, exp)
}

fn linest_round_expansion_exp(expansion: &[(f64, i32)]) -> f64 {
    // Round a (mantissa, exp) expansion to one binary64 (or ±inf).
    // A single component can overflow ldexp even when a negative residual
    // makes the complete sum finite (near MAX_FLOAT intercepts). Shift
    // exponents so the largest normalized component lands at exp ≤ 1023
    // (always finite), compensated-sum the shifted terms, then ldexp the
    // shift back — only then does overflow mean the exact sum is out of range.
    if expansion.is_empty() {
        return 0.0;
    }
    let max_exp = expansion
        .iter()
        .map(|&(_, exponent)| exponent)
        .max()
        .unwrap_or(0);
    // Normalized mantissas are in [0.5, 1); exp ≤ 1023 ⇒ value ≤ 2^1023 finite.
    let shift = i32::max(0, max_exp - 1023);
    let mut finite_terms = Vec::new();
    for &(mantissa, exponent) in expansion {
        let value = linest_ldexp(mantissa, exponent - shift);
        if value.is_finite() {
            if value != 0.0 {
                finite_terms.push(value);
            }
            continue;
        }
        if mantissa != 0.0 {
            return f64::copysign(f64::INFINITY, mantissa);
        }
    }
    if finite_terms.is_empty() {
        return 0.0;
    }
    let folded = linest_sum_finite_terms(&finite_terms);
    if shift == 0 {
        return folded;
    }
    linest_ldexp(folded, shift)
}

fn linest_fold_exponent_terms(mantissas: &[f64], exponents: &[i32]) -> f64 {
    // Sum frexp mantissa·2^exp terms without aligning all terms to exp_max first.
    // Every term enters a two-sum (mantissa, exp) expansion so canceling
    // overflow-scale products can resolve before any ldexp. Same-exponent
    // rounding residuals survive until they meet other magnitudes. Far-apart
    // exponents stay as separate expansion components so small contributions
    // are not underflowed before large ones cancel. The complete expansion is
    // rounded as a whole before any range check so a leading overflow-scale
    // component with a canceling residual does not spuriously reject a
    // representable sum.
    if mantissas.is_empty() {
        return 0.0;
    }
    let mut expansion: Vec<(f64, i32)> = Vec::new();
    for (&mantissa, &exponent) in mantissas.iter().zip(exponents.iter()) {
        if mantissa == 0.0 {
            continue;
        }
        let (normalized, exp_adj) = linest_frexp(mantissa);
        expansion = linest_grow_expansion_exp(&expansion, normalized, exponent + exp_adj);
    }
    linest_round_expansion_exp(&expansion)
}

fn linest_scaled_dot(
    factors: &[(f64, f64)],
    scale_left: f64,
    scale_right: f64,
    multiplier: f64,
) -> f64 {
    // sum(a_i * b_i) * multiplier / (scale_left * scale_right) via frexp + Dekker.
    // Folding both scales into the shared exponent avoids materializing
    // scale_left*scale_right (can overflow) and avoids materializing
    // a/scale (can underflow a tiny predictor before multiplying by b).
    // Exponent terms fold via a two-sum (mantissa, exp) expansion so
    // canceling large products do not underflow smaller contributions and
    // same-exponent residuals survive.
    if scale_left == 0.0 || scale_right == 0.0 {
        return f64::NAN;
    }
    let (mantissa_left_scale, exp_left_scale) = linest_frexp(scale_left);
    let (mantissa_right_scale, exp_right_scale) = linest_frexp(scale_right);
    let mantissa_divisor = mantissa_left_scale * mantissa_right_scale;
    let exp_divisor = exp_left_scale + exp_right_scale;
    let mut mantissas = Vec::new();
    let mut exponents = Vec::new();
    for &(left, right) in factors {
        if left == 0.0 || right == 0.0 {
            continue;
        }
        let (mantissa_left, exp_left) = linest_frexp(left);
        let (mantissa_right, exp_right) = linest_frexp(right);
        let (product_hi, product_lo) = linest_two_product(mantissa_left, mantissa_right);
        let exp = exp_left + exp_right - exp_divisor;
        mantissas.push(product_hi / mantissa_divisor);
        exponents.push(exp);
        if product_lo != 0.0 {
            mantissas.push(product_lo / mantissa_divisor);
            exponents.push(exp);
        }
    }
    let folded = linest_fold_exponent_terms(&mantissas, &exponents);
    if multiplier == 1.0 || folded == 0.0 {
        return folded;
    }
    let (mantissa_fold, exp_fold) = linest_frexp(folded);
    let (mantissa_mul, exp_mul) = linest_frexp(multiplier);
    linest_ldexp(mantissa_fold * mantissa_mul, exp_fold + exp_mul)
}

fn linest_anchor_shift(values: &[f64]) -> (f64, Vec<f64>) {
    // Subtract an observation anchor when every difference stays exact.
    // Opposite-sign magnitudes near the float limit (e.g. 1e308 - (-1e308))
    // overflow; fall back to a zero anchor and the original values so later
    // column scaling can still center a full-rank design. Also fall back when
    // anchor + (value - anchor) != value — that rounding drops a smaller
    // observation (e.g. 1e-200 - 1e200) and would permanently lose its
    // contribution to the fit.
    if values.is_empty() {
        return (0.0, Vec::new());
    }
    let anchor = values[0];
    let shifted: Vec<f64> = values.iter().map(|value| value - anchor).collect();
    if !shifted.iter().all(|value| value.is_finite()) {
        return (0.0, values.to_vec());
    }
    for (value, diff) in values.iter().zip(shifted.iter()) {
        if anchor + *diff != *value {
            return (0.0, values.to_vec());
        }
    }
    (anchor, shifted)
}

fn linest_mean_of(values: &[f64]) -> f64 {
    // Average without summing values that can overflow when the mean fits.
    // Dividing each term by n before adding keeps e.g. two -1e308 shifts
    // (mean -5e307) representable; summing first overflows f64.
    if values.is_empty() {
        return 0.0;
    }
    let count = values.len() as f64;
    let terms: Vec<f64> = values.iter().map(|value| value / count).collect();
    linest_compensated_sum(&terms)
}

#[allow(dead_code)]
fn linest_column_scales(rows: &[Vec<f64>], k: usize) -> Result<Vec<f64>, FormulaError> {
    let mut scales = Vec::with_capacity(k);
    for column in 0..k {
        let scale = rows
            .iter()
            .map(|row| row[column].abs())
            .fold(0.0_f64, f64::max);
        if scale == 0.0 {
            return Err(FormulaError::Num);
        }
        scales.push(scale);
    }
    Ok(scales)
}

#[allow(dead_code)]
fn linest_scale_rows(rows: &[Vec<f64>], scales: &[f64]) -> Vec<Vec<f64>> {
    rows.iter()
        .map(|row| {
            row.iter()
                .zip(scales.iter())
                .map(|(value, scale)| value / scale)
                .collect()
        })
        .collect()
}

pub(super) fn matrix_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<CalcValue, FormulaError> {
    match name {
        "MUNIT" => {
            arity(name, args, 1, 1)?;
            let dimension = number_argument(&args[0], env)?;
            let size = dimension.trunc() as i64;
            if size <= 0 {
                return Err(FormulaError::Value);
            }
            if size as usize > MATRIX_MAX_DIM {
                return Err(FormulaError::Num);
            }
            let size = size as usize;
            let rows = (0..size)
                .map(|row| {
                    (0..size)
                        .map(|col| Value::Number(if row == col { 1.0 } else { 0.0 }))
                        .collect()
                })
                .collect();
            finish_array(rows)
        }
        "MMULT" => {
            arity(name, args, 2, 2)?;
            let left_raw = eval(&args[0], env)?;
            if let CalcValue::Scalar(Value::Error(error)) = &left_raw {
                return Err(error.clone());
            }
            let right_raw = eval(&args[1], env)?;
            if let CalcValue::Scalar(Value::Error(error)) = &right_raw {
                return Err(error.clone());
            }
            let left = numeric_matrix(left_raw, name)?;
            let right = numeric_matrix(right_raw, name)?;
            if left[0].len() != right.len() {
                return Err(FormulaError::Value);
            }
            let width = right[0].len();
            let height = left.len();
            // Spec 03: refuse oversize MMULT result shape before allocating rows.
            check_array_elements(height, width)?;
            let mut result_rows = Vec::with_capacity(height);
            for row in &left {
                let mut out_row = Vec::with_capacity(width);
                for (col, _) in right[0].iter().enumerate() {
                    let mut total = 0.0;
                    for (k, left_value) in row.iter().enumerate() {
                        total += left_value * right[k][col];
                    }
                    if !total.is_finite() {
                        return Err(FormulaError::Num);
                    }
                    out_row.push(Value::Number(total));
                }
                result_rows.push(out_row);
            }
            finish_array(result_rows)
        }
        "MDETERM" | "MINVERSE" => {
            arity(name, args, 1, 1)?;
            let raw = eval(&args[0], env)?;
            if let CalcValue::Scalar(Value::Error(error)) = &raw {
                return Err(error.clone());
            }
            let matrix = numeric_matrix(raw, name)?;
            if matrix.len() != matrix[0].len() {
                return Err(FormulaError::Value);
            }
            if name == "MDETERM" {
                return Ok(CalcValue::Scalar(Value::Number(matrix_determinant(
                    &matrix,
                )?)));
            }
            let inverse = matrix_inverse(&matrix)?;
            let rows = inverse
                .into_iter()
                .map(|row| row.into_iter().map(Value::Number).collect())
                .collect();
            finish_array(rows)
        }
        _ => unreachable!("matrix_call name is a closed matrix function"),
    }
}

pub(super) fn lookup_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("LOOKUP", args, 2, 3)?;
    let lookup = scalar_argument(&args[0], env)?;
    let as_vector = |value: CalcValue| -> Result<Vec<Value>, FormulaError> {
        let matrix = calc_value_matrix(value);
        let height = matrix.len();
        let width = matrix.first().map_or(0, Vec::len);
        if height == 1 {
            return Ok(matrix.into_iter().next().unwrap_or_default());
        }
        if width == 1 {
            return Ok(matrix
                .into_iter()
                .map(|row| row.into_iter().next().unwrap_or(Value::Blank))
                .collect());
        }
        Err(FormulaError::Value)
    };
    if args.len() == 3 {
        let lookup_raw = eval(&args[1], env)?;
        if let CalcValue::Scalar(Value::Error(error)) = &lookup_raw {
            return Err(error.clone());
        }
        let result_raw = eval(&args[2], env)?;
        if let CalcValue::Scalar(Value::Error(error)) = &result_raw {
            return Err(error.clone());
        }
        let lookup_vector = as_vector(lookup_raw)?;
        let result_vector = as_vector(result_raw)?;
        if lookup_vector.len() != result_vector.len() {
            return Err(FormulaError::Value);
        }
        let found = approximate_position(&lookup_vector, &lookup).ok_or(FormulaError::NA)?;
        return Ok(result_vector[found].clone());
    }
    let array_raw = eval(&args[1], env)?;
    if let CalcValue::Scalar(Value::Error(error)) = &array_raw {
        return Err(error.clone());
    }
    let matrix = calc_value_matrix(array_raw);
    let height = matrix.len();
    let width = matrix.first().map_or(0, Vec::len);
    let (keys, results) = if width > height {
        (matrix[0].clone(), matrix[height - 1].clone())
    } else {
        (
            matrix.iter().map(|row| row[0].clone()).collect::<Vec<_>>(),
            matrix
                .iter()
                .map(|row| row[width - 1].clone())
                .collect::<Vec<_>>(),
        )
    };
    let found = approximate_position(&keys, &lookup).ok_or(FormulaError::NA)?;
    Ok(results[found].clone())
}

pub(super) fn percentof_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    // Microsoft: PERCENTOF is SUM(data_subset)/SUM(data_all). Reuse the shared
    // aggregate reference rule so direct logicals and plain numeric text coerce
    // while referenced/array non-numbers are ignored.
    arity("PERCENTOF", args, 2, 2)?;
    let sum_like = |expression: &Expr| -> Result<f64, FormulaError> {
        let mut numbers = Vec::new();
        collect_numbers(expression, env, &mut numbers)?;
        let mut total = 0.0;
        for number in numbers {
            if !number.is_finite() {
                return Err(FormulaError::Num);
            }
            total += number;
        }
        if !total.is_finite() {
            return Err(FormulaError::Num);
        }
        Ok(total)
    };
    let subset = sum_like(&args[0])?;
    let whole = sum_like(&args[1])?;
    if whole == 0.0 {
        return Err(FormulaError::Div0);
    }
    finite_number(subset / whole)
}

pub(super) fn is_odd_coupon_function(name: &str) -> bool {
    matches!(name, "ODDFPRICE" | "ODDFYIELD" | "ODDLPRICE" | "ODDLYIELD")
}

pub(super) fn is_matrix_function(name: &str) -> bool {
    matches!(name, "MMULT" | "MINVERSE" | "MDETERM" | "MUNIT")
}

fn subtotal_core_num(function_num: i64) -> Option<i64> {
    match function_num {
        1..=11 => Some(function_num),
        101..=111 => Some(function_num - 100),
        _ => None,
    }
}

fn collect_subtotal_values(
    args: &[Expr],
    env: &Environment<'_>,
    mode: &str,
    ignore_errors: bool,
) -> Result<(Vec<f64>, usize), FormulaError> {
    let mut numbers = Vec::new();
    let mut counta = 0usize;
    for expression in args {
        let evaluated = match eval(expression, env) {
            Ok(value) => value,
            Err(error) if error.excel_code().is_some() => {
                // Match COUNT/COUNTA: expression errors are skipped / counted.
                if mode == "count" {
                    continue;
                }
                if mode == "counta" {
                    counta += 1;
                    continue;
                }
                if ignore_errors {
                    continue;
                }
                return Err(error);
            }
            Err(error) => return Err(error),
        };
        let referenced = keeps_reference(expression, &evaluated);
        for value in flatten(evaluated) {
            match value {
                Value::Error(error) => {
                    // COUNT skips errors; COUNTA counts them (Excel / COUNT parity).
                    if mode == "count" {
                        continue;
                    }
                    if mode == "counta" {
                        counta += 1;
                        continue;
                    }
                    if ignore_errors {
                        continue;
                    }
                    return Err(error);
                }
                Value::Blank if mode == "counta" => {}
                _ if mode == "counta" => counta += 1,
                Value::Number(number) => numbers.push(number),
                Value::Bool(flag) if mode != "count" && !referenced => {
                    numbers.push(if flag { 1.0 } else { 0.0 });
                }
                Value::Text(text) if mode != "count" && !referenced => {
                    match plain_number_text(&text) {
                        Some(number) => numbers.push(number),
                        None if ignore_errors => {}
                        None => return Err(FormulaError::Value),
                    }
                }
                _ => {}
            }
        }
    }
    if mode == "counta" {
        Ok((Vec::new(), counta))
    } else {
        let count = numbers.len();
        Ok((numbers, count))
    }
}

fn finish_subtotal_stat(core: i64, numbers: &[f64]) -> Result<Value, FormulaError> {
    match core {
        1 => {
            if numbers.is_empty() {
                return Err(FormulaError::Div0);
            }
            finite_number(numbers.iter().sum::<f64>() / numbers.len() as f64)
        }
        2 => Ok(Value::Number(numbers.len() as f64)),
        4 => {
            if numbers.is_empty() {
                return Ok(Value::Number(0.0));
            }
            finite_number(numbers.iter().copied().fold(f64::NEG_INFINITY, f64::max))
        }
        5 => {
            if numbers.is_empty() {
                return Ok(Value::Number(0.0));
            }
            finite_number(numbers.iter().copied().fold(f64::INFINITY, f64::min))
        }
        6 => {
            if numbers.is_empty() {
                return Ok(Value::Number(0.0));
            }
            finite_number(numbers.iter().product())
        }
        9 => finite_number(numbers.iter().sum()),
        7 | 8 | 10 | 11 => {
            variance_or_stdev(numbers, core == 7 || core == 10, core == 7 || core == 8)
        }
        _ => Err(FormulaError::Value),
    }
}

fn variance_or_stdev(numbers: &[f64], sample: bool, as_stdev: bool) -> Result<Value, FormulaError> {
    let count = numbers.len();
    if count < if sample { 2 } else { 1 } {
        return Err(FormulaError::Div0);
    }
    let mean = numbers.iter().sum::<f64>() / count as f64;
    let squares = numbers
        .iter()
        .map(|number| {
            let delta = number - mean;
            delta * delta
        })
        .sum::<f64>();
    let variance = squares
        / if sample {
            (count - 1) as f64
        } else {
            count as f64
        };
    finite_number(if as_stdev { variance.sqrt() } else { variance })
}

/// SUBTOTAL(function_num, ref1, ...). Hidden-row 101-111 match 1-11 here.
#[inline(never)]
pub(super) fn subtotal_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("SUBTOTAL", args, 2, 255)?;
    let function_num_value = to_number(&eval_scalar(&args[0], env)?)?;
    if !function_num_value.is_finite() {
        return Err(FormulaError::Value);
    }
    let core = subtotal_core_num(function_num_value.trunc() as i64).ok_or(FormulaError::Value)?;
    let mode = if core == 3 {
        "counta"
    } else if core == 2 {
        "count"
    } else {
        "numbers"
    };
    let (numbers, counta) = collect_subtotal_values(&args[1..], env, mode, false)?;
    if core == 3 {
        return Ok(Value::Number(counta as f64));
    }
    if core == 2 {
        return Ok(Value::Number(numbers.len() as f64));
    }
    finish_subtotal_stat(core, &numbers)
}

/// AGGREGATE function_num 1-15; 16-19 refused. Hidden-row options are no-ops.
#[inline(never)]
pub(super) fn aggregate_excel_call(
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity("AGGREGATE", args, 3, 255)?;
    let function_num_value = to_number(&eval_scalar(&args[0], env)?)?;
    let options_value = to_number(&eval_scalar(&args[1], env)?)?;
    if !function_num_value.is_finite() || !options_value.is_finite() {
        return Err(FormulaError::Value);
    }
    let function_num = function_num_value.trunc() as i64;
    let options = options_value.trunc() as i64;
    if (16..=19).contains(&function_num) {
        return Err(FormulaError::Value);
    }
    if !(1..=15).contains(&function_num) || !(0..=7).contains(&options) {
        return Err(FormulaError::Value);
    }
    let ignore_errors = matches!(options, 2 | 3 | 6 | 7);
    if function_num == 14 || function_num == 15 {
        if args.len() < 4 {
            return Err(FormulaError::Value);
        }
        let k_value = to_number(&eval_scalar(args.last().unwrap(), env)?)?;
        if !k_value.is_finite() || k_value < 1.0 {
            return Err(FormulaError::Num);
        }
        let k = k_value.trunc() as usize;
        let array_args = if args.len() > 4 {
            &args[2..args.len() - 1]
        } else {
            &args[2..3]
        };
        let (mut numbers, _) = collect_subtotal_values(array_args, env, "numbers", ignore_errors)?;
        if numbers.is_empty() || k > numbers.len() {
            return Err(FormulaError::Num);
        }
        numbers.sort_by(f64::total_cmp);
        let result = if function_num == 14 {
            numbers[numbers.len() - k]
        } else {
            numbers[k - 1]
        };
        return finite_number(result);
    }
    let mode = if function_num == 3 {
        "counta"
    } else if function_num == 2 {
        "count"
    } else {
        "numbers"
    };
    let (numbers, counta) = collect_subtotal_values(&args[2..], env, mode, ignore_errors)?;
    if function_num == 3 {
        return Ok(Value::Number(counta as f64));
    }
    if function_num == 2 {
        return Ok(Value::Number(numbers.len() as f64));
    }
    if function_num == 12 {
        if numbers.is_empty() {
            return Err(FormulaError::Num);
        }
        let mut ordered = numbers;
        ordered.sort_by(f64::total_cmp);
        return finite_number(sorted_median(&ordered));
    }
    if function_num == 13 {
        return match first_mode(&numbers) {
            Some(mode_value) => finite_number(mode_value),
            None => Err(FormulaError::NA),
        };
    }
    finish_subtotal_stat(function_num, &numbers)
}

fn commas_integer(digits: &str) -> String {
    if digits.len() <= 3 {
        return digits.to_string();
    }
    let mut parts = Vec::new();
    let chars: Vec<char> = digits.chars().collect();
    let mut end = chars.len();
    while end > 0 {
        let start = end.saturating_sub(3);
        parts.push(chars[start..end].iter().collect::<String>());
        end = start;
    }
    parts.reverse();
    parts.join(",")
}

/// Decimal digit string for a non-negative finite magnitude without `i64` narrowing.
///
/// Matches Python `str(int(magnitude))` for the FIXED/DOLLAR/TEXT paths after
/// ROUND half-away: fixed-point formatting of the f64 decimal expansion, not
/// a saturating integer cast (which fails above `i64::MAX`, e.g. `1E20`).
fn unsigned_integer_digits(magnitude: f64) -> String {
    debug_assert!(magnitude.is_finite() && magnitude >= 0.0);
    if magnitude == 0.0 {
        return "0".to_string();
    }
    format!("{magnitude:.0}")
}

fn format_fixed_text(number: f64, decimals: i32, no_commas: bool) -> Result<String, FormulaError> {
    let rounded = round_to_precision(number, decimals, "nearest")?;
    let sign = if rounded < 0.0 { "-" } else { "" };
    let magnitude = rounded.abs();
    if decimals >= 0 {
        let body = format!("{:.*}", decimals as usize, magnitude);
        let (integer, fraction) = match body.split_once('.') {
            Some((integer, fraction)) => (integer.to_string(), Some(fraction.to_string())),
            None => (body, None),
        };
        let integer = if no_commas {
            integer
        } else {
            commas_integer(&integer)
        };
        let formatted = match fraction {
            Some(fraction) if decimals > 0 => format!("{integer}.{fraction}"),
            _ => integer,
        };
        Ok(format!("{sign}{formatted}"))
    } else {
        let integer = unsigned_integer_digits(magnitude);
        let integer = if no_commas {
            integer
        } else {
            commas_integer(&integer)
        };
        Ok(format!("{sign}{integer}"))
    }
}

fn format_dollar_text(number: f64, decimals: i32) -> Result<String, FormulaError> {
    let rounded = round_to_precision(number, decimals, "nearest")?;
    let body = format_fixed_text(rounded.abs(), decimals, false)?;
    if rounded < 0.0 {
        Ok(format!("(${body})"))
    } else {
        Ok(format!("${body}"))
    }
}

fn numbervalue_parse(
    text: &str,
    decimal_sep: char,
    group_sep: char,
) -> Result<Value, FormulaError> {
    if decimal_sep == group_sep {
        return Err(FormulaError::Value);
    }
    let cleaned: String = text
        .chars()
        .filter(|character| !matches!(character, ' ' | '\t' | '\r' | '\n'))
        .collect();
    if cleaned.is_empty() {
        return Ok(Value::Number(0.0));
    }
    let mut percent = 0usize;
    let mut body = cleaned.as_str();
    while body.ends_with('%') {
        percent += 1;
        body = &body[..body.len() - 1];
    }
    if body.is_empty() {
        return Err(FormulaError::Value);
    }
    let (sign, body) = match body.chars().next() {
        Some('+') => (1.0, &body[1..]),
        Some('-') => (-1.0, &body[1..]),
        _ => (1.0, body),
    };
    if body.is_empty() {
        return Err(FormulaError::Value);
    }
    if body.matches(decimal_sep).count() > 1 {
        return Err(FormulaError::Value);
    }
    let raw = if let Some((integer, fraction)) = body.split_once(decimal_sep) {
        if fraction.contains(group_sep) {
            return Err(FormulaError::Value);
        }
        let integer = integer.replace(group_sep, "");
        if integer.is_empty() && fraction.is_empty() {
            return Err(FormulaError::Value);
        }
        if (!integer.is_empty() && !integer.chars().all(|c| c.is_ascii_digit()))
            || (!fraction.is_empty() && !fraction.chars().all(|c| c.is_ascii_digit()))
        {
            return Err(FormulaError::Value);
        }
        format!(
            "{}.{}",
            if integer.is_empty() { "0" } else { &integer },
            fraction
        )
    } else {
        let digits = body.replace(group_sep, "");
        if digits.is_empty() || !digits.chars().all(|c| c.is_ascii_digit()) {
            return Err(FormulaError::Value);
        }
        digits
    };
    let mut value: f64 = raw.parse().map_err(|_| FormulaError::Value)?;
    value *= sign;
    if !value.is_finite() {
        return Err(FormulaError::Num);
    }
    for _ in 0..percent {
        value /= 100.0;
        if !value.is_finite() {
            return Err(FormulaError::Num);
        }
    }
    finite_number(value)
}

fn text_format_forbidden(format_text: &str) -> bool {
    // Mirrors Python `_NUMBER_FORMAT_FORBIDDEN`: section separators, bare
    // scientific `E` (handled by `text_scientific_format` first), condition/
    // color brackets. AM/PM / A/P stay forbidden on number/date/fraction
    // paths; the clock path handles them separately. Brackets stay forbidden
    // here — the elapsed path claims `[h]` / `[mm]` / `[ss]`.
    let upper = format_text.to_ascii_uppercase();
    upper.contains('E')
        || format_text.contains('?')
        || format_text.contains('[')
        || format_text.contains(']')
        || format_text.contains(';')
        || format_text.contains('@')
        || upper.contains("AM/PM")
        || upper.contains("A/P")
}

/// Binary64 value of `10**exp` via decimal rounding, not integer `powi`.
///
/// `f64::powi` can land several ULPs off the correctly rounded power of ten
/// (e.g. `10^57`), which pushes scientific mantissas off half-boundaries and
/// defeats the shared two-ULP snap in `round_to_precision`. Decimal parsing
/// matches Python's `10.0**exp` / `float(f"1e{exp}")`.
fn decimal_pow10(exp: i32) -> f64 {
    format!("1e{exp}")
        .parse()
        .unwrap_or_else(|_| 10f64.powf(f64::from(exp)))
}

fn find_meridiem(format_text: &str) -> Option<(usize, usize, bool)> {
    // Prefer AM/PM over A/P. Returns (start, end, full_ampm).
    let upper = format_text.to_ascii_uppercase();
    if let Some(start) = upper.find("AM/PM") {
        return Some((start, start + "AM/PM".len(), true));
    }
    if let Some(start) = upper.find("A/P") {
        return Some((start, start + "A/P".len(), false));
    }
    None
}

fn time_token_len(lower: &str) -> usize {
    if lower.starts_with("hh") {
        2
    } else if lower.starts_with('h') {
        1
    } else if lower.starts_with("mm") {
        2
    } else if lower.starts_with('m') {
        1
    } else if lower.starts_with("ss") {
        2
    } else if lower.starts_with('s') {
        1
    } else {
        0
    }
}

fn clock_parts_from_serial(serial: f64) -> Result<(u32, u32, u32, u32, bool), FormulaError> {
    if !serial.is_finite() {
        return Err(FormulaError::Num);
    }
    let day = serial.floor();
    let fraction = serial - day;
    let whole = (fraction * 86400.0) as u32;
    // Compare in serial units. Converting 59.5/86400 back to seconds loses
    // one ULP, and subtracting a date can lose more. No tolerance is needed.
    let half = (f64::from(whole) + 0.5) / 86400.0;
    let round_up = if (0.0..=MAX_EXCEL_DATE_SERIAL as f64).contains(&day) {
        serial >= day + half
    } else {
        fraction >= half
    };
    let total_seconds = (whole + u32::from(round_up)) % 86400;
    let hour24 = total_seconds / 3600;
    let minute = (total_seconds % 3600) / 60;
    let second = total_seconds % 60;
    let is_pm = hour24 >= 12;
    let mut hour12 = hour24 % 12;
    if hour12 == 0 {
        hour12 = 12;
    }
    Ok((hour24, hour12, minute, second, is_pm))
}

fn text_time_format(serial: f64, format_text: &str) -> Option<Result<String, FormulaError>> {
    // TEXT clocks: 12-hour with AM/PM or A/P, or 24-hour without meridiem.
    // Meridiem spelling is uppercase (Forge profile matching Microsoft's
    // 1:29 PM overview shape). None when there is no hour token or unrelated
    // codes claim the format.
    let meridiem = find_meridiem(format_text);
    let (use_24h, meridiem_start, meridiem_end, full_ampm) =
        if let Some((start, end, full)) = meridiem {
            let before = &format_text[..start];
            let after = &format_text[end..];
            let remainder = format!("{before}{after}");
            if find_meridiem(&remainder).is_some() || text_format_forbidden(&remainder) {
                return Some(Err(FormulaError::Value));
            }
            (false, start, end, full)
        } else {
            if text_format_forbidden(format_text) {
                return None;
            }
            let mut probe = 0usize;
            let mut has_hour = false;
            let lowercase = format_text.to_ascii_lowercase();
            while probe < format_text.len() {
                let lower = &lowercase[probe..];
                let len = time_token_len(lower);
                if len == 0 {
                    probe += format_text[probe..].chars().next().unwrap().len_utf8();
                    continue;
                }
                if &lower[..len] == "h" || &lower[..len] == "hh" {
                    has_hour = true;
                    break;
                }
                probe += len;
            }
            if !has_hour {
                return None;
            }
            (true, 0usize, 0usize, false)
        };
    let (hour24, hour12, minute, second, is_pm) = match clock_parts_from_serial(serial) {
        Ok(parts) => parts,
        Err(error) => return Some(Err(error)),
    };
    let hour = if use_24h { hour24 } else { hour12 };
    let meridiem_text = if use_24h {
        ""
    } else if full_ampm {
        if is_pm { "PM" } else { "AM" }
    } else if is_pm {
        "P"
    } else {
        "A"
    };
    let mut output = String::new();
    let mut saw_hour = false;
    let lowercase = format_text.to_ascii_lowercase();
    let mut index = 0usize;
    while index < format_text.len() {
        if !use_24h && index == meridiem_start {
            output.push_str(meridiem_text);
            index = meridiem_end;
            continue;
        }
        let rest = &format_text[index..];
        let lower = &lowercase[index..];
        let len = time_token_len(lower);
        if len == 0 {
            let character = rest.chars().next().unwrap();
            if character.is_alphabetic() {
                return Some(Err(FormulaError::Value));
            }
            output.push(character);
            index += character.len_utf8();
            continue;
        }
        let token = &lower[..len];
        match token {
            "hh" => {
                saw_hour = true;
                output.push_str(&format!("{hour:02}"));
            }
            "h" => {
                saw_hour = true;
                output.push_str(&hour.to_string());
            }
            "mm" => output.push_str(&format!("{minute:02}")),
            "m" => output.push_str(&minute.to_string()),
            "ss" => output.push_str(&format!("{second:02}")),
            _ => output.push_str(&second.to_string()),
        }
        index += len;
    }
    if !saw_hour {
        return Some(Err(FormulaError::Value));
    }
    Some(Ok(output))
}

fn find_elapsed_bracket(format_text: &str) -> Option<(usize, usize, &'static str)> {
    // Exactly one `[h]` / `[mm]` / `[ss]` (case-insensitive). None when the
    // string has no brackets so other paths keep ownership.
    if !format_text.contains('[') && !format_text.contains(']') {
        return None;
    }
    let bytes = format_text.as_bytes();
    let mut index = 0usize;
    let mut found: Option<(usize, usize, &'static str)> = None;
    while index < bytes.len() {
        if bytes[index] != b'[' {
            if bytes[index] == b']' {
                return Some((0, 0, "")); // sentinel: malformed / non-elapsed
            }
            index += 1;
            continue;
        }
        let start = index;
        index += 1;
        let content_start = index;
        while index < bytes.len() && bytes[index] != b']' {
            index += 1;
        }
        if index >= bytes.len() {
            return Some((0, 0, ""));
        }
        let content = format_text[content_start..index].to_ascii_lowercase();
        let end = index + 1;
        index = end;
        let unit = match content.as_str() {
            "h" => "h",
            "mm" => "mm",
            "ss" => "ss",
            _ => return Some((0, 0, "")),
        };
        if found.is_some() {
            return Some((0, 0, ""));
        }
        found = Some((start, end, unit));
    }
    Some(found.unwrap_or((0, 0, "")))
}

fn text_elapsed_format(serial: f64, format_text: &str) -> Option<Result<String, FormulaError>> {
    // Elapsed TEXT clocks with [h] / [mm] / [ss]. Claims any bracketed format:
    // one elapsed unit family plus residual mm/ss (or unpadded m/s); colour /
    // condition / locale brackets, fractional seconds, meridiem, section
    // separators, and mixed units return #VALUE!. Full-serial arithmetic
    // (no 24-hour wrap); positive and zero only.
    let (bracket_start, bracket_end, unit) = find_elapsed_bracket(format_text)?;
    if unit.is_empty() {
        return Some(Err(FormulaError::Value));
    }
    if find_meridiem(format_text).is_some()
        || format_text.contains(';')
        || format_text.contains('@')
        || format_text.contains('?')
        || format_text.contains('.')
        || format_text.to_ascii_uppercase().contains('E')
    {
        return Some(Err(FormulaError::Value));
    }
    let before = &format_text[..bracket_start];
    let after = &format_text[bracket_end..];
    let remainder = format!("{before}{after}");
    if remainder
        .to_ascii_lowercase()
        .chars()
        .any(|c| c == 'y' || c == 'd')
    {
        return Some(Err(FormulaError::Value));
    }
    if !serial.is_finite() {
        return Some(Err(FormulaError::Num));
    }
    if serial < 0.0 {
        return Some(Err(FormulaError::Value));
    }
    // Day→second in serial units (same half-second tie rule as
    // `clock_parts_from_serial`). Product half-away on serial*86400 loses
    // exact halves such as 59.5/86400 → 59.4999… and wrongly stays at 59.
    let day = serial.floor();
    // Refuse before i64 conversion when day*86400 cannot fit signed 64-bit
    // (also covers 1E308*86400 overflow that used to escape IFERROR).
    if day.abs() >= (i64::MAX as f64) / 86400.0 {
        return Some(Err(FormulaError::Num));
    }
    let fraction = serial - day;
    let whole = (fraction * 86400.0) as i64;
    let half = (whole as f64 + 0.5) / 86400.0;
    let round_up = if (0.0..=MAX_EXCEL_DATE_SERIAL as f64).contains(&day) {
        serial >= day + half
    } else {
        fraction >= half
    };
    let total_seconds = (day as i64) * 86400 + whole + i64::from(round_up);
    let (hours, minutes, seconds) = match unit {
        "h" => {
            let hours = total_seconds / 3600;
            let rem = total_seconds % 3600;
            (hours, rem / 60, rem % 60)
        }
        "mm" => (0, total_seconds / 60, total_seconds % 60),
        _ => (0, 0, total_seconds),
    };
    let mut output = String::new();
    let lowercase = format_text.to_ascii_lowercase();
    let mut index = 0usize;
    while index < format_text.len() {
        if index == bracket_start {
            match unit {
                "h" => output.push_str(&hours.to_string()),
                "mm" => output.push_str(&minutes.to_string()),
                _ => output.push_str(&seconds.to_string()),
            }
            index = bracket_end;
            continue;
        }
        let rest = &format_text[index..];
        let lower = &lowercase[index..];
        let len = time_token_len(lower);
        if len == 0 {
            let character = rest.chars().next().unwrap();
            if character.is_alphabetic() {
                return Some(Err(FormulaError::Value));
            }
            output.push(character);
            index += character.len_utf8();
            continue;
        }
        let token = &lower[..len];
        match token {
            "h" | "hh" => return Some(Err(FormulaError::Value)),
            "mm" | "m" => {
                if unit != "h" {
                    return Some(Err(FormulaError::Value));
                }
                if token == "mm" {
                    output.push_str(&format!("{minutes:02}"));
                } else {
                    output.push_str(&minutes.to_string());
                }
            }
            "ss" | "s" => {
                if unit == "ss" {
                    return Some(Err(FormulaError::Value));
                }
                if token == "ss" {
                    output.push_str(&format!("{seconds:02}"));
                } else {
                    output.push_str(&seconds.to_string());
                }
            }
            _ => return Some(Err(FormulaError::Value)),
        }
        index += len;
    }
    Some(Ok(output))
}

/// Parse a bounded scientific TEXT format (`0.00E+00`, `##0.0E+0`, …).
///
/// Returns `None` when the string is not scientific so other paths can refuse.
fn parse_scientific_format(format_text: &str) -> Option<(&str, char, char, usize)> {
    // mantissa [Ee] [+-] 0+
    let e_pos = format_text.find(['E', 'e'])?;
    let mantissa_pat = &format_text[..e_pos];
    let e_letter = format_text[e_pos..].chars().next()?;
    let after_e = &format_text[e_pos + e_letter.len_utf8()..];
    let sign_char = after_e.chars().next()?;
    if sign_char != '+' && sign_char != '-' {
        return None;
    }
    let exp_zeros = &after_e[sign_char.len_utf8()..];
    if exp_zeros.is_empty() || !exp_zeros.chars().all(|c| c == '0') {
        return None;
    }
    if mantissa_pat.is_empty() {
        return None;
    }
    let integer_pat = match mantissa_pat.split_once('.') {
        Some((integer, fraction)) => {
            if integer.is_empty()
                || integer.chars().any(|c| !matches!(c, '0' | '#'))
                || fraction.chars().any(|c| !matches!(c, '0' | '#'))
            {
                return None;
            }
            integer
        }
        None => {
            if mantissa_pat.chars().any(|c| !matches!(c, '0' | '#')) {
                return None;
            }
            mantissa_pat
        }
    };
    if integer_pat.is_empty() {
        return None;
    }
    Some((mantissa_pat, e_letter, sign_char, exp_zeros.len()))
}

fn text_scientific_format(number: f64, format_text: &str) -> Option<Result<String, FormulaError>> {
    let (mantissa_pat, e_letter, sign_char, exp_width) = parse_scientific_format(format_text)?;
    let (integer_pat, fraction_pat) = match mantissa_pat.split_once('.') {
        Some((integer, fraction)) => (integer, Some(fraction)),
        None => (mantissa_pat, None),
    };
    let group_size = integer_pat.chars().count();
    let decimals = fraction_pat
        .map(|pattern| pattern.len() as i32)
        .unwrap_or(0);
    let always_sign = sign_char == '+';
    // 10^group_size must stay finite in binary64 for the post-round carry
    // check (10^308 is finite; 10^309 overflows to infinity). Refuse
    // oversized groups with #NUM! so IFERROR can catch them.
    if group_size > 308 {
        return Some(Err(FormulaError::Num));
    }
    let sign = if number < 0.0 { "-" } else { "" };
    let magnitude = number.abs();
    let (mut exponent, mantissa_value) = if magnitude == 0.0 {
        (0i32, 0.0)
    } else {
        // Prefer magnitude / 10^raw_exp when that scale is a finite normal
        // so decimal rounding boundaries stay exact (e.g. 10050 → 1.005).
        // When the scale is zero, non-finite, or subnormal (precision-
        // depleted), use 10^(log10 - floor(log10)) instead — dividing by a
        // subnormal power of ten can distort the mantissa (e.g. 1E-322).
        let log10 = magnitude.log10();
        if !log10.is_finite() {
            return Some(Err(FormulaError::Num));
        }
        let mut raw_exp = (log10 + 1e-12).floor() as i32;
        let scale = decimal_pow10(raw_exp);
        let mut mantissa_value = if scale.is_finite() && scale >= f64::MIN_POSITIVE {
            magnitude / scale
        } else {
            10f64.powf(log10 - f64::from(raw_exp))
        };
        if mantissa_value >= 10.0 {
            mantissa_value /= 10.0;
            raw_exp += 1;
        } else if mantissa_value < 1.0 {
            mantissa_value *= 10.0;
            raw_exp -= 1;
        }
        let group = group_size as i32;
        let shift = raw_exp.rem_euclid(group);
        let exponent = raw_exp - shift;
        if shift != 0 {
            let factor = decimal_pow10(shift);
            if !factor.is_finite() {
                return Some(Err(FormulaError::Num));
            }
            mantissa_value *= factor;
        }
        if !mantissa_value.is_finite() || mantissa_value == 0.0 {
            return Some(Err(FormulaError::Num));
        }
        (exponent, mantissa_value)
    };
    let rounded = match round_to_precision(mantissa_value, decimals, "nearest") {
        Ok(value) => value.abs(),
        Err(error) => return Some(Err(error)),
    };
    let mut mantissa_value = rounded;
    let limit = decimal_pow10(group_size as i32);
    if !limit.is_finite() {
        return Some(Err(FormulaError::Num));
    }
    if mantissa_value >= limit {
        mantissa_value /= limit;
        exponent += group_size as i32;
    }
    let (mut integer, fraction) = if decimals > 0 {
        let body = format!("{:.*}", decimals as usize, mantissa_value);
        let (integer, fraction) = body.split_once('.').unwrap();
        (integer.to_string(), Some(fraction.to_string()))
    } else {
        (
            if mantissa_value == 0.0 {
                "0".to_string()
            } else {
                unsigned_integer_digits(mantissa_value)
            },
            None,
        )
    };
    let min_digits = integer_pat.chars().filter(|c| *c == '0').count();
    if integer.len() < min_digits {
        integer = format!("{integer:0>min_digits$}");
    }
    if integer_pat.chars().all(|c| c == '#') && integer == "0" {
        integer.clear();
    }
    let formatted = if let Some(fraction) = fraction {
        if let Some(pattern) = fraction_pat {
            let trimmed = trim_fraction_digits(&fraction, pattern);
            if trimmed.is_empty() {
                integer
            } else {
                format!("{integer}.{trimmed}")
            }
        } else {
            integer
        }
    } else {
        integer
    };
    let exp_digits = format!("{:0>width$}", exponent.unsigned_abs(), width = exp_width);
    let exp_text = if exponent < 0 {
        format!("-{exp_digits}")
    } else if always_sign {
        format!("+{exp_digits}")
    } else {
        exp_digits
    };
    Some(Ok(format!("{sign}{formatted}{e_letter}{exp_text}")))
}

fn text_fraction_format_forbidden(format_text: &str) -> bool {
    // Like the number forbidden set, but `?` is a fraction digit placeholder and
    // `/` is required, so `.` / `%` stay refused here.
    let upper = format_text.to_ascii_uppercase();
    upper.contains('E')
        || format_text.contains('.')
        || format_text.contains('[')
        || format_text.contains(']')
        || format_text.contains(';')
        || format_text.contains('@')
        || format_text.contains('%')
        || upper.contains("AM/PM")
        || upper.contains("A/P")
}

const MONTH_ABBREV: [&str; 12] = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];
const MONTH_FULL: [&str; 12] = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
];
const WEEKDAY_ABBREV: [&str; 7] = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const WEEKDAY_FULL: [&str; 7] = [
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
];

fn trim_fraction_digits(fraction: &str, pattern: &str) -> String {
    let mut digits: Vec<char> = fraction.chars().collect();
    let pattern_chars: Vec<char> = pattern.chars().collect();
    while !digits.is_empty() {
        let index = digits.len() - 1;
        if digits[index] == '0' && pattern_chars.get(index) == Some(&'#') {
            digits.pop();
        } else {
            break;
        }
    }
    digits.into_iter().collect()
}

fn format_fraction_field(value: i64, pattern: &str) -> String {
    let text = value.to_string();
    let width = pattern.chars().count();
    if text.len() >= width {
        return text;
    }
    if pattern.contains('0') {
        return format!("{text:0>width$}");
    }
    if pattern.contains('?') {
        return format!("{text:>width$}");
    }
    text
}

fn gcd_i64(mut a: i64, mut b: i64) -> i64 {
    while b != 0 {
        let rest = a % b;
        a = b;
        b = rest;
    }
    a.abs().max(1)
}

/// Best reduced fraction for `fractional` in `[0, 1)` with denominator ≤ `max_den`.
///
/// Independent arithmetic: minimize absolute error, then prefer the smaller
/// denominator on ties — the same selection Microsoft's `# ?/?` examples use
/// for 4.34 → 4 1/3.
fn best_fraction(fractional: f64, max_den: i64) -> (i64, i64) {
    if fractional == 0.0 || max_den < 1 {
        return (0, 1);
    }
    let mut best_n = 0i64;
    let mut best_d = 1i64;
    let mut best_err = fractional;
    for denominator in 1..=max_den {
        let numerator = (fractional * denominator as f64).round() as i64;
        if !(0..=denominator).contains(&numerator) {
            continue;
        }
        let err = (fractional - (numerator as f64 / denominator as f64)).abs();
        if err < best_err - 1e-15 || ((err - best_err).abs() <= 1e-15 && denominator < best_d) {
            best_err = err;
            best_n = numerator;
            best_d = denominator;
        }
    }
    let divisor = gcd_i64(best_n, best_d);
    (best_n / divisor, best_d / divisor)
}

fn date_token_len(lower: &str) -> usize {
    if lower.starts_with("yyyy") {
        4
    } else if lower.starts_with("yyy") {
        3
    } else if lower.starts_with("yy") {
        2
    } else if lower.starts_with('y') {
        1
    } else if lower.starts_with("mmmmm") {
        5
    } else if lower.starts_with("mmmm") {
        4
    } else if lower.starts_with("mmm") {
        3
    } else if lower.starts_with("mm") {
        2
    } else if lower.starts_with('m') {
        1
    } else if lower.starts_with("dddd") {
        4
    } else if lower.starts_with("ddd") {
        3
    } else if lower.starts_with("dd") {
        2
    } else if lower.starts_with('d') {
        1
    } else {
        0
    }
}

fn text_fraction_format(number: f64, format_text: &str) -> Option<Result<String, FormulaError>> {
    if !format_text.contains('/') || text_fraction_format_forbidden(format_text) {
        return None;
    }
    if format_text.matches('/').count() != 1 {
        return None;
    }
    let (left, right) = format_text.split_once('/')?;
    if right.is_empty() || right.chars().any(|c| !matches!(c, '0' | '#' | '?')) {
        return None;
    }
    let mut num_start = left.len();
    while num_start > 0 {
        let previous = left[..num_start].chars().next_back().unwrap();
        if matches!(previous, '0' | '#' | '?') {
            num_start -= previous.len_utf8();
        } else {
            break;
        }
    }
    let numerator_pat = &left[num_start..];
    if numerator_pat.is_empty() {
        return None;
    }
    let mut head = &left[..num_start];
    let mut spacer = "";
    if let Some(rest) = head.strip_suffix(' ') {
        spacer = " ";
        head = rest;
    }
    let mut prefix = String::new();
    let mut suffix = String::new();
    if let Some(rest) = head.strip_prefix('$') {
        prefix.push('$');
        head = rest;
    }
    if let Some(rest) = head.strip_suffix('$') {
        suffix.push('$');
        head = rest;
    }
    let integer_pat_raw = head;
    if integer_pat_raw
        .chars()
        .any(|c| !matches!(c, '0' | '#' | ','))
    {
        return None;
    }
    let use_commas = integer_pat_raw.contains(',');
    let integer_pat = integer_pat_raw.replace(',', "");
    if integer_pat.chars().any(|c| !matches!(c, '0' | '#')) {
        return None;
    }
    let max_denominator = 10i64.pow(right.chars().count() as u32) - 1;
    if max_denominator < 1 {
        return Some(Err(FormulaError::Value));
    }
    let sign = if number < 0.0 { "-" } else { "" };
    let magnitude = number.abs();
    // Keep the whole part as f64 text (unsigned_integer_digits), never i64 —
    // magnitudes above signed 64-bit must not saturate (same rule as TEXT/FIXED).
    let mut whole = magnitude.trunc();
    let fractional = magnitude - whole;
    let (mut numerator, mut denominator) = if fractional == 0.0 {
        (0, 1)
    } else {
        best_fraction(fractional, max_denominator)
    };
    if numerator == denominator {
        // Carry is only reachable when magnitude has a fractional part, so
        // whole is below the binary64 integer-ulps boundary and +1 is exact.
        whole += 1.0;
        numerator = 0;
        denominator = 1;
    }
    let (integer, spacer) = if integer_pat.is_empty() {
        (String::new(), "")
    } else {
        let mut integer = unsigned_integer_digits(whole);
        let min_digits = integer_pat.chars().filter(|c| *c == '0').count();
        if integer.len() < min_digits {
            integer = format!("{integer:0>min_digits$}");
        }
        if integer_pat.chars().all(|c| c == '#') && integer == "0" {
            integer.clear();
        }
        if use_commas && !integer.is_empty() {
            integer = commas_integer(&integer);
        }
        (integer, spacer)
    };
    let body = if numerator == 0 && !integer.is_empty() {
        integer
    } else {
        let num_text = format_fraction_field(numerator, numerator_pat);
        let den_text = format_fraction_field(denominator, right);
        format!("{integer}{spacer}{num_text}/{den_text}")
    };
    Some(Ok(format!("{sign}{prefix}{body}{suffix}")))
}

fn text_number_format(number: f64, format_text: &str) -> Result<String, FormulaError> {
    if text_format_forbidden(format_text) {
        return Err(FormulaError::Value);
    }
    let percent = format_text.ends_with('%');
    let mut core = if percent {
        &format_text[..format_text.len() - 1]
    } else {
        format_text
    };
    let mut prefix = String::new();
    let mut suffix = String::new();
    if let Some(rest) = core.strip_prefix('$') {
        prefix.push('$');
        core = rest;
    }
    if let Some(rest) = core.strip_suffix('$') {
        suffix.push('$');
        core = rest;
    }
    if core.is_empty() {
        return Err(FormulaError::Value);
    }
    let mut scale = 0usize;
    while core.ends_with(',') {
        scale += 1;
        core = &core[..core.len() - 1];
    }
    let (integer_pat_raw, fraction_pat) = match core.split_once('.') {
        Some((integer, fraction)) => (integer, Some(fraction)),
        None => (core, None),
    };
    if integer_pat_raw
        .chars()
        .any(|c| !matches!(c, '0' | '#' | ','))
    {
        return Err(FormulaError::Value);
    }
    if fraction_pat.is_some_and(|fraction| fraction.chars().any(|c| !matches!(c, '0' | '#'))) {
        return Err(FormulaError::Value);
    }
    let use_commas = integer_pat_raw.contains(',');
    let integer_pat = integer_pat_raw.replace(',', "");
    if integer_pat.is_empty() || integer_pat.chars().any(|c| !matches!(c, '0' | '#')) {
        return Err(FormulaError::Value);
    }
    let decimals = fraction_pat
        .map(|pattern| pattern.len() as i32)
        .unwrap_or(0);
    let mut value = if percent { number * 100.0 } else { number };
    for _ in 0..scale {
        value /= 1000.0;
    }
    let rounded = round_to_precision(value, decimals, "nearest")?;
    let sign = if rounded < 0.0 { "-" } else { "" };
    let magnitude = rounded.abs();
    let (mut integer, fraction) = if decimals > 0 {
        let body = format!("{:.*}", decimals as usize, magnitude);
        let (integer, fraction) = body.split_once('.').unwrap();
        (integer.to_string(), Some(fraction.to_string()))
    } else {
        (unsigned_integer_digits(magnitude), None)
    };
    let min_digits = integer_pat.chars().filter(|c| *c == '0').count();
    if integer.len() < min_digits {
        integer = format!("{integer:0>min_digits$}");
    }
    if integer_pat.chars().all(|c| c == '#') && integer == "0" {
        integer.clear();
    }
    if use_commas && !integer.is_empty() {
        integer = commas_integer(&integer);
    }
    let mut formatted = if let Some(fraction) = fraction {
        if let Some(pattern) = fraction_pat {
            let trimmed = trim_fraction_digits(&fraction, pattern);
            if trimmed.is_empty() {
                integer
            } else {
                format!("{integer}.{trimmed}")
            }
        } else {
            integer
        }
    } else {
        integer
    };
    if percent {
        formatted.push('%');
    }
    Ok(format!("{sign}{prefix}{formatted}{suffix}"))
}

fn text_date_format(serial: f64, format_text: &str) -> Result<String, FormulaError> {
    if text_format_forbidden(format_text) {
        return Err(FormulaError::Value);
    }
    let (year, month, day) = excel_serial_ymd(serial)?;
    let serial_day = serial.floor() as i64;
    let weekday = excel_weekday_sunday_zero(serial_day) as usize;
    let mut output = String::new();
    let mut index = 0usize;
    while index < format_text.len() {
        let rest = &format_text[index..];
        let lower = rest.to_ascii_lowercase();
        let len = date_token_len(&lower);
        if len == 0 {
            let character = rest.chars().next().unwrap();
            if character.is_ascii_alphabetic() {
                return Err(FormulaError::Value);
            }
            output.push(character);
            index += character.len_utf8();
            continue;
        }
        let token = &lower[..len];
        match token {
            "yyyy" | "yyy" => output.push_str(&format!("{year:04}")),
            "yy" | "y" => output.push_str(&format!("{year:04}")[2..]),
            "mmmmm" => output.push_str(&MONTH_ABBREV[(month as usize) - 1][..1]),
            "mmmm" => output.push_str(MONTH_FULL[(month as usize) - 1]),
            "mmm" => output.push_str(MONTH_ABBREV[(month as usize) - 1]),
            "mm" => output.push_str(&format!("{month:02}")),
            "m" => output.push_str(&month.to_string()),
            "dddd" => output.push_str(WEEKDAY_FULL[weekday]),
            "ddd" => output.push_str(WEEKDAY_ABBREV[weekday]),
            "dd" => output.push_str(&format!("{day:02}")),
            _ => output.push_str(&day.to_string()),
        }
        index += len;
    }
    Ok(output)
}

fn text_format_value(value: &Value, format_text: &str) -> Result<String, FormulaError> {
    let number = match value {
        Value::Bool(flag) => {
            if *flag {
                1.0
            } else {
                0.0
            }
        }
        Value::Blank => 0.0,
        Value::Number(number) => *number,
        Value::Text(_) => match value_of(value)? {
            Value::Number(number) => number,
            _ => return Err(FormulaError::Value),
        },
        Value::Error(error) => return Err(error.clone()),
    };
    if let Some(elapsed) = text_elapsed_format(number, format_text) {
        return elapsed;
    }
    if let Some(clock) = text_time_format(number, format_text) {
        return clock;
    }
    let mut stripped = String::new();
    let mut cursor = format_text;
    let mut saw_date_token = false;
    while !cursor.is_empty() {
        let lower = cursor.to_ascii_lowercase();
        let len = date_token_len(&lower);
        if len > 0 {
            saw_date_token = true;
            cursor = &cursor[len..];
            continue;
        }
        let character = cursor.chars().next().unwrap();
        stripped.push(character);
        cursor = &cursor[character.len_utf8()..];
    }
    if saw_date_token && stripped.chars().all(|c| !c.is_ascii_alphabetic()) {
        return text_date_format(number, format_text);
    }
    if let Some(scientific) = text_scientific_format(number, format_text) {
        return scientific;
    }
    if let Some(fraction) = text_fraction_format(number, format_text) {
        return fraction;
    }
    text_number_format(number, format_text)
}

/// FIXED, DOLLAR, NUMBERVALUE, TEXT and VALUETOTEXT.
#[inline(never)]
pub(super) fn text_format_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let (min, max) = match name {
        "FIXED" => (1, 3),
        "DOLLAR" => (1, 2),
        "NUMBERVALUE" => (1, 3),
        "TEXT" => (2, 2),
        "VALUETOTEXT" => (1, 2),
        _ => unreachable!("text_format_call name is a ledger text-format function"),
    };
    arity(name, args, min, max)?;
    if name == "VALUETOTEXT" {
        return valuetotext_call(args, env);
    }
    if args
        .iter()
        .any(|argument| matches!(argument, Expr::Missing))
    {
        return Err(FormulaError::Value);
    }
    match name {
        "TEXT" => {
            let values = scalar_arguments(args, env)?;
            let format_text = to_text(&values[1])?;
            bounded_text(text_format_value(&values[0], &format_text)?)
        }
        "NUMBERVALUE" => {
            let values = scalar_arguments(args, env)?;
            let text = to_text(&values[0])?;
            let mut decimal_sep = '.';
            let mut group_sep = ',';
            if values.len() >= 2 {
                let sep = to_text(&values[1])?;
                decimal_sep = sep.chars().next().ok_or(FormulaError::Value)?;
            }
            if values.len() >= 3 {
                let sep = to_text(&values[2])?;
                group_sep = sep.chars().next().ok_or(FormulaError::Value)?;
            }
            numbervalue_parse(&text, decimal_sep, group_sep)
        }
        "DOLLAR" | "FIXED" => {
            let number = to_number(&eval_scalar(&args[0], env)?)?;
            let decimals = if args.len() >= 2 {
                decimal_digits(&eval_scalar(&args[1], env)?)?
            } else {
                2
            };
            if name == "DOLLAR" {
                return bounded_text(format_dollar_text(number, decimals)?);
            }
            let no_commas = if args.len() >= 3 {
                match eval_scalar(&args[2], env)? {
                    Value::Bool(flag) => flag,
                    Value::Number(number) => number != 0.0,
                    Value::Blank => false,
                    Value::Text(text) if text.is_empty() => false,
                    Value::Error(error) => return Err(error),
                    _ => return Err(FormulaError::Value),
                }
            } else {
                false
            };
            bounded_text(format_fixed_text(number, decimals, no_commas)?)
        }
        _ => unreachable!("text_format_call name is a ledger text-format function"),
    }
}

fn valuetotext_render(value: &Value, strict: bool) -> Result<String, FormulaError> {
    match value {
        Value::Error(error) => Ok(error.excel_code().unwrap_or("#VALUE!").to_string()),
        Value::Blank => Ok(String::new()),
        Value::Bool(flag) => Ok(if *flag { "TRUE" } else { "FALSE" }.into()),
        Value::Text(text) => Ok(if strict {
            format!("\"{}\"", text.replace('"', "\"\""))
        } else {
            text.clone()
        }),
        Value::Number(number) => {
            if !number.is_finite() {
                return Err(FormulaError::Num);
            }
            Ok(excel_general_number(*number))
        }
    }
}

fn valuetotext_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    // Microsoft examples render error cells as their error text.
    let value = match argument(&args[0], env)? {
        CalcValue::Scalar(v) | CalcValue::Referenced(v) => v,
        CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
    };
    let mut format_mode = 0_i64;
    if args.len() >= 2 && !matches!(&args[1], Expr::Missing) {
        let mode = to_number(&eval_scalar(&args[1], env)?)?;
        let truncated = mode.trunc() as i64;
        if truncated != 0 && truncated != 1 {
            return Err(FormulaError::Value);
        }
        format_mode = truncated;
    }
    bounded_text(valuetotext_render(&value, format_mode == 1)?)
}

/// Dynamic-array shaping: TRANSPOSE, TOCOL, TOROW, HSTACK, VSTACK, CHOOSE*,
/// TAKE, DROP, EXPAND, WRAPCOLS, WRAPROWS, SORTBY and TRIMRANGE.
/// Twin of Python `_array_shaping_call`.
fn blank_to_zero(value: Value) -> Value {
    match value {
        Value::Blank => Value::Number(0.0),
        other => other,
    }
}

fn shaping_count(value: Option<&Value>, name: &str) -> Result<Option<i64>, FormulaError> {
    let Some(value) = value else {
        return Ok(None);
    };
    propagate_value_error(value)?;
    let number = to_number(value)?;
    if !number.is_finite() {
        return Err(FormulaError::Num);
    }
    let _ = name;
    Ok(Some(number.trunc() as i64))
}

fn resolve_axis_index(index: i64, length: usize) -> Result<usize, FormulaError> {
    if index == 0 || index.unsigned_abs() as usize > length {
        return Err(FormulaError::Value);
    }
    if index > 0 {
        Ok((index - 1) as usize)
    } else {
        Ok(length - (-index as usize))
    }
}

fn finish_array(rows: Vec<Vec<Value>>) -> Result<CalcValue, FormulaError> {
    validate_finite_array_numbers(&rows)?;
    ArrayValue::new(rows).map(CalcValue::Array)
}

fn take_drop_slice(
    matrix: &[Vec<Value>],
    rows: Option<i64>,
    columns: Option<i64>,
    dropping: bool,
) -> Result<CalcValue, FormulaError> {
    let height = matrix.len();
    let width = matrix.first().map_or(0, Vec::len);
    if rows.is_none() && columns.is_none() {
        return Err(FormulaError::Value);
    }

    let axis = |count: Option<i64>, size: usize| -> Result<(usize, usize), FormulaError> {
        let Some(count) = count else {
            return Ok((0, size));
        };
        if !dropping && count == 0 {
            return Err(FormulaError::Calc);
        }
        if dropping && count == 0 {
            // DROP(array, 0) keeps the axis; Microsoft's DROP page copies TAKE's
            // "0 → #CALC!" wording. Keep-all matches the verb (profile).
            return Ok((0, size));
        }
        let mut count = count;
        if count.unsigned_abs() as usize >= size {
            if dropping {
                return Err(FormulaError::Calc);
            }
            count = if count > 0 {
                size as i64
            } else {
                -(size as i64)
            };
        }
        if dropping {
            if count > 0 {
                Ok((count as usize, size))
            } else {
                Ok((0, size - (-count as usize)))
            }
        } else if count > 0 {
            Ok((0, count as usize))
        } else {
            Ok((size - (-count as usize), size))
        }
    };

    let (row_start, row_end) = axis(rows, height)?;
    let (col_start, col_end) = axis(columns, width)?;
    if row_start >= row_end || col_start >= col_end {
        return Err(FormulaError::Calc);
    }
    let result = matrix[row_start..row_end]
        .iter()
        .map(|row| row[col_start..col_end].to_vec())
        .collect();
    finish_array(result)
}

fn stack_arrays(matrices: &[Vec<Vec<Value>>], horizontal: bool) -> Result<CalcValue, FormulaError> {
    if matrices.is_empty() {
        return Err(FormulaError::Value);
    }
    let na = Value::Error(FormulaError::NA);
    if horizontal {
        let height = matrices.iter().map(Vec::len).max().unwrap_or(0);
        let width = matrices
            .iter()
            .map(|matrix| matrix.first().map_or(0, Vec::len))
            .sum::<usize>();
        check_array_elements(height, width)?;
        let mut rows = vec![vec![na.clone(); width]; height];
        let mut col_offset = 0usize;
        for matrix in matrices {
            let block_h = matrix.len();
            let block_w = matrix.first().map_or(0, Vec::len);
            for row in 0..block_h {
                for col in 0..block_w {
                    rows[row][col_offset + col] = blank_to_zero(matrix[row][col].clone());
                }
            }
            col_offset += block_w;
        }
        return finish_array(rows);
    }

    let width = matrices
        .iter()
        .map(|matrix| matrix.first().map_or(0, Vec::len))
        .max()
        .unwrap_or(0);
    let height = matrices.iter().map(Vec::len).sum::<usize>();
    check_array_elements(height, width)?;
    let mut rows = Vec::with_capacity(height);
    for matrix in matrices {
        let block_w = matrix.first().map_or(0, Vec::len);
        for row in matrix {
            let mut out: Vec<Value> = row.iter().cloned().map(blank_to_zero).collect();
            if block_w < width {
                out.extend(std::iter::repeat_n(na.clone(), width - block_w));
            }
            rows.push(out);
        }
    }
    finish_array(rows)
}

fn flatten_scan(
    matrix: &[Vec<Value>],
    ignore: i64,
    by_column: bool,
    as_row: bool,
) -> Result<CalcValue, FormulaError> {
    let width = matrix.first().map_or(0, Vec::len);
    let mut values = Vec::new();
    let push = |values: &mut Vec<Value>, value: Value| {
        let blank = matches!(value, Value::Blank);
        let error = matches!(value, Value::Error(_));
        if (ignore == 1 || ignore == 3) && blank {
            return;
        }
        if (ignore == 2 || ignore == 3) && error {
            return;
        }
        values.push(blank_to_zero(value));
    };
    if by_column {
        for col in 0..width {
            for row in matrix {
                push(&mut values, row[col].clone());
            }
        }
    } else {
        for row in matrix {
            for value in row {
                push(&mut values, value.clone());
            }
        }
    }
    if values.is_empty() {
        return Err(FormulaError::Calc);
    }
    check_array_elements(
        if as_row { 1 } else { values.len() },
        if as_row { values.len() } else { 1 },
    )?;
    if as_row {
        finish_array(vec![values])
    } else {
        finish_array(values.into_iter().map(|value| vec![value]).collect())
    }
}

fn choose_axes(
    matrix: &[Vec<Value>],
    indices: &[i64],
    by_column: bool,
) -> Result<CalcValue, FormulaError> {
    let height = matrix.len();
    let width = matrix.first().map_or(0, Vec::len);
    let length = if by_column { width } else { height };
    let mut resolved = Vec::with_capacity(indices.len());
    for index in indices {
        resolved.push(resolve_axis_index(*index, length)?);
    }
    if by_column {
        let result = matrix
            .iter()
            .map(|row| resolved.iter().map(|index| row[*index].clone()).collect())
            .collect();
        finish_array(result)
    } else {
        let result = resolved
            .into_iter()
            .map(|index| matrix[index].clone())
            .collect();
        finish_array(result)
    }
}

fn optional_scalar_arg(
    args: &[Expr],
    index: usize,
    env: &Environment<'_>,
) -> Result<Option<Value>, FormulaError> {
    match args.get(index) {
        None | Some(Expr::Missing) => Ok(None),
        Some(expression) => match eval(expression, env)? {
            CalcValue::Scalar(value) | CalcValue::Referenced(value) => Ok(Some(value)),
            CalcValue::Range(_) | CalcValue::Array(_) => Err(FormulaError::Value),
        },
    }
}

/// EXPAND pad_with: Excel-code evaluation errors become pad *values* (like
/// `NA()` / `#N/A` / an error cell). Twin of Python keeping `ErrorValue` pad
/// content. Rows/columns still use [`optional_scalar_arg`] and propagate.
fn optional_expand_pad_arg(
    args: &[Expr],
    index: usize,
    env: &Environment<'_>,
) -> Result<Option<Value>, FormulaError> {
    match args.get(index) {
        None | Some(Expr::Missing) => Ok(None),
        Some(expression) => match eval(expression, env) {
            Ok(CalcValue::Scalar(value) | CalcValue::Referenced(value)) => Ok(Some(value)),
            Ok(CalcValue::Range(_) | CalcValue::Array(_)) => Err(FormulaError::Value),
            Err(error) if error.excel_code().is_some() => Ok(Some(Value::Error(error))),
            Err(error) => Err(error),
        },
    }
}

#[inline(never)]
pub(super) fn array_shaping_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<CalcValue, FormulaError> {
    match name {
        "TRANSPOSE" => {
            arity(name, args, 1, 1)?;
            let source = eval(&args[0], env)?;
            if let CalcValue::Scalar(Value::Error(error)) = &source {
                return Err(error.clone());
            }
            let matrix = calc_value_matrix(source);
            let height = matrix.len();
            let width = matrix.first().map_or(0, Vec::len);
            let mut transposed = vec![Vec::with_capacity(height); width];
            for row in matrix {
                for (col_index, value) in row.into_iter().enumerate() {
                    transposed[col_index].push(value);
                }
            }
            finish_array(transposed)
        }
        "HSTACK" | "VSTACK" => {
            if args.is_empty() || args.len() > 254 {
                return Err(FormulaError::Value);
            }
            let mut matrices = Vec::with_capacity(args.len());
            for expression in args {
                if matches!(expression, Expr::Missing) {
                    return Err(FormulaError::Value);
                }
                let value = eval(expression, env)?;
                if let CalcValue::Scalar(Value::Error(error)) = &value {
                    return Err(error.clone());
                }
                matrices.push(calc_value_matrix(value));
            }
            stack_arrays(&matrices, name == "HSTACK")
        }
        "TOCOL" | "TOROW" => {
            arity(name, args, 1, 3)?;
            let source = eval(&args[0], env)?;
            if let CalcValue::Scalar(Value::Error(error)) = &source {
                return Err(error.clone());
            }
            let matrix = calc_value_matrix(source);
            let ignore_value = optional_scalar_arg(args, 1, env)?;
            let scan_value = optional_scalar_arg(args, 2, env)?;
            let ignore = match ignore_value {
                None => 0,
                Some(value) => {
                    propagate_value_error(&value)?;
                    let number = to_number(&value)?;
                    if !number.is_finite() || number.fract() != 0.0 {
                        return Err(FormulaError::Value);
                    }
                    let ignore = number as i64;
                    if !matches!(ignore, 0..=3) {
                        return Err(FormulaError::Value);
                    }
                    ignore
                }
            };
            let by_column = match scan_value {
                None => false,
                Some(value) => truthy(&value)?,
            };
            flatten_scan(&matrix, ignore, by_column, name == "TOROW")
        }
        "CHOOSECOLS" | "CHOOSEROWS" => {
            if args.len() < 2 || args.len() > 254 {
                return Err(FormulaError::Value);
            }
            let source = eval(&args[0], env)?;
            if let CalcValue::Scalar(Value::Error(error)) = &source {
                return Err(error.clone());
            }
            let matrix = calc_value_matrix(source);
            let mut indices = Vec::with_capacity(args.len() - 1);
            for expression in &args[1..] {
                if matches!(expression, Expr::Missing) {
                    return Err(FormulaError::Value);
                }
                match eval(expression, env)? {
                    CalcValue::Scalar(value) | CalcValue::Referenced(value) => {
                        propagate_value_error(&value)?;
                        let number = to_number(&value)?;
                        if !number.is_finite() || number.fract() != 0.0 {
                            return Err(FormulaError::Value);
                        }
                        indices.push(number as i64);
                    }
                    CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
                }
            }
            choose_axes(&matrix, &indices, name == "CHOOSECOLS")
        }
        "TAKE" | "DROP" => {
            arity(name, args, 2, 3)?;
            let source = eval(&args[0], env)?;
            if let CalcValue::Scalar(Value::Error(error)) = &source {
                return Err(error.clone());
            }
            let matrix = calc_value_matrix(source);
            let rows_value = optional_scalar_arg(args, 1, env)?;
            let columns_value = optional_scalar_arg(args, 2, env)?;
            let rows = shaping_count(rows_value.as_ref(), name)?;
            let columns = shaping_count(columns_value.as_ref(), name)?;
            take_drop_slice(&matrix, rows, columns, name == "DROP")
        }
        "EXPAND" => {
            arity(name, args, 2, 4)?;
            let source = eval(&args[0], env)?;
            if let CalcValue::Scalar(Value::Error(error)) = &source {
                return Err(error.clone());
            }
            let matrix = calc_value_matrix(source);
            let height = matrix.len();
            let width = matrix.first().map_or(0, Vec::len);
            let rows_value = optional_scalar_arg(args, 1, env)?;
            let columns_value = optional_scalar_arg(args, 2, env)?;
            let pad_value = optional_expand_pad_arg(args, 3, env)?;
            let rows = shaping_count(rows_value.as_ref(), name)?.unwrap_or(height as i64);
            let columns = shaping_count(columns_value.as_ref(), name)?.unwrap_or(width as i64);
            if rows < height as i64 || columns < width as i64 {
                return Err(FormulaError::Value);
            }
            if rows <= 0 || columns <= 0 {
                return Err(FormulaError::Value);
            }
            let rows = rows as usize;
            let columns = columns as usize;
            check_array_elements(rows, columns)?;
            let pad = match pad_value {
                None => Value::Error(FormulaError::NA),
                Some(value) => value,
            };
            let mut result = Vec::with_capacity(rows);
            for row_idx in 0..rows {
                let mut out = Vec::with_capacity(columns);
                for col in 0..columns {
                    match matrix.get(row_idx).and_then(|row| row.get(col)) {
                        Some(value) => out.push(value.clone()),
                        None => out.push(pad.clone()),
                    }
                }
                result.push(out);
            }
            finish_array(result)
        }
        "WRAPCOLS" | "WRAPROWS" => {
            arity(name, args, 2, 3)?;
            let source = eval(&args[0], env)?;
            if let CalcValue::Scalar(Value::Error(error)) = &source {
                return Err(error.clone());
            }
            let matrix = calc_value_matrix(source);
            let height = matrix.len();
            let width = matrix.first().map_or(0, Vec::len);
            if height != 1 && width != 1 {
                return Err(FormulaError::Value);
            }
            let wrap_value = match eval(&args[1], env)? {
                CalcValue::Scalar(value) | CalcValue::Referenced(value) => value,
                CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
            };
            propagate_value_error(&wrap_value)?;
            let wrap_number = to_number(&wrap_value)?;
            if !wrap_number.is_finite() {
                return Err(FormulaError::Num);
            }
            let wrap_count = wrap_number.trunc() as i64;
            if wrap_count < 1 {
                return Err(FormulaError::Num);
            }
            let wrap_count = wrap_count as usize;
            let pad = match optional_expand_pad_arg(args, 2, env)? {
                None => Value::Error(FormulaError::NA),
                Some(value) => value,
            };
            let values: Vec<Value> = if height == 1 {
                matrix[0].iter().cloned().map(blank_to_zero).collect()
            } else {
                matrix
                    .iter()
                    .map(|row| blank_to_zero(row[0].clone()))
                    .collect()
            };
            let by_columns = name == "WRAPCOLS";
            if wrap_count >= values.len() {
                return if by_columns {
                    finish_array(values.into_iter().map(|value| vec![value]).collect())
                } else {
                    finish_array(vec![values])
                };
            }
            let groups = values.len().div_ceil(wrap_count);
            let (rows, cols) = if by_columns {
                (wrap_count, groups)
            } else {
                (groups, wrap_count)
            };
            check_array_elements(rows, cols)?;
            let mut result = vec![vec![pad.clone(); cols]; rows];
            for (index, value) in values.into_iter().enumerate() {
                if by_columns {
                    result[index % wrap_count][index / wrap_count] = value;
                } else {
                    result[index / wrap_count][index % wrap_count] = value;
                }
            }
            finish_array(result)
        }
        "SORTBY" => {
            if args.len() < 2 {
                return Err(FormulaError::Value);
            }
            let source = eval(&args[0], env)?;
            if let CalcValue::Scalar(Value::Error(error)) = &source {
                return Err(error.clone());
            }
            let matrix = calc_value_matrix(source);
            let height = matrix.len();
            let width = matrix.first().map_or(0, Vec::len);
            #[derive(Clone)]
            enum KeyKind {
                Number(Vec<f64>),
                Text(Vec<String>),
            }
            struct SortByKey {
                sort_columns: bool,
                values: KeyKind,
                sort_order: i64,
            }
            let mut keys: Vec<SortByKey> = Vec::new();
            let mut index = 1usize;
            while index < args.len() {
                if matches!(args[index], Expr::Missing) {
                    return Err(FormulaError::Value);
                }
                let by_value = eval(&args[index], env)?;
                if let CalcValue::Scalar(Value::Error(error)) = &by_value {
                    return Err(error.clone());
                }
                let by_matrix = calc_value_matrix(by_value);
                let by_h = by_matrix.len();
                let by_w = by_matrix.first().map_or(0, Vec::len);
                if by_h != 1 && by_w != 1 {
                    return Err(FormulaError::Value);
                }
                let by_values: Vec<Value> = if by_h == 1 {
                    by_matrix[0].clone()
                } else {
                    by_matrix.iter().map(|row| row[0].clone()).collect()
                };
                let sort_columns = if by_values.len() == height {
                    false
                } else if by_values.len() == width && by_h == 1 {
                    true
                } else {
                    return Err(FormulaError::Value);
                };
                if keys
                    .first()
                    .is_some_and(|key| key.sort_columns != sort_columns)
                {
                    return Err(FormulaError::Value);
                }
                if let Some(Value::Error(error)) = by_values
                    .iter()
                    .find(|value| matches!(value, Value::Error(_)))
                {
                    return Err(error.clone());
                }
                let mut numbers = Vec::new();
                let mut texts = Vec::new();
                let mut kind: Option<bool> = None;
                for value in &by_values {
                    match value {
                        Value::Number(number) if number.is_finite() => {
                            if kind.is_some_and(|is_number| !is_number) {
                                return Err(FormulaError::Value);
                            }
                            kind = Some(true);
                            numbers.push(*number);
                        }
                        Value::Number(_) => return Err(FormulaError::Num),
                        Value::Text(text) => {
                            if kind.is_some_and(|is_number| is_number) {
                                return Err(FormulaError::Value);
                            }
                            kind = Some(false);
                            texts.push(text.to_ascii_lowercase());
                        }
                        _ => return Err(FormulaError::Value),
                    }
                }
                let values = if kind == Some(true) {
                    KeyKind::Number(numbers)
                } else {
                    KeyKind::Text(texts)
                };
                index += 1;
                let mut sort_order = 1i64;
                if index < args.len() && !matches!(args[index], Expr::Missing) {
                    match eval(&args[index], env)? {
                        CalcValue::Scalar(value) | CalcValue::Referenced(value) => {
                            propagate_value_error(&value)?;
                            // Ambiguous slot: sort_order (1/-1, incl. bool/text
                            // numbers) or the next by_array. Non-numeric scalars
                            // stay for by_array (twin of the Python path).
                            if let Ok(number) = to_number(&value) {
                                if number.is_finite() && (number == 1.0 || number == -1.0) {
                                    sort_order = number as i64;
                                    index += 1;
                                } else if number.is_finite() && number.fract() == 0.0 {
                                    return Err(FormulaError::Value);
                                }
                            }
                        }
                        CalcValue::Range(_) | CalcValue::Array(_) => {}
                    }
                }
                keys.push(SortByKey {
                    sort_columns,
                    values,
                    sort_order,
                });
            }
            let sort_columns = keys[0].sort_columns;
            let length = if sort_columns { width } else { height };
            let mut order: Vec<usize> = (0..length).collect();
            for key in keys.iter().rev() {
                order.sort_by(|&left, &right| {
                    let ordering = match &key.values {
                        KeyKind::Number(values) => values[left]
                            .partial_cmp(&values[right])
                            .expect("SORTBY rejects non-finite numbers"),
                        KeyKind::Text(values) => values[left].cmp(&values[right]),
                    };
                    if key.sort_order == -1 {
                        ordering.reverse()
                    } else {
                        ordering
                    }
                });
            }
            let result = if sort_columns {
                matrix
                    .iter()
                    .map(|row| order.iter().map(|&index| row[index].clone()).collect())
                    .collect()
            } else {
                order
                    .into_iter()
                    .map(|index| matrix[index].clone())
                    .collect()
            };
            finish_array(result)
        }
        "TRIMRANGE" => {
            arity(name, args, 1, 3)?;
            let source = eval(&args[0], env)?;
            if let CalcValue::Scalar(Value::Error(error)) = &source {
                return Err(error.clone());
            }
            let matrix = calc_value_matrix(source);
            let height = matrix.len();
            let width = matrix.first().map_or(0, Vec::len);
            let mode = |arg_index: usize, default: i64| -> Result<i64, FormulaError> {
                match optional_scalar_arg(args, arg_index, env)? {
                    None => Ok(default),
                    Some(value) => {
                        propagate_value_error(&value)?;
                        let number = to_number(&value)?;
                        if !number.is_finite() || number.fract() != 0.0 {
                            return Err(FormulaError::Value);
                        }
                        let mode = number as i64;
                        if !matches!(mode, 0..=3) {
                            return Err(FormulaError::Value);
                        }
                        Ok(mode)
                    }
                }
            };
            let trim_rows = mode(1, 3)?;
            let trim_cols = mode(2, 3)?;
            let row_blank = |row: usize| {
                matrix[row]
                    .iter()
                    .all(|value| matches!(value, Value::Blank))
            };
            let col_blank =
                |col: usize| (0..height).all(|row| matches!(matrix[row][col], Value::Blank));
            let mut top = 0usize;
            let mut bottom = height;
            let mut left = 0usize;
            let mut right = width;
            if matches!(trim_rows, 1 | 3) {
                while top < bottom && row_blank(top) {
                    top += 1;
                }
            }
            if matches!(trim_rows, 2 | 3) {
                while bottom > top && row_blank(bottom - 1) {
                    bottom -= 1;
                }
            }
            if matches!(trim_cols, 1 | 3) {
                while left < right && col_blank(left) {
                    left += 1;
                }
            }
            if matches!(trim_cols, 2 | 3) {
                while right > left && col_blank(right - 1) {
                    right -= 1;
                }
            }
            if top >= bottom || left >= right {
                return Err(FormulaError::Calc);
            }
            let result = matrix[top..bottom]
                .iter()
                .map(|row| row[left..right].to_vec())
                .collect();
            finish_array(result)
        }
        _ => unreachable!("array_shaping_call name is an array-shaping function"),
    }
}

const ROMAN_VALUES: [i64; 13] = [1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1];
const ROMAN_CLASSIC: [&str; 13] = [
    "M", "CM", "D", "CD", "C", "XC", "L", "XL", "X", "IX", "V", "IV", "I",
];
/// Concise-form replacements matching Microsoft ROMAN examples (architecture
/// informed by Apache-2.0 POI; tables rewritten here).
const ROMAN_REPLACEMENTS: [&[&str]; 5] = [
    &[
        "XLV", "VL", "XCV", "VC", "CDL", "LD", "CML", "LM", "CMVC", "LMVL",
    ],
    &[
        "CDXC", "LDXL", "CDVC", "LDVL", "CMXC", "LMXL", "XCIX", "VCIV", "XLIX", "VLIV",
    ],
    &[
        "XLIX", "IL", "XCIX", "IC", "CDXC", "XD", "CDVC", "XDV", "CDIC", "XDIX", "LMVL", "XMV",
        "CMIC", "XMIX", "CMXC", "XM",
    ],
    &["XDV", "VD", "XDIX", "VDIV", "XMV", "VM", "XMIX", "VMIV"],
    &["VDIV", "ID", "VMIV", "IM"],
];

fn roman_classic(mut number: i64) -> String {
    let mut parts = String::new();
    for (value, numeral) in ROMAN_VALUES.iter().zip(ROMAN_CLASSIC.iter()) {
        while number >= *value {
            number -= *value;
            parts.push_str(numeral);
        }
    }
    parts
}

fn roman_concise(classic: &str, form: i64) -> String {
    let mut result = classic.to_string();
    for level in 0..=form {
        if level == 1 && form > 1 {
            continue;
        }
        let replacements = ROMAN_REPLACEMENTS[level as usize];
        let mut index = 0;
        while index + 1 < replacements.len() {
            result = result.replace(replacements[index], replacements[index + 1]);
            index += 2;
        }
    }
    result
}

fn arabic_letter_value(letter: char) -> Option<i64> {
    match letter {
        'M' => Some(1000),
        'D' => Some(500),
        'C' => Some(100),
        'L' => Some(50),
        'X' => Some(10),
        'V' => Some(5),
        'I' => Some(1),
        _ => None,
    }
}

fn multinomial_float(parts: &[u64]) -> Result<f64, FormulaError> {
    let total: u64 = parts.iter().sum();
    if total > 170 {
        return Err(FormulaError::Num);
    }
    let mut result = 1.0_f64;
    let mut pool = total;
    for (index, &part) in parts.iter().enumerate() {
        if index + 1 == parts.len() {
            break;
        }
        let mut choose = 1.0_f64;
        for step in 0..part {
            choose *= (pool - step) as f64;
            choose /= (step + 1) as f64;
        }
        result *= choose;
        pool -= part;
    }
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(result)
}

fn sumx_pairs(
    left: &Expr,
    right: &Expr,
    env: &Environment<'_>,
) -> Result<Vec<(f64, f64)>, FormulaError> {
    let left_matrix = calc_value_matrix(argument(left, env)?);
    let right_matrix = calc_value_matrix(argument(right, env)?);
    let left_values: Vec<Value> = left_matrix.into_iter().flatten().collect();
    let right_values: Vec<Value> = right_matrix.into_iter().flatten().collect();
    if left_values.len() != right_values.len() {
        return Err(FormulaError::NA);
    }
    let mut pairs = Vec::new();
    for (left_value, right_value) in left_values.into_iter().zip(right_values) {
        propagate_value_error(&left_value)?;
        propagate_value_error(&right_value)?;
        let left_number = match left_value {
            Value::Number(number) => number,
            _ => continue,
        };
        let right_number = match right_value {
            Value::Number(number) => number,
            _ => continue,
        };
        pairs.push((left_number, right_number));
    }
    Ok(pairs)
}

/// SQRTPI, ARABIC, ROMAN, MULTINOMIAL, SERIESSUM, SUMX*, DELTA and GESTEP.
#[inline(never)]
pub(super) fn math_engineering_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let (min, max) = match name {
        "SQRTPI" | "ARABIC" => (1, 1),
        "ROMAN" | "DELTA" | "GESTEP" => (1, 2),
        "MULTINOMIAL" => (1, 255),
        "SERIESSUM" => (4, 4),
        "SUMX2MY2" | "SUMX2PY2" | "SUMXMY2" => (2, 2),
        _ => unreachable!("math_engineering_call name is closed"),
    };
    arity(name, args, min, max)?;

    match name {
        "SQRTPI" => {
            let number = number_argument(&args[0], env)?;
            if number < 0.0 {
                return Err(FormulaError::Num);
            }
            finite_number((number * std::f64::consts::PI).sqrt())
        }
        "ARABIC" => {
            let value = match argument(&args[0], env)? {
                CalcValue::Scalar(value) | CalcValue::Referenced(value) => value,
                CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
            };
            propagate_value_error(&value)?;
            let text = match value {
                Value::Blank => String::new(),
                Value::Text(text) => text,
                _ => return Err(FormulaError::Value),
            };
            let trimmed = text.trim();
            let (sign, body) = if let Some(rest) = trimmed.strip_prefix('-') {
                (-1_i64, rest.trim_start())
            } else {
                (1_i64, trimmed)
            };
            let body = body.to_ascii_uppercase();
            if body.chars().count() > 255 {
                return Err(FormulaError::Value);
            }
            if body.chars().any(|ch| arabic_letter_value(ch).is_none()) {
                return Err(FormulaError::Value);
            }
            let letters: Vec<char> = body.chars().collect();
            let mut total = 0_i64;
            for (index, letter) in letters.iter().enumerate() {
                let current = arabic_letter_value(*letter).unwrap();
                let later = letters
                    .get(index + 1)
                    .and_then(|ch| arabic_letter_value(*ch))
                    .unwrap_or(0);
                total += if current < later { -current } else { current };
            }
            Ok(Value::Number((sign * total) as f64))
        }
        "ROMAN" => {
            let number = number_argument(&args[0], env)?;
            let mut form = 0_i64;
            if args.len() > 1 && !matches!(args[1], Expr::Missing) {
                match argument(&args[1], env)? {
                    CalcValue::Scalar(Value::Bool(flag))
                    | CalcValue::Referenced(Value::Bool(flag)) => {
                        form = if flag { 0 } else { 4 };
                    }
                    CalcValue::Scalar(value) | CalcValue::Referenced(value) => {
                        propagate_value_error(&value)?;
                        let form_number = to_number(&value)?;
                        if !form_number.is_finite() {
                            return Err(FormulaError::Value);
                        }
                        form = form_number.trunc() as i64;
                    }
                    CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
                }
            }
            if !number.is_finite() {
                return Err(FormulaError::Value);
            }
            let truncated = number.trunc() as i64;
            if !(0..=3999).contains(&truncated) || !(0..=4).contains(&form) {
                return Err(FormulaError::Value);
            }
            if truncated == 0 {
                return Ok(Value::Text(String::new()));
            }
            let classic = roman_classic(truncated);
            let text = if form == 0 {
                classic
            } else {
                roman_concise(&classic, form)
            };
            Ok(Value::Text(text))
        }
        "MULTINOMIAL" => {
            let numbers = number_arguments(args, env)?;
            let mut parts = Vec::with_capacity(numbers.len());
            for number in numbers {
                if !number.is_finite() {
                    return Err(FormulaError::Num);
                }
                let truncated = number.trunc();
                if truncated < 0.0 {
                    return Err(FormulaError::Num);
                }
                parts.push(truncated as u64);
            }
            finite_number(multinomial_float(&parts)?)
        }
        "SERIESSUM" => {
            let scalars = number_arguments(&args[..3], env)?;
            let x = scalars[0];
            let n = scalars[1];
            let m = scalars[2];
            let mut coefficients = Vec::new();
            for value in flatten(argument(&args[3], env)?) {
                propagate_value_error(&value)?;
                match value {
                    Value::Number(number) => coefficients.push(number),
                    Value::Bool(_) => return Err(FormulaError::Value),
                    _ => return Err(FormulaError::Value),
                }
            }
            if coefficients.is_empty() {
                return Err(FormulaError::Value);
            }
            let mut total = 0.0_f64;
            for (index, coefficient) in coefficients.iter().enumerate() {
                total += coefficient * x.powf(n + (index as f64) * m);
            }
            finite_number(total)
        }
        "SUMX2MY2" | "SUMX2PY2" | "SUMXMY2" => {
            let pairs = sumx_pairs(&args[0], &args[1], env)?;
            let mut total = 0.0_f64;
            for (left, right) in pairs {
                total += match name {
                    "SUMX2MY2" => left * left - right * right,
                    "SUMX2PY2" => left * left + right * right,
                    _ => {
                        let delta = left - right;
                        delta * delta
                    }
                };
            }
            finite_number(total)
        }
        "DELTA" | "GESTEP" => {
            let first = number_argument(&args[0], env)?;
            let second = if args.len() > 1 && !matches!(args[1], Expr::Missing) {
                number_argument(&args[1], env)?
            } else {
                0.0
            };
            let result = if name == "DELTA" {
                if first == second { 1.0 } else { 0.0 }
            } else if first >= second {
                1.0
            } else {
                0.0
            };
            Ok(Value::Number(result))
        }
        _ => unreachable!("math_engineering_call name is closed"),
    }
}

// ---------------------------------------------------------------------------
// Statistical distributions + engineering ERF family.
// Twin of `_stat_dist_call` in python/workbook_forge/worksheet_functions.py.
// Shared kernels: erf via P(1/2, x^2), Lanczos lgamma, incomplete gamma/beta,
// Acklam normal quantile. Fixture expected values are Microsoft / independent.
// ---------------------------------------------------------------------------

const SQRT2PI: f64 = 2.5066282746310002;

fn special_lgamma(x: f64) -> f64 {
    if x < 0.5 {
        let sin_px = (std::f64::consts::PI * x).sin();
        return std::f64::consts::PI.ln() - sin_px.abs().ln() - special_lgamma(1.0 - x);
    }
    const G: f64 = 7.0;
    const COEFF: [f64; 9] = [
        0.999_999_999_999_809_9,
        676.5203681218851,
        -1259.1392167224028,
        771.323_428_777_653_1,
        -176.615_029_162_140_6,
        12.507343278686905,
        -0.13857109526572012,
        9.984_369_654_078_71e-6,
        1.5056327351493116e-7,
    ];
    let z = x - 1.0;
    let mut a = COEFF[0];
    for (i, c) in COEFF.iter().enumerate().skip(1) {
        a += c / (z + i as f64);
    }
    let t = z + G + 0.5;
    0.5 * std::f64::consts::TAU.ln() + (z + 0.5) * t.ln() - t + a.ln()
}

fn special_gamma(x: f64) -> Result<f64, FormulaError> {
    if x <= 0.0 && x == x.floor() {
        return Err(FormulaError::Num);
    }
    let value = special_lgamma(x).exp();
    if !value.is_finite() {
        Err(FormulaError::Num)
    } else {
        Ok(value)
    }
}

fn binom_pmf(k: i64, n: i64, p: f64) -> f64 {
    if p == 0.0 {
        return if k == 0 { 1.0 } else { 0.0 };
    }
    if (p - 1.0).abs() == 0.0 {
        return if k == n { 1.0 } else { 0.0 };
    }
    (special_lgamma((n + 1) as f64)
        - special_lgamma((k + 1) as f64)
        - special_lgamma((n - k + 1) as f64)
        + k as f64 * p.ln()
        + (n - k) as f64 * (1.0 - p).ln())
    .exp()
}

fn gamma_series_p(s: f64, x: f64) -> f64 {
    let mut term = 1.0 / s;
    let mut total = term;
    for n in 1..400 {
        term *= x / (s + n as f64);
        total += term;
        if term.abs() <= total.abs() * 1e-16 {
            break;
        }
    }
    (-x + s * x.ln() - special_lgamma(s)).exp() * total
}

fn gamma_cf_q(s: f64, x: f64) -> f64 {
    let b0 = x + 1.0 - s;
    let mut c = 1.0e300;
    let mut d = 1.0 / b0;
    let mut h = d;
    for i in 1..400 {
        let an = -(i as f64) * (i as f64 - s);
        let b = b0 + 2.0 * i as f64;
        d = an * d + b;
        if d.abs() < 1.0e-300 {
            d = 1.0e-300;
        }
        d = 1.0 / d;
        c = b + an / c;
        if c.abs() < 1.0e-300 {
            c = 1.0e-300;
        }
        let delta = c * d;
        h *= delta;
        if (delta - 1.0).abs() < 1.0e-16 {
            break;
        }
    }
    (-x + s * x.ln() - special_lgamma(s)).exp() * h
}

fn gamma_p(s: f64, x: f64) -> f64 {
    if x == 0.0 {
        return 0.0;
    }
    if x < s + 1.0 {
        gamma_series_p(s, x)
    } else {
        1.0 - gamma_cf_q(s, x)
    }
}

fn gamma_q(s: f64, x: f64) -> f64 {
    if x == 0.0 {
        return 1.0;
    }
    if x < s + 1.0 {
        1.0 - gamma_series_p(s, x)
    } else {
        gamma_cf_q(s, x)
    }
}

fn special_erf(x: f64) -> f64 {
    if x == 0.0 {
        return 0.0;
    }
    let p = gamma_p(0.5, x * x);
    if x > 0.0 { p } else { -p }
}

fn special_erfc(x: f64) -> f64 {
    if x >= 0.0 {
        gamma_q(0.5, x * x)
    } else {
        1.0 + gamma_p(0.5, x * x)
    }
}

const EULER_MASCHERONI: f64 = 0.577_215_664_901_532_9;

fn digamma_positive_int(m: i32) -> f64 {
    let mut sum = -EULER_MASCHERONI;
    for i in 1..m {
        sum += 1.0 / f64::from(i);
    }
    sum
}

fn factorial_u(n: u32) -> f64 {
    let mut out = 1.0;
    for i in 2..=n {
        out *= f64::from(i);
    }
    out
}

fn bessel_i_integer(x: f64, n: i32) -> f64 {
    let half = x * 0.5;
    let mut term = 1.0;
    for i in 1..=n {
        term *= half / f64::from(i);
    }
    let mut total = term;
    for k in 1..500 {
        term *= (half * half) / (f64::from(k) * f64::from(k + n));
        total += term;
        if term.abs() < 1e-20 * total.abs().max(1.0) {
            break;
        }
    }
    total
}

fn bessel_j_integer(x: f64, n: i32) -> f64 {
    let half = x * 0.5;
    let mut term = 1.0;
    for i in 1..=n {
        term *= half / f64::from(i);
    }
    let mut total = term;
    for k in 1..500 {
        term *= -(half * half) / (f64::from(k) * f64::from(k + n));
        total += term;
        if term.abs() < 1e-20 * total.abs().max(1.0) {
            break;
        }
    }
    total
}

fn bessel_y1(x: f64) -> f64 {
    let j1 = bessel_j_integer(x, 1);
    let total =
        (2.0 / std::f64::consts::PI) * j1 * (x * 0.5).ln() - 2.0 / (std::f64::consts::PI * x);
    let half = x * 0.5;
    let mut acc = 0.0;
    for k in 0..400 {
        let coeff = (digamma_positive_int(k + 1) + digamma_positive_int(k + 2))
            / (factorial_u(k as u32) * factorial_u((k + 1) as u32));
        let term = if k % 2 == 0 {
            coeff * half.powi(2 * k)
        } else {
            -coeff * half.powi(2 * k)
        };
        acc += term;
        if term.abs() < 1e-20 * acc.abs().max(1.0) {
            break;
        }
    }
    total - (x / (2.0 * std::f64::consts::PI)) * acc
}

fn bessel_yn_integer(x: f64, n: i32) -> f64 {
    if n == 1 {
        return bessel_y1(x);
    }
    if n == 0 {
        let j0 = bessel_j_integer(x, 0);
        let total = (2.0 / std::f64::consts::PI) * j0 * (x * 0.5).ln();
        let half2 = (x * 0.5) * (x * 0.5);
        let mut term = 1.0;
        let mut acc = 0.0;
        for k in 0..400 {
            acc += digamma_positive_int(k + 1) * term;
            term *= half2 / (f64::from(k + 1) * f64::from(k + 1));
            if term.abs() < 1e-20 {
                break;
            }
        }
        return total + (2.0 / std::f64::consts::PI) * acc;
    }
    let mut y_nm1 = bessel_yn_integer(x, 0);
    let mut y_n = bessel_y1(x);
    for order in 1..n {
        let y_np1 = (2.0 * f64::from(order) / x) * y_n - y_nm1;
        y_nm1 = y_n;
        y_n = y_np1;
    }
    y_n
}

fn bessel_k1(x: f64) -> f64 {
    let i1 = bessel_i_integer(x, 1);
    let total = (x * 0.5).ln() * i1 + 1.0 / x;
    let half = x * 0.5;
    let mut acc = 0.0;
    for k in 0..400 {
        let num = digamma_positive_int(k + 1) + digamma_positive_int(k + 2);
        let den = factorial_u(k as u32) * factorial_u((k + 1) as u32);
        let term = (num / den) * half.powi(2 * k + 1);
        acc += term;
        if term.abs() < 1e-22 * acc.abs().max(1.0) {
            break;
        }
    }
    total - 0.5 * acc
}

fn bessel_kn_integer(x: f64, n: i32) -> f64 {
    if n == 1 {
        return bessel_k1(x);
    }
    if n == 0 {
        let i0 = bessel_i_integer(x, 0);
        let total = -i0 * (x * 0.5).ln();
        let half2 = (x * 0.5) * (x * 0.5);
        let mut term = 1.0;
        let mut acc = 0.0;
        for k in 0..400 {
            acc += digamma_positive_int(k + 1) * term;
            term *= half2 / (f64::from(k + 1) * f64::from(k + 1));
            if term.abs() < 1e-20 {
                break;
            }
        }
        return total + acc;
    }
    let mut k_nm1 = bessel_kn_integer(x, 0);
    let mut k_n = bessel_k1(x);
    for order in 1..n {
        let k_np1 = k_nm1 + (2.0 * f64::from(order) / x) * k_n;
        k_nm1 = k_n;
        k_n = k_np1;
    }
    k_n
}

fn bessel_call(name: &str, args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    let numbers = number_arguments(args, env)?;
    let x = numbers[0];
    let n_raw = numbers[1];
    if n_raw < 0.0 {
        return Err(FormulaError::Num);
    }
    let n = n_raw.trunc() as i32;
    if matches!(name, "BESSELK" | "BESSELY") && x <= 0.0 {
        return Err(FormulaError::Num);
    }
    let result = match name {
        "BESSELI" => bessel_i_integer(x, n),
        "BESSELK" => bessel_kn_integer(x, n),
        "BESSELY" => bessel_yn_integer(x, n),
        _ => unreachable!("bessel_call only handles BESSEL I/K/Y"),
    };
    finite_number(result)
}

fn normal_pdf(z: f64) -> f64 {
    (-0.5 * z * z).exp() / SQRT2PI
}

fn normal_cdf(z: f64) -> f64 {
    0.5 * (1.0 + special_erf(z / std::f64::consts::SQRT_2))
}

fn normal_inv(p: f64) -> f64 {
    const A: [f64; 6] = [
        -3.969683028665376e1,
        2.209460984245205e2,
        -2.759285104469687e2,
        1.383_577_518_672_69e2,
        -3.066479806614716e1,
        2.506628277459239e0,
    ];
    const B: [f64; 5] = [
        -5.447609879822406e1,
        1.615858368580409e2,
        -1.556989798598866e2,
        6.680131188771972e1,
        -1.328068155288572e1,
    ];
    const C: [f64; 6] = [
        -7.784894002430293e-3,
        -3.223964580411365e-1,
        -2.400758277161838e0,
        -2.549732539343734e0,
        4.374664141464968e0,
        2.938163982698783e0,
    ];
    const D: [f64; 4] = [
        7.784695709041462e-3,
        3.224671290700398e-1,
        2.445134137142996e0,
        3.754408661907416e0,
    ];
    let plow = 0.02425;
    let phigh = 1.0 - plow;
    if p < plow {
        let q = (-2.0 * p.ln()).sqrt();
        return (((((C[0] * q + C[1]) * q + C[2]) * q + C[3]) * q + C[4]) * q + C[5])
            / ((((D[0] * q + D[1]) * q + D[2]) * q + D[3]) * q + 1.0);
    }
    if p > phigh {
        let q = (-2.0 * (1.0 - p).ln()).sqrt();
        return -(((((C[0] * q + C[1]) * q + C[2]) * q + C[3]) * q + C[4]) * q + C[5])
            / ((((D[0] * q + D[1]) * q + D[2]) * q + D[3]) * q + 1.0);
    }
    let q = p - 0.5;
    let r = q * q;
    (((((A[0] * r + A[1]) * r + A[2]) * r + A[3]) * r + A[4]) * r + A[5]) * q
        / (((((B[0] * r + B[1]) * r + B[2]) * r + B[3]) * r + B[4]) * r + 1.0)
}

fn betacf(a: f64, b: f64, x: f64) -> f64 {
    let qab = a + b;
    let qap = a + 1.0;
    let qam = a - 1.0;
    let mut c = 1.0;
    let mut d = 1.0 - qab * x / qap;
    if d.abs() < 1.0e-300 {
        d = 1.0e-300;
    }
    d = 1.0 / d;
    let mut h = d;
    for m in 1..400 {
        let m2 = (2 * m) as f64;
        let mut aa = m as f64 * (b - m as f64) * x / ((qam + m2) * (a + m2));
        d = 1.0 + aa * d;
        if d.abs() < 1.0e-300 {
            d = 1.0e-300;
        }
        c = 1.0 + aa / c;
        if c.abs() < 1.0e-300 {
            c = 1.0e-300;
        }
        d = 1.0 / d;
        h *= d * c;
        aa = -(a + m as f64) * (qab + m as f64) * x / ((a + m2) * (qap + m2));
        d = 1.0 + aa * d;
        if d.abs() < 1.0e-300 {
            d = 1.0e-300;
        }
        c = 1.0 + aa / c;
        if c.abs() < 1.0e-300 {
            c = 1.0e-300;
        }
        d = 1.0 / d;
        let delta = d * c;
        h *= delta;
        if (delta - 1.0).abs() < 1.0e-15 {
            break;
        }
    }
    h
}

fn betai(a: f64, b: f64, x: f64) -> f64 {
    if x <= 0.0 {
        return 0.0;
    }
    if x >= 1.0 {
        return 1.0;
    }
    let bt = (special_lgamma(a + b) - special_lgamma(a) - special_lgamma(b)
        + a * x.ln()
        + b * (1.0 - x).ln())
    .exp();
    if x < (a + 1.0) / (a + b + 2.0) {
        bt * betacf(a, b, x) / a
    } else {
        1.0 - bt * betacf(b, a, 1.0 - x) / b
    }
}

fn inv_monotone<F>(mut cdf: F, target: f64, mut lo: f64, mut hi: f64, expand: bool) -> f64
where
    F: FnMut(f64) -> f64,
{
    if expand {
        for _ in 0..60 {
            if cdf(hi) >= target {
                break;
            }
            hi = if hi > 0.0 { hi * 2.0 } else { 1.0 };
            if !hi.is_finite() {
                break;
            }
        }
        for _ in 0..60 {
            if cdf(lo) <= target {
                break;
            }
            lo = if lo > 0.0 { lo * 0.5 } else { -1.0 };
            if !lo.is_finite() {
                break;
            }
        }
    }
    for _ in 0..100 {
        let mid = 0.5 * (lo + hi);
        if cdf(mid) < target {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    0.5 * (lo + hi)
}

fn truncate_nonneg_int(value: f64) -> Result<i64, FormulaError> {
    if !value.is_finite() || value < 0.0 {
        Err(FormulaError::Num)
    } else {
        Ok(value.floor() as i64)
    }
}

fn truncate_df(value: f64, max_df: Option<f64>) -> Result<f64, FormulaError> {
    if !value.is_finite() {
        return Err(FormulaError::Num);
    }
    let df = value.trunc();
    if df < 1.0 {
        return Err(FormulaError::Num);
    }
    if let Some(limit) = max_df
        && df > limit
    {
        return Err(FormulaError::Num);
    }
    Ok(df)
}

pub(super) fn is_distribution_function(name: &str) -> bool {
    distribution_arity(name).is_some()
}

fn distribution_arity(name: &str) -> Option<(usize, usize)> {
    Some(match name {
        "ERF" => (1, 2),
        "ERF.PRECISE" | "ERFC" | "ERFC.PRECISE" => (1, 1),
        "BESSELI" | "BESSELK" | "BESSELY" => (2, 2),
        "NORM.DIST" | "NORMDIST" => (4, 4),
        "NORM.INV" | "NORMINV" => (3, 3),
        "NORM.S.DIST" => (2, 2),
        "NORMSDIST" | "NORM.S.INV" | "NORMSINV" | "GAUSS" | "PHI" => (1, 1),
        "STANDARDIZE" => (3, 3),
        "LOGNORM.DIST" => (4, 4),
        "LOGNORMDIST" | "LOGNORM.INV" | "LOGINV" => (3, 3),
        "EXPON.DIST" | "EXPONDIST" => (3, 3),
        "WEIBULL.DIST" | "WEIBULL" => (4, 4),
        "GAMMA" | "GAMMALN" | "GAMMALN.PRECISE" => (1, 1),
        "GAMMA.DIST" | "GAMMADIST" => (4, 4),
        "GAMMA.INV" | "GAMMAINV" => (3, 3),
        "BETA.DIST" => (4, 6),
        "BETADIST" | "BETAINV" => (3, 5),
        "BINOM.DIST" | "BINOMDIST" => (4, 4),
        "BINOM.DIST.RANGE" => (3, 4),
        "BINOM.INV" | "CRITBINOM" => (3, 3),
        "POISSON.DIST" | "POISSON" => (3, 3),
        "HYPGEOM.DIST" => (5, 5),
        "HYPGEOMDIST" => (4, 4),
        "NEGBINOM.DIST" => (4, 4),
        "NEGBINOMDIST" => (3, 3),
        "CHISQ.DIST" => (3, 3),
        "CHISQ.DIST.RT" | "CHIDIST" | "CHISQ.INV" | "CHISQ.INV.RT" | "CHIINV" => (2, 2),
        "T.DIST" | "TDIST" => (3, 3),
        "T.DIST.2T" | "T.DIST.RT" | "T.INV" | "T.INV.2T" | "TINV" => (2, 2),
        "F.DIST" => (4, 4),
        "F.DIST.RT" | "FDIST" | "F.INV" | "F.INV.RT" | "FINV" => (3, 3),
        "CONFIDENCE.NORM" | "CONFIDENCE" | "CONFIDENCE.T" => (3, 3),
        _ => return None,
    })
}

fn t_cdf(x: f64, df: f64) -> f64 {
    let ib = betai(df / 2.0, 0.5, df / (df + x * x));
    if x >= 0.0 { 1.0 - 0.5 * ib } else { 0.5 * ib }
}

fn t_pdf(x: f64, df: f64) -> f64 {
    (special_lgamma((df + 1.0) / 2.0)
        - special_lgamma(df / 2.0)
        - 0.5 * (df * std::f64::consts::PI).ln()
        - ((df + 1.0) / 2.0) * (1.0 + x * x / df).ln())
    .exp()
}

/// ERF family and statistical distribution functions.
#[inline(never)]
pub(super) fn distribution_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let (min, max) = distribution_arity(name).ok_or_else(|| {
        FormulaError::Unsupported(format!("unsupported statistical function {name}"))
    })?;
    arity(name, args, min, max)?;

    match name {
        "ERF" | "ERF.PRECISE" | "ERFC" | "ERFC.PRECISE" => {
            let numbers = number_arguments(args, env)?;
            match name {
                "ERF" if numbers.len() == 1 => finite_number(special_erf(numbers[0])),
                "ERF" => finite_number(special_erf(numbers[1]) - special_erf(numbers[0])),
                "ERF.PRECISE" => finite_number(special_erf(numbers[0])),
                _ => finite_number(special_erfc(numbers[0])),
            }
        }
        "BESSELI" | "BESSELK" | "BESSELY" => bessel_call(name, args, env),
        "NORM.S.DIST" | "NORMSDIST" => {
            let z = to_number(&scalar_value(&args[0], env)?)?;
            let cum = if name == "NORMSDIST" {
                true
            } else {
                truthy(&scalar_value(&args[1], env)?)?
            };
            finite_number(if cum { normal_cdf(z) } else { normal_pdf(z) })
        }
        "NORM.S.INV" | "NORMSINV" => {
            let p = to_number(&scalar_value(&args[0], env)?)?;
            if !(0.0 < p && p < 1.0) {
                return Err(FormulaError::Num);
            }
            finite_number(normal_inv(p))
        }
        "GAUSS" => finite_number(normal_cdf(to_number(&scalar_value(&args[0], env)?)?) - 0.5),
        "PHI" => finite_number(normal_pdf(to_number(&scalar_value(&args[0], env)?)?)),
        "NORM.DIST" | "NORMDIST" => {
            let numbers = number_arguments(&args[..3], env)?;
            if numbers[2] <= 0.0 {
                return Err(FormulaError::Num);
            }
            let cum = truthy(&scalar_value(&args[3], env)?)?;
            let z = (numbers[0] - numbers[1]) / numbers[2];
            if cum {
                finite_number(normal_cdf(z))
            } else {
                finite_number(normal_pdf(z) / numbers[2])
            }
        }
        "NORM.INV" | "NORMINV" => {
            let numbers = number_arguments(args, env)?;
            if !(0.0 < numbers[0] && numbers[0] < 1.0) || numbers[2] <= 0.0 {
                return Err(FormulaError::Num);
            }
            finite_number(numbers[1] + numbers[2] * normal_inv(numbers[0]))
        }
        "STANDARDIZE" => {
            let numbers = number_arguments(args, env)?;
            if numbers[2] <= 0.0 {
                return Err(FormulaError::Num);
            }
            finite_number((numbers[0] - numbers[1]) / numbers[2])
        }
        "LOGNORM.DIST" | "LOGNORMDIST" => {
            let (x, mean, sd, cum) = if name == "LOGNORMDIST" {
                let n = number_arguments(args, env)?;
                (n[0], n[1], n[2], true)
            } else {
                let n = number_arguments(&args[..3], env)?;
                (n[0], n[1], n[2], truthy(&scalar_value(&args[3], env)?)?)
            };
            if x <= 0.0 || sd <= 0.0 {
                return Err(FormulaError::Num);
            }
            let z = (x.ln() - mean) / sd;
            if cum {
                finite_number(normal_cdf(z))
            } else {
                finite_number(normal_pdf(z) / (x * sd))
            }
        }
        "LOGNORM.INV" | "LOGINV" => {
            let n = number_arguments(args, env)?;
            if !(0.0 < n[0] && n[0] < 1.0) || n[2] <= 0.0 {
                return Err(FormulaError::Num);
            }
            finite_number((n[1] + n[2] * normal_inv(n[0])).exp())
        }
        "EXPON.DIST" | "EXPONDIST" => {
            let n = number_arguments(&args[..2], env)?;
            if n[0] < 0.0 || n[1] <= 0.0 {
                return Err(FormulaError::Num);
            }
            let cum = truthy(&scalar_value(&args[2], env)?)?;
            if cum {
                finite_number(1.0 - (-n[1] * n[0]).exp())
            } else {
                finite_number(n[1] * (-n[1] * n[0]).exp())
            }
        }
        "WEIBULL.DIST" | "WEIBULL" => {
            let n = number_arguments(&args[..3], env)?;
            let (x, alpha, beta) = (n[0], n[1], n[2]);
            if x < 0.0 || alpha <= 0.0 || beta <= 0.0 {
                return Err(FormulaError::Num);
            }
            let cum = truthy(&scalar_value(&args[3], env)?)?;
            let xb = (x / beta).powf(alpha);
            if cum {
                finite_number(1.0 - (-xb).exp())
            } else if x == 0.0 && alpha < 1.0 {
                Err(FormulaError::Num)
            } else {
                finite_number((alpha / beta.powf(alpha)) * x.powf(alpha - 1.0) * (-xb).exp())
            }
        }
        "GAMMALN" | "GAMMALN.PRECISE" => {
            let x = to_number(&scalar_value(&args[0], env)?)?;
            if x <= 0.0 {
                return Err(FormulaError::Num);
            }
            finite_number(special_lgamma(x))
        }
        "GAMMA" => finite_number(special_gamma(to_number(&scalar_value(&args[0], env)?)?)?),
        "GAMMA.DIST" | "GAMMADIST" => {
            let n = number_arguments(&args[..3], env)?;
            let (x, alpha, beta) = (n[0], n[1], n[2]);
            if x < 0.0 || alpha <= 0.0 || beta <= 0.0 {
                return Err(FormulaError::Num);
            }
            let cum = truthy(&scalar_value(&args[3], env)?)?;
            let y = x / beta;
            if cum {
                finite_number(gamma_p(alpha, y))
            } else if x == 0.0 && alpha < 1.0 {
                Err(FormulaError::Num)
            } else if y > 0.0 {
                finite_number(((-y + (alpha - 1.0) * y.ln() - special_lgamma(alpha)).exp()) / beta)
            } else if (alpha - 1.0).abs() < f64::EPSILON {
                finite_number(1.0 / (beta * special_gamma(alpha)?))
            } else {
                finite_number(0.0)
            }
        }
        "GAMMA.INV" | "GAMMAINV" => {
            let n = number_arguments(args, env)?;
            if !(0.0 <= n[0] && n[0] < 1.0) || n[1] <= 0.0 || n[2] <= 0.0 {
                return Err(FormulaError::Num);
            }
            if n[0] == 0.0 {
                // Excel for Mac 16.118 returns GAMMA.INV(0,9,2) = 0 (observed
                // 2026-12-20): the lower end of the gamma support.
                return Ok(Value::Number(0.0));
            }
            let y = inv_monotone(|t| gamma_p(n[1], t), n[0], 0.0, 1.0_f64.max(n[1]), true);
            finite_number(y * n[2])
        }
        "BETA.DIST" | "BETADIST" => {
            let x = to_number(&scalar_value(&args[0], env)?)?;
            let alpha = to_number(&scalar_value(&args[1], env)?)?;
            let beta = to_number(&scalar_value(&args[2], env)?)?;
            if alpha <= 0.0 || beta <= 0.0 {
                return Err(FormulaError::Num);
            }
            let (cum, a, b) = if name == "BETA.DIST" {
                let cum = truthy(&scalar_value(&args[3], env)?)?;
                let a = if args.len() >= 5 {
                    to_number(&scalar_value(&args[4], env)?)?
                } else {
                    0.0
                };
                let b = if args.len() >= 6 {
                    to_number(&scalar_value(&args[5], env)?)?
                } else {
                    1.0
                };
                (cum, a, b)
            } else {
                let a = if args.len() >= 4 {
                    to_number(&scalar_value(&args[3], env)?)?
                } else {
                    0.0
                };
                let b = if args.len() >= 5 {
                    to_number(&scalar_value(&args[4], env)?)?
                } else {
                    1.0
                };
                (true, a, b)
            };
            if b <= a || x < a || x > b {
                return Err(FormulaError::Num);
            }
            let z = (x - a) / (b - a);
            if cum {
                finite_number(betai(alpha, beta, z))
            } else if z <= 0.0 || z >= 1.0 {
                finite_number(0.0)
            } else {
                finite_number(
                    (special_lgamma(alpha + beta) - special_lgamma(alpha) - special_lgamma(beta)
                        + (alpha - 1.0) * z.ln()
                        + (beta - 1.0) * (1.0 - z).ln())
                    .exp()
                        / (b - a),
                )
            }
        }
        "BETAINV" => {
            let p = to_number(&scalar_value(&args[0], env)?)?;
            let alpha = to_number(&scalar_value(&args[1], env)?)?;
            let beta = to_number(&scalar_value(&args[2], env)?)?;
            if !(0.0 < p && p < 1.0) || alpha <= 0.0 || beta <= 0.0 {
                return Err(FormulaError::Num);
            }
            let a = if args.len() >= 4 {
                to_number(&scalar_value(&args[3], env)?)?
            } else {
                0.0
            };
            let b = if args.len() >= 5 {
                to_number(&scalar_value(&args[4], env)?)?
            } else {
                1.0
            };
            if b <= a {
                return Err(FormulaError::Num);
            }
            let z = inv_monotone(|t| betai(alpha, beta, t), p, 0.0, 1.0, false);
            finite_number(a + (b - a) * z)
        }
        "BINOM.DIST" | "BINOMDIST" => {
            let n = number_arguments(&args[..3], env)?;
            let ks = truncate_nonneg_int(n[0])?;
            let trials = truncate_nonneg_int(n[1])?;
            let prob = n[2];
            if ks > trials || !(0.0..=1.0).contains(&prob) {
                return Err(FormulaError::Num);
            }
            let cum = truthy(&scalar_value(&args[3], env)?)?;
            if cum {
                if ks >= trials {
                    finite_number(1.0)
                } else {
                    finite_number(betai((trials - ks) as f64, (ks + 1) as f64, 1.0 - prob))
                }
            } else {
                finite_number(binom_pmf(ks, trials, prob))
            }
        }
        "BINOM.DIST.RANGE" => {
            let n = number_arguments(&args[..3], env)?;
            let trials = truncate_nonneg_int(n[0])?;
            let prob = n[1];
            let number_s = truncate_nonneg_int(n[2])?;
            let number_s2 = if args.len() == 4 {
                truncate_nonneg_int(number_argument(&args[3], env)?)?
            } else {
                number_s
            };
            if !(0.0..=1.0).contains(&prob)
                || number_s > trials
                || number_s2 > trials
                || number_s2 < number_s
            {
                return Err(FormulaError::Num);
            }
            let cdf = |k: i64| -> f64 {
                if k < 0 {
                    0.0
                } else if k >= trials {
                    1.0
                } else {
                    betai((trials - k) as f64, (k + 1) as f64, 1.0 - prob)
                }
            };
            finite_number(cdf(number_s2) - cdf(number_s - 1))
        }
        "BINOM.INV" | "CRITBINOM" => {
            let n = number_arguments(args, env)?;
            let trials = truncate_nonneg_int(n[0])?;
            let (prob, alpha) = (n[1], n[2]);
            // Excel for Mac 16.118 returns #NUM! for BINOM.INV(6,1,0.75) and
            // CRITBINOM(6,0,0.75) (observed 2026-12-20): probability_s must lie
            // strictly between 0 and 1.
            if !(0.0 < prob && prob < 1.0 && 0.0 < alpha && alpha < 1.0) {
                return Err(FormulaError::Num);
            }
            let mut cumulative = 0.0;
            for k in 0..=trials {
                cumulative += binom_pmf(k, trials, prob);
                if cumulative >= alpha {
                    return finite_number(k as f64);
                }
            }
            finite_number(trials as f64)
        }
        "POISSON.DIST" | "POISSON" => {
            let n = number_arguments(&args[..2], env)?;
            let k = truncate_nonneg_int(n[0])?;
            let lam = n[1];
            if lam < 0.0 {
                return Err(FormulaError::Num);
            }
            let cum = truthy(&scalar_value(&args[2], env)?)?;
            if cum {
                finite_number(gamma_q((k + 1) as f64, lam))
            } else if lam == 0.0 {
                finite_number(if k == 0 { 1.0 } else { 0.0 })
            } else {
                finite_number((-lam + k as f64 * lam.ln() - special_lgamma((k + 1) as f64)).exp())
            }
        }
        "HYPGEOM.DIST" | "HYPGEOMDIST" => {
            let n = number_arguments(&args[..4], env)?;
            let sample_s = truncate_nonneg_int(n[0])?;
            let number_sample = truncate_nonneg_int(n[1])?;
            let population_s = truncate_nonneg_int(n[2])?;
            let number_pop = truncate_nonneg_int(n[3])?;
            if number_sample <= 0
                || number_sample > number_pop
                || population_s <= 0
                || population_s > number_pop
                || number_pop <= 0
            {
                return Err(FormulaError::Num);
            }
            let lower = 0i64.max(number_sample - (number_pop - population_s));
            let upper = number_sample.min(population_s);
            if sample_s < lower || sample_s > upper {
                return Err(FormulaError::Num);
            }
            let cum = if name == "HYPGEOM.DIST" {
                truthy(&scalar_value(&args[4], env)?)?
            } else {
                false
            };
            let pmf = |k: i64| -> f64 {
                (special_lgamma((population_s + 1) as f64)
                    - special_lgamma((k + 1) as f64)
                    - special_lgamma((population_s - k + 1) as f64)
                    + special_lgamma((number_pop - population_s + 1) as f64)
                    - special_lgamma((number_sample - k + 1) as f64)
                    - special_lgamma((number_pop - population_s - (number_sample - k) + 1) as f64)
                    - special_lgamma((number_pop + 1) as f64)
                    + special_lgamma((number_sample + 1) as f64)
                    + special_lgamma((number_pop - number_sample + 1) as f64))
                .exp()
            };
            if cum {
                let mut total = 0.0;
                for k in lower..=sample_s {
                    total += pmf(k);
                }
                finite_number(total)
            } else {
                finite_number(pmf(sample_s))
            }
        }
        "NEGBINOM.DIST" | "NEGBINOMDIST" => {
            let n = number_arguments(&args[..3], env)?;
            let number_f = truncate_nonneg_int(n[0])?;
            let number_s = truncate_nonneg_int(n[1])?;
            let prob = n[2];
            if number_s < 1 || !(0.0..=1.0).contains(&prob) {
                return Err(FormulaError::Num);
            }
            let cum = if name == "NEGBINOM.DIST" {
                truthy(&scalar_value(&args[3], env)?)?
            } else {
                false
            };
            let pmf = |failures: i64| -> f64 {
                if prob == 0.0 {
                    0.0
                } else if (prob - 1.0).abs() == 0.0 {
                    if failures == 0 { 1.0 } else { 0.0 }
                } else {
                    (special_lgamma((failures + number_s) as f64)
                        - special_lgamma((failures + 1) as f64)
                        - special_lgamma(number_s as f64)
                        + number_s as f64 * prob.ln()
                        + failures as f64 * (1.0 - prob).ln())
                    .exp()
                }
            };
            if cum {
                let mut total = 0.0;
                for failures in 0..=number_f {
                    total += pmf(failures);
                }
                finite_number(total)
            } else {
                finite_number(pmf(number_f))
            }
        }
        "CHISQ.DIST" => {
            let n = number_arguments(&args[..2], env)?;
            let x = n[0];
            if x < 0.0 {
                return Err(FormulaError::Num);
            }
            let df = truncate_df(n[1], Some(1.0e10))?;
            let cum = truthy(&scalar_value(&args[2], env)?)?;
            if cum {
                finite_number(gamma_p(df / 2.0, x / 2.0))
            } else if x > 0.0 {
                finite_number(
                    (-x / 2.0 + (df / 2.0 - 1.0) * x.ln()
                        - (df / 2.0) * 2.0_f64.ln()
                        - special_lgamma(df / 2.0))
                    .exp(),
                )
            } else {
                finite_number(if (df - 2.0).abs() < f64::EPSILON {
                    0.5
                } else {
                    0.0
                })
            }
        }
        "CHISQ.DIST.RT" | "CHIDIST" => {
            let n = number_arguments(args, env)?;
            if n[0] < 0.0 {
                return Err(FormulaError::Num);
            }
            let df = truncate_df(n[1], Some(1.0e10))?;
            finite_number(gamma_q(df / 2.0, n[0] / 2.0))
        }
        "CHISQ.INV" => {
            let n = number_arguments(args, env)?;
            if !(0.0 < n[0] && n[0] < 1.0) {
                return Err(FormulaError::Num);
            }
            let df = truncate_df(n[1], Some(1.0e10))?;
            let y = inv_monotone(
                |t| gamma_p(df / 2.0, t / 2.0),
                n[0],
                0.0,
                1.0_f64.max(df),
                true,
            );
            finite_number(y)
        }
        "CHISQ.INV.RT" | "CHIINV" => {
            let n = number_arguments(args, env)?;
            if !(0.0 < n[0] && n[0] < 1.0) {
                return Err(FormulaError::Num);
            }
            let df = truncate_df(n[1], Some(1.0e10))?;
            let y = inv_monotone(
                |t| gamma_p(df / 2.0, t / 2.0),
                1.0 - n[0],
                0.0,
                1.0_f64.max(df),
                true,
            );
            finite_number(y)
        }
        "T.DIST" => {
            let n = number_arguments(&args[..2], env)?;
            let x = n[0];
            let df = truncate_df(n[1], None)?;
            let cum = truthy(&scalar_value(&args[2], env)?)?;
            if cum {
                finite_number(t_cdf(x, df))
            } else {
                finite_number(t_pdf(x, df))
            }
        }
        "T.DIST.RT" => {
            let n = number_arguments(args, env)?;
            let df = truncate_df(n[1], None)?;
            finite_number(1.0 - t_cdf(n[0], df))
        }
        "T.DIST.2T" => {
            let n = number_arguments(args, env)?;
            if n[0] < 0.0 {
                return Err(FormulaError::Num);
            }
            let df = truncate_df(n[1], None)?;
            let ib = betai(df / 2.0, 0.5, df / (df + n[0] * n[0]));
            finite_number(ib)
        }
        "TDIST" => {
            let n = number_arguments(&args[..2], env)?;
            let tails = to_number(&scalar_value(&args[2], env)?)?.floor() as i64;
            let df = truncate_df(n[1], None)?;
            if n[0] < 0.0 || (tails != 1 && tails != 2) {
                return Err(FormulaError::Num);
            }
            let one_tail = 0.5 * betai(df / 2.0, 0.5, df / (df + n[0] * n[0]));
            finite_number(if tails == 1 { one_tail } else { 2.0 * one_tail })
        }
        "T.INV" => {
            let n = number_arguments(args, env)?;
            if !(0.0 < n[0] && n[0] < 1.0) {
                return Err(FormulaError::Num);
            }
            let df = truncate_df(n[1], None)?;
            finite_number(inv_monotone(|t| t_cdf(t, df), n[0], -1.0, 1.0, true))
        }
        "T.INV.2T" | "TINV" => {
            let n = number_arguments(args, env)?;
            if name == "TINV" && 1.0 < n[0] && n[0] < 2.0 {
                // Excel for Mac 16.118 returns TINV(1.5,60) = -0.6786007206481388
                // (observed 2026-12-20): a probability between 1 and 2 gives
                // the negative critical value T.INV(1 - p/2, df).
                let df = truncate_df(n[1], None)?;
                return finite_number(inv_monotone(
                    |t| t_cdf(t, df),
                    1.0 - n[0] / 2.0,
                    -1.0,
                    1.0,
                    true,
                ));
            }
            if !(0.0 < n[0] && n[0] < 1.0) {
                return Err(FormulaError::Num);
            }
            let df = truncate_df(n[1], None)?;
            let target = 1.0 - n[0] / 2.0;
            finite_number(inv_monotone(
                |t| {
                    let ib = betai(df / 2.0, 0.5, df / (df + t * t));
                    1.0 - 0.5 * ib
                },
                target,
                0.0,
                1.0,
                true,
            ))
        }
        "F.DIST" => {
            let n = number_arguments(&args[..3], env)?;
            let x = n[0];
            if x < 0.0 {
                return Err(FormulaError::Num);
            }
            let df1 = truncate_df(n[1], None)?;
            let df2 = truncate_df(n[2], None)?;
            let cum = truthy(&scalar_value(&args[3], env)?)?;
            let y = if df1 * x + df2 == 0.0 {
                0.0
            } else {
                (df1 * x) / (df1 * x + df2)
            };
            if cum {
                finite_number(betai(df1 / 2.0, df2 / 2.0, y))
            } else if x == 0.0 {
                if df1 > 2.0 {
                    finite_number(0.0)
                } else if (df1 - 2.0).abs() < f64::EPSILON {
                    finite_number(1.0)
                } else {
                    Err(FormulaError::Num)
                }
            } else {
                finite_number(
                    (special_lgamma((df1 + df2) / 2.0)
                        - special_lgamma(df1 / 2.0)
                        - special_lgamma(df2 / 2.0)
                        + (df1 / 2.0) * (df1 / df2).ln()
                        + (df1 / 2.0 - 1.0) * x.ln()
                        - ((df1 + df2) / 2.0) * (1.0 + df1 * x / df2).ln())
                    .exp(),
                )
            }
        }
        "F.DIST.RT" | "FDIST" => {
            let n = number_arguments(args, env)?;
            let x = n[0];
            if x < 0.0 {
                return Err(FormulaError::Num);
            }
            let df1 = truncate_df(n[1], None)?;
            let df2 = truncate_df(n[2], None)?;
            let y = (df1 * x) / (df1 * x + df2);
            finite_number(1.0 - betai(df1 / 2.0, df2 / 2.0, y))
        }
        "F.INV" => {
            let n = number_arguments(args, env)?;
            if !(0.0 < n[0] && n[0] < 1.0) {
                return Err(FormulaError::Num);
            }
            let df1 = truncate_df(n[1], None)?;
            let df2 = truncate_df(n[2], None)?;
            finite_number(inv_monotone(
                |t| {
                    let y = (df1 * t) / (df1 * t + df2);
                    betai(df1 / 2.0, df2 / 2.0, y)
                },
                n[0],
                0.0,
                1.0,
                true,
            ))
        }
        "F.INV.RT" | "FINV" => {
            let n = number_arguments(args, env)?;
            if !(0.0 < n[0] && n[0] < 1.0) {
                return Err(FormulaError::Num);
            }
            let df1 = truncate_df(n[1], None)?;
            let df2 = truncate_df(n[2], None)?;
            finite_number(inv_monotone(
                |t| {
                    let y = (df1 * t) / (df1 * t + df2);
                    betai(df1 / 2.0, df2 / 2.0, y)
                },
                1.0 - n[0],
                0.0,
                1.0,
                true,
            ))
        }
        "CONFIDENCE.NORM" | "CONFIDENCE" | "CONFIDENCE.T" => {
            let n = number_arguments(args, env)?;
            let (alpha, sigma, size) = (n[0], n[1], n[2]);
            if !(0.0 < alpha && alpha < 1.0) || sigma <= 0.0 || size < 1.0 {
                return Err(FormulaError::Num);
            }
            let nn = size.floor();
            if nn < 1.0 {
                return Err(FormulaError::Num);
            }
            let se = sigma / nn.sqrt();
            if name == "CONFIDENCE.T" {
                if nn < 2.0 {
                    return Err(FormulaError::Num);
                }
                let df = nn - 1.0;
                let target = 1.0 - alpha / 2.0;
                let crit = inv_monotone(
                    |t| {
                        let ib = betai(df / 2.0, 0.5, df / (df + t * t));
                        1.0 - 0.5 * ib
                    },
                    target,
                    0.0,
                    1.0,
                    true,
                );
                finite_number(crit * se)
            } else {
                finite_number(normal_inv(1.0 - alpha / 2.0) * se)
            }
        }
        _ => Err(FormulaError::Unsupported(format!(
            "unsupported statistical function {name}"
        ))),
    }
}

fn collect_reference_numbers(
    expression: &Expr,
    env: &Environment<'_>,
) -> Result<Vec<f64>, FormulaError> {
    let evaluated = eval(expression, env)?;
    let mut numbers = Vec::new();
    for value in flatten(evaluated) {
        match value {
            Value::Error(error) => return Err(error),
            Value::Number(number) => numbers.push(number),
            _ => {}
        }
    }
    Ok(numbers)
}

fn percentile_inclusive(ordered: &[f64], k: f64) -> f64 {
    if ordered.len() == 1 {
        return ordered[0];
    }
    let position = k * (ordered.len() - 1) as f64;
    let lower = position.floor() as usize;
    let upper = position.ceil() as usize;
    if lower == upper {
        ordered[lower]
    } else {
        let weight = position - lower as f64;
        ordered[lower] + weight * (ordered[upper] - ordered[lower])
    }
}

fn percentile_exclusive(ordered: &[f64], k: f64) -> Result<f64, FormulaError> {
    let count = ordered.len();
    // Accept endpoints 1/(n+1) and n/(n+1); reject only strictly outside.
    if k < 1.0 / (count as f64 + 1.0) || k > count as f64 / (count as f64 + 1.0) {
        return Err(FormulaError::Num);
    }
    let position = k * (count as f64 + 1.0) - 1.0;
    let lower = position.floor() as isize;
    let upper = position.ceil() as isize;
    if lower < 0 || upper >= count as isize {
        return Err(FormulaError::Num);
    }
    let lower = lower as usize;
    let upper = upper as usize;
    if lower == upper {
        Ok(ordered[lower])
    } else {
        let weight = position - lower as f64;
        Ok(ordered[lower] + weight * (ordered[upper] - ordered[lower]))
    }
}

/// PERCENTILE*/QUARTILE*/PERCENTRANK* over a numeric array.
#[inline(never)]
pub(super) fn percentile_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    if name.starts_with("PERCENTRANK") {
        arity(name, args, 2, 3)?;
    } else {
        arity(name, args, 2, 2)?;
    }
    let mut numbers = collect_reference_numbers(&args[0], env)?;
    if numbers.is_empty() {
        return Err(FormulaError::Num);
    }
    numbers.sort_by(f64::total_cmp);
    let ordered = numbers;

    if matches!(name, "PERCENTILE.INC" | "PERCENTILE" | "PERCENTILE.EXC") {
        let k = number_argument(&args[1], env)?;
        if !(0.0..=1.0).contains(&k) {
            return Err(FormulaError::Num);
        }
        return if name == "PERCENTILE.EXC" {
            finite_number(percentile_exclusive(&ordered, k)?)
        } else {
            finite_number(percentile_inclusive(&ordered, k))
        };
    }

    if matches!(name, "QUARTILE.INC" | "QUARTILE" | "QUARTILE.EXC") {
        let quart = number_argument(&args[1], env)?.floor() as i64;
        if name == "QUARTILE.EXC" {
            if !matches!(quart, 1..=3) {
                return Err(FormulaError::Num);
            }
            return finite_number(percentile_exclusive(&ordered, quart as f64 / 4.0)?);
        }
        if !(0..=4).contains(&quart) {
            return Err(FormulaError::Num);
        }
        return finite_number(percentile_inclusive(&ordered, quart as f64 / 4.0));
    }

    let x = number_argument(&args[1], env)?;
    let significance = if let Some(expression) = args.get(2) {
        let sig = number_argument(expression, env)?.floor() as i64;
        if sig < 1 {
            return Err(FormulaError::Num);
        }
        sig as i32
    } else {
        3
    };
    if x < ordered[0] || x > *ordered.last().unwrap() {
        return Err(FormulaError::NA);
    }
    let count = ordered.len();
    let below = ordered.iter().filter(|value| **value < x).count();
    let equal = ordered.iter().filter(|value| **value == x).count();
    let exclusive = name == "PERCENTRANK.EXC";
    let rank = if equal > 0 {
        if exclusive {
            (below + 1) as f64 / (count as f64 + 1.0)
        } else if count == 1 {
            0.0
        } else {
            below as f64 / (count - 1) as f64
        }
    } else {
        let lower = ordered[below - 1];
        let upper = ordered[below];
        let fraction = (x - lower) / (upper - lower);
        if exclusive {
            (below as f64 + fraction) / (count as f64 + 1.0)
        } else if count > 1 {
            (below as f64 - 1.0 + fraction) / (count - 1) as f64
        } else {
            0.0
        }
    };
    let scale = 10f64.powi(significance);
    finite_number((rank * scale).floor() / scale)
}

fn regression_parts(
    ys: &[f64],
    xs: &[f64],
) -> Result<(f64, f64, f64, f64, f64, f64), FormulaError> {
    if ys.len() != xs.len() || ys.is_empty() {
        return Err(FormulaError::NA);
    }
    let count = ys.len() as f64;
    let mean_x = xs.iter().sum::<f64>() / count;
    let mean_y = ys.iter().sum::<f64>() / count;
    let ss_x = xs
        .iter()
        .map(|x| {
            let d = x - mean_x;
            d * d
        })
        .sum::<f64>();
    let ss_y = ys
        .iter()
        .map(|y| {
            let d = y - mean_y;
            d * d
        })
        .sum::<f64>();
    let ss_xy = ys
        .iter()
        .zip(xs.iter())
        .map(|(y, x)| (x - mean_x) * (y - mean_y))
        .sum::<f64>();
    Ok((count, mean_x, mean_y, ss_x, ss_y, ss_xy))
}

/// SLOPE-family, CORREL/PEARSON and COVARIANCE* over paired arrays.
#[inline(never)]
pub(super) fn regression_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    if matches!(name, "FORECAST" | "FORECAST.LINEAR") {
        arity(name, args, 3, 3)?;
        let x = number_argument(&args[0], env)?;
        let pairs = sumx_pairs(&args[1], &args[2], env)?;
        if pairs.is_empty() {
            return Err(FormulaError::NA);
        }
        let ys: Vec<f64> = pairs.iter().map(|(y, _)| *y).collect();
        let xs: Vec<f64> = pairs.iter().map(|(_, x)| *x).collect();
        let (_count, mean_x, mean_y, ss_x, _ss_y, ss_xy) = regression_parts(&ys, &xs)?;
        if ss_x == 0.0 {
            return Err(FormulaError::Div0);
        }
        let slope = ss_xy / ss_x;
        let intercept = mean_y - slope * mean_x;
        return finite_number(intercept + slope * x);
    }

    arity(name, args, 2, 2)?;
    let pairs = sumx_pairs(&args[0], &args[1], env)?;
    if pairs.is_empty() {
        return Err(
            if matches!(
                name,
                "COVARIANCE.P" | "COVARIANCE.S" | "COVAR" | "CORREL" | "PEARSON"
            ) {
                FormulaError::Div0
            } else {
                FormulaError::NA
            },
        );
    }
    let ys: Vec<f64> = pairs.iter().map(|(y, _)| *y).collect();
    let xs: Vec<f64> = pairs.iter().map(|(_, x)| *x).collect();
    let (count, mean_x, mean_y, ss_x, ss_y, ss_xy) = regression_parts(&ys, &xs)?;
    match name {
        "SLOPE" | "INTERCEPT" | "STEYX" => {
            if ss_x == 0.0 {
                return Err(FormulaError::Div0);
            }
            let slope = ss_xy / ss_x;
            if name == "SLOPE" {
                finite_number(slope)
            } else if name == "INTERCEPT" {
                finite_number(mean_y - slope * mean_x)
            } else if count < 3.0 {
                Err(FormulaError::Div0)
            } else {
                let residual = ss_y - slope * ss_xy;
                finite_number((residual / (count - 2.0)).sqrt())
            }
        }
        "CORREL" | "PEARSON" | "RSQ" => {
            if ss_x == 0.0 || ss_y == 0.0 {
                return Err(FormulaError::Div0);
            }
            let correl = ss_xy / (ss_x * ss_y).sqrt();
            finite_number(if name == "RSQ" {
                correl * correl
            } else {
                correl
            })
        }
        "COVARIANCE.P" | "COVARIANCE.S" | "COVAR" => {
            let sample = name == "COVARIANCE.S";
            if count < if sample { 2.0 } else { 1.0 } {
                return Err(FormulaError::Div0);
            }
            let divisor = if sample { count - 1.0 } else { count };
            finite_number(ss_xy / divisor)
        }
        _ => Err(FormulaError::Unsupported(format!(
            "unsupported regression function {name}"
        ))),
    }
}

fn student_p_value(t_abs: f64, df: f64, tails: i64) -> f64 {
    let ib = betai(df / 2.0, 0.5, df / (df + t_abs * t_abs));
    let one_tail = 0.5 * ib;
    if tails == 1 { one_tail } else { 2.0 * one_tail }
}

/// CHISQ.TEST, T.TEST, F.TEST, Z.TEST and compatibility aliases.
#[inline(never)]
pub(super) fn hypothesis_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    if matches!(name, "Z.TEST" | "ZTEST") {
        arity(name, args, 2, 3)?;
        let numbers = collect_reference_numbers(&args[0], env)?;
        if numbers.is_empty() {
            return Err(FormulaError::NA);
        }
        let x = number_argument(&args[1], env)?;
        let count = numbers.len() as f64;
        let mean = numbers.iter().sum::<f64>() / count;
        let sigma = if let Some(expression) = args.get(2) {
            let sigma = number_argument(expression, env)?;
            if sigma <= 0.0 {
                return Err(FormulaError::Num);
            }
            sigma
        } else {
            if numbers.len() < 2 {
                return Err(FormulaError::Div0);
            }
            let variance = numbers
                .iter()
                .map(|number| {
                    let deviation = number - mean;
                    deviation * deviation
                })
                .sum::<f64>()
                / (count - 1.0);
            if !variance.is_finite() {
                return Err(FormulaError::Num);
            }
            if variance <= 0.0 {
                return Err(FormulaError::Div0);
            }
            variance.sqrt()
        };
        let z = (mean - x) / (sigma / count.sqrt());
        return finite_number(1.0 - normal_cdf(z));
    }

    if matches!(name, "CHISQ.TEST" | "CHITEST") {
        arity(name, args, 2, 2)?;
        let actual_matrix = calc_value_matrix(argument(&args[0], env)?);
        let expected_matrix = calc_value_matrix(argument(&args[1], env)?);
        if actual_matrix.len() != expected_matrix.len()
            || actual_matrix
                .iter()
                .zip(expected_matrix.iter())
                .any(|(left, right)| left.len() != right.len())
        {
            return Err(FormulaError::NA);
        }
        let rows = actual_matrix.len();
        let cols = actual_matrix.first().map(Vec::len).unwrap_or(0);
        if rows == 0 || cols == 0 || (rows == 1 && cols == 1) {
            return Err(FormulaError::NA);
        }
        let mut chi2 = 0.0;
        for (actual_row, expected_row) in actual_matrix.iter().zip(expected_matrix.iter()) {
            for (actual_value, expected_value) in actual_row.iter().zip(expected_row.iter()) {
                propagate_value_error(actual_value)?;
                propagate_value_error(expected_value)?;
                let actual_number = match actual_value {
                    Value::Number(number) => *number,
                    _ => return Err(FormulaError::Value),
                };
                let expected_number = match expected_value {
                    Value::Number(number) => *number,
                    _ => return Err(FormulaError::Value),
                };
                if expected_number == 0.0 {
                    return Err(FormulaError::Div0);
                }
                let delta = actual_number - expected_number;
                chi2 += delta * delta / expected_number;
            }
        }
        let df = if rows > 1 && cols > 1 {
            ((rows - 1) * (cols - 1)) as f64
        } else if rows == 1 {
            (cols - 1) as f64
        } else {
            (rows - 1) as f64
        };
        return finite_number(gamma_q(df / 2.0, chi2 / 2.0));
    }

    if matches!(name, "F.TEST" | "FTEST") {
        arity(name, args, 2, 2)?;
        let left = collect_reference_numbers(&args[0], env)?;
        let right = collect_reference_numbers(&args[1], env)?;
        if left.len() < 2 || right.len() < 2 {
            return Err(FormulaError::Div0);
        }
        let mean_l = left.iter().sum::<f64>() / left.len() as f64;
        let mean_r = right.iter().sum::<f64>() / right.len() as f64;
        let var_l = left
            .iter()
            .map(|number| {
                let deviation = number - mean_l;
                deviation * deviation
            })
            .sum::<f64>()
            / (left.len() - 1) as f64;
        let var_r = right
            .iter()
            .map(|number| {
                let deviation = number - mean_r;
                deviation * deviation
            })
            .sum::<f64>()
            / (right.len() - 1) as f64;
        if var_l == 0.0 || var_r == 0.0 {
            return Err(FormulaError::Div0);
        }
        let df1 = (left.len() - 1) as f64;
        let df2 = (right.len() - 1) as f64;
        let f_stat = var_l / var_r;
        let y = (df1 * f_stat) / (df1 * f_stat + df2);
        let cdf = betai(df1 / 2.0, df2 / 2.0, y);
        return finite_number((2.0 * cdf.min(1.0 - cdf)).min(1.0));
    }

    arity(name, args, 4, 4)?;
    let left = collect_reference_numbers(&args[0], env)?;
    let right = collect_reference_numbers(&args[1], env)?;
    let tails = number_argument(&args[2], env)?.floor() as i64;
    let test_type = number_argument(&args[3], env)?.floor() as i64;
    if !matches!(tails, 1 | 2) || !matches!(test_type, 1..=3) {
        return Err(FormulaError::Num);
    }
    if test_type == 1 {
        if left.len() != right.len() || left.is_empty() {
            return Err(FormulaError::NA);
        }
        let diffs: Vec<f64> = left.iter().zip(right.iter()).map(|(a, b)| a - b).collect();
        if diffs.len() < 2 {
            return Err(FormulaError::Div0);
        }
        let mean = diffs.iter().sum::<f64>() / diffs.len() as f64;
        let variance = diffs
            .iter()
            .map(|diff| {
                let deviation = diff - mean;
                deviation * deviation
            })
            .sum::<f64>()
            / (diffs.len() - 1) as f64;
        if variance <= 0.0 {
            return Err(FormulaError::Div0);
        }
        let t_stat = (mean / (variance / diffs.len() as f64).sqrt()).abs();
        return finite_number(student_p_value(t_stat, (diffs.len() - 1) as f64, tails));
    }
    if left.len() < 2 || right.len() < 2 {
        return Err(FormulaError::Div0);
    }
    let mean_l = left.iter().sum::<f64>() / left.len() as f64;
    let mean_r = right.iter().sum::<f64>() / right.len() as f64;
    let var_l = left
        .iter()
        .map(|number| {
            let deviation = number - mean_l;
            deviation * deviation
        })
        .sum::<f64>()
        / (left.len() - 1) as f64;
    let var_r = right
        .iter()
        .map(|number| {
            let deviation = number - mean_r;
            deviation * deviation
        })
        .sum::<f64>()
        / (right.len() - 1) as f64;
    if test_type == 2 {
        let df = (left.len() + right.len() - 2) as f64;
        let pooled = ((left.len() - 1) as f64 * var_l + (right.len() - 1) as f64 * var_r) / df;
        if pooled <= 0.0 {
            return Err(FormulaError::Div0);
        }
        let t_stat = ((mean_l - mean_r)
            / (pooled * (1.0 / left.len() as f64 + 1.0 / right.len() as f64)).sqrt())
        .abs();
        return finite_number(student_p_value(t_stat, df, tails));
    }
    let se2 = var_l / left.len() as f64 + var_r / right.len() as f64;
    if se2 <= 0.0 {
        return Err(FormulaError::Div0);
    }
    let t_stat = ((mean_l - mean_r) / se2.sqrt()).abs();
    let df = (se2 * se2)
        / ((var_l / left.len() as f64).powi(2) / (left.len() - 1) as f64
            + (var_r / right.len() as f64).powi(2) / (right.len() - 1) as f64);
    finite_number(student_p_value(t_stat, df, tails))
}

/// FISHER, FISHERINV, TRIMMEAN and MODE.MULT.
#[inline(never)]
pub(super) fn fisher_trimmean_mode_mult_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<CalcValue, FormulaError> {
    if matches!(name, "FISHER" | "FISHERINV") {
        arity(name, args, 1, 1)?;
        let number = number_argument(&args[0], env)?;
        let value = if name == "FISHER" {
            // Microsoft: #NUM! when |x| >= 1. Rust's .. range includes the start.
            if !(number > -1.0 && number < 1.0) {
                return Err(FormulaError::Num);
            }
            0.5 * ((1.0 + number) / (1.0 - number)).ln()
        } else {
            let e = (2.0 * number).exp();
            (e - 1.0) / (e + 1.0)
        };
        return finite_number(value).map(CalcValue::Scalar);
    }

    if name == "TRIMMEAN" {
        arity(name, args, 2, 2)?;
        let mut numbers = collect_reference_numbers(&args[0], env)?;
        if numbers.is_empty() {
            collect_numbers(&args[0], env, &mut numbers)?;
        }
        let percent = number_argument(&args[1], env)?;
        if numbers.is_empty() || !(0.0..1.0).contains(&percent) {
            return Err(FormulaError::Num);
        }
        let discard = ((numbers.len() as f64) * percent / 2.0).floor() as usize;
        if 2 * discard >= numbers.len() {
            return Err(FormulaError::Num);
        }
        numbers.sort_by(f64::total_cmp);
        let kept = &numbers[discard..numbers.len() - discard];
        return finite_number(kept.iter().sum::<f64>() / kept.len() as f64).map(CalcValue::Scalar);
    }

    arity(name, args, 1, 254)?;
    let mut numbers = Vec::new();
    for expression in args {
        collect_numbers(expression, env, &mut numbers)?;
    }
    let mut seen: HashMap<u64, (usize, usize)> = HashMap::new();
    for (index, number) in numbers.iter().enumerate() {
        let key = if *number == 0.0 { 0.0_f64 } else { *number }.to_bits();
        seen.entry(key).or_insert((0, index)).0 += 1;
    }
    let best = seen.values().map(|(count, _)| *count).max().unwrap_or(0);
    if best < 2 {
        return Err(FormulaError::NA);
    }
    let mut modes: Vec<(usize, f64)> = seen
        .into_iter()
        .filter(|(_, (count, _))| *count == best)
        .map(|(bits, (_, index))| (index, f64::from_bits(bits)))
        .collect();
    modes.sort_by_key(|(index, _)| *index);
    let rows: Vec<Vec<Value>> = modes
        .into_iter()
        .map(|(_, mode)| vec![Value::Number(mode)])
        .collect();
    ArrayValue::new(rows).map(CalcValue::Array)
}

pub(super) fn is_percentile_function(name: &str) -> bool {
    matches!(
        name,
        "PERCENTILE.INC"
            | "PERCENTILE.EXC"
            | "PERCENTILE"
            | "QUARTILE.INC"
            | "QUARTILE.EXC"
            | "QUARTILE"
            | "PERCENTRANK.INC"
            | "PERCENTRANK.EXC"
            | "PERCENTRANK"
    )
}

pub(super) fn is_regression_function(name: &str) -> bool {
    matches!(
        name,
        "SLOPE"
            | "INTERCEPT"
            | "FORECAST"
            | "FORECAST.LINEAR"
            | "RSQ"
            | "STEYX"
            | "PEARSON"
            | "CORREL"
            | "COVARIANCE.P"
            | "COVARIANCE.S"
            | "COVAR"
    )
}

pub(super) fn is_regression_array_function(name: &str) -> bool {
    matches!(name, "LINEST" | "LOGEST" | "TREND" | "GROWTH")
}

pub(super) fn is_database_function(name: &str) -> bool {
    matches!(
        name,
        "DSUM"
            | "DAVERAGE"
            | "DCOUNT"
            | "DCOUNTA"
            | "DGET"
            | "DMAX"
            | "DMIN"
            | "DPRODUCT"
            | "DSTDEV"
            | "DSTDEVP"
            | "DVAR"
            | "DVARP"
    )
}

pub(super) fn is_hypothesis_function(name: &str) -> bool {
    matches!(
        name,
        "CHISQ.TEST" | "CHITEST" | "T.TEST" | "TTEST" | "F.TEST" | "FTEST" | "Z.TEST" | "ZTEST"
    )
}

fn header_key(value: &Value) -> Option<String> {
    match value {
        Value::Text(text) if !text.is_empty() => Some(text.to_ascii_lowercase()),
        _ => None,
    }
}

fn parse_database_criterion(value: &Value) -> Result<Option<Criteria>, FormulaError> {
    match value {
        Value::Blank => Ok(None),
        Value::Text(text) if text.is_empty() => Ok(None),
        Value::Text(text)
            if !(text.starts_with("<=")
                || text.starts_with(">=")
                || text.starts_with("<>")
                || text.starts_with('=')
                || text.starts_with('<')
                || text.starts_with('>')
                || text.contains(['*', '?', '~'])) =>
        {
            parse_criteria(&CalcValue::Scalar(Value::Text(format!("{text}*")))).map(Some)
        }
        other => parse_criteria(&CalcValue::Scalar(other.clone())).map(Some),
    }
}

fn database_field_index(field: &Value, headers: &[Value]) -> Result<usize, FormulaError> {
    match field {
        Value::Error(error) => Err(error.clone()),
        Value::Number(number) => {
            let index = number.trunc() as i64;
            if index < 1 || index as usize > headers.len() {
                return Err(FormulaError::Value);
            }
            Ok((index as usize) - 1)
        }
        Value::Text(label) => {
            let key = label.to_ascii_lowercase();
            headers
                .iter()
                .position(|header| header_key(header).as_deref() == Some(key.as_str()))
                .ok_or(FormulaError::Value)
        }
        _ => Err(FormulaError::Value),
    }
}

fn database_matching_values(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Vec<Value>, FormulaError> {
    arity(name, args, 3, 3)?;
    let database = criteria_grid(&argument(&args[0], env)?, &args[0], env.sheet_name)?;
    let field = match argument(&args[1], env)? {
        CalcValue::Scalar(value) | CalcValue::Referenced(value) => value,
        CalcValue::Range(_) | CalcValue::Array(_) => return Err(FormulaError::Value),
    };
    let criteria = criteria_grid(&argument(&args[2], env)?, &args[2], env.sheet_name)?;
    if database.rows < 2 || criteria.rows < 2 {
        return Err(FormulaError::Value);
    }
    let db_headers = database.cells[..database.columns].to_vec();
    let field_index = database_field_index(&field, &db_headers)?;
    let header_map: Vec<Option<usize>> = (0..criteria.columns)
        .map(|column| {
            let key = header_key(&criteria.cells[column])?;
            db_headers
                .iter()
                .position(|header| header_key(header).as_deref() == Some(key.as_str()))
        })
        .collect();

    let mut matched = Vec::new();
    for record in 1..database.rows {
        let record_offset = record * database.columns;
        let mut row_matches = false;
        for criteria_row in 1..criteria.rows {
            let criteria_offset = criteria_row * criteria.columns;
            let mut and_match = true;
            for (column, db_column) in header_map.iter().enumerate() {
                let Some(db_column) = db_column else {
                    continue;
                };
                let criterion =
                    parse_database_criterion(&criteria.cells[criteria_offset + column])?;
                let Some(criterion) = criterion else {
                    continue;
                };
                if !criterion_matches(
                    &database.cells[record_offset + db_column],
                    &criterion,
                    &env.wildcard_work_remaining,
                )? {
                    and_match = false;
                    break;
                }
            }
            if and_match {
                row_matches = true;
                break;
            }
        }
        if row_matches {
            matched.push(database.cells[record_offset + field_index].clone());
        }
    }
    Ok(matched)
}

/// Excel database aggregate family over a criteria range (OR of AND rows).
#[inline(never)]
pub(super) fn database_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    let matched = database_matching_values(name, args, env)?;
    match name {
        "DGET" => match matched.as_slice() {
            [] => Err(FormulaError::Value),
            [value] => Ok(match value {
                Value::Blank => Value::Number(0.0),
                other => other.clone(),
            }),
            _ => Err(FormulaError::Num),
        },
        "DCOUNTA" => finite_number(
            matched
                .iter()
                .filter(|value| match value {
                    Value::Blank => false,
                    Value::Text(text) if text.is_empty() => false,
                    _ => true,
                })
                .count() as f64,
        ),
        "DCOUNT" => finite_number(
            matched
                .iter()
                .filter(|value| matches!(value, Value::Number(_)))
                .count() as f64,
        ),
        _ => {
            let mut numbers = Vec::new();
            for value in matched {
                match value {
                    Value::Error(error) => return Err(error),
                    Value::Number(number) => numbers.push(number),
                    _ => {}
                }
            }
            match name {
                "DSUM" => finite_number(numbers.iter().sum()),
                "DPRODUCT" => {
                    if numbers.is_empty() {
                        return finite_number(0.0);
                    }
                    finite_number(numbers.iter().product())
                }
                "DAVERAGE" => {
                    if numbers.is_empty() {
                        return Err(FormulaError::Div0);
                    }
                    finite_number(numbers.iter().sum::<f64>() / numbers.len() as f64)
                }
                "DMAX" => {
                    if numbers.is_empty() {
                        finite_number(0.0)
                    } else {
                        finite_number(numbers.into_iter().fold(f64::NEG_INFINITY, f64::max))
                    }
                }
                "DMIN" => {
                    if numbers.is_empty() {
                        finite_number(0.0)
                    } else {
                        finite_number(numbers.into_iter().fold(f64::INFINITY, f64::min))
                    }
                }
                "DSTDEV" | "DVAR" => variance_or_stdev(&numbers, true, name == "DSTDEV"),
                "DSTDEVP" | "DVARP" => variance_or_stdev(&numbers, false, name == "DSTDEVP"),
                _ => unreachable!("database_call name is closed"),
            }
        }
    }
}

fn optional_logical_argument(
    expression: Option<&Expr>,
    default: bool,
    env: &Environment<'_>,
) -> Result<bool, FormulaError> {
    let Some(expression) = expression else {
        return Ok(default);
    };
    if matches!(expression, Expr::Missing) {
        return Ok(default);
    }
    match argument(expression, env)? {
        CalcValue::Scalar(Value::Bool(flag)) | CalcValue::Referenced(Value::Bool(flag)) => Ok(flag),
        CalcValue::Scalar(Value::Blank) | CalcValue::Referenced(Value::Blank) => Ok(false),
        CalcValue::Scalar(Value::Number(number)) | CalcValue::Referenced(Value::Number(number)) => {
            Ok(number != 0.0)
        }
        CalcValue::Scalar(Value::Error(error)) | CalcValue::Referenced(Value::Error(error)) => {
            Err(error)
        }
        _ => Err(FormulaError::Value),
    }
}

fn collect_regression_matrix(
    expression: Option<&Expr>,
    env: &Environment<'_>,
) -> Result<Vec<Vec<f64>>, FormulaError> {
    let Some(expression) = expression else {
        return Err(FormulaError::Value);
    };
    if matches!(expression, Expr::Missing) {
        return Err(FormulaError::Value);
    }
    let matrix = calc_value_matrix(argument(expression, env)?);
    if matrix.is_empty() || matrix[0].is_empty() {
        return Err(FormulaError::NA);
    }
    let width = matrix[0].len();
    let mut rows = Vec::with_capacity(matrix.len());
    for row in matrix {
        if row.len() != width {
            return Err(FormulaError::Value);
        }
        let mut numbers = Vec::with_capacity(width);
        for value in row {
            match value {
                Value::Error(error) => return Err(error),
                Value::Number(number) => numbers.push(number),
                _ => return Err(FormulaError::Value),
            }
        }
        rows.push(numbers);
    }
    Ok(rows)
}

#[allow(clippy::type_complexity)]
fn regression_observation_design(
    ys_matrix: &[Vec<f64>],
    xs_matrix: Option<&[Vec<f64>]>,
) -> Result<(Vec<f64>, Vec<Vec<f64>>, bool), FormulaError> {
    let y_rows = ys_matrix.len();
    let y_cols = ys_matrix.first().map_or(0, Vec::len);
    if y_rows == 0 || y_cols == 0 {
        return Err(FormulaError::NA);
    }

    if y_cols == 1 {
        let ys: Vec<f64> = ys_matrix.iter().map(|row| row[0]).collect();
        let xs_rows = match xs_matrix {
            None => (1..=ys.len()).map(|index| vec![index as f64]).collect(),
            Some(xs) => {
                // Column known_y with a single-predictor row known_x.
                if xs.len() == 1 && xs[0].len() == ys.len() {
                    return Ok((ys, xs[0].iter().map(|value| vec![*value]).collect(), true));
                }
                if xs.len() != ys.len() {
                    return Err(FormulaError::Ref);
                }
                xs.to_vec()
            }
        };
        return Ok((ys, xs_rows, true));
    }

    if y_rows == 1 {
        let ys = ys_matrix[0].clone();
        let xs_rows = match xs_matrix {
            None => (1..=ys.len()).map(|index| vec![index as f64]).collect(),
            Some(xs) => {
                // Row known_y with a single-predictor column known_x.
                if xs.len() == ys.len() && xs.iter().all(|row| row.len() == 1) {
                    return Ok((ys, xs.iter().map(|row| vec![row[0]]).collect(), false));
                }
                if xs.is_empty() || xs[0].len() != ys.len() {
                    return Err(FormulaError::Ref);
                }
                let k = xs.len();
                (0..ys.len())
                    .map(|index| (0..k).map(|variable| xs[variable][index]).collect())
                    .collect()
            }
        };
        return Ok((ys, xs_rows, false));
    }

    let ys: Vec<f64> = ys_matrix.iter().flatten().copied().collect();
    let xs_rows = match xs_matrix {
        None => (1..=ys.len()).map(|index| vec![index as f64]).collect(),
        Some(xs) => {
            let flat: Vec<f64> = xs.iter().flatten().copied().collect();
            if flat.len() != ys.len() {
                return Err(FormulaError::Ref);
            }
            flat.into_iter().map(|value| vec![value]).collect()
        }
    };
    Ok((ys, xs_rows, true))
}

fn regression_new_x_rows(
    new_matrix: Option<&[Vec<f64>]>,
    known_xs_rows: &[Vec<f64>],
    y_was_column: bool,
) -> Result<Vec<Vec<f64>>, FormulaError> {
    let k = known_xs_rows.first().map_or(0, Vec::len);
    let Some(new_matrix) = new_matrix else {
        return Ok(known_xs_rows.to_vec());
    };
    if k == 1 {
        // Single-x: any rectangular new_x flattens (Workbook Forge profile).
        return Ok(new_matrix
            .iter()
            .flat_map(|row| row.iter().copied())
            .map(|value| vec![value])
            .collect());
    }
    if y_was_column {
        if new_matrix.is_empty() || new_matrix[0].len() != k {
            return Err(FormulaError::Ref);
        }
        if new_matrix.iter().any(|row| row.len() != k) {
            return Err(FormulaError::Value);
        }
        return Ok(new_matrix.to_vec());
    }
    // Row known_y's: each new_x row is one independent variable.
    if new_matrix.len() != k || new_matrix[0].is_empty() {
        return Err(FormulaError::Ref);
    }
    let width = new_matrix[0].len();
    if new_matrix.iter().any(|row| row.len() != width) {
        return Err(FormulaError::Value);
    }
    Ok((0..width)
        .map(|index| (0..k).map(|variable| new_matrix[variable][index]).collect())
        .collect())
}

#[allow(clippy::type_complexity)]
fn fit_line(
    ys: &[f64],
    xs: &[f64],
    const_term: bool,
) -> Result<(f64, f64, f64, f64, f64, f64, f64), FormulaError> {
    if ys.len() != xs.len() || ys.is_empty() {
        return Err(FormulaError::NA);
    }
    let count = ys.len() as f64;
    if const_term {
        let (_count, mean_x, mean_y, ss_x, ss_y, ss_xy) = regression_parts(ys, xs)?;
        let (slope, intercept) = if ss_x == 0.0 {
            (0.0, mean_y)
        } else {
            let slope = ss_xy / ss_x;
            (slope, mean_y - slope * mean_x)
        };
        let ssresid = ys
            .iter()
            .zip(xs.iter())
            .map(|(y, x)| {
                let residual = y - (slope * x + intercept);
                residual * residual
            })
            .sum::<f64>();
        Ok((slope, intercept, ssresid, ss_y, ss_x, mean_x, count))
    } else {
        let ss_xx = xs.iter().map(|x| x * x).sum::<f64>();
        let ss_xy = xs.iter().zip(ys.iter()).map(|(x, y)| x * y).sum::<f64>();
        let slope = if ss_xx == 0.0 { 0.0 } else { ss_xy / ss_xx };
        let intercept = 0.0;
        let ssresid = ys
            .iter()
            .zip(xs.iter())
            .map(|(y, x)| {
                let residual = y - slope * x;
                residual * residual
            })
            .sum::<f64>();
        let sstotal = ys.iter().map(|y| y * y).sum::<f64>();
        Ok((slope, intercept, ssresid, sstotal, ss_xx, 0.0, count))
    }
}

#[allow(clippy::type_complexity)]
fn fit_multiple(
    ys: &[f64],
    xs_rows: &[Vec<f64>],
    const_term: bool,
    want_stats: bool,
) -> Result<
    (
        Vec<f64>,
        Vec<(f64, f64)>,
        f64,
        f64,
        f64,
        Vec<Vec<f64>>,
        Vec<f64>,
        Vec<f64>,
        f64,
    ),
    FormulaError,
> {
    // With const TRUE, center predictors/y before normal equations so large
    // predictor offsets stay well-conditioned (observation anchors only when
    // subtraction preserves every value exactly). Column-scale predictors
    // before the rank floor so mixed units stay full-rank; transform coeffs
    // back. Residual/total SS use response-scaled coordinates plus y_scale so
    // tiny finite responses cannot underflow into a false perfect fit. Return
    // the scaled (X'X)^-1 (plus scales and means) only when want_stats so SE
    // can avoid materializing an unscaled covariance that may under/overflow.
    // Bound predictor count before O(k^2) allocation; rank-deficient → #NUM!.
    if ys.is_empty() || ys.len() != xs_rows.len() {
        return Err(FormulaError::NA);
    }
    let k = xs_rows.first().map_or(0, Vec::len);
    if k < 1 || xs_rows.iter().any(|row| row.len() != k) {
        return Err(FormulaError::Value);
    }
    let count = ys.len();
    if k > MATRIX_MAX_DIM {
        return Err(FormulaError::Num);
    }
    let params = if const_term { k + 1 } else { k };
    if count < params {
        return Err(FormulaError::Num);
    }
    let mut mean_x = vec![0.0; k];
    let constant_columns: Vec<bool> = if const_term {
        // Exact constant predictors are collinear with the intercept. Force a
        // zero centered column so scale normalization cannot magnify mean
        // roundoff (e.g. repeated 0.1) into a fake unit column.
        (0..k)
            .map(|column| {
                let first = xs_rows[0][column];
                xs_rows.iter().all(|row| row[column] == first)
            })
            .collect()
    } else {
        vec![false; k]
    };
    let anchors: Vec<f64>;
    let design_columns: Vec<Vec<f64>>;
    let anchor_y;
    let mean_shift_y;
    let working_y: Vec<f64>;
    let response_scale: f64;
    if const_term {
        // Subtract observation-sized anchors before averaging so means near
        // 1e16 (predictors or response) are not rounded away from the sample.
        // Per-column/y fallback when opposite-sign subtraction overflows.
        let mut shifted_columns: Vec<Vec<f64>> = Vec::with_capacity(k);
        let mut anchor_values = Vec::with_capacity(k);
        for column in 0..k {
            let column_values: Vec<f64> = xs_rows.iter().map(|row| row[column]).collect();
            let (anchor, shifted) = linest_anchor_shift(&column_values);
            anchor_values.push(anchor);
            shifted_columns.push(shifted);
        }
        anchors = anchor_values;
        design_columns = shifted_columns;
        let (anchor_y_value, shifted_y) = linest_anchor_shift(ys);
        anchor_y = anchor_y_value;
        // Form the mean in scaled units so opposite-sign totals near ±1.7e308
        // stay representable, then subtract in original units when finite.
        // Only when value−mean overflows (asymmetric opposite-sign y) keep the
        // scaled-centered working response and restore slopes afterward —
        // always scaling would underflow wide-range y (e.g. ±1e200 with ±1e-200).
        let scale_y = shifted_y
            .iter()
            .map(|value| value.abs())
            .fold(0.0_f64, f64::max);
        let scale_y = if scale_y == 0.0 { 1.0 } else { scale_y };
        let scaled_for_mean: Vec<f64> = shifted_y.iter().map(|value| value / scale_y).collect();
        let mean_scaled_y = linest_mean_of(&scaled_for_mean);
        mean_shift_y = mean_scaled_y * scale_y;
        let centered: Vec<f64> = shifted_y.iter().map(|value| value - mean_shift_y).collect();
        if centered.iter().any(|value| !value.is_finite()) {
            // Preserve exact ±1 for equal magnitudes and low bits for mixed magnitudes.
            response_scale = if shifted_y.iter().all(|v| *v == 0.0 || v.abs() == scale_y) {
                scale_y
            } else {
                linest_ldexp(1.0, linest_frexp(scale_y).1 - 1)
            };
            let mean_scaled_y = mean_shift_y / response_scale;
            working_y = shifted_y
                .iter()
                .map(|value| value / response_scale - mean_scaled_y)
                .collect();
        } else {
            response_scale = 1.0;
            working_y = centered;
        }
    } else {
        anchors = vec![0.0; k];
        design_columns = (0..k)
            .map(|column| xs_rows.iter().map(|row| row[column]).collect())
            .collect();
        anchor_y = 0.0;
        mean_shift_y = 0.0;
        working_y = ys.to_vec();
        response_scale = 1.0;
    }
    // Scale design columns before mean subtraction so huge finite predictors
    // (e.g. ±1.7e308 with a zero anchor) cannot overflow value−mean into Inf
    // before column scaling. X'X / X'y use frexp on unscaled design·y so tiny
    // predictors under a huge column scale are not lost to underflow.
    let mut scales = Vec::with_capacity(k);
    let mut mean_scaled = vec![0.0; k];
    let mut mean_shift = vec![0.0; k];
    for column in 0..k {
        if constant_columns[column] {
            scales.push(1.0);
            mean_x[column] = anchors[column];
            continue;
        }
        let scale = design_columns[column]
            .iter()
            .map(|value| value.abs())
            .fold(0.0_f64, f64::max);
        if scale == 0.0 {
            return Err(FormulaError::Num);
        }
        scales.push(scale);
        if const_term {
            let scaled_column: Vec<f64> = design_columns[column]
                .iter()
                .map(|value| value / scale)
                .collect();
            mean_scaled[column] = linest_mean_of(&scaled_column);
            mean_shift[column] = mean_scaled[column] * scale;
            mean_x[column] = anchors[column] + mean_shift[column];
        }
    }
    let design_x: Vec<Vec<f64>> = (0..count)
        .map(|row| (0..k).map(|column| design_columns[column][row]).collect())
        .collect();
    let scaled_x: Vec<Vec<f64>> = (0..count)
        .map(|row| {
            (0..k)
                .map(|column| {
                    if constant_columns[column] {
                        0.0
                    } else {
                        design_x[row][column] / scales[column] - mean_scaled[column]
                    }
                })
                .collect()
        })
        .collect();
    let working_x = design_x.clone();
    let sum_y = linest_compensated_sum(&working_y);
    let mut xtx = vec![vec![0.0; k]; k];
    let mut xty = vec![0.0; k];
    for a in 0..k {
        if constant_columns[a] {
            continue;
        }
        let factors_y: Vec<(f64, f64)> = design_x
            .iter()
            .zip(working_y.iter())
            .map(|(row, y)| (row[a], *y))
            .collect();
        let xty_raw = linest_sum_of_products_divided(&factors_y, scales[a]);
        xty[a] = xty_raw - mean_scaled[a] * sum_y;
        for b in 0..k {
            if constant_columns[b] {
                continue;
            }
            let factors_ab: Vec<(f64, f64)> = design_x.iter().map(|row| (row[a], row[b])).collect();
            let xtx_raw = linest_sum_of_products_scaled(&factors_ab, scales[a], scales[b]);
            let factors_a: Vec<(f64, f64)> = design_x.iter().map(|row| (row[a], 1.0)).collect();
            let factors_b: Vec<(f64, f64)> = design_x.iter().map(|row| (row[b], 1.0)).collect();
            let sum_da = linest_sum_of_products_divided(&factors_a, scales[a]);
            let sum_db = linest_sum_of_products_divided(&factors_b, scales[b]);
            xtx[a][b] = xtx_raw - mean_scaled[a] * sum_db - mean_scaled[b] * sum_da
                + (count as f64) * mean_scaled[a] * mean_scaled[b];
        }
    }
    // Microsoft drops collinear columns; this evaluator refuses singular multi-IV fits.
    let scaled_inverse = linest_matrix_inverse(&xtx)?;
    // Direct solve (not inv·xty): inv·xty can turn exact zeros into ~1e-16
    // noise that a huge response_scale then amplifies into bogus slopes.
    // When X'y intermediates overflow, skip the solve and frexp-fold slopes
    // from (inv·scaled_x)·y/x_scale (empty slopes_working → frexp residual path).
    let mut use_frexp_slopes = xty.iter().any(|value| !value.is_finite());
    let mut slopes_working: Vec<f64> = Vec::new();
    let mut slopes: Vec<f64> = Vec::new();
    if !use_frexp_slopes {
        match linest_solve(&xtx, &xty) {
            // Inverse already proved full rank; a solve Num here is overflow in
            // the elimination RHS (e.g. 1e308·2), so fall through to frexp slopes.
            Err(FormulaError::Num) => {
                use_frexp_slopes = true;
            }
            Err(error) => return Err(error),
            Ok(solved) => {
                slopes_working = solved;
                slopes = slopes_working
                    .iter()
                    .zip(scales.iter())
                    .map(|(slope_working, scale)| {
                        if response_scale != 1.0 && slope_working.is_finite() {
                            linest_sum_of_products_divided(
                                &[(*slope_working, response_scale)],
                                *scale,
                            )
                        } else {
                            slope_working / scale
                        }
                    })
                    .collect();
                use_frexp_slopes = slopes.iter().any(|slope| !slope.is_finite());
            }
        }
    }
    if use_frexp_slopes {
        slopes = (0..k)
            .map(|index| {
                let factors: Vec<(f64, f64)> = scaled_x
                    .iter()
                    .zip(working_y.iter())
                    .map(|(row, y)| {
                        let weight = scaled_inverse[index]
                            .iter()
                            .zip(row.iter())
                            .map(|(inv, x)| inv * x)
                            .sum::<f64>();
                        (weight, *y)
                    })
                    .collect();
                linest_scaled_dot(&factors, scales[index], 1.0, response_scale)
            })
            .collect();
        slopes_working = Vec::new();
    }
    if slopes.iter().any(|slope| !slope.is_finite()) {
        return Err(FormulaError::Num);
    }
    let intercept_factors = if const_term {
        // Frexp-aligned sum of (anchor_y, mean_shift_y, -slope*anchor,
        // -slope*mean_shift) so canceling huge slope*anchor products cannot
        // overflow before compensation, while low-order mix-magnitude terms
        // (e.g. 1e16+1) still survive the shared mantissa sum.
        let mut intercept_factors: Vec<(f64, f64)> = vec![(anchor_y, 1.0), (mean_shift_y, 1.0)];
        for (slope, anchor) in slopes.iter().zip(anchors.iter()) {
            intercept_factors.push((-slope, *anchor));
        }
        for (slope, shift) in slopes.iter().zip(mean_shift.iter()) {
            intercept_factors.push((-slope, *shift));
        }
        intercept_factors
    } else {
        Vec::new()
    };
    if !want_stats {
        // Coefficient-only: skip residual squares (can overflow for huge slopes)
        // and skip scaled-covariance packaging used only for SE.
        return Ok((
            slopes,
            intercept_factors,
            0.0,
            0.0,
            1.0,
            Vec::new(),
            Vec::new(),
            Vec::new(),
            count as f64,
        ));
    }
    // Sum-of-squares in working_y units so tiny finite y cannot underflow both
    // ssresid and sstotal to 0 (false perfect fit). When the response was
    // scale-centered, working_y is already O(1) and y_scale is response_scale
    // (never inner·response_scale, which overflows near ±1.7e308); otherwise
    // divide by max|working_y| as before. Stats restore sey / displayed SS via
    // y_scale; R² and F use the scale-free ratio.
    let (ssresid, sstotal, y_scale) = if response_scale != 1.0 {
        let ssresid = if !slopes_working.is_empty() {
            working_y
                .iter()
                .zip(scaled_x.iter())
                .map(|(y, scaled_row)| {
                    let yhat = slopes_working
                        .iter()
                        .zip(scaled_row.iter())
                        .map(|(slope, x)| slope * x)
                        .sum::<f64>();
                    let residual = y - yhat;
                    residual * residual
                })
                .sum::<f64>()
        } else {
            // Frexp residuals in scaled-centered coordinates (slopes were restored).
            working_y
                .iter()
                .zip(scaled_x.iter())
                .map(|(y, scaled_row)| {
                    let factors: Vec<(f64, f64)> = slopes
                        .iter()
                        .zip(scaled_row.iter())
                        .map(|(slope, x)| (slope / response_scale, *x))
                        .collect();
                    let yhat = linest_sum_of_products(&factors);
                    let residual = y - yhat;
                    residual * residual
                })
                .sum::<f64>()
        };
        let sstotal = working_y.iter().map(|y| y * y).sum::<f64>();
        (ssresid, sstotal, response_scale)
    } else {
        let y_scale = working_y
            .iter()
            .map(|value| value.abs())
            .fold(0.0_f64, f64::max);
        let y_scale = if y_scale == 0.0 { 1.0 } else { y_scale };
        let ssresid = if !slopes_working.is_empty() {
            working_y
                .iter()
                .zip(scaled_x.iter())
                .map(|(y, scaled_row)| {
                    let yhat = slopes_working
                        .iter()
                        .zip(scaled_row.iter())
                        .map(|(slope, x)| slope * x)
                        .sum::<f64>();
                    let residual = (y - yhat) / y_scale;
                    residual * residual
                })
                .sum::<f64>()
        } else {
            // Frexp residuals vs working_x so canceling huge slope*x cannot overflow.
            working_y
                .iter()
                .zip(working_x.iter())
                .map(|(y, working_row)| {
                    let factors: Vec<(f64, f64)> = slopes
                        .iter()
                        .zip(working_row.iter())
                        .map(|(slope, x)| (*slope, *x))
                        .collect();
                    let yhat = linest_sum_of_products(&factors);
                    let residual = (y - yhat) / y_scale;
                    residual * residual
                })
                .sum::<f64>()
        };
        let sstotal = working_y
            .iter()
            .map(|y| {
                let scaled = y / y_scale;
                scaled * scaled
            })
            .sum::<f64>();
        (ssresid, sstotal, y_scale)
    };
    // Keep the inverse in scaled units; SE divides by scales after sqrt so an
    // unrepresentable original-space covariance never blocks a representable SE.
    Ok((
        slopes,
        intercept_factors,
        ssresid,
        sstotal,
        y_scale,
        scaled_inverse,
        scales,
        mean_x,
        count as f64,
    ))
}

#[allow(clippy::too_many_arguments)]
fn linest_stats_array(
    slope: f64,
    intercept: f64,
    ssresid: f64,
    sstotal: f64,
    ss_x: f64,
    mean_x: f64,
    count: f64,
    const_term: bool,
) -> Vec<Vec<Value>> {
    let df = count - if const_term { 2.0 } else { 1.0 };
    let ssreg = sstotal - ssresid;
    // When df is non-positive, still return coefficients and pad the stats
    // block with #NUM! (Excel keeps the array shape; a top-level #NUM! would
    // disagree with Python and with INDEX into the stats block).
    let (sey, se_m, se_b, f_stat) = if df <= 0.0 || ssresid < 0.0 {
        let num = Value::Error(FormulaError::Num);
        (num.clone(), num.clone(), num.clone(), num)
    } else if ssresid == 0.0 {
        (
            Value::Number(0.0),
            Value::Number(0.0),
            if const_term {
                Value::Number(0.0)
            } else {
                Value::Error(FormulaError::NA)
            },
            Value::Error(FormulaError::Num),
        )
    } else {
        let sey = (ssresid / df).sqrt();
        let se_m = if ss_x > 0.0 {
            Value::Number(sey / ss_x.sqrt())
        } else {
            Value::Error(FormulaError::Num)
        };
        let se_b = if const_term {
            if ss_x > 0.0 {
                Value::Number(sey * (1.0 / count + (mean_x * mean_x) / ss_x).sqrt())
            } else {
                Value::Number(sey / count.sqrt())
            }
        } else {
            Value::Error(FormulaError::NA)
        };
        let f_stat = Value::Number((ssreg / 1.0) / (ssresid / df));
        (Value::Number(sey), se_m, se_b, f_stat)
    };
    let r2 = if sstotal == 0.0 { 1.0 } else { ssreg / sstotal };
    vec![
        vec![Value::Number(slope), Value::Number(intercept)],
        vec![se_m, se_b],
        vec![Value::Number(r2), sey],
        vec![f_stat, Value::Number(df)],
        vec![Value::Number(ssreg), Value::Number(ssresid)],
    ]
}

#[allow(clippy::too_many_arguments)]
fn linest_stats_array_multi(
    slopes: &[f64],
    intercept: f64,
    ssresid: f64,
    sstotal: f64,
    y_scale: f64,
    scaled_inverse: &[Vec<f64>],
    scales: &[f64],
    mean_x: &[f64],
    count: f64,
    const_term: bool,
) -> Vec<Vec<Value>> {
    // ssresid / sstotal are sums of squares of working_y / y_scale; y_scale
    // restores sey and displayed SS.
    let k = slopes.len();
    let width = k + 1;
    let df = count - if const_term { (k + 1) as f64 } else { k as f64 };
    // Multi-x normal equations leave tiny binary64 residuals on exact fits;
    // treat a residual negligible vs sstotal as a perfect fit (Workbook Forge profile).
    let ssresid = if ssresid > 0.0
        && ((sstotal > 0.0 && ssresid / sstotal < 1e-14) || (sstotal == 0.0 && ssresid < 1e-18))
    {
        0.0
    } else {
        ssresid
    };
    let ssreg = sstotal - ssresid;
    let na = Value::Error(FormulaError::NA);
    let (sey, mut se_values, f_stat) = if df <= 0.0 || ssresid < 0.0 {
        let num = Value::Error(FormulaError::Num);
        (num.clone(), vec![num.clone(); width], num)
    } else if ssresid == 0.0 {
        let mut se_values = vec![Value::Number(0.0); k];
        se_values.push(if const_term {
            Value::Number(0.0)
        } else {
            Value::Error(FormulaError::NA)
        });
        (
            Value::Number(0.0),
            se_values,
            Value::Error(FormulaError::Num),
        )
    } else {
        let sey = y_scale * (ssresid / df).sqrt();
        let mut se_values = Vec::with_capacity(width);
        for index in 0..k {
            let diag_scaled = scaled_inverse[index][index];
            let scale = scales[index];
            if scale == 0.0 || diag_scaled <= 0.0 {
                se_values.push(Value::Error(FormulaError::Num));
                continue;
            }
            // (sey * sqrt(diag_scaled)) / scale — never form diag_scaled/scale^2.
            let value = (sey * diag_scaled.sqrt()) / scale;
            se_values.push(if value.is_finite() {
                Value::Number(value)
            } else {
                Value::Error(FormulaError::Num)
            });
        }
        if const_term {
            let mut mean_scaled = Vec::with_capacity(k);
            let mut mean_ok = true;
            for column in 0..k {
                if scales[column] == 0.0 {
                    mean_ok = false;
                    break;
                }
                let shifted = mean_x[column] / scales[column];
                if !shifted.is_finite() {
                    mean_ok = false;
                    break;
                }
                mean_scaled.push(shifted);
            }
            if !mean_ok {
                se_values.push(Value::Error(FormulaError::Num));
            } else {
                let mean_quad = mean_scaled
                    .iter()
                    .enumerate()
                    .map(|(a, mean_a)| {
                        mean_a
                            * scaled_inverse[a]
                                .iter()
                                .zip(mean_scaled.iter())
                                .map(|(weight, mean_b)| weight * mean_b)
                                .sum::<f64>()
                    })
                    .sum::<f64>();
                let diag_b = 1.0 / count + mean_quad;
                se_values.push(if diag_b > 0.0 && diag_b.is_finite() {
                    let value = sey * diag_b.sqrt();
                    if value.is_finite() {
                        Value::Number(value)
                    } else {
                        Value::Error(FormulaError::Num)
                    }
                } else {
                    Value::Error(FormulaError::Num)
                });
            }
        } else {
            se_values.push(Value::Error(FormulaError::NA));
        }
        let f_stat = if k > 0 {
            Value::Number((ssreg / k as f64) / (ssresid / df))
        } else {
            Value::Error(FormulaError::Num)
        };
        (Value::Number(sey), se_values, f_stat)
    };
    let r2 = if sstotal == 0.0 { 1.0 } else { ssreg / sstotal };
    // Restore original-space SS without materializing y_scale² (overflows near
    // 1e154 even when value*scale² fits). May still underflow below binary64;
    // R²/sey/F already used scaled units.
    let ssreg_out = linest_mul_by_square(ssreg, y_scale);
    let ssresid_out = linest_mul_by_square(ssresid, y_scale);
    let mut coeff_row: Vec<Value> = slopes
        .iter()
        .rev()
        .map(|slope| Value::Number(*slope))
        .collect();
    coeff_row.push(Value::Number(intercept));
    let seb = se_values.pop().unwrap_or(Value::Error(FormulaError::NA));
    se_values.reverse();
    se_values.push(seb);
    let pad = vec![na; width.saturating_sub(2)];
    let mut row3 = vec![Value::Number(r2), sey];
    row3.extend(pad.iter().cloned());
    let mut row4 = vec![f_stat, Value::Number(df)];
    row4.extend(pad.iter().cloned());
    let mut row5 = vec![Value::Number(ssreg_out), Value::Number(ssresid_out)];
    row5.extend(pad);
    vec![coeff_row, se_values, row3, row4, row5]
}

/// LINEST/LOGEST coefficient arrays and TREND/GROWTH predictions.
#[inline(never)]
pub(super) fn regression_array_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<CalcValue, FormulaError> {
    arity(name, args, 1, 4)?;

    let ys_matrix = collect_regression_matrix(Some(&args[0]), env)?;
    let xs_matrix = if args
        .get(1)
        .is_some_and(|expression| !matches!(expression, Expr::Missing))
    {
        Some(collect_regression_matrix(args.get(1), env)?)
    } else {
        None
    };
    let (ys, xs_rows, y_was_column) =
        regression_observation_design(&ys_matrix, xs_matrix.as_deref())?;
    let multi = xs_rows.first().map_or(0, Vec::len) > 1;

    if matches!(name, "TREND" | "GROWTH") {
        let new_matrix = if args
            .get(2)
            .is_some_and(|expression| !matches!(expression, Expr::Missing))
        {
            Some(collect_regression_matrix(args.get(2), env)?)
        } else {
            None
        };
        let new_rows = regression_new_x_rows(new_matrix.as_deref(), &xs_rows, y_was_column)?;
        let const_term = optional_logical_argument(args.get(3), true, env)?;
        let response = if name == "GROWTH" {
            if ys.iter().any(|y| *y <= 0.0) {
                return Err(FormulaError::Num);
            }
            ys.iter().map(|y| y.ln()).collect::<Vec<_>>()
        } else {
            ys
        };
        let mut predicted = if multi {
            let (slopes, mut factors, ..) = fit_multiple(&response, &xs_rows, const_term, false)?;
            // Fold x with the training anchors and mean shifts in one expansion.
            // Rounding the intercept first loses small responses at large offsets.
            let intercept_len = factors.len();
            new_rows
                .iter()
                .map(|row| {
                    factors.truncate(intercept_len);
                    factors.extend(slopes.iter().copied().zip(row.iter().copied()));
                    linest_sum_of_products(&factors)
                })
                .collect::<Vec<_>>()
        } else {
            let xs: Vec<f64> = xs_rows.iter().map(|row| row[0]).collect();
            let (slope, intercept, ..) = fit_line(&response, &xs, const_term)?;
            new_rows
                .iter()
                .map(|row| intercept + slope * row[0])
                .collect::<Vec<_>>()
        };
        if name == "GROWTH" {
            // Exponentiating the slopes first rounds tiny log slopes to zero growth.
            for value in &mut predicted {
                *value = value.exp();
            }
        }
        if predicted.iter().any(|value| !value.is_finite()) {
            return Err(FormulaError::Num);
        }
        // Single-x always returns a column (profile). Multi-x follows known_y orientation.
        let rows = if multi && !y_was_column {
            vec![predicted.into_iter().map(Value::Number).collect::<Vec<_>>()]
        } else {
            predicted
                .into_iter()
                .map(|value| vec![Value::Number(value)])
                .collect()
        };
        return ArrayValue::new(rows).map(CalcValue::Array);
    }

    let const_term = optional_logical_argument(args.get(2), true, env)?;
    let stats = optional_logical_argument(args.get(3), false, env)?;

    if name == "LINEST" {
        if !multi {
            let xs: Vec<f64> = xs_rows.iter().map(|row| row[0]).collect();
            let (slope, intercept, ssresid, sstotal, ss_x, mean_x, count) =
                fit_line(&ys, &xs, const_term)?;
            if !stats {
                return ArrayValue::new(vec![vec![Value::Number(slope), Value::Number(intercept)]])
                    .map(CalcValue::Array);
            }
            let rows = linest_stats_array(
                slope, intercept, ssresid, sstotal, ss_x, mean_x, count, const_term,
            );
            return ArrayValue::new(rows).map(CalcValue::Array);
        }
        let (
            slopes,
            intercept_factors,
            ssresid,
            sstotal,
            y_scale,
            scaled_inverse,
            scales,
            mean_x,
            count,
        ) = fit_multiple(&ys, &xs_rows, const_term, stats)?;
        let intercept = linest_sum_of_products(&intercept_factors);
        if !intercept.is_finite() {
            return Err(FormulaError::Num);
        }
        if !stats {
            let mut row: Vec<Value> = slopes
                .iter()
                .rev()
                .map(|slope| Value::Number(*slope))
                .collect();
            row.push(Value::Number(intercept));
            return ArrayValue::new(vec![row]).map(CalcValue::Array);
        }
        let rows = linest_stats_array_multi(
            &slopes,
            intercept,
            ssresid,
            sstotal,
            y_scale,
            &scaled_inverse,
            &scales,
            &mean_x,
            count,
            const_term,
        );
        return ArrayValue::new(rows).map(CalcValue::Array);
    }

    if name == "LOGEST" {
        if ys.iter().any(|y| *y <= 0.0) {
            return Err(FormulaError::Num);
        }
        let log_ys: Vec<f64> = ys.iter().map(|y| y.ln()).collect();
        if !multi {
            let xs: Vec<f64> = xs_rows.iter().map(|row| row[0]).collect();
            let (log_m, log_b, ssresid, sstotal, ss_x, mean_x, count) =
                fit_line(&log_ys, &xs, const_term)?;
            let slope = log_m.exp();
            let intercept = if const_term { log_b.exp() } else { 1.0 };
            if !slope.is_finite() || !intercept.is_finite() {
                return Err(FormulaError::Num);
            }
            if !stats {
                return ArrayValue::new(vec![vec![Value::Number(slope), Value::Number(intercept)]])
                    .map(CalcValue::Array);
            }
            let mut rows = linest_stats_array(
                log_m, log_b, ssresid, sstotal, ss_x, mean_x, count, const_term,
            );
            rows[0] = vec![Value::Number(slope), Value::Number(intercept)];
            return ArrayValue::new(rows).map(CalcValue::Array);
        }
        let (
            log_slopes,
            intercept_factors,
            ssresid,
            sstotal,
            y_scale,
            scaled_inverse,
            scales,
            mean_x,
            count,
        ) = fit_multiple(&log_ys, &xs_rows, const_term, stats)?;
        let log_b = linest_sum_of_products(&intercept_factors);
        let slopes: Vec<f64> = log_slopes.iter().map(|value| value.exp()).collect();
        let intercept = if const_term { log_b.exp() } else { 1.0 };
        if !log_b.is_finite() || !intercept.is_finite() || slopes.iter().any(|s| !s.is_finite()) {
            return Err(FormulaError::Num);
        }
        if !stats {
            let mut row: Vec<Value> = slopes
                .iter()
                .rev()
                .map(|slope| Value::Number(*slope))
                .collect();
            row.push(Value::Number(intercept));
            return ArrayValue::new(vec![row]).map(CalcValue::Array);
        }
        let mut rows = linest_stats_array_multi(
            &log_slopes,
            log_b,
            ssresid,
            sstotal,
            y_scale,
            &scaled_inverse,
            &scales,
            &mean_x,
            count,
            const_term,
        );
        let mut coeff_row: Vec<Value> = slopes
            .iter()
            .rev()
            .map(|slope| Value::Number(*slope))
            .collect();
        coeff_row.push(Value::Number(intercept));
        rows[0] = coeff_row;
        return ArrayValue::new(rows).map(CalcValue::Array);
    }

    Err(FormulaError::Name)
}

// TVM payment family (peeled from lib.rs eval_call helpers).

pub(super) fn tvm_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 3, 5)?;
    let may_omit_payment = matches!(name, "FV" | "PV")
        && args
            .get(3)
            .is_some_and(|endpoint| !matches!(endpoint, Expr::Missing));
    let mut values = number_arguments_with_omitted(args, env, |index| {
        index >= 3 || (index == 2 && may_omit_payment)
    })?;
    if values.iter().any(|number| !number.is_finite()) {
        return Err(FormulaError::Num);
    }
    values.resize(5, 0.0);
    let values: [f64; 5] = values.try_into().expect("TVM arity was checked above");
    tvm_values(name, values)
}

fn tvm_values(name: &str, values: [f64; 5]) -> Result<Value, FormulaError> {
    let [rate, nper, cash_input, endpoint_value, payment_type] = values;
    if values.iter().any(|value| !value.is_finite()) {
        return Err(FormulaError::Num);
    }
    if rate <= -1.0 {
        return Err(FormulaError::Num);
    }
    if nper < 0.0 {
        return Err(FormulaError::Num);
    }
    if payment_type != 0.0 && payment_type != 1.0 {
        return Err(FormulaError::Num);
    }

    let result = if rate == 0.0 {
        match name {
            "FV" | "PV" => -(endpoint_value + cash_input * nper),
            "PMT" if nper == 0.0 => return Err(FormulaError::Div0),
            "PMT" => -(cash_input + endpoint_value) / nper,
            _ => return Err(FormulaError::Name),
        }
    } else {
        let exponent = nper * rate.ln_1p();
        if !exponent.is_finite() {
            return Err(FormulaError::Num);
        }
        let payment_factor = 1.0 + rate * payment_type;
        if !payment_factor.is_finite() {
            return Err(FormulaError::Num);
        }
        match name {
            "FV" => {
                let growth = exponent.exp();
                let annuity = exponent.exp_m1() / rate;
                -(endpoint_value * growth + cash_input * payment_factor * annuity)
            }
            "PV" => {
                let discount = (-exponent).exp();
                let annuity = -(-exponent).exp_m1() / rate * payment_factor;
                -(endpoint_value * discount + cash_input * annuity)
            }
            "PMT" => {
                let discount = (-exponent).exp();
                let annuity = -(-exponent).exp_m1() / rate * payment_factor;
                if annuity == 0.0 {
                    return Err(FormulaError::Div0);
                }
                -(cash_input + endpoint_value * discount) / annuity
            }
            _ => return Err(FormulaError::Name),
        }
    };
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(Value::Number(result))
}

pub(super) fn payment_component_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 4, 6)?;
    let mut values = number_arguments_with_omitted(args, env, |index| index >= 4)?;
    if values.iter().any(|number| !number.is_finite()) {
        return Err(FormulaError::Num);
    }
    values.resize(6, 0.0);
    let values: [f64; 6] = values
        .try_into()
        .expect("IPMT/PPMT arity was checked above");
    payment_component_values(name, values)
}

fn payment_component_values(name: &str, values: [f64; 6]) -> Result<Value, FormulaError> {
    let [
        rate,
        period,
        nper,
        present_value,
        future_value,
        payment_type,
    ] = values;
    if rate <= -1.0 || (payment_type != 0.0 && payment_type != 1.0) {
        return Err(FormulaError::Num);
    }
    if period < 1.0 || period > nper {
        return Err(FormulaError::Num);
    }

    let pmt_due = match tvm_values(
        "PMT",
        [rate, nper, present_value, future_value, payment_type],
    )? {
        Value::Number(value) => value,
        _ => return Err(FormulaError::Value),
    };
    if rate == 0.0 {
        return Ok(Value::Number(if name == "IPMT" { 0.0 } else { pmt_due }));
    }
    let pmt_end = if payment_type == 0.0 {
        pmt_due
    } else {
        match tvm_values("PMT", [rate, nper, present_value, future_value, 0.0])? {
            Value::Number(value) => value,
            _ => return Err(FormulaError::Value),
        }
    };
    let exponent = (period - 1.0) * rate.ln_1p();
    if !exponent.is_finite() {
        return Err(FormulaError::Num);
    }
    let previous_growth = exponent.exp();
    let previous_growth_delta = exponent.exp_m1();
    if !previous_growth.is_finite() || !previous_growth_delta.is_finite() {
        return Err(FormulaError::Num);
    }
    let interest_end = -(present_value * rate * previous_growth + pmt_end * previous_growth_delta);
    let interest = if payment_type == 1.0 {
        if period == 1.0 {
            0.0
        } else {
            interest_end / (1.0 + rate)
        }
    } else {
        interest_end
    };
    let result = if name == "IPMT" {
        interest
    } else {
        pmt_due - interest
    };
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(Value::Number(result))
}

pub(super) fn cumulative_payment_call(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    arity(name, args, 6, 6)?;
    let values = number_arguments(args, env)?;
    if values.iter().any(|number| !number.is_finite()) {
        return Err(FormulaError::Num);
    }
    let values: [f64; 6] = values
        .try_into()
        .expect("cumulative payment arity was checked above");
    cumulative_payment_values(name, values)
}

fn cumulative_payment_values(name: &str, values: [f64; 6]) -> Result<Value, FormulaError> {
    let [
        rate,
        nper,
        present_value,
        start_period,
        end_period,
        payment_type,
    ] = values;
    if rate <= 0.0 || nper <= 0.0 || present_value <= 0.0 {
        return Err(FormulaError::Num);
    }
    if start_period < 1.0 || end_period < 1.0 || start_period > end_period {
        return Err(FormulaError::Num);
    }
    if payment_type != 0.0 && payment_type != 1.0 {
        return Err(FormulaError::Num);
    }
    const MAX_EXACT_PERIOD: f64 = 9_007_199_254_740_992.0;
    if end_period > nper || end_period > MAX_EXACT_PERIOD {
        return Err(FormulaError::Num);
    }

    let first_period = start_period.ceil();
    let last_period = end_period.floor();
    if first_period > last_period {
        return Ok(Value::Number(0.0));
    }
    let period_count = last_period - first_period + 1.0;

    let log_growth = rate.ln_1p();
    let horizon = nper * rate;
    let interest_first = if payment_type == 1.0 {
        first_period.max(2.0)
    } else {
        first_period
    };
    let cumulative_interest = if name != "CUMIPMT" || interest_first > last_period {
        0.0
    } else {
        let interest_count = last_period - interest_first + 1.0;
        let mut result = if horizon < 1e-12 {
            // The closed form approaches an average-balance limit here. Using
            // it directly avoids cancellation among tiny logarithmic terms.
            let midpoint_before_payment = (interest_first - 1.0) + (interest_count - 1.0) / 2.0;
            let remaining_fraction = (nper - midpoint_before_payment) / nper;
            let interest_factor = interest_count * remaining_fraction;
            -present_value * rate * interest_factor
        } else {
            let first_exponent = (interest_first - 1.0 - nper) * log_growth;
            let range_log = interest_count * log_growth;
            let denominator_log = -(-nper * log_growth).exp_m1();
            let log_average = first_exponent + log_exprel(range_log) + log_log1p_over_rate(rate);
            let interest_weight = -interest_count * log_average.exp_m1();
            -present_value * rate * interest_weight / denominator_log
        };
        if payment_type == 1.0 {
            result /= 1.0 + rate;
        }
        if !result.is_finite() {
            return Err(FormulaError::Num);
        }
        result
    };

    let cumulative_principal = if name != "CUMPRINC" {
        0.0
    } else if horizon < 1e-12 {
        -present_value * (period_count / nper)
    } else {
        let principal_first = if payment_type == 1.0 {
            first_period.max(2.0)
        } else {
            first_period
        };
        let mut result = 0.0;
        if principal_first <= last_period {
            let principal_count = last_period - principal_first + 1.0;
            let principal_range_log = principal_count * log_growth;
            let log_principal_magnitude = present_value.ln()
                + (last_period - nper) * log_growth
                + log1mexp_negative(principal_range_log)
                - log1mexp_negative(nper * log_growth);
            result = -log_principal_magnitude.exp();
            if payment_type == 1.0 {
                result /= 1.0 + rate;
            }
        }
        if payment_type == 1.0 && first_period <= 1.0 && last_period >= 1.0 {
            let payment_due = match tvm_values("PMT", [rate, nper, present_value, 0.0, 1.0])? {
                Value::Number(value) => value,
                _ => return Err(FormulaError::Value),
            };
            result += payment_due;
        }
        result
    };
    let result = if name == "CUMIPMT" {
        cumulative_interest
    } else {
        cumulative_principal
    };
    if !result.is_finite() {
        return Err(FormulaError::Num);
    }
    Ok(Value::Number(result))
}

fn log_exprel(value: f64) -> f64 {
    if value < 1e-4 {
        let square = value * value;
        value / 2.0 + square / 24.0 - square * square / 2880.0
            + square * square * square / 181_440.0
    } else if value > 50.0 {
        value + (-(-value).exp()).ln_1p() - value.ln()
    } else {
        (value.exp_m1() / value).ln()
    }
}

fn log_log1p_over_rate(rate: f64) -> f64 {
    if rate < 1e-4 {
        let square = rate * rate;
        -rate / 2.0 + 5.0 * square / 24.0 - square * rate / 8.0 + 251.0 * square * square / 2880.0
    } else {
        (rate.ln_1p() / rate).ln()
    }
}

fn log1mexp_negative(value: f64) -> f64 {
    if value <= std::f64::consts::LN_2 {
        (-(-value).exp_m1()).ln()
    } else {
        (-(-value).exp()).ln_1p()
    }
}

// NPER, depreciation (SLN/SYD/DB/DDB/VDB), and WORKINGDAY*/NETWORKDAYS*
// family (peeled from lib.rs eval_call helpers).

pub(super) fn nper_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("NPER", args, 3, 5)?;
    let mut values = number_arguments_with_omitted(args, env, |index| index >= 3)?;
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

pub(super) fn depreciation_call(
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

    let values = number_arguments(args, env)?;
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

pub(super) fn vdb_call(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    arity("VDB", args, 5, 7)?;
    let raw_values = scalar_arguments_with_omitted(args, env, |index| index >= 5)?;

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
pub(super) fn working_day_call(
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
    let start = argument(&args[0], env)?;
    let second = argument(&args[1], env)?;
    let weekend_arg = if international {
        match args.get(2) {
            None | Some(Expr::Missing) => None,
            Some(expression) => Some(argument(expression, env)?),
        }
    } else {
        None
    };
    let holiday_arg = match args.get(holiday_index) {
        None | Some(Expr::Missing) => None,
        Some(expression) => Some(argument(expression, env)?),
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

// AMORLINC / AMORDEGRC (peeled from lib.rs).

pub(super) fn amortization_call(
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
            _ => match argument(expression, env)? {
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

// MOD / QUOTIENT (peeled from lib.rs eval_call match arms). Caller keeps
// arity / positional range-refuse / first-error / flatten in lib.rs.

pub(super) fn mod_quotient_call(name: &str, flat: &[Value]) -> Result<Value, FormulaError> {
    match name {
        "MOD" => {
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
            if result.is_finite() {
                Ok(Value::Number(result))
            } else {
                Err(FormulaError::Num)
            }
        }
        "QUOTIENT" => {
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
                Ok(Value::Number(round_to_whole(quotient, "toward-zero")))
            } else {
                Err(FormulaError::Num)
            }
        }
        _ => Err(FormulaError::Unsupported(format!("function {name}"))),
    }
}

// Positional text/date family (peeled from lib.rs eval_call match arms).
// Callers keep the positional range-refuse / first-error / convert gate in
// lib.rs and pass already-flattened scalar Values.

pub(super) fn positional_text_date_call(
    name: &str,
    args: &[Expr],
    flat: &[Value],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
    match name {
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
            Ok(Value::Text(out))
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
            Ok(Value::Text(chars[begin..end].iter().collect()))
        }
        "LEN" => {
            arity(name, args, 1, 1)?;
            Ok(Value::Number(
                to_text(&one(name, flat)?)?.chars().count() as f64
            ))
        }
        "UPPER" | "LOWER" => {
            arity(name, args, 1, 1)?;
            let value = one(name, flat)?;
            propagate_value_error(&value)?;
            let text = to_text(&value)?;
            Ok(Value::Text(if name == "UPPER" {
                text.to_uppercase()
            } else {
                text.to_lowercase()
            }))
        }
        "TRIM" => {
            arity(name, args, 1, 1)?;
            let value = one(name, flat)?;
            propagate_value_error(&value)?;
            let text = to_text(&value)?;
            let normalized = text
                .split(' ')
                .filter(|part| !part.is_empty())
                .collect::<Vec<_>>()
                .join(" ");
            Ok(Value::Text(normalized))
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
            Ok(Value::Text(output))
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
            Ok(Value::Number(position as f64))
        }
        "DATE" => {
            arity(name, args, 3, 3)?;
            date_value(
                to_number(&flat[0])? as i32,
                to_number(&flat[1])? as i32,
                to_number(&flat[2])? as i32,
            )
        }
        "MONTH" | "DAY" | "YEAR" => {
            arity(name, args, 1, 1)?;
            let serial = to_number(&one(name, flat)?)?;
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
            Ok(Value::Number(value as f64))
        }
        "DAYS" => {
            arity(name, args, 2, 2)?;
            let end_date = to_number(&flat[0])?;
            let start_date = to_number(&flat[1])?;
            excel_serial_ymd(end_date)?;
            excel_serial_ymd(start_date)?;
            let difference = end_date - start_date;
            if difference.is_finite() {
                Ok(Value::Number(difference))
            } else {
                Err(FormulaError::Num)
            }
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
            Ok(Value::Number(
                excel_ymd_to_serial(target_year, target_month, target_day)? as f64,
            ))
        }
        _ => Err(FormulaError::Unsupported(format!("function {name}"))),
    }
}

// TEXTBEFORE / TEXTAFTER extract (peeled from lib.rs). TEXTSPLIT keeps its
// early Call arm in lib.rs and calls text_delimiter_matches here.

pub(super) fn text_extract(
    name: &str,
    args: &[Expr],
    env: &Environment<'_>,
) -> Result<Value, FormulaError> {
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

fn text_extract_fallback(args: &[Expr], env: &Environment<'_>) -> Result<Value, FormulaError> {
    match args.get(5) {
        None | Some(Expr::Missing) => Ok(Value::Error(FormulaError::NA)),
        Some(expression) => eval_scalar(expression, env),
    }
}

pub(super) fn text_delimiter_matches(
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

#[cfg(test)]
mod excel_regex_profile_tests {
    use super::{expand_excel_regex_replacement, regex_profile_refused};
    use regex::Regex;

    #[test]
    fn escaped_unicode_literals_preserve_utf8_boundaries() {
        for pattern in [r"\é[\😃]\w", r"[\é]\😃\w"] {
            let compiled = super::compile_excel_regex(pattern, false).unwrap();
            assert!(compiled.is_match("é😃a"));
            assert!(!compiled.is_match("é😃!"));
        }
    }

    #[test]
    fn refuses_pcre_named_groups_and_nested_quantified_groups() {
        assert!(regex_profile_refused(r"(?<y>[0-9]{4})"));
        assert!(regex_profile_refused(r"(?<=a)x"));
        assert!(regex_profile_refused(r"(?<!a)x"));
        assert!(regex_profile_refused(r"(a+)+$"));
        assert!(regex_profile_refused(r"(?:a+)+"));
        assert!(regex_profile_refused(r"a++"));
        assert!(!regex_profile_refused(r"(?:ab)+"));
        assert!(!regex_profile_refused(r"(?P<y>[0-9]{4})"));
        assert!(!regex_profile_refused(r"([0-9]{4})"));
        assert!(!regex_profile_refused(r"\++"));
        assert!(!regex_profile_refused(r"[?+]"));
        assert!(!regex_profile_refused(r"[]$]"));
        assert!(!regex_profile_refused(r"[^]$]"));
    }

    #[test]
    fn expands_dollar_n_like_python_not_named_capture_tails() {
        let compiled = Regex::new("(a)").unwrap();
        let caps = compiled.captures("a").unwrap();
        assert_eq!(expand_excel_regex_replacement("$1x", &caps), "ax");
        assert_eq!(expand_excel_regex_replacement("$$", &caps), "$");
        assert_eq!(expand_excel_regex_replacement("${1}", &caps), "${1}");
    }

    #[test]
    fn includes_adjacent_empty_matches_like_python_finditer() {
        let compiled = Regex::new("a*").unwrap();
        let texts = super::excel_regex_find_texts(&compiled, "a");
        assert_eq!(texts, vec!["a".to_string(), String::new()]);
        let caps = super::excel_regex_captures(&compiled, "a");
        assert_eq!(caps.len(), 2);
        assert_eq!(caps[0].get(0).unwrap().as_str(), "a");
        assert_eq!(caps[1].get(0).unwrap().as_str(), "");
    }

    #[test]
    fn ascii_word_class_excludes_unicode_numerics() {
        let compiled = super::compile_excel_regex(r"\w", false).unwrap();
        assert!(compiled.is_match("a"));
        assert!(compiled.is_match("1"));
        assert!(compiled.is_match("_"));
        assert!(!compiled.is_match("²"));
        assert!(!compiled.is_match("é"));
    }

    #[test]
    fn unicode_safe_dot_and_complements_still_compile() {
        // Global unicode(false) rejects these (invalid UTF-8 in byte mode).
        let dot = super::compile_excel_regex(r".", false).unwrap();
        assert!(dot.is_match("a"));
        assert!(dot.is_match("²"));
        let negated = super::compile_excel_regex(r"[^a]", false).unwrap();
        assert!(negated.is_match("b"));
        assert!(!negated.is_match("a"));
        let nonword = super::compile_excel_regex(r"\W", false).unwrap();
        assert!(nonword.is_match("!"));
        assert!(!nonword.is_match("a"));
        assert!(nonword.is_match("²"));
    }
}
