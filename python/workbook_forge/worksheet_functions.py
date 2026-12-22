"""Text (including REGEX*), lookup, aggregate/stat, cash-flow, simple-financial,
discount/maturity, coupon-bond, SUBTOTAL/AGGREGATE, math/engineering leftovers,
base conversion, array-shaping, scalar math (including trigonometry),
bitwise/BASE helpers, XOR, NPER, depreciation/VDB, WORKINGDAY*/NETWORKDAYS*,
TVM payment family (FV/PV/PMT/IPMT/PPMT/CUM*), AMORLINC/AMORDEGRC,
positional text/date (LEFT…EOMONTH), TEXTBEFORE/TEXTAFTER (+ shared
delimiter matches used by TEXTSPLIT), MOD/QUOTIENT, coupon day-count
(`DAYS360`/`YEARFRAC`/`COUP*` + schedule / serial helpers), and
TEXTJOIN/CONCAT plus the shared bounded join kernel.

Twin of the matching slice in ``rust/src/worksheet_functions.rs``.
FILTER/SORT/UNIQUE/SEQUENCE/TEXTSPLIT stay in ``__init__``; TRANSPOSE and the
dynamic-array shaping family (including WRAP*/SORTBY/TRIMRANGE) live here.
Public evaluate APIs remain on the package root.
"""

from __future__ import annotations

import decimal
from bisect import bisect_left, bisect_right
from datetime import date, timedelta
import math
import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .xml_patterns import XMLPatternError, parse_xml

from . import (
    ARRAY_VALUE_ELEMENTS,
    ArrayValue,
    ErrorValue,
    FormulaReference,
    MAX_TEXT_LENGTH_UNITS,
    Scalar,
    _CELL_RE,
    _Criterion,
    _MAX_EXCEL_DATE_SERIAL,
    _MAX_EXACT_DEPRECIATION_PERIOD,
    _Node,
    _Range,
    _Referenced,
    _WildcardBudget,
    _arity,
    _arity_range,
    _as_range,
    _binary64,
    _number,
    _steps_to,
    _BOUNDARY_STEPS,
    _canonical_function_name,
    _cell_value,
    _check_text_result,
    _column_name,
    _coordinate,
    _criterion_matches,
    _date_time_text_call,
    _date_to_excel_serial,
    _days_in_month,
    _dereference,
    _eval,
    _eval_value,
    _intersection_target,
    _excel_text_length_units,
    _excel_ymd_to_serial,
    _excel_sunday_zero_weekday,
    _OPTIONAL_OMITTED,
    _check_array_shape,
    _filter_matrix,
    _excel_power,
    _finite_number,
    _flatten,
    _FormulaRefusal,
    _formula_array_result,
    _is_excel_leap_year,
    _keeps_reference,
    _number_argument,
    _number_arguments,
    _parse_criterion,
    _range_value,
    _returns_reference,
    _decimal_digits,
    _excel_serial_ymd,
    _round_to_precision,
    _round_to_whole,
    _scalar_argument,
    _scalar_arguments,
    _substitute_bounded,
    _text,
    _text_length_error,
    _truth,
    _whole_number,
    _wildcard_matches,
    _wildcard_pattern,
    _wildcard_search,
    _type_code,
    _error_type_code,
    _n_value,
    _with_reference,
)

_FORMATTED_NUMBER_TEXT = re.compile(
    r"[+-]?\$?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?%?"
)


def _round_half_away_from_zero(value: float) -> float:
    """Round a finite number to an integer, resolving exact halves away from zero.

    Local twin of ``workbook_forge._round_half_away_from_zero`` — that helper
    lives after this module is imported from ``__init__``, so it cannot be
    imported here without a circular-import failure.
    """
    rounded = math.floor(abs(value) + 0.5)
    return math.copysign(float(rounded), value)
_TEXT_FUNCTION_ARITY = {
    "CONCATENATE": (1, 255),
    "EXACT": (2, 2),
    "PROPER": (1, 1),
    "REPT": (2, 2),
    "REPLACE": (4, 4),
    "VALUE": (1, 1),
    "CHAR": (1, 1),
    "CLEAN": (1, 1),
    "CODE": (1, 1),
    "ENCODEURL": (1, 1),
    "UNICHAR": (1, 1),
    "UNICODE": (1, 1),
}
# RFC 3986 unreserved set; Microsoft's printed ENCODEURL example matches
# percent-encoding every other UTF-8 octet with uppercase hex.
_ENCODEURL_UNRESERVED = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
)
_REGEX_FUNCTION_ARITY = {
    "REGEXTEST": (2, 3),
    "REGEXEXTRACT": (2, 4),
    "REGEXREPLACE": (3, 5),
}
# Workbook Forge Excel-regex profile: refuse constructs outside the shared
# subset so both engines agree (not a full PCRE2 claim). Scanners are
# escape- and character-class-aware so literals like \++ stay usable.
_REGEX_REPL_TOKEN = re.compile(r"\$(\d+)|\$\$")
_MAX_REGEX_ARRAY_CELLS = 100_000


def _regex_scan_profile(pattern: str) -> str | None:
    """Return a refuse reason, or None when the pattern stays in-profile.

    Walks the pattern with escape and ``[...]`` awareness. Also refuses a
    group that contains a quantifier and is itself quantified — Python's
    backtracking ``re`` can otherwise stall on workbook-supplied patterns
    while Rust's linear-time engine would still finish.
    """
    if pattern == "":
        return "empty"
    length = len(pattern)
    index = 0
    in_class = False
    # Stack entries: whether the open group body has seen a quantifier yet.
    group_has_quantifier: list[bool] = []

    def peek(offset: int = 0) -> str | None:
        at = index + offset
        return pattern[at] if at < length else None

    def mark_quantifier_on_group() -> None:
        if group_has_quantifier:
            group_has_quantifier[-1] = True

    while index < length:
        ch = pattern[index]
        if in_class:
            if ch == "\\" and index + 1 < length:
                index += 2
                continue
            if ch == "]":
                in_class = False
            index += 1
            continue

        if ch == "\\" and index + 1 < length:
            nxt = pattern[index + 1]
            if nxt in "123456789":
                return "unsupported"
            if nxt == "g" and peek(2) is not None and peek(2) in "<'":
                return "unsupported"
            if nxt in "pP" and peek(2) == "{":
                return "unsupported"
            if nxt == "K":
                return "unsupported"
            index += 2
            continue

        if ch == "[":
            # Leading ] after [ or [^ is a class member, not the closer.
            index += 1
            if peek() == "^":
                index += 1
            if peek() == "]":
                index += 1
            in_class = True
            continue

        if ch == "(":
            if peek(1) == "*":
                return "unsupported"
            if peek(1) == "?":
                third = peek(2)
                if third is None or third in "=!<":
                    return "unsupported"  # lookaround or PCRE named group
                if third in ">(":
                    return "unsupported"
                if third in "R0":
                    return "unsupported"
                if third == ":":
                    # Non-capturing (? : …) — consume the prefix so '?' is not a quantifier.
                    group_has_quantifier.append(False)
                    index += 3
                    continue
                if third == "P" and peek(3) == "<":
                    # Python/Rust (?P<name>…) — consume through the closing '>'.
                    close = pattern.find(">", index + 4)
                    if close == -1:
                        return "unsupported"
                    group_has_quantifier.append(False)
                    index = close + 1
                    continue
                return "unsupported"
            group_has_quantifier.append(False)
            index += 1
            continue

        if ch == ")":
            has_inner = group_has_quantifier.pop() if group_has_quantifier else False
            index += 1
            # Quantified group that itself contains a quantifier → nested refuse.
            nxt = peek()
            if has_inner:
                mark_quantifier_on_group()
                if nxt is not None and nxt in "+*?{":
                    return "nested"
            continue

        if ch in "+*?":
            mark_quantifier_on_group()
            if peek(1) in {"+", "?"}:
                return "unsupported"  # possessive or lazy
            index += 1
            continue

        if ch == "{":
            close = pattern.find("}", index + 1)
            if close != -1 and any(c.isdigit() for c in pattern[index + 1 : close]):
                mark_quantifier_on_group()
                if close + 1 < length and pattern[close + 1] in "+?":
                    return "unsupported"  # }+
                index = close + 1
                continue

        index += 1

    return None


def _rewrite_excel_regex_end_anchors(pattern: str) -> str:
    """Map unescaped ``$`` outside classes to ``\\Z`` (Rust-absolute end)."""
    length = len(pattern)
    index = 0
    in_class = False
    out: list[str] = []
    while index < length:
        ch = pattern[index]
        if in_class:
            out.append(ch)
            if ch == "\\" and index + 1 < length:
                out.append(pattern[index + 1])
                index += 2
                continue
            if ch == "]":
                in_class = False
            index += 1
            continue
        if ch == "\\" and index + 1 < length:
            out.append(ch)
            out.append(pattern[index + 1])
            index += 2
            continue
        if ch == "[":
            out.append(ch)
            index += 1
            if index < length and pattern[index] == "^":
                out.append("^")
                index += 1
            if index < length and pattern[index] == "]":
                out.append("]")
                index += 1
            in_class = True
            continue
        if ch == "$":
            out.append("\\Z")
            index += 1
            continue
        out.append(ch)
        index += 1
    return "".join(out)
_TEXT_FORMAT_ARITY = {
    "FIXED": (1, 3),
    "DOLLAR": (1, 2),
    "NUMBERVALUE": (1, 3),
    "TEXT": (2, 2),
    "VALUETOTEXT": (1, 2),
}

_ARRAY_SHAPING_NAMES = frozenset({
    "TRANSPOSE",
    "TOCOL",
    "TOROW",
    "HSTACK",
    "VSTACK",
    "CHOOSECOLS",
    "CHOOSEROWS",
    "TAKE",
    "DROP",
    "EXPAND",
    "WRAPCOLS",
    "WRAPROWS",
    "SORTBY",
    "TRIMRANGE",
})
_ASCII_SORT_LOWER = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "abcdefghijklmnopqrstuvwxyz",
)
_DATE_FORMAT_TOKEN = re.compile(
    r"(?i)(yyyy|yyy|yy|y|mmmmm|mmmm|mmm|mm|m|dddd|ddd|dd|d)"
)
# TEXT clocks: H/HH, optional M/MM minutes and S/SS; AM/PM or A/P → 12-hour,
# omit meridiem → 24-hour.
_TIME_FORMAT_TOKEN = re.compile(r"(?ai)(hh|h|mm|m|ss|s)")
_MERIDIEM_AMPM = re.compile(r"(?i)AM/PM")
_MERIDIEM_AP = re.compile(r"(?i)A/P")
# Elapsed clocks: exactly one of [h] / [mm] / [ss] (case-insensitive).
_ELAPSED_BRACKET = re.compile(r"\[([^\]]*)\]")
_ELAPSED_UNITS = frozenset({"h", "mm", "ss"})
# Number/date paths still refuse bare E; scientific formats are handled first.
# AM/PM and A/P stay forbidden here — the clock path handles them separately.
# Brackets stay forbidden here — the elapsed path claims [h]/[mm]/[ss].
_NUMBER_FORMAT_FORBIDDEN = re.compile(r"[Ee?\[\];@]|AM/PM|A/P", re.IGNORECASE)
_FRACTION_FORMAT_FORBIDDEN = re.compile(r"[Ee.\[\];@%]|AM/PM|A/P", re.IGNORECASE)
# Mantissa 0/# placeholders, optional fraction, then E/e with required +/- and
# exponent width zeros — Excel built-ins 0.00E+00 / ##0.0E+0 and the MS TEXT
# scientific example.
_SCIENTIFIC_FORMAT = re.compile(r"^([0#]+(?:\.[0#]*)?)([Ee])([+-])(0+)$")
_MONTH_ABBREV = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
_MONTH_FULL = (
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
)
_WEEKDAY_ABBREV = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
_WEEKDAY_FULL = (
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
)
_UNICODE_CODE_POINT_MAX = 0x10FFFF
_UNICODE_SURROGATE_START = 0xD800
_UNICODE_SURROGATE_END = 0xDFFF


def _bounded_text(text: str, name: str) -> str | ErrorValue:
    """A text result within the 32,767-unit cell text limit."""
    if _excel_text_length_units(text) > MAX_TEXT_LENGTH_UNITS:
        return _text_length_error(name)
    return text


def _proper_case(text: str) -> str:
    """PROPER: lowercase a cased letter after a cased letter, uppercase the rest.

    Each character is mapped alone, so the result does not depend on context.
    """
    output: list[str] = []
    after_letter = False
    for character in text:
        letter = character.islower() or character.isupper()
        if not letter:
            output.append(character)
        elif after_letter:
            output.append(character.lower())
        else:
            output.append(character.upper())
        after_letter = letter
    return "".join(output)


def _formatted_number_text(text: str) -> float | None:
    """Text VALUE reads as a number.

    An optional sign, an optional dollar sign, digits that may be grouped in
    threes by commas, an optional decimal part, an optional exponent and an
    optional trailing percent sign.
    """
    text = text.strip(" \t\r\n")
    if _FORMATTED_NUMBER_TEXT.fullmatch(text) is None:
        return None
    percent = text.endswith("%")
    number = float(text.replace("$", "").replace(",", "").replace("%", ""))
    if percent:
        number /= 100.0
    return number if math.isfinite(number) else None


def _value_of(value: object) -> object:
    """VALUE: numbers pass, an empty cell is 0, text is a number, date or time."""
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return ErrorValue("#VALUE!", "VALUE does not convert a logical value")
    if isinstance(value, (int, float)):
        number = _binary64(value)
        return number if isinstance(number, ErrorValue) else _finite_number(number)
    if not isinstance(value, str):
        return ErrorValue("#VALUE!", "VALUE requires text or a number")
    number = _formatted_number_text(value)
    if number is not None:
        return _finite_number(number)
    time = _date_time_text_call("TIMEVALUE", value)
    if isinstance(time, ErrorValue):
        return ErrorValue("#VALUE!", "VALUE text is not a recognized number, date or time")
    # Text with a time and no date has no date serial to add.
    serial = _date_time_text_call("DATEVALUE", value)
    if isinstance(serial, ErrorValue):
        serial = 0.0
    return _finite_number(float(serial) + float(time))  # type: ignore[arg-type]


def _replace_text(old: str, start: float, count: float, new: str) -> str | ErrorValue:
    """REPLACE: `count` characters of `old` from one-based `start` become `new`."""
    if start < 1 or count < 0:
        return ErrorValue("#VALUE!", "REPLACE position and length must not be negative")
    length = len(old)
    begin = length if start - 1 >= length else int(start - 1)
    end = length if count >= length - begin else begin + int(count)
    return _bounded_text(old[:begin] + new + old[end:], "REPLACE")




def _commas_integer(digits: str) -> str:
    """Insert US thousands separators into an unsigned integer digit string."""
    if len(digits) <= 3:
        return digits
    parts: list[str] = []
    while digits:
        parts.append(digits[-3:])
        digits = digits[:-3]
    return ",".join(reversed(parts))


def _format_fixed_text(number: float, decimals: int, no_commas: bool) -> str | ErrorValue:
    """FIXED/DOLLAR shared decimal text after ROUND half-away semantics."""
    rounded = _round_to_precision(number, decimals, "nearest")
    if isinstance(rounded, ErrorValue):
        return rounded
    sign = "-" if rounded < 0 else ""
    magnitude = abs(float(rounded))
    if decimals >= 0:
        body = f"{magnitude:.{decimals}f}"
        integer, _, fraction = body.partition(".")
        if not no_commas:
            integer = _commas_integer(integer)
        formatted = integer if decimals == 0 else f"{integer}.{fraction}"
        return sign + formatted
    # Negative decimals: no fractional part; ROUND already moved the place.
    integer = str(int(abs(rounded))) if rounded != 0 else "0"
    if not no_commas:
        integer = _commas_integer(integer)
    return sign + integer


def _format_dollar_text(number: float, decimals: int) -> str | ErrorValue:
    """DOLLAR: currency text with parentheses for negatives (US $ profile)."""
    rounded = _round_to_precision(number, decimals, "nearest")
    if isinstance(rounded, ErrorValue):
        return rounded
    body = _format_fixed_text(abs(float(rounded)), decimals, False)
    if isinstance(body, ErrorValue):
        return body
    if float(rounded) < 0:
        return f"(${body})"
    return f"${body}"


def _numbervalue_parse(text: str, decimal_sep: str, group_sep: str) -> float | ErrorValue:
    """NUMBERVALUE: locale-independent parse from Microsoft's documented rules."""
    if decimal_sep == group_sep:
        return ErrorValue("#VALUE!", "NUMBERVALUE separators must differ")
    # Spaces are ignored everywhere.
    cleaned = "".join(character for character in text if character not in " \t\r\n")
    if cleaned == "":
        return 0.0
    percent = 0
    while cleaned.endswith("%"):
        percent += 1
        cleaned = cleaned[:-1]
    if cleaned == "":
        return ErrorValue("#VALUE!", "NUMBERVALUE text is not a number")
    sign = 1.0
    if cleaned[0] in "+-":
        sign = -1.0 if cleaned[0] == "-" else 1.0
        cleaned = cleaned[1:]
    if cleaned == "":
        return ErrorValue("#VALUE!", "NUMBERVALUE text is not a number")
    if cleaned.count(decimal_sep) > 1:
        return ErrorValue("#VALUE!", "NUMBERVALUE has more than one decimal separator")
    if decimal_sep in cleaned:
        integer, _, fraction = cleaned.partition(decimal_sep)
        if group_sep in fraction:
            return ErrorValue("#VALUE!", "NUMBERVALUE group separator after the decimal")
        integer = integer.replace(group_sep, "")
        if not integer and not fraction:
            return ErrorValue("#VALUE!", "NUMBERVALUE text is not a number")
        if integer and not integer.isdigit():
            return ErrorValue("#VALUE!", "NUMBERVALUE text is not a number")
        if fraction and not fraction.isdigit():
            return ErrorValue("#VALUE!", "NUMBERVALUE text is not a number")
        raw = f"{integer or '0'}.{fraction}"
    else:
        raw = cleaned.replace(group_sep, "")
        if not raw or not raw.isdigit():
            return ErrorValue("#VALUE!", "NUMBERVALUE text is not a number")
    try:
        value = sign * float(raw)
    except ValueError:
        return ErrorValue("#VALUE!", "NUMBERVALUE text is not a number")
    if not math.isfinite(value):
        return ErrorValue("#NUM!", "NUMBERVALUE result is outside the numeric range")
    for _ in range(percent):
        value /= 100.0
        if not math.isfinite(value):
            return ErrorValue("#NUM!", "NUMBERVALUE result is outside the numeric range")
    return value if value != 0 else 0.0


def _trim_fraction_digits(fraction: str, pattern: str) -> str:
    """Drop trailing zeros only where the pattern uses ``#`` (mixed ``0``/``#``)."""
    digits = list(fraction)
    index = len(digits) - 1
    while index >= 0 and digits[index] == "0" and pattern[index] == "#":
        digits.pop()
        index -= 1
    return "".join(digits)


def _format_fraction_field(value: int, pattern: str) -> str:
    """Render a numerator/denominator field under ``0``/``#``/``?`` placeholders."""
    text = str(value)
    width = len(pattern)
    if len(text) >= width:
        return text
    if "0" in pattern:
        return text.zfill(width)
    if "?" in pattern:
        return text.rjust(width)
    return text


def _best_fraction(fractional: float, max_denominator: int) -> tuple[int, int]:
    """Best reduced fraction for a remainder in ``[0, 1)`` with ``den ≤ max``.

    Independent arithmetic used by both engines: minimize absolute error, then
    prefer the smaller denominator on ties (Microsoft ``# ?/?`` → ``4 1/3``).
    """
    if fractional == 0 or max_denominator < 1:
        return 0, 1
    best_n, best_d = 0, 1
    best_err = fractional
    for denominator in range(1, max_denominator + 1):
        numerator = int(_round_half_away_from_zero(fractional * denominator))
        if numerator < 0 or numerator > denominator:
            continue
        err = abs(fractional - (numerator / denominator))
        if err < best_err - 1e-15 or (abs(err - best_err) <= 1e-15 and denominator < best_d):
            best_err = err
            best_n, best_d = numerator, denominator
    divisor = math.gcd(best_n, best_d) or 1
    return best_n // divisor, best_d // divisor


def _text_fraction_format(number: float, format_text: str) -> str | ErrorValue | None:
    """Microsoft fraction codes such as ``# ?/?``; ``None`` when not a fraction format."""
    if "/" not in format_text or _FRACTION_FORMAT_FORBIDDEN.search(format_text):
        return None
    if format_text.count("/") != 1:
        return None
    left, _, right = format_text.partition("/")
    if not right or any(character not in "0#?" for character in right):
        return None
    # Numerator is the trailing placeholder run on the left of '/'.
    num_end = len(left)
    num_start = num_end
    while num_start > 0 and left[num_start - 1] in "0#?":
        num_start -= 1
    numerator_pat = left[num_start:num_end]
    if not numerator_pat:
        return None
    head = left[:num_start]
    spacer = ""
    if head.endswith(" "):
        spacer = " "
        head = head[:-1]
    prefix = ""
    suffix = ""
    if head.startswith("$"):
        prefix = "$"
        head = head[1:]
    if head.endswith("$"):
        suffix = "$"
        head = head[:-1]
    integer_pat = head
    if integer_pat and any(character not in "0#," for character in integer_pat):
        return None
    use_commas = "," in integer_pat
    integer_pat = integer_pat.replace(",", "")
    if integer_pat and any(character not in "0#" for character in integer_pat):
        return None
    max_denominator = 10 ** len(right) - 1
    if max_denominator < 1:
        return ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
    sign = "-" if number < 0 else ""
    magnitude = abs(float(number))
    whole = math.trunc(magnitude)
    fractional = magnitude - whole
    if fractional == 0:
        numerator, denominator = 0, 1
    else:
        numerator, denominator = _best_fraction(fractional, max_denominator)
        if numerator == denominator:
            whole += 1
            numerator, denominator = 0, 1
    if integer_pat:
        integer = str(whole)
        min_digits = integer_pat.count("0")
        if len(integer) < min_digits:
            integer = integer.zfill(min_digits)
        if set(integer_pat) <= {"#"} and integer == "0":
            integer = ""
        if use_commas and integer:
            integer = _commas_integer(integer)
    else:
        integer = ""
        spacer = ""
    # Whole values omit the fraction field (Microsoft's mixed-number style).
    if numerator == 0 and integer:
        body = integer
    else:
        num_text = _format_fraction_field(numerator, numerator_pat)
        den_text = _format_fraction_field(denominator, right)
        body = f"{integer}{spacer}{num_text}/{den_text}"
    return sign + prefix + body + suffix


def _decimal_pow10(exp: int) -> float:
    """Binary64 of ``10**exp`` via decimal literal rounding (not int-power helpers).

    Matches the Rust scientific TEXT scale path: decimal ``1eN`` parsing keeps
    half-boundary mantissas (e.g. ``1.675E57`` → ``1.68E+57``) inside the shared
    two-ULP snap, whereas some integer-power implementations drift by ULPs.
    """
    try:
        return float(f"1e{exp}")
    except OverflowError:
        return math.inf if exp > 0 else 0.0


def _text_scientific_format(number: float, format_text: str) -> str | ErrorValue | None:
    """Scientific TEXT formats such as ``0.00E+00`` / ``##0.0E+0``.

    Returns ``None`` when the format is not scientific so other paths refuse.
    Mantissa/exponent use independent decimal scaling (prefer
    ``magnitude / decimal_pow10(raw_exp)``, fractional log10 only when that
    scale underflows). Exponent width and mandatory ``+``/``-`` follow the
    format code; ``E``/``e`` case is preserved from the format string.
    """
    match = _SCIENTIFIC_FORMAT.fullmatch(format_text)
    if match is None:
        return None
    mantissa_pat, e_letter, sign_char, exp_zeros = match.groups()
    if "." in mantissa_pat:
        integer_pat, _, fraction_pat = mantissa_pat.partition(".")
    else:
        integer_pat, fraction_pat = mantissa_pat, None
    if not integer_pat or any(character not in "0#" for character in integer_pat):
        return None
    if fraction_pat is not None and any(character not in "0#" for character in fraction_pat):
        return None
    group_size = len(integer_pat)
    decimals = len(fraction_pat) if fraction_pat is not None else 0
    always_sign = sign_char == "+"
    exp_width = len(exp_zeros)
    # 10**group_size must stay finite in binary64 for the post-round carry
    # check (10**308 is finite; 10**309 overflows). Refuse oversized groups
    # with #NUM! so IFERROR can catch them instead of an escaped OverflowError.
    if group_size > 308:
        return ErrorValue(
            "#NUM!",
            "TEXT scientific integer-placeholder group is outside the supported range",
        )
    sign = "-" if number < 0 else ""
    magnitude = abs(float(number))
    if magnitude == 0.0:
        exponent = 0
        mantissa_value = 0.0
    else:
        # Prefer magnitude / decimal_pow10(raw_exp) when that scale is a finite
        # normal so decimal rounding boundaries stay exact (e.g. 10050 → 1.005,
        # 1.675E57 → 1.675). When the scale is zero, non-finite, or subnormal
        # (precision-depleted), use 10^(log10 - floor(log10)) instead —
        # dividing by a subnormal power of ten can distort the mantissa
        # (e.g. 1E-322).
        log10 = math.log10(magnitude)
        if not math.isfinite(log10):
            return ErrorValue("#NUM!", "TEXT scientific magnitude is outside the supported range")
        raw_exp = math.floor(log10 + 1e-12)
        scale = _decimal_pow10(raw_exp)
        if math.isfinite(scale) and scale >= sys.float_info.min:
            mantissa_value = magnitude / scale
        else:
            mantissa_value = 10.0 ** (log10 - raw_exp)
        if mantissa_value >= 10.0:
            mantissa_value /= 10.0
            raw_exp += 1
        elif mantissa_value < 1.0:
            mantissa_value *= 10.0
            raw_exp -= 1
        # Snap the exponent to a multiple of the integer-placeholder count
        # (N=1 → standard scientific; N=3 → Excel ##0.0E+0 engineering style).
        shift = raw_exp % group_size
        exponent = raw_exp - shift
        if shift:
            factor = _decimal_pow10(shift)
            if not math.isfinite(factor):
                return ErrorValue(
                    "#NUM!",
                    "TEXT scientific magnitude is outside the supported range",
                )
            mantissa_value *= factor
        if not math.isfinite(mantissa_value) or mantissa_value == 0.0:
            return ErrorValue("#NUM!", "TEXT scientific magnitude is outside the supported range")
    rounded = _round_to_precision(mantissa_value, decimals, "nearest")
    if isinstance(rounded, ErrorValue):
        return rounded
    mantissa_value = abs(float(rounded))
    limit = _decimal_pow10(group_size)
    if not math.isfinite(limit):
        return ErrorValue(
            "#NUM!",
            "TEXT scientific integer-placeholder group is outside the supported range",
        )
    if mantissa_value >= limit:
        mantissa_value /= limit
        exponent += group_size
    if decimals > 0:
        body = f"{mantissa_value:.{decimals}f}"
        integer, _, fraction = body.partition(".")
    else:
        integer = str(int(mantissa_value)) if mantissa_value != 0 else "0"
        fraction = ""
    min_digits = integer_pat.count("0")
    if len(integer) < min_digits:
        integer = integer.zfill(min_digits)
    if set(integer_pat) <= {"#"} and integer == "0":
        integer = ""
    if fraction_pat is not None:
        while len(fraction) < decimals:
            fraction += "0"
        fraction = _trim_fraction_digits(fraction, fraction_pat)
        formatted = f"{integer}.{fraction}" if fraction else integer
    else:
        formatted = integer
    exp_digits = str(abs(exponent)).zfill(exp_width)
    if exponent < 0:
        exp_text = f"-{exp_digits}"
    elif always_sign:
        exp_text = f"+{exp_digits}"
    else:
        exp_text = exp_digits
    return f"{sign}{formatted}{e_letter}{exp_text}"


def _text_number_format(number: float, format_text: str) -> str | ErrorValue:
    """Bounded TEXT number formats used in ledgers: 0/#, commas, $, %."""
    if _NUMBER_FORMAT_FORBIDDEN.search(format_text) or ";" in format_text:
        return ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
    # Percent scales before rounding.
    percent = format_text.endswith("%")
    core = format_text[:-1] if percent else format_text
    # Strip a leading/trailing $ for the numeric core; keep as prefix/suffix.
    prefix = ""
    suffix = ""
    if core.startswith("$"):
        prefix = "$"
        core = core[1:]
    if core.endswith("$"):
        suffix = "$"
        core = core[:-1]
    if not core:
        return ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
    # Trailing scaling commas after the integer placeholders.
    scale = 0
    while core.endswith(","):
        scale += 1
        core = core[:-1]
    if "." in core:
        integer_pat, _, fraction_pat = core.partition(".")
    else:
        integer_pat, fraction_pat = core, None
    if any(character not in "0#," for character in integer_pat):
        return ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
    if fraction_pat is not None and any(character not in "0#" for character in fraction_pat):
        return ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
    use_commas = "," in integer_pat
    integer_pat = integer_pat.replace(",", "")
    if not integer_pat or any(character not in "0#" for character in integer_pat):
        return ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
    decimals = len(fraction_pat) if fraction_pat is not None else 0
    value = number * (100.0 if percent else 1.0)
    for _ in range(scale):
        value /= 1000.0
    rounded = _round_to_precision(value, decimals, "nearest")
    if isinstance(rounded, ErrorValue):
        return rounded
    sign = "-" if rounded < 0 else ""
    magnitude = abs(float(rounded))
    if decimals > 0:
        body = f"{magnitude:.{decimals}f}"
        integer, _, fraction = body.partition(".")
    else:
        integer = str(int(magnitude)) if magnitude != 0 else "0"
        fraction = ""
    # Leading zeros / minimum width from 0 placeholders in the integer pattern.
    min_digits = integer_pat.count("0")
    if len(integer) < min_digits:
        integer = integer.zfill(min_digits)
    # A pattern of only # with a zero value yields empty integer digits.
    if integer_pat.replace("#", "") == "" and integer == "0" and "0" not in integer_pat:
        integer = ""
    if use_commas and integer:
        integer = _commas_integer(integer)
    if fraction_pat is not None:
        while len(fraction) < decimals:
            fraction += "0"
        # Mixed 0/#: strip trailing zeros only on '#' placeholders (MS ####.# / #.0#).
        fraction = _trim_fraction_digits(fraction, fraction_pat)
        formatted = f"{integer}.{fraction}" if fraction else integer
    else:
        formatted = integer
    if percent:
        formatted += "%"
    return sign + prefix + formatted + suffix


def _text_date_format(serial: float, format_text: str) -> str | ErrorValue:
    """Bounded TEXT date formats: Y/M/D runs plus English month/weekday names."""
    if _NUMBER_FORMAT_FORBIDDEN.search(format_text):
        return ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
    try:
        year, month, day = _excel_serial_ymd(serial)
    except OverflowError:
        return ErrorValue("#NUM!", "TEXT date serial is outside the supported range")
    # Excel Sunday=0 weekday index from the 1900 serial day (engine profile).
    serial_day = math.floor(serial)
    weekday = int((serial_day - 1) % 7)
    output: list[str] = []
    index = 0
    while index < len(format_text):
        match = _DATE_FORMAT_TOKEN.match(format_text, index)
        if match is None:
            character = format_text[index]
            if character.isalpha():
                return ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
            output.append(character)
            index += 1
            continue
        token = match.group(1).lower()
        index = match.end()
        if token in {"y", "yy", "yyy", "yyyy"}:
            text_year = f"{year:04d}"
            output.append(text_year if token in {"yyyy", "yyy"} else text_year[-2:])
        elif token == "mmmmm":
            output.append(_MONTH_ABBREV[month - 1][:1])
        elif token == "mmmm":
            output.append(_MONTH_FULL[month - 1])
        elif token == "mmm":
            output.append(_MONTH_ABBREV[month - 1])
        elif token in {"m", "mm"}:
            output.append(f"{month:02d}" if token == "mm" else str(month))
        elif token == "dddd":
            output.append(_WEEKDAY_FULL[weekday])
        elif token == "ddd":
            output.append(_WEEKDAY_ABBREV[weekday])
        elif token == "dd":
            output.append(f"{day:02d}")
        else:
            output.append(str(day))
    return "".join(output)


def _clock_parts_from_serial(
    serial: float,
) -> tuple[int, int, int, int, bool] | ErrorValue:
    """Independent day-fraction → clock parts (hour24, hour12, minute, second, is_pm)."""
    if not math.isfinite(serial):
        return ErrorValue("#NUM!", "TEXT time serial is outside the supported range")
    day = math.floor(serial)
    fraction = serial - day
    whole = int(fraction * 86400.0)
    # Compare in serial units. Converting 59.5/86400 back to seconds loses
    # one ULP, and subtracting a date can lose more. No tolerance is needed.
    half = (whole + 0.5) / 86400.0
    round_up = serial >= day + half if 0 <= day <= _MAX_EXCEL_DATE_SERIAL else fraction >= half
    total_seconds = (whole + int(round_up)) % 86400
    hour24 = total_seconds // 3600
    minute = (total_seconds % 3600) // 60
    second = total_seconds % 60
    is_pm = hour24 >= 12
    hour12 = hour24 % 12
    if hour12 == 0:
        hour12 = 12
    return hour24, hour12, minute, second, is_pm


def _text_time_format(serial: float, format_text: str) -> str | ErrorValue | None:
    """TEXT clocks: 12-hour with ``AM/PM``/``A/P``, or 24-hour without meridiem.

    With a meridiem, only ``H``/``HH``, optional ``M``/``MM`` minutes, optional
    ``S``/``SS``, and non-letter literals are accepted; meridiem spelling is
    uppercase (Workbook Forge profile matching Microsoft's ``1:29 PM``
    overview shape). Without a meridiem, the same hour/minute/second tokens
    emit ``hour24`` (Microsoft 24-hour times subset). Returns ``None`` when
    the format has no hour token or is claimed by unrelated codes.
    """
    marker = _MERIDIEM_AMPM.search(format_text) or _MERIDIEM_AP.search(format_text)
    if marker is not None:
        remainder = format_text[: marker.start()] + format_text[marker.end() :]
        if _NUMBER_FORMAT_FORBIDDEN.search(remainder):
            return ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
        use_24h = False
        meridiem_start = marker.start()
        meridiem_end = marker.end()
        if marker.re is _MERIDIEM_AMPM:
            meridiem_kind = "AMPM"
        else:
            meridiem_kind = "AP"
    else:
        if _NUMBER_FORMAT_FORBIDDEN.search(format_text):
            return None
        probe = 0
        has_hour = False
        while probe < len(format_text):
            match = _TIME_FORMAT_TOKEN.match(format_text, probe)
            if match is None:
                probe += 1
                continue
            if match.group(1).lower() in {"h", "hh"}:
                has_hour = True
                break
            probe = match.end()
        if not has_hour:
            return None
        use_24h = True
        meridiem_start = -1
        meridiem_end = -1
        meridiem_kind = ""
    parts = _clock_parts_from_serial(serial)
    if isinstance(parts, ErrorValue):
        return parts
    hour24, hour12, minute, second, is_pm = parts
    if use_24h:
        hour = hour24
        meridiem = ""
    else:
        hour = hour12
        if meridiem_kind == "AMPM":
            meridiem = "PM" if is_pm else "AM"
        else:
            meridiem = "P" if is_pm else "A"
    output: list[str] = []
    index = 0
    saw_hour = False
    while index < len(format_text):
        if not use_24h and index == meridiem_start:
            output.append(meridiem)
            index = meridiem_end
            continue
        match = _TIME_FORMAT_TOKEN.match(format_text, index)
        if match is None:
            character = format_text[index]
            if character.isalpha():
                return ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
            output.append(character)
            index += 1
            continue
        token = match.group(1).lower()
        index = match.end()
        if token in {"h", "hh"}:
            saw_hour = True
            output.append(f"{hour:02d}" if token == "hh" else str(hour))
        elif token in {"m", "mm"}:
            output.append(f"{minute:02d}" if token == "mm" else str(minute))
        else:
            output.append(f"{second:02d}" if token == "ss" else str(second))
    if not saw_hour:
        return ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
    return "".join(output)


def _text_elapsed_format(serial: float, format_text: str) -> str | ErrorValue | None:
    """Elapsed TEXT clocks with ``[h]`` / ``[mm]`` / ``[ss]`` (Microsoft times).

    Returns ``None`` when the format has no ``[`` / ``]`` so other paths keep
    ownership. Any bracketed format is claimed here: exactly one elapsed unit
    family plus residual ``mm``/``ss`` (or unpadded ``m``/``s``) is accepted;
    colour/condition/locale brackets, fractional seconds, meridiem, section
    separators, and mixed elapsed units return ``#VALUE!``. Full-serial
    arithmetic (no 24-hour wrap); positive and zero only.
    """
    if "[" not in format_text and "]" not in format_text:
        return None
    unsupported = ErrorValue("#VALUE!", "TEXT format is outside the supported subset")
    brackets = list(_ELAPSED_BRACKET.finditer(format_text))
    remainder = _ELAPSED_BRACKET.sub("", format_text)
    if "[" in remainder or "]" in remainder or not brackets:
        return unsupported
    units = [match.group(1).lower() for match in brackets]
    if len(units) != 1 or units[0] not in _ELAPSED_UNITS:
        return unsupported
    unit = units[0]
    if (
        _MERIDIEM_AMPM.search(format_text) is not None
        or _MERIDIEM_AP.search(format_text) is not None
        or ";" in format_text
        or "@" in format_text
        or "?" in format_text
        or "." in format_text
        or "E" in format_text.upper()
    ):
        return unsupported
    # Date-only name tokens stay on the date path; refuse them beside elapsed.
    if re.search(r"(?i)[yd]", remainder):
        return unsupported
    if not math.isfinite(serial):
        return ErrorValue("#NUM!", "TEXT time serial is outside the supported range")
    if serial < 0:
        return unsupported
    # Day→second in serial units (same half-second tie rule as
    # `_clock_parts_from_serial`). Product half-away on serial*86400 loses
    # exact halves such as 59.5/86400 → 59.4999… and wrongly stays at 59.
    day = math.floor(serial)
    # Refuse before int conversion when day*86400 cannot fit signed 64-bit
    # (also covers 1E308*86400 overflow that used to escape IFERROR).
    if abs(day) >= 2.0**63 / 86400.0:
        return ErrorValue("#NUM!", "TEXT time serial is outside the supported range")
    fraction = serial - day
    whole = int(fraction * 86400.0)
    half = (whole + 0.5) / 86400.0
    round_up = (
        serial >= day + half
        if 0 <= day <= _MAX_EXCEL_DATE_SERIAL
        else fraction >= half
    )
    total_seconds = int(day) * 86400 + whole + int(round_up)
    if unit == "h":
        hours = total_seconds // 3600
        rem = total_seconds % 3600
        minutes = rem // 60
        seconds = rem % 60
    elif unit == "mm":
        hours = 0
        minutes = total_seconds // 60
        seconds = total_seconds % 60
    else:
        hours = 0
        minutes = 0
        seconds = total_seconds
    bracket = brackets[0]
    output: list[str] = []
    index = 0
    while index < len(format_text):
        if index == bracket.start():
            if unit == "h":
                output.append(str(hours))
            elif unit == "mm":
                output.append(str(minutes))
            else:
                output.append(str(seconds))
            index = bracket.end()
            continue
        match = _TIME_FORMAT_TOKEN.match(format_text, index)
        if match is None:
            character = format_text[index]
            if character.isalpha():
                return unsupported
            output.append(character)
            index += 1
            continue
        token = match.group(1).lower()
        index = match.end()
        if token in {"h", "hh"}:
            return unsupported
        if token in {"m", "mm"}:
            if unit != "h":
                return unsupported
            output.append(f"{minutes:02d}" if token == "mm" else str(minutes))
        else:
            if unit == "ss":
                return unsupported
            output.append(f"{seconds:02d}" if token == "ss" else str(seconds))
    return "".join(output)


def _text_format_value(value: object, format_text: str) -> str | ErrorValue:
    """TEXT(value, format_text) under the ledger format subset."""
    if isinstance(value, bool):
        number = 1.0 if value else 0.0
    elif value is None:
        number = 0.0
    elif isinstance(value, (int, float)):
        number = _binary64(value)
        if isinstance(number, ErrorValue):
            return number
    elif isinstance(value, str):
        parsed = _value_of(value)
        if isinstance(parsed, ErrorValue):
            return parsed
        number = float(parsed)  # type: ignore[arg-type]
    else:
        return ErrorValue("#VALUE!", "TEXT value must be a number or number text")
    elapsed = _text_elapsed_format(float(number), format_text)
    if elapsed is not None:
        return elapsed
    clock = _text_time_format(float(number), format_text)
    if clock is not None:
        return clock
    # Date formats: only Y/M/D(/names) tokens and non-letter literals.
    stripped = _DATE_FORMAT_TOKEN.sub("", format_text)
    if stripped != format_text and all(not character.isalpha() for character in stripped):
        return _text_date_format(float(number), format_text)
    scientific = _text_scientific_format(float(number), format_text)
    if scientific is not None:
        return scientific
    fraction = _text_fraction_format(float(number), format_text)
    if fraction is not None:
        return fraction
    return _text_number_format(float(number), format_text)


def _text_format_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """FIXED, DOLLAR, NUMBERVALUE, TEXT and VALUETOTEXT."""
    low, high = _TEXT_FORMAT_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error
    if name == "VALUETOTEXT":
        return _valuetotext_call(children, cells, sheet_name, budget)
    if name == "TEXT":
        values = _scalar_arguments(children, cells, sheet_name, budget)
        if isinstance(values, ErrorValue):
            return values
        format_text = _text(values[1])
        if isinstance(format_text, ErrorValue):
            return format_text
        result = _text_format_value(values[0], format_text)
        if isinstance(result, ErrorValue):
            return result
        return _bounded_text(result, "TEXT")
    if name == "NUMBERVALUE":
        if any(child.kind == "missing" for child in children):
            return ErrorValue("#VALUE!", "NUMBERVALUE argument was omitted")
        values = _scalar_arguments(children, cells, sheet_name, budget)
        if isinstance(values, ErrorValue):
            return values
        text = _text(values[0])
        if isinstance(text, ErrorValue):
            return text
        # Omitted separators: US/en Workbook Forge profile (dot decimal, comma group).
        decimal_sep = "."
        group_sep = ","
        if len(values) >= 2:
            sep = _text(values[1])
            if isinstance(sep, ErrorValue):
                return sep
            decimal_sep = sep[:1] if sep else ""
            if decimal_sep == "":
                return ErrorValue("#VALUE!", "NUMBERVALUE decimal separator is empty")
        if len(values) >= 3:
            sep = _text(values[2])
            if isinstance(sep, ErrorValue):
                return sep
            group_sep = sep[:1] if sep else ""
            if group_sep == "":
                return ErrorValue("#VALUE!", "NUMBERVALUE group separator is empty")
        return _numbervalue_parse(text, decimal_sep, group_sep)
    # FIXED / DOLLAR
    if any(child.kind == "missing" for child in children):
        return ErrorValue("#VALUE!", f"{name} argument was omitted")
    first = _scalar_argument(children[0], cells, sheet_name, budget)
    if isinstance(first, ErrorValue):
        return first
    number = _binary64(first)
    if isinstance(number, ErrorValue):
        return number
    decimals = 2
    if len(children) >= 2:
        digits = _decimal_digits(_scalar_argument(children[1], cells, sheet_name, budget))
        if isinstance(digits, ErrorValue):
            return digits
        decimals = digits
    if name == "DOLLAR":
        result = _format_dollar_text(number, decimals)
        if isinstance(result, ErrorValue):
            return result
        return _bounded_text(result, "DOLLAR")
    no_commas = False
    if len(children) >= 3:
        flag = _truth(_scalar_argument(children[2], cells, sheet_name, budget))
        if isinstance(flag, ErrorValue):
            return flag
        no_commas = bool(flag)
    result = _format_fixed_text(number, decimals, no_commas)
    if isinstance(result, ErrorValue):
        return result
    return _bounded_text(result, "FIXED")


def _valuetotext_render(value: object, strict: bool) -> str | ErrorValue:
    """Render one scalar for VALUETOTEXT (Microsoft concise=0 / strict=1)."""
    value = _dereference(value)
    if isinstance(value, ErrorValue):
        return value.code
    if isinstance(value, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", "VALUETOTEXT value must be scalar")
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, str):
        if strict:
            return '"' + value.replace('"', '""') + '"'
        return value
    if isinstance(value, (int, float)):
        number = _binary64(value)
        if isinstance(number, ErrorValue):
            return number
        return _excel_general_number(number)
    return ErrorValue("#VALUE!", "VALUETOTEXT value type is unsupported")


def _valuetotext_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """VALUETOTEXT(value, [format]) from Microsoft's concise/strict examples."""
    value = _eval(children[0], cells, sheet_name, budget)
    if isinstance(value, ErrorValue):
        # Propagate input errors only when format itself fails; Microsoft's
        # examples render error cells as their error text.
        pass
    format_mode = 0
    if len(children) >= 2 and children[1].kind != "missing":
        mode = _number_argument(children[1], cells, sheet_name, budget)
        if isinstance(mode, ErrorValue):
            return mode
        truncated = math.trunc(mode)
        if truncated not in (0, 1):
            return ErrorValue("#VALUE!", "VALUETOTEXT format must be 0 or 1")
        format_mode = truncated
    if isinstance(value, ErrorValue):
        rendered = value.code
    else:
        rendered = _valuetotext_render(value, strict=format_mode == 1)
        if isinstance(rendered, ErrorValue):
            return rendered
    return _bounded_text(rendered, "VALUETOTEXT")


def _regex_profile_refused(pattern: str) -> ErrorValue | None:
    """Refuse pattern constructs outside the shared Excel-regex profile."""
    reason = _regex_scan_profile(pattern)
    if reason == "empty":
        return ErrorValue(
            "#VALUE!",
            "REGEX empty pattern is unsupported in this evaluator profile",
        )
    if reason == "nested":
        return ErrorValue(
            "#VALUE!",
            "REGEX nested quantified groups are unsupported in this evaluator profile",
        )
    if reason is not None:
        return ErrorValue(
            "#VALUE!",
            "REGEX pattern uses a construct outside the Workbook Forge Excel-regex profile",
        )
    return None


def _compile_excel_regex(pattern: str, case_insensitive: bool) -> re.Pattern[str] | ErrorValue:
    """Compile a pattern under the shared Excel-regex profile (not full PCRE).

    Shorthand classes ``\\w`` / ``\\W`` / ``\\d`` / ``\\D`` / ``\\s`` / ``\\S`` and
    word boundaries ``\\b`` / ``\\B`` are ASCII-only in both engines so Unicode
    word/digit/space sets cannot diverge.
    """
    refused = _regex_profile_refused(pattern)
    if refused is not None:
        return refused
    flags = re.ASCII
    if case_insensitive:
        flags |= re.IGNORECASE
    rewritten = _rewrite_excel_regex_end_anchors(pattern)
    try:
        return re.compile(rewritten, flags)
    except (re.error, OverflowError, RecursionError):
        return ErrorValue("#VALUE!", "REGEX pattern is invalid in this evaluator profile")


def _expand_excel_regex_replacement(template: str, match: re.Match[str]) -> str:
    """Expand Excel-style ``$n`` / ``$$`` replacement tokens (Microsoft REGEXREPLACE)."""

    def replace(token: re.Match[str]) -> str:
        if token.group(0) == "$$":
            return "$"
        index = int(token.group(1))
        try:
            captured = match.group(index)
        except IndexError:
            return ""
        return "" if captured is None else captured

    return _REGEX_REPL_TOKEN.sub(replace, template)


def _regex_optional_flag(
    children: tuple[_Node, ...],
    index: int,
    *,
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
    allowed: set[int],
    label: str,
) -> int | ErrorValue:
    """Read an optional truncated integer flag; omitted defaults to 0."""
    if len(children) <= index or children[index].kind == "missing":
        return 0
    number = _number_argument(children[index], cells, sheet_name, budget)
    if isinstance(number, ErrorValue):
        return number
    truncated = math.trunc(number)
    if truncated not in allowed:
        return ErrorValue("#VALUE!", f"{label} must be one of {sorted(allowed)}")
    return truncated


def _regex_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """REGEXTEST / REGEXEXTRACT / REGEXREPLACE under the Excel-regex profile."""
    low, high = _REGEX_FUNCTION_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error

    if name == "REGEXTEST":
        values = _scalar_arguments(children[:2], cells, sheet_name, budget)
        if isinstance(values, ErrorValue):
            return values
        case_sensitivity = _regex_optional_flag(
            children,
            2,
            cells=cells,
            sheet_name=sheet_name,
            budget=budget,
            allowed={0, 1},
            label="REGEXTEST case_sensitivity",
        )
        if isinstance(case_sensitivity, ErrorValue):
            return case_sensitivity
        text = _text(values[0])
        if isinstance(text, ErrorValue):
            return text
        pattern_text = _text(values[1])
        if isinstance(pattern_text, ErrorValue):
            return pattern_text
        compiled = _compile_excel_regex(pattern_text, case_sensitivity == 1)
        if isinstance(compiled, ErrorValue):
            return compiled
        return compiled.search(text) is not None

    if name == "REGEXEXTRACT":
        values = _scalar_arguments(children[:2], cells, sheet_name, budget)
        if isinstance(values, ErrorValue):
            return values
        return_mode = _regex_optional_flag(
            children,
            2,
            cells=cells,
            sheet_name=sheet_name,
            budget=budget,
            allowed={0, 1, 2},
            label="REGEXEXTRACT return_mode",
        )
        if isinstance(return_mode, ErrorValue):
            return return_mode
        case_sensitivity = _regex_optional_flag(
            children,
            3,
            cells=cells,
            sheet_name=sheet_name,
            budget=budget,
            allowed={0, 1},
            label="REGEXEXTRACT case_sensitivity",
        )
        if isinstance(case_sensitivity, ErrorValue):
            return case_sensitivity
        text = _text(values[0])
        if isinstance(text, ErrorValue):
            return text
        pattern_text = _text(values[1])
        if isinstance(pattern_text, ErrorValue):
            return pattern_text
        compiled = _compile_excel_regex(pattern_text, case_sensitivity == 1)
        if isinstance(compiled, ErrorValue):
            return compiled
        if return_mode == 0:
            match = compiled.search(text)
            if match is None:
                return ErrorValue("#N/A", "REGEXEXTRACT found no match")
            return _bounded_text(match.group(0), "REGEXEXTRACT")
        if return_mode == 1:
            matches = [item.group(0) for item in compiled.finditer(text)]
            if not matches:
                return ErrorValue("#N/A", "REGEXEXTRACT found no match")
            if len(matches) > _MAX_REGEX_ARRAY_CELLS:
                return ErrorValue("#NUM!", "REGEXEXTRACT exceeds the 100000-cell evaluation limit")
            bounded: list[str] = []
            for item in matches:
                text_item = _bounded_text(item, "REGEXEXTRACT")
                if isinstance(text_item, ErrorValue):
                    return text_item
                bounded.append(text_item)
            return ArrayValue((tuple(bounded),))
        # return_mode 2: capturing groups from the first match
        match = compiled.search(text)
        if match is None:
            return ErrorValue("#N/A", "REGEXEXTRACT found no match")
        if compiled.groups == 0:
            return ErrorValue(
                "#N/A",
                "REGEXEXTRACT return_mode 2 requires capturing groups in this evaluator profile",
            )
        groups: list[str] = []
        for index in range(1, compiled.groups + 1):
            captured = match.group(index)
            text_item = _bounded_text("" if captured is None else captured, "REGEXEXTRACT")
            if isinstance(text_item, ErrorValue):
                return text_item
            groups.append(text_item)
        if len(groups) > _MAX_REGEX_ARRAY_CELLS:
            return ErrorValue("#NUM!", "REGEXEXTRACT exceeds the 100000-cell evaluation limit")
        return ArrayValue((tuple(groups),))

    # REGEXREPLACE
    values = _scalar_arguments(children[:3], cells, sheet_name, budget)
    if isinstance(values, ErrorValue):
        return values
    occurrence = 0
    if len(children) >= 4 and children[3].kind != "missing":
        number = _number_argument(children[3], cells, sheet_name, budget)
        if isinstance(number, ErrorValue):
            return number
        occurrence = math.trunc(number)
    case_sensitivity = _regex_optional_flag(
        children,
        4,
        cells=cells,
        sheet_name=sheet_name,
        budget=budget,
        allowed={0, 1},
        label="REGEXREPLACE case_sensitivity",
    )
    if isinstance(case_sensitivity, ErrorValue):
        return case_sensitivity
    text = _text(values[0])
    if isinstance(text, ErrorValue):
        return text
    pattern_text = _text(values[1])
    if isinstance(pattern_text, ErrorValue):
        return pattern_text
    replacement = _text(values[2])
    if isinstance(replacement, ErrorValue):
        return replacement
    compiled = _compile_excel_regex(pattern_text, case_sensitivity == 1)
    if isinstance(compiled, ErrorValue):
        return compiled
    matches = list(compiled.finditer(text))
    if not matches:
        return _bounded_text(text, "REGEXREPLACE")
    if occurrence == 0:
        selected_indexes = set(range(len(matches)))
    elif occurrence > 0:
        if occurrence > len(matches):
            return _bounded_text(text, "REGEXREPLACE")
        selected_indexes = {occurrence - 1}
    else:
        index = len(matches) + occurrence
        if index < 0:
            return _bounded_text(text, "REGEXREPLACE")
        selected_indexes = {index}
    parts: list[str] = []
    cursor = 0
    units = 0
    for index, match in enumerate(matches):
        if index not in selected_indexes:
            continue
        prefix = text[cursor : match.start()]
        units += _excel_text_length_units(prefix)
        if units > MAX_TEXT_LENGTH_UNITS:
            return _text_length_error("REGEXREPLACE")
        parts.append(prefix)
        expanded = _expand_excel_regex_replacement(replacement, match)
        units += _excel_text_length_units(expanded)
        if units > MAX_TEXT_LENGTH_UNITS:
            return _text_length_error("REGEXREPLACE")
        parts.append(expanded)
        cursor = match.end()
    suffix = text[cursor:]
    units += _excel_text_length_units(suffix)
    if units > MAX_TEXT_LENGTH_UNITS:
        return _text_length_error("REGEXREPLACE")
    parts.append(suffix)
    return "".join(parts)


def _encode_url(text: str) -> str:
    """Percent-encode text the way Microsoft's ENCODEURL example prints.

    Unreserved characters (A–Z, a–z, 0–9, ``-``, ``.``, ``_``, ``~``) stay
    literal; every other Unicode scalar is UTF-8 encoded and each octet is
    written as ``%HH`` with uppercase hex. Hand-rolled so the evaluator stays
    free of ``urllib``.
    """
    parts: list[str] = []
    for character in text:
        if character in _ENCODEURL_UNRESERVED:
            parts.append(character)
            continue
        for octet in character.encode("utf-8"):
            parts.append(f"%{octet:02X}")
    return "".join(parts)
# Twin of ``filterxml_call`` in rust/src/worksheet_functions.rs.
# Bounded XPath only: unprefixed name tests, `/` child, `//` descendant, `@attr`.
_FILTERXML_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")


@dataclass(frozen=True)
class _FilterXmlStep:
    axis: str  # "child" | "descendant"
    kind: str  # "elem" | "attr"
    name: str


def _filterxml_local_name(tag: str) -> str | None:
    """Return an unprefixed local name, or None when namespaces are present."""
    if tag.startswith("{") or ":" in tag:
        return None
    return tag


def _filterxml_parse_xpath(xpath: str) -> list[_FilterXmlStep] | ErrorValue:
    """Parse the Workbook Forge FILTERXML xpath profile into steps."""
    if not xpath:
        return ErrorValue("#VALUE!", "FILTERXML xpath is empty")
    refused = ("[", "]", "(", ")", "::", "*", "|", "'", '"', "=", " ", "\t", "\n", "\r")
    if any(token in xpath for token in refused):
        return ErrorValue("#VALUE!", "FILTERXML xpath is outside the bounded profile")
    steps: list[_FilterXmlStep] = []
    index = 0
    length = len(xpath)
    while index < length:
        if xpath.startswith("//", index):
            axis = "descendant"
            index += 2
        elif xpath[index] == "/":
            axis = "child"
            index += 1
        elif index == 0:
            axis = "child"
        else:
            return ErrorValue("#VALUE!", "FILTERXML xpath is outside the bounded profile")
        if index >= length:
            return ErrorValue("#VALUE!", "FILTERXML xpath is outside the bounded profile")
        if xpath[index] == "@":
            index += 1
            kind = "attr"
        else:
            kind = "elem"
        start = index
        while index < length and xpath[index] not in "/":
            index += 1
        name = xpath[start:index]
        if not name or not _FILTERXML_NAME.fullmatch(name):
            # Colon / non-profile names (including namespace prefixes) are #VALUE!.
            return ErrorValue("#VALUE!", "FILTERXML xpath is outside the bounded profile")
        steps.append(_FilterXmlStep(axis=axis, kind=kind, name=name))
    if not steps:
        return ErrorValue("#VALUE!", "FILTERXML xpath is outside the bounded profile")
    return steps


def _filterxml_reject_namespaces(root: Any) -> ErrorValue | None:
    """Refuse Clark/prefixed names and xmlns* attributes (bounded profile)."""
    for element in root.iter():
        if not isinstance(element.tag, str) or _filterxml_local_name(element.tag) is None:
            return ErrorValue("#VALUE!", "FILTERXML xml uses namespaces")
        for key in element.attrib:
            if key.startswith("{") or ":" in key or key == "xmlns" or key.startswith("xmlns"):
                return ErrorValue("#VALUE!", "FILTERXML xml uses namespaces")
    return None


def _filterxml_child_elements(node: Any | None, root: Any) -> list[Any]:
    if node is None:
        return [root]
    return [child for child in list(node) if isinstance(child.tag, str)]


def _filterxml_descendant_or_self(node: Any | None, root: Any) -> list[Any]:
    """Document-ordered elements on the descendant-or-self axis (incl. root)."""
    if node is None:
        return [element for element in root.iter() if isinstance(element.tag, str)]
    return [element for element in node.iter() if isinstance(element.tag, str)]


def _filterxml_proper_descendants(node: Any | None, root: Any) -> list[Any]:
    """Document-ordered proper descendants (exclude the context element).

    Abbreviated ``//name`` is ``descendant-or-self::node()/child::name``, so an
    element-name step never selects the context element itself. From the
    document node, the tree root remains reachable as a child of the document.
    """
    if node is None:
        return _filterxml_descendant_or_self(None, root)
    return [
        element
        for element in node.iter()
        if element is not node and isinstance(element.tag, str)
    ]


def _filterxml_dedupe_elements(elements: list[Any]) -> list[Any]:
    """Keep first occurrence of each element identity (document-order walks)."""
    seen: set[int] = set()
    unique: list[Any] = []
    for element in elements:
        marker = id(element)
        if marker in seen:
            continue
        seen.add(marker)
        unique.append(element)
    return unique


def _filterxml_eval(
    root: Any,
    steps: list[_FilterXmlStep],
) -> list[str] | ErrorValue:
    """Walk the bounded xpath; return attribute or element string-values.

    Context starts at a virtual document node whose only child is ``root``.
    """
    # None = document node; element = ElementTree node; str = attribute value.
    nodes: list[Any] = [None]
    for step in steps:
        next_nodes: list[Any] = []
        for node in nodes:
            if isinstance(node, str):
                continue
            if step.kind == "attr":
                # //@attr walks descendant-or-self (attributes of self count).
                if node is None:
                    sources = (
                        _filterxml_descendant_or_self(None, root)
                        if step.axis == "descendant"
                        else []
                    )
                elif step.axis == "descendant":
                    sources = _filterxml_descendant_or_self(node, root)
                else:
                    sources = [node]
                for element in sources:
                    if step.name in element.attrib:
                        next_nodes.append(element.attrib[step.name])
                continue
            sources = (
                _filterxml_proper_descendants(node, root)
                if step.axis == "descendant"
                else _filterxml_child_elements(node, root)
            )
            for element in sources:
                if _filterxml_local_name(element.tag) == step.name:
                    next_nodes.append(element)
        # Overlapping descendant walks can rediscover the same element.
        if step.kind == "elem":
            next_nodes = _filterxml_dedupe_elements(next_nodes)
        nodes = next_nodes
    if not nodes:
        return ErrorValue("#VALUE!", "FILTERXML matched no nodes")
    values: list[str] = []
    for node in nodes:
        if isinstance(node, str):
            values.append(node)
        elif node is None:
            continue
        else:
            values.append("".join(node.itertext()))
    if not values:
        return ErrorValue("#VALUE!", "FILTERXML matched no nodes")
    return values


def _filterxml_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """FILTERXML(xml, xpath) under the local XML + bounded XPath profile."""
    arity_error = _arity_range("FILTERXML", 2, 2, len(children))
    if arity_error is not None:
        return arity_error
    values = _scalar_arguments(children, cells, sheet_name, budget)
    if isinstance(values, ErrorValue):
        return values
    xml_text = _text(values[0])
    if isinstance(xml_text, ErrorValue):
        return xml_text
    xpath_text = _text(values[1])
    if isinstance(xpath_text, ErrorValue):
        return xpath_text
    steps = _filterxml_parse_xpath(xpath_text)
    if isinstance(steps, ErrorValue):
        return steps
    try:
        root = parse_xml(xml_text.encode("utf-8"))
    except XMLPatternError:
        return ErrorValue("#VALUE!", "FILTERXML xml is not valid")
    refused = _filterxml_reject_namespaces(root)
    if refused is not None:
        return refused
    matched = _filterxml_eval(root, steps)
    if isinstance(matched, ErrorValue):
        return matched
    bounded: list[str] = []
    for item in matched:
        text_item = _bounded_text(item, "FILTERXML")
        if isinstance(text_item, ErrorValue):
            return text_item
        bounded.append(text_item)
    if len(bounded) == 1:
        return bounded[0]
    if len(bounded) > ARRAY_VALUE_ELEMENTS:
        return ErrorValue("#NUM!", "FILTERXML exceeds the 100000-cell evaluation limit")
    # Column array (Microsoft spill examples are vertical); no worksheet spill.
    return ArrayValue(tuple((item,) for item in bounded))


def _join_text_bounded(
    pieces: Iterable[str | ErrorValue],
    delimiter: str | Sequence[str] = "",
    operation: str = "formula text result",
) -> str | ErrorValue:
    """Check the final UTF-16 size before allocating a joined string.

    A sequence of delimiters is used in order, one per gap, and starts again
    at the first when it runs out.
    """
    delimiters = (delimiter,) if isinstance(delimiter, str) else tuple(delimiter) or ("",)
    delimiter_units = [_excel_text_length_units(item) for item in delimiters]
    output: list[str] = []
    units = 0
    for piece in pieces:
        if isinstance(piece, ErrorValue):
            return piece
        if output:
            gap = (len(output) // 2) % len(delimiters)
            units += delimiter_units[gap]
            output.append(delimiters[gap])
        units += _excel_text_length_units(piece)
        if units > MAX_TEXT_LENGTH_UNITS:
            return _text_length_error(operation)
        output.append(piece)
    return "".join(output)


def _text_join_concat_call(
    name: str, args: tuple[object, ...], flat: list[object]
) -> object:
    """TEXTJOIN / CONCAT bodies after eager flatten (twin of Rust).

    Arity / first-error / flatten stay in ``__init__._function``.
    """
    if name == "TEXTJOIN":
        # Microsoft's example 3 joins with a range of delimiters, used in
        # order and started again at the first when they run out.
        delimiters: list[str] = []
        for value in _flatten((args[0],)):
            delimiter = _text(value)
            if isinstance(delimiter, ErrorValue):
                return delimiter
            delimiters.append(delimiter)
        if isinstance(args[1], (_Range, ArrayValue)):
            return ErrorValue("#VALUE!", "TEXTJOIN ignore_empty must be one value")
        ignore_empty = _truth(args[1])
        if isinstance(ignore_empty, ErrorValue):
            return ignore_empty

        def pieces() -> Iterable[str | ErrorValue]:
            for value in _flatten(args[2:]):
                piece = _text(value)
                if isinstance(piece, ErrorValue) or not (ignore_empty and piece == ""):
                    yield piece

        return _join_text_bounded(pieces(), delimiters, "TEXTJOIN result")
    if name == "CONCAT":
        return _join_text_bounded(
            (_text(value) for value in flat if value is not None), operation="CONCAT result"
        )
    return ErrorValue("#NAME?", f"unsupported function {name}")


def _text_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """CONCATENATE, EXACT, PROPER, REPT, REPLACE, VALUE, CHAR, CLEAN, CODE, ENCODEURL, UNICHAR and UNICODE."""
    low, high = _TEXT_FUNCTION_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error
    values = _scalar_arguments(children, cells, sheet_name, budget)
    if isinstance(values, ErrorValue):
        return values
    if name == "VALUE":
        return _value_of(values[0])
    if name in {"CHAR", "UNICHAR", "REPT", "REPLACE"}:
        # Text first, then numbers, in argument order.
        converted: list[object] = []
        numeric = {"CHAR": {0}, "UNICHAR": {0}, "REPT": {1}, "REPLACE": {1, 2}}[name]
        for index, value in enumerate(values):
            item = _binary64(value) if index in numeric else _text(value)
            if isinstance(item, ErrorValue):
                return item
            converted.append(math.trunc(item) if index in numeric else item)
        if name == "CHAR":
            code = converted[0]
            # Codes 128 to 255 depend on the computer's character set.
            if not 1 <= code <= 127:  # type: ignore[operator]
                return ErrorValue("#VALUE!", "CHAR supports codes 1 through 127")
            return chr(code)  # type: ignore[arg-type]
        if name == "UNICHAR":
            code = converted[0]
            if not 1 <= code <= _UNICODE_CODE_POINT_MAX:  # type: ignore[operator]
                return ErrorValue("#VALUE!", "UNICHAR number is out of range")
            if _UNICODE_SURROGATE_START <= code <= _UNICODE_SURROGATE_END:  # type: ignore[operator]
                return ErrorValue("#N/A", "UNICHAR does not encode a surrogate")
            return chr(code)  # type: ignore[arg-type]
        if name == "REPT":
            text, times = converted
            assert isinstance(text, str) and isinstance(times, int)
            if times < 0:
                return ErrorValue("#VALUE!", "REPT count must not be negative")
            if not text:
                return ""
            if _excel_text_length_units(text) * times > MAX_TEXT_LENGTH_UNITS:
                return _text_length_error("REPT")
            return text * times
        old, start, count, new = converted
        return _replace_text(old, start, count, new)  # type: ignore[arg-type]
    texts: list[str] = []
    for value in values:
        text = _text(value)
        if isinstance(text, ErrorValue):
            return text
        texts.append(text)
    if name == "CONCATENATE":
        return _join_text_bounded(texts, "", "CONCATENATE")
    if name == "EXACT":
        return texts[0] == texts[1]
    if name == "PROPER":
        return _bounded_text(_proper_case(texts[0]), "PROPER")
    if name == "CLEAN":
        # Microsoft: the first 32 nonprinting ASCII characters (0 through 31).
        cleaned = "".join(character for character in texts[0] if ord(character) >= 32)
        return _bounded_text(cleaned, "CLEAN")
    if name == "ENCODEURL":
        return _bounded_text(_encode_url(texts[0]), "ENCODEURL")
    first = texts[0][:1]
    if name == "UNICODE":
        if not first:
            return ErrorValue("#VALUE!", "UNICODE requires a first character")
        return float(ord(first))
    if not first or not first.isascii() or first == "\0":
        return ErrorValue("#VALUE!", "CODE supports ASCII first characters only")
    return float(ord(first))


def _choose_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """CHOOSE: evaluate only the selected value and keep it a reference."""
    arity_error = _arity_range("CHOOSE", 2, 255, len(children))
    if arity_error is not None:
        return arity_error
    index = _number_argument(children[0], cells, sheet_name, budget)
    if isinstance(index, ErrorValue):
        return index
    index = math.trunc(index)
    if index < 1 or index > len(children) - 1:
        return ErrorValue("#VALUE!", "CHOOSE index is outside the list of values")
    chosen = children[index]
    return _with_reference(chosen, _eval(chosen, cells, sheet_name, budget))


def _dimension_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """ROWS and COLUMNS. A reference is measured from its addresses.

    Its cells are not read; the limit on the size of a range still applies.
    """
    arity_error = _arity_range(name, 1, 1, len(children))
    if arity_error is not None:
        return arity_error
    child = children[0]
    if child.kind == "cell":
        rows = columns = 1
    elif child.kind == "range":
        start, end, _sheet = child.value  # type: ignore[misc]
        try:
            first_row, first_column = _coordinate(start)
            last_row, last_column = _coordinate(end)
        except ValueError as error:
            return ErrorValue("#REF!", str(error))
        rows = abs(first_row - last_row) + 1
        columns = abs(first_column - last_column) + 1
        if rows * columns > 1_000_000:
            return ErrorValue("#NUM!", "range exceeds the 1000000-cell evaluation limit")
    else:
        value = _dereference(_eval(child, cells, sheet_name, budget))
        if isinstance(value, ErrorValue):
            return value
        if isinstance(value, _Range):
            rows, columns = value.rows, value.columns
        elif isinstance(value, ArrayValue):
            rows = len(value.rows)
            columns = len(value.rows[0]) if value.rows else 0
        else:
            rows = columns = 1
    return float(rows if name == "ROWS" else columns)


_EXCEL_MAX_ROW = 1_048_576
_EXCEL_MAX_COLUMN = 16_384


def _formula_cell_row_column(cell_key: str) -> tuple[int, int] | ErrorValue:
    """Row and column of the formula cell from its canonical ``Sheet!A1`` key.

    When no formula cell is supplied, the evaluator treats the formula as if it
    sat on ``A1`` (row 1, column 1). That is a Workbook Forge profile;
    Microsoft always has a worksheet cell.
    """
    if not cell_key:
        return 1, 1
    address = cell_key.rsplit("!", 1)[-1]
    try:
        return _coordinate(address)
    except ValueError as error:
        return ErrorValue("#REF!", str(error))


def _row_column_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """ROW and COLUMN. A reference is read from its address, not its value.

    Microsoft: an omitted reference is the cell that holds the formula. A range
    that is not entered as an array returns the first row (ROW) or the leftmost
    column (COLUMN), matching Microsoft's COLUMN non-array rule. Cells are not
    read, so an error value in the reference does not matter. A non-reference
    argument returns ``#VALUE!``. Vertical or horizontal array results for a
    multi-cell reference are outside this slice.
    """
    arity_error = _arity_range(name, 0, 1, len(children))
    if arity_error is not None:
        return arity_error
    if not children or children[0].kind == "missing":
        if children and children[0].kind == "missing":
            return ErrorValue("#VALUE!", f"{name} reference cannot be an empty argument")
        position = _formula_cell_row_column(budget.cell_key)
        if isinstance(position, ErrorValue):
            return position
        row, column = position
        return float(row if name == "ROW" else column)
    child = children[0]
    if child.kind == "cell":
        address, _sheet = child.value  # type: ignore[misc]
        try:
            row, column = _coordinate(address)
        except ValueError as error:
            return ErrorValue("#REF!", str(error))
        return float(row if name == "ROW" else column)
    if child.kind == "range":
        start, end, _sheet = child.value  # type: ignore[misc]
        try:
            first_row, first_column = _coordinate(start)
            last_row, last_column = _coordinate(end)
        except ValueError as error:
            return ErrorValue("#REF!", str(error))
        row = min(first_row, last_row)
        column = min(first_column, last_column)
        return float(row if name == "ROW" else column)
    value = _dereference(_eval(child, cells, sheet_name, budget))
    if isinstance(value, ErrorValue):
        return value
    return ErrorValue("#VALUE!", f"{name} needs a cell or range reference")


def _address_sheet_prefix(sheet_text: str) -> str:
    """Sheet name for ADDRESS: quote when Excel would, leave simple names bare."""
    if sheet_text and all(
        ("A" <= character <= "Z")
        or ("a" <= character <= "z")
        or ("0" <= character <= "9")
        or character == "_"
        for character in sheet_text
    ) and not sheet_text[0].isdigit() and _CELL_RE.fullmatch(sheet_text) is None:
        return f"{sheet_text}!"
    return "'" + sheet_text.replace("'", "''") + "'!"


def _address_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """ADDRESS from Microsoft's abs_num / A1 / sheet_text table."""
    arity_error = _arity_range("ADDRESS", 2, 5, len(children))
    if arity_error is not None:
        return arity_error
    if any(child.kind == "missing" for child in children[:2]):
        return ErrorValue("#VALUE!", "ADDRESS row_num and column_num are required")

    def optional(index: int) -> _Node | None:
        if len(children) <= index or children[index].kind == "missing":
            return None
        return children[index]

    row_value = _eval_value(children[0], cells, sheet_name, budget)
    column_value = _eval_value(children[1], cells, sheet_name, budget)
    abs_node = optional(2)
    a1_node = optional(3)
    sheet_node = optional(4)
    for value in (row_value, column_value):
        if isinstance(value, ErrorValue):
            return value
    abs_num = 1.0
    if abs_node is not None:
        abs_value = _eval_value(abs_node, cells, sheet_name, budget)
        if isinstance(abs_value, ErrorValue):
            return abs_value
        abs_number = _binary64(abs_value)
        if isinstance(abs_number, ErrorValue):
            return abs_number
        abs_num = abs_number
    a1_style = True
    if a1_node is not None:
        a1_value = _eval_value(a1_node, cells, sheet_name, budget)
        if isinstance(a1_value, ErrorValue):
            return a1_value
        flag = _truth(a1_value)
        if isinstance(flag, ErrorValue):
            return flag
        a1_style = flag
    sheet_text: str | None = None
    if sheet_node is not None:
        sheet_value = _eval_value(sheet_node, cells, sheet_name, budget)
        if isinstance(sheet_value, ErrorValue):
            return sheet_value
        text = _text(sheet_value)
        if isinstance(text, ErrorValue):
            return text
        sheet_text = text

    row_number = _binary64(row_value)
    column_number = _binary64(column_value)
    for value in (row_number, column_number):
        if isinstance(value, ErrorValue):
            return value
    # Fractional row/column/abs_num are truncated toward zero as a Workbook
    # Forge profile; Microsoft's ADDRESS page does not define fractions.
    row = math.trunc(row_number)
    column = math.trunc(column_number)
    abs_code = math.trunc(abs_num)
    if row < 1 or row > _EXCEL_MAX_ROW or column < 1 or column > _EXCEL_MAX_COLUMN:
        return ErrorValue("#VALUE!", "ADDRESS row_num or column_num is outside the worksheet")
    if abs_code not in {1, 2, 3, 4}:
        return ErrorValue("#VALUE!", "ADDRESS abs_num must be 1 through 4")

    if a1_style:
        letters = _column_name(column)
        absolute_column = abs_code in {1, 3}
        absolute_row = abs_code in {1, 2}
        cell = (
            ("$" if absolute_column else "")
            + letters
            + ("$" if absolute_row else "")
            + str(row)
        )
    else:
        row_part = f"R{row}" if abs_code in {1, 2} else f"R[{row}]"
        column_part = f"C{column}" if abs_code in {1, 3} else f"C[{column}]"
        cell = row_part + column_part
    if sheet_text is None:
        return cell
    return _address_sheet_prefix(sheet_text) + cell


def _areas_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """AREAS: how many contiguous blocks a reference names.

    A cell or range written in the formula is one area and is not read. A
    reference union in extra parentheses counts its references, so Microsoft's
    AREAS((B2:D4,E5,F6:I9)) is 3. An intersection is one area, or #NULL! when
    its references do not overlap (AREAS(B2:D4 B2) is 1). A successful INDEX
    or OFFSET result counts as one area. A computed error that is not a
    selected cell is returned. A typed value or computed array is #VALUE!.
    """
    arity_error = _arity_range("AREAS", 1, 1, len(children))
    if arity_error is not None:
        return arity_error
    child = children[0]
    if child.kind == "union":
        # An item that resolved to an error (an intersection with no overlap
        # is #NULL!) is returned rather than counted; references are not read.
        for item in child.children:
            if item.kind == "literal" and isinstance(item.value, ErrorValue):
                return item.value
        return float(len(child.children))
    if child.kind in {"cell", "range"}:
        return 1.0
    value = _eval(child, cells, sheet_name, budget)
    if isinstance(value, ErrorValue):
        return value
    if isinstance(value, ArrayValue):
        return ErrorValue("#VALUE!", "AREAS requires a reference")
    if isinstance(value, (_Range, _Referenced)) or _returns_reference(child):
        return 1.0
    return ErrorValue("#VALUE!", "AREAS requires a reference")



def _formula_bar_text(text: str) -> str:
    """Formula-bar text: leading ``=`` when the stored body lacks one."""
    body = text.strip()
    return body if body.startswith("=") else "=" + body


def _metadata_formula_key(
    address: str, sheet: str | None, sheet_name: str
) -> tuple[str, str]:
    """Qualified and local keys for a cell's authored formula text."""
    local = address.replace("$", "").upper()
    origin = (sheet if sheet is not None else sheet_name).casefold()
    return f"{origin}!{local}", local


def _authored_formula(
    address: str, sheet: str | None, sheet_name: str, budget: _WildcardBudget
) -> str | None:
    """Authored formula text for a cell, or None when the cell holds a value."""
    qualified, local = _metadata_formula_key(address, sheet, sheet_name)
    origin = (sheet if sheet is not None else sheet_name)
    formulas = budget.cell_formulas
    # Standalone evaluate may store casefolded Sheet!A1 keys; the toolkit keeps
    # the workbook's authored sheet casing. Try both, then a casefold scan.
    candidates = (
        qualified,
        local,
        f"{origin}!{local}",
    )
    for key in candidates:
        text = formulas.get(key)
        if text is not None and str(text).strip():
            return _formula_bar_text(str(text))
    folded_sheet = origin.casefold()
    for key, text in formulas.items():
        if "!" not in key:
            continue
        key_sheet, key_address = key.rsplit("!", 1)
        if (
            key_sheet.casefold() == folded_sheet
            and key_address.replace("$", "").upper() == local
            and str(text).strip()
        ):
            return _formula_bar_text(str(text))
    # Self-reference: Microsoft documents FORMULATEXT of the formula cell itself.
    cell_key = budget.cell_key
    if cell_key and "!" in cell_key:
        key_sheet, key_address = cell_key.rsplit("!", 1)
        if (
            key_sheet.casefold() == folded_sheet
            and key_address.replace("$", "").upper() == local
        ):
            source = budget.formula_source
            if source:
                return _formula_bar_text(source)
    elif cell_key and cell_key.replace("$", "").upper() == local and sheet is None:
        source = budget.formula_source
        if source:
            return _formula_bar_text(source)
    return None


def _reference_within_grid(address: str) -> bool:
    """Whether an A1 address sits on Excel's worksheet grid."""
    try:
        row, column = _coordinate(address)
    except ValueError:
        return False
    return 1 <= row <= _EXCEL_MAX_ROW and 1 <= column <= _EXCEL_MAX_COLUMN


def _reference_sheet_and_corner(
    child: _Node,
) -> tuple[str | None, str] | ErrorValue | None:
    """Sheet (or None for current) and upper-left address of a cell/range AST.

    Returns None when the argument is not a written reference. Invalid grid
    addresses become ``#REF!`` so ISREF can treat them as non-references.
    """
    if child.kind == "cell":
        address, sheet = child.value  # type: ignore[misc]
        if not _reference_within_grid(address):
            return ErrorValue("#REF!", "reference is outside the worksheet")
        return sheet, address
    if child.kind == "range":
        start, end, sheet = child.value  # type: ignore[misc]
        if not _reference_within_grid(start) or not _reference_within_grid(end):
            return ErrorValue("#REF!", "reference is outside the worksheet")
        try:
            first_row, first_column = _coordinate(start)
            last_row, last_column = _coordinate(end)
        except ValueError as error:
            return ErrorValue("#REF!", str(error))
        corner = f"{_column_name(min(first_column, last_column))}{min(first_row, last_row)}"
        return sheet, corner
    return None


def _workbook_sheet_names(sheet_name: str, budget: _WildcardBudget) -> tuple[str, ...]:
    """Workbook sheet order; a scalar evaluate with no list is one sheet."""
    names = budget.sheet_names
    if names:
        return names
    return (sheet_name,)


def _sheet_number(name: str, sheet_name: str, budget: _WildcardBudget) -> float | ErrorValue:
    """1-based sheet index; unknown name is ``#N/A`` (Microsoft SHEET)."""
    names = _workbook_sheet_names(sheet_name, budget)
    folded = name.casefold()
    for index, candidate in enumerate(names, start=1):
        if candidate.casefold() == folded:
            return float(index)
    return ErrorValue("#N/A", f"unknown sheet {name!r}")


def _isref_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """ISREF: TRUE when the argument is a reference (Microsoft IS functions).

    A cell or range written in the formula is a reference when it sits on the
    grid (XYZ1 is outside column XFD, so FALSE). INDEX/OFFSET results that
    carry reference provenance are references. Typed values, array constants,
    and Excel errors are not.
    """
    arity_error = _arity_range("ISREF", 1, 1, len(children))
    if arity_error is not None:
        return arity_error
    child = children[0]
    if child.kind == "missing":
        return ErrorValue("#VALUE!", "ISREF reference is required")
    corner = _reference_sheet_and_corner(child)
    if isinstance(corner, ErrorValue):
        # Out-of-grid A1 text is not a valid reference (Microsoft ISREF(XYZ1)).
        return False
    if corner is not None:
        return True
    value = _eval(child, cells, sheet_name, budget)
    if isinstance(value, (_Range, _Referenced)):
        return True
    if isinstance(value, ErrorValue):
        return False
    if isinstance(value, ArrayValue):
        return False
    if _returns_reference(child):
        return True
    return False


def _formulatext_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """FORMULATEXT: formula-bar text of the referenced cell (Microsoft)."""
    arity_error = _arity_range("FORMULATEXT", 1, 1, len(children))
    if arity_error is not None:
        return arity_error
    child = children[0]
    if child.kind == "missing":
        return ErrorValue("#VALUE!", "FORMULATEXT reference is required")
    corner = _reference_sheet_and_corner(child)
    if isinstance(corner, ErrorValue):
        return corner
    if corner is None:
        value = _eval(child, cells, sheet_name, budget)
        if isinstance(value, ErrorValue):
            return value
        if isinstance(value, (_Range, _Referenced)) or _returns_reference(child):
            # INDEX/OFFSET selected a cell, but FORMULATEXT needs an address.
            # Without a recoverable A1 corner this slice returns #N/A.
            return ErrorValue("#N/A", "FORMULATEXT needs a cell with a formula")
        return ErrorValue("#VALUE!", "FORMULATEXT requires a reference")
    sheet, address = corner
    text = _authored_formula(address, sheet, sheet_name, budget)
    if text is None:
        return ErrorValue("#N/A", "cell does not contain a formula")
    if len(text) > 8192:
        return ErrorValue("#N/A", "formula is longer than 8192 characters")
    return text


def _isformula_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """ISFORMULA: TRUE when the referenced cell holds a formula (Microsoft)."""
    arity_error = _arity_range("ISFORMULA", 1, 1, len(children))
    if arity_error is not None:
        return arity_error
    child = children[0]
    if child.kind == "missing":
        return ErrorValue("#VALUE!", "ISFORMULA reference is required")
    corner = _reference_sheet_and_corner(child)
    if isinstance(corner, ErrorValue):
        return ErrorValue("#VALUE!", "ISFORMULA requires a valid reference")
    if corner is None:
        value = _eval(child, cells, sheet_name, budget)
        if isinstance(value, ErrorValue):
            return ErrorValue("#VALUE!", "ISFORMULA requires a reference")
        if isinstance(value, (_Range, _Referenced)) or _returns_reference(child):
            return ErrorValue("#VALUE!", "ISFORMULA needs a recoverable cell address")
        return ErrorValue("#VALUE!", "ISFORMULA requires a reference")
    sheet, address = corner
    return _authored_formula(address, sheet, sheet_name, budget) is not None


def _sheet_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """SHEET: 1-based sheet number of a reference, name, or the formula cell."""
    arity_error = _arity_range("SHEET", 0, 1, len(children))
    if arity_error is not None:
        return arity_error
    if not children or children[0].kind == "missing":
        if children and children[0].kind == "missing":
            return ErrorValue("#VALUE!", "SHEET value cannot be an empty argument")
        return _sheet_number(sheet_name, sheet_name, budget)
    child = children[0]
    corner = _reference_sheet_and_corner(child)
    if isinstance(corner, ErrorValue):
        return corner
    if corner is not None:
        sheet, _address = corner
        return _sheet_number(sheet if sheet is not None else sheet_name, sheet_name, budget)
    value = _eval_value(child, cells, sheet_name, budget)
    if isinstance(value, ErrorValue):
        # Microsoft: invalid reference → #REF!; unknown sheet name text → #N/A.
        if value.code in {"#REF!", "#REF"}:
            return value
        return value
    if isinstance(value, str):
        return _sheet_number(value, sheet_name, budget)
    return ErrorValue("#N/A", "SHEET value is not a sheet name or reference")


def _sheets_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """SHEETS: workbook sheet count, or 1 for a single-sheet reference."""
    arity_error = _arity_range("SHEETS", 0, 1, len(children))
    if arity_error is not None:
        return arity_error
    if not children or children[0].kind == "missing":
        if children and children[0].kind == "missing":
            return ErrorValue("#VALUE!", "SHEETS reference cannot be an empty argument")
        return float(len(_workbook_sheet_names(sheet_name, budget)))
    child = children[0]
    corner = _reference_sheet_and_corner(child)
    if isinstance(corner, ErrorValue):
        return corner
    if corner is not None:
        # A 3-D reference is not parsed; a single-sheet cell or range is one sheet.
        return 1.0
    value = _eval(child, cells, sheet_name, budget)
    if isinstance(value, ErrorValue):
        return ErrorValue("#REF!", value.message)
    if isinstance(value, (_Range, _Referenced)) or _returns_reference(child):
        return 1.0
    return ErrorValue("#REF!", "SHEETS requires a reference")


def _static_trunc_int(node: _Node) -> int | None:
    """A number written in the formula, truncated toward zero; otherwise None."""
    if node.kind == "number":
        try:
            value = float(str(node.value))
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value):
            return None
        return int(value)
    if node.kind == "literal" and type(node.value) in (int, float):
        value = float(node.value)
        if not math.isfinite(value):
            return None
        return int(value)
    if node.kind == "unary" and node.children:
        inner = _static_trunc_int(node.children[0])
        if inner is None:
            return None
        if node.value == "-":
            return -inner
        if node.value == "+":
            return inner
    return None


def _offset_static_target(node: _Node) -> FormulaReference | None:
    """The range OFFSET selects when its origin and offsets are written numbers.

    Workbook graphs only include written cell/range nodes, so without this
    OFFSET(A1,1,0) would depend on A1 and miss A2. Off-grid or computed
    offsets leave the origin as the only reference; evaluation still runs.
    """
    if node.kind != "call" or _canonical_function_name(str(node.value)) != "OFFSET":
        return None
    children = node.children
    if not 3 <= len(children) <= 5:
        return None
    first = children[0]
    if first.kind == "intersect":
        # OFFSET(A1:C3 B2,5,0) reads B7: the origin is the cell the
        # intersection names, not either operand.
        first = _intersection_target(first)
    origin = _offset_origin(first)
    if isinstance(origin, ErrorValue):
        return None
    sheet, row, column, height, width = origin
    if children[1].kind == "missing" or children[2].kind == "missing":
        return None
    rows = _static_trunc_int(children[1])
    cols = _static_trunc_int(children[2])
    if rows is None or cols is None:
        return None
    if len(children) >= 4 and children[3].kind != "missing":
        height = _static_trunc_int(children[3])
        if height is None or height < 1:
            return None
    if len(children) >= 5 and children[4].kind != "missing":
        width = _static_trunc_int(children[4])
        if width is None or width < 1:
            return None
    start_row = row + rows
    start_column = column + cols
    end_row = start_row + height - 1
    end_column = start_column + width - 1
    if (
        start_row < 1
        or start_column < 1
        or end_row > _EXCEL_MAX_ROW
        or end_column > _EXCEL_MAX_COLUMN
    ):
        return None
    start = f"{_column_name(start_column)}{start_row}"
    if height == 1 and width == 1:
        return FormulaReference(start, None, sheet)
    end = f"{_column_name(end_column)}{end_row}"
    return FormulaReference(start, end, sheet)


def _offset_origin(child: _Node) -> tuple[str | None, int, int, int, int] | ErrorValue:
    """Sheet, origin row/column, height and width of a written cell or range."""
    if child.kind == "cell":
        address, sheet = child.value  # type: ignore[misc]
        try:
            row, column = _coordinate(address)
        except ValueError as error:
            return ErrorValue("#REF!", str(error))
        return sheet, row, column, 1, 1
    if child.kind == "range":
        start, end, sheet = child.value  # type: ignore[misc]
        try:
            first_row, first_column = _coordinate(start)
            last_row, last_column = _coordinate(end)
        except ValueError as error:
            return ErrorValue("#REF!", str(error))
        row = min(first_row, last_row)
        column = min(first_column, last_column)
        return sheet, row, column, abs(first_row - last_row) + 1, abs(first_column - last_column) + 1
    return ErrorValue("#VALUE!", "OFFSET reference must be a cell or range")


def _offset_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """OFFSET: a reference shifted by rows and columns.

    The first argument must be a cell or range written in the formula, so new
    addresses can be computed. INDEX and CHOOSE results have no addresses here
    and return #VALUE!. Height and width omitted keep the reference size;
    after truncating toward zero they must be at least 1. A result that leaves
    Excel's grid is #REF!. A one-cell result is a selected cell so SUM treats
    it as a reference; several cells are a range.
    """
    arity_error = _arity_range("OFFSET", 3, 5, len(children))
    if arity_error is not None:
        return arity_error
    origin = _offset_origin(children[0])
    if isinstance(origin, ErrorValue):
        if origin.code == "#VALUE!":
            computed = _eval(children[0], cells, sheet_name, budget)
            if isinstance(computed, ErrorValue):
                return computed
        return origin
    sheet, row, column, height, width = origin
    if children[1].kind == "missing" or children[2].kind == "missing":
        return ErrorValue("#VALUE!", "OFFSET rows and cols are required")
    rows = _number_argument(children[1], cells, sheet_name, budget)
    if isinstance(rows, ErrorValue):
        return rows
    cols = _number_argument(children[2], cells, sheet_name, budget)
    if isinstance(cols, ErrorValue):
        return cols
    if len(children) >= 4 and children[3].kind != "missing":
        height_arg = _number_argument(children[3], cells, sheet_name, budget)
        if isinstance(height_arg, ErrorValue):
            return height_arg
        height = int(height_arg)
        if height < 1:
            return ErrorValue("#VALUE!", "OFFSET height must be a positive number")
    if len(children) >= 5 and children[4].kind != "missing":
        width_arg = _number_argument(children[4], cells, sheet_name, budget)
        if isinstance(width_arg, ErrorValue):
            return width_arg
        width = int(width_arg)
        if width < 1:
            return ErrorValue("#VALUE!", "OFFSET width must be a positive number")
    start_row = row + int(rows)
    start_column = column + int(cols)
    end_row = start_row + height - 1
    end_column = start_column + width - 1
    if (
        start_row < 1
        or start_column < 1
        or end_row > _EXCEL_MAX_ROW
        or end_column > _EXCEL_MAX_COLUMN
    ):
        return ErrorValue("#REF!", "OFFSET reference is outside the worksheet")
    start = f"{_column_name(start_column)}{start_row}"
    end = f"{_column_name(end_column)}{end_row}"
    if height == 1 and width == 1:
        return _cell_value(start, cells, sheet, sheet_name)
    return _range_value(start, end, cells, sheet, sheet_name)


def _lookup_key(value: object) -> tuple[int, object] | None:
    """What a lookup compares: a number, text without case, or a logical value.

    The first item is the type; keys of different types never compare. An
    empty cell and an error value have no key and never match.
    """
    value = _dereference(value)
    if isinstance(value, bool):
        return (2, value)
    if isinstance(value, (int, float)):
        number = _binary64(value)
        return None if isinstance(number, ErrorValue) else (0, number)
    if isinstance(value, str):
        return (1, "".join(character.lower() for character in value))
    return None


def _approximate_position(keys: list[object], lookup: object) -> int | None:
    """The largest key of the lookup's type not above it; the last of equals."""
    wanted = _lookup_key(lookup)
    if wanted is None:
        return None
    best: tuple[int, tuple[int, object]] | None = None
    for index, value in enumerate(keys):
        key = _lookup_key(value)
        if key is None or key[0] != wanted[0] or key[1] > wanted[1]:  # type: ignore[operator]
            continue
        if best is None or not key[1] < best[1][1]:  # type: ignore[operator]
            best = (index, key)
    return None if best is None else best[0]


def _exact_position(
    keys: list[object], lookup: object, budget: _WildcardBudget
) -> int | None | ErrorValue:
    """The first key equal to the lookup; text lookups may hold wildcards.

    An error cell reached before a match is returned, matching exact MATCH and
    VLOOKUP. Approximate HLOOKUP still skips error cells via ``_lookup_key``.
    """
    wanted = _lookup_key(lookup)
    if wanted is None:
        return None
    pattern = _wildcard_pattern(lookup) if isinstance(lookup, str) else None
    if isinstance(pattern, ErrorValue):
        return pattern
    for index, value in enumerate(keys):
        if isinstance(value, ErrorValue):
            return value
        if pattern is not None:
            if not isinstance(value, str):
                continue
            matched = _wildcard_matches(pattern, value, budget)
            if isinstance(matched, ErrorValue):
                return matched
        else:
            matched = _lookup_key(value) == wanted
        if matched:
            return index
    return None


def _hlookup_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """HLOOKUP: find a value in a table's first row, return one from its column."""
    arity_error = _arity_range("HLOOKUP", 3, 4, len(children))
    if arity_error is not None:
        return arity_error
    lookup = _scalar_argument(children[0], cells, sheet_name, budget)
    if isinstance(lookup, ErrorValue):
        return lookup
    # The table is a range, a computed array, or one cell as a one-by-one
    # table. A value typed directly is not a table.
    table = _eval(children[1], cells, sheet_name, budget)
    if isinstance(table, _Referenced) or children[1].kind == "cell":
        table = _Range((_dereference(table),), 1, 1)
    elif isinstance(table, ArrayValue):
        table = _Range(
            tuple(value for row in table.rows for value in row),
            len(table.rows),
            len(table.rows[0]),
        )
    if isinstance(table, ErrorValue):
        return table
    if not isinstance(table, _Range):
        return ErrorValue("#VALUE!", "HLOOKUP table_array must be a reference or an array")
    row = _number_argument(children[2], cells, sheet_name, budget)
    if isinstance(row, ErrorValue):
        return row
    row = math.trunc(row)
    if row < 1:
        return ErrorValue("#VALUE!", "HLOOKUP row index must be at least 1")
    if row > table.rows:
        return ErrorValue("#REF!", "HLOOKUP row index is outside table_array")
    approximate: bool | ErrorValue = True
    if len(children) == 4:
        flag = _scalar_argument(children[3], cells, sheet_name, budget)
        if isinstance(flag, ErrorValue):
            return flag
        approximate = _truth(flag)
        if isinstance(approximate, ErrorValue):
            return approximate
    keys = list(table.values[: table.columns])
    found = (
        _approximate_position(keys, lookup)
        if approximate
        else _exact_position(keys, lookup, budget)
    )
    if isinstance(found, ErrorValue):
        return found
    if found is None:
        return ErrorValue("#N/A", "HLOOKUP value not found")
    return table.values[(row - 1) * table.columns + found]

def _type_info_call(name: str, args: tuple[object, ...]) -> object:
    """TYPE, ERROR.TYPE, N, T and the IS* information predicates.

    TYPE / ERROR.TYPE / IS* inspect Excel error values instead of propagating
    them. N and T still propagate. Ranges stay outside this slice except TYPE
    of an array constant, which Microsoft documents as 64.
    """
    if name in {"N", "T"}:
        if isinstance(args[0], (_Range, ArrayValue)):
            return ErrorValue(
                "#VALUE!", f"{name} does not accept a range argument in this evaluator"
            )
        value = args[0]
        if isinstance(value, ErrorValue):
            return value
        if name == "N":
            return _n_value(value)
        return value if isinstance(value, str) else ""
    if name == "TYPE" and isinstance(args[0], ArrayValue):
        return 64
    if isinstance(args[0], (_Range, ArrayValue)):
        return ErrorValue(
            "#VALUE!", f"{name} does not accept a range argument in this evaluator"
        )
    value = args[0]
    if name == "TYPE":
        return _type_code(value)
    if name == "ERROR.TYPE":
        return _error_type_code(value)
    if name in {"ISERR", "ISERROR", "ISNA"}:
        if not isinstance(value, ErrorValue):
            return False
        is_na = value.code in {"#N/A", "#N/A!"}
        return (
            name == "ISERROR" or (name == "ISNA" and is_na) or (name == "ISERR" and not is_na)
        )
    if name == "ISBLANK":
        return value is None
    if name == "ISNUMBER":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "ISTEXT":
        return isinstance(value, str)
    if name == "ISNONTEXT":
        return not isinstance(value, str)
    return isinstance(value, bool)


_SIMPLE_FINANCIAL_ARITY = {
    "EFFECT": (2, 2),
    "NOMINAL": (2, 2),
    "RRI": (3, 3),
    "PDURATION": (3, 3),
    "FVSCHEDULE": (2, 2),
    "DOLLARDE": (2, 2),
    "DOLLARFR": (2, 2),
    "ISPMT": (4, 4),
}


def _fraction_denominator_digits(fraction: int) -> int:
    """How many decimal digits Microsoft's dollar-fraction conversion uses."""
    digits = 0
    magnitude = float(fraction)
    while magnitude >= 1.0:
        magnitude /= 10.0
        digits += 1
    return digits


def _dollar_fraction_parts(
    number: float, fraction: float
) -> tuple[float, float, int, int] | ErrorValue:
    """Shared DOLLARDE/DOLLARFR truncation and digit scaling."""
    try:
        truncated = math.trunc(fraction)
    except (OverflowError, ValueError):
        return ErrorValue("#NUM!", "fraction is outside the supported numeric range")
    if truncated < 0:
        return ErrorValue("#NUM!", "fraction must not be negative")
    if truncated < 1:
        return ErrorValue("#DIV/0!", "fraction must be at least 1 after truncation")
    if not math.isfinite(number):
        return ErrorValue("#NUM!", "dollar amount must be finite")
    power = 10 ** _fraction_denominator_digits(truncated)
    sign = -1.0 if number < 0.0 else 1.0
    return abs(number), sign, truncated, power


def _interest_schedule(
    child: _Node,
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> list[float] | ErrorValue:
    """FVSCHEDULE rates: numbers or blanks (as zero); anything else is #VALUE!."""
    evaluated = _dereference(_eval(child, cells, sheet_name, budget))
    if isinstance(evaluated, ErrorValue):
        return evaluated
    if isinstance(evaluated, _Range):
        values = evaluated.values
    elif isinstance(evaluated, ArrayValue):
        values = tuple(item for row in evaluated.rows for item in row)
    else:
        values = (evaluated,)
    rates: list[float] = []
    for value in values:
        if isinstance(value, ErrorValue):
            return value
        if value is None or value == "":
            rates.append(0.0)
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return ErrorValue("#VALUE!", "FVSCHEDULE schedule values must be numbers or blank")
        number = _binary64(value)
        if isinstance(number, ErrorValue):
            return number
        if not math.isfinite(number):
            return ErrorValue("#NUM!", "FVSCHEDULE schedule rates must be finite")
        rates.append(float(number))
    return rates


def _simple_financial_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """EFFECT, NOMINAL, RRI, PDURATION, FVSCHEDULE, DOLLARDE, DOLLARFR and ISPMT."""
    low, high = _SIMPLE_FINANCIAL_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error

    if name == "FVSCHEDULE":
        principal = _number_argument(children[0], cells, sheet_name, budget)
        if isinstance(principal, ErrorValue):
            return principal
        rates = _interest_schedule(children[1], cells, sheet_name, budget)
        if isinstance(rates, ErrorValue):
            return rates
        try:
            result = float(principal)
            for rate in rates:
                result *= 1.0 + rate
        except OverflowError:
            return ErrorValue("#NUM!", "FVSCHEDULE result exceeds the supported numeric range")
        return _finite_number(result)

    # Shared scalar path: range rejection first, then the first formula error in
    # argument order, then left-to-right numeric coercion — matching Rust.
    numbers = _number_arguments(children, cells, sheet_name, budget)
    if isinstance(numbers, ErrorValue):
        return numbers

    if name in {"EFFECT", "NOMINAL"}:
        rate, npery_raw = numbers
        try:
            npery = math.trunc(npery_raw)
        except (OverflowError, ValueError):
            return ErrorValue("#NUM!", "npery is outside the supported numeric range")
        if rate <= 0.0 or npery < 1:
            return ErrorValue("#NUM!", f"{name} requires a positive rate and npery >= 1")
        try:
            if name == "EFFECT":
                result = (1.0 + rate / npery) ** npery - 1.0
            else:
                result = npery * ((1.0 + rate) ** (1.0 / npery) - 1.0)
        except OverflowError:
            return ErrorValue("#NUM!", f"{name} result exceeds the supported numeric range")
        return _finite_number(result)

    if name == "RRI":
        nper, present, future = numbers
        if nper <= 0.0 or present == 0.0:
            return ErrorValue("#NUM!", "RRI requires a positive nper and a non-zero present value")
        ratio = future / present
        if ratio < 0.0:
            return ErrorValue("#NUM!", "RRI requires a non-negative fv/pv ratio")
        try:
            result = ratio ** (1.0 / nper) - 1.0
        except OverflowError:
            return ErrorValue("#NUM!", "RRI result exceeds the supported numeric range")
        return _finite_number(result)

    if name == "PDURATION":
        rate, present, future = numbers
        if rate <= 0.0 or present <= 0.0 or future <= 0.0:
            return ErrorValue("#NUM!", "PDURATION requires positive rate, pv and fv")
        try:
            result = math.log(future / present) / math.log1p(rate)
        except (OverflowError, ValueError, ZeroDivisionError):
            return ErrorValue("#NUM!", "PDURATION result is outside the supported numeric range")
        return _finite_number(result)

    if name in {"DOLLARDE", "DOLLARFR"}:
        amount, fraction = numbers
        parts = _dollar_fraction_parts(amount, fraction)
        if isinstance(parts, ErrorValue):
            return parts
        # _dollar_fraction_parts returns (abs_amount, sign, truncated, power)
        absolute, sign, truncated, power = parts
        integer_part = math.floor(absolute)
        remainder = absolute - integer_part
        try:
            if name == "DOLLARDE":
                # Half-away-from-zero, matching Rust f64::round and Excel ROUND;
                # Python's builtin round is ties-to-even and diverges on .5.
                numerator = _round_half_away_from_zero(remainder * power)
                result = integer_part + numerator / truncated
            else:
                result = integer_part + remainder * truncated / power
        except OverflowError:
            return ErrorValue("#NUM!", f"{name} result exceeds the supported numeric range")
        return _finite_number(sign * result)

    rate, period, nper, present = numbers
    if nper == 0.0:
        return ErrorValue("#DIV/0!", "ISPMT has zero payment periods")
    try:
        result = present * rate * (period / nper - 1.0)
    except OverflowError:
        return ErrorValue("#NUM!", "ISPMT result exceeds the supported numeric range")
    return _finite_number(result)


def _day_count_serial(value: object, *, error_code: str) -> int | ErrorValue:
    """Truncate a day-count date toward zero and validate the Excel serial range."""
    number = _number(value)
    if isinstance(number, ErrorValue):
        return number
    if isinstance(number, float):
        if not math.isfinite(number):
            return ErrorValue(error_code, "date serial must be finite")
        serial = math.trunc(number)
    else:
        serial = int(number)
    if not 0 <= serial <= _MAX_EXCEL_DATE_SERIAL:
        return ErrorValue(error_code, "date serial is outside the supported range")
    return serial


def _coupon_serial_ymd(serial: int) -> tuple[int, int, int]:
    """Convert an Excel day serial to Y-M-D, including prior coupon dates below zero."""
    if serial >= 0:
        return _excel_serial_ymd(serial)
    value = date(1899, 12, 31) + timedelta(days=serial)
    return value.year, value.month, value.day


def _coupon_ymd_serial(year: int, month: int, day: int) -> int:
    """Convert an internal coupon date to a serial without the public lower bound."""
    if (year, month, day) == (1900, 2, 29):
        return 60
    value = date(year, month, day)
    serial = (value - date(1899, 12, 31)).days
    return serial + (1 if value >= date(1900, 3, 1) else 0)


@dataclass(frozen=True, slots=True)
class _CouponSchedule:
    previous: int
    previous_strict: int
    next: int
    coupons_remaining: int


def _coupon_schedule(settlement: int, maturity: int, frequency: int) -> _CouponSchedule:
    """Build a maturity-anchored coupon schedule under Workbook Forge' date profile."""
    settlement_year, settlement_month, _ = _excel_serial_ymd(settlement)
    maturity_year, maturity_month, maturity_day = _excel_serial_ymd(maturity)
    period_months = 12 // frequency
    maturity_month_index = maturity_year * 12 + maturity_month - 1
    settlement_month_index = settlement_year * 12 + settlement_month - 1
    maturity_is_month_end = maturity_day == _days_in_month(maturity_year, maturity_month)

    def coupon_date(periods_back: int) -> int:
        month_index = maturity_month_index - periods_back * period_months
        year, month_zero = divmod(month_index, 12)
        month = month_zero + 1
        last_day = _days_in_month(year, month)
        day = last_day if maturity_is_month_end else min(maturity_day, last_day)
        return _coupon_ymd_serial(year, month, day)

    periods_back = (maturity_month_index - settlement_month_index) // period_months
    if coupon_date(periods_back) > settlement:
        periods_back += 1
    previous = coupon_date(periods_back)
    return _CouponSchedule(
        previous=previous,
        previous_strict=coupon_date(periods_back + 1) if previous == settlement else previous,
        next=coupon_date(periods_back - 1),
        coupons_remaining=periods_back,
    )


def _days360_serials(start_serial: int, end_serial: int, *, european: bool) -> int:
    """Apply the DAYS360 US/NASD or European endpoint adjustments."""
    sign = 1
    if start_serial > end_serial:
        start_serial, end_serial = end_serial, start_serial
        sign = -1
    start_year, start_month, start_day = _coupon_serial_ymd(start_serial)
    end_year, end_month, end_day = _coupon_serial_ymd(end_serial)
    if european:
        if start_day == 31:
            start_day = 30
        if end_day == 31:
            end_day = 30
    else:
        if start_day == _days_in_month(start_year, start_month):
            start_day = 30
        if end_day == _days_in_month(end_year, end_month):
            if start_day < 30:
                if end_month == 12:
                    end_year, end_month = end_year + 1, 1
                else:
                    end_month += 1
                end_day = 1
            else:
                end_day = 30
    result = 360 * (end_year - start_year) + 30 * (end_month - start_month) + end_day - start_day
    return sign * result


def _yearfrac_actual_actual(start_serial: int, end_serial: int) -> float:
    """Sum signed day segments over their Excel calendar-year denominators."""
    if start_serial == end_serial:
        return 0.0
    sign = 1.0
    if start_serial > end_serial:
        start_serial, end_serial = end_serial, start_serial
        sign = -1.0
    total = 0.0
    cursor = start_serial
    while cursor < end_serial:
        year, _, _ = _excel_serial_ymd(cursor)
        if year == 1899:
            next_year = 1900
            year_length = 365
        elif year == 1900:
            next_year = 1901
            year_length = 366
        else:
            next_year = year + 1
            year_length = 366 if _is_excel_leap_year(year) else 365
        boundary = (
            _date_to_excel_serial(date(next_year, 1, 1))
            if next_year <= 9999
            else _MAX_EXCEL_DATE_SERIAL + 1
        )
        segment_end = min(end_serial, boundary)
        total += (segment_end - cursor) / year_length
        cursor = segment_end
    return sign * total


_COUP_PERIOD_NAMES = frozenset(
    {"COUPDAYBS", "COUPDAYS", "COUPDAYSNC", "COUPNCD", "COUPNUM", "COUPPCD"}
)


def _day_count_coupon_call(name: str, args: tuple[object, ...]) -> object:
    """DAYS360 / YEARFRAC / COUP* bodies after eager flatten (twin of Rust).

    Arity / first-error / flatten stay in ``__init__._function``.
    """
    if name in {"DAYS360", "YEARFRAC"}:
        date_error_code = "#NUM!" if name == "DAYS360" else "#VALUE!"
        start_serial = _day_count_serial(args[0], error_code=date_error_code)
        if isinstance(start_serial, ErrorValue):
            return start_serial
        end_serial = _day_count_serial(args[1], error_code=date_error_code)
        if isinstance(end_serial, ErrorValue):
            return end_serial
        if name == "DAYS360":
            method = 0 if len(args) < 3 or args[2] is None else args[2]
            if isinstance(method, bool):
                european = method
            elif isinstance(method, (int, float)):
                if isinstance(method, float) and not math.isfinite(method):
                    return ErrorValue("#VALUE!", "DAYS360 method must be FALSE/0 or TRUE/1")
                if method not in (0, 1):
                    return ErrorValue("#VALUE!", "DAYS360 method must be FALSE/0 or TRUE/1")
                european = method == 1
            else:
                return ErrorValue("#VALUE!", "DAYS360 method must be FALSE/0 or TRUE/1")
            return _days360_serials(start_serial, end_serial, european=european)

        basis_value: object = 0 if len(args) < 3 else args[2]
        basis_number = _number(basis_value)
        if isinstance(basis_number, ErrorValue):
            return basis_number
        if isinstance(basis_number, float) and not math.isfinite(basis_number):
            return ErrorValue("#NUM!", "YEARFRAC basis must be from 0 through 4")
        basis = math.trunc(basis_number)
        if not 0 <= basis <= 4:
            return ErrorValue("#NUM!", "YEARFRAC basis must be from 0 through 4")
        if basis == 1:
            return _yearfrac_actual_actual(start_serial, end_serial)
        factors = _security_day_count(start_serial, end_serial, basis)
        if isinstance(factors, ErrorValue):
            return factors
        days, days_in_year = factors
        return days / days_in_year

    if name not in _COUP_PERIOD_NAMES:
        return ErrorValue("#NAME?", f"unsupported function {name}")
    if len(args) < 3 or len(args) > 4:
        return _arity(name, "3 or 4", len(args))
    settlement = _day_count_serial(args[0], error_code="#VALUE!")
    if isinstance(settlement, ErrorValue):
        return settlement
    maturity = _day_count_serial(args[1], error_code="#VALUE!")
    if isinstance(maturity, ErrorValue):
        return maturity
    frequency_value = _number(args[2])
    if isinstance(frequency_value, ErrorValue):
        return frequency_value
    if isinstance(frequency_value, float) and not math.isfinite(frequency_value):
        return ErrorValue("#NUM!", "coupon frequency must be 1, 2, or 4")
    frequency = math.trunc(frequency_value)
    if frequency not in (1, 2, 4):
        return ErrorValue("#NUM!", "coupon frequency must be 1, 2, or 4")
    basis_value = 0 if len(args) < 4 or args[3] is None else _number(args[3])
    if isinstance(basis_value, ErrorValue):
        return basis_value
    if isinstance(basis_value, float) and not math.isfinite(basis_value):
        return ErrorValue("#NUM!", "coupon basis must be from 0 through 4")
    basis = math.trunc(basis_value)
    if not 0 <= basis <= 4:
        return ErrorValue("#NUM!", "coupon basis must be from 0 through 4")
    if settlement >= maturity:
        return ErrorValue("#NUM!", "settlement must be earlier than maturity")

    schedule = _coupon_schedule(settlement, maturity, frequency)
    days_bs = _coupon_days_bs(schedule.previous, settlement, basis)
    if name == "COUPDAYBS":
        return days_bs
    if name == "COUPDAYS":
        return _coupon_period_days(schedule.previous, schedule.next, frequency, basis)
    if name == "COUPDAYSNC":
        if basis == 0:
            period_days = 360 // frequency
            return period_days - days_bs
        if basis == 4:
            return _days360_serials(settlement, schedule.next, european=True)
        return schedule.next - settlement
    if name == "COUPNCD":
        return schedule.next
    if name == "COUPNUM":
        return schedule.coupons_remaining
    return schedule.previous_strict


_DISCOUNT_MATURITY_ARITY = {
    "TBILLPRICE": (3, 3),
    "TBILLYIELD": (3, 3),
    "TBILLEQ": (3, 3),
    "DISC": (4, 5),
    "INTRATE": (4, 5),
    "RECEIVED": (4, 5),
    "PRICEDISC": (4, 5),
    "YIELDDISC": (4, 5),
    "PRICEMAT": (5, 6),
    "YIELDMAT": (5, 6),
}


def _security_leap_period(start: int, end: int) -> bool:
    """Whether Actual/Actual DaysInYear counts a leap day for a <=1y span."""
    start_year, start_month, start_day = _excel_serial_ymd(start)
    end_year, end_month, end_day = _excel_serial_ymd(end)
    if start_year == end_year:
        return _is_excel_leap_year(start_year)
    if end_month == 2 and end_day == 29:
        return True
    if end_year != start_year + 1:
        return False
    if _is_excel_leap_year(start_year):
        return start_month <= 2
    if _is_excel_leap_year(end_year):
        return end_month > 2
    return False


def _within_one_calendar_year(start: int, end: int) -> bool:
    start_year, start_month, start_day = _excel_serial_ymd(start)
    end_year, end_month, end_day = _excel_serial_ymd(end)
    return start_year == end_year or (
        end_year == start_year + 1
        and (start_month > end_month or (start_month == end_month and start_day >= end_day))
    )


def _security_days_in_year(start: int, end: int) -> float:
    """ExcelFinancialFunctions DaysInYear(start, end) for security formulas."""
    if _within_one_calendar_year(start, end):
        return 366.0 if _security_leap_period(start, end) else 365.0
    start_year, _, _ = _excel_serial_ymd(start)
    end_year, _, _ = _excel_serial_ymd(end)
    tot_years = (end_year - start_year) + 1
    if tot_years <= 0:
        return 365.0
    tot_days = _excel_ymd_to_serial(end_year + 1, 1, 1) - _excel_ymd_to_serial(start_year, 1, 1)
    return tot_days / float(tot_years)


def _security_day_count(start: int, end: int, basis: int) -> tuple[float, float] | ErrorValue:
    """Return (days, days_in_year) for DISC/INTRATE/RECEIVED/PRICEDISC/YIELDDISC."""
    if basis in (0, 4):
        return float(_days360_serials(start, end, european=(basis == 4))), 360.0
    days = float(end - start)
    if basis == 1:
        return days, _security_days_in_year(start, end)
    if basis == 2:
        return days, 360.0
    return days, 365.0


def _maturity_day_count(
    settlement: int, maturity: int, issue: int, basis: int
) -> tuple[float, float, float, float] | ErrorValue:
    """Return (B, DIM, A, DSM) for PRICEMAT/YIELDMAT."""
    factors = _security_day_count(issue, maturity, basis)
    if isinstance(factors, ErrorValue):
        return factors
    dim, _ = factors
    accrued = _security_day_count(issue, settlement, basis)
    if isinstance(accrued, ErrorValue):
        return accrued
    a, _ = accrued
    if basis == 1:
        b = _security_days_in_year(issue, settlement)
    elif basis in (0, 2, 4):
        b = 360.0
    else:
        b = 365.0
    return b, dim, a, dim - a


def _add_years_serial(serial: int, years: int) -> int | ErrorValue:
    year, month, day = _excel_serial_ymd(serial)
    target_year = year + years
    if not 1 <= target_year <= 9999:
        return ErrorValue("#NUM!", "date is outside the supported range")
    day = min(day, _days_in_month(target_year, month))
    return _excel_ymd_to_serial(target_year, month, day)


def _optional_basis(value: object) -> int | ErrorValue:
    """Truncate a bond day-count basis to the integer 0..4 range."""
    basis_number = _binary64(value)
    if isinstance(basis_number, ErrorValue):
        return basis_number
    if not math.isfinite(basis_number):
        return ErrorValue("#NUM!", "basis must be from 0 through 4")
    basis = math.trunc(basis_number)
    if not 0 <= basis <= 4:
        return ErrorValue("#NUM!", "basis must be from 0 through 4")
    return basis


def _discount_maturity_values(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
    *,
    date_count: int,
    number_count: int,
    optional_basis: bool,
) -> tuple[list[int], list[float], int] | ErrorValue:
    """Dates, numbers and basis for discount/maturity securities."""
    required = date_count + number_count
    values: list[object] = []
    for index, child in enumerate(children):
        if optional_basis and index == required and child.kind == "missing":
            values.append(0.0)
            continue
        if child.kind == "missing":
            return ErrorValue("#VALUE!", "argument is required")
        values.append(_dereference(_eval(child, cells, sheet_name, budget)))
    if optional_basis and len(children) == required:
        values.append(0.0)
    if any(isinstance(value, (_Range, ArrayValue)) for value in values):
        return ErrorValue("#VALUE!", "argument must be a single value")
    for value in values:
        if isinstance(value, ErrorValue):
            return value
    dates: list[int] = []
    for value in values[:date_count]:
        serial = _day_count_serial(value, error_code="#VALUE!")
        if isinstance(serial, ErrorValue):
            return serial
        dates.append(serial)
    numbers: list[float] = []
    for value in values[date_count:date_count + number_count]:
        number = _binary64(value)
        if isinstance(number, ErrorValue):
            return number
        if not math.isfinite(number):
            return ErrorValue("#NUM!", "numeric argument must be finite")
        numbers.append(float(number))
    if not optional_basis:
        return dates, numbers, 0
    basis = _optional_basis(values[date_count + number_count])
    if isinstance(basis, ErrorValue):
        return basis
    return dates, numbers, basis


def _discount_maturity_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """TBILL*, DISC, INTRATE, RECEIVED, PRICEDISC, YIELDDISC, PRICEMAT and YIELDMAT."""
    low, high = _DISCOUNT_MATURITY_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error

    if name in {"TBILLPRICE", "TBILLYIELD", "TBILLEQ"}:
        parsed = _discount_maturity_values(
            children, cells, sheet_name, budget,
            date_count=2, number_count=1, optional_basis=False,
        )
        if isinstance(parsed, ErrorValue):
            return parsed
        (settlement, maturity), (rate,), _basis = parsed
        if settlement >= maturity:
            return ErrorValue("#NUM!", f"{name} requires maturity after settlement")
        limit = _add_years_serial(settlement, 1)
        if isinstance(limit, ErrorValue):
            return limit
        if maturity > limit:
            return ErrorValue("#NUM!", f"{name} requires maturity within one year of settlement")
        if rate <= 0.0:
            return ErrorValue("#NUM!", f"{name} requires a positive rate or price")
        dsm = float(maturity - settlement)
        try:
            if name == "TBILLPRICE":
                result = 100.0 * (1.0 - rate * dsm / 360.0)
                if result <= 0.0:
                    return ErrorValue("#NUM!", "TBILLPRICE result must be positive")
            elif name == "TBILLYIELD":
                result = (100.0 - rate) / rate * 360.0 / dsm
            else:
                # Microsoft documents the DSM<=182 form; longer bills use Excel's
                # bond-equivalent branch (Workbook Forge profile until observed).
                if dsm > 182.0:
                    price = (100.0 - rate * 100.0 * dsm / 360.0) / 100.0
                    days = 366.0 if dsm == 366.0 else 365.0
                    term = (dsm / days) ** 2 - (2.0 * dsm / days - 1.0) * (1.0 - 1.0 / price)
                    if term < 0.0:
                        return ErrorValue("#NUM!", "TBILLEQ discriminant is negative")
                    denom = 2.0 * dsm / days - 1.0
                    if denom == 0.0:
                        return ErrorValue("#NUM!", "TBILLEQ denominator is zero")
                    result = 2.0 * (math.sqrt(term) - dsm / days) / denom
                else:
                    denom = 360.0 - rate * dsm
                    if denom == 0.0:
                        return ErrorValue("#NUM!", "TBILLEQ denominator is zero")
                    result = 365.0 * rate / denom
        except (OverflowError, ValueError, ZeroDivisionError):
            return ErrorValue("#NUM!", f"{name} result is outside the supported numeric range")
        return _finite_number(result)

    if name in {"PRICEMAT", "YIELDMAT"}:
        parsed = _discount_maturity_values(
            children, cells, sheet_name, budget,
            date_count=3, number_count=2, optional_basis=True,
        )
        if isinstance(parsed, ErrorValue):
            return parsed
        (settlement, maturity, issue), (rate, second), basis = parsed
        if settlement >= maturity:
            return ErrorValue("#NUM!", f"{name} requires maturity after settlement")
        if name == "PRICEMAT":
            if rate < 0.0 or second < 0.0:
                return ErrorValue("#NUM!", "PRICEMAT requires nonnegative rate and yield")
        else:
            if rate < 0.0 or second <= 0.0:
                return ErrorValue("#NUM!", "YIELDMAT requires nonnegative rate and positive price")
        factors = _maturity_day_count(settlement, maturity, issue, basis)
        if isinstance(factors, ErrorValue):
            return factors
        b, dim, a, dsm = factors
        if dsm == 0.0 or b == 0.0:
            return ErrorValue("#NUM!", f"{name} day count is zero")
        try:
            if name == "PRICEMAT":
                result = (100.0 + (dim / b * rate * 100.0)) / (1.0 + (dsm / b * second)) - (
                    a / b * rate * 100.0
                )
            else:
                term1 = dim / b * rate + 1.0 - second / 100.0 - a / b * rate
                term2 = second / 100.0 + a / b * rate
                if term2 == 0.0:
                    return ErrorValue("#NUM!", "YIELDMAT denominator is zero")
                result = term1 / term2 * (b / dsm)
        except (OverflowError, ValueError, ZeroDivisionError):
            return ErrorValue("#NUM!", f"{name} result is outside the supported numeric range")
        return _finite_number(result)

    parsed = _discount_maturity_values(
        children, cells, sheet_name, budget,
        date_count=2, number_count=2, optional_basis=True,
    )
    if isinstance(parsed, ErrorValue):
        return parsed
    (settlement, maturity), (first, second), basis = parsed
    if settlement >= maturity:
        return ErrorValue("#NUM!", f"{name} requires maturity after settlement")
    if name in {"DISC", "YIELDDISC"}:
        if first <= 0.0 or second <= 0.0:
            return ErrorValue("#NUM!", f"{name} requires positive price and redemption")
    elif name == "INTRATE":
        if first <= 0.0 or second <= 0.0:
            return ErrorValue("#NUM!", "INTRATE requires positive investment and redemption")
    elif name == "RECEIVED":
        if first <= 0.0 or second <= 0.0:
            return ErrorValue("#NUM!", "RECEIVED requires positive investment and discount")
    else:  # PRICEDISC
        if first <= 0.0 or second <= 0.0:
            return ErrorValue("#NUM!", "PRICEDISC requires positive discount and redemption")
    factors = _security_day_count(settlement, maturity, basis)
    if isinstance(factors, ErrorValue):
        return factors
    dim, b = factors
    if dim == 0.0 or b == 0.0:
        return ErrorValue("#NUM!", f"{name} day count is zero")
    try:
        if name == "DISC":
            result = (1.0 - first / second) * b / dim
        elif name == "INTRATE":
            result = (second - first) / first * b / dim
        elif name == "RECEIVED":
            discount_factor = second * dim / b
            if discount_factor >= 1.0:
                return ErrorValue("#NUM!", "RECEIVED discount factor must be below 1")
            result = first / (1.0 - discount_factor)
        elif name == "PRICEDISC":
            result = second - first * second * dim / b
        else:  # YIELDDISC
            result = (second - first) / first * b / dim
    except (OverflowError, ValueError, ZeroDivisionError):
        return ErrorValue("#NUM!", f"{name} result is outside the supported numeric range")
    return _finite_number(result)


_COUPON_BOND_ARITY = {
    "PRICE": (6, 7),
    "YIELD": (6, 7),
    "DURATION": (5, 6),
    "MDURATION": (5, 6),
    "ACCRINTM": (4, 5),
    "ACCRINT": (6, 8),
}
_ODD_COUPON_ARITY = {
    "ODDFPRICE": (8, 9),
    "ODDFYIELD": (8, 9),
    "ODDLPRICE": (7, 8),
    "ODDLYIELD": (7, 8),
}
_MATRIX_FUNCTIONS = frozenset({"MMULT", "MINVERSE", "MDETERM", "MUNIT"})
_MATRIX_MAX_DIM = 64

_SUBTOTAL_FUNCTION_NUMS = frozenset(range(1, 12)) | frozenset(range(101, 112))
_AGGREGATE_EXCEL_FUNCTIONS = frozenset(range(1, 16))  # 1..15; 16..19 refused
_YIELD_NEWTON_MAX_ITERATIONS = 100
_YIELD_NEWTON_TOLERANCE = 1e-10


def _coupon_period_days(previous: int, next_coupon: int, frequency: int, basis: int) -> float:
    """E for PRICE/YIELD/DURATION: COUPDAYS rules on the settlement period."""
    if basis == 1:
        return float(next_coupon - previous)
    if basis == 3:
        return 365.0 / frequency
    return float(360 // frequency)


def _coupon_days_bs(previous: int, settlement: int, basis: int) -> float:
    """A for PRICE/YIELD: COUPDAYBS on the settlement period."""
    if basis in (0, 4):
        return float(_days360_serials(previous, settlement, european=(basis == 4)))
    return float(settlement - previous)


def _coupon_bond_factors(
    settlement: int, maturity: int, frequency: int, basis: int
) -> tuple[int, float, float, float] | ErrorValue:
    """N, A, E, DSC with DSC = E - A (PRICE equation profile)."""
    schedule = _coupon_schedule(settlement, maturity, frequency)
    n = int(schedule.coupons_remaining)
    if n < 1:
        return ErrorValue("#NUM!", "no coupons remain between settlement and maturity")
    e = _coupon_period_days(schedule.previous, schedule.next, frequency, basis)
    if e == 0.0:
        return ErrorValue("#NUM!", "coupon period length is zero")
    a = _coupon_days_bs(schedule.previous, settlement, basis)
    return n, a, e, e - a


def _coupon_price_value(
    n: int, a: float, e: float, dsc: float, rate: float, yld: float, redemption: float, frequency: int
) -> float | ErrorValue:
    """Microsoft PRICE equation for N>=1."""
    coupon = 100.0 * rate / frequency
    accrued = coupon * a / e
    try:
        if n == 1:
            denom = 1.0 + (dsc / e) * (yld / frequency)
            if denom == 0.0:
                return ErrorValue("#NUM!", "PRICE denominator is zero")
            return (redemption + coupon) / denom - accrued
        y = yld / frequency
        exponent = (n - 1) + dsc / e
        price = redemption / (1.0 + y) ** exponent
        for k in range(1, n + 1):
            price += coupon / (1.0 + y) ** ((k - 1) + dsc / e)
        return price - accrued
    except (OverflowError, ValueError, ZeroDivisionError):
        return ErrorValue("#NUM!", "PRICE result is outside the supported numeric range")


def _coupon_duration_value(
    n: int, dsc: float, e: float, coupon_rate: float, yld: float, frequency: int, *, modified: bool
) -> float | ErrorValue:
    """Macauley duration; MDURATION divides by (1 + yld/frequency)."""
    try:
        x1 = dsc / e
        y = 1.0 + yld / frequency
        coupon = 100.0 * coupon_rate / frequency
        weighted = 0.0
        present = 0.0
        for index in range(1, n + 1):
            t = (index - 1) + x1
            pv = coupon / (y ** t)
            weighted += pv * t
            present += pv
        t_n = (n - 1) + x1
        redemption_pv = 100.0 / (y ** t_n)
        weighted += redemption_pv * t_n
        present += redemption_pv
        if present == 0.0:
            return ErrorValue("#NUM!", "DURATION present value is zero")
        mac = (weighted / present) / frequency
        if modified:
            if y == 0.0:
                return ErrorValue("#NUM!", "MDURATION yield factor is zero")
            mac /= y
        return mac
    except (OverflowError, ValueError, ZeroDivisionError):
        return ErrorValue("#NUM!", "DURATION result is outside the supported numeric range")


def _newton_yield(
    price_at: Callable[[float], float | ErrorValue],
    price: float,
    redemption: float,
    *,
    label: str,
) -> float | ErrorValue:
    """Shared Newton search used by YIELD and ODDFYIELD."""
    yld = 0.1 if price < redemption else 0.05
    for _ in range(_YIELD_NEWTON_MAX_ITERATIONS):
        estimated = price_at(yld)
        if isinstance(estimated, ErrorValue):
            return estimated
        residual = estimated - price
        if abs(residual) < _YIELD_NEWTON_TOLERANCE:
            return yld
        bump = max(1e-6, abs(yld) * 1e-6)
        up = price_at(yld + bump)
        if isinstance(up, ErrorValue):
            return up
        derivative = (up - estimated) / bump
        if derivative == 0.0 or not math.isfinite(derivative):
            return ErrorValue("#NUM!", f"{label} search derivative is zero")
        yld -= residual / derivative
        if not math.isfinite(yld):
            return ErrorValue("#NUM!", f"{label} search left the finite range")
        if yld < -0.99:
            yld = -0.99
    return ErrorValue("#NUM!", f"{label} search did not converge")


def _yield_newton(
    n: int, a: float, e: float, dsc: float, rate: float, price: float, redemption: float, frequency: int
) -> float | ErrorValue:
    """Newton search for YIELD when more than one coupon remains."""
    return _newton_yield(
        lambda yld: _coupon_price_value(n, a, e, dsc, rate, yld, redemption, frequency),
        price,
        redemption,
        label="YIELD",
    )


def _coupon_bond_values(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
    *,
    date_count: int,
    number_count: int,
    optional_basis: bool,
    trailing_optional: int = 0,
) -> tuple[list[int], list[float], int, list[object]] | ErrorValue:
    """Dates, required numbers, basis and trailing optional values for coupon bonds."""
    required = date_count + number_count
    values: list[object] = []
    for index, child in enumerate(children):
        is_optional = (optional_basis and index == required) or (
            trailing_optional > 0 and index >= required + (1 if optional_basis else 0)
        )
        if is_optional and child.kind == "missing":
            values.append(None)
            continue
        if child.kind == "missing":
            return ErrorValue("#VALUE!", "argument is required")
        values.append(_dereference(_eval(child, cells, sheet_name, budget)))
    while optional_basis and len(values) < required + 1:
        values.append(None)
    while len(values) < required + (1 if optional_basis else 0) + trailing_optional:
        values.append(None)
    if any(isinstance(value, (_Range, ArrayValue)) for value in values if value is not None):
        return ErrorValue("#VALUE!", "argument must be a single value")
    for value in values:
        if isinstance(value, ErrorValue):
            return value
    dates: list[int] = []
    for value in values[:date_count]:
        serial = _day_count_serial(value, error_code="#VALUE!")
        if isinstance(serial, ErrorValue):
            return serial
        dates.append(serial)
    numbers: list[float] = []
    for value in values[date_count:date_count + number_count]:
        number = _binary64(value)
        if isinstance(number, ErrorValue):
            return number
        if not math.isfinite(number):
            return ErrorValue("#NUM!", "numeric argument must be finite")
        numbers.append(float(number))
    basis = 0
    if optional_basis:
        basis_value = values[date_count + number_count]
        if basis_value is not None:
            parsed = _optional_basis(basis_value)
            if isinstance(parsed, ErrorValue):
                return parsed
            basis = parsed
    trailing_start = date_count + number_count + (1 if optional_basis else 0)
    return dates, numbers, basis, values[trailing_start:]


def _coupon_bond_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """PRICE, YIELD, DURATION, MDURATION, ACCRINTM and ACCRINT."""
    low, high = _COUPON_BOND_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error

    if name == "ACCRINTM":
        parsed = _coupon_bond_values(
            children, cells, sheet_name, budget,
            date_count=2, number_count=2, optional_basis=True,
        )
        if isinstance(parsed, ErrorValue):
            return parsed
        (issue, settlement), (rate, par), basis, _trailing = parsed
        if issue >= settlement:
            return ErrorValue("#NUM!", "ACCRINTM requires settlement after issue")
        if rate <= 0.0 or par <= 0.0:
            return ErrorValue("#NUM!", "ACCRINTM requires positive rate and par")
        factors = _security_day_count(issue, settlement, basis)
        if isinstance(factors, ErrorValue):
            return factors
        days, days_in_year = factors
        if days_in_year == 0.0:
            return ErrorValue("#NUM!", "ACCRINTM day count denominator is zero")
        return _finite_number(par * rate * days / days_in_year)

    if name == "ACCRINT":
        parsed = _coupon_bond_values(
            children, cells, sheet_name, budget,
            date_count=3, number_count=3, optional_basis=True, trailing_optional=1,
        )
        if isinstance(parsed, ErrorValue):
            return parsed
        (issue, first_interest, settlement), (rate, par, frequency_value), basis, trailing = parsed
        frequency = math.trunc(frequency_value)
        if frequency not in (1, 2, 4):
            return ErrorValue("#NUM!", "ACCRINT frequency must be 1, 2, or 4")
        if issue >= settlement:
            return ErrorValue("#NUM!", "ACCRINT requires settlement after issue")
        if rate <= 0.0 or par <= 0.0:
            return ErrorValue("#NUM!", "ACCRINT requires positive rate and par")
        # Deliberate limit: settlement after first_interest needs odd-period
        # aggregation that is not yet implemented; Microsoft's printed examples
        # all settle on or before first_interest.
        if settlement > first_interest:
            return ErrorValue(
                "#NUM!",
                "ACCRINT settlement after first_interest is unsupported",
            )
        calc_method = True
        if trailing and trailing[0] is not None:
            flag = _truth(trailing[0])
            if isinstance(flag, ErrorValue):
                return flag
            calc_method = bool(flag)
        _ = calc_method  # accepted; unused while settlement<=first_interest
        schedule = _coupon_schedule(settlement, first_interest, frequency)
        previous = schedule.previous
        next_coupon = schedule.next
        period_days = _coupon_period_days(previous, next_coupon, frequency, basis)
        if period_days == 0.0:
            return ErrorValue("#NUM!", "ACCRINT coupon period length is zero")
        if issue > previous:
            accrued = _coupon_days_bs(issue, settlement, basis)
            return _finite_number(par * rate / frequency * accrued / period_days)
        # Issue on or before the previous coupon: count full periods back to
        # issue. Anchor every step on first_interest's day-of-month / EOM flag
        # (same rule as the maturity-anchored coupon schedule). Walking from
        # each cursor's own EOM-ness treated Nov-30 as month-end and stepped to
        # May-31 instead of the first_interest day (May-30).
        accrued_fraction = _coupon_days_bs(previous, settlement, basis) / period_days
        cursor_end = previous
        period_months = 12 // frequency
        fi_year, fi_month, fi_day = _excel_serial_ymd(first_interest)
        anchor_is_eom = fi_day == _days_in_month(fi_year, fi_month)
        for _ in range(512):
            end_year, end_month, _end_day = _excel_serial_ymd(cursor_end)
            end_index = end_year * 12 + end_month - 1
            start_index = end_index - period_months
            start_year, start_month_zero = divmod(start_index, 12)
            start_month = start_month_zero + 1
            last = _days_in_month(start_year, start_month)
            start_day = last if anchor_is_eom else min(fi_day, last)
            try:
                cursor_start = _excel_ymd_to_serial(start_year, start_month, start_day)
            except (OverflowError, ValueError):
                return ErrorValue("#NUM!", "ACCRINT coupon date is outside the supported range")
            if isinstance(cursor_start, ErrorValue):
                return cursor_start
            if issue > cursor_start:
                part_len = _coupon_period_days(cursor_start, cursor_end, frequency, basis)
                if part_len == 0.0:
                    return ErrorValue("#NUM!", "ACCRINT coupon period length is zero")
                accrued_fraction += _coupon_days_bs(issue, cursor_end, basis) / part_len
                break
            accrued_fraction += 1.0
            if issue == cursor_start:
                break
            cursor_end = cursor_start
        else:
            return ErrorValue("#NUM!", "ACCRINT period walk exceeded the supported bound")
        return _finite_number(par * rate / frequency * accrued_fraction)

    if name in {"DURATION", "MDURATION"}:
        parsed = _coupon_bond_values(
            children, cells, sheet_name, budget,
            date_count=2, number_count=3, optional_basis=True,
        )
        if isinstance(parsed, ErrorValue):
            return parsed
        (settlement, maturity), (coupon_rate, yld, frequency_value), basis, _trailing = parsed
        frequency = math.trunc(frequency_value)
        if frequency not in (1, 2, 4):
            return ErrorValue("#NUM!", f"{name} frequency must be 1, 2, or 4")
        if settlement >= maturity:
            return ErrorValue("#NUM!", f"{name} requires maturity after settlement")
        if coupon_rate < 0.0 or yld < 0.0:
            return ErrorValue("#NUM!", f"{name} requires nonnegative coupon and yield")
        factors = _coupon_bond_factors(settlement, maturity, frequency, basis)
        if isinstance(factors, ErrorValue):
            return factors
        n, _a, e, dsc = factors
        result = _coupon_duration_value(
            n, dsc, e, coupon_rate, yld, frequency, modified=(name == "MDURATION")
        )
        if isinstance(result, ErrorValue):
            return result
        return _finite_number(result)

    # PRICE / YIELD
    parsed = _coupon_bond_values(
        children, cells, sheet_name, budget,
        date_count=2, number_count=4, optional_basis=True,
    )
    if isinstance(parsed, ErrorValue):
        return parsed
    (settlement, maturity), numbers, basis, _trailing = parsed
    rate, second, redemption, frequency_value = numbers
    frequency = math.trunc(frequency_value)
    if frequency not in (1, 2, 4):
        return ErrorValue("#NUM!", f"{name} frequency must be 1, 2, or 4")
    if settlement >= maturity:
        return ErrorValue("#NUM!", f"{name} requires maturity after settlement")
    if rate < 0.0:
        return ErrorValue("#NUM!", f"{name} requires a nonnegative rate")
    if redemption <= 0.0:
        return ErrorValue("#NUM!", f"{name} requires a positive redemption")
    if name == "PRICE":
        if second < 0.0:
            return ErrorValue("#NUM!", "PRICE requires a nonnegative yield")
    elif second <= 0.0:
        return ErrorValue("#NUM!", "YIELD requires a positive price")
    factors = _coupon_bond_factors(settlement, maturity, frequency, basis)
    if isinstance(factors, ErrorValue):
        return factors
    n, a, e, dsc = factors
    if name == "PRICE":
        result = _coupon_price_value(n, a, e, dsc, rate, second, redemption, frequency)
        if isinstance(result, ErrorValue):
            return result
        return _finite_number(result)
    if n == 1:
        try:
            left = redemption / 100.0 + rate / frequency
            right = second / 100.0 + (a / e) * (rate / frequency)
            if right == 0.0 or dsc == 0.0:
                return ErrorValue("#NUM!", "YIELD denominator is zero")
            result = (left / right - 1.0) * frequency * e / dsc
        except (OverflowError, ValueError, ZeroDivisionError):
            return ErrorValue("#NUM!", "YIELD result is outside the supported numeric range")
        return _finite_number(result)
    result = _yield_newton(n, a, e, dsc, rate, second, redemption, frequency)
    if isinstance(result, ErrorValue):
        return result
    return _finite_number(result)


def _coupon_date_by_periods(anchor: int, periods: int, frequency: int) -> int | ErrorValue:
    """Shift an Excel serial by ``periods`` coupon periods (negative = earlier)."""
    year, month, day = _excel_serial_ymd(anchor)
    period_months = 12 // frequency
    month_index = year * 12 + month - 1 + periods * period_months
    out_year, month_zero = divmod(month_index, 12)
    out_month = month_zero + 1
    last = _days_in_month(out_year, out_month)
    anchor_eom = day == _days_in_month(year, month)
    out_day = last if anchor_eom else min(day, last)
    try:
        return _excel_ymd_to_serial(out_year, out_month, out_day)
    except (OverflowError, ValueError):
        return ErrorValue("#NUM!", "coupon date is outside the supported range")


def _oddf_short_price(
    settlement: int,
    maturity: int,
    issue: int,
    first_coupon: int,
    rate: float,
    yld: float,
    redemption: float,
    frequency: int,
    basis: int,
) -> float | ErrorValue:
    """Microsoft ODDFPRICE odd-short-first-coupon equation."""
    schedule = _coupon_schedule(settlement, maturity, frequency)
    n = int(schedule.coupons_remaining)
    if n < 1:
        return ErrorValue("#NUM!", "ODDFPRICE has no remaining coupons")
    e = _coupon_period_days(schedule.previous, schedule.next, frequency, basis)
    if e == 0.0:
        return ErrorValue("#NUM!", "ODDFPRICE coupon period length is zero")
    dfc = _coupon_days_bs(issue, first_coupon, basis)
    accrued = _coupon_days_bs(issue, settlement, basis)
    dsc = _coupon_days_bs(settlement, first_coupon, basis)
    coupon = 100.0 * rate / frequency
    try:
        y = yld / frequency
        price = redemption / (1.0 + y) ** ((n - 1) + dsc / e)
        price += (coupon * dfc / e) / (1.0 + y) ** (dsc / e)
        for k in range(2, n + 1):
            price += coupon / (1.0 + y) ** ((k - 1) + dsc / e)
        return price - coupon * accrued / e
    except (OverflowError, ValueError, ZeroDivisionError):
        return ErrorValue("#NUM!", "ODDFPRICE result is outside the supported numeric range")


def _oddf_long_price(
    settlement: int,
    maturity: int,
    issue: int,
    first_coupon: int,
    rate: float,
    yld: float,
    redemption: float,
    frequency: int,
    basis: int,
) -> float | ErrorValue:
    """Microsoft ODDFPRICE odd-long-first-coupon equation with quasi-coupons."""
    if first_coupon >= maturity:
        return ErrorValue("#NUM!", "ODDFPRICE requires first_coupon before maturity")
    # N = coupons from the coupon after first_coupon through maturity.
    late = _coupon_schedule(first_coupon, maturity, frequency)
    n = int(late.coupons_remaining)

    dates: list[int] = [first_coupon]
    for _ in range(512):
        earlier = _coupon_date_by_periods(first_coupon, -len(dates), frequency)
        if isinstance(earlier, ErrorValue):
            return earlier
        dates.append(earlier)
        if earlier <= issue:
            break
    else:
        return ErrorValue("#NUM!", "ODDFPRICE quasi-coupon walk exceeded the supported bound")
    dates.reverse()
    if len(dates) < 2:
        return ErrorValue("#NUM!", "ODDFPRICE long first period has no quasi-coupons")

    e = _coupon_period_days(dates[-2], dates[-1], frequency, basis)
    if e == 0.0:
        return ErrorValue("#NUM!", "ODDFPRICE coupon period length is zero")

    settle_index = None
    for index in range(1, len(dates)):
        if settlement < dates[index]:
            settle_index = index
            break
        if settlement == dates[index] and index + 1 < len(dates):
            settle_index = index + 1
            break
    if settle_index is None:
        return ErrorValue("#NUM!", "ODDFPRICE settlement is outside the odd first period")

    next_coupon = dates[settle_index]
    dsc = _coupon_days_bs(settlement, next_coupon, basis)
    nq = len(dates) - 1 - settle_index

    dc_over_nl = 0.0
    a_over_nl = 0.0
    for index in range(1, len(dates)):
        start = dates[index - 1]
        end = dates[index]
        nl = _coupon_period_days(start, end, frequency, basis)
        if nl == 0.0:
            return ErrorValue("#NUM!", "ODDFPRICE quasi-coupon length is zero")
        if index == 1 and issue > start:
            dc = _coupon_days_bs(issue, end, basis)
        else:
            dc = _coupon_days_bs(start, end, basis)
        dc_over_nl += dc / nl
        if settlement <= start:
            accrued = 0.0
        elif settlement >= end:
            accrued = _coupon_days_bs(start, end, basis)
        else:
            accrued = _coupon_days_bs(start, settlement, basis)
        a_over_nl += accrued / nl

    coupon = 100.0 * rate / frequency
    try:
        y = yld / frequency
        price = redemption / (1.0 + y) ** (n + nq + dsc / e)
        price += (coupon * dc_over_nl) / (1.0 + y) ** (nq + dsc / e)
        for k in range(1, n + 1):
            price += coupon / (1.0 + y) ** (k + nq + dsc / e)
        return price - coupon * a_over_nl
    except (OverflowError, ValueError, ZeroDivisionError):
        return ErrorValue("#NUM!", "ODDFPRICE result is outside the supported numeric range")


def _oddf_price_value(
    settlement: int,
    maturity: int,
    issue: int,
    first_coupon: int,
    rate: float,
    yld: float,
    redemption: float,
    frequency: int,
    basis: int,
) -> float | ErrorValue:
    """Dispatch short vs long odd-first ODDFPRICE."""
    previous = _coupon_date_by_periods(first_coupon, -1, frequency)
    if isinstance(previous, ErrorValue):
        return previous
    if issue >= previous:
        return _oddf_short_price(
            settlement, maturity, issue, first_coupon, rate, yld, redemption, frequency, basis
        )
    return _oddf_long_price(
        settlement, maturity, issue, first_coupon, rate, yld, redemption, frequency, basis
    )


def _oddl_period_fractions(
    last_interest: int, settlement: int, maturity: int, frequency: int, basis: int
) -> tuple[float, float, float] | ErrorValue:
    """Return (DSU/E, DSR/E, A/E) aggregates for ODDLPRICE/ODDLYIELD.

    Microsoft's published ODDL examples use these day-count ratios with a
    single normal period length E. Quasi-coupon sums collapse to the same
    ratios when every NL_i equals E (30/360 and Actual/360/365).
    """
    next_coupon = _coupon_date_by_periods(last_interest, 1, frequency)
    if isinstance(next_coupon, ErrorValue):
        return next_coupon
    e = _coupon_period_days(last_interest, next_coupon, frequency, basis)
    if e == 0.0:
        return ErrorValue("#NUM!", "ODDL coupon period length is zero")
    dsu = _coupon_days_bs(last_interest, maturity, basis)
    dsr = _coupon_days_bs(settlement, maturity, basis)
    accrued = _coupon_days_bs(last_interest, settlement, basis)
    return dsu / e, dsr / e, accrued / e


def _oddl_price_value(
    last_interest: int,
    settlement: int,
    maturity: int,
    rate: float,
    yld: float,
    redemption: float,
    frequency: int,
    basis: int,
) -> float | ErrorValue:
    """ODDLPRICE from the published day-count ratio form."""
    fractions = _oddl_period_fractions(last_interest, settlement, maturity, frequency, basis)
    if isinstance(fractions, ErrorValue):
        return fractions
    dsu_e, dsr_e, a_e = fractions
    coupon = 100.0 * rate / frequency
    try:
        denom = 1.0 + (yld / frequency) * dsr_e
        if denom == 0.0:
            return ErrorValue("#NUM!", "ODDLPRICE denominator is zero")
        return (redemption + coupon * dsu_e) / denom - coupon * a_e
    except (OverflowError, ValueError, ZeroDivisionError):
        return ErrorValue("#NUM!", "ODDLPRICE result is outside the supported numeric range")


def _oddl_yield_value(
    last_interest: int,
    settlement: int,
    maturity: int,
    rate: float,
    price: float,
    redemption: float,
    frequency: int,
    basis: int,
) -> float | ErrorValue:
    """Closed-form ODDLYIELD from the published Microsoft equation."""
    fractions = _oddl_period_fractions(last_interest, settlement, maturity, frequency, basis)
    if isinstance(fractions, ErrorValue):
        return fractions
    dsu_e, dsr_e, a_e = fractions
    if dsr_e == 0.0:
        return ErrorValue("#NUM!", "ODDLYIELD settlement-to-maturity fraction is zero")
    coupon = 100.0 * rate / frequency
    try:
        accrued_value = price + coupon * a_e
        if accrued_value == 0.0:
            return ErrorValue("#NUM!", "ODDLYIELD accrued value is zero")
        return (
            ((redemption + coupon * dsu_e) - accrued_value) / accrued_value
        ) * (frequency / dsr_e)
    except (OverflowError, ValueError, ZeroDivisionError):
        return ErrorValue("#NUM!", "ODDLYIELD result is outside the supported numeric range")


def _oddf_yield_newton(
    settlement: int,
    maturity: int,
    issue: int,
    first_coupon: int,
    rate: float,
    price: float,
    redemption: float,
    frequency: int,
    basis: int,
) -> float | ErrorValue:
    """Newton search for ODDFYIELD against ODDFPRICE (Microsoft: 100 tries)."""
    return _newton_yield(
        lambda yld: _oddf_price_value(
            settlement, maturity, issue, first_coupon, rate, yld, redemption, frequency, basis
        ),
        price,
        redemption,
        label="ODDFYIELD",
    )


def _odd_coupon_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """ODDFPRICE, ODDFYIELD, ODDLPRICE and ODDLYIELD."""
    low, high = _ODD_COUPON_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error

    if name in {"ODDFPRICE", "ODDFYIELD"}:
        parsed = _coupon_bond_values(
            children, cells, sheet_name, budget,
            date_count=4, number_count=4, optional_basis=True,
        )
        if isinstance(parsed, ErrorValue):
            return parsed
        (settlement, maturity, issue, first_coupon), numbers, basis, _trailing = parsed
        rate, second, redemption, frequency_value = numbers
        frequency = math.trunc(frequency_value)
        if frequency not in (1, 2, 4):
            return ErrorValue("#NUM!", f"{name} frequency must be 1, 2, or 4")
        if not (maturity > first_coupon > settlement > issue):
            return ErrorValue(
                "#NUM!",
                f"{name} requires maturity > first_coupon > settlement > issue",
            )
        if rate < 0.0:
            return ErrorValue("#NUM!", f"{name} requires a nonnegative rate")
        if redemption <= 0.0:
            return ErrorValue("#NUM!", f"{name} requires a positive redemption")
        if name == "ODDFPRICE":
            if second < 0.0:
                return ErrorValue("#NUM!", "ODDFPRICE requires a nonnegative yield")
            result = _oddf_price_value(
                settlement, maturity, issue, first_coupon, rate, second, redemption, frequency, basis
            )
        else:
            if second <= 0.0:
                return ErrorValue("#NUM!", "ODDFYIELD requires a positive price")
            result = _oddf_yield_newton(
                settlement, maturity, issue, first_coupon, rate, second, redemption, frequency, basis
            )
        if isinstance(result, ErrorValue):
            return result
        return _finite_number(result)

    parsed = _coupon_bond_values(
        children, cells, sheet_name, budget,
        date_count=3, number_count=4, optional_basis=True,
    )
    if isinstance(parsed, ErrorValue):
        return parsed
    (settlement, maturity, last_interest), numbers, basis, _trailing = parsed
    rate, second, redemption, frequency_value = numbers
    frequency = math.trunc(frequency_value)
    if frequency not in (1, 2, 4):
        return ErrorValue("#NUM!", f"{name} frequency must be 1, 2, or 4")
    if not (maturity > settlement > last_interest):
        return ErrorValue("#NUM!", f"{name} requires maturity > settlement > last_interest")
    if rate < 0.0:
        return ErrorValue("#NUM!", f"{name} requires a nonnegative rate")
    if redemption <= 0.0:
        return ErrorValue("#NUM!", f"{name} requires a positive redemption")
    if name == "ODDLPRICE":
        if second < 0.0:
            return ErrorValue("#NUM!", "ODDLPRICE requires a nonnegative yield")
        result = _oddl_price_value(
            last_interest, settlement, maturity, rate, second, redemption, frequency, basis
        )
    else:
        if second <= 0.0:
            return ErrorValue("#NUM!", "ODDLYIELD requires a positive price")
        result = _oddl_yield_value(
            last_interest, settlement, maturity, rate, second, redemption, frequency, basis
        )
    if isinstance(result, ErrorValue):
        return result
    return _finite_number(result)


def _numeric_matrix(
    value: object, *, name: str
) -> list[list[float]] | ErrorValue:
    """Rectangular numeric matrix from a range, array, or scalar; blanks/text → #VALUE!."""
    matrix = _filter_matrix(value)
    height = len(matrix)
    width = len(matrix[0]) if height else 0
    if height == 0 or width == 0:
        return ErrorValue("#VALUE!", f"{name} array is empty")
    if height > _MATRIX_MAX_DIM or width > _MATRIX_MAX_DIM:
        return ErrorValue("#NUM!", f"{name} exceeds the {_MATRIX_MAX_DIM}-dimension limit")
    rows: list[list[float]] = []
    for row in matrix:
        if len(row) != width:
            return ErrorValue("#VALUE!", f"{name} array is not rectangular")
        out: list[float] = []
        for cell in row:
            if isinstance(cell, ErrorValue):
                return cell
            if cell is None or cell is False or cell is True or isinstance(cell, str):
                # Blank / logical / text cells are #VALUE! per Microsoft MMULT/MINVERSE/MDETERM.
                if cell is None or cell == "":
                    return ErrorValue("#VALUE!", f"{name} array contains a blank")
                return ErrorValue("#VALUE!", f"{name} array must contain only numbers")
            number = _binary64(cell)
            if isinstance(number, ErrorValue):
                return ErrorValue("#VALUE!", f"{name} array must contain only numbers")
            if not math.isfinite(number):
                return ErrorValue("#NUM!", f"{name} array values must be finite")
            out.append(float(number))
        rows.append(out)
    return rows


def _matrix_determinant(matrix: list[list[float]]) -> float | ErrorValue:
    """Determinant via Gaussian elimination with partial pivoting."""
    n = len(matrix)
    work = [row[:] for row in matrix]
    det = 1.0
    for column in range(n):
        pivot = column
        best = abs(work[column][column])
        for row in range(column + 1, n):
            candidate = abs(work[row][column])
            if candidate > best:
                best = candidate
                pivot = row
        if best == 0.0:
            return 0.0
        if pivot != column:
            work[column], work[pivot] = work[pivot], work[column]
            det = -det
        pivot_value = work[column][column]
        det *= pivot_value
        inv = 1.0 / pivot_value
        for row in range(column + 1, n):
            factor = work[row][column] * inv
            if factor == 0.0:
                continue
            for col in range(column, n):
                work[row][col] -= factor * work[column][col]
    if not math.isfinite(det):
        return ErrorValue("#NUM!", "MDETERM result is outside the supported numeric range")
    return det


def _matrix_inverse(matrix: list[list[float]]) -> list[list[float]] | ErrorValue:
    """Inverse via Gauss–Jordan with partial pivoting; singular → #NUM!."""
    return _matrix_inverse_with_pivot_floor(matrix, pivot_floor=0.0, singular_label="MINVERSE")


def _matrix_inverse_with_pivot_floor(
    matrix: list[list[float]],
    *,
    pivot_floor: float,
    singular_label: str,
) -> list[list[float]] | ErrorValue:
    """Gauss–Jordan inverse; pivots at or below pivot_floor count as singular."""
    n = len(matrix)
    work = [row[:] + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(matrix)]
    for column in range(n):
        pivot = column
        best = abs(work[column][column])
        for row in range(column + 1, n):
            candidate = abs(work[row][column])
            if candidate > best:
                best = candidate
                pivot = row
        if best <= pivot_floor:
            return ErrorValue("#NUM!", f"{singular_label} matrix is singular")
        if pivot != column:
            work[column], work[pivot] = work[pivot], work[column]
        pivot_value = work[column][column]
        scale = 1.0 / pivot_value
        for col in range(2 * n):
            work[column][col] *= scale
        for row in range(n):
            if row == column:
                continue
            factor = work[row][column]
            if factor == 0.0:
                continue
            for col in range(2 * n):
                work[row][col] -= factor * work[column][col]
    inverse = [row[n:] for row in work]
    for row in inverse:
        for value in row:
            if not math.isfinite(value):
                return ErrorValue(
                    "#NUM!",
                    f"{singular_label} result is outside the supported numeric range",
                )
    return inverse


def _linest_pivot_floor(matrix: list[list[float]]) -> float | ErrorValue:
    """Scale-aware pivot floor for LINEST normal equations; singular → #NUM!."""
    scale = max((abs(value) for row in matrix for value in row), default=0.0)
    if scale == 0.0:
        return ErrorValue("#NUM!", "LINEST known_x's are singular")
    # Reject pivots that are noise relative to ||X'X|| after centering/rounding.
    return scale * max(len(matrix), 1) * 1e-12


def _linest_matrix_inverse(matrix: list[list[float]]) -> list[list[float]] | ErrorValue:
    """LINEST (X'X)^-1 with a scale-aware rank floor so centered collinear designs → #NUM!.

    Callers should column-normalize predictors first so mixed units do not make a
    global pivot floor reject a full-rank design.
    """
    pivot_floor = _linest_pivot_floor(matrix)
    if isinstance(pivot_floor, ErrorValue):
        return pivot_floor
    inverse = _matrix_inverse_with_pivot_floor(
        matrix, pivot_floor=pivot_floor, singular_label="LINEST"
    )
    if isinstance(inverse, ErrorValue):
        return ErrorValue("#NUM!", "LINEST known_x's are singular")
    return inverse


def _linest_solve(
    matrix: list[list[float]], rhs: list[float]
) -> list[float] | ErrorValue:
    """Solve ``matrix · x = rhs`` with the same LINEST pivot floor as the inverse.

    Direct elimination keeps exact zeros that ``inverse · rhs`` can turn into
    ~1e-16 noise (later amplified by a huge response scale).
    """
    pivot_floor = _linest_pivot_floor(matrix)
    if isinstance(pivot_floor, ErrorValue):
        return pivot_floor
    n = len(matrix)
    if n == 0 or len(rhs) != n or any(len(row) != n for row in matrix):
        return ErrorValue("#NUM!", "LINEST known_x's are singular")
    work = [row[:] + [rhs[index]] for index, row in enumerate(matrix)]
    for column in range(n):
        pivot = column
        best = abs(work[column][column])
        for row in range(column + 1, n):
            candidate = abs(work[row][column])
            if candidate > best:
                best = candidate
                pivot = row
        if best <= pivot_floor:
            return ErrorValue("#NUM!", "LINEST known_x's are singular")
        if pivot != column:
            work[column], work[pivot] = work[pivot], work[column]
        pivot_value = work[column][column]
        scale = 1.0 / pivot_value
        for col in range(column, n + 1):
            work[column][col] *= scale
        for row in range(n):
            if row == column:
                continue
            factor = work[row][column]
            if factor == 0.0:
                continue
            for col in range(column, n + 1):
                work[row][col] -= factor * work[column][col]
    solution = [work[index][n] for index in range(n)]
    if any(not math.isfinite(value) for value in solution):
        return ErrorValue("#NUM!", "LINEST coefficients are outside the supported numeric range")
    return solution


def _linest_column_scales(rows: list[list[float]], k: int) -> list[float] | ErrorValue:
    """Per-predictor max-abs scales; a zero column is rank-deficient → #NUM!."""
    scales: list[float] = []
    for column in range(k):
        scale = max((abs(row[column]) for row in rows), default=0.0)
        if scale == 0.0:
            return ErrorValue("#NUM!", "LINEST known_x's are singular")
        scales.append(scale)
    return scales


def _linest_scale_rows(
    rows: list[list[float]], scales: list[float]
) -> list[list[float]]:
    """Divide each predictor column by its scale."""
    return [[value / scales[index] for index, value in enumerate(row)] for row in rows]


def _linest_compensated_sum(values: list[float]) -> float:
    """Neumaier compensated sum (Rust ``linest_compensated_sum`` twin).

    Keeps canceling huge opposite terms from erasing smaller contributions
    without ``math.fsum``'s intermediate-overflow refusal near the float limit.
    """
    total = 0.0
    correction = 0.0
    for value in values:
        temporary = total + value
        if abs(total) >= abs(value):
            correction += (total - temporary) + value
        else:
            correction += (value - temporary) + total
        total = temporary
    return total + correction


def _linest_mean_of(values: list[float]) -> float:
    """Average without summing values that can overflow when the mean fits.

    Dividing each term by n before adding keeps e.g. two -1e308 shifts (mean
    -5e307) representable; summing first overflows float64.
    """
    if not values:
        return 0.0
    count = len(values)
    return _linest_compensated_sum([value / count for value in values])


# Veltkamp split factor for binary64 Dekker two-product (2^27 + 1).
_LINEST_VELTKAMP_SPLIT = 134217729.0


def _linest_two_product(left: float, right: float) -> tuple[float, float]:
    """Error-free transformation: ``left*right = hi + lo`` in float arithmetic."""
    hi = left * right
    left_scaled = _LINEST_VELTKAMP_SPLIT * left
    left_hi = left_scaled - (left_scaled - left)
    left_lo = left - left_hi
    right_scaled = _LINEST_VELTKAMP_SPLIT * right
    right_hi = right_scaled - (right_scaled - right)
    right_lo = right - right_hi
    lo = (
        (left_hi * right_hi - hi)
        + left_hi * right_lo
        + left_lo * right_hi
    ) + left_lo * right_lo
    return hi, lo


def _linest_ldexp(mantissa: float, exponent: int) -> float:
    """``mantissa * 2**exponent``, returning signed infinity on overflow."""
    try:
        return math.ldexp(mantissa, exponent)
    except OverflowError:
        return math.copysign(math.inf, mantissa)


def _linest_mul_by_square(value: float, scale: float) -> float:
    """Return ``value * scale * scale`` without requiring ``scale*scale`` to fit.

    Materializing ``scale**2`` first overflows for scales near ``1e154`` even when
    ``value * scale**2`` is a representable finite sum of squares.
    """
    if value == 0.0 or scale == 0.0:
        return 0.0
    mid = value * scale
    if math.isfinite(mid):
        product = mid * scale
        if math.isfinite(product):
            return product
    mantissa_value, exp_value = math.frexp(value)
    mantissa_scale, exp_scale = math.frexp(scale)
    return _linest_ldexp(
        mantissa_value * mantissa_scale * mantissa_scale,
        exp_value + 2 * exp_scale,
    )


def _linest_sum_of_products(factors: list[tuple[float, float]]) -> float:
    """``sum(a_i * b_i)`` via frexp alignment + Dekker product errors.

    Individual ``a*b`` can overflow float64 even when the sum is representable
    (e.g. ``3*8e307`` and ``-3*8e307``). Align frexp mantissas to a shared
    exponent, keep each mantissa product's rounding error (Dekker), compensate
    with ``math.fsum``, then scale once — plain terms use ``b=1``.
    """
    return _linest_sum_of_products_divided(factors, 1.0)


def _linest_sum_of_products_divided(
    factors: list[tuple[float, float]], divisor: float
) -> float:
    """``sum(a_i * b_i / divisor)`` via frexp alignment + Dekker product errors.

    Folding ``divisor`` into the shared exponent keeps results representable when
    ``sum(a*b)`` overflows but ``sum(a*b)/divisor`` fits (and when a global
    ``y/y_scale`` would underflow small responses before the sum).
    """
    return _linest_sum_of_products_scaled(factors, divisor, 1.0)


def _linest_two_sum(left: float, right: float) -> tuple[float, float]:
    """Knuth two-sum: exact ``left+right`` as ``(sum, residual)`` in binary64."""
    total = left + right
    residual_right = total - left
    residual = (left - (total - residual_right)) + (right - residual_right)
    return total, residual


def _linest_grow_expansion_exp(
    expansion: list[tuple[float, int]], mantissa: float, exponent: int
) -> list[tuple[float, int]]:
    """Add one frexp term into a non-overlapping ``(mantissa, exp)`` expansion."""
    if mantissa == 0.0:
        return expansion
    q_m, q_e = mantissa, exponent
    out: list[tuple[float, int]] = []
    for a_m, a_e in expansion:
        if q_m == 0.0:
            out.append((a_m, a_e))
            continue
        if a_e < q_e:
            a_m, a_e, q_m, q_e = q_m, q_e, a_m, a_e
        gap = a_e - q_e
        # A normalized mantissa shifted by 1022 can already lose low bits.
        if gap >= 1022:
            # ``q`` cannot affect ``a`` at binary64 precision yet; keep both.
            out.append((a_m, a_e))
            continue
        aligned = q_m if gap == 0 else _linest_ldexp(q_m, -gap)
        if aligned == 0.0 and q_m != 0.0:
            out.append((a_m, a_e))
            continue
        total, residual = _linest_two_sum(a_m, aligned)
        if total != 0.0:
            total_m, total_adj = math.frexp(total)
            out.append((total_m, a_e + total_adj))
        if residual != 0.0:
            residual_m, residual_adj = math.frexp(residual)
            q_m, q_e = residual_m, a_e + residual_adj
        else:
            q_m = 0.0
    if q_m != 0.0:
        out.append((q_m, q_e))
    return out


def _linest_sum_finite_terms(values: list[float]) -> float:
    """Compensated sum of finite floats; fall back when fsum overflows intermediates.

    Prefer ``math.fsum`` so same-exponent rounding residuals survive (exact
    cross-product 3 from ``2^54-(2^53-1)-(2^53-2)``). When canceling near-overflow
    terms make fsum refuse an intermediate, scale by a power of two, ``fsum`` in
    unit range, then ``ldexp`` back — two-sum expansions are unsafe here because
    ``a+b`` itself can overflow to ±inf and poison the residual with NaN.
    """
    try:
        return math.fsum(values)
    except OverflowError:
        max_abs = max((abs(value) for value in values), default=0.0)
        if max_abs == 0.0:
            return 0.0
        _, exp = math.frexp(max_abs)
        scaled = [_linest_ldexp(value, -exp) for value in values]
        try:
            folded = math.fsum(scaled)
        except OverflowError:
            folded = _linest_compensated_sum(scaled)
        return _linest_ldexp(folded, exp)


def _linest_round_expansion_exp(
    expansion: list[tuple[float, int]],
) -> float:
    """Round a ``(mantissa, exp)`` expansion to one binary64 (or ±inf).

    A single component can overflow ``ldexp`` even when a negative residual
    makes the complete sum finite (near ``MAX_FLOAT`` intercepts). Shift
    exponents so the largest normalized component lands at ``exp ≤ 1023``
    (always finite), compensated-sum the shifted terms, then ``ldexp`` the
    shift back — only then does overflow mean the exact sum is out of range.
    """
    if not expansion:
        return 0.0
    max_exp = max(exponent for _, exponent in expansion)
    # Normalized mantissas are in [0.5, 1); exp ≤ 1023 ⇒ value ≤ 2^1023 finite.
    shift = max(0, max_exp - 1023)
    finite_terms: list[float] = []
    for mantissa, exponent in expansion:
        value = _linest_ldexp(mantissa, exponent - shift)
        if math.isfinite(value):
            if value != 0.0:
                finite_terms.append(value)
            continue
        if mantissa != 0.0:
            return math.copysign(math.inf, mantissa)
    if not finite_terms:
        return 0.0
    folded = _linest_sum_finite_terms(finite_terms)
    if shift == 0:
        return folded
    return _linest_ldexp(folded, shift)


def _linest_fold_exponent_terms(
    mantissas: list[float], exponents: list[int]
) -> float:
    """Sum frexp mantissa·2^exp terms without aligning all terms to exp_max first.

    Every term enters a two-sum ``(mantissa, exp)`` expansion so canceling
    overflow-scale products can resolve before any ``ldexp`` (early finite
    reconstruction would drop partners that still need to cancel). Same-exponent
    rounding residuals survive until they meet other magnitudes (exact cross
    product 3 from ``2^54-(2^53-1)-(2^53-2)``). Far-apart exponents stay as
    separate expansion components so small contributions are not underflowed
    before large ones cancel (e.g. ±1e200 before ±1e-200). The complete
    expansion is rounded as a whole before any range check so a leading
    overflow-scale component with a canceling residual does not spuriously
    reject a representable sum.
    """
    if not mantissas:
        return 0.0
    expansion: list[tuple[float, int]] = []
    for mantissa, exponent in zip(mantissas, exponents, strict=True):
        if mantissa == 0.0:
            continue
        normalized, exp_adj = math.frexp(mantissa)
        expansion = _linest_grow_expansion_exp(
            expansion, normalized, exponent + exp_adj
        )
    return _linest_round_expansion_exp(expansion)


def _linest_sum_of_products_scaled(
    factors: list[tuple[float, float]], scale_left: float, scale_right: float,
    multiplier: float = 1.0,
) -> float:
    """Scale a dot product by multiplier / (scale_left * scale_right) via frexp + Dekker.

    Folding both scales into the shared exponent avoids materializing
    ``scale_left*scale_right`` (can overflow) and avoids materializing
    ``a/scale`` (can underflow a tiny predictor before multiplying by ``b``).
    Exponent terms fold via a two-sum ``(mantissa, exp)`` expansion so
    canceling large products do not underflow smaller contributions and
    same-exponent residuals survive (see ``_linest_fold_exponent_terms``).
    """
    if scale_left == 0.0 or scale_right == 0.0:
        return math.nan
    mantissa_left_scale, exp_left_scale = math.frexp(scale_left)
    mantissa_right_scale, exp_right_scale = math.frexp(scale_right)
    mantissa_divisor = mantissa_left_scale * mantissa_right_scale
    exp_divisor = exp_left_scale + exp_right_scale
    mantissas: list[float] = []
    exponents: list[int] = []
    for left, right in factors:
        if left == 0.0 or right == 0.0:
            continue
        mantissa_left, exp_left = math.frexp(left)
        mantissa_right, exp_right = math.frexp(right)
        product_hi, product_lo = _linest_two_product(mantissa_left, mantissa_right)
        exp = exp_left + exp_right - exp_divisor
        mantissas.append(product_hi / mantissa_divisor)
        exponents.append(exp)
        if product_lo != 0.0:
            mantissas.append(product_lo / mantissa_divisor)
            exponents.append(exp)
    folded = _linest_fold_exponent_terms(mantissas, exponents)
    if multiplier == 1.0 or folded == 0.0:
        return folded
    mantissa_fold, exp_fold = math.frexp(folded)
    mantissa_mul, exp_mul = math.frexp(multiplier)
    return _linest_ldexp(mantissa_fold * mantissa_mul, exp_fold + exp_mul)


def _linest_anchor_shift(values: list[float]) -> tuple[float, list[float]]:
    """Subtract an observation anchor when every difference stays exact.

    Opposite-sign magnitudes near the float limit (e.g. ``1e308 - (-1e308)``)
    overflow; fall back to a zero anchor and the original values so later
    column scaling can still center a full-rank design. Also fall back when
    ``anchor + (value - anchor) != value`` — that rounding drops a smaller
    observation (e.g. ``1e-200 - 1e200``) and would permanently lose its
    contribution to the fit.
    """
    if not values:
        return 0.0, []
    anchor = values[0]
    shifted = [value - anchor for value in values]
    if not all(math.isfinite(value) for value in shifted):
        return 0.0, list(values)
    for value, diff in zip(values, shifted, strict=True):
        if anchor + diff != value:
            return 0.0, list(values)
    return anchor, shifted


def _matrix_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """MMULT, MINVERSE, MDETERM and MUNIT."""
    if name == "MUNIT":
        arity_error = _arity_range(name, 1, 1, len(children))
        if arity_error is not None:
            return arity_error
        dimension = _number_argument(children[0], cells, sheet_name, budget)
        if isinstance(dimension, ErrorValue):
            return dimension
        size = math.trunc(dimension)
        if size <= 0:
            return ErrorValue("#VALUE!", "MUNIT dimension must be greater than zero")
        if size > _MATRIX_MAX_DIM:
            return ErrorValue("#NUM!", f"MUNIT exceeds the {_MATRIX_MAX_DIM}-dimension limit")
        rows = tuple(
            tuple(1.0 if row == col else 0.0 for col in range(size)) for row in range(size)
        )
        return _formula_array_result(rows)

    if name == "MMULT":
        arity_error = _arity_range(name, 2, 2, len(children))
        if arity_error is not None:
            return arity_error
        left_value = _eval(children[0], cells, sheet_name, budget)
        if isinstance(left_value, ErrorValue):
            return left_value
        right_value = _eval(children[1], cells, sheet_name, budget)
        if isinstance(right_value, ErrorValue):
            return right_value
        left = _numeric_matrix(left_value, name=name)
        if isinstance(left, ErrorValue):
            return left
        right = _numeric_matrix(right_value, name=name)
        if isinstance(right, ErrorValue):
            return right
        if len(left[0]) != len(right):
            return ErrorValue("#VALUE!", "MMULT inner dimensions must match")
        width = len(right[0])
        height = len(left)
        shape_error = _check_array_shape(height, width)
        if shape_error is not None:
            raise _FormulaRefusal(shape_error)
        result_rows: list[list[float]] = []
        for row in left:
            out_row: list[float] = []
            for col in range(width):
                total = 0.0
                for k, left_value_k in enumerate(row):
                    total += left_value_k * right[k][col]
                if not math.isfinite(total):
                    return ErrorValue("#NUM!", "MMULT result is outside the supported numeric range")
                out_row.append(total)
            result_rows.append(out_row)
        return _formula_array_result(tuple(tuple(row) for row in result_rows))

    arity_error = _arity_range(name, 1, 1, len(children))
    if arity_error is not None:
        return arity_error
    raw = _eval(children[0], cells, sheet_name, budget)
    if isinstance(raw, ErrorValue):
        return raw
    matrix = _numeric_matrix(raw, name=name)
    if isinstance(matrix, ErrorValue):
        return matrix
    if len(matrix) != len(matrix[0]):
        return ErrorValue("#VALUE!", f"{name} requires a square array")
    if name == "MDETERM":
        det = _matrix_determinant(matrix)
        if isinstance(det, ErrorValue):
            return det
        return _finite_number(det)
    inverse = _matrix_inverse(matrix)
    if isinstance(inverse, ErrorValue):
        return inverse
    return _formula_array_result(tuple(tuple(row) for row in inverse))


def _lookup_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """LOOKUP vector form (3 args) and array form (2 args)."""
    arity_error = _arity_range("LOOKUP", 2, 3, len(children))
    if arity_error is not None:
        return arity_error
    lookup = _scalar_argument(children[0], cells, sheet_name, budget)
    if isinstance(lookup, ErrorValue):
        return lookup

    def as_vector(value: object, *, label: str) -> list[object] | ErrorValue:
        if isinstance(value, ErrorValue):
            return value
        matrix = _filter_matrix(value)
        height = len(matrix)
        width = len(matrix[0])
        if height == 1:
            return list(matrix[0])
        if width == 1:
            return [matrix[row][0] for row in range(height)]
        return ErrorValue("#VALUE!", f"LOOKUP {label} must be a single row or column")

    if len(children) == 3:
        lookup_raw = _eval(children[1], cells, sheet_name, budget)
        result_raw = _eval(children[2], cells, sheet_name, budget)
        lookup_vector = as_vector(lookup_raw, label="lookup_vector")
        if isinstance(lookup_vector, ErrorValue):
            return lookup_vector
        result_vector = as_vector(result_raw, label="result_vector")
        if isinstance(result_vector, ErrorValue):
            return result_vector
        if len(lookup_vector) != len(result_vector):
            return ErrorValue("#VALUE!", "LOOKUP vectors must be the same size")
        found = _approximate_position(lookup_vector, lookup)
        if found is None:
            return ErrorValue("#N/A", "LOOKUP value not found")
        return result_vector[found]

    array_raw = _eval(children[1], cells, sheet_name, budget)
    if isinstance(array_raw, ErrorValue):
        return array_raw
    matrix = _filter_matrix(array_raw)
    height = len(matrix)
    width = len(matrix[0])
    if width > height:
        keys = list(matrix[0])
        results = list(matrix[height - 1])
    else:
        keys = [matrix[row][0] for row in range(height)]
        results = [matrix[row][width - 1] for row in range(height)]
    found = _approximate_position(keys, lookup)
    if found is None:
        return ErrorValue("#N/A", "LOOKUP value not found")
    return results[found]


def _percentof_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """PERCENTOF: SUM(data_subset) / SUM(data_all) with SUM's reference rule.

    Microsoft equates PERCENTOF to ``SUM(subset)/SUM(all)``. Direct logicals and
    plain numeric text coerce; inside a reference or array only numbers count.
    """
    arity_error = _arity_range("PERCENTOF", 2, 2, len(children))
    if arity_error is not None:
        return arity_error

    def sum_like(node: _Node) -> float | ErrorValue:
        numbers: list[float] = []
        error = _collect_numbers(node, cells, sheet_name, budget, numbers)
        if error is not None:
            return error
        total = 0.0
        for number in numbers:
            if not math.isfinite(number):
                return ErrorValue("#NUM!", "PERCENTOF values must be finite")
            total += float(number)
        if not math.isfinite(total):
            return ErrorValue("#NUM!", "PERCENTOF sum is outside the supported numeric range")
        return total

    subset = sum_like(children[0])
    if isinstance(subset, ErrorValue):
        return subset
    whole = sum_like(children[1])
    if isinstance(whole, ErrorValue):
        return whole
    if whole == 0.0:
        return ErrorValue("#DIV/0!", "PERCENTOF denominator is zero")
    return _finite_number(subset / whole)


def _subtotal_core_num(function_num: int) -> int | None:
    """Map SUBTOTAL 1-11 / 101-111 onto the 1-11 family; None if invalid."""
    if function_num in _SUBTOTAL_FUNCTION_NUMS:
        return function_num - 100 if function_num >= 100 else function_num
    return None


def _collect_subtotal_values(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
    *,
    mode: str,
    ignore_errors: bool,
) -> tuple[list[float], int] | ErrorValue:
    """Collect numbers (and COUNTA tallies) for SUBTOTAL/AGGREGATE.

    Hidden-row filtering is a documented no-op: the model has no row-hidden
    flag. Nested SUBTOTAL/AGGREGATE cells are not identifiable on the value-only
    evaluate path and are included.
    """
    numbers: list[float] = []
    counta = 0
    for child in children:
        evaluated = _eval(child, cells, sheet_name, budget)
        referenced = _keeps_reference(child, evaluated)
        for value in _flatten((_dereference(evaluated),)):
            if isinstance(value, ErrorValue):
                # COUNT skips errors; COUNTA counts them (Excel / COUNT parity).
                # Other aggregates still propagate unless ignore_errors is set.
                if mode == "count":
                    continue
                if mode == "counta":
                    counta += 1
                    continue
                if ignore_errors:
                    continue
                return value
            if mode == "counta":
                if value is None:
                    continue
                counta += 1
                continue
            if isinstance(value, bool):
                if mode == "count":
                    continue
                if not referenced:
                    numbers.append(1.0 if value else 0.0)
                continue
            if isinstance(value, (int, float)):
                number = _binary64(value)
                if isinstance(number, ErrorValue):
                    if ignore_errors:
                        continue
                    return number
                numbers.append(number)
                continue
            if isinstance(value, str):
                if mode == "count":
                    continue
                if referenced:
                    continue
                number = _plain_number_text(value)
                if number is None:
                    if ignore_errors:
                        continue
                    return ErrorValue("#VALUE!", f"{value!r} is not numeric")
                numbers.append(number)
    if mode == "counta":
        return [], counta
    return numbers, len(numbers)


def _finish_subtotal_stat(core: int, numbers: list[float]) -> object:
    """AVERAGE/COUNT/MAX/MIN/PRODUCT/STDEV*/SUM/VAR* over collected numbers."""
    if core == 1:  # AVERAGE
        if not numbers:
            return ErrorValue("#DIV/0!", "SUBTOTAL AVERAGE has no numbers")
        return _finite_number(sum(numbers) / len(numbers))
    if core == 2:  # COUNT
        return float(len(numbers))
    if core == 4:  # MAX
        if not numbers:
            return 0.0
        return _finite_number(max(numbers))
    if core == 5:  # MIN
        if not numbers:
            return 0.0
        return _finite_number(min(numbers))
    if core == 6:  # PRODUCT
        if not numbers:
            return 0.0
        product = 1.0
        for number in numbers:
            product *= number
        return _finite_number(product)
    if core == 9:  # SUM
        return _finite_number(sum(numbers))
    return _variance_or_stdev(
        numbers,
        sample=core in (7, 10),
        as_stdev=core in (7, 8),
        empty_error=ErrorValue("#DIV/0!", "SUBTOTAL variance needs more numbers"),
    )


def _variance_or_stdev(
    numbers: list[float],
    *,
    sample: bool,
    as_stdev: bool,
    empty_error: ErrorValue,
) -> object:
    """Sample/population variance or stdev; shared by SUBTOTAL/aggregates/database.

    Use ``delta * delta`` (not ``** 2``): extreme float powers raise
    ``OverflowError`` → ``#VALUE!`` in ``evaluate_result``, while multiply
    overflows to infinity → ``#NUM!`` (Rust and the former STDEV/VAR path).
    """
    count = len(numbers)
    if count < (2 if sample else 1):
        return empty_error
    mean = sum(numbers) / count
    squares = 0.0
    for number in numbers:
        delta = number - mean
        squares += delta * delta
    variance = squares / (count - 1 if sample else count)
    if not math.isfinite(variance):
        return ErrorValue("#NUM!", "result is outside the supported numeric range")
    return _finite_number(math.sqrt(variance) if as_stdev else variance)


def _subtotal_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """SUBTOTAL(function_num, ref1, ...). Hidden-row 101-111 match 1-11 here."""
    arity_error = _arity_range("SUBTOTAL", 2, 255, len(children))
    if arity_error is not None:
        return arity_error
    function_num_value = _number_argument(children[0], cells, sheet_name, budget)
    if isinstance(function_num_value, ErrorValue):
        return function_num_value
    if not math.isfinite(function_num_value):
        return ErrorValue("#VALUE!", "SUBTOTAL function_num must be finite")
    core = _subtotal_core_num(math.trunc(function_num_value))
    if core is None:
        return ErrorValue("#VALUE!", "SUBTOTAL function_num must be 1-11 or 101-111")
    mode = "counta" if core == 3 else "count" if core == 2 else "numbers"
    collected = _collect_subtotal_values(
        children[1:], cells, sheet_name, budget, mode=mode, ignore_errors=False
    )
    if isinstance(collected, ErrorValue):
        return collected
    numbers, counta = collected
    if core == 3:
        return float(counta)
    if core == 2:
        return float(len(numbers))
    return _finish_subtotal_stat(core, numbers)


def _aggregate_excel_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """AGGREGATE function_num 1-15; 16-19 refused. Hidden-row options are no-ops."""
    arity_error = _arity_range("AGGREGATE", 3, 255, len(children))
    if arity_error is not None:
        return arity_error
    function_num_value = _number_argument(children[0], cells, sheet_name, budget)
    if isinstance(function_num_value, ErrorValue):
        return function_num_value
    options_value = _number_argument(children[1], cells, sheet_name, budget)
    if isinstance(options_value, ErrorValue):
        return options_value
    if not math.isfinite(function_num_value) or not math.isfinite(options_value):
        return ErrorValue("#VALUE!", "AGGREGATE function_num and options must be finite")
    function_num = math.trunc(function_num_value)
    options = math.trunc(options_value)
    if function_num in (16, 17, 18, 19):
        return ErrorValue(
            "#VALUE!",
            "AGGREGATE percentile and quartile function_num values are unsupported",
        )
    if function_num not in _AGGREGATE_EXCEL_FUNCTIONS:
        return ErrorValue("#VALUE!", "AGGREGATE function_num must be from 1 through 19")
    if not 0 <= options <= 7:
        return ErrorValue("#VALUE!", "AGGREGATE options must be from 0 through 7")
    ignore_errors = options in (2, 3, 6, 7)
    # Options bits for hidden rows (1,3,5,7) are accepted but do not change
    # results: the workbook model has no hidden-row flag.
    needs_k = function_num in (14, 15)
    if needs_k:
        if len(children) < 4:
            return ErrorValue("#VALUE!", "AGGREGATE LARGE/SMALL requires k")
        array_children = children[2:-1] if len(children) > 4 else children[2:3]
        k_child = children[-1]
        k_value = _number_argument(k_child, cells, sheet_name, budget)
        if isinstance(k_value, ErrorValue):
            return k_value
        if not math.isfinite(k_value) or k_value < 1:
            return ErrorValue("#NUM!", "AGGREGATE k must be at least 1")
        k = math.trunc(k_value)
        collected = _collect_subtotal_values(
            array_children, cells, sheet_name, budget, mode="numbers", ignore_errors=ignore_errors
        )
        if isinstance(collected, ErrorValue):
            return collected
        numbers, _ = collected
        if not numbers or k > len(numbers):
            return ErrorValue("#NUM!", "AGGREGATE k is out of range")
        ordered = sorted(numbers)
        return _finite_number(ordered[-k] if function_num == 14 else ordered[k - 1])

    mode = "counta" if function_num == 3 else "count" if function_num == 2 else "numbers"
    collected = _collect_subtotal_values(
        children[2:], cells, sheet_name, budget, mode=mode, ignore_errors=ignore_errors
    )
    if isinstance(collected, ErrorValue):
        return collected
    numbers, counta = collected
    if function_num == 3:
        return float(counta)
    if function_num == 2:
        return float(len(numbers))
    if function_num == 12:  # MEDIAN
        if not numbers:
            return ErrorValue("#NUM!", "AGGREGATE MEDIAN has no numbers")
        return _finite_number(_sorted_median(sorted(numbers)))
    if function_num == 13:  # MODE.SNGL
        mode_value = _first_mode(numbers)
        if mode_value is None:
            return ErrorValue("#N/A", "AGGREGATE MODE.SNGL found no repeated number")
        return _finite_number(mode_value)
    # 1,4-11 map onto the SUBTOTAL cores
    core = function_num
    return _finish_subtotal_stat(core, numbers)


_PLAIN_NUMBER_TEXT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_AGGREGATE_FUNCTIONS = {
    "PRODUCT": 255,
    "SUMSQ": 255,
    "MEDIAN": 255,
    "MODE.SNGL": 254,
    "MODE": 254,
    "STDEV.S": 254,
    "STDEV.P": 254,
    "STDEV": 254,
    "STDEVP": 254,
    "VAR.S": 254,
    "VAR.P": 254,
    "VAR": 254,
    "VARP": 254,
    "DEVSQ": 255,
    "AVEDEV": 255,
    "GEOMEAN": 255,
    "HARMEAN": 255,
    "SKEW": 255,
    "SKEW.P": 255,
    "KURT": 255,
}

_A_AGGREGATE_FUNCTIONS = {
    "MAXA",
    "MINA",
    "STDEVA",
    "STDEVPA",
    "VARA",
    "VARPA",
}

_PERCENTILE_FUNCTIONS = {
    "PERCENTILE.INC",
    "PERCENTILE.EXC",
    "PERCENTILE",
    "QUARTILE.INC",
    "QUARTILE.EXC",
    "QUARTILE",
    "PERCENTRANK.INC",
    "PERCENTRANK.EXC",
    "PERCENTRANK",
}

_REGRESSION_FUNCTIONS = {
    "SLOPE",
    "INTERCEPT",
    "FORECAST",
    "FORECAST.LINEAR",
    "RSQ",
    "STEYX",
    "PEARSON",
    "CORREL",
    "COVARIANCE.P",
    "COVARIANCE.S",
    "COVAR",
}

_REGRESSION_ARRAY_FUNCTIONS = {
    "LINEST",
    "LOGEST",
    "TREND",
    "GROWTH",
}

_DATABASE_FUNCTIONS = {
    "DSUM",
    "DAVERAGE",
    "DCOUNT",
    "DCOUNTA",
    "DGET",
    "DMAX",
    "DMIN",
    "DPRODUCT",
    "DSTDEV",
    "DSTDEVP",
    "DVAR",
    "DVARP",
}

_HYPOTHESIS_FUNCTIONS = {
    "CHISQ.TEST",
    "CHITEST",
    "T.TEST",
    "TTEST",
    "F.TEST",
    "FTEST",
    "Z.TEST",
    "ZTEST",
}

_MATH_ENGINEERING_ARITY = {
    "SQRTPI": (1, 1),
    "ARABIC": (1, 1),
    "ROMAN": (1, 2),
    "MULTINOMIAL": (1, 255),
    "SERIESSUM": (4, 4),
    "SUMX2MY2": (2, 2),
    "SUMX2PY2": (2, 2),
    "SUMXMY2": (2, 2),
    "DELTA": (1, 2),
    "GESTEP": (1, 2),
}

_ROMAN_VALUES = (1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1)
_ROMAN_CLASSIC = ("M", "CM", "D", "CD", "C", "XC", "L", "XL", "X", "IX", "V", "IV", "I")
# Concise-form replacements that reproduce Microsoft's ROMAN(499,1..4) and
# LibreOffice's documented ROMAN(999,*) results. Architecture informed by the
# Apache-2.0 POI Roman replacement approach; tables rewritten here.
_ROMAN_REPLACEMENTS = (
    ("XLV", "VL", "XCV", "VC", "CDL", "LD", "CML", "LM", "CMVC", "LMVL"),
    ("CDXC", "LDXL", "CDVC", "LDVL", "CMXC", "LMXL", "XCIX", "VCIV", "XLIX", "VLIV"),
    ("XLIX", "IL", "XCIX", "IC", "CDXC", "XD", "CDVC", "XDV", "CDIC", "XDIX",
     "LMVL", "XMV", "CMIC", "XMIX", "CMXC", "XM"),
    ("XDV", "VD", "XDIX", "VDIV", "XMV", "VM", "XMIX", "VMIV"),
    ("VDIV", "ID", "VMIV", "IM"),
)
_ARABIC_VALUES = {"M": 1000, "D": 500, "C": 100, "L": 50, "X": 10, "V": 5, "I": 1}
_ARABIC_BODY = re.compile(r"[MDCLXVI]*")


def _roman_classic(number: int) -> str:
    remaining = number
    parts: list[str] = []
    for value, numeral in zip(_ROMAN_VALUES, _ROMAN_CLASSIC, strict=True):
        while remaining >= value:
            remaining -= value
            parts.append(numeral)
    return "".join(parts)


def _roman_concise(classic: str, form: int) -> str:
    result = classic
    for level in range(0, form + 1):
        if level == 1 and form > 1:
            continue
        replacements = _ROMAN_REPLACEMENTS[level]
        for index in range(0, len(replacements) - 1, 2):
            result = result.replace(replacements[index], replacements[index + 1])
    return result


def _sumx_pairs(
    left: _Node,
    right: _Node,
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> list[tuple[float, float]] | ErrorValue:
    """Pair corresponding numeric cells for SUMX*; mismatched lengths are #N/A."""
    left_matrix = _value_matrix(_eval(left, cells, sheet_name, budget))
    right_matrix = _value_matrix(_eval(right, cells, sheet_name, budget))
    left_values = [value for row in left_matrix for value in row]
    right_values = [value for row in right_matrix for value in row]
    if len(left_values) != len(right_values):
        return ErrorValue("#N/A", "SUMX arrays have different lengths")
    pairs: list[tuple[float, float]] = []
    for left_value, right_value in zip(left_values, right_values, strict=True):
        if isinstance(left_value, ErrorValue):
            return left_value
        if isinstance(right_value, ErrorValue):
            return right_value
        left_ok = isinstance(left_value, (int, float)) and not isinstance(left_value, bool)
        right_ok = isinstance(right_value, (int, float)) and not isinstance(right_value, bool)
        if not left_ok or not right_ok:
            continue
        left_number = _binary64(left_value)
        if isinstance(left_number, ErrorValue):
            return left_number
        right_number = _binary64(right_value)
        if isinstance(right_number, ErrorValue):
            return right_number
        pairs.append((left_number, right_number))
    return pairs


def _math_engineering_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """SQRTPI, ARABIC, ROMAN, MULTINOMIAL, SERIESSUM, SUMX*, DELTA and GESTEP."""
    low, high = _MATH_ENGINEERING_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error

    if name == "SQRTPI":
        number = _number_argument(children[0], cells, sheet_name, budget)
        if isinstance(number, ErrorValue):
            return number
        if number < 0.0:
            return ErrorValue("#NUM!", "SQRTPI requires a nonnegative number")
        return _finite_number(math.sqrt(number * math.pi))

    if name == "ARABIC":
        value = _dereference(_eval(children[0], cells, sheet_name, budget))
        if isinstance(value, ErrorValue):
            return value
        if isinstance(value, (_Range, ArrayValue)):
            return ErrorValue("#VALUE!", "ARABIC text must be a single value")
        # Microsoft: numbers, dates, and non-Roman text are #VALUE!.
        if value is None:
            text = ""
        elif isinstance(value, str):
            text = value
        else:
            return ErrorValue("#VALUE!", "ARABIC requires Roman numeral text")
        body = text.strip().upper()
        sign = 1
        if body.startswith("-"):
            sign = -1
            body = body[1:].lstrip()
        if len(body) > 255:
            return ErrorValue("#VALUE!", "ARABIC text exceeds 255 characters")
        if not _ARABIC_BODY.fullmatch(body):
            return ErrorValue("#VALUE!", "ARABIC text is not a Roman numeral")
        total = 0
        for index, letter in enumerate(body):
            current = _ARABIC_VALUES[letter]
            later = _ARABIC_VALUES[body[index + 1]] if index + 1 < len(body) else 0
            total += -current if current < later else current
        return float(sign * total)

    if name == "ROMAN":
        number_value = _number_argument(children[0], cells, sheet_name, budget)
        if isinstance(number_value, ErrorValue):
            return number_value
        form = 0
        if len(children) > 1 and children[1].kind != "missing":
            form_raw = _dereference(_eval(children[1], cells, sheet_name, budget))
            if isinstance(form_raw, ErrorValue):
                return form_raw
            if isinstance(form_raw, bool):
                form = 0 if form_raw else 4
            else:
                form_number = _binary64(form_raw)
                if isinstance(form_number, ErrorValue):
                    return form_number
                if not math.isfinite(form_number):
                    return ErrorValue("#VALUE!", "ROMAN form must be from 0 through 4")
                # Excel truncates toward zero for both arguments.
                form = int(math.trunc(form_number))
        if not math.isfinite(number_value):
            return ErrorValue("#VALUE!", "ROMAN number must be finite")
        truncated = int(math.trunc(number_value))
        if truncated < 0 or truncated > 3999 or form < 0 or form > 4:
            return ErrorValue("#VALUE!", "ROMAN number must be from 0 through 3999")
        if truncated == 0:
            return ""
        classic = _roman_classic(truncated)
        return classic if form == 0 else _roman_concise(classic, form)

    if name == "MULTINOMIAL":
        integers: list[int] = []
        for child in children:
            number = _number_argument(child, cells, sheet_name, budget)
            if isinstance(number, ErrorValue):
                return number
            if not math.isfinite(number):
                return ErrorValue("#NUM!", "MULTINOMIAL requires finite arguments")
            truncated = int(math.trunc(number))
            if truncated < 0:
                return ErrorValue("#NUM!", "MULTINOMIAL requires nonnegative arguments")
            integers.append(truncated)
        total = sum(integers)
        if total > 170:
            return ErrorValue("#NUM!", "MULTINOMIAL result exceeds the supported numeric range")
        try:
            numerator = math.factorial(total)
            denominator = 1
            for value in integers:
                denominator *= math.factorial(value)
            return _finite_number(float(numerator // denominator))
        except (OverflowError, ValueError):
            return ErrorValue("#NUM!", "MULTINOMIAL result exceeds the supported numeric range")

    if name == "SERIESSUM":
        scalars = _number_arguments(children[:3], cells, sheet_name, budget)
        if isinstance(scalars, ErrorValue):
            return scalars
        x_value, n_value, m_value = scalars
        coefficients: list[float] = []
        for value in _flatten((_dereference(_eval(children[3], cells, sheet_name, budget)),)):
            if isinstance(value, ErrorValue):
                return value
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return ErrorValue("#VALUE!", "SERIESSUM coefficients must be numeric")
            number = _binary64(value)
            if isinstance(number, ErrorValue):
                return number
            coefficients.append(number)
        if not coefficients:
            return ErrorValue("#VALUE!", "SERIESSUM needs at least one coefficient")
        total = 0.0
        try:
            for index, coefficient in enumerate(coefficients):
                # math.pow matches POWER / Rust: negative base with a non-integer
                # exponent is a real-domain #NUM!, not a complex that collapses to #VALUE!.
                total += coefficient * math.pow(x_value, n_value + index * m_value)
        except (OverflowError, ValueError, ZeroDivisionError):
            return ErrorValue("#NUM!", "SERIESSUM result is outside the supported numeric range")
        return _finite_number(total)

    if name in {"SUMX2MY2", "SUMX2PY2", "SUMXMY2"}:
        pairs = _sumx_pairs(children[0], children[1], cells, sheet_name, budget)
        if isinstance(pairs, ErrorValue):
            return pairs
        total = 0.0
        for left_number, right_number in pairs:
            if name == "SUMX2MY2":
                total += left_number * left_number - right_number * right_number
            elif name == "SUMX2PY2":
                total += left_number * left_number + right_number * right_number
            else:
                delta = left_number - right_number
                total += delta * delta
        return _finite_number(total)

    # DELTA / GESTEP
    first = _number_argument(children[0], cells, sheet_name, budget)
    if isinstance(first, ErrorValue):
        return first
    second = 0.0
    if len(children) > 1 and children[1].kind != "missing":
        second_value = _number_argument(children[1], cells, sheet_name, budget)
        if isinstance(second_value, ErrorValue):
            return second_value
        second = second_value
    if name == "DELTA":
        return 1.0 if first == second else 0.0
    return 1.0 if first >= second else 0.0


# Engineering base-conversion family (10-character two's-complement digit strings).
# Twin of ``base_conversion_call`` in rust/src/worksheet_functions.rs.
_BASE_CONVERSION_ARITY = {
    "BIN2DEC": (1, 1),
    "BIN2HEX": (1, 2),
    "BIN2OCT": (1, 2),
    "DEC2BIN": (1, 2),
    "DEC2HEX": (1, 2),
    "DEC2OCT": (1, 2),
    "HEX2BIN": (1, 2),
    "HEX2DEC": (1, 1),
    "HEX2OCT": (1, 2),
    "OCT2BIN": (1, 2),
    "OCT2DEC": (1, 1),
    "OCT2HEX": (1, 2),
}
_RADIX_BITS = {2: 10, 8: 30, 16: 40}
_RADIX_DIGITS = {2: "01", 8: "01234567", 16: "0123456789ABCDEF"}
_RADIX_FROM_NAME = {
    "BIN2DEC": 2,
    "BIN2HEX": 2,
    "BIN2OCT": 2,
    "HEX2BIN": 16,
    "HEX2DEC": 16,
    "HEX2OCT": 16,
    "OCT2BIN": 8,
    "OCT2DEC": 8,
    "OCT2HEX": 8,
}
_RADIX_TO_NAME = {
    "BIN2HEX": 16,
    "BIN2OCT": 8,
    "DEC2BIN": 2,
    "DEC2HEX": 16,
    "DEC2OCT": 8,
    "HEX2BIN": 2,
    "HEX2OCT": 8,
    "OCT2BIN": 2,
    "OCT2HEX": 16,
}


def _radix_digit_text(value: object) -> str | ErrorValue:
    """Digit-string argument: text, or a whole number's decimal spelling."""
    if isinstance(value, ErrorValue):
        return value
    if isinstance(value, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", "argument must be a single value")
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except (OverflowError, TypeError, ValueError):
            return ErrorValue("#NUM!", "number is outside the supported numeric range")
        if not math.isfinite(number) or number != math.floor(number):
            return ErrorValue("#NUM!", "digit string number must be a whole number")
        return str(int(number))
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return ErrorValue("#VALUE!", "digit string must be text or a number")


def _parse_twos_complement(text: str, radix: int) -> int | ErrorValue:
    """Parse up to 10 digits in ``radix`` as a signed two's-complement integer."""
    bits = _RADIX_BITS[radix]
    max_chars = 10
    if text == "" or len(text) > max_chars:
        return ErrorValue("#NUM!", "digit string length is outside the supported range")
    alphabet = _RADIX_DIGITS[radix]
    total = 0
    for char in text:
        if not (char.isascii() and char.isalnum()):
            return ErrorValue("#NUM!", f"character {char!r} is invalid for radix {radix}")
        index = alphabet.find(char.upper())
        if index < 0:
            return ErrorValue("#NUM!", f"character {char!r} is invalid for radix {radix}")
        total = total * radix + index
    sign_bit = 1 << (bits - 1)
    mask = (1 << bits) - 1
    total &= mask
    if total & sign_bit:
        return total - (1 << bits)
    return total


def _format_twos_complement(value: int, radix: int, places: int | None) -> str | ErrorValue:
    """Format a signed integer in ``radix`` with optional leading-zero places."""
    bits = _RADIX_BITS[radix]
    minimum = -(1 << (bits - 1))
    maximum = (1 << (bits - 1)) - 1
    if value < minimum or value > maximum:
        return ErrorValue("#NUM!", "number is outside the conversion range")
    mask = (1 << bits) - 1
    if value < 0:
        # Negatives ignore places and use the full 10-character width.
        width = 10
        unsigned = value & mask
    else:
        unsigned = value
        if places is None:
            width = 1 if unsigned == 0 else int(math.floor(math.log(unsigned) / math.log(radix))) + 1
        else:
            width = places
    alphabet = _RADIX_DIGITS[radix]
    chars: list[str] = []
    remaining = unsigned
    for _ in range(width):
        remaining, rem = divmod(remaining, radix)
        chars.append(alphabet[rem])
    if remaining != 0:
        return ErrorValue("#NUM!", "result needs more characters than places")
    return "".join(reversed(chars))


def _optional_places(value: object) -> int | None | ErrorValue:
    """Optional places: omitted → None; truncated; zero or negative → #NUM!."""
    if value is _OPTIONAL_OMITTED:
        return None
    if isinstance(value, ErrorValue):
        return value
    if isinstance(value, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", "places must be a single value")
    number = _binary64(value)
    if isinstance(number, ErrorValue):
        return number
    if not math.isfinite(number):
        return ErrorValue("#NUM!", "places must be finite")
    places = int(math.trunc(number))
    if places < 1:
        return ErrorValue("#NUM!", "places must be at least 1")
    if places > 10:
        return ErrorValue("#NUM!", "places exceeds 10")
    return places


def _dec_source_integer(value: object) -> int | ErrorValue:
    """DEC2* number: truncate toward zero to a whole integer."""
    if isinstance(value, ErrorValue):
        return value
    if isinstance(value, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", "number must be a single value")
    number = _binary64(value)
    if isinstance(number, ErrorValue):
        return number
    if not math.isfinite(number):
        return ErrorValue("#NUM!", "number must be finite")
    return int(math.trunc(number))


def _base_conversion_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """BIN2*/DEC2*/HEX2*/OCT2* conversions from Microsoft's engineering pages."""
    arity = _BASE_CONVERSION_ARITY[name]
    arity_error = _arity_range(name, arity[0], arity[1], len(children))
    if arity_error is not None:
        return arity_error

    def evaluated(index: int) -> object:
        if index >= len(children) or children[index].kind == "missing":
            return _OPTIONAL_OMITTED
        return _eval_value(children[index], cells, sheet_name, budget)

    first = evaluated(0)
    if isinstance(first, ErrorValue):
        return first
    places_value = evaluated(1) if arity[1] == 2 else _OPTIONAL_OMITTED
    if isinstance(places_value, ErrorValue):
        return places_value
    places = _optional_places(places_value) if arity[1] == 2 else None
    if isinstance(places, ErrorValue):
        return places

    if name.startswith("DEC2"):
        number = _dec_source_integer(first)
        if isinstance(number, ErrorValue):
            return number
        return _format_twos_complement(number, _RADIX_TO_NAME[name], places)

    text = _radix_digit_text(first)
    if isinstance(text, ErrorValue):
        return text
    source_radix = _RADIX_FROM_NAME[name]
    signed = _parse_twos_complement(text, source_radix)
    if isinstance(signed, ErrorValue):
        return signed
    if name.endswith("2DEC"):
        return float(signed)
    # Cross-base and destination range checks (HEX2BIN/OCT2BIN fit 10-bit, etc.).
    return _format_twos_complement(signed, _RADIX_TO_NAME[name], places)


def _plain_number_text(text: str) -> float | None:
    """Text that an aggregate reads as a number when typed directly.

    An optional sign, digits with an optional decimal point, and an optional
    exponent. Surrounding spaces, tabs and line breaks are ignored.
    """
    text = text.strip(" \t\r\n")
    if _PLAIN_NUMBER_TEXT.fullmatch(text) is None:
        return None
    number = float(text)
    return number if math.isfinite(number) else None




# Engineering complex-number family + CONVERT.
# Twin of ``complex_call`` / ``convert_call`` in rust/src/worksheet_functions.rs.

_COMPLEX_ARITY = {
    "COMPLEX": (2, 3),
    "IMABS": (1, 1),
    "IMAGINARY": (1, 1),
    "IMARGUMENT": (1, 1),
    "IMCONJUGATE": (1, 1),
    "IMCOS": (1, 1),
    "IMCOSH": (1, 1),
    "IMCOT": (1, 1),
    "IMCSC": (1, 1),
    "IMCSCH": (1, 1),
    "IMDIV": (2, 2),
    "IMEXP": (1, 1),
    "IMLN": (1, 1),
    "IMLOG10": (1, 1),
    "IMLOG2": (1, 1),
    "IMPOWER": (2, 2),
    "IMPRODUCT": (1, 255),
    "IMREAL": (1, 1),
    "IMSEC": (1, 1),
    "IMSECH": (1, 1),
    "IMSIN": (1, 1),
    "IMSINH": (1, 1),
    "IMSQRT": (1, 1),
    "IMSUB": (2, 2),
    "IMSUM": (1, 255),
    "IMTAN": (1, 1),
}


def _excel_general_number(number: float) -> str:
    """Format a finite float like Excel General for complex / VALUETOTEXT.

    Twin of Rust ``excel_general_number`` and ``xlsx_features.general_text``:
    scientific exponents use uppercase ``E`` with a two-digit absolute exponent.
    """
    if number == 0.0:
        return "0"
    if math.isfinite(number) and number == math.trunc(number) and abs(number) < 1e15:
        return str(int(number))
    text = format(number, ".15g")
    if "e" in text or "E" in text:
        text = text.replace("E", "e")
        mantissa, exponent = text.split("e", 1)
        sign = "-" if exponent.startswith("-") else "+"
        return f"{mantissa}E{sign}{exponent.lstrip('+-').rjust(2, '0')}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _format_complex(real: float, imag: float, suffix: str) -> str:
    """Excel COMPLEX / IM* text form with General components."""
    if real == 0.0:
        real = 0.0
    if imag == 0.0:
        imag = 0.0
    if real == 0.0 and imag == 0.0:
        return "0"
    if real == 0.0:
        if imag == 1.0:
            return suffix
        if imag == -1.0:
            return "-" + suffix
        return _excel_general_number(imag) + suffix
    if imag == 0.0:
        return _excel_general_number(real)
    # Excel writes 8+i / 8-i, not 8+1i / 8-1i.
    if imag == 1.0:
        return _excel_general_number(real) + "+" + suffix
    if imag == -1.0:
        return _excel_general_number(real) + "-" + suffix
    imag_text = _excel_general_number(imag)
    if imag_text.startswith("-"):
        return _excel_general_number(real) + imag_text + suffix
    return _excel_general_number(real) + "+" + imag_text + suffix


def _parse_complex(value: object) -> tuple[float, float, str | None] | ErrorValue:
    """Parse inumber → (real, imag, suffix or None for a pure real)."""
    if isinstance(value, ErrorValue):
        return value
    if isinstance(value, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", "complex argument must be a single value")
    if isinstance(value, bool):
        return ErrorValue("#VALUE!", "complex argument must not be a logical value")
    if value is None:
        return (0.0, 0.0, None)
    if isinstance(value, (int, float)):
        number = _binary64(value)
        if isinstance(number, ErrorValue):
            return number
        if not math.isfinite(number):
            return ErrorValue("#NUM!", "complex number must be finite")
        return (number, 0.0, None)
    if not isinstance(value, str):
        return ErrorValue("#VALUE!", "complex argument must be text or a number")
    text = value.strip()
    if text == "":
        return (0.0, 0.0, None)
    plain = _plain_number_text(text)
    if plain is not None:
        return (plain, 0.0, None)
    if not text.endswith(("i", "j")):
        return ErrorValue("#NUM!", "complex text must end with i or j")
    suffix = text[-1]
    body = text[:-1]
    if body == "" or body == "+":
        return (0.0, 1.0, suffix)
    if body == "-":
        return (0.0, -1.0, suffix)
    split = -1
    for index in range(len(body) - 1, 0, -1):
        char = body[index]
        if char in "+-" and body[index - 1].lower() not in "e":
            split = index
            break
    if split < 0:
        imag = _plain_number_text(body)
        if imag is None:
            return ErrorValue("#NUM!", "complex text is not recognized")
        return (0.0, imag, suffix)
    real_text = body[:split]
    imag_text = body[split:]
    if real_text == "":
        real = 0.0
    else:
        real = _plain_number_text(real_text)
        if real is None:
            return ErrorValue("#NUM!", "complex real part is not recognized")
    if imag_text in ("+", "-"):
        imag = 1.0 if imag_text == "+" else -1.0
    else:
        imag = _plain_number_text(imag_text)
        if imag is None:
            return ErrorValue("#NUM!", "complex imaginary part is not recognized")
    return (real, imag, suffix)


def _resolve_suffix(items: list[tuple[float, float, str | None]]) -> str | ErrorValue:
    """Microsoft: all explicit i/j suffixes on multi-arg calls must match."""
    suffix: str | None = None
    for _, _, item_suffix in items:
        if item_suffix is None:
            continue
        if suffix is None:
            suffix = item_suffix
        elif item_suffix != suffix:
            return ErrorValue("#VALUE!", "complex suffixes must match")
    return suffix or "i"


def _complex_out(real: float, imag: float, suffix: str) -> object:
    if not (math.isfinite(real) and math.isfinite(imag)):
        return ErrorValue("#NUM!", "complex result is outside the supported numeric range")
    return _format_complex(real, imag, suffix)


def _complex_div(a: float, b: float, c: float, d: float) -> tuple[float, float] | ErrorValue:
    denom = c * c + d * d
    if denom == 0.0:
        return ErrorValue("#NUM!", "complex division by zero")
    return ((a * c + b * d) / denom, (b * c - a * d) / denom)


def _complex_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """COMPLEX and IM* engineering functions."""
    low, high = _COMPLEX_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error

    if name == "COMPLEX":
        real = _number_argument(children[0], cells, sheet_name, budget)
        if isinstance(real, ErrorValue):
            return real
        imag = _number_argument(children[1], cells, sheet_name, budget)
        if isinstance(imag, ErrorValue):
            return imag
        suffix = "i"
        if len(children) > 2 and children[2].kind != "missing":
            raw = _dereference(_eval(children[2], cells, sheet_name, budget))
            if isinstance(raw, ErrorValue):
                return raw
            if isinstance(raw, (_Range, ArrayValue)):
                return ErrorValue("#VALUE!", "COMPLEX suffix must be a single value")
            if raw is None:
                suffix = "i"
            elif isinstance(raw, str):
                suffix = raw
            else:
                return ErrorValue("#VALUE!", "COMPLEX suffix must be text")
            if suffix not in ("i", "j"):
                return ErrorValue("#VALUE!", "COMPLEX suffix must be i or j")
        return _complex_out(real, imag, suffix)

    if name == "IMPOWER":
        base_value = _eval_value(children[0], cells, sheet_name, budget)
        if isinstance(base_value, ErrorValue):
            return base_value
        base = _parse_complex(base_value)
        if isinstance(base, ErrorValue):
            return base
        power = _number_argument(children[1], cells, sheet_name, budget)
        if isinstance(power, ErrorValue):
            return power
        real, imag, item_suffix = base
        suffix = item_suffix or "i"
        if real == 0.0 and imag == 0.0:
            if power > 0.0:
                return _complex_out(0.0, 0.0, suffix)
            return ErrorValue("#NUM!", "IMPOWER of zero with non-positive power")
        try:
            modulus = math.hypot(real, imag)
            rooted = math.pow(modulus, power)
            angle = math.atan2(imag, real) * power
            return _complex_out(rooted * math.cos(angle), rooted * math.sin(angle), suffix)
        except (OverflowError, ValueError):
            return ErrorValue("#NUM!", "IMPOWER result is outside the supported numeric range")

    items: list[tuple[float, float, str | None]] = []
    # IMSUM / IMPRODUCT accept ranges and arrays (Microsoft multi-inumber form).
    # Other IM* functions stay on the scalar / one-cell boundary.
    if name in {"IMSUM", "IMPRODUCT"}:
        for child in children:
            evaluated = _eval(child, cells, sheet_name, budget)
            if isinstance(evaluated, ErrorValue):
                return evaluated
            for value in _flatten((_dereference(evaluated),)):
                if isinstance(value, ErrorValue):
                    return value
                parsed = _parse_complex(value)
                if isinstance(parsed, ErrorValue):
                    return parsed
                items.append(parsed)
        if not items:
            return ErrorValue("#VALUE!", f"{name} requires at least one complex value")
    else:
        for child in children:
            value = _eval_value(child, cells, sheet_name, budget)
            if isinstance(value, ErrorValue):
                return value
            parsed = _parse_complex(value)
            if isinstance(parsed, ErrorValue):
                return parsed
            items.append(parsed)
    suffix = _resolve_suffix(items)
    if isinstance(suffix, ErrorValue):
        return suffix

    if name == "IMREAL":
        return items[0][0]
    if name == "IMAGINARY":
        return items[0][1]
    if name == "IMABS":
        return _finite_number(math.hypot(items[0][0], items[0][1]))
    if name == "IMARGUMENT":
        real, imag, _ = items[0]
        if real == 0.0 and imag == 0.0:
            return ErrorValue("#DIV/0!", "IMARGUMENT of zero is undefined")
        return _finite_number(math.atan2(imag, real))
    if name == "IMCONJUGATE":
        return _complex_out(items[0][0], -items[0][1], suffix)
    if name == "IMSUM":
        return _complex_out(sum(i[0] for i in items), sum(i[1] for i in items), suffix)
    if name == "IMSUB":
        return _complex_out(items[0][0] - items[1][0], items[0][1] - items[1][1], suffix)
    if name == "IMPRODUCT":
        total_r, total_i = 1.0, 0.0
        for real, imag, _ in items:
            total_r, total_i = total_r * real - total_i * imag, total_r * imag + total_i * real
        return _complex_out(total_r, total_i, suffix)
    if name == "IMDIV":
        divided = _complex_div(items[0][0], items[0][1], items[1][0], items[1][1])
        if isinstance(divided, ErrorValue):
            return divided
        return _complex_out(divided[0], divided[1], suffix)

    real, imag, _ = items[0]
    if name == "IMSQRT":
        if real == 0.0 and imag == 0.0:
            return _complex_out(0.0, 0.0, suffix)
        root = math.sqrt(math.hypot(real, imag))
        theta = math.atan2(imag, real) / 2.0
        return _complex_out(root * math.cos(theta), root * math.sin(theta), suffix)
    if name == "IMEXP":
        scale = math.exp(real)
        return _complex_out(scale * math.cos(imag), scale * math.sin(imag), suffix)
    if name in {"IMLN", "IMLOG10", "IMLOG2"}:
        if real == 0.0 and imag == 0.0:
            return ErrorValue("#NUM!", f"{name} of zero is undefined")
        ln_r = math.log(math.hypot(real, imag))
        theta = math.atan2(imag, real)
        if name == "IMLN":
            return _complex_out(ln_r, theta, suffix)
        base = math.log(10.0) if name == "IMLOG10" else math.log(2.0)
        return _complex_out(ln_r / base, theta / base, suffix)
    if name == "IMSIN":
        return _complex_out(math.sin(real) * math.cosh(imag), math.cos(real) * math.sinh(imag), suffix)
    if name == "IMCOS":
        return _complex_out(math.cos(real) * math.cosh(imag), -math.sin(real) * math.sinh(imag), suffix)
    if name == "IMSINH":
        return _complex_out(math.sinh(real) * math.cos(imag), math.cosh(real) * math.sin(imag), suffix)
    if name == "IMCOSH":
        return _complex_out(math.cosh(real) * math.cos(imag), math.sinh(real) * math.sin(imag), suffix)
    if name == "IMTAN" and abs(imag) >= 1.0 and math.isfinite(2 * real):
        # Scale the double-angle identity by exp(-2|y|). Direct division
        # cancels the small real part and overflows for large |y|.
        q = math.exp(-2 * abs(imag))
        den = 1 + q * q + 2 * q * math.cos(2 * real)
        return _complex_out(
            2 * q * math.sin(2 * real) / den, math.copysign((1 - q * q) / den, imag), suffix
        )
    if name in {"IMTAN", "IMCOT", "IMSEC", "IMCSC"}:
        sin_r, sin_i = math.sin(real) * math.cosh(imag), math.cos(real) * math.sinh(imag)
        cos_r, cos_i = math.cos(real) * math.cosh(imag), -math.sin(real) * math.sinh(imag)
        if name == "IMTAN":
            divided = _complex_div(sin_r, sin_i, cos_r, cos_i)
        elif name == "IMCOT":
            divided = _complex_div(cos_r, cos_i, sin_r, sin_i)
        elif name == "IMSEC":
            divided = _complex_div(1.0, 0.0, cos_r, cos_i)
        else:
            divided = _complex_div(1.0, 0.0, sin_r, sin_i)
        if isinstance(divided, ErrorValue):
            return divided
        return _complex_out(divided[0], divided[1], suffix)
    if name in {"IMSECH", "IMCSCH"}:
        if name == "IMSECH":
            den_r, den_i = math.cosh(real) * math.cos(imag), math.sinh(real) * math.sin(imag)
        else:
            den_r, den_i = math.sinh(real) * math.cos(imag), math.cosh(real) * math.sin(imag)
        divided = _complex_div(1.0, 0.0, den_r, den_i)
        if isinstance(divided, ErrorValue):
            return divided
        return _complex_out(divided[0], divided[1], suffix)
    return ErrorValue("#NAME?", f"unsupported complex function {name}")


# CONVERT: Microsoft unit table. Ratios are independent SI definitions
# (international yard/pound). Temperature uses Kelvin with offsets.
# Prefixes apply only to metric base units (ISU), as Microsoft documents.

_CONVERT_METRIC = frozenset({
    "g", "m", "Pa", "p", "N", "J", "W", "w", "T", "l", "L", "lt",
    "m3", "m^3", "m2", "m^2", "m/s", "m/sec", "bit", "byte",
})
# Unit symbol → (quantity, ratio_to_si). Aliases expand into the same entry.
_CONVERT_UNITS: dict[str, tuple[str, float]] = {}


def _convert_register(symbol: str, quantity: str, ratio: float, *aliases: str) -> None:
    _CONVERT_UNITS[symbol] = (quantity, ratio)
    for alias in aliases:
        _CONVERT_UNITS[alias] = (quantity, ratio)


def _init_convert_units() -> None:
    if _CONVERT_UNITS:
        return
    # Mass → kg
    _convert_register("g", "mass", 0.001)
    _convert_register("sg", "mass", 14.59390294)
    _convert_register("lbm", "mass", 0.45359237)
    _convert_register("u", "mass", 1.66053886e-27)
    _convert_register("ozm", "mass", 0.028349523125)
    _convert_register("grain", "mass", 6.479891e-5)
    _convert_register("cwt", "mass", 45.359237, "shweight")
    _convert_register("uk_cwt", "mass", 50.802345, "lcwt", "hweight")
    _convert_register("stone", "mass", 6.35029318)
    _convert_register("ton", "mass", 907.18474)
    _convert_register("uk_ton", "mass", 1016.0469088, "LTON", "brton")
    # Length → m
    _convert_register("m", "length", 1.0)
    _convert_register("mi", "length", 1609.344)
    _convert_register("Nmi", "length", 1852.0)
    _convert_register("in", "length", 0.0254)
    _convert_register("ft", "length", 0.3048)
    _convert_register("yd", "length", 0.9144)
    _convert_register("ang", "length", 1e-10)
    _convert_register("ell", "length", 1.143)
    _convert_register("ly", "length", 9_460_730_472_580_800.0)
    _convert_register("parsec", "length", 3.0856775814671916e16, "pc")
    _convert_register("Picapt", "length", 0.004233333333333333, "Pica")
    _convert_register("pica", "length", 0.0003527777777777778)
    _convert_register("survey_mi", "length", 1609.3472186944373)
    # Time → s
    _convert_register("yr", "time", 31_557_600.0)
    _convert_register("day", "time", 86_400.0, "d")
    _convert_register("hr", "time", 3600.0)
    _convert_register("mn", "time", 60.0, "min")
    _convert_register("sec", "time", 1.0, "s")
    # Pressure → Pa
    _convert_register("Pa", "pressure", 1.0, "p")
    _convert_register("atm", "pressure", 101_325.0, "at")
    _convert_register("mmHg", "pressure", 133.322)
    _convert_register("psi", "pressure", 6894.757293168361)
    _convert_register("Torr", "pressure", 133.322)
    # Force → N
    _convert_register("N", "force", 1.0)
    _convert_register("dyn", "force", 1e-5, "dy")
    _convert_register("lbf", "force", 4.4482216152605)
    # Energy → J  (thermo cal "c" is case-distinct from Celsius "C")
    _convert_register("J", "energy", 1.0)
    _convert_register("e", "energy", 1e-7)
    _convert_register("c", "energy", 4.184)
    _convert_register("cal", "energy", 4.1868)
    _convert_register("eV", "energy", 1.602176565e-19, "ev")
    _convert_register("HPh", "energy", 2_684_519.538, "hh")
    _convert_register("Wh", "energy", 3600.0, "wh")
    _convert_register("flb", "energy", 1.3558179483314004)
    _convert_register("BTU", "energy", 1055.05585262, "btu")
    # Power → W
    _convert_register("HP", "power", 745.6998715822702, "h")
    _convert_register("PS", "power", 735.49875)
    _convert_register("W", "power", 1.0, "w")
    # Magnetism → T
    _convert_register("T", "magnetism", 1.0)
    _convert_register("ga", "magnetism", 1e-4)
    # Volume → m^3; teaspoon chosen so 3 tsp = 1 tbs exactly
    _convert_register("tbs", "volume", 1.478676478125e-5)
    _convert_register("tsp", "volume", 1.478676478125e-5 / 3.0)
    _convert_register("tspm", "volume", 5e-6)
    _convert_register("oz", "volume", 2.95735295625e-5)
    _convert_register("cup", "volume", 0.0002365882365)
    _convert_register("pt", "volume", 0.000473176473, "us_pt")
    _convert_register("uk_pt", "volume", 0.00056826125)
    _convert_register("qt", "volume", 0.000946352946)
    _convert_register("uk_qt", "volume", 0.0011365225)
    _convert_register("gal", "volume", 0.003785411784)
    _convert_register("uk_gal", "volume", 0.00454609)
    _convert_register("l", "volume", 0.001, "L", "lt")
    _convert_register("ang3", "volume", 1e-30, "ang^3")
    _convert_register("barrel", "volume", 0.158987294928)
    _convert_register("bushel", "volume", 0.03523907016688)
    _convert_register("ft3", "volume", 0.028316846592, "ft^3")
    _convert_register("in3", "volume", 1.6387064e-5, "in^3")
    _convert_register("ly3", "volume", 8.46786664623715e47, "ly^3")
    _convert_register("m3", "volume", 1.0, "m^3")
    _convert_register("mi3", "volume", 4_168_181_825.4405794, "mi^3")
    _convert_register("yd3", "volume", 0.764554857984, "yd^3")
    _convert_register("Nmi3", "volume", 6_352_182_208.0, "Nmi^3")
    _convert_register("Picapt3", "volume", 7.58660370370369e-8, "Picapt^3", "Pica3", "Pica^3")
    _convert_register("GRT", "volume", 2.8316846592, "regton")
    _convert_register("MTON", "volume", 1.13267386368)
    # Area → m^2
    _convert_register("uk_acre", "area", 4046.8564224)
    _convert_register("us_acre", "area", 4046.872609874252)
    _convert_register("ang2", "area", 1e-20, "ang^2")
    _convert_register("ar", "area", 100.0)
    _convert_register("ft2", "area", 0.09290304, "ft^2")
    _convert_register("ha", "area", 10_000.0)
    _convert_register("in2", "area", 0.00064516, "in^2")
    _convert_register("ly2", "area", 8.95054210748189e31, "ly^2")
    _convert_register("m2", "area", 1.0, "m^2")
    _convert_register("Morgen", "area", 2500.0)
    _convert_register("mi2", "area", 2_589_988.110336, "mi^2")
    _convert_register("Nmi2", "area", 3_429_904.0, "Nmi^2")
    _convert_register("Picapt2", "area", 1.7921111111111e-5, "Pica2", "Pica^2", "Picapt^2")
    _convert_register("yd2", "area", 0.83612736, "yd^2")
    # Information → bit
    _convert_register("bit", "information", 1.0)
    _convert_register("byte", "information", 8.0)
    # Speed → m/s
    _convert_register("admkn", "speed", 0.514773333)
    _convert_register("kn", "speed", 0.514444444444444)
    _convert_register("m/h", "speed", 1.0 / 3600.0, "m/hr")
    _convert_register("m/s", "speed", 1.0, "m/sec")
    _convert_register("mph", "speed", 0.44704)
    # Temperature markers (ratio unused; Kelvin path below)
    for symbol in ("C", "cel", "F", "fah", "K", "kel", "Rank", "Reau"):
        _CONVERT_UNITS[symbol] = ("temperature", 0.0)


_CONVERT_PREFIXES = {
    "Y": 1e24, "Z": 1e21, "E": 1e18, "P": 1e15, "T": 1e12, "G": 1e9,
    "M": 1e6, "k": 1e3, "h": 1e2, "da": 1e1, "e": 1e1, "d": 1e-1,
    "c": 1e-2, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15,
    "a": 1e-18, "z": 1e-21, "y": 1e-24,
}
_CONVERT_BINARY_PREFIXES = {
    "Yi": 2.0 ** 80, "Zi": 2.0 ** 70, "Ei": 2.0 ** 60, "Pi": 2.0 ** 50,
    "Ti": 2.0 ** 40, "Gi": 2.0 ** 30, "Mi": 2.0 ** 20, "ki": 2.0 ** 10,
}


def _convert_lookup(unit: str) -> tuple[str, float, float] | ErrorValue:
    """Return (quantity, si_ratio, prefix_multiplier) for a unit token."""
    _init_convert_units()
    if unit in _CONVERT_UNITS:
        quantity, ratio = _CONVERT_UNITS[unit]
        return (quantity, ratio, 1.0)
    # Binary prefixes first (Yi before Y).
    for prefix, multiplier in _CONVERT_BINARY_PREFIXES.items():
        if unit.startswith(prefix):
            base = unit[len(prefix):]
            if base not in _CONVERT_UNITS:
                return ErrorValue("#N/A", "CONVERT unit is not recognized")
            quantity, ratio = _CONVERT_UNITS[base]
            if quantity != "information":
                return ErrorValue("#N/A", "CONVERT binary prefixes require information units")
            return (quantity, ratio, multiplier)
    # Longest textual metric prefix first ("da" before "d").
    for prefix in ("da", "Y", "Z", "E", "P", "T", "G", "M", "k", "h", "e", "d", "c", "m", "u", "n", "p", "f", "a", "z", "y"):
        if not unit.startswith(prefix):
            continue
        base = unit[len(prefix):]
        if base not in _CONVERT_UNITS:
            continue
        quantity, ratio = _CONVERT_UNITS[base]
        # Microsoft: prefixes attach to metric bases.
        if base not in _CONVERT_METRIC and base not in {"g", "m", "l", "L", "lt", "Pa", "p", "N", "J", "W", "w", "T", "m3", "m^3", "m2", "m^2", "m/s", "m/sec", "bit", "byte"}:
            # Allow prefix on gram/meter/liter and other metric symbols above.
            if base not in {"g", "m", "ang", "l", "L", "lt"} and not base.startswith(("m", "l", "L", "P", "N", "J", "W", "T", "a")):
                # Keep lean: only bases Excel documents as metric-prefixable.
                if base not in _CONVERT_METRIC:
                    return ErrorValue("#N/A", "CONVERT prefix is not supported on this unit")
        return (quantity, ratio, _CONVERT_PREFIXES[prefix])
    return ErrorValue("#N/A", "CONVERT unit is not recognized")


def _to_kelvin(value: float, unit: str) -> float | ErrorValue:
    if unit in ("C", "cel"):
        return value + 273.15
    if unit in ("F", "fah"):
        return (value + 459.67) * (5.0 / 9.0)
    if unit in ("K", "kel"):
        return value
    if unit == "Rank":
        return value * (5.0 / 9.0)
    if unit == "Reau":
        return value * 1.25 + 273.15
    return ErrorValue("#N/A", "CONVERT temperature unit is not recognized")


def _from_kelvin(value: float, unit: str) -> float | ErrorValue:
    if unit in ("C", "cel"):
        return value - 273.15
    if unit in ("F", "fah"):
        return value * (9.0 / 5.0) - 459.67
    if unit in ("K", "kel"):
        return value
    if unit == "Rank":
        return value * (9.0 / 5.0)
    if unit == "Reau":
        return (value - 273.15) / 1.25
    return ErrorValue("#N/A", "CONVERT temperature unit is not recognized")


def _convert_unit_text(value: object) -> str | ErrorValue:
    if isinstance(value, ErrorValue):
        return value
    if isinstance(value, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", "CONVERT unit must be a single value")
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return ErrorValue("#VALUE!", "CONVERT unit must be text")


def _convert_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """CONVERT: Microsoft measurement-system conversion with prefixes."""
    del name
    arity_error = _arity_range("CONVERT", 3, 3, len(children))
    if arity_error is not None:
        return arity_error
    number = _number_argument(children[0], cells, sheet_name, budget)
    if isinstance(number, ErrorValue):
        return number
    from_raw = _eval_value(children[1], cells, sheet_name, budget)
    if isinstance(from_raw, ErrorValue):
        return from_raw
    to_raw = _eval_value(children[2], cells, sheet_name, budget)
    if isinstance(to_raw, ErrorValue):
        return to_raw
    from_unit = _convert_unit_text(from_raw)
    if isinstance(from_unit, ErrorValue):
        return from_unit
    to_unit = _convert_unit_text(to_raw)
    if isinstance(to_unit, ErrorValue):
        return to_unit
    _init_convert_units()
    # Temperature path (no metric prefixes on C/F/K/Rank/Reau).
    if from_unit in _CONVERT_UNITS and _CONVERT_UNITS[from_unit][0] == "temperature":
        if to_unit not in _CONVERT_UNITS or _CONVERT_UNITS[to_unit][0] != "temperature":
            return ErrorValue("#N/A", "CONVERT units are in different groups")
        kelvin = _to_kelvin(number, from_unit)
        if isinstance(kelvin, ErrorValue):
            return kelvin
        result = _from_kelvin(kelvin, to_unit)
        if isinstance(result, ErrorValue):
            return result
        return _finite_number(result)
    source = _convert_lookup(from_unit)
    if isinstance(source, ErrorValue):
        return source
    target = _convert_lookup(to_unit)
    if isinstance(target, ErrorValue):
        return target
    if source[0] != target[0]:
        return ErrorValue("#N/A", "CONVERT units are in different groups")
    if source[0] == "temperature":
        return ErrorValue("#N/A", "CONVERT temperature units do not take prefixes")
    value = number * source[1] * source[2] / (target[1] * target[2])
    return _finite_number(value)

def _collect_numbers(
    child: _Node,
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
    numbers: list[float],
) -> ErrorValue | None:
    """Append the numbers an aggregate reads from one argument.

    Typed directly, numbers, logical values and plain numeric text count and
    other text is #VALUE!. Inside a reference or array only numbers count. An
    error value anywhere is returned, the first one in reading order.
    """
    evaluated = _eval(child, cells, sheet_name, budget)
    referenced = _keeps_reference(child, evaluated)
    for value in _flatten((_dereference(evaluated),)):
        if isinstance(value, ErrorValue):
            return value
        if isinstance(value, bool):
            if not referenced:
                numbers.append(1.0 if value else 0.0)
        elif isinstance(value, (int, float)):
            number = _binary64(value)
            if isinstance(number, ErrorValue):
                return number
            numbers.append(number)
        elif isinstance(value, str) and not referenced:
            number = _plain_number_text(value)
            if number is None:
                return ErrorValue("#VALUE!", f"{value!r} is not numeric")
            numbers.append(number)
    return None


def _sorted_median(ordered: list[float]) -> float:
    """The median of numbers already sorted in ascending order."""
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[middle]
    low, high = ordered[middle - 1], ordered[middle]
    total = low + high
    return total / 2 if math.isfinite(total) else low / 2 + high / 2


def _first_mode(numbers: list[float]) -> float | None:
    """The most frequent number; among equals, the one that appears first."""
    seen: dict[float, list[int]] = {}
    for index, number in enumerate(numbers):
        entry = seen.setdefault(number, [0, index])
        entry[0] += 1
    best: list[int] | None = None
    for entry in seen.values():
        if entry[0] > 1 and (best is None or entry[0] > best[0]):
            best = entry
    return None if best is None else numbers[best[1]]


def _aggregate_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """PRODUCT, SUMSQ, MEDIAN, MODE*, STDEV*/VAR* aliases, DEVSQ, means, SKEW*, KURT."""
    arity_error = _arity_range(name, 1, _AGGREGATE_FUNCTIONS[name], len(children))
    if arity_error is not None:
        return arity_error
    numbers: list[float] = []
    for child in children:
        error = _collect_numbers(child, cells, sheet_name, budget, numbers)
        if error is not None:
            return error
    if name == "PRODUCT":
        if not numbers:
            return 0.0
        product = 1.0
        for number in numbers:
            product *= number
        return _finite_number(product)
    if name == "SUMSQ":
        total = 0.0
        for number in numbers:
            total += number * number
        return _finite_number(total)
    if name == "MEDIAN":
        if not numbers:
            return ErrorValue("#NUM!", "MEDIAN has no numbers")
        return _finite_number(_sorted_median(sorted(numbers)))
    if name in {"MODE.SNGL", "MODE"}:
        mode = _first_mode(numbers)
        if mode is None:
            return ErrorValue("#N/A", f"{name} found no repeated number")
        return _finite_number(mode)
    if name == "DEVSQ":
        if not numbers:
            return ErrorValue("#NUM!", "DEVSQ has no numbers")
        mean = sum(numbers) / len(numbers)
        # delta * delta (not ** 2): same overflow → #NUM! path as _variance_or_stdev / Rust.
        squares = 0.0
        for number in numbers:
            delta = number - mean
            squares += delta * delta
        return _finite_number(squares)
    if name == "AVEDEV":
        if not numbers:
            return ErrorValue("#NUM!", "AVEDEV has no numbers")
        mean = sum(numbers) / len(numbers)
        return _finite_number(sum(abs(number - mean) for number in numbers) / len(numbers))
    if name == "GEOMEAN":
        if not numbers or any(number <= 0 for number in numbers):
            return ErrorValue("#NUM!", "GEOMEAN requires positive numbers")
        return _finite_number(
            math.exp(sum(math.log(number) for number in numbers) / len(numbers))
        )
    if name == "HARMEAN":
        if not numbers or any(number <= 0 for number in numbers):
            return ErrorValue("#NUM!", "HARMEAN requires positive numbers")
        return _finite_number(len(numbers) / sum(1.0 / number for number in numbers))
    if name in {"SKEW", "SKEW.P"}:
        count = len(numbers)
        if count < 3:
            return ErrorValue("#DIV/0!", f"{name} needs more numbers")
        mean = sum(numbers) / count
        # delta * delta (not ** 2): same overflow → #NUM! path as _variance_or_stdev / DEVSQ / Rust.
        squares = 0.0
        for number in numbers:
            delta = number - mean
            squares += delta * delta
        if name == "SKEW":
            sample_var = squares / (count - 1)
            if sample_var <= 0:
                return ErrorValue("#DIV/0!", "SKEW requires positive variance")
            stdev = math.sqrt(sample_var)
            cubed = sum(((number - mean) / stdev) ** 3 for number in numbers)
            return _finite_number(count / ((count - 1) * (count - 2)) * cubed)
        pop_var = squares / count
        if pop_var <= 0:
            return ErrorValue("#DIV/0!", "SKEW.P requires positive variance")
        stdev = math.sqrt(pop_var)
        cubed = sum(((number - mean) / stdev) ** 3 for number in numbers)
        return _finite_number(cubed / count)
    if name == "KURT":
        count = len(numbers)
        if count < 4:
            return ErrorValue("#DIV/0!", "KURT needs at least four numbers")
        mean = sum(numbers) / count
        # delta * delta (not ** 2): same overflow → #NUM! path as _variance_or_stdev / DEVSQ / Rust.
        squares = 0.0
        for number in numbers:
            delta = number - mean
            squares += delta * delta
        sample_var = squares / (count - 1)
        if sample_var <= 0:
            return ErrorValue("#DIV/0!", "KURT requires positive variance")
        stdev = math.sqrt(sample_var)
        fourth = sum(((number - mean) / stdev) ** 4 for number in numbers)
        # Excel excess kurtosis (Microsoft KURT page).
        kurtosis = (
            count * (count + 1) / ((count - 1) * (count - 2) * (count - 3)) * fourth
            - 3.0 * (count - 1) ** 2 / ((count - 2) * (count - 3))
        )
        return _finite_number(kurtosis)
    return _variance_or_stdev(
        numbers,
        sample=name in {"STDEV.S", "VAR.S", "STDEV", "VAR"},
        as_stdev=name.startswith("STDEV"),
        empty_error=ErrorValue("#DIV/0!", f"{name} needs more numbers"),
    )


def _order_statistic_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """LARGE and SMALL: the k-th largest or smallest number."""
    arity_error = _arity_range(name, 2, 2, len(children))
    if arity_error is not None:
        return arity_error
    numbers: list[float] = []
    error = _collect_numbers(children[0], cells, sheet_name, budget, numbers)
    if error is not None:
        return error
    position = _number_argument(children[1], cells, sheet_name, budget)
    if isinstance(position, ErrorValue):
        return position
    if position != math.floor(position) or position < 1 or position > len(numbers):
        return ErrorValue("#NUM!", f"{name} position is outside the data")
    numbers.sort()
    index = int(position)
    return _finite_number(numbers[len(numbers) - index] if name == "LARGE" else numbers[index - 1])


def _rank_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """RANK.EQ, RANK and RANK.AVG over a reference or array of numbers."""
    arity_error = _arity_range(name, 2, 3, len(children))
    if arity_error is not None:
        return arity_error
    number = _number_argument(children[0], cells, sheet_name, budget)
    if isinstance(number, ErrorValue):
        return number
    evaluated = _eval(children[1], cells, sheet_name, budget)
    if isinstance(evaluated, ErrorValue):
        return evaluated
    if not _keeps_reference(children[1], evaluated):
        return ErrorValue("#VALUE!", f"{name} needs a reference or array of numbers")
    numbers: list[float] = []
    for value in _flatten((_dereference(evaluated),)):
        if isinstance(value, ErrorValue):
            return value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            listed = _binary64(value)
            if isinstance(listed, ErrorValue):
                return listed
            numbers.append(listed)
    ascending = False
    if len(children) == 3:
        order = _number_argument(children[2], cells, sheet_name, budget)
        if isinstance(order, ErrorValue):
            return order
        ascending = order != 0
    if number not in numbers:
        return ErrorValue("#N/A", f"{name} number is not in the list")
    ahead = 0
    ties = 0
    for listed in numbers:
        if listed == number:
            ties += 1
        elif (listed < number) if ascending else (listed > number):
            ahead += 1
    if name == "RANK.AVG" and ties > 1:
        # Average of the RANK.EQ ranks that the tied values share.
        return float(ahead + 1) + (ties - 1) / 2.0
    return float(ahead + 1)


def _averagea_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """AVERAGEA: like AVERAGE, but logical values and text in a reference count."""
    arity_error = _arity_range("AVERAGEA", 1, 255, len(children))
    if arity_error is not None:
        return arity_error
    numbers: list[float] = []
    for child in children:
        error = _collect_a_numbers(child, cells, sheet_name, budget, numbers)
        if error is not None:
            return error
    if not numbers:
        return ErrorValue("#DIV/0!", "AVERAGEA has no values")
    return _finite_number(sum(numbers) / len(numbers))


def _collect_a_numbers(
    child: _Node,
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
    numbers: list[float],
) -> ErrorValue | None:
    """A-family collector: numbers and logicals count; text in a reference counts as 0.

    Microsoft's AVERAGEA, MAXA, MINA, STDEVA, STDEVPA, VARA and VARPA pages say
    "Arguments that contain text evaluate as 0"; Excel for Mac 16.118 returned
    that for references holding text (2026-12-20). Blank cells stay ignored.
    """
    evaluated = _eval(child, cells, sheet_name, budget)
    referenced = _keeps_reference(child, evaluated)
    for value in _flatten((_dereference(evaluated),)):
        if isinstance(value, ErrorValue):
            return value
        if value is None:
            continue
        if isinstance(value, bool):
            numbers.append(1.0 if value else 0.0)
        elif isinstance(value, str):
            if referenced:
                numbers.append(0.0)
                continue
            parsed = _plain_number_text(value)
            if parsed is None:
                return ErrorValue("#VALUE!", f"{value!r} is not numeric")
            numbers.append(parsed)
        else:
            converted = _binary64(value)
            if isinstance(converted, ErrorValue):
                return converted
            numbers.append(converted)
    return None


def _a_aggregate_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """MAXA, MINA, STDEVA, STDEVPA, VARA and VARPA."""
    arity_error = _arity_range(name, 1, 255, len(children))
    if arity_error is not None:
        return arity_error
    numbers: list[float] = []
    for child in children:
        error = _collect_a_numbers(child, cells, sheet_name, budget, numbers)
        if error is not None:
            return error
    if name in {"MAXA", "MINA"}:
        if not numbers:
            return 0.0
        return _finite_number(max(numbers) if name == "MAXA" else min(numbers))
    return _variance_or_stdev(
        numbers,
        sample=name in {"STDEVA", "VARA"},
        as_stdev=name.startswith("STDEV"),
        empty_error=ErrorValue("#DIV/0!", f"{name} needs more numbers"),
    )


def _prob_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """PROB: sum of probabilities for x values between the given limits."""
    arity_error = _arity_range("PROB", 3, 4, len(children))
    if arity_error is not None:
        return arity_error
    xs: list[float] = []
    probs: list[float] = []
    error = _collect_numbers(children[0], cells, sheet_name, budget, xs)
    if error is not None:
        return error
    error = _collect_numbers(children[1], cells, sheet_name, budget, probs)
    if error is not None:
        return error
    if len(xs) != len(probs):
        return ErrorValue("#N/A", "PROB ranges must have the same length")
    # Excel for Mac 16.118 returns PROB(...,2) = 0.1 for the probabilities
    # 1.5, 0.3, 0.1, -0.9 (observed 2026-12-20): it does not reject a single
    # probability outside (0, 1] as long as the probabilities total 1.
    total_prob = sum(probs)
    if abs(total_prob - 1.0) > 1.0e-9:
        return ErrorValue("#NUM!", "PROB probabilities must sum to 1")
    lower = _number_argument(children[2], cells, sheet_name, budget)
    if isinstance(lower, ErrorValue):
        return lower
    upper = lower
    if len(children) == 4:
        upper = _number_argument(children[3], cells, sheet_name, budget)
        if isinstance(upper, ErrorValue):
            return upper
    low, high = (lower, upper) if lower <= upper else (upper, lower)
    return _finite_number(
        sum(prob for x, prob in zip(xs, probs) if low <= x <= high)
    )


def _frequency_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """FREQUENCY: vertical counts of data_array values in bins_array intervals."""
    arity_error = _arity_range("FREQUENCY", 2, 2, len(children))
    if arity_error is not None:
        return arity_error
    data: list[float] = []
    bins: list[float] = []
    error = _collect_numbers(children[0], cells, sheet_name, budget, data)
    if error is not None:
        return error
    error = _collect_numbers(children[1], cells, sheet_name, budget, bins)
    if error is not None:
        return error
    if not bins:
        return _formula_array_result(((float(len(data)),),))
    ordered = sorted(bins)
    counts = [0.0] * (len(ordered) + 1)
    for value in data:
        placed = False
        for index, edge in enumerate(ordered):
            if value <= edge:
                counts[index] += 1.0
                placed = True
                break
        if not placed:
            counts[-1] += 1.0
    return _formula_array_result(tuple((count,) for count in counts))


def _value_matrix(value: object) -> list[list[object]]:
    """The rows of a range, an array, or a single value as one cell."""
    value = _dereference(value)
    if isinstance(value, _Range):
        return [
            list(value.values[row * value.columns:(row + 1) * value.columns])
            for row in range(value.rows)
        ]
    if isinstance(value, ArrayValue):
        return [list(row) for row in value.rows]
    return [[value]]


def _sumproduct_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """SUMPRODUCT: the sum of the products of corresponding entries."""
    arity_error = _arity_range("SUMPRODUCT", 1, 255, len(children))
    if arity_error is not None:
        return arity_error
    arrays = [_value_matrix(_eval(child, cells, sheet_name, budget)) for child in children]
    rows = len(arrays[0])
    columns = len(arrays[0][0]) if rows else 0
    for array in arrays:
        if len(array) != rows or any(len(row) != columns for row in array):
            return ErrorValue("#VALUE!", "SUMPRODUCT arrays must have the same dimensions")
    for array in arrays:
        for row in array:
            for value in row:
                if isinstance(value, ErrorValue):
                    return value
    total = 0.0
    for row in range(rows):
        for column in range(columns):
            product = 1.0
            for array in arrays:
                value = array[row][column]
                # An entry that is not a number counts as zero.
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    number = _binary64(value)
                    if isinstance(number, ErrorValue):
                        return number
                    product *= number
                else:
                    product *= 0.0
            total += product
    return _finite_number(total)

def _numeric_series(
    child: _Node,
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> list[float] | ErrorValue:
    """Every entry of an XNPV or XIRR series, which must all be numbers."""
    numbers: list[float] = []
    for value in _flatten((_dereference(_eval(child, cells, sheet_name, budget)),)):
        if isinstance(value, ErrorValue):
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return ErrorValue("#VALUE!", "every value and date must be a number")
        number = _binary64(value)
        if isinstance(number, ErrorValue):
            return number
        numbers.append(number)
    return numbers


def _cash_flows(
    child: _Node,
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> list[float] | ErrorValue:
    """The numbers a periodic cash-flow function reads from one argument.

    The aggregate rule applies: typed directly, numbers, logical values and
    plain numeric text count; inside a reference or array only numbers count.
    """
    numbers: list[float] = []
    error = _collect_numbers(child, cells, sheet_name, budget, numbers)
    return numbers if error is None else error


def _has_both_signs(flows: list[float]) -> bool:
    """Whether the flows hold at least one positive and one negative number."""
    return any(flow > 0.0 for flow in flows) and any(flow < 0.0 for flow in flows)


def _schedule_years(values: list[float], dates: list[float]) -> list[float] | ErrorValue:
    """The time of each dated flow in 365-day years after the first date.

    Dates are truncated to whole days. A date outside the serial range is
    #VALUE!; a different number of values and dates, or a date before the
    first one, is #NUM!.
    """
    days: list[float] = []
    for serial in dates:
        day = float(math.trunc(serial))
        if not 0.0 <= day <= _MAX_EXCEL_DATE_SERIAL:
            return ErrorValue("#VALUE!", "date is outside the supported serial range")
        days.append(day)
    if len(values) != len(days):
        return ErrorValue("#NUM!", "values and dates differ in count")
    first = days[0]
    if any(day < first for day in days):
        return ErrorValue("#NUM!", "a date precedes the first date")
    return [(day - first) / 365.0 for day in days]


_NO_RATE = ErrorValue("#NUM!", "the rate calculation did not find a result")


def _newton_step(rate: float, value: float, slope: float) -> float | ErrorValue:
    """The next Newton estimate of a rate from the equation's value and slope."""
    if not math.isfinite(value) or not math.isfinite(slope) or slope == 0.0:
        return _NO_RATE
    following = rate - value / slope
    return following if math.isfinite(following) else _NO_RATE


def _real_power(base: float, exponent: float) -> float:
    """A positive base raised to a power; a result too large is infinite."""
    try:
        return math.pow(base, exponent)
    except OverflowError:
        return math.inf


def _periodic_rate_step(rate: float, flows: list[float]) -> float | ErrorValue:
    """Newton step for IRR: the flows are one period apart and the first is now."""
    base = 1.0 + rate
    discount = 1.0
    value = 0.0
    slope = 0.0
    for index, flow in enumerate(flows):
        if discount == 0.0:
            return _NO_RATE
        term = flow / discount
        value += term
        slope -= index * term / base
        discount *= base
    return _newton_step(rate, value, slope)


def _dated_rate_step(rate: float, flows: list[float], years: list[float]) -> float | ErrorValue:
    """Newton step for XIRR: each flow is discounted over its 365-day years."""
    base = 1.0 + rate
    value = 0.0
    slope = 0.0
    for flow, year in zip(flows, years, strict=True):
        discount = _real_power(base, year)
        if discount == 0.0:
            return _NO_RATE
        term = flow / discount
        value += term
        slope -= year * term / base
    return _newton_step(rate, value, slope)


def _annuity_value_slope(rate: float, terms: tuple[float, ...]) -> tuple[float, float] | None:
    """Value and slope of pv*(1+r)^n + pmt*(1+r*type)*((1+r)^n-1)/r + fv at a
    rate; None when either is not finite."""
    nper, payment, present, future, due = terms
    if rate == 0.0:
        value = present + payment * nper + future
        slope = present * nper + payment * (due * nper + nper * (nper - 1.0) / 2.0)
    else:
        exponent = nper * math.log1p(rate)
        try:
            growth = math.exp(exponent)
            growth_less_one = math.expm1(exponent)
        except OverflowError:
            return None
        growth_slope = nper * growth / (1.0 + rate)
        annuity = growth_less_one / rate
        annuity_slope = (growth_slope - annuity) / rate
        timing = 1.0 + rate * due
        value = present * growth + payment * timing * annuity + future
        slope = present * growth_slope + payment * (due * annuity + timing * annuity_slope)
    if not math.isfinite(value) or not math.isfinite(slope):
        return None
    return value, slope


def _annuity_rate_step(rate: float, terms: tuple[float, ...]) -> float | ErrorValue:
    """Newton step for RATE on pv*(1+r)^n + pmt*(1+r*type)*((1+r)^n-1)/r + fv = 0."""
    value_slope = _annuity_value_slope(rate, terms)
    if value_slope is None:
        return _NO_RATE
    return _newton_step(rate, *value_slope)


def _bracketed_rate(
    guess: float,
    tolerance: float,
    tries: int,
    value_slope: Callable[[float], tuple[float, float] | None],
) -> float | ErrorValue:
    """A safeguarded search for RATE when Newton's method from the guess fails.

    Rates are tried outward from the guess on both sides, at steps that double
    from 0.001 in ln(1 + rate), so every rate stays above -100 percent and the
    sign change nearest the guess brackets a root. Newton's method then runs
    inside that bracket, and a step that would leave it bisects instead. The
    rate is returned when a step moves it by no more than `tolerance`. Each
    doubling and each step inside the bracket counts as one of `tries`; no
    bracket, or no result within `tries`, is #NUM!. Same search as
    bracketed_rate in the Rust engine.
    """
    if not guess > -1.0:
        return _NO_RATE
    origin = math.log1p(guess)
    first = value_slope(guess)
    if first is None:
        return _NO_RATE
    if first[0] == 0.0:
        return _finite_number(guess)
    sides = [(guess, first[0]), (guess, first[0])]
    open_sides = [True, True]
    bracket: tuple[float, float, float] | None = None
    used = 0
    while used < tries and bracket is None and any(open_sides):
        width = 0.001 * float(1 << used)
        used += 1
        for side, direction in enumerate((1.0, -1.0)):
            if not open_sides[side]:
                continue
            try:
                rate = math.expm1(origin + direction * width)
            except OverflowError:
                rate = math.inf
            point = value_slope(rate) if -1.0 < rate < math.inf else None
            if point is None:
                open_sides[side] = False
                continue
            if point[0] == 0.0:
                return _finite_number(rate)
            previous_rate, previous_value = sides[side]
            if (point[0] < 0.0) != (previous_value < 0.0):
                bracket = (previous_rate, rate, previous_value)
                break
            sides[side] = (rate, point[0])
    if bracket is None:
        return _NO_RATE
    low, high, low_value = bracket
    if low > high:
        low, high = high, low
        low_value = -low_value
    rate = 0.5 * (low + high)
    for _ in range(tries - used):
        point = value_slope(rate)
        if point is None:
            return _NO_RATE
        value, slope = point
        if value == 0.0:
            return _finite_number(rate)
        if (value < 0.0) == (low_value < 0.0):
            low = rate
        else:
            high = rate
        following = rate - value / slope if slope != 0.0 else math.nan
        if not low < following < high:
            following = 0.5 * (low + high)
        if abs(following - rate) <= tolerance:
            return _finite_number(following)
        rate = following
    return _NO_RATE


def _solve_rate(
    guess: float,
    tolerance: float,
    tries: int,
    step: Callable[[float], float | ErrorValue],
) -> float | ErrorValue:
    """Newton's method on the rate, starting from `guess`.

    The rate is returned when a Newton step moves it by no more than
    `tolerance`. A step that would put the rate at or below -100 percent moves
    it halfway to -100 percent instead, and counts as a try. `tries` tries
    without a result is #NUM!, as is a guess at or below -100 percent.
    """
    rate = guess
    for _ in range(tries):
        if rate <= -1.0:
            return _NO_RATE
        following = step(rate)
        if isinstance(following, ErrorValue):
            return following
        if following <= -1.0:
            rate = (rate - 1.0) / 2.0
        elif abs(following - rate) <= tolerance:
            return _finite_number(following)
        else:
            rate = following
    return _NO_RATE


def _rate_terms(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> list[float] | ErrorValue:
    """The six RATE arguments as numbers: nper, pmt, pv, fv, type and guess."""
    future_given = len(children) > 3 and children[3].kind != "missing"
    values: list[object] = []
    for index, child in enumerate(children):
        # An empty fv or type counts as zero, and so does an empty pmt when fv
        # is given. Any other empty argument is #VALUE!.
        may_be_empty = index in (3, 4) or (index == 1 and future_given)
        if may_be_empty and child.kind == "missing":
            values.append(0.0)
        else:
            values.append(_dereference(_eval(child, cells, sheet_name, budget)))
    if any(isinstance(value, (_Range, ArrayValue)) for value in values):
        return ErrorValue("#VALUE!", "argument must be a single value")
    for value in values:
        if isinstance(value, ErrorValue):
            return value
    terms = [0.0, 0.0, 0.0, 0.0, 0.0, 0.1]
    for index, value in enumerate(values):
        number = _binary64(value)
        if isinstance(number, ErrorValue):
            return number
        terms[index] = number
    return terms


_CASH_FLOW_ARITY = {
    "NPV": (2, 255),
    "IRR": (1, 2),
    "XNPV": (3, 3),
    "XIRR": (2, 3),
    "RATE": (3, 6),
    "MIRR": (3, 3),
}


def _cash_flow_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """NPV, IRR, XNPV, XIRR, RATE and MIRR."""
    low, high = _CASH_FLOW_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error
    if name == "RATE":
        terms = _rate_terms(children, cells, sheet_name, budget)
        if isinstance(terms, ErrorValue):
            return terms
        nper, due, guess = terms[0], terms[4], terms[5]
        if nper <= 0.0:
            return ErrorValue("#NUM!", "RATE needs a positive number of periods")
        if due not in (0.0, 1.0):
            return ErrorValue("#NUM!", "type must be 0 or 1 in this evaluator")
        annuity = tuple(terms[:5])
        found = _solve_rate(guess, 1e-7, 20, lambda rate: _annuity_rate_step(rate, annuity))
        if isinstance(found, ErrorValue):
            # Excel for Mac 16.118 finds RATE(360,-1798.65,300000) near 0.005
            # (ROUND(...*12,4) = 0.06, observed 2026-12-20) where 20 Newton steps
            # from 0.1 do not settle, so a failed Newton search falls back to a
            # bracketed search.
            found = _bracketed_rate(
                guess, 1e-7, 20, lambda rate: _annuity_value_slope(rate, annuity)
            )
        # The annuity equation can hold at -100 percent itself, which is not a
        # rate RATE returns. A search that settles within the accuracy of that
        # boundary has found it, not a rate above it.
        if not isinstance(found, ErrorValue) and found + 1.0 <= 1e-7:
            return _NO_RATE
        return found

    arguments: list[list[float] | float] = []
    for index, child in enumerate(children):
        series = (name in {"IRR", "MIRR"} and index == 0) or (name == "NPV" and index > 0)
        dated = (name == "XNPV" and index in (1, 2)) or (name == "XIRR" and index in (0, 1))
        if series:
            argument: list[float] | float | ErrorValue = _cash_flows(
                child, cells, sheet_name, budget
            )
        elif dated:
            argument = _numeric_series(child, cells, sheet_name, budget)
        else:
            argument = _number_argument(child, cells, sheet_name, budget)
        if isinstance(argument, ErrorValue):
            return argument
        arguments.append(argument)

    if name == "NPV":
        base = 1.0 + arguments[0]
        if base == 0.0:
            return ErrorValue("#DIV/0!", "NPV rate of -100% divides by zero")
        discount = 1.0
        total = 0.0
        for flows in arguments[1:]:
            for flow in flows:
                discount *= base
                if discount == 0.0:
                    return ErrorValue("#NUM!", "discount factor is outside the supported range")
                total += flow / discount
        return _finite_number(total)
    if name == "IRR":
        flows = arguments[0]
        guess = arguments[1] if len(arguments) == 2 else 0.1
        if not _has_both_signs(flows):
            return ErrorValue("#NUM!", "IRR needs a positive and a negative value")
        return _solve_rate(guess, 1e-7, 20, lambda rate: _periodic_rate_step(rate, flows))
    if name == "XNPV":
        rate, flows, dates = arguments
        years = _schedule_years(flows, dates)
        if isinstance(years, ErrorValue):
            return years
        if rate <= -1.0:
            return ErrorValue("#NUM!", "XNPV rate must be above -100%")
        base = 1.0 + rate
        total = 0.0
        for flow, year in zip(flows, years, strict=True):
            discount = _real_power(base, year)
            if discount == 0.0:
                return ErrorValue("#NUM!", "discount factor is outside the supported range")
            total += flow / discount
        return _finite_number(total)
    if name == "XIRR":
        flows, dates = arguments[0], arguments[1]
        guess = arguments[2] if len(arguments) == 3 else 0.1
        years = _schedule_years(flows, dates)
        if isinstance(years, ErrorValue):
            return years
        if not _has_both_signs(flows):
            return ErrorValue("#NUM!", "XIRR needs a positive and a negative value")
        return _solve_rate(guess, 1e-8, 100, lambda rate: _dated_rate_step(rate, flows, years))

    flows, finance, reinvest = arguments
    if finance <= -1.0 or reinvest <= -1.0:
        return ErrorValue("#NUM!", "MIRR rates must be above -100%")
    if not _has_both_signs(flows):
        return ErrorValue("#DIV/0!", "MIRR needs a positive and a negative value")
    finance_base = 1.0 + finance
    reinvest_base = 1.0 + reinvest
    discount = 1.0
    cost = 0.0
    income = 0.0
    for flow in flows:
        income = income * reinvest_base + max(flow, 0.0)
        if flow < 0.0:
            if discount == 0.0:
                return ErrorValue("#NUM!", "discount factor is outside the supported range")
            cost += flow / discount
        discount *= finance_base
    if cost == 0.0 or not math.isfinite(cost) or not math.isfinite(income):
        return ErrorValue("#NUM!", "MIRR is outside the supported numeric range")
    return _finite_number(_real_power(-income / cost, 1.0 / (len(flows) - 1)) - 1.0)


def _blank_to_zero(value: Scalar) -> Scalar:
    """Blank cells become 0 in TOCOL/TOROW/HSTACK/VSTACK (Microsoft pages)."""
    return 0.0 if value is None else value


def _is_blank_cell(value: Scalar) -> bool:
    return value is None


def _is_error_cell(value: Scalar) -> bool:
    return isinstance(value, ErrorValue)


def _array_shaping_count(
    value: object,
    *,
    name: str,
    label: str,
) -> int | None | ErrorValue:
    """Optional TAKE/DROP/EXPAND count: omitted → None; blank cell → 0."""
    if value is _OPTIONAL_OMITTED:
        return None
    if isinstance(value, ErrorValue):
        return value
    if isinstance(value, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", f"{name} {label} must be scalar")
    if value is None:
        return 0
    number = _binary64(value)
    if isinstance(number, ErrorValue):
        return number
    if not math.isfinite(number):
        return ErrorValue("#NUM!", f"{name} {label} must be finite")
    return int(math.trunc(number))


def _resolve_axis_index(index: int, length: int, *, name: str) -> int | ErrorValue:
    """1-based index; negatives count from the end (CHOOSECOLS/CHOOSEROWS)."""
    if index == 0 or abs(index) > length:
        return ErrorValue("#VALUE!", f"{name} index is outside the array")
    return index - 1 if index > 0 else length + index


def _take_drop_slice(
    matrix: tuple[tuple[Scalar, ...], ...],
    rows: int | None,
    columns: int | None,
    *,
    name: str,
    dropping: bool,
) -> ArrayValue | ErrorValue:
    """Shared TAKE/DROP axis slicing. Empty result is #CALC!."""
    height = len(matrix)
    width = len(matrix[0])
    if rows is None and columns is None:
        return ErrorValue("#VALUE!", f"{name} needs rows or columns")

    def axis(count: int | None, size: int) -> tuple[int, int] | ErrorValue:
        if count is None:
            return 0, size
        if not dropping and count == 0:
            return ErrorValue("#CALC!", f"{name} produced an empty array")
        if dropping and count == 0:
            # DROP(array, 0) keeps the axis. Microsoft's DROP page copies TAKE's
            # "0 → #CALC!" wording; keep-all matches the verb and is a profile.
            return 0, size
        if abs(count) >= size:
            if dropping:
                return ErrorValue("#CALC!", f"{name} produced an empty array")
            # TAKE more than available returns the whole axis (Excel).
            count = size if count > 0 else -size
        if dropping:
            if count > 0:
                return count, size
            return 0, size + count
        if count > 0:
            return 0, count
        return size + count, size

    row_span = axis(rows, height)
    if isinstance(row_span, ErrorValue):
        return row_span
    col_span = axis(columns, width)
    if isinstance(col_span, ErrorValue):
        return col_span
    row_start, row_end = row_span
    col_start, col_end = col_span
    if row_start >= row_end or col_start >= col_end:
        return ErrorValue("#CALC!", f"{name} produced an empty array")
    result = tuple(
        tuple(matrix[row][col] for col in range(col_start, col_end))
        for row in range(row_start, row_end)
    )
    return _formula_array_result(result)


def _stack_arrays(
    matrices: list[tuple[tuple[Scalar, ...], ...]],
    *,
    horizontal: bool,
    name: str,
) -> ArrayValue | ErrorValue:
    """HSTACK / VSTACK with #N/A padding and blank→0 (Microsoft examples)."""
    if not matrices:
        return ErrorValue("#VALUE!", f"{name} needs at least one array")
    na = ErrorValue("#N/A", f"{name} pad")
    if horizontal:
        height = max(len(matrix) for matrix in matrices)
        width = sum(len(matrix[0]) for matrix in matrices)
        shape_error = _check_array_shape(height, width)
        if shape_error is not None:
            raise _FormulaRefusal(shape_error)
        rows: list[list[Scalar]] = [[na] * width for _ in range(height)]
        col_offset = 0
        for matrix in matrices:
            block_h = len(matrix)
            block_w = len(matrix[0])
            for row in range(block_h):
                for col in range(block_w):
                    rows[row][col_offset + col] = _blank_to_zero(matrix[row][col])
            col_offset += block_w
        return _formula_array_result(tuple(tuple(row) for row in rows))

    width = max(len(matrix[0]) for matrix in matrices)
    height = sum(len(matrix) for matrix in matrices)
    shape_error = _check_array_shape(height, width)
    if shape_error is not None:
        raise _FormulaRefusal(shape_error)
    rows = []
    for matrix in matrices:
        block_w = len(matrix[0])
        for row in matrix:
            out = [_blank_to_zero(value) for value in row]
            if block_w < width:
                out.extend([na] * (width - block_w))
            rows.append(tuple(out))
    return _formula_array_result(tuple(rows))


def _flatten_scan(
    matrix: tuple[tuple[Scalar, ...], ...],
    *,
    ignore: int,
    by_column: bool,
    as_row: bool,
    name: str,
) -> ArrayValue | ErrorValue:
    """TOCOL / TOROW scan with ignore blanks/errors."""
    height = len(matrix)
    width = len(matrix[0])
    values: list[Scalar] = []
    if by_column:
        order = ((row, col) for col in range(width) for row in range(height))
    else:
        order = ((row, col) for row in range(height) for col in range(width))
    for row, col in order:
        value = matrix[row][col]
        blank = _is_blank_cell(value)
        error = _is_error_cell(value)
        if ignore in {1, 3} and blank:
            continue
        if ignore in {2, 3} and error:
            continue
        values.append(_blank_to_zero(value))
    if not values:
        return ErrorValue("#CALC!", f"{name} produced an empty array")
    shape_error = _check_array_shape(1, len(values)) if as_row else _check_array_shape(len(values), 1)
    if shape_error is not None:
        raise _FormulaRefusal(shape_error)
    if as_row:
        return _formula_array_result((tuple(values),))
    return _formula_array_result(tuple((value,) for value in values))


def _choose_axes(
    matrix: tuple[tuple[Scalar, ...], ...],
    indices: list[int],
    *,
    by_column: bool,
    name: str,
) -> ArrayValue | ErrorValue:
    height = len(matrix)
    width = len(matrix[0])
    length = width if by_column else height
    resolved: list[int] = []
    for index in indices:
        position = _resolve_axis_index(index, length, name=name)
        if isinstance(position, ErrorValue):
            return position
        resolved.append(position)
    if by_column:
        result = tuple(tuple(row[index] for index in resolved) for row in matrix)
    else:
        result = tuple(matrix[index] for index in resolved)
    return _formula_array_result(result)


def _wrap_vector(
    matrix: tuple[tuple[Scalar, ...], ...],
    wrap_count: int,
    pad: Scalar,
    *,
    by_columns: bool,
    name: str,
) -> ArrayValue | ErrorValue:
    """WRAPCOLS / WRAPROWS: require a vector; pad the final partial group."""
    height = len(matrix)
    width = len(matrix[0])
    if height != 1 and width != 1:
        return ErrorValue("#VALUE!", f"{name} vector must be one row or one column")
    values = (
        [_blank_to_zero(value) for value in matrix[0]]
        if height == 1
        else [_blank_to_zero(matrix[row][0]) for row in range(height)]
    )
    if wrap_count < 1:
        return ErrorValue("#NUM!", f"{name} wrap_count must be at least 1")
    if wrap_count >= len(values):
        if by_columns:
            return _formula_array_result(tuple((value,) for value in values))
        return _formula_array_result((tuple(values),))
    groups = (len(values) + wrap_count - 1) // wrap_count
    if by_columns:
        rows, cols = wrap_count, groups
    else:
        rows, cols = groups, wrap_count
    shape_error = _check_array_shape(rows, cols)
    if shape_error is not None:
        raise _FormulaRefusal(shape_error)
    result: list[list[Scalar]] = [[pad] * cols for _ in range(rows)]
    for index, value in enumerate(values):
        if by_columns:
            result[index % wrap_count][index // wrap_count] = value
        else:
            result[index // wrap_count][index % wrap_count] = value
    return _formula_array_result(tuple(tuple(row) for row in result))


def _sortby_key_tuple(
    values: list[Scalar],
) -> tuple[str, list[float] | list[str]] | ErrorValue:
    """One SORTBY key column/row: all finite numbers or all text."""
    key_error = next((value for value in values if isinstance(value, ErrorValue)), None)
    if key_error is not None:
        return key_error
    numeric: list[float] = []
    text: list[str] = []
    kind: str | None = None
    for value in values:
        if isinstance(value, bool):
            return ErrorValue("#VALUE!", "SORTBY supports finite numeric or text sort keys")
        if isinstance(value, (int, float)):
            number = _binary64(value)
            if isinstance(number, ErrorValue):
                return number
            if not math.isfinite(number):
                return ErrorValue("#NUM!", "SORTBY numeric keys must be finite")
            if kind not in (None, "number"):
                return ErrorValue("#VALUE!", "SORTBY keys must have one consistent value type")
            kind = "number"
            numeric.append(number)
        elif isinstance(value, str):
            if kind not in (None, "text"):
                return ErrorValue("#VALUE!", "SORTBY keys must have one consistent value type")
            kind = "text"
            text.append(value.translate(_ASCII_SORT_LOWER))
        else:
            return ErrorValue("#VALUE!", "SORTBY supports finite numeric or text sort keys")
    if kind == "number":
        return ("number", numeric)
    return ("text", text)


def _trimrange_array(
    matrix: tuple[tuple[Scalar, ...], ...],
    trim_rows: int,
    trim_cols: int,
) -> ArrayValue | ErrorValue:
    """TRIMRANGE: drop leading/trailing all-blank outer edges."""
    height = len(matrix)
    width = len(matrix[0])

    def row_blank(row: int) -> bool:
        return all(_is_blank_cell(matrix[row][col]) for col in range(width))

    def col_blank(col: int) -> bool:
        return all(_is_blank_cell(matrix[row][col]) for row in range(height))

    top, bottom = 0, height
    left, right = 0, width
    if trim_rows in {1, 3}:
        while top < bottom and row_blank(top):
            top += 1
    if trim_rows in {2, 3}:
        while bottom > top and row_blank(bottom - 1):
            bottom -= 1
    if trim_cols in {1, 3}:
        while left < right and col_blank(left):
            left += 1
    if trim_cols in {2, 3}:
        while right > left and col_blank(right - 1):
            right -= 1
    if top >= bottom or left >= right:
        return ErrorValue("#CALC!", "TRIMRANGE produced an empty array")
    result = tuple(
        tuple(matrix[row][col] for col in range(left, right)) for row in range(top, bottom)
    )
    return _formula_array_result(result)


def _array_shaping_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """TRANSPOSE, TOCOL/TOROW, stack/choose/take/drop/expand, wrap, SORTBY, TRIMRANGE."""
    if name == "TRANSPOSE":
        arity_error = _arity_range(name, 1, 1, len(children))
        if arity_error is not None:
            return arity_error
        source = _eval_value(children[0], cells, sheet_name, budget)
        if isinstance(source, ErrorValue):
            return source
        matrix = _filter_matrix(source)
        height = len(matrix)
        width = len(matrix[0])
        transposed = tuple(
            tuple(matrix[row][col] for row in range(height)) for col in range(width)
        )
        return _formula_array_result(transposed)

    if name in {"HSTACK", "VSTACK"}:
        if len(children) < 1:
            return ErrorValue("#VALUE!", f"{name} needs at least one array")
        if len(children) > 254:
            return ErrorValue("#VALUE!", f"{name} accepts at most 254 arrays")
        matrices: list[tuple[tuple[Scalar, ...], ...]] = []
        for child in children:
            if child.kind == "missing":
                return ErrorValue("#VALUE!", f"{name} array arguments cannot be omitted")
            value = _eval_value(child, cells, sheet_name, budget)
            if isinstance(value, ErrorValue):
                return value
            matrices.append(_filter_matrix(value))
        return _stack_arrays(matrices, horizontal=(name == "HSTACK"), name=name)

    if name in {"TOCOL", "TOROW"}:
        arity_error = _arity_range(name, 1, 3, len(children))
        if arity_error is not None:
            return arity_error
        source = _eval_value(children[0], cells, sheet_name, budget)
        if isinstance(source, ErrorValue):
            return source
        matrix = _filter_matrix(source)

        def optional_scalar(index: int, default: object) -> object | ErrorValue:
            if index >= len(children) or children[index].kind == "missing":
                return default
            value = _eval_value(children[index], cells, sheet_name, budget)
            if isinstance(value, ErrorValue):
                return value
            if isinstance(value, (_Range, ArrayValue)):
                return ErrorValue("#VALUE!", f"{name} selectors must be scalar")
            return value

        ignore_value = optional_scalar(1, 0)
        scan_value = optional_scalar(2, False)
        for value in (ignore_value, scan_value):
            if isinstance(value, ErrorValue):
                return value
        ignore_number = _binary64(ignore_value)
        if isinstance(ignore_number, ErrorValue):
            return ignore_number
        if not math.isfinite(ignore_number) or not float(ignore_number).is_integer():
            return ErrorValue("#VALUE!", f"{name} ignore must be 0, 1, 2 or 3")
        ignore = int(ignore_number)
        if ignore not in {0, 1, 2, 3}:
            return ErrorValue("#VALUE!", f"{name} ignore must be 0, 1, 2 or 3")
        if isinstance(scan_value, bool):
            by_column = scan_value
        else:
            truth = _truth(scan_value)
            if isinstance(truth, ErrorValue):
                return truth
            by_column = truth
        return _flatten_scan(
            matrix,
            ignore=ignore,
            by_column=by_column,
            as_row=(name == "TOROW"),
            name=name,
        )

    if name in {"CHOOSECOLS", "CHOOSEROWS"}:
        if len(children) < 2:
            return ErrorValue("#VALUE!", f"{name} needs an array and at least one index")
        if len(children) > 254:
            return ErrorValue("#VALUE!", f"{name} accepts at most 253 indices")
        source = _eval_value(children[0], cells, sheet_name, budget)
        if isinstance(source, ErrorValue):
            return source
        matrix = _filter_matrix(source)
        indices: list[int] = []
        for child in children[1:]:
            if child.kind == "missing":
                return ErrorValue("#VALUE!", f"{name} index arguments cannot be omitted")
            value = _eval_value(child, cells, sheet_name, budget)
            if isinstance(value, ErrorValue):
                return value
            if isinstance(value, (_Range, ArrayValue)):
                # Array-constant index packs are refused in this slice.
                return ErrorValue("#VALUE!", f"{name} indices must be scalar")
            number = _binary64(value)
            if isinstance(number, ErrorValue):
                return number
            if not math.isfinite(number) or not float(number).is_integer():
                return ErrorValue("#VALUE!", f"{name} index must be a whole number")
            indices.append(int(number))
        return _choose_axes(
            matrix,
            indices,
            by_column=(name == "CHOOSECOLS"),
            name=name,
        )

    if name in {"TAKE", "DROP"}:
        arity_error = _arity_range(name, 2, 3, len(children))
        if arity_error is not None:
            return arity_error
        source = _eval_value(children[0], cells, sheet_name, budget)
        if isinstance(source, ErrorValue):
            return source
        matrix = _filter_matrix(source)

        def evaluated(index: int) -> object:
            if index >= len(children) or children[index].kind == "missing":
                return _OPTIONAL_OMITTED
            return _eval_value(children[index], cells, sheet_name, budget)

        rows_value = evaluated(1)
        columns_value = evaluated(2) if len(children) >= 3 else _OPTIONAL_OMITTED
        for value in (rows_value, columns_value):
            if isinstance(value, ErrorValue):
                return value
        rows = _array_shaping_count(rows_value, name=name, label="rows")
        if isinstance(rows, ErrorValue):
            return rows
        columns = _array_shaping_count(columns_value, name=name, label="columns")
        if isinstance(columns, ErrorValue):
            return columns
        return _take_drop_slice(
            matrix,
            rows,
            columns,
            name=name,
            dropping=(name == "DROP"),
        )

    if name == "EXPAND":
        arity_error = _arity_range(name, 2, 4, len(children))
        if arity_error is not None:
            return arity_error
        source = _eval_value(children[0], cells, sheet_name, budget)
        if isinstance(source, ErrorValue):
            return source
        matrix = _filter_matrix(source)
        height = len(matrix)
        width = len(matrix[0])

        def evaluated(index: int) -> object:
            if index >= len(children) or children[index].kind == "missing":
                return _OPTIONAL_OMITTED
            return _eval_value(children[index], cells, sheet_name, budget)

        rows_value = evaluated(1)
        columns_value = evaluated(2)
        pad_value = evaluated(3)
        for value in (rows_value, columns_value):
            if isinstance(value, ErrorValue):
                return value
        rows = _array_shaping_count(rows_value, name=name, label="rows")
        if isinstance(rows, ErrorValue):
            return rows
        columns = _array_shaping_count(columns_value, name=name, label="columns")
        if isinstance(columns, ErrorValue):
            return columns
        if rows is None:
            rows = height
        if columns is None:
            columns = width
        if rows < height or columns < width:
            return ErrorValue("#VALUE!", "EXPAND cannot shrink an array")
        if rows <= 0 or columns <= 0:
            return ErrorValue("#VALUE!", "EXPAND dimensions must be positive")
        shape_error = _check_array_shape(rows, columns)
        if shape_error is not None:
            raise _FormulaRefusal(shape_error)
        # pad_with error values (including #N/A) stay as the pad cell content.
        if pad_value is _OPTIONAL_OMITTED:
            pad: Scalar = ErrorValue("#N/A", "EXPAND default pad")
        elif isinstance(pad_value, (_Range, ArrayValue)):
            return ErrorValue("#VALUE!", "EXPAND pad_with must be scalar")
        elif isinstance(pad_value, ErrorValue):
            pad = pad_value
        else:
            pad = _dereference(pad_value)  # type: ignore[assignment]
        result = []
        for row in range(rows):
            out_row: list[Scalar] = []
            for col in range(columns):
                if row < height and col < width:
                    out_row.append(matrix[row][col])
                else:
                    out_row.append(pad)
            result.append(tuple(out_row))
        return _formula_array_result(tuple(result))

    if name in {"WRAPCOLS", "WRAPROWS"}:
        arity_error = _arity_range(name, 2, 3, len(children))
        if arity_error is not None:
            return arity_error
        source = _eval_value(children[0], cells, sheet_name, budget)
        if isinstance(source, ErrorValue):
            return source
        matrix = _filter_matrix(source)
        count_value = _eval_value(children[1], cells, sheet_name, budget)
        if isinstance(count_value, ErrorValue):
            return count_value
        if isinstance(count_value, (_Range, ArrayValue)):
            return ErrorValue("#VALUE!", f"{name} wrap_count must be scalar")
        wrap_number = _binary64(count_value)
        if isinstance(wrap_number, ErrorValue):
            return wrap_number
        if not math.isfinite(wrap_number):
            return ErrorValue("#NUM!", f"{name} wrap_count must be finite")
        wrap_count = int(math.trunc(wrap_number))
        if len(children) < 3 or children[2].kind == "missing":
            pad: Scalar = ErrorValue("#N/A", f"{name} default pad")
        else:
            pad_value = _eval_value(children[2], cells, sheet_name, budget)
            if isinstance(pad_value, (_Range, ArrayValue)):
                return ErrorValue("#VALUE!", f"{name} pad_with must be scalar")
            if isinstance(pad_value, ErrorValue):
                pad = pad_value
            else:
                pad = _dereference(pad_value)  # type: ignore[assignment]
        return _wrap_vector(
            matrix,
            wrap_count,
            pad,
            by_columns=(name == "WRAPCOLS"),
            name=name,
        )

    if name == "SORTBY":
        if len(children) < 2:
            return ErrorValue("#VALUE!", "SORTBY needs an array and at least one by_array")
        source = _eval_value(children[0], cells, sheet_name, budget)
        if isinstance(source, ErrorValue):
            return source
        matrix = _filter_matrix(source)
        height = len(matrix)
        width = len(matrix[0])
        # Each entry: (sort_columns, kind, values, sort_order)
        keys: list[tuple[bool, str, list[float] | list[str], int]] = []
        index = 1
        while index < len(children):
            if children[index].kind == "missing":
                return ErrorValue("#VALUE!", "SORTBY by_array arguments cannot be omitted")
            by_value = _eval_value(children[index], cells, sheet_name, budget)
            if isinstance(by_value, ErrorValue):
                return by_value
            by_matrix = _filter_matrix(by_value)
            by_h, by_w = len(by_matrix), len(by_matrix[0])
            if by_h != 1 and by_w != 1:
                return ErrorValue("#VALUE!", "SORTBY by_array must be one row or one column")
            by_values = (
                list(by_matrix[0])
                if by_h == 1
                else [by_matrix[row][0] for row in range(by_h)]
            )
            if len(by_values) == height:
                sort_columns = False
            elif len(by_values) == width and by_h == 1:
                sort_columns = True
            else:
                return ErrorValue("#VALUE!", "SORTBY by_array length must match the sorted axis")
            if keys and keys[0][0] != sort_columns:
                return ErrorValue("#VALUE!", "SORTBY by_arrays must share one sort axis")
            packed = _sortby_key_tuple(by_values)
            if isinstance(packed, ErrorValue):
                return packed
            kind, values = packed
            index += 1
            sort_order = 1
            if index < len(children) and children[index].kind != "missing":
                order_probe = _eval_value(children[index], cells, sheet_name, budget)
                if isinstance(order_probe, ErrorValue):
                    return order_probe
                # Ambiguous slot: sort_order (1/-1, incl. bool/text numbers) or
                # the next by_array. Non-numeric scalars stay for by_array.
                if not isinstance(order_probe, (_Range, ArrayValue)):
                    order_number = _binary64(order_probe)
                    if isinstance(order_number, ErrorValue):
                        pass
                    elif math.isfinite(order_number) and order_number in (1.0, -1.0):
                        sort_order = int(order_number)
                        index += 1
                    elif math.isfinite(order_number) and order_number == math.floor(order_number):
                        return ErrorValue("#VALUE!", "SORTBY sort_order must be 1 or -1")
            keys.append((sort_columns, kind, values, sort_order))

        sort_columns = keys[0][0]
        length = width if sort_columns else height
        order = list(range(length))
        # Stable multi-key: apply the last key first.
        for _, kind, values, sort_order in reversed(keys):
            order.sort(key=lambda item, vals=values: vals[item], reverse=(sort_order == -1))
        if sort_columns:
            result = tuple(tuple(row[index] for index in order) for row in matrix)
        else:
            result = tuple(matrix[index] for index in order)
        return _formula_array_result(result)

    if name == "TRIMRANGE":
        arity_error = _arity_range(name, 1, 3, len(children))
        if arity_error is not None:
            return arity_error
        source = _eval_value(children[0], cells, sheet_name, budget)
        if isinstance(source, ErrorValue):
            return source
        matrix = _filter_matrix(source)

        def trim_mode(index: int, default: int) -> int | ErrorValue:
            if index >= len(children) or children[index].kind == "missing":
                return default
            value = _eval_value(children[index], cells, sheet_name, budget)
            if isinstance(value, ErrorValue):
                return value
            if isinstance(value, (_Range, ArrayValue)):
                return ErrorValue("#VALUE!", "TRIMRANGE modes must be scalar")
            number = _binary64(value)
            if isinstance(number, ErrorValue):
                return number
            if not math.isfinite(number) or number != math.floor(number):
                return ErrorValue("#VALUE!", "TRIMRANGE mode must be 0, 1, 2 or 3")
            mode = int(number)
            if mode not in {0, 1, 2, 3}:
                return ErrorValue("#VALUE!", "TRIMRANGE mode must be 0, 1, 2 or 3")
            return mode

        trim_rows = trim_mode(1, 3)
        if isinstance(trim_rows, ErrorValue):
            return trim_rows
        trim_cols = trim_mode(2, 3)
        if isinstance(trim_cols, ErrorValue):
            return trim_cols
        return _trimrange_array(matrix, trim_rows, trim_cols)

    return ErrorValue("#NAME?", f"unsupported array shaping function {name}")

# ---------------------------------------------------------------------------
# Statistical distributions + engineering ERF family.
# Twin of ``distribution_call`` / special helpers in rust/src/worksheet_functions.rs.
# Shared kernels: erf/erfc, normal CDF/INV (Acklam), Lanczos-free lgamma via
# math.lgamma, regularized incomplete gamma/beta. Expected fixture values come
# from Microsoft pages or independent arithmetic, never from either engine.
# ---------------------------------------------------------------------------

_SQRT2 = math.sqrt(2.0)
_SQRT2PI = math.sqrt(2.0 * math.pi)
_TWOPI = 2.0 * math.pi

_STAT_DIST_ARITY: dict[str, tuple[int, int]] = {
    # Engineering error function / Bessel
    "ERF": (1, 2),
    "ERF.PRECISE": (1, 1),
    "ERFC": (1, 1),
    "ERFC.PRECISE": (1, 1),
    "BESSELI": (2, 2),
    "BESSELK": (2, 2),
    "BESSELY": (2, 2),
    # Normal
    "NORM.DIST": (4, 4),
    "NORMDIST": (4, 4),
    "NORM.INV": (3, 3),
    "NORMINV": (3, 3),
    "NORM.S.DIST": (2, 2),
    "NORMSDIST": (1, 1),
    "NORM.S.INV": (1, 1),
    "NORMSINV": (1, 1),
    "GAUSS": (1, 1),
    "PHI": (1, 1),
    "STANDARDIZE": (3, 3),
    # Lognormal / exponential / Weibull
    "LOGNORM.DIST": (4, 4),
    "LOGNORMDIST": (3, 3),
    "LOGNORM.INV": (3, 3),
    "LOGINV": (3, 3),
    "EXPON.DIST": (3, 3),
    "EXPONDIST": (3, 3),
    "WEIBULL.DIST": (4, 4),
    "WEIBULL": (4, 4),
    # Gamma
    "GAMMA": (1, 1),
    "GAMMALN": (1, 1),
    "GAMMALN.PRECISE": (1, 1),
    "GAMMA.DIST": (4, 4),
    "GAMMADIST": (4, 4),
    "GAMMA.INV": (3, 3),
    "GAMMAINV": (3, 3),
    # Beta
    "BETA.DIST": (4, 6),
    "BETADIST": (3, 5),
    "BETAINV": (3, 5),
    # Binomial / Poisson
    "BINOM.DIST": (4, 4),
    "BINOMDIST": (4, 4),
    "BINOM.INV": (3, 3),
    "CRITBINOM": (3, 3),
    "POISSON.DIST": (3, 3),
    "POISSON": (3, 3),
    # Chi-square
    "CHISQ.DIST": (3, 3),
    "CHISQ.DIST.RT": (2, 2),
    "CHIDIST": (2, 2),
    "CHISQ.INV": (2, 2),
    "CHISQ.INV.RT": (2, 2),
    "CHIINV": (2, 2),
    # Student t
    "T.DIST": (3, 3),
    "T.DIST.2T": (2, 2),
    "T.DIST.RT": (2, 2),
    "TDIST": (3, 3),
    "T.INV": (2, 2),
    "T.INV.2T": (2, 2),
    "TINV": (2, 2),
    # F
    "F.DIST": (4, 4),
    "F.DIST.RT": (3, 3),
    "FDIST": (3, 3),
    "F.INV": (3, 3),
    "F.INV.RT": (3, 3),
    "FINV": (3, 3),
    # Confidence
    "CONFIDENCE.NORM": (3, 3),
    "CONFIDENCE": (3, 3),
    "CONFIDENCE.T": (3, 3),
    # Binomial range (uses the same beta/PMF kernels)
    "BINOM.DIST.RANGE": (3, 4),
    # Hypergeometric / negative binomial
    "HYPGEOM.DIST": (5, 5),
    "HYPGEOMDIST": (4, 4),
    "NEGBINOM.DIST": (4, 4),
    "NEGBINOMDIST": (3, 3),
}


def _special_erf(x: float) -> float:
    """erf(x) = sign(x) * P(1/2, x^2) via the shared incomplete-gamma kernel."""
    if x == 0.0:
        return 0.0
    p = _gamma_p(0.5, x * x)
    return p if x > 0.0 else -p


_EULER_MASCHERONI = 0.5772156649015328606


def _digamma_positive_int(m: int) -> float:
    """digamma(m) for positive integers via ψ(1)=−γ and recurrence."""
    return -_EULER_MASCHERONI + sum(1.0 / i for i in range(1, m))


def _bessel_i_integer(x: float, n: int) -> float:
    """Modified Bessel I_n(x) for integer n ≥ 0 via power series."""
    half = x * 0.5
    term = 1.0
    for i in range(1, n + 1):
        term *= half / i
    # term = (x/2)^n / n!
    total = term
    for k in range(1, 500):
        term *= (half * half) / (k * (k + n))
        total += term
        if abs(term) < 1e-20 * max(1.0, abs(total)):
            break
    return total


def _bessel_j_integer(x: float, n: int) -> float:
    """Bessel J_n(x) for integer n ≥ 0 via power series (used by Y_n)."""
    half = x * 0.5
    term = 1.0
    for i in range(1, n + 1):
        term *= half / i
    total = term
    for k in range(1, 500):
        term *= -(half * half) / (k * (k + n))
        total += term
        if abs(term) < 1e-20 * max(1.0, abs(total)):
            break
    return total


def _bessel_y1(x: float) -> float:
    """Weber Y_1(x) via the Abramowitz & Stegun series (independent of Excel)."""
    j1 = _bessel_j_integer(x, 1)
    total = (2.0 / math.pi) * j1 * math.log(x * 0.5) - 2.0 / (math.pi * x)
    half = x * 0.5
    acc = 0.0
    for k in range(0, 400):
        coeff = (_digamma_positive_int(k + 1) + _digamma_positive_int(k + 2)) / (
            math.factorial(k) * math.factorial(k + 1)
        )
        term = ((-1) ** k) * coeff * (half ** (2 * k))
        acc += term
        if abs(term) < 1e-20 * max(1.0, abs(acc) if acc else 1.0):
            break
    return total - (x / (2.0 * math.pi)) * acc


def _bessel_yn_integer(x: float, n: int) -> float:
    """Y_n(x) for integer n ≥ 0 via Y_0/Y_1 recurrence when needed."""
    if n == 1:
        return _bessel_y1(x)
    if n == 0:
        # Y0(x) = (2/π) J0(x) ln(x/2) + (2/π) Σ …
        j0 = _bessel_j_integer(x, 0)
        total = (2.0 / math.pi) * j0 * math.log(x * 0.5)
        half2 = (x * 0.5) ** 2
        term = 1.0
        acc = _digamma_positive_int(1)  # ψ(1) for k=0 term of Σ ψ(k+1)/(k!)^2 (x/2)^{2k}
        # Standard: Y0 = (2/π)J0 ln(x/2) + (2/π) Σ_{k=0} ψ(k+1)/(k!)^2 (x/2)^{2k}
        acc = 0.0
        term = 1.0
        for k in range(0, 400):
            acc += _digamma_positive_int(k + 1) * term
            term *= half2 / ((k + 1) * (k + 1))
            if abs(term) < 1e-20:
                break
        return total + (2.0 / math.pi) * acc
    # Forward recurrence: Y_{n+1}(x) = (2n/x) Y_n(x) - Y_{n-1}(x)
    y_nm1 = _bessel_yn_integer(x, 0)
    y_n = _bessel_y1(x)
    for order in range(1, n):
        y_np1 = (2.0 * order / x) * y_n - y_nm1
        y_nm1, y_n = y_n, y_np1
    return y_n


def _bessel_k1(x: float) -> float:
    """Modified Bessel K_1(x) via A&S 9.6.11 series."""
    i1 = _bessel_i_integer(x, 1)
    total = math.log(x * 0.5) * i1 + 1.0 / x
    half = x * 0.5
    acc = 0.0
    for k in range(0, 400):
        num = _digamma_positive_int(k + 1) + _digamma_positive_int(k + 2)
        den = math.factorial(k) * math.factorial(k + 1)
        term = (num / den) * (half ** (2 * k + 1))
        acc += term
        if abs(term) < 1e-22 * max(1.0, abs(acc) if acc else 1.0):
            break
    return total - 0.5 * acc


def _bessel_kn_integer(x: float, n: int) -> float:
    """K_n(x) for integer n ≥ 0."""
    if n == 1:
        return _bessel_k1(x)
    if n == 0:
        i0 = _bessel_i_integer(x, 0)
        total = -i0 * math.log(x * 0.5)
        half2 = (x * 0.5) ** 2
        term = 1.0
        acc = 0.0
        for k in range(0, 400):
            acc += _digamma_positive_int(k + 1) * term
            term *= half2 / ((k + 1) * (k + 1))
            if abs(term) < 1e-20:
                break
        return total + acc
    k_nm1 = _bessel_kn_integer(x, 0)
    k_n = _bessel_k1(x)
    for order in range(1, n):
        k_np1 = k_nm1 + (2.0 * order / x) * k_n
        k_nm1, k_n = k_n, k_np1
    return k_n


def _bessel_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """BESSELI / BESSELK / BESSELY for non-negative integer order."""
    numbers = _number_arguments(children, cells, sheet_name, budget)
    if isinstance(numbers, ErrorValue):
        return numbers
    x, n_raw = numbers[0], numbers[1]
    if n_raw < 0:
        return ErrorValue("#NUM!", f"{name} order must be nonnegative")
    n = int(math.trunc(n_raw))
    if name in {"BESSELK", "BESSELY"} and x <= 0:
        return ErrorValue("#NUM!", f"{name} requires a positive x")
    try:
        if name == "BESSELI":
            result = _bessel_i_integer(x, n)
        elif name == "BESSELK":
            result = _bessel_kn_integer(x, n)
        else:
            result = _bessel_yn_integer(x, n)
    except (OverflowError, ValueError, ZeroDivisionError):
        return ErrorValue("#NUM!", f"{name} result is outside the supported numeric range")
    return _finite_number(result)


def _special_erfc(x: float) -> float:
    """erfc via Q(1/2, x^2) for x>=0 to avoid 1-P cancellation in the tail."""
    if x >= 0.0:
        return _gamma_q(0.5, x * x)
    return 1.0 + _gamma_p(0.5, x * x)


def _normal_pdf(z: float) -> float:
    return math.exp(-0.5 * z * z) / _SQRT2PI


def _normal_cdf(z: float) -> float:
    return 0.5 * (1.0 + _special_erf(z / _SQRT2))


def _normal_inv(p: float) -> float:
    """Acklam's rational approximation for the standard normal quantile."""
    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )
    plow = 0.02425
    phigh = 1.0 - plow
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if p > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(
            ((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]
        ) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    q = p - 0.5
    r = q * q
    return (
        ((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]
    ) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)


def _log_gamma(x: float) -> float:
    return math.lgamma(x)


def _binom_pmf(k: int, n: int, p: float) -> float:
    """Binomial PMF via log-gamma; handles the p∈{0,1} edge cases."""
    if p == 0.0:
        return 1.0 if k == 0 else 0.0
    if p == 1.0:
        return 1.0 if k == n else 0.0
    return math.exp(
        _log_gamma(n + 1)
        - _log_gamma(k + 1)
        - _log_gamma(n - k + 1)
        + k * math.log(p)
        + (n - k) * math.log(1.0 - p)
    )


def _gamma_value(x: float) -> float:
    return math.gamma(x)


def _gamma_series_p(s: float, x: float) -> float:
    """Series for regularized lower incomplete gamma P(s, x)."""
    term = 1.0 / s
    total = term
    for n in range(1, 400):
        term *= x / (s + n)
        total += term
        if abs(term) <= abs(total) * 1e-16:
            break
    return math.exp(-x + s * math.log(x) - _log_gamma(s)) * total


def _gamma_cf_q(s: float, x: float) -> float:
    """Continued fraction for regularized upper incomplete gamma Q(s, x)."""
    b0 = x + 1.0 - s
    c = 1.0e300
    d = 1.0 / b0
    h = d
    for i in range(1, 400):
        an = -i * (i - s)
        b = b0 + 2.0 * i
        d = an * d + b
        if abs(d) < 1.0e-300:
            d = 1.0e-300
        d = 1.0 / d
        c = b + an / c
        if abs(c) < 1.0e-300:
            c = 1.0e-300
        delta = c * d
        h *= delta
        if abs(delta - 1.0) < 1.0e-16:
            break
    return math.exp(-x + s * math.log(x) - _log_gamma(s)) * h


def _gamma_p(s: float, x: float) -> float:
    """Regularized lower incomplete gamma P(s, x) = γ(s,x)/Γ(s)."""
    if x == 0.0:
        return 0.0
    if x < s + 1.0:
        return _gamma_series_p(s, x)
    return 1.0 - _gamma_cf_q(s, x)


def _gamma_q(s: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(s, x) = Γ(s,x)/Γ(s)."""
    if x == 0.0:
        return 1.0
    if x < s + 1.0:
        return 1.0 - _gamma_series_p(s, x)
    return _gamma_cf_q(s, x)


def _betacf(a: float, b: float, x: float) -> float:
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < 1.0e-300:
        d = 1.0e-300
    d = 1.0 / d
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < 1.0e-300:
            d = 1.0e-300
        c = 1.0 + aa / c
        if abs(c) < 1.0e-300:
            c = 1.0e-300
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < 1.0e-300:
            d = 1.0e-300
        c = 1.0 + aa / c
        if abs(c) < 1.0e-300:
            c = 1.0e-300
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1.0e-15:
            break
    return h


def _betai(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        _log_gamma(a + b)
        - _log_gamma(a)
        - _log_gamma(b)
        + a * math.log(x)
        + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _truncate_nonneg_int(value: float, name: str) -> int | ErrorValue:
    if not math.isfinite(value) or value < 0:
        return ErrorValue("#NUM!", f"{name} requires a non-negative number")
    return int(math.floor(value))


def _truncate_df(value: float, name: str, *, max_df: float | None = None) -> float | ErrorValue:
    """Truncate degrees of freedom toward zero per Microsoft remarks."""
    if not math.isfinite(value):
        return ErrorValue("#NUM!", f"{name} deg_freedom is out of domain")
    df = float(math.trunc(value))
    if df < 1:
        return ErrorValue("#NUM!", f"{name} deg_freedom must be >= 1")
    if max_df is not None and df > max_df:
        return ErrorValue("#NUM!", f"{name} deg_freedom is out of domain")
    return df


def _inv_monotone(
    cdf,
    target: float,
    low: float,
    high: float,
    *,
    expand: bool = True,
) -> float:
    """Bisection inverse for an increasing CDF on (low, high)."""
    lo, hi = low, high
    if expand:
        for _ in range(60):
            if cdf(hi) >= target:
                break
            hi = hi * 2.0 if hi > 0 else 1.0
            if not math.isfinite(hi):
                break
        for _ in range(60):
            if cdf(lo) <= target:
                break
            lo = lo * 0.5 if lo > 0 else -1.0
            if not math.isfinite(lo):
                break
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if cdf(mid) < target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _cumulative_at(
    children: tuple[_Node, ...],
    index: int,
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
    name: str,
) -> bool | ErrorValue:
    """Eval a cumulative/flag child as a scalar bool for distribution arms."""
    value = _eval_value(children[index], cells, sheet_name, budget)
    if isinstance(value, ErrorValue):
        return value
    if isinstance(value, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", f"{name} cumulative must be scalar")
    return _truth(value)


def _stat_dist_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """ERF family and statistical distribution functions."""
    low, high = _STAT_DIST_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error

    # ---- ERF family ----
    if name in {"ERF", "ERF.PRECISE", "ERFC", "ERFC.PRECISE"}:
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        if name == "ERF":
            lower = numbers[0]
            if len(numbers) == 1:
                return _finite_number(_special_erf(lower))
            return _finite_number(_special_erf(numbers[1]) - _special_erf(lower))
        if name == "ERF.PRECISE":
            return _finite_number(_special_erf(numbers[0]))
        return _finite_number(_special_erfc(numbers[0]))

    if name in {"BESSELI", "BESSELK", "BESSELY"}:
        return _bessel_call(name, children, cells, sheet_name, budget)

    # ---- Normal / standardize / gauss / phi ----
    if name in {"NORM.S.DIST", "NORMSDIST"}:
        numbers = _number_arguments(children[:1], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        cum: bool | ErrorValue = True
        if name == "NORM.S.DIST":
            cum = _cumulative_at(children, 1, cells, sheet_name, budget, name)
            if isinstance(cum, ErrorValue):
                return cum
        z = numbers[0]
        return _finite_number(_normal_cdf(z) if cum else _normal_pdf(z))
    if name in {"NORM.S.INV", "NORMSINV"}:
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        p = numbers[0]
        if not (0.0 < p < 1.0):
            return ErrorValue("#NUM!", f"{name} probability must be between 0 and 1")
        return _finite_number(_normal_inv(p))
    if name == "GAUSS":
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        return _finite_number(_normal_cdf(numbers[0]) - 0.5)
    if name == "PHI":
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        return _finite_number(_normal_pdf(numbers[0]))

    if name in {"NORM.DIST", "NORMDIST"}:
        numbers = _number_arguments(children[:3], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        x, mean, sd = numbers
        if sd <= 0:
            return ErrorValue("#NUM!", f"{name} standard_dev must be positive")
        cum = _cumulative_at(children, 3, cells, sheet_name, budget, name)
        if isinstance(cum, ErrorValue):
            return cum
        z = (x - mean) / sd
        if cum:
            return _finite_number(_normal_cdf(z))
        return _finite_number(_normal_pdf(z) / sd)

    if name in {"NORM.INV", "NORMINV"}:
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        p, mean, sd = numbers
        if not (0.0 < p < 1.0) or sd <= 0:
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        return _finite_number(mean + sd * _normal_inv(p))

    if name == "STANDARDIZE":
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        x, mean, sd = numbers
        if sd <= 0:
            return ErrorValue("#NUM!", "STANDARDIZE standard_dev must be positive")
        return _finite_number((x - mean) / sd)

    # ---- Lognormal ----
    if name in {"LOGNORM.DIST", "LOGNORMDIST"}:
        if name == "LOGNORMDIST":
            numbers = _number_arguments(children, cells, sheet_name, budget)
            if isinstance(numbers, ErrorValue):
                return numbers
            x, mean, sd = numbers
            cum = True
        else:
            numbers = _number_arguments(children[:3], cells, sheet_name, budget)
            if isinstance(numbers, ErrorValue):
                return numbers
            x, mean, sd = numbers
            cum = _cumulative_at(children, 3, cells, sheet_name, budget, name)
            if isinstance(cum, ErrorValue):
                return cum
        if x <= 0 or sd <= 0:
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        z = (math.log(x) - mean) / sd
        if cum:
            return _finite_number(_normal_cdf(z))
        return _finite_number(_normal_pdf(z) / (x * sd))

    if name in {"LOGNORM.INV", "LOGINV"}:
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        p, mean, sd = numbers
        if not (0.0 < p < 1.0) or sd <= 0:
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        return _finite_number(math.exp(mean + sd * _normal_inv(p)))

    # ---- Exponential ----
    if name in {"EXPON.DIST", "EXPONDIST"}:
        numbers = _number_arguments(children[:2], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        x, lam = numbers
        if x < 0 or lam <= 0:
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        cum = _cumulative_at(children, 2, cells, sheet_name, budget, name)
        if isinstance(cum, ErrorValue):
            return cum
        if cum:
            return _finite_number(1.0 - math.exp(-lam * x))
        return _finite_number(lam * math.exp(-lam * x))

    # ---- Weibull ----
    if name in {"WEIBULL.DIST", "WEIBULL"}:
        numbers = _number_arguments(children[:3], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        x, alpha, beta = numbers
        if x < 0 or alpha <= 0 or beta <= 0:
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        cum = _cumulative_at(children, 3, cells, sheet_name, budget, name)
        if isinstance(cum, ErrorValue):
            return cum
        xb = (x / beta) ** alpha
        if cum:
            return _finite_number(1.0 - math.exp(-xb))
        if x == 0 and alpha < 1:
            return ErrorValue("#NUM!", f"{name} density is undefined at zero for alpha < 1")
        pdf = (alpha / (beta**alpha)) * (x ** (alpha - 1.0)) * math.exp(-xb)
        return _finite_number(pdf)

    # ---- Gamma / gammaln ----
    if name in {"GAMMALN", "GAMMALN.PRECISE"}:
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        x = numbers[0]
        if x <= 0:
            return ErrorValue("#NUM!", f"{name} requires a positive argument")
        return _finite_number(_log_gamma(x))

    if name == "GAMMA":
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        x = numbers[0]
        if x <= 0 and x == math.floor(x):
            return ErrorValue("#NUM!", "GAMMA is undefined at non-positive integers")
        try:
            return _finite_number(_gamma_value(x))
        except ValueError:
            return ErrorValue("#NUM!", "GAMMA argument is out of domain")

    if name in {"GAMMA.DIST", "GAMMADIST"}:
        numbers = _number_arguments(children[:3], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        x, alpha, beta = numbers
        if x < 0 or alpha <= 0 or beta <= 0:
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        cum = _cumulative_at(children, 3, cells, sheet_name, budget, name)
        if isinstance(cum, ErrorValue):
            return cum
        y = x / beta
        if cum:
            return _finite_number(_gamma_p(alpha, y))
        if x == 0 and alpha < 1:
            return ErrorValue("#NUM!", f"{name} density is undefined at zero for alpha < 1")
        pdf = math.exp(-y + (alpha - 1.0) * math.log(y) - _log_gamma(alpha)) / beta if y > 0 else (
            1.0 / (beta * _gamma_value(alpha)) if alpha == 1 else 0.0
        )
        return _finite_number(pdf)

    if name in {"GAMMA.INV", "GAMMAINV"}:
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        p, alpha, beta = numbers
        if not (0.0 <= p < 1.0) or alpha <= 0 or beta <= 0:
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        if p == 0.0:
            # Excel for Mac 16.118 returns GAMMA.INV(0,9,2) = 0 (observed
            # 2026-12-20): the lower end of the gamma support.
            return 0.0
        y = _inv_monotone(lambda t: _gamma_p(alpha, t), p, 0.0, max(1.0, alpha))
        return _finite_number(y * beta)

    # ---- Beta ----
    if name in {"BETA.DIST", "BETADIST"}:
        # BETA.DIST(x,alpha,beta,cumulative,[A],[B]); BETADIST(x,alpha,beta,[A],[B]) cumulative always.
        nums = []
        for child in children[:3]:
            n = _number_argument(child, cells, sheet_name, budget)
            if isinstance(n, ErrorValue):
                return n
            nums.append(n)
        x, alpha, beta = nums
        if alpha <= 0 or beta <= 0:
            return ErrorValue("#NUM!", f"{name} alpha and beta must be positive")
        if name == "BETA.DIST":
            cum = _cumulative_at(children, 3, cells, sheet_name, budget, name)
            if isinstance(cum, ErrorValue):
                return cum
            a = 0.0
            b = 1.0
            if len(children) >= 5:
                a_val = _number_argument(children[4], cells, sheet_name, budget)
                if isinstance(a_val, ErrorValue):
                    return a_val
                a = a_val
            if len(children) >= 6:
                b_val = _number_argument(children[5], cells, sheet_name, budget)
                if isinstance(b_val, ErrorValue):
                    return b_val
                b = b_val
        else:
            cum = True
            a = 0.0
            b = 1.0
            if len(children) >= 4:
                a_val = _number_argument(children[3], cells, sheet_name, budget)
                if isinstance(a_val, ErrorValue):
                    return a_val
                a = a_val
            if len(children) >= 5:
                b_val = _number_argument(children[4], cells, sheet_name, budget)
                if isinstance(b_val, ErrorValue):
                    return b_val
                b = b_val
        if b <= a:
            return ErrorValue("#NUM!", f"{name} requires B > A")
        if x < a or x > b:
            return ErrorValue("#NUM!", f"{name} x must be between A and B")
        z = (x - a) / (b - a)
        if cum:
            return _finite_number(_betai(alpha, beta, z))
        if z <= 0.0 or z >= 1.0:
            # Density at endpoints: 0 when parameters > 1.
            return _finite_number(0.0)
        density = math.exp(
            _log_gamma(alpha + beta)
            - _log_gamma(alpha)
            - _log_gamma(beta)
            + (alpha - 1.0) * math.log(z)
            + (beta - 1.0) * math.log(1.0 - z)
        ) / (b - a)
        return _finite_number(density)

    if name == "BETAINV":
        numbers = []
        for child in children[:3]:
            n = _number_argument(child, cells, sheet_name, budget)
            if isinstance(n, ErrorValue):
                return n
            numbers.append(n)
        p, alpha, beta = numbers
        if not (0.0 < p < 1.0) or alpha <= 0 or beta <= 0:
            return ErrorValue("#NUM!", "BETAINV arguments are out of domain")
        a = 0.0
        b = 1.0
        if len(children) >= 4:
            a_val = _number_argument(children[3], cells, sheet_name, budget)
            if isinstance(a_val, ErrorValue):
                return a_val
            a = a_val
        if len(children) >= 5:
            b_val = _number_argument(children[4], cells, sheet_name, budget)
            if isinstance(b_val, ErrorValue):
                return b_val
            b = b_val
        if b <= a:
            return ErrorValue("#NUM!", "BETAINV requires B > A")
        z = _inv_monotone(lambda t: _betai(alpha, beta, t), p, 0.0, 1.0, expand=False)
        return _finite_number(a + (b - a) * z)

    # ---- Binomial ----
    if name in {"BINOM.DIST", "BINOMDIST"}:
        numbers = _number_arguments(children[:3], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        ks = _truncate_nonneg_int(numbers[0], name)
        if isinstance(ks, ErrorValue):
            return ks
        trials = _truncate_nonneg_int(numbers[1], name)
        if isinstance(trials, ErrorValue):
            return trials
        prob = numbers[2]
        if ks > trials or not (0.0 <= prob <= 1.0):
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        cum = _cumulative_at(children, 3, cells, sheet_name, budget, name)
        if isinstance(cum, ErrorValue):
            return cum
        if cum:
            # Relation: CDF = 1 - I_p(k+1, n-k) = I_{1-p}(n-k, k+1) wait:
            # Regularized: F(k;n,p) = I_{1-p}(n-k, k+1) ? Standard:
            # P(X <= k) = (n-k) * C(n,k) * integral... = I_{1-p}(n-k, k+1)
            # Actually: P(X <= k) = I_{1-p}(n-k, k+1) is wrong for k=n.
            # Correct: P(X <= k) = 1 - I_p(k+1, n-k) = I_{1-p}(n-k, k+1) when k < n
            # For k == n: 1.0
            if ks >= trials:
                return _finite_number(1.0)
            return _finite_number(_betai(trials - ks, ks + 1, 1.0 - prob))
        return _finite_number(_binom_pmf(ks, trials, prob))

    if name in {"BINOM.INV", "CRITBINOM"}:
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        trials = _truncate_nonneg_int(numbers[0], name)
        if isinstance(trials, ErrorValue):
            return trials
        prob, alpha = numbers[1], numbers[2]
        # Excel for Mac 16.118 returns #NUM! for BINOM.INV(6,1,0.75) and
        # CRITBINOM(6,0,0.75) (observed 2026-12-20): probability_s must lie
        # strictly between 0 and 1.
        if not (0.0 < prob < 1.0) or not (0.0 < alpha < 1.0):
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        # Smallest k such that CDF(k) >= alpha
        cumulative = 0.0
        for k in range(trials + 1):
            cumulative += _binom_pmf(k, trials, prob)
            if cumulative >= alpha:
                return _finite_number(float(k))
        return _finite_number(float(trials))

    # ---- Poisson ----
    if name in {"POISSON.DIST", "POISSON"}:
        numbers = _number_arguments(children[:2], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        k = _truncate_nonneg_int(numbers[0], name)
        if isinstance(k, ErrorValue):
            return k
        lam = numbers[1]
        if lam < 0:
            return ErrorValue("#NUM!", f"{name} mean must be non-negative")
        cum = _cumulative_at(children, 2, cells, sheet_name, budget, name)
        if isinstance(cum, ErrorValue):
            return cum
        if cum:
            # CDF = Q(k+1, lam) = 1 - P(k+1, lam)  (upper incomplete)
            return _finite_number(_gamma_q(k + 1.0, lam))
        if lam == 0.0:
            return _finite_number(1.0 if k == 0 else 0.0)
        return _finite_number(math.exp(-lam + k * math.log(lam) - _log_gamma(k + 1)))

    # ---- Chi-square ----
    if name in {"CHISQ.DIST", "CHISQ.DIST.RT", "CHIDIST", "CHISQ.INV", "CHISQ.INV.RT", "CHIINV"}:
        if name == "CHISQ.DIST":
            numbers = _number_arguments(children[:2], cells, sheet_name, budget)
            if isinstance(numbers, ErrorValue):
                return numbers
            x, df_raw = numbers
            if x < 0:
                return ErrorValue("#NUM!", f"{name} arguments are out of domain")
            df = _truncate_df(df_raw, name, max_df=1.0e10)
            if isinstance(df, ErrorValue):
                return df
            cum = _cumulative_at(children, 2, cells, sheet_name, budget, name)
            if isinstance(cum, ErrorValue):
                return cum
            if cum:
                return _finite_number(_gamma_p(df / 2.0, x / 2.0))
            # density
            return _finite_number(
                math.exp(-x / 2.0 + (df / 2.0 - 1.0) * math.log(x) - (df / 2.0) * math.log(2.0) - _log_gamma(df / 2.0))
                if x > 0
                else (0.0 if df != 2 else 0.5)
            )
        if name in {"CHISQ.DIST.RT", "CHIDIST"}:
            numbers = _number_arguments(children, cells, sheet_name, budget)
            if isinstance(numbers, ErrorValue):
                return numbers
            x, df_raw = numbers
            if x < 0:
                return ErrorValue("#NUM!", f"{name} arguments are out of domain")
            df = _truncate_df(df_raw, name, max_df=1.0e10)
            if isinstance(df, ErrorValue):
                return df
            return _finite_number(_gamma_q(df / 2.0, x / 2.0))
        if name == "CHISQ.INV":
            numbers = _number_arguments(children, cells, sheet_name, budget)
            if isinstance(numbers, ErrorValue):
                return numbers
            p, df_raw = numbers
            if not (0.0 < p < 1.0):
                return ErrorValue("#NUM!", f"{name} arguments are out of domain")
            df = _truncate_df(df_raw, name, max_df=1.0e10)
            if isinstance(df, ErrorValue):
                return df
            y = _inv_monotone(lambda t: _gamma_p(df / 2.0, t / 2.0), p, 0.0, max(1.0, df))
            return _finite_number(y)
        # CHISQ.INV.RT / CHIINV: inverse of the right-tail probability.
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        p, df_raw = numbers
        if not (0.0 < p < 1.0):
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        df = _truncate_df(df_raw, name, max_df=1.0e10)
        if isinstance(df, ErrorValue):
            return df
        y = _inv_monotone(lambda t: _gamma_p(df / 2.0, t / 2.0), 1.0 - p, 0.0, max(1.0, df))
        return _finite_number(y)

    # ---- Student t ----
    if name in {"T.DIST", "T.DIST.2T", "T.DIST.RT", "TDIST", "T.INV", "T.INV.2T", "TINV"}:
        if name == "T.DIST":
            numbers = _number_arguments(children[:2], cells, sheet_name, budget)
            if isinstance(numbers, ErrorValue):
                return numbers
            x, df_raw = numbers
            df = _truncate_df(df_raw, name)
            if isinstance(df, ErrorValue):
                return df
            cum = _cumulative_at(children, 2, cells, sheet_name, budget, name)
            if isinstance(cum, ErrorValue):
                return cum
            # CDF via regularized beta
            t2 = x * x
            # Standard: P(T <= x) = 1 - 0.5 * I_{df/(df+x^2)}(df/2, 1/2) when x >= 0
            # and 0.5 * I_{df/(df+x^2)}(df/2, 1/2) when x < 0
            ib = _betai(df / 2.0, 0.5, df / (df + t2))
            cdf = 1.0 - 0.5 * ib if x >= 0 else 0.5 * ib
            if cum:
                return _finite_number(cdf)
            # PDF
            pdf = math.exp(
                _log_gamma((df + 1.0) / 2.0)
                - _log_gamma(df / 2.0)
                - 0.5 * math.log(df * math.pi)
                - ((df + 1.0) / 2.0) * math.log(1.0 + t2 / df)
            )
            return _finite_number(pdf)
        if name in {"T.DIST.RT", "T.DIST.2T", "TDIST"}:
            numbers = _number_arguments(children[:2], cells, sheet_name, budget)
            if isinstance(numbers, ErrorValue):
                return numbers
            x, df_raw = numbers
            df = _truncate_df(df_raw, name)
            if isinstance(df, ErrorValue):
                return df
            if name == "TDIST":
                # TDIST(x,df,tails) with tails 1 or 2; x is |x| documented
                if len(children) != 3:
                    return ErrorValue("#VALUE!", "TDIST requires 3 arguments")
                tails_n = _number_argument(children[2], cells, sheet_name, budget)
                if isinstance(tails_n, ErrorValue):
                    return tails_n
                tails = int(math.floor(tails_n))
                if tails not in (1, 2) or x < 0:
                    return ErrorValue("#NUM!", "TDIST tails must be 1 or 2 and x >= 0")
                ib = _betai(df / 2.0, 0.5, df / (df + x * x))
                one_tail = 0.5 * ib
                return _finite_number(one_tail if tails == 1 else 2.0 * one_tail)
            if name == "T.DIST.2T":
                # Microsoft: x < 0 returns #NUM! (two-tailed uses |x| after the gate).
                if x < 0:
                    return ErrorValue("#NUM!", "T.DIST.2T requires a non-negative x")
                return _finite_number(_betai(df / 2.0, 0.5, df / (df + x * x)))
            ib = _betai(df / 2.0, 0.5, df / (df + x * x))
            # T.DIST.RT: right-tail from x (signed): P(T > x)
            cdf = 1.0 - 0.5 * ib if x >= 0 else 0.5 * ib
            return _finite_number(1.0 - cdf)
        if name in {"T.INV", "T.INV.2T", "TINV"}:
            numbers = _number_arguments(children, cells, sheet_name, budget)
            if isinstance(numbers, ErrorValue):
                return numbers
            p, df_raw = numbers
            df = _truncate_df(df_raw, name)
            if isinstance(df, ErrorValue):
                return df
            # Inverse left-tailed
            def cdf(t: float) -> float:
                ib = _betai(df / 2.0, 0.5, df / (df + t * t))
                return 1.0 - 0.5 * ib if t >= 0 else 0.5 * ib

            if name == "T.INV":
                if not (0.0 < p < 1.0):
                    return ErrorValue("#NUM!", f"{name} probability out of domain")
                return _finite_number(_inv_monotone(cdf, p, -1.0, 1.0))
            if name == "TINV" and 1.0 < p < 2.0:
                # Excel for Mac 16.118 returns TINV(1.5,60) = -0.6786007206481388
                # (observed 2026-12-20): a probability between 1 and 2 gives
                # the negative critical value T.INV(1 - p/2, df).
                return _finite_number(_inv_monotone(cdf, 1.0 - p / 2.0, -1.0, 1.0))
            # two-tailed: p is two-tail probability; return positive critical value
            if not (0.0 < p < 1.0):
                return ErrorValue("#NUM!", f"{name} probability out of domain")
            # Find x>0 such that 2*P(T>x) = p => P(T>x)=p/2 => CDF = 1 - p/2
            target = 1.0 - p / 2.0

            def cdf_pos(t: float) -> float:
                ib = _betai(df / 2.0, 0.5, df / (df + t * t))
                return 1.0 - 0.5 * ib

            return _finite_number(_inv_monotone(cdf_pos, target, 0.0, 1.0))

    # ---- F ----
    if name in {"F.DIST", "F.DIST.RT", "FDIST", "F.INV", "F.INV.RT", "FINV"}:
        if name == "F.DIST":
            numbers = _number_arguments(children[:3], cells, sheet_name, budget)
            if isinstance(numbers, ErrorValue):
                return numbers
            x, df1_raw, df2_raw = numbers
            if x < 0:
                return ErrorValue("#NUM!", f"{name} arguments are out of domain")
            df1 = _truncate_df(df1_raw, name)
            if isinstance(df1, ErrorValue):
                return df1
            df2 = _truncate_df(df2_raw, name)
            if isinstance(df2, ErrorValue):
                return df2
            cum = _cumulative_at(children, 3, cells, sheet_name, budget, name)
            if isinstance(cum, ErrorValue):
                return cum
            # CDF = I_{df1*x/(df1*x+df2)}(df1/2, df2/2)
            y = (df1 * x) / (df1 * x + df2) if x > 0 or df1 * x + df2 != 0 else 0.0
            if cum:
                return _finite_number(_betai(df1 / 2.0, df2 / 2.0, y))
            if x == 0:
                if df1 > 2:
                    return _finite_number(0.0)
                if df1 == 2:
                    return _finite_number(1.0)
                return ErrorValue("#NUM!", f"{name} density diverges at zero for df1 < 2")
            # PDF
            pdf = math.exp(
                _log_gamma((df1 + df2) / 2.0)
                - _log_gamma(df1 / 2.0)
                - _log_gamma(df2 / 2.0)
                + (df1 / 2.0) * math.log(df1 / df2)
                + (df1 / 2.0 - 1.0) * math.log(x)
                - ((df1 + df2) / 2.0) * math.log(1.0 + df1 * x / df2)
            )
            return _finite_number(pdf)
        if name in {"F.DIST.RT", "FDIST"}:
            numbers = _number_arguments(children, cells, sheet_name, budget)
            if isinstance(numbers, ErrorValue):
                return numbers
            x, df1_raw, df2_raw = numbers
            if x < 0:
                return ErrorValue("#NUM!", f"{name} arguments are out of domain")
            df1 = _truncate_df(df1_raw, name)
            if isinstance(df1, ErrorValue):
                return df1
            df2 = _truncate_df(df2_raw, name)
            if isinstance(df2, ErrorValue):
                return df2
            y = (df1 * x) / (df1 * x + df2)
            return _finite_number(1.0 - _betai(df1 / 2.0, df2 / 2.0, y))
        if name == "F.INV":
            numbers = _number_arguments(children, cells, sheet_name, budget)
            if isinstance(numbers, ErrorValue):
                return numbers
            p, df1_raw, df2_raw = numbers
            if not (0.0 < p < 1.0):
                return ErrorValue("#NUM!", f"{name} arguments are out of domain")
            df1 = _truncate_df(df1_raw, name)
            if isinstance(df1, ErrorValue):
                return df1
            df2 = _truncate_df(df2_raw, name)
            if isinstance(df2, ErrorValue):
                return df2

            def cdf(t: float) -> float:
                y = (df1 * t) / (df1 * t + df2)
                return _betai(df1 / 2.0, df2 / 2.0, y)

            return _finite_number(_inv_monotone(cdf, p, 0.0, 1.0))
        # F.INV.RT / FINV
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        p, df1_raw, df2_raw = numbers
        if not (0.0 < p < 1.0):
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        df1 = _truncate_df(df1_raw, name)
        if isinstance(df1, ErrorValue):
            return df1
        df2 = _truncate_df(df2_raw, name)
        if isinstance(df2, ErrorValue):
            return df2

        def cdf(t: float) -> float:
            y = (df1 * t) / (df1 * t + df2)
            return _betai(df1 / 2.0, df2 / 2.0, y)

        return _finite_number(_inv_monotone(cdf, 1.0 - p, 0.0, 1.0))

    # ---- Confidence ----
    if name in {"CONFIDENCE.NORM", "CONFIDENCE", "CONFIDENCE.T"}:
        numbers = _number_arguments(children, cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        alpha, sigma, size = numbers
        if not (0.0 < alpha < 1.0) or sigma <= 0 or size < 1:
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        n = math.floor(size)
        if n < 1:
            return ErrorValue("#NUM!", f"{name} size must be at least 1")
        se = sigma / math.sqrt(n)
        if name == "CONFIDENCE.T":
            if n < 2:
                return ErrorValue("#NUM!", "CONFIDENCE.T requires size >= 2")
            df = n - 1.0
            target = 1.0 - alpha / 2.0

            def cdf_pos(t: float) -> float:
                ib = _betai(df / 2.0, 0.5, df / (df + t * t))
                return 1.0 - 0.5 * ib

            crit = _inv_monotone(cdf_pos, target, 0.0, 1.0)
            return _finite_number(crit * se)
        return _finite_number(_normal_inv(1.0 - alpha / 2.0) * se)

    if name == "BINOM.DIST.RANGE":
        numbers = _number_arguments(children[:3], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        trials = _truncate_nonneg_int(numbers[0], name)
        if isinstance(trials, ErrorValue):
            return trials
        prob = numbers[1]
        number_s = _truncate_nonneg_int(numbers[2], name)
        if isinstance(number_s, ErrorValue):
            return number_s
        number_s2 = number_s
        if len(children) == 4:
            end = _number_argument(children[3], cells, sheet_name, budget)
            if isinstance(end, ErrorValue):
                return end
            number_s2 = _truncate_nonneg_int(end, name)
            if isinstance(number_s2, ErrorValue):
                return number_s2
        if (
            not (0.0 <= prob <= 1.0)
            or number_s > trials
            or number_s2 > trials
            or number_s2 < number_s
        ):
            return ErrorValue("#NUM!", "BINOM.DIST.RANGE arguments are out of domain")

        def binom_cdf(k: int) -> float:
            if k < 0:
                return 0.0
            if k >= trials:
                return 1.0
            return _betai(trials - k, k + 1, 1.0 - prob)

        return _finite_number(binom_cdf(number_s2) - binom_cdf(number_s - 1))

    # ---- Hypergeometric ----
    if name in {"HYPGEOM.DIST", "HYPGEOMDIST"}:
        numbers = _number_arguments(children[:4], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        sample_s = _truncate_nonneg_int(numbers[0], name)
        if isinstance(sample_s, ErrorValue):
            return sample_s
        number_sample = _truncate_nonneg_int(numbers[1], name)
        if isinstance(number_sample, ErrorValue):
            return number_sample
        population_s = _truncate_nonneg_int(numbers[2], name)
        if isinstance(population_s, ErrorValue):
            return population_s
        number_pop = _truncate_nonneg_int(numbers[3], name)
        if isinstance(number_pop, ErrorValue):
            return number_pop
        if (
            number_sample <= 0
            or number_sample > number_pop
            or population_s <= 0
            or population_s > number_pop
            or number_pop <= 0
        ):
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        lower = max(0, number_sample - (number_pop - population_s))
        upper = min(number_sample, population_s)
        if sample_s < lower or sample_s > upper:
            return ErrorValue("#NUM!", f"{name} sample_s is out of domain")
        cum = False
        if name == "HYPGEOM.DIST":
            cum = _cumulative_at(children, 4, cells, sheet_name, budget, name)
            if isinstance(cum, ErrorValue):
                return cum

        def hypgeom_pmf(k: int) -> float:
            return math.exp(
                _log_gamma(population_s + 1)
                - _log_gamma(k + 1)
                - _log_gamma(population_s - k + 1)
                + _log_gamma(number_pop - population_s + 1)
                - _log_gamma(number_sample - k + 1)
                - _log_gamma(number_pop - population_s - (number_sample - k) + 1)
                - _log_gamma(number_pop + 1)
                + _log_gamma(number_sample + 1)
                + _log_gamma(number_pop - number_sample + 1)
            )

        if cum:
            total = 0.0
            for k in range(lower, sample_s + 1):
                total += hypgeom_pmf(k)
            return _finite_number(total)
        return _finite_number(hypgeom_pmf(sample_s))

    # ---- Negative binomial ----
    if name in {"NEGBINOM.DIST", "NEGBINOMDIST"}:
        numbers = _number_arguments(children[:3], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        number_f = _truncate_nonneg_int(numbers[0], name)
        if isinstance(number_f, ErrorValue):
            return number_f
        number_s = _truncate_nonneg_int(numbers[1], name)
        if isinstance(number_s, ErrorValue):
            return number_s
        prob = numbers[2]
        if number_s < 1 or not (0.0 <= prob <= 1.0):
            return ErrorValue("#NUM!", f"{name} arguments are out of domain")
        cum = False
        if name == "NEGBINOM.DIST":
            cum = _cumulative_at(children, 3, cells, sheet_name, budget, name)
            if isinstance(cum, ErrorValue):
                return cum

        def negbinom_pmf(failures: int) -> float:
            if prob == 0.0:
                return 0.0
            if prob == 1.0:
                return 1.0 if failures == 0 else 0.0
            return math.exp(
                _log_gamma(failures + number_s)
                - _log_gamma(failures + 1)
                - _log_gamma(number_s)
                + number_s * math.log(prob)
                + failures * math.log(1.0 - prob)
            )

        if cum:
            total = 0.0
            for failures in range(0, number_f + 1):
                total += negbinom_pmf(failures)
            return _finite_number(total)
        return _finite_number(negbinom_pmf(number_f))

    return ErrorValue("#NAME?", f"unsupported statistical function {name}")


def _collect_reference_numbers(
    child: _Node,
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> list[float] | ErrorValue:
    """Numbers from a reference or array; text/logical/blank cells are skipped."""
    evaluated = _eval(child, cells, sheet_name, budget)
    if isinstance(evaluated, ErrorValue):
        return evaluated
    numbers: list[float] = []
    for value in _flatten((_dereference(evaluated),)):
        if isinstance(value, ErrorValue):
            return value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            listed = _binary64(value)
            if isinstance(listed, ErrorValue):
                return listed
            numbers.append(listed)
    return numbers


def _percentile_inclusive(ordered: list[float], k: float) -> float:
    """PERCENTILE.INC / PERCENTILE interpolation at index k*(n-1)."""
    if len(ordered) == 1:
        return ordered[0]
    position = k * (len(ordered) - 1)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] + weight * (ordered[upper] - ordered[lower])


def _percentile_exclusive(ordered: list[float], k: float) -> float | ErrorValue:
    """PERCENTILE.EXC interpolation at index k*(n+1); out-of-range k is #NUM!.

    Valid k includes the endpoints 1/(n+1) and n/(n+1), which return the
    minimum and maximum. Values strictly outside that closed exclusive-rank
    window cannot be interpolated and return #NUM!.
    """
    count = len(ordered)
    # h = k*(n+1) in 1-based rank space; accept 1 <= h <= n.
    if k < 1.0 / (count + 1) or k > count / (count + 1):
        return ErrorValue("#NUM!", "PERCENTILE.EXC k is outside the exclusive range")
    position = k * (count + 1) - 1.0
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower < 0 or upper >= count:
        return ErrorValue("#NUM!", "PERCENTILE.EXC k is outside the exclusive range")
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] + weight * (ordered[upper] - ordered[lower])


def _percentile_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """PERCENTILE*/QUARTILE*/PERCENTRANK* over a numeric array."""
    if name.startswith("PERCENTRANK"):
        arity_error = _arity_range(name, 2, 3, len(children))
    else:
        arity_error = _arity_range(name, 2, 2, len(children))
    if arity_error is not None:
        return arity_error
    numbers = _collect_reference_numbers(children[0], cells, sheet_name, budget)
    if isinstance(numbers, ErrorValue):
        return numbers
    if not numbers:
        return ErrorValue("#NUM!", f"{name} has no numbers")
    ordered = sorted(numbers)

    if name in {"PERCENTILE.INC", "PERCENTILE", "PERCENTILE.EXC"}:
        k = _number_argument(children[1], cells, sheet_name, budget)
        if isinstance(k, ErrorValue):
            return k
        if k < 0 or k > 1:
            return ErrorValue("#NUM!", f"{name} k must be between 0 and 1")
        if name == "PERCENTILE.EXC":
            result = _percentile_exclusive(ordered, k)
            return result if isinstance(result, ErrorValue) else _finite_number(result)
        return _finite_number(_percentile_inclusive(ordered, k))

    if name in {"QUARTILE.INC", "QUARTILE", "QUARTILE.EXC"}:
        quart = _number_argument(children[1], cells, sheet_name, budget)
        if isinstance(quart, ErrorValue):
            return quart
        q = int(math.floor(quart))
        if name == "QUARTILE.EXC":
            if q not in (1, 2, 3):
                return ErrorValue("#NUM!", "QUARTILE.EXC quart must be 1, 2 or 3")
            result = _percentile_exclusive(ordered, q / 4.0)
            return result if isinstance(result, ErrorValue) else _finite_number(result)
        if q < 0 or q > 4:
            return ErrorValue("#NUM!", f"{name} quart must be between 0 and 4")
        return _finite_number(_percentile_inclusive(ordered, q / 4.0))

    # PERCENTRANK* (PERCENTRANK compatibility alias matches PERCENTRANK.INC).
    x = _number_argument(children[1], cells, sheet_name, budget)
    if isinstance(x, ErrorValue):
        return x
    significance = 3
    if len(children) == 3:
        sig = _number_argument(children[2], cells, sheet_name, budget)
        if isinstance(sig, ErrorValue):
            return sig
        significance = int(math.floor(sig))
        if significance < 1:
            return ErrorValue("#NUM!", f"{name} significance must be at least 1")
    if x < ordered[0] or x > ordered[-1]:
        return ErrorValue("#N/A", f"{name} value is outside the data")
    count = len(ordered)
    below = sum(1 for value in ordered if value < x)
    equal = sum(1 for value in ordered if value == x)
    exclusive = name == "PERCENTRANK.EXC"
    if equal:
        if exclusive:
            rank = (below + 1) / (count + 1)
        else:
            rank = 0.0 if count == 1 else below / (count - 1)
    else:
        lower = ordered[below - 1]
        upper = ordered[below]
        fraction = (x - lower) / (upper - lower)
        if exclusive:
            rank = (below + fraction) / (count + 1)
        else:
            rank = (below - 1 + fraction) / (count - 1) if count > 1 else 0.0
    scale = 10**significance
    return _finite_number(math.floor(rank * scale) / scale)


def _regression_parts(
    ys: list[float], xs: list[float]
) -> tuple[float, float, float, float, float, float] | ErrorValue:
    """Shared SLOPE-family sums: n, mean_x, mean_y, ss_x, ss_y, ss_xy."""
    if len(ys) != len(xs) or not ys:
        return ErrorValue("#N/A", "regression arrays have different lengths")
    count = len(ys)
    mean_x = sum(xs) / count
    mean_y = sum(ys) / count
    ss_x = sum((x - mean_x) * (x - mean_x) for x in xs)
    ss_y = sum((y - mean_y) * (y - mean_y) for y in ys)
    ss_xy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
    return count, mean_x, mean_y, ss_x, ss_y, ss_xy


def _regression_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """SLOPE-family, CORREL/PEARSON and COVARIANCE* over paired arrays."""
    if name in {"FORECAST", "FORECAST.LINEAR"}:
        arity_error = _arity_range(name, 3, 3, len(children))
        if arity_error is not None:
            return arity_error
        x = _number_argument(children[0], cells, sheet_name, budget)
        if isinstance(x, ErrorValue):
            return x
        pairs = _sumx_pairs(children[1], children[2], cells, sheet_name, budget)
        if isinstance(pairs, ErrorValue):
            return pairs
        if not pairs:
            return ErrorValue("#N/A", f"{name} has no numeric pairs")
        ys = [y for y, _ in pairs]
        xs = [x_val for _, x_val in pairs]
        parts = _regression_parts(ys, xs)
        if isinstance(parts, ErrorValue):
            return parts
        _count, mean_x, mean_y, ss_x, _ss_y, ss_xy = parts
        if ss_x == 0:
            return ErrorValue("#DIV/0!", f"{name} known_x's have zero variance")
        slope = ss_xy / ss_x
        intercept = mean_y - slope * mean_x
        return _finite_number(intercept + slope * x)

    arity_error = _arity_range(name, 2, 2, len(children))
    if arity_error is not None:
        return arity_error
    # SLOPE/INTERCEPT/... take known_y's then known_x's.
    pairs = _sumx_pairs(children[0], children[1], cells, sheet_name, budget)
    if isinstance(pairs, ErrorValue):
        return pairs
    if not pairs:
        empty = (
            ErrorValue("#DIV/0!", f"{name} has no numeric pairs")
            if name in {"COVARIANCE.P", "COVARIANCE.S", "COVAR", "CORREL", "PEARSON"}
            else ErrorValue("#N/A", f"{name} has no numeric pairs")
        )
        return empty
    ys = [left for left, _ in pairs]
    xs = [right for _, right in pairs]
    parts = _regression_parts(ys, xs)
    if isinstance(parts, ErrorValue):
        return parts
    count, mean_x, mean_y, ss_x, ss_y, ss_xy = parts
    if name in {"SLOPE", "INTERCEPT", "STEYX"}:
        if ss_x == 0:
            return ErrorValue("#DIV/0!", f"{name} known_x's have zero variance")
        slope = ss_xy / ss_x
        if name == "SLOPE":
            return _finite_number(slope)
        if name == "INTERCEPT":
            return _finite_number(mean_y - slope * mean_x)
        if count < 3:
            return ErrorValue("#DIV/0!", "STEYX needs at least three pairs")
        residual = ss_y - slope * ss_xy
        return _finite_number(math.sqrt(residual / (count - 2)))
    if name in {"CORREL", "PEARSON", "RSQ"}:
        if ss_x == 0 or ss_y == 0:
            return ErrorValue("#DIV/0!", f"{name} requires positive variance")
        correl = ss_xy / math.sqrt(ss_x * ss_y)
        return _finite_number(correl * correl if name == "RSQ" else correl)
    # Covariance
    if count < (2 if name in {"COVARIANCE.S"} else 1):
        return ErrorValue("#DIV/0!", f"{name} needs more pairs")
    divisor = count - 1 if name == "COVARIANCE.S" else count
    return _finite_number(ss_xy / divisor)


def _student_p_value(t_abs: float, df: float, tails: int) -> float:
    """One- or two-tailed Student probability for a non-negative t statistic."""
    ib = _betai(df / 2.0, 0.5, df / (df + t_abs * t_abs))
    one_tail = 0.5 * ib
    return one_tail if tails == 1 else 2.0 * one_tail


def _hypothesis_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """CHISQ.TEST, T.TEST, F.TEST, Z.TEST and compatibility aliases."""
    if name in {"Z.TEST", "ZTEST"}:
        arity_error = _arity_range(name, 2, 3, len(children))
        if arity_error is not None:
            return arity_error
        numbers = _collect_reference_numbers(children[0], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        if not numbers:
            return ErrorValue("#N/A", f"{name} array is empty")
        x = _number_argument(children[1], cells, sheet_name, budget)
        if isinstance(x, ErrorValue):
            return x
        count = len(numbers)
        mean = sum(numbers) / count
        if len(children) == 3:
            sigma = _number_argument(children[2], cells, sheet_name, budget)
            if isinstance(sigma, ErrorValue):
                return sigma
            if sigma <= 0:
                return ErrorValue("#NUM!", f"{name} sigma must be positive")
        else:
            if count < 2:
                return ErrorValue("#DIV/0!", f"{name} needs more numbers")
            # delta * delta (not ** 2): multiply overflows to infinity rather than
            # OverflowError. A non-finite sample variance is #NUM!, matching
            # _variance_or_stdev; variance <= 0 stays #DIV/0!.
            squares = 0.0
            for number in numbers:
                delta = number - mean
                squares += delta * delta
            variance = squares / (count - 1)
            if not math.isfinite(variance):
                return ErrorValue("#NUM!", "result is outside the supported numeric range")
            if variance <= 0:
                return ErrorValue("#DIV/0!", f"{name} sample variance is zero")
            sigma = math.sqrt(variance)
        z = (mean - x) / (sigma / math.sqrt(count))
        return _finite_number(1.0 - _normal_cdf(z))

    if name in {"CHISQ.TEST", "CHITEST"}:
        arity_error = _arity_range(name, 2, 2, len(children))
        if arity_error is not None:
            return arity_error
        actual_matrix = _value_matrix(_eval(children[0], cells, sheet_name, budget))
        expected_matrix = _value_matrix(_eval(children[1], cells, sheet_name, budget))
        if len(actual_matrix) != len(expected_matrix) or any(
            len(left) != len(right) for left, right in zip(actual_matrix, expected_matrix, strict=True)
        ):
            return ErrorValue("#N/A", f"{name} ranges have different shapes")
        rows = len(actual_matrix)
        cols = len(actual_matrix[0]) if rows else 0
        if rows == 0 or cols == 0 or (rows == 1 and cols == 1):
            return ErrorValue("#N/A", f"{name} needs a contingency table")
        chi2 = 0.0
        for actual_row, expected_row in zip(actual_matrix, expected_matrix, strict=True):
            for actual_value, expected_value in zip(actual_row, expected_row, strict=True):
                if isinstance(actual_value, ErrorValue):
                    return actual_value
                if isinstance(expected_value, ErrorValue):
                    return expected_value
                if not (
                    isinstance(actual_value, (int, float))
                    and not isinstance(actual_value, bool)
                    and isinstance(expected_value, (int, float))
                    and not isinstance(expected_value, bool)
                ):
                    return ErrorValue("#VALUE!", f"{name} requires numeric cells")
                actual_number = _binary64(actual_value)
                if isinstance(actual_number, ErrorValue):
                    return actual_number
                expected_number = _binary64(expected_value)
                if isinstance(expected_number, ErrorValue):
                    return expected_number
                if expected_number == 0:
                    return ErrorValue("#DIV/0!", f"{name} expected frequency is zero")
                delta = actual_number - expected_number
                chi2 += delta * delta / expected_number
        if rows > 1 and cols > 1:
            df = (rows - 1) * (cols - 1)
        else:
            df = (cols - 1) if rows == 1 else (rows - 1)
        return _finite_number(_gamma_q(df / 2.0, chi2 / 2.0))

    if name in {"F.TEST", "FTEST"}:
        arity_error = _arity_range(name, 2, 2, len(children))
        if arity_error is not None:
            return arity_error
        left = _collect_reference_numbers(children[0], cells, sheet_name, budget)
        if isinstance(left, ErrorValue):
            return left
        right = _collect_reference_numbers(children[1], cells, sheet_name, budget)
        if isinstance(right, ErrorValue):
            return right
        if len(left) < 2 or len(right) < 2:
            return ErrorValue("#DIV/0!", f"{name} needs at least two numbers in each array")
        mean_l = sum(left) / len(left)
        mean_r = sum(right) / len(right)
        var_l = sum((number - mean_l) * (number - mean_l) for number in left) / (len(left) - 1)
        var_r = sum((number - mean_r) * (number - mean_r) for number in right) / (len(right) - 1)
        if var_l == 0 or var_r == 0:
            return ErrorValue("#DIV/0!", f"{name} variance is zero")
        df1 = float(len(left) - 1)
        df2 = float(len(right) - 1)
        f_stat = var_l / var_r
        y = (df1 * f_stat) / (df1 * f_stat + df2)
        cdf = _betai(df1 / 2.0, df2 / 2.0, y)
        return _finite_number(min(1.0, 2.0 * min(cdf, 1.0 - cdf)))

    # T.TEST / TTEST
    arity_error = _arity_range(name, 4, 4, len(children))
    if arity_error is not None:
        return arity_error
    left = _collect_reference_numbers(children[0], cells, sheet_name, budget)
    if isinstance(left, ErrorValue):
        return left
    right = _collect_reference_numbers(children[1], cells, sheet_name, budget)
    if isinstance(right, ErrorValue):
        return right
    tails_n = _number_argument(children[2], cells, sheet_name, budget)
    if isinstance(tails_n, ErrorValue):
        return tails_n
    type_n = _number_argument(children[3], cells, sheet_name, budget)
    if isinstance(type_n, ErrorValue):
        return type_n
    tails = int(math.floor(tails_n))
    test_type = int(math.floor(type_n))
    if tails not in (1, 2):
        return ErrorValue("#NUM!", f"{name} tails must be 1 or 2")
    if test_type not in (1, 2, 3):
        return ErrorValue("#NUM!", f"{name} type must be 1, 2 or 3")
    if test_type == 1:
        if len(left) != len(right) or not left:
            return ErrorValue("#N/A", f"{name} paired arrays must match")
        diffs = [a - b for a, b in zip(left, right, strict=True)]
        count = len(diffs)
        if count < 2:
            return ErrorValue("#DIV/0!", f"{name} needs more pairs")
        mean = sum(diffs) / count
        variance = sum((diff - mean) * (diff - mean) for diff in diffs) / (count - 1)
        if variance <= 0:
            return ErrorValue("#DIV/0!", f"{name} paired variance is zero")
        t_stat = abs(mean / math.sqrt(variance / count))
        return _finite_number(_student_p_value(t_stat, count - 1.0, tails))
    if len(left) < 2 or len(right) < 2:
        return ErrorValue("#DIV/0!", f"{name} needs at least two numbers in each array")
    mean_l = sum(left) / len(left)
    mean_r = sum(right) / len(right)
    var_l = sum((number - mean_l) * (number - mean_l) for number in left) / (len(left) - 1)
    var_r = sum((number - mean_r) * (number - mean_r) for number in right) / (len(right) - 1)
    if test_type == 2:
        df = float(len(left) + len(right) - 2)
        pooled = ((len(left) - 1) * var_l + (len(right) - 1) * var_r) / df
        if pooled <= 0:
            return ErrorValue("#DIV/0!", f"{name} pooled variance is zero")
        t_stat = abs(mean_l - mean_r) / math.sqrt(pooled * (1.0 / len(left) + 1.0 / len(right)))
        return _finite_number(_student_p_value(t_stat, df, tails))
    # Welch
    se2 = var_l / len(left) + var_r / len(right)
    if se2 <= 0:
        return ErrorValue("#DIV/0!", f"{name} Welch variance is zero")
    t_stat = abs(mean_l - mean_r) / math.sqrt(se2)
    df = (se2 * se2) / (
        (var_l / len(left)) * (var_l / len(left)) / (len(left) - 1) + (var_r / len(right)) * (var_r / len(right)) / (len(right) - 1)
    )
    return _finite_number(_student_p_value(t_stat, df, tails))


def _fisher_trimmean_mode_mult_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """FISHER, FISHERINV, TRIMMEAN and MODE.MULT."""
    if name in {"FISHER", "FISHERINV"}:
        arity_error = _arity_range(name, 1, 1, len(children))
        if arity_error is not None:
            return arity_error
        number = _number_argument(children[0], cells, sheet_name, budget)
        if isinstance(number, ErrorValue):
            return number
        if name == "FISHER":
            if number <= -1 or number >= 1:
                return ErrorValue("#NUM!", "FISHER requires |x| < 1")
            return _finite_number(0.5 * math.log((1.0 + number) / (1.0 - number)))
        return _finite_number((math.exp(2.0 * number) - 1.0) / (math.exp(2.0 * number) + 1.0))

    if name == "TRIMMEAN":
        arity_error = _arity_range(name, 2, 2, len(children))
        if arity_error is not None:
            return arity_error
        numbers = _collect_reference_numbers(children[0], cells, sheet_name, budget)
        if isinstance(numbers, ErrorValue):
            return numbers
        # Also accept direct number lists via _collect_numbers when the first
        # argument is not a reference: TRIMMEAN usually takes a range.
        if not numbers:
            collected: list[float] = []
            error = _collect_numbers(children[0], cells, sheet_name, budget, collected)
            if error is not None:
                return error
            numbers = collected
        percent = _number_argument(children[1], cells, sheet_name, budget)
        if isinstance(percent, ErrorValue):
            return percent
        if not numbers or percent < 0 or percent >= 1:
            return ErrorValue("#NUM!", "TRIMMEAN arguments are out of domain")
        discard = int(math.floor(len(numbers) * percent / 2.0))
        if 2 * discard >= len(numbers):
            return ErrorValue("#NUM!", "TRIMMEAN discards the whole sample")
        ordered = sorted(numbers)
        kept = ordered[discard : len(ordered) - discard]
        return _finite_number(sum(kept) / len(kept))

    # MODE.MULT: vertical array of every mode that shares the highest frequency.
    arity_error = _arity_range(name, 1, 254, len(children))
    if arity_error is not None:
        return arity_error
    numbers: list[float] = []
    for child in children:
        error = _collect_numbers(child, cells, sheet_name, budget, numbers)
        if error is not None:
            return error
    counts: dict[float, list[int]] = {}
    for index, number in enumerate(numbers):
        entry = counts.setdefault(number, [0, index])
        entry[0] += 1
    best = max((entry[0] for entry in counts.values()), default=0)
    if best < 2:
        return ErrorValue("#N/A", "MODE.MULT found no repeated number")
    modes = sorted(
        (number for number, entry in counts.items() if entry[0] == best),
        key=lambda number: counts[number][1],
    )
    return _formula_array_result(tuple((mode,) for mode in modes))


_FISHER_TRIM_MODE_NAMES = {"FISHER", "FISHERINV", "TRIMMEAN", "MODE.MULT"}


def _header_key(value: object) -> str | None:
    """Case-folded text header used to pair criteria columns with database fields."""
    if isinstance(value, str) and value != "":
        return value.casefold()
    return None


def _parse_database_criterion(value: object) -> _Criterion | ErrorValue | None:
    """Database criteria: blanks are unconstrained; bare text is a begins-with match."""
    if value is None or value == "":
        return None
    if isinstance(value, str) and not re.match(r"^(<=|>=|<>|=|<|>)", value, re.DOTALL):
        if not any(character in value for character in "*?~"):
            return _parse_criterion(f"{value}*")
    return _parse_criterion(value)


def _database_field_index(
    name: str,
    field: object,
    headers: list[object],
) -> int | ErrorValue:
    """Resolve a 1-based column index or header label to a zero-based field index."""
    if isinstance(field, ErrorValue):
        return field
    if isinstance(field, (int, float)) and not isinstance(field, bool):
        number = _binary64(field)
        if isinstance(number, ErrorValue):
            return number
        index = int(math.trunc(number))
        if index < 1 or index > len(headers):
            return ErrorValue("#VALUE!", f"{name} field index is out of range")
        return index - 1
    if isinstance(field, str):
        key = field.casefold()
        for index, header in enumerate(headers):
            if _header_key(header) == key:
                return index
        return ErrorValue("#VALUE!", f"{name} field label was not found")
    return ErrorValue("#VALUE!", f"{name} field must be a label or column index")


def _database_matching_values(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> list[object] | ErrorValue:
    """Field values from database records that match the criteria range."""
    arity_error = _arity_range(name, 3, 3, len(children))
    if arity_error is not None:
        return arity_error
    database_value = _eval(children[0], cells, sheet_name, budget)
    if isinstance(database_value, ErrorValue):
        return database_value
    database_range = _as_range(database_value, name)
    if isinstance(database_range, ErrorValue):
        return database_range
    field_value = _dereference(_eval(children[1], cells, sheet_name, budget))
    if isinstance(field_value, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", f"{name} field must be a single value")
    criteria_value = _eval(children[2], cells, sheet_name, budget)
    if isinstance(criteria_value, ErrorValue):
        return criteria_value
    criteria_range = _as_range(criteria_value, name)
    if isinstance(criteria_range, ErrorValue):
        return criteria_range
    if database_range.rows < 2 or criteria_range.rows < 2:
        return ErrorValue("#VALUE!", f"{name} requires a header row and at least one data row")

    db_headers = list(database_range.values[: database_range.columns])
    field_index = _database_field_index(name, field_value, db_headers)
    if isinstance(field_index, ErrorValue):
        return field_index

    criteria_headers = [
        criteria_range.values[column] for column in range(criteria_range.columns)
    ]
    header_map: list[int | None] = []
    for header in criteria_headers:
        key = _header_key(header)
        if key is None:
            header_map.append(None)
            continue
        match = next(
            (
                index
                for index, db_header in enumerate(db_headers)
                if _header_key(db_header) == key
            ),
            None,
        )
        # Non-matching headers are computed-criteria columns; deferred in this batch.
        header_map.append(match)

    matched: list[object] = []
    for record in range(1, database_range.rows):
        record_offset = record * database_range.columns
        row_matches = False
        for criteria_row in range(1, criteria_range.rows):
            criteria_offset = criteria_row * criteria_range.columns
            and_match = True
            for column, db_column in enumerate(header_map):
                if db_column is None:
                    continue
                criterion = _parse_database_criterion(
                    criteria_range.values[criteria_offset + column]
                )
                if isinstance(criterion, ErrorValue):
                    return criterion
                if criterion is None:
                    continue
                result = _criterion_matches(
                    database_range.values[record_offset + db_column],
                    criterion,
                    budget,
                )
                if isinstance(result, ErrorValue):
                    return result
                if not result:
                    and_match = False
                    break
            if and_match:
                # A fully blank criteria row matches every record (entire-column ops).
                row_matches = True
                break
        if row_matches:
            matched.append(database_range.values[record_offset + field_index])
    return matched


def _database_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """Excel database aggregate family over a criteria range (OR of AND rows)."""
    matched = _database_matching_values(name, children, cells, sheet_name, budget)
    if isinstance(matched, ErrorValue):
        return matched
    if name == "DGET":
        if not matched:
            return ErrorValue("#VALUE!", "DGET found no matching record")
        if len(matched) > 1:
            return ErrorValue("#NUM!", "DGET found more than one matching record")
        value = matched[0]
        return 0.0 if value is None else value
    if name == "DCOUNTA":
        return float(sum(1 for value in matched if value is not None and value != ""))
    if name == "DCOUNT":
        return float(
            sum(
                1
                for value in matched
                if isinstance(value, (int, float)) and not isinstance(value, bool)
            )
        )

    numbers: list[float] = []
    for value in matched:
        if isinstance(value, ErrorValue):
            return value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            number = _binary64(value)
            if isinstance(number, ErrorValue):
                return number
            numbers.append(number)

    if name == "DSUM":
        return _finite_number(sum(numbers))
    if name == "DPRODUCT":
        if not numbers:
            return 0.0
        product = 1.0
        for number in numbers:
            product *= number
        return _finite_number(product)
    if name == "DAVERAGE":
        if not numbers:
            return ErrorValue("#DIV/0!", "DAVERAGE has no numeric matches")
        return _finite_number(sum(numbers) / len(numbers))
    if name == "DMAX":
        return _finite_number(max(numbers)) if numbers else 0.0
    if name == "DMIN":
        return _finite_number(min(numbers)) if numbers else 0.0
    if name in {"DSTDEV", "DVAR"}:
        return _variance_or_stdev(
            numbers,
            sample=True,
            as_stdev=name == "DSTDEV",
            empty_error=ErrorValue("#DIV/0!", f"{name} needs at least two numbers"),
        )
    return _variance_or_stdev(
        numbers,
        sample=False,
        as_stdev=name == "DSTDEVP",
        empty_error=ErrorValue("#DIV/0!", f"{name} needs at least one number"),
    )


def _optional_logical_argument(
    child: _Node | None,
    default: bool,
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
    name: str,
) -> bool | ErrorValue:
    """TRUE/FALSE optional flag; omitted slots keep ``default``."""
    if child is None or child.kind == "missing":
        return default
    value = _dereference(_eval(child, cells, sheet_name, budget))
    if isinstance(value, ErrorValue):
        return value
    if isinstance(value, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", f"{name} flags must be scalar")
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    return ErrorValue("#VALUE!", f"{name} flags must be logical")


def _collect_regression_matrix(
    child: _Node | None,
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> list[list[float]] | ErrorValue:
    """Collect known_y / known_x as a rectangular numeric matrix."""
    if child is None or child.kind == "missing":
        return ErrorValue("#VALUE!", "regression array is missing")
    matrix = _value_matrix(_eval(child, cells, sheet_name, budget))
    if not matrix or not matrix[0]:
        return ErrorValue("#N/A", "regression arrays are empty")
    width = len(matrix[0])
    rows: list[list[float]] = []
    for row in matrix:
        if len(row) != width:
            return ErrorValue("#VALUE!", "regression arrays must be rectangular")
        numbers: list[float] = []
        for value in row:
            if isinstance(value, ErrorValue):
                return value
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                return ErrorValue("#VALUE!", "regression arrays require numbers")
            number = _binary64(value)
            if isinstance(number, ErrorValue):
                return number
            numbers.append(number)
        rows.append(numbers)
    return rows


def _regression_observation_design(
    ys_matrix: list[list[float]],
    xs_matrix: list[list[float]] | None,
) -> tuple[list[float], list[list[float]], bool] | ErrorValue:
    """Map known_y / known_x shapes to observation vectors and predictor rows.

    Column known_y's with multi-column known_x's (or row known_y's with
    multi-row known_x's) are multiple regression. Equal-length single-predictor
    vectors keep the one-variable path even when orientations differ (column-y
    with row-x, or row-y with column-x). Other equal-size shapes stay
    single-variable after flattening, matching Microsoft's one-variable rule.
    The third return value is True when known_y's were a single column (used to
    orient multi-x TREND/GROWTH predictions).
    """
    y_rows = len(ys_matrix)
    y_cols = len(ys_matrix[0]) if y_rows else 0
    if y_rows == 0 or y_cols == 0:
        return ErrorValue("#N/A", "regression arrays are empty")

    if y_cols == 1:
        ys = [row[0] for row in ys_matrix]
        if xs_matrix is None:
            return ys, [[float(index)] for index in range(1, len(ys) + 1)], True
        # Column known_y with a single-predictor row known_x (e.g. {2;4;6},{1,2,3}).
        if (
            len(xs_matrix) == 1
            and len(xs_matrix[0]) == len(ys)
        ):
            return ys, [[value] for value in xs_matrix[0]], True
        if len(xs_matrix) != len(ys):
            return ErrorValue("#REF!", "regression known_x's must match known_y's length")
        return ys, [row[:] for row in xs_matrix], True

    if y_rows == 1:
        ys = ys_matrix[0][:]
        if xs_matrix is None:
            return ys, [[float(index)] for index in range(1, len(ys) + 1)], False
        # Row known_y with a single-predictor column known_x (e.g. {1,2,3},{2;4;6}).
        if (
            len(xs_matrix) == len(ys)
            and all(len(row) == 1 for row in xs_matrix)
        ):
            return ys, [[row[0]] for row in xs_matrix], False
        if not xs_matrix or len(xs_matrix[0]) != len(ys):
            return ErrorValue("#REF!", "regression known_x's must match known_y's length")
        # Each known_x row is one independent variable; transpose to observations.
        k = len(xs_matrix)
        return (
            ys,
            [[xs_matrix[variable][index] for variable in range(k)] for index in range(len(ys))],
            False,
        )

    ys = [value for row in ys_matrix for value in row]
    if xs_matrix is None:
        return ys, [[float(index)] for index in range(1, len(ys) + 1)], True
    xs = [value for row in xs_matrix for value in row]
    if len(xs) != len(ys):
        return ErrorValue("#REF!", "regression known_x's must match known_y's length")
    return ys, [[value] for value in xs], True


def _regression_new_x_rows(
    new_matrix: list[list[float]] | None,
    known_xs_rows: list[list[float]],
    y_was_column: bool,
) -> list[list[float]] | ErrorValue:
    """Map new_x's to predictor rows matching the known_x variable count."""
    k = len(known_xs_rows[0])
    if new_matrix is None:
        return [row[:] for row in known_xs_rows]
    if k == 1:
        # Single-x: any rectangular new_x flattens (Workbook Forge profile).
        return [[value] for row in new_matrix for value in row]
    if y_was_column:
        if not new_matrix or len(new_matrix[0]) != k:
            return ErrorValue("#REF!", "regression new_x's must match known_x's width")
        if any(len(row) != k for row in new_matrix):
            return ErrorValue("#VALUE!", "regression new_x's must be rectangular")
        return [row[:] for row in new_matrix]
    # Row known_y's: each new_x row is one independent variable.
    if len(new_matrix) != k or not new_matrix[0]:
        return ErrorValue("#REF!", "regression new_x's must match known_x's height")
    width = len(new_matrix[0])
    if any(len(row) != width for row in new_matrix):
        return ErrorValue("#VALUE!", "regression new_x's must be rectangular")
    return [[new_matrix[variable][index] for variable in range(k)] for index in range(width)]


def _fit_line(
    ys: list[float],
    xs: list[float],
    const: bool,
) -> tuple[float, float, float, float, float, float, float] | ErrorValue:
    """Least-squares m,b plus residual sums for the single-variable LINEST family."""
    if len(ys) != len(xs) or not ys:
        return ErrorValue("#N/A", "regression arrays have different lengths")
    count = len(ys)
    if const:
        parts = _regression_parts(ys, xs)
        if isinstance(parts, ErrorValue):
            return parts
        _count, mean_x, mean_y, ss_x, ss_y, ss_xy = parts
        if ss_x == 0:
            # LINEST returns a zero slope for collinear undetermined data.
            slope = 0.0
            intercept = mean_y
            ss_xy = 0.0
            ss_x = 0.0
        else:
            slope = ss_xy / ss_x
            intercept = mean_y - slope * mean_x
        fitted = [slope * x + intercept for x in xs]
        ssresid = sum((y - yhat) * (y - yhat) for y, yhat in zip(ys, fitted, strict=True))
        sstotal = ss_y
        return slope, intercept, ssresid, sstotal, ss_x, mean_x, float(count)
    ss_xx = sum(x * x for x in xs)
    ss_xy = sum(x * y for x, y in zip(xs, ys, strict=True))
    if ss_xx == 0:
        slope = 0.0
    else:
        slope = ss_xy / ss_xx
    intercept = 0.0
    fitted = [slope * x for x in xs]
    ssresid = sum((y - yhat) * (y - yhat) for y, yhat in zip(ys, fitted, strict=True))
    sstotal = sum(y * y for y in ys)
    return slope, intercept, ssresid, sstotal, ss_xx, 0.0, float(count)


def _fit_multiple(
    ys: list[float],
    xs_rows: list[list[float]],
    const: bool,
    want_stats: bool,
) -> (
    tuple[
        list[float],
        list[tuple[float, float]],
        float,
        float,
        float,
        list[list[float]],
        list[float],
        list[float],
        float,
    ]
    | ErrorValue
):
    """Least-squares multi-IV slopes, intercept factors, residuals, and scaled (X'X)^-1.

    With const TRUE, predictors and y are centered before forming normal
    equations so large offsets stay well-conditioned. Means (predictors and
    response) are formed after subtracting an observation-sized anchor when
    that subtraction preserves every observation exactly — otherwise a zero
    anchor — so large-magnitude averages stay representable without rounding
    away smaller responses; exact constant predictors stay zero after
    centering so scale normalization cannot invent a unit column. Predictor
    columns and the anchored response are max-abs scaled before mean
    subtraction so huge finite values cannot overflow value−mean; X'X/X'y
    frexp-fold design·y/scale so tiny predictors under a huge column scale are
    not lost. Residual/total sums of squares are accumulated in response-scaled
    coordinates (plus the scale factor) so tiny finite responses cannot
    underflow both sums into a false perfect fit. Coefficients are always
    transformed back; the scaled inverse (plus column scales and means) is
    returned only when want_stats so SE can be formed without materializing an
    unscaled covariance that may under/overflow. Predictor count is bounded
    like matrix functions; underdetermined or rank-deficient designs return
    #NUM!.
    """
    if not ys or len(ys) != len(xs_rows):
        return ErrorValue("#N/A", "regression arrays have different lengths")
    k = len(xs_rows[0])
    if k < 1 or any(len(row) != k for row in xs_rows):
        return ErrorValue("#VALUE!", "LINEST known_x's must be rectangular")
    count = len(ys)
    # Bound k before O(k^2) normal-equation allocation (mirrors MATRIX_MAX_DIM).
    if k > _MATRIX_MAX_DIM:
        return ErrorValue(
            "#NUM!",
            f"LINEST exceeds the {_MATRIX_MAX_DIM}-predictor limit",
        )
    params = k + 1 if const else k
    if count < params:
        return ErrorValue("#NUM!", "LINEST known_x's are singular")
    constant_columns = [False] * k
    response_scale = 1.0
    if const:
        # Exact constant predictors are collinear with the intercept. Force a
        # zero centered column so scale normalization cannot magnify mean
        # roundoff (e.g. repeated 0.1) into a fake unit column.
        constant_columns = [
            all(row[column] == xs_rows[0][column] for row in xs_rows)
            for column in range(k)
        ]
        # Subtract observation-sized anchors before averaging so means near
        # 1e16 (predictors or response) are not rounded away from the sample.
        # Per-column/y fallback when opposite-sign subtraction overflows.
        anchors: list[float] = []
        design_columns: list[list[float]] = []
        for column in range(k):
            column_values = [row[column] for row in xs_rows]
            anchor, shifted = _linest_anchor_shift(column_values)
            anchors.append(anchor)
            design_columns.append(shifted)
        anchor_y, shifted_y = _linest_anchor_shift(ys)
        # Form the mean in scaled units so opposite-sign totals near ±1.7e308
        # stay representable, then subtract in original units when finite.
        # Only when value−mean overflows (asymmetric opposite-sign y) keep the
        # scaled-centered working response and restore slopes afterward —
        # always scaling would underflow wide-range y (e.g. ±1e200 with ±1e-200).
        scale_y = max((abs(value) for value in shifted_y), default=0.0)
        scale_y = 1.0 if scale_y == 0.0 else scale_y
        mean_scaled_y = _linest_mean_of(
            [value / scale_y for value in shifted_y]
        )
        mean_shift_y = mean_scaled_y * scale_y
        working_y = [value - mean_shift_y for value in shifted_y]
        if any(not math.isfinite(value) for value in working_y):
            # Equal magnitudes normalize exactly to ±1. For mixed magnitudes a
            # power of two preserves low bits of nearly equal responses.
            response_scale = (
                scale_y if all(v == 0.0 or abs(v) == scale_y for v in shifted_y)
                else math.ldexp(1.0, math.frexp(scale_y)[1] - 1)
            )
            mean_scaled_y = mean_shift_y / response_scale
            working_y = [
                value / response_scale - mean_scaled_y for value in shifted_y
            ]
    else:
        anchors = [0.0] * k
        design_columns = [
            [row[column] for row in xs_rows] for column in range(k)
        ]
        anchor_y = 0.0
        mean_shift_y = 0.0
        working_y = ys[:]
    # Scale design columns before mean subtraction so huge finite predictors
    # (e.g. ±1.7e308 with a zero anchor) cannot overflow value−mean into Inf
    # before column scaling. X'X / X'y use frexp on unscaled design·y so tiny
    # predictors under a huge column scale are not lost to underflow.
    scales: list[float] = []
    mean_scaled = [0.0] * k
    mean_shift = [0.0] * k
    mean_x = [0.0] * k
    for column in range(k):
        if constant_columns[column]:
            scales.append(1.0)
            mean_x[column] = anchors[column]
            continue
        scale = max((abs(value) for value in design_columns[column]), default=0.0)
        if scale == 0.0:
            return ErrorValue("#NUM!", "LINEST known_x's are singular")
        scales.append(scale)
        if const:
            scaled_column = [value / scale for value in design_columns[column]]
            mean_scaled[column] = _linest_mean_of(scaled_column)
            mean_shift[column] = mean_scaled[column] * scale
            mean_x[column] = anchors[column] + mean_shift[column]
    design_x = [
        [design_columns[column][row] for column in range(k)]
        for row in range(count)
    ]
    scaled_x = [
        [
            0.0
            if constant_columns[column]
            else design_x[row][column] / scales[column] - mean_scaled[column]
            for column in range(k)
        ]
        for row in range(count)
    ]
    working_x = design_x
    sum_y = _linest_compensated_sum(working_y)
    xtx = [[0.0] * k for _ in range(k)]
    xty = [0.0] * k
    for a in range(k):
        if constant_columns[a]:
            continue
        xty_raw = _linest_sum_of_products_divided(
            [(design_x[row][a], working_y[row]) for row in range(count)],
            scales[a],
        )
        xty[a] = xty_raw - mean_scaled[a] * sum_y
        for b in range(k):
            if constant_columns[b]:
                continue
            xtx_raw = _linest_sum_of_products_scaled(
                [(design_x[row][a], design_x[row][b]) for row in range(count)],
                scales[a],
                scales[b],
            )
            sum_da = _linest_sum_of_products_divided(
                [(design_x[row][a], 1.0) for row in range(count)],
                scales[a],
            )
            sum_db = _linest_sum_of_products_divided(
                [(design_x[row][b], 1.0) for row in range(count)],
                scales[b],
            )
            xtx[a][b] = (
                xtx_raw
                - mean_scaled[a] * sum_db
                - mean_scaled[b] * sum_da
                + float(count) * mean_scaled[a] * mean_scaled[b]
            )
    # Microsoft drops collinear columns; this evaluator refuses singular multi-IV fits.
    scaled_inverse = _linest_matrix_inverse(xtx)
    if isinstance(scaled_inverse, ErrorValue):
        return scaled_inverse
    # Direct solve (not inv·xty): inv·xty can turn exact zeros into ~1e-16
    # noise that a huge response_scale then amplifies into bogus slopes.
    # When X'y intermediates overflow, skip the solve and frexp-fold slopes
    # from (inv·scaled_x)·y/x_scale (empty slopes_working → frexp residual path).
    use_frexp_slopes = any(not math.isfinite(value) for value in xty)
    slopes_working: list[float] = []
    slopes: list[float] = []
    if not use_frexp_slopes:
        solved = _linest_solve(xtx, xty)
        # Inverse already proved full rank; a solve #NUM! here is overflow in
        # the elimination RHS (e.g. 1e308·2), so fall through to frexp slopes.
        if isinstance(solved, ErrorValue):
            use_frexp_slopes = True
        else:
            slopes_working = solved
            slopes = [
                _linest_sum_of_products_divided([(slope_working, response_scale)], scales[index])
                if response_scale != 1.0 and math.isfinite(slope_working)
                else slope_working / scales[index]
                for index, slope_working in enumerate(slopes_working)
            ]
            use_frexp_slopes = any(not math.isfinite(slope) for slope in slopes)
    if use_frexp_slopes:
        slopes = [
            _linest_sum_of_products_scaled(
                [
                    (
                        sum(
                            scaled_inverse[index][column] * scaled_x[row][column]
                            for column in range(k)
                        ),
                        working_y[row],
                    )
                    for row in range(count)
                ],
                scales[index], 1.0, multiplier=response_scale,
            )
            for index in range(k)
        ]
        slopes_working = []
    if any(not math.isfinite(slope) for slope in slopes):
        return ErrorValue("#NUM!", "LINEST coefficients are outside the supported numeric range")
    if const:
        # Frexp-aligned sum of (anchor_y, mean_shift_y, -slope*anchor,
        # -slope*mean_shift) so canceling huge slope*anchor products cannot
        # overflow before compensation, while low-order mix-magnitude terms
        # (e.g. 1e16+1) still survive the shared mantissa sum.
        intercept_factors: list[tuple[float, float]] = [
            (anchor_y, 1.0),
            (mean_shift_y, 1.0),
        ]
        for slope, anchor in zip(slopes, anchors, strict=True):
            intercept_factors.append((-slope, anchor))
        for slope, shift in zip(slopes, mean_shift, strict=True):
            intercept_factors.append((-slope, shift))
    else:
        intercept_factors = []
    if not want_stats:
        # Coefficient-only: skip residual squares (can overflow for huge slopes)
        # and skip scaled-covariance packaging used only for SE.
        return slopes, intercept_factors, 0.0, 0.0, 1.0, [], [], [], float(count)
    if slopes_working:
        fitted_working = [
            sum(slope * x for slope, x in zip(slopes_working, scaled_row, strict=True))
            for scaled_row in scaled_x
        ]
    elif response_scale != 1.0:
        # Frexp residuals in scaled-centered coordinates (slopes were restored).
        fitted_working = [
            _linest_sum_of_products(
                [
                    (slope / response_scale, x)
                    for slope, x in zip(slopes, scaled_row, strict=True)
                ]
            )
            for scaled_row in scaled_x
        ]
    else:
        # Frexp residuals vs working_x so canceling huge slope*x cannot overflow.
        fitted_working = [
            _linest_sum_of_products(
                [(slope, x) for slope, x in zip(slopes, working_row, strict=True)]
            )
            for working_row in working_x
        ]
    # Sum-of-squares in working_y units so tiny finite y cannot underflow both
    # ssresid and sstotal to 0 (false perfect fit). When the response was
    # scale-centered, working_y is already O(1) and y_scale is response_scale
    # (never inner·response_scale, which overflows near ±1.7e308); otherwise
    # divide by max|working_y| as before. Stats restore sey / displayed SS via
    # y_scale; R² and F use the scale-free ratio.
    if response_scale != 1.0:
        ssresid = sum(
            (y - yhat) * (y - yhat) for y, yhat in zip(working_y, fitted_working, strict=True)
        )
        sstotal = sum(y * y for y in working_y)
        y_scale = response_scale
    else:
        y_scale = max((abs(value) for value in working_y), default=0.0)
        y_scale = 1.0 if y_scale == 0.0 else y_scale
        ssresid = sum(
            ((y - yhat) / y_scale) * ((y - yhat) / y_scale)
            for y, yhat in zip(working_y, fitted_working, strict=True)
        )
        sstotal = sum((y / y_scale) * (y / y_scale) for y in working_y)
    # Keep the inverse in scaled units; SE divides by scales after sqrt so an
    # unrepresentable original-space covariance never blocks a representable SE.
    return (
        slopes,
        intercept_factors,
        ssresid,
        sstotal,
        y_scale,
        scaled_inverse,
        scales,
        mean_x,
        float(count),
    )


def _linest_stats_array(
    slope: float,
    intercept: float,
    ssresid: float,
    sstotal: float,
    ss_x: float,
    mean_x: float,
    count: float,
    const: bool,
) -> tuple[tuple[object, ...], ...]:
    """Microsoft LINEST stats layout for one independent variable."""
    df = count - (2.0 if const else 1.0)
    ssreg = sstotal - ssresid
    if df <= 0 or ssresid < 0:
        sey: object = ErrorValue("#NUM!", "LINEST degrees of freedom are invalid")
        se_m: object = sey
        se_b: object = sey
        f_stat: object = sey
    elif ssresid == 0:
        sey = 0.0
        se_m = 0.0
        se_b = 0.0 if const else ErrorValue("#N/A", "LINEST seb unavailable when const is FALSE")
        f_stat = ErrorValue("#NUM!", "LINEST F is undefined for a perfect fit")
    else:
        sey = math.sqrt(ssresid / df)
        se_m = sey / math.sqrt(ss_x) if ss_x > 0 else ErrorValue("#NUM!", "LINEST se_m undefined")
        if const:
            se_b = sey * math.sqrt(1.0 / count + (mean_x * mean_x) / ss_x) if ss_x > 0 else sey / math.sqrt(count)
        else:
            se_b = ErrorValue("#N/A", "LINEST seb unavailable when const is FALSE")
        f_stat = (ssreg / 1.0) / (ssresid / df) if ssresid > 0 else ErrorValue("#NUM!", "LINEST F undefined")
    r2 = 1.0 if sstotal == 0 else (ssreg / sstotal if sstotal != 0 else 0.0)
    return (
        (slope, intercept),
        (se_m, se_b),
        (r2, sey),
        (f_stat, df),
        (ssreg, ssresid),
    )


def _linest_stats_array_multi(
    slopes: list[float],
    intercept: float,
    ssresid: float,
    sstotal: float,
    y_scale: float,
    scaled_inverse: list[list[float]],
    scales: list[float],
    mean_x: list[float],
    count: float,
    const: bool,
) -> tuple[tuple[object, ...], ...]:
    """Microsoft LINEST stats layout for multiple independent variables.

    ``ssresid`` / ``sstotal`` are sums of squares of ``working_y / y_scale``;
    ``y_scale`` restores ``sey`` and displayed SS. Standard errors use the
    scaled (X'X)^-1 diagonals divided by column scales after the square root,
    so an unrepresentable original-space covariance cannot spoil a
    representable SE.
    """
    k = len(slopes)
    width = k + 1
    df = count - (float(k + 1) if const else float(k))
    # Multi-x normal equations leave tiny binary64 residuals on exact fits;
    # treat a residual negligible vs sstotal as a perfect fit (Workbook Forge profile).
    if ssresid > 0 and (
        (sstotal > 0 and ssresid / sstotal < 1e-14) or (sstotal == 0 and ssresid < 1e-18)
    ):
        ssresid = 0.0
    ssreg = sstotal - ssresid
    na = ErrorValue("#N/A", "LINEST statistic is not defined for this column")
    if df <= 0 or ssresid < 0:
        sey: object = ErrorValue("#NUM!", "LINEST degrees of freedom are invalid")
        se_values: list[object] = [sey] * width
        f_stat: object = sey
    elif ssresid == 0:
        sey = 0.0
        se_values = [0.0] * k
        se_values.append(
            0.0 if const else ErrorValue("#N/A", "LINEST seb unavailable when const is FALSE")
        )
        f_stat = ErrorValue("#NUM!", "LINEST F is undefined for a perfect fit")
    else:
        sey = y_scale * math.sqrt(ssresid / df)
        se_values = []
        for index in range(k):
            diag_scaled = scaled_inverse[index][index]
            scale = scales[index]
            if scale == 0.0 or diag_scaled <= 0:
                se_values.append(ErrorValue("#NUM!", "LINEST se_m undefined"))
                continue
            # (sey * sqrt(diag_scaled)) / scale — never form diag_scaled/scale^2.
            value = (sey * math.sqrt(diag_scaled)) / scale
            se_values.append(
                value
                if math.isfinite(value)
                else ErrorValue("#NUM!", "LINEST se_m undefined")
            )
        if const:
            mean_scaled: list[float] = []
            mean_ok = True
            for column in range(k):
                if scales[column] == 0.0:
                    mean_ok = False
                    break
                shifted = mean_x[column] / scales[column]
                if not math.isfinite(shifted):
                    mean_ok = False
                    break
                mean_scaled.append(shifted)
            if not mean_ok:
                se_values.append(ErrorValue("#NUM!", "LINEST seb undefined"))
            else:
                mean_quad = sum(
                    mean_scaled[a]
                    * sum(
                        scaled_inverse[a][b] * mean_scaled[b] for b in range(k)
                    )
                    for a in range(k)
                )
                diag_b = 1.0 / count + mean_quad
                if diag_b > 0 and math.isfinite(diag_b):
                    value = sey * math.sqrt(diag_b)
                    se_values.append(
                        value
                        if math.isfinite(value)
                        else ErrorValue("#NUM!", "LINEST seb undefined")
                    )
                else:
                    se_values.append(ErrorValue("#NUM!", "LINEST seb undefined"))
        else:
            se_values.append(ErrorValue("#N/A", "LINEST seb unavailable when const is FALSE"))
        f_stat = (ssreg / float(k)) / (ssresid / df) if ssresid > 0 and k > 0 else ErrorValue(
            "#NUM!", "LINEST F undefined"
        )
    r2 = 1.0 if sstotal == 0 else ssreg / sstotal
    # Restore original-space SS for the stats block without materializing
    # y_scale**2 (that overflows near 1e154 even when value*scale**2 fits).
    # May still underflow when the true squares are below binary64; R²/sey/F
    # already used scaled units.
    ssreg_out = _linest_mul_by_square(ssreg, y_scale)
    ssresid_out = _linest_mul_by_square(ssresid, y_scale)
    # Microsoft returns coefficients as {mn,...,m1,b}.
    coeff_row = tuple(reversed(slopes)) + (intercept,)
    se_row = tuple(reversed(se_values[:-1])) + (se_values[-1],)
    pad = (na,) * (width - 2)
    return (
        coeff_row,
        se_row,
        (r2, sey) + pad,
        (f_stat, df) + pad,
        (ssreg_out, ssresid_out) + pad,
    )


def _regression_exp(value: float) -> float:
    """Let the shared array check map overflow to #NUM! as in Rust."""
    try:
        return math.exp(value)
    except OverflowError:
        return math.inf


def _regression_array_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """LINEST/LOGEST coefficient arrays and TREND/GROWTH predictions."""
    arity_error = _arity_range(name, 1, 4, len(children))
    if arity_error is not None:
        return arity_error

    ys_matrix = _collect_regression_matrix(children[0], cells, sheet_name, budget)
    if isinstance(ys_matrix, ErrorValue):
        return ys_matrix
    if len(children) > 1 and children[1].kind != "missing":
        xs_matrix: list[list[float]] | ErrorValue | None = _collect_regression_matrix(
            children[1], cells, sheet_name, budget
        )
        if isinstance(xs_matrix, ErrorValue):
            return xs_matrix
    else:
        xs_matrix = None
    design = _regression_observation_design(ys_matrix, xs_matrix)
    if isinstance(design, ErrorValue):
        return design
    ys, xs_rows, y_was_column = design
    multi = len(xs_rows[0]) > 1

    if name in {"TREND", "GROWTH"}:
        if len(children) > 2 and children[2].kind != "missing":
            new_matrix: list[list[float]] | ErrorValue | None = _collect_regression_matrix(
                children[2], cells, sheet_name, budget
            )
            if isinstance(new_matrix, ErrorValue):
                return new_matrix
        else:
            new_matrix = None
        new_rows = _regression_new_x_rows(new_matrix, xs_rows, y_was_column)
        if isinstance(new_rows, ErrorValue):
            return new_rows
        const = _optional_logical_argument(
            children[3] if len(children) > 3 else None,
            True,
            cells,
            sheet_name,
            budget,
            name,
        )
        if isinstance(const, ErrorValue):
            return const
        if name == "GROWTH":
            if any(y <= 0 for y in ys):
                return ErrorValue("#NUM!", "GROWTH requires positive known_y's")
            ys = [math.log(y) for y in ys]
        if multi:
            fit_multi = _fit_multiple(ys, xs_rows, const, False)
            if isinstance(fit_multi, ErrorValue):
                return fit_multi
            slopes, intercept_factors = fit_multi[:2]
            # Fold x with the training anchors and mean shifts in one expansion.
            # Rounding the intercept first loses small responses at large offsets.
            predicted = [
                _linest_sum_of_products(intercept_factors + list(zip(slopes, row, strict=True)))
                for row in new_rows
            ]
        else:
            xs = [row[0] for row in xs_rows]
            fit = _fit_line(ys, xs, const)
            if isinstance(fit, ErrorValue):
                return fit
            slope, intercept, _ssresid, _sstotal, _ss_x, _mean_x, _count = fit
            predicted = [intercept + slope * row[0] for row in new_rows]
        if name == "GROWTH":
            # Exponentiating the slopes first rounds tiny log slopes to zero growth.
            predicted = [_regression_exp(value) for value in predicted]
        # Single-x always returns a column (profile). Multi-x follows known_y orientation.
        if multi and not y_was_column:
            return _formula_array_result((tuple(predicted),))
        return _formula_array_result(tuple((value,) for value in predicted))

    const = _optional_logical_argument(
        children[2] if len(children) > 2 else None,
        True,
        cells,
        sheet_name,
        budget,
        name,
    )
    if isinstance(const, ErrorValue):
        return const
    stats = _optional_logical_argument(
        children[3] if len(children) > 3 else None,
        False,
        cells,
        sheet_name,
        budget,
        name,
    )
    if isinstance(stats, ErrorValue):
        return stats

    if name == "LINEST":
        if not multi:
            xs = [row[0] for row in xs_rows]
            fit = _fit_line(ys, xs, const)
            if isinstance(fit, ErrorValue):
                return fit
            slope, intercept, ssresid, sstotal, ss_x, mean_x, count = fit
            if not stats:
                return _formula_array_result(((slope, intercept),))
            return _formula_array_result(
                _linest_stats_array(slope, intercept, ssresid, sstotal, ss_x, mean_x, count, const)
            )
        fit_multi = _fit_multiple(ys, xs_rows, const, stats)
        if isinstance(fit_multi, ErrorValue):
            return fit_multi
        (
            slopes,
            intercept_factors,
            ssresid,
            sstotal,
            y_scale,
            scaled_inverse,
            scales,
            mean_x,
            count,
        ) = fit_multi
        intercept = _linest_sum_of_products(intercept_factors)
        if not math.isfinite(intercept):
            return ErrorValue("#NUM!", "LINEST intercept is outside the supported numeric range")
        if not stats:
            return _formula_array_result((tuple(reversed(slopes)) + (intercept,),))
        return _formula_array_result(
            _linest_stats_array_multi(
                slopes,
                intercept,
                ssresid,
                sstotal,
                y_scale,
                scaled_inverse,
                scales,
                mean_x,
                count,
                const,
            )
        )

    if name == "LOGEST":
        if any(y <= 0 for y in ys):
            return ErrorValue("#NUM!", "LOGEST requires positive known_y's")
        log_ys = [math.log(y) for y in ys]
        if not multi:
            xs = [row[0] for row in xs_rows]
            fit = _fit_line(log_ys, xs, const)
            if isinstance(fit, ErrorValue):
                return fit
            log_m, log_b, ssresid, sstotal, ss_x, mean_x, count = fit
            slope = _regression_exp(log_m)
            intercept = 1.0 if not const else _regression_exp(log_b)
            if not stats:
                return _formula_array_result(((slope, intercept),))
            rows = _linest_stats_array(log_m, log_b, ssresid, sstotal, ss_x, mean_x, count, const)
            return _formula_array_result(((slope, intercept),) + rows[1:])
        fit_multi = _fit_multiple(log_ys, xs_rows, const, stats)
        if isinstance(fit_multi, ErrorValue):
            return fit_multi
        log_slopes, intercept_factors, ssresid, sstotal, y_scale, scaled_inverse, scales, mean_x, count = fit_multi
        log_b = _linest_sum_of_products(intercept_factors)
        if not math.isfinite(log_b):
            return ErrorValue("#NUM!", "LOGEST intercept is outside the supported numeric range")
        slopes = [_regression_exp(value) for value in log_slopes]
        intercept = 1.0 if not const else _regression_exp(log_b)
        if not stats:
            return _formula_array_result((tuple(reversed(slopes)) + (intercept,),))
        rows = _linest_stats_array_multi(
            log_slopes,
            log_b,
            ssresid,
            sstotal,
            y_scale,
            scaled_inverse,
            scales,
            mean_x,
            count,
            const,
        )
        coeff_row = tuple(reversed(slopes)) + (intercept,)
        return _formula_array_result((coeff_row,) + rows[1:])

    return ErrorValue("#NAME?", f"unsupported regression array function {name}")


# Scalar math, bitwise/BASE, and XOR (peeled from __init__).
# Each states its Workbook Forge profile in the catalog's semantic spec.
# The Rust evaluator implements the same rules by hand.

_SCALAR_MATH_ARITY = {
    "PI": (0, 0),
    "TRUE": (0, 0),
    "FALSE": (0, 0),
    "SQRT": (1, 1),
    "EXP": (1, 1),
    "LN": (1, 1),
    "LOG10": (1, 1),
    "SIGN": (1, 1),
    "SIN": (1, 1),
    "COS": (1, 1),
    "TAN": (1, 1),
    "ASIN": (1, 1),
    "ACOS": (1, 1),
    "ATAN": (1, 1),
    "SINH": (1, 1),
    "COSH": (1, 1),
    "TANH": (1, 1),
    "ASINH": (1, 1),
    "ACOSH": (1, 1),
    "ATANH": (1, 1),
    "COT": (1, 1),
    "CSC": (1, 1),
    "SEC": (1, 1),
    "ACOT": (1, 1),
    "COTH": (1, 1),
    "CSCH": (1, 1),
    "SECH": (1, 1),
    "ACOTH": (1, 1),
    "DEGREES": (1, 1),
    "RADIANS": (1, 1),
    "ATAN2": (2, 2),
    "LOG": (1, 2),
    "POWER": (2, 2),
    "CEILING": (2, 2),
    "FLOOR": (2, 2),
    "MROUND": (2, 2),
    "CEILING.MATH": (1, 3),
    "FLOOR.MATH": (1, 3),
    "CEILING.PRECISE": (1, 2),
    "FLOOR.PRECISE": (1, 2),
    "ISO.CEILING": (1, 2),
}


_BIT_MAX = (1 << 48) - 1
_BASE_NUM_MAX = 1 << 53
_SHIFT_ABS_MAX = 53
_BASE_DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _coerce_finite_number(value: object) -> float | ErrorValue:
    """A finite scalar number, or the usual coercion error."""
    if isinstance(value, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", "argument must be a single value")
    number = _number(value)
    if isinstance(number, ErrorValue):
        return number
    try:
        numeric = float(number)
    except (OverflowError, TypeError, ValueError):
        return ErrorValue("#NUM!", "number is outside the supported numeric range")
    if not math.isfinite(numeric):
        return ErrorValue("#NUM!", "number must be finite")
    return numeric


def _bit_integer(
    value: object, *, allow_negative: bool = False, truncate: bool = False
) -> int | ErrorValue:
    """A whole number for a bitwise or base argument.

    Non-numeric values are ``#VALUE!``. Without ``truncate``, a non-integer is
    ``#NUM!`` (bitwise). With ``truncate``, Microsoft's BASE rule applies.
    """
    numeric = _coerce_finite_number(value)
    if isinstance(numeric, ErrorValue):
        return numeric
    # Microsoft requires these arguments to be at least 0, so a negative
    # fraction such as -0.5 is refused before truncation can turn it into 0.
    if not allow_negative and numeric < 0:
        return ErrorValue("#NUM!", "argument must be greater than or equal to 0")
    if truncate:
        whole = int(math.trunc(numeric))
    else:
        if numeric != math.floor(numeric):
            return ErrorValue("#NUM!", "argument must be a whole number")
        whole = int(numeric)
    if not allow_negative and whole < 0:
        return ErrorValue("#NUM!", "argument must be greater than or equal to 0")
    return whole


def _bit_operand(value: object) -> int | ErrorValue:
    """A bitwise number: whole, >= 0, and at most (2^48)-1."""
    whole = _bit_integer(value)
    if isinstance(whole, ErrorValue):
        return whole
    if whole > _BIT_MAX:
        return ErrorValue("#NUM!", "argument exceeds (2^48)-1")
    return whole


def _bit_base_call(name: str, args: tuple[object, ...]) -> object:
    """Bitwise operators and BASE/DECIMAL conversions from Microsoft's pages."""
    if name in {"BITAND", "BITOR", "BITXOR"}:
        left = _bit_operand(args[0])
        if isinstance(left, ErrorValue):
            return left
        right = _bit_operand(args[1])
        if isinstance(right, ErrorValue):
            return right
        if name == "BITAND":
            return left & right
        if name == "BITOR":
            return left | right
        return left ^ right
    if name in {"BITLSHIFT", "BITRSHIFT"}:
        number = _bit_operand(args[0])
        if isinstance(number, ErrorValue):
            return number
        shift = _bit_integer(args[1], allow_negative=True)
        if isinstance(shift, ErrorValue):
            return shift
        if abs(shift) > _SHIFT_ABS_MAX:
            return ErrorValue("#NUM!", "shift_amount absolute value exceeds 53")
        # A negative shift amount reverses direction (Microsoft BITLSHIFT/BITRSHIFT).
        if name == "BITRSHIFT":
            shift = -shift
        if shift >= 0:
            if shift and number > (_BIT_MAX >> shift):
                return ErrorValue("#NUM!", "shifted result exceeds (2^48)-1")
            return number << shift
        return number >> (-shift)
    if name == "BASE":
        number = _bit_integer(args[0], truncate=True)
        if isinstance(number, ErrorValue):
            return number
        if number >= _BASE_NUM_MAX:
            return ErrorValue("#NUM!", "BASE number must be less than 2^53")
        radix = _bit_integer(args[1], truncate=True)
        if isinstance(radix, ErrorValue):
            return radix
        if radix < 2 or radix > 36:
            return ErrorValue("#NUM!", "BASE radix must be from 2 to 36")
        min_length = 0
        if len(args) == 3:
            min_length = _bit_integer(args[2], truncate=True)
            if isinstance(min_length, ErrorValue):
                return min_length
            if min_length > 255:
                return ErrorValue("#NUM!", "BASE min_length must be from 0 to 255")
        if number == 0:
            digits = "0"
        else:
            chars: list[str] = []
            value = number
            while value:
                value, rem = divmod(value, radix)
                chars.append(_BASE_DIGITS[rem])
            digits = "".join(reversed(chars))
        if len(digits) < min_length:
            digits = ("0" * (min_length - len(digits))) + digits
        return digits
    # DECIMAL
    text_arg, radix_arg = args[0], args[1]
    if isinstance(text_arg, (_Range, ArrayValue)) or isinstance(radix_arg, (_Range, ArrayValue)):
        return ErrorValue("#VALUE!", "argument must be a single value")
    if isinstance(text_arg, ErrorValue):
        return text_arg
    if isinstance(radix_arg, ErrorValue):
        return radix_arg
    if isinstance(text_arg, bool):
        text = "TRUE" if text_arg else "FALSE"
    elif isinstance(text_arg, (int, float)):
        if isinstance(text_arg, float) and not math.isfinite(text_arg):
            return ErrorValue("#NUM!", "DECIMAL text is outside the supported range")
        if isinstance(text_arg, float) and text_arg != math.floor(text_arg):
            return ErrorValue("#NUM!", "DECIMAL numeric text must be a whole number")
        text = str(int(text_arg))
    elif text_arg is None:
        text = ""
    elif isinstance(text_arg, str):
        text = text_arg
    else:
        return ErrorValue("#VALUE!", "DECIMAL text must be text or a number")
    if _excel_text_length_units(text) > 255:
        return ErrorValue("#VALUE!", "DECIMAL text exceeds 255 characters")
    radix = _bit_integer(radix_arg, truncate=True)
    if isinstance(radix, ErrorValue):
        return radix
    if radix < 2 or radix > 36:
        return ErrorValue("#NUM!", "DECIMAL radix must be from 2 to 36")
    if text == "":
        return ErrorValue("#NUM!", "DECIMAL text is empty")
    total = 0
    digits = _BASE_DIGITS[:radix]
    for char in text:
        # Only ASCII letters and digits can be digits. Unicode case mapping
        # would otherwise turn characters such as "ı" or "ſ" into "I" or "S".
        if not (char.isascii() and char.isalnum()):
            return ErrorValue("#NUM!", f"character {char!r} is invalid for radix {radix}")
        upper = char.upper()
        index = digits.find(upper)
        if index < 0:
            return ErrorValue("#NUM!", f"character {char!r} is invalid for radix {radix}")
        total = total * radix + index
        if total >= _BASE_NUM_MAX:
            return ErrorValue("#NUM!", "DECIMAL result must be less than 2^53")
    return total
_TRIG_MAGNITUDE_LIMIT = float(1 << 27)


def _hyperbolic_or_inf(function: Callable[[float], float], number: float) -> float:
    """sinh or cosh of a number, infinite with the number's sign when the
    result overflows binary64 (cosh overflows to positive infinity)."""
    try:
        return function(number)
    except OverflowError:
        return math.copysign(math.inf, number) if function is math.sinh else math.inf


def _trig_call(name: str, numbers: list[float]) -> object:
    """Circular, hyperbolic and reciprocal trigonometry and degree/radian conversion.

    ASIN and ACOS reject an argument outside -1 to 1 with ``#NUM!``. ACOSH
    rejects a number below 1, and ATANH rejects a number outside the open
    interval (-1, 1). ACOTH rejects when the absolute value is not greater
    than 1. Microsoft states those domains and does not always name the
    errors. ``ATAN2(0, 0)`` and ``COT(0)`` are ``#DIV/0!``, which Microsoft
    documents. The circular reciprocals ``COT``, ``CSC`` and ``SEC`` keep the
    ``|number| < 2^27`` bound Microsoft documents. Excel for Mac 16.118 applies
    no such bound to ``COTH``, ``CSCH`` and ``SECH`` (observed 2026-12-20):
    where ``sinh`` or ``cosh`` overflows, ``COTH`` returns the sign of the
    number and ``CSCH`` and ``SECH`` return 0, their limits. ``DEGREES`` and ``RADIANS`` use the same pi as
    ``PI()``. ``ATAN2`` takes Excel's order, x then y. ``ACOT`` returns an
    angle in ``[0, pi]`` as ``pi/2 - atan(number)``.
    """
    if name in {"ASIN", "ACOS"} and not -1.0 <= numbers[0] <= 1.0:
        return ErrorValue("#NUM!", f"{name} argument must be from -1 to 1")
    if name == "ACOSH" and numbers[0] < 1.0:
        return ErrorValue("#NUM!", "ACOSH argument must be greater than or equal to 1")
    if name == "ATANH" and not -1.0 < numbers[0] < 1.0:
        return ErrorValue("#NUM!", "ATANH argument must be between -1 and 1, excluding the endpoints")
    if name == "ACOTH" and not abs(numbers[0]) > 1.0:
        return ErrorValue("#NUM!", "ACOTH argument absolute value must be greater than 1")
    if name in {"COT", "CSC", "SEC"} and abs(numbers[0]) >= _TRIG_MAGNITUDE_LIMIT:
        return ErrorValue("#NUM!", f"{name} argument absolute value must be less than 2^27")
    if name == "ATAN2" and numbers[0] == 0.0 and numbers[1] == 0.0:
        return ErrorValue("#DIV/0!", "ATAN2 of the origin")
    if name in {"COT", "CSC"} and numbers[0] == 0.0:
        return ErrorValue("#DIV/0!", f"{name} of zero")
    if name in {"COTH", "CSCH"} and numbers[0] == 0.0:
        return ErrorValue("#DIV/0!", f"{name} of zero")
    try:
        if name == "SIN":
            result = math.sin(numbers[0])
        elif name == "COS":
            result = math.cos(numbers[0])
        elif name == "TAN":
            result = math.tan(numbers[0])
        elif name == "ASIN":
            result = math.asin(numbers[0])
        elif name == "ACOS":
            result = math.acos(numbers[0])
        elif name == "ATAN":
            result = math.atan(numbers[0])
        elif name == "SINH":
            result = math.sinh(numbers[0])
        elif name == "COSH":
            result = math.cosh(numbers[0])
        elif name == "TANH":
            result = math.tanh(numbers[0])
        elif name == "ASINH":
            result = math.asinh(numbers[0])
        elif name == "ACOSH":
            result = math.acosh(numbers[0])
        elif name == "ATANH":
            result = math.atanh(numbers[0])
        elif name == "COT":
            sine = math.sin(numbers[0])
            if sine == 0.0:
                return ErrorValue("#DIV/0!", "COT of a multiple of pi")
            result = math.cos(numbers[0]) / sine
        elif name == "CSC":
            sine = math.sin(numbers[0])
            if sine == 0.0:
                return ErrorValue("#DIV/0!", "CSC of a multiple of pi")
            result = 1.0 / sine
        elif name == "SEC":
            cosine = math.cos(numbers[0])
            if cosine == 0.0:
                return ErrorValue("#DIV/0!", "SEC where cosine is zero")
            result = 1.0 / cosine
        elif name == "ACOT":
            # Microsoft: result in [0, pi]. pi/2 - atan(x) maps all reals into that range.
            result = (math.pi / 2.0) - math.atan(numbers[0])
        elif name == "COTH":
            # Where sinh and cosh overflow, coth(x) has reached its limit,
            # the sign of x (Excel: COTH(2^27) = 1).
            sinh = _hyperbolic_or_inf(math.sinh, numbers[0])
            if sinh == 0.0:
                return ErrorValue("#DIV/0!", "COTH of zero")
            cosh = _hyperbolic_or_inf(math.cosh, numbers[0])
            if not math.isfinite(sinh) or not math.isfinite(cosh):
                result = math.copysign(1.0, numbers[0])
            else:
                result = cosh / sinh
        elif name == "CSCH":
            # Where sinh overflows, csch(x) has reached its limit, 0
            # (Excel: CSCH(2^27) = 0).
            sinh = _hyperbolic_or_inf(math.sinh, numbers[0])
            if sinh == 0.0:
                return ErrorValue("#DIV/0!", "CSCH of zero")
            result = 0.0 if not math.isfinite(sinh) else 1.0 / sinh
        elif name == "SECH":
            # Where cosh overflows, sech(x) has reached its limit, 0
            # (Excel: SECH(200000000) = 0).
            cosh = _hyperbolic_or_inf(math.cosh, numbers[0])
            result = 0.0 if not math.isfinite(cosh) else 1.0 / cosh
        elif name == "ACOTH":
            # 0.5 * ln((x+1)/(x-1)) for |x| > 1.
            result = 0.5 * math.log((numbers[0] + 1.0) / (numbers[0] - 1.0))
        elif name == "ATAN2":
            # Excel ATAN2(x_num, y_num); math.atan2 takes y, then x.
            # A signed zero is the same coordinate as zero. Leaving the sign on
            # would make atan2 return -pi, which Microsoft's range excludes.
            x = 0.0 if numbers[0] == 0.0 else numbers[0]
            y = 0.0 if numbers[1] == 0.0 else numbers[1]
            result = math.atan2(y, x)
        elif name == "DEGREES":
            # Form 180/pi first. angle * 180 can overflow when the conversion fits.
            result = numbers[0] * (180.0 / math.pi)
        else:
            result = numbers[0] * (math.pi / 180.0)
    except (OverflowError, ValueError, ZeroDivisionError):
        return ErrorValue("#NUM!", f"{name} result is outside the numeric domain")
    return _finite_number(result)
def _multiple_count(number: float, significance: float, upward: bool) -> float | ErrorValue:
    """How many whole multiples of `significance` the rounded number holds.

    The quotient is rounded to a whole number by the evaluator's directed
    rounding rule, so a quotient within `_BOUNDARY_STEPS` binary64 values of a
    whole number is that whole number: 0.3/0.1 is three multiples, not 2.99.
    """
    quotient = number / significance
    if not math.isfinite(quotient):
        return ErrorValue("#NUM!", "quotient is outside the supported numeric range")
    mode = "away-from-zero" if (quotient > 0) == upward else "toward-zero"
    return _round_to_precision(quotient, 0, mode)


def _multiple_product(count: float | ErrorValue, significance: float) -> float | ErrorValue:
    """`count` multiples of `significance` as one binary64 product.

    A product that is not a whole number and lies within `_BOUNDARY_STEPS`
    binary64 values of its own 15-significant-digit decimal is returned as
    that decimal, so 15 multiples of 0.1 are 1.5 and not 1.5000000000000002.
    """
    if isinstance(count, ErrorValue):
        return count
    product = count * significance
    if not math.isfinite(product):
        return ErrorValue("#NUM!", "result is outside the supported numeric range")
    if product == 0 or product == math.floor(product):
        return _finite_number(product)
    magnitude = abs(product)
    written = decimal.Decimal(f"{magnitude:.14e}")
    if _steps_to(magnitude, written) <= _BOUNDARY_STEPS:
        return _finite_number(math.copysign(float(written), product))
    return _finite_number(product)


def _rounded_multiple(name: str, numbers: list[float]) -> float | ErrorValue:
    number = numbers[0]
    if name in {"CEILING", "FLOOR"}:
        significance = numbers[1]
        if significance == 0:
            if name == "CEILING":
                return 0.0
            return ErrorValue("#DIV/0!", "FLOOR significance is zero")
        if number > 0 and significance < 0:
            return ErrorValue("#NUM!", f"{name} of a positive number needs positive significance")
        count = _multiple_count(number, significance, name == "CEILING")
        return _multiple_product(count, significance)
    if name in {"CEILING.MATH", "FLOOR.MATH", "CEILING.PRECISE", "FLOOR.PRECISE", "ISO.CEILING"}:
        significance = abs(numbers[1]) if len(numbers) > 1 else 1.0
        mode = numbers[2] if name in {"CEILING.MATH", "FLOOR.MATH"} and len(numbers) > 2 else 0.0
        if significance == 0:
            return 0.0
        # PRECISE / ISO.CEILING always use abs(significance) and no mode.
        # A nonzero MATH mode reverses the direction for negative numbers only.
        reverse = number < 0 and mode != 0
        ceiling = name in {"CEILING.MATH", "CEILING.PRECISE", "ISO.CEILING"}
        upward = ceiling != reverse
        return _multiple_product(_multiple_count(number, significance, upward), significance)
    # MROUND rounds the computed binary64 quotient half away from zero.
    multiple = numbers[1]
    if (number > 0 and multiple < 0) or (number < 0 and multiple > 0):
        return ErrorValue("#NUM!", "MROUND number and multiple must have the same sign")
    if number == 0 or multiple == 0:
        return 0.0
    quotient = number / multiple
    if not math.isfinite(quotient):
        return ErrorValue("#NUM!", "quotient is outside the supported numeric range")
    lower = float(math.floor(quotient))
    count = lower + 1.0 if quotient - lower >= 0.5 else lower
    return _multiple_product(count, multiple)


def _scalar_math_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    low, high = _SCALAR_MATH_ARITY[name]
    arity_error = _arity_range(name, low, high, len(children))
    if arity_error is not None:
        return arity_error
    numbers = _number_arguments(children, cells, sheet_name, budget)
    if isinstance(numbers, ErrorValue):
        return numbers
    if name in {
        "SIN",
        "COS",
        "TAN",
        "ASIN",
        "ACOS",
        "ATAN",
        "SINH",
        "COSH",
        "TANH",
        "ASINH",
        "ACOSH",
        "ATANH",
        "COT",
        "CSC",
        "SEC",
        "ACOT",
        "COTH",
        "CSCH",
        "SECH",
        "ACOTH",
        "ATAN2",
        "DEGREES",
        "RADIANS",
    }:
        return _trig_call(name, numbers)
    if name == "PI":
        return math.pi
    if name in {"TRUE", "FALSE"}:
        return name == "TRUE"
    if name == "SIGN":
        return 1.0 if numbers[0] > 0 else (-1.0 if numbers[0] < 0 else 0.0)
    if name in {
        "CEILING",
        "FLOOR",
        "CEILING.MATH",
        "FLOOR.MATH",
        "CEILING.PRECISE",
        "FLOOR.PRECISE",
        "ISO.CEILING",
        "MROUND",
    }:
        return _rounded_multiple(name, numbers)
    try:
        if name == "SQRT":
            if numbers[0] < 0:
                return ErrorValue("#NUM!", "SQRT of a negative number")
            return _finite_number(math.sqrt(numbers[0]))
        if name == "POWER":
            power = _excel_power(numbers[0], numbers[1])
            if power is None:
                return ErrorValue("#NUM!", "power result is outside the numeric domain")
            return _finite_number(power)
        if name == "EXP":
            return _finite_number(math.exp(numbers[0]))
        if name in {"LN", "LOG10"}:
            if numbers[0] <= 0:
                return ErrorValue("#NUM!", f"{name} needs a positive number")
            return _finite_number(math.log(numbers[0]) if name == "LN" else math.log10(numbers[0]))
        number = numbers[0]
        base = numbers[1] if len(numbers) > 1 else 10.0
        if number <= 0 or base <= 0:
            return ErrorValue("#NUM!", "LOG needs a positive number and a positive base")
        if base == 1:
            return ErrorValue("#DIV/0!", "LOG base 1 has no logarithm")
        if base == 10:
            return _finite_number(math.log10(number))
        if base == 2:
            return _finite_number(math.log2(number))
        return _finite_number(math.log(number) / math.log(base))
    except (OverflowError, ValueError):
        # math raises where binary64 arithmetic gives an infinity or a NaN.
        return ErrorValue("#NUM!", f"{name} result is outside the numeric domain")


def _xor_call(
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """XOR: TRUE when an odd number of logical values are TRUE.

    Text and empty cells inside an array or reference are ignored, as for AND
    and OR. Every argument is evaluated, in order.
    """
    arity_error = _arity_range("XOR", 1, 254, len(children))
    if arity_error is not None:
        return arity_error
    tested = False
    result = False
    for child in children:
        evaluated = _eval(child, cells, sheet_name, budget)
        referenced = _keeps_reference(child, evaluated)
        for value in _flatten((_dereference(evaluated),)):
            if referenced and (value is None or isinstance(value, str)):
                continue
            tested = True
            truth = _truth(value)
            if isinstance(truth, ErrorValue):
                return truth
            result = result != truth
    if not tested:
        return ErrorValue("#VALUE!", "XOR has no logical values to test")
    return result


# NPER, depreciation (SLN/SYD/DB/DDB/VDB), and WORKINGDAY*/NETWORKDAYS*
# (peeled from __init__.py).

def _nper_call(args: tuple[object, ...]) -> object:
    """Invert the periodic cash-flow equation under an explicit scalar profile."""
    values: list[float] = []
    for argument in args:
        number = _number(argument)
        if isinstance(number, ErrorValue):
            return number
        try:
            numeric = float(number)
        except (OverflowError, TypeError, ValueError):
            return ErrorValue("#NUM!", "financial argument is outside the supported numeric range")
        if not math.isfinite(numeric):
            return ErrorValue("#NUM!", "financial arguments must be finite")
        values.append(numeric)

    rate, payment, present_value = values[:3]
    optional = values[3:] + [0.0] * (2 - len(values[3:]))
    future_value, payment_type = optional
    if rate <= -1.0:
        return ErrorValue("#NUM!", "rate at or below -100% is outside this evaluator profile")
    if payment_type not in (0.0, 1.0):
        return ErrorValue("#NUM!", "type must be 0 or 1 in this evaluator")

    scale = max(abs(payment), abs(present_value), abs(future_value))
    if scale == 0.0:
        return ErrorValue("#NUM!", "NPER has no unique finite solution for zero cash flows")
    scaled_payment = payment / scale
    scaled_present = present_value / scale
    scaled_future = future_value / scale

    if rate == 0.0:
        total_value = scaled_present + scaled_future
        if payment == 0.0:
            return ErrorValue(
                "#NUM!", "NPER has no unique finite solution when rate and payment are zero"
            )
        if total_value == 0.0:
            return 0.0
        if scaled_payment == 0.0:
            return ErrorValue("#NUM!", "NPER result exceeds the supported numeric range")
        result = -total_value / scaled_payment
    else:
        rate_scale = max(1.0, abs(rate))
        scaled_rate = rate / rate_scale
        payment_factor = (1.0 + rate * payment_type) / rate_scale
        numerator = scaled_payment * payment_factor - scaled_future * scaled_rate
        denominator = scaled_payment * payment_factor + scaled_present * scaled_rate
        if not math.isfinite(numerator) or not math.isfinite(denominator):
            return ErrorValue("#NUM!", "NPER logarithm terms exceed the supported numeric range")
        if numerator == 0.0 or denominator == 0.0:
            return ErrorValue("#NUM!", "NPER has no finite logarithmic solution")
        if (numerator < 0.0) != (denominator < 0.0):
            return ErrorValue("#NUM!", "NPER logarithm ratio has no real solution")

        # This difference-over-denominator form preserves tiny rate effects
        # that would disappear if numerator / denominator were rounded first.
        try:
            ratio_delta = -(scaled_rate * (scaled_present + scaled_future) / denominator)
        except OverflowError:
            ratio_delta = math.inf
        if math.isfinite(ratio_delta) and ratio_delta > -1.0:
            log_ratio = math.log1p(ratio_delta)
        else:
            # Taking the difference of logs avoids overflow in the raw ratio.
            log_ratio = math.log(abs(numerator)) - math.log(abs(denominator))
        log_growth = math.log1p(rate)
        result = log_ratio / log_growth

    if not math.isfinite(result):
        return ErrorValue("#NUM!", "NPER result must be finite")
    return result

def _depreciation_period(value: float, label: str) -> int | ErrorValue:
    """Truncate a period input and keep it within the exact binary64 integer range."""
    if abs(value) > _MAX_EXACT_DEPRECIATION_PERIOD:
        return ErrorValue("#NUM!", f"{label} exceeds the supported exact-period range")
    return math.trunc(value)


def _db_rate(cost: float, salvage: float, life: int) -> float:
    """Return DB's three-decimal rate without losing near-equal cost/salvage bits."""
    if salvage == 0.0:
        return 1.0
    ratio = salvage / cost
    log_ratio = (
        math.log1p((salvage - cost) / cost) if ratio > 0.5 else math.log(salvage) - math.log(cost)
    )
    raw_rate = -math.expm1(log_ratio / life)
    rounded = _round_to_precision(raw_rate, 3, "nearest")
    return rounded if isinstance(rounded, float) else raw_rate


def _db_depreciation(
    cost: float, salvage: float, life: float, period: float, month: float
) -> float | ErrorValue:
    if cost <= 0.0 or salvage < 0.0 or salvage > cost:
        return ErrorValue("#NUM!", "DB profile requires cost>0 and 0<=salvage<=cost")
    integer_life = _depreciation_period(life, "life")
    integer_period = _depreciation_period(period, "period")
    integer_month = _depreciation_period(month, "month")
    if isinstance(integer_life, ErrorValue):
        return integer_life
    if isinstance(integer_period, ErrorValue):
        return integer_period
    if isinstance(integer_month, ErrorValue):
        return integer_month
    if integer_life < 1 or integer_period < 1 or integer_period > integer_life + 1:
        return ErrorValue(
            "#NUM!", "DB life and period must fit the positive life-plus-final-period profile"
        )
    if not 1 <= integer_month <= 12:
        return ErrorValue("#NUM!", "DB month must truncate to an integer from 1 through 12")

    rate = _db_rate(cost, salvage, integer_life)
    first = cost * rate * (integer_month / 12.0)
    remaining_after_first = cost - first
    if integer_period == 1:
        result = first
    elif integer_period == integer_life + 1:
        remaining = remaining_after_first * math.pow(1.0 - rate, integer_life - 1)
        result = remaining * rate * ((12 - integer_month) / 12.0)
    else:
        remaining = remaining_after_first * math.pow(1.0 - rate, integer_period - 2)
        result = remaining * rate
    return result if math.isfinite(result) else ErrorValue("#NUM!", "DB result must be finite")


def _ddb_depreciation(
    cost: float, salvage: float, life: float, period: float, factor: float
) -> float | ErrorValue:
    if cost < 0.0 or salvage < 0.0 or salvage > cost or factor <= 0.0:
        return ErrorValue("#NUM!", "DDB profile requires cost>=salvage>=0 and factor>0")
    integer_life = _depreciation_period(life, "life")
    integer_period = _depreciation_period(period, "period")
    if isinstance(integer_life, ErrorValue):
        return integer_life
    if isinstance(integer_period, ErrorValue):
        return integer_period
    if integer_life < 1 or integer_period < 1 or integer_period > integer_life:
        return ErrorValue("#NUM!", "DDB period must truncate to an integer from 1 through life")

    rate = factor / integer_life
    depreciable_basis = cost - salvage
    if integer_period == 1 and rate >= 1.0:
        return depreciable_basis
    if rate == 0.0:
        if cost == 0.0:
            return 0.0
        # A positive factor divided by a large life can underflow to zero
        # even when cost*factor/life is representable. Compute that amount
        # in log space; the omitted geometric decay is below binary64
        # precision throughout the accepted period range for this branch.
        try:
            amount = math.exp(math.log(cost) + math.log(factor) - math.log(integer_life))
        except OverflowError:
            return ErrorValue("#NUM!", "DDB result must be finite")
        result = min(amount, depreciable_basis)
        return result if math.isfinite(result) else ErrorValue("#NUM!", "DDB result must be finite")
    if rate >= 1.0:
        return 0.0
    book_value = cost * math.pow(1.0 - rate, integer_period - 1)
    available = max(book_value - salvage, 0.0)
    result = min(book_value * rate, available)
    return result if math.isfinite(result) else ErrorValue("#NUM!", "DDB result must be finite")


def _vdb_switches_at(
    cost: float,
    salvage: float,
    life: float,
    factor: float,
    rate: float,
    log_q: float,
    period: int,
) -> bool:
    remaining_life = life - period
    if remaining_life <= 0.0 or cost <= salvage:
        return False
    if rate >= 1.0:
        return period == 0 and life < 1.0

    log_book = math.log(cost) + period * log_q
    if salvage > 0.0 and log_book <= math.log(salvage):
        return False
    if remaining_life < 1.0:
        # The DDB amount is capped at the remaining basis, while SLN spreads
        # that basis over a sub-period. The reference behavior switches here.
        return True

    log_available = (
        log_book
        if salvage == 0.0
        else log_book + math.log(-math.expm1(math.log(salvage) - log_book))
    )
    log_ddb = log_book + math.log(factor) - math.log(life)
    log_sln = log_available - math.log(remaining_life)
    return log_ddb < log_sln


def _vdb_switch_period(
    cost: float, salvage: float, life: float, factor: float, rate: float, log_q: float
) -> int | None:
    """Find the first DDB period where SLN wins, in logarithmic time."""
    if cost <= salvage:
        return None
    period_count = math.ceil(life)
    last = period_count - 1
    if not _vdb_switches_at(cost, salvage, life, factor, rate, log_q, last):
        return None
    low = 0
    high = last
    while low < high:
        middle = (low + high) // 2
        if _vdb_switches_at(cost, salvage, life, factor, rate, log_q, middle):
            high = middle
        else:
            low = middle + 1
    return low


def _vdb_cap_period(
    cost: float, salvage: float, life: float, rate: float, log_q: float
) -> int | None:
    """Find the final capped DDB period without traversing the schedule."""
    if salvage <= 0.0 or cost <= salvage or rate == 0.0:
        return None
    if rate >= 1.0:
        return 0

    period_count = math.ceil(life)
    log_cost = math.log(cost)
    log_salvage = math.log(salvage)

    def capped_after(period: int) -> bool:
        return log_cost + (period + 1) * log_q <= log_salvage

    last = period_count - 1
    if not capped_after(last):
        return None
    low = 0
    high = last
    while low < high:
        middle = (low + high) // 2
        if capped_after(middle):
            high = middle
        else:
            low = middle + 1
    return low


def _vdb_period_amount(
    cost: float,
    salvage: float,
    basis: float,
    factor: float,
    life: float,
    rate: float,
    log_q: float,
    period: int,
) -> float:
    if basis <= 0.0:
        return 0.0
    if rate >= 1.0:
        return basis if period == 0 else 0.0
    if rate == 0.0:
        amount = math.exp(math.log(cost) + math.log(factor) - math.log(life))
        prior = amount * period
        remaining = max(basis - min(prior, basis), 0.0)
        return min(amount, remaining)

    log_book = math.log(cost) + period * log_q
    book = math.exp(log_book)
    available = max(book - salvage, 0.0)
    return min(book * rate, available)


def _vdb_geometric_sum(cost: float, rate: float, log_q: float, start: int, count: int) -> float:
    if count <= 0:
        return 0.0
    log_first_book = math.log(cost) + start * log_q
    first_book = math.exp(log_first_book)
    fraction_depreciated = -math.expm1(count * log_q)
    return max(first_book * fraction_depreciated, 0.0)


def _vdb_declining_sum(
    cost: float,
    salvage: float,
    basis: float,
    factor: float,
    life: float,
    rate: float,
    log_q: float,
    cap_period: int | None,
    start: int,
    count: int,
) -> float:
    if count <= 0 or basis <= 0.0:
        return 0.0
    if rate >= 1.0:
        return basis if start == 0 else 0.0
    if rate == 0.0:
        amount = math.exp(math.log(cost) + math.log(factor) - math.log(life))
        prior = amount * start
        already_depreciated = min(prior, basis)
        available = max(basis - already_depreciated, 0.0)
        return min(amount * count, available)

    uncapped_count = count if cap_period is None else max(min(count, cap_period - start), 0)
    total = _vdb_geometric_sum(cost, rate, log_q, start, uncapped_count)
    if cap_period is not None and start <= cap_period < start + count:
        log_cap_book = math.log(cost) + cap_period * log_q
        total += max(math.exp(log_cap_book) - salvage, 0.0)
    return min(max(total, 0.0), basis)


def _vdb_declining_interval(
    start: float,
    end: float,
    cost: float,
    salvage: float,
    basis: float,
    factor: float,
    life: float,
    rate: float,
    log_q: float,
    cap_period: int | None,
) -> float:
    first_period = math.floor(start)
    last_period = math.floor(end)
    if first_period == last_period:
        amount = _vdb_period_amount(cost, salvage, basis, factor, life, rate, log_q, first_period)
        return amount * (end - start)

    first_amount = _vdb_period_amount(cost, salvage, basis, factor, life, rate, log_q, first_period)
    total = first_amount * (first_period + 1.0 - start)
    interior_start = first_period + 1
    interior_count = max(last_period - interior_start, 0)
    total += _vdb_declining_sum(
        cost, salvage, basis, factor, life, rate, log_q, cap_period, interior_start, interior_count
    )
    if end > last_period:
        last_amount = _vdb_period_amount(
            cost, salvage, basis, factor, life, rate, log_q, last_period
        )
        total += last_amount * (end - last_period)
    return min(max(total, 0.0), basis)


def _vdb_depreciation(
    cost: float,
    salvage: float,
    life: float,
    start: float,
    end: float,
    factor: float,
    no_switch: bool,
) -> float | ErrorValue:
    if cost <= 0.0 or salvage < 0.0 or salvage > cost or life <= 0.0 or factor <= 0.0:
        return ErrorValue(
            "#NUM!", "VDB profile requires cost>0, 0<=salvage<=cost, life>0, and factor>0"
        )
    if life > _MAX_EXACT_DEPRECIATION_PERIOD:
        return ErrorValue("#NUM!", "VDB life exceeds the supported exact-period range")
    if start < 0.0 or end < start or end > life:
        return ErrorValue("#NUM!", "VDB profile requires 0<=start_period<=end_period<=life")

    basis = cost - salvage
    if basis == 0.0 or start == end:
        return 0.0

    rate = 1.0 if factor >= life else factor / life
    log_q = math.log1p(-rate) if rate < 1.0 else 0.0
    cap_period = _vdb_cap_period(cost, salvage, life, rate, log_q)
    switch_period = (
        None if no_switch else _vdb_switch_period(cost, salvage, life, factor, rate, log_q)
    )
    if switch_period is None or end <= switch_period:
        result = _vdb_declining_interval(
            start, end, cost, salvage, basis, factor, life, rate, log_q, cap_period
        )
    else:
        result = 0.0
        if start < switch_period:
            result += _vdb_declining_interval(
                start,
                float(switch_period),
                cost,
                salvage,
                basis,
                factor,
                life,
                rate,
                log_q,
                cap_period,
            )
        straight_start = max(start, float(switch_period))
        log_book = math.log(cost) + switch_period * log_q if rate < 1.0 else math.log(cost)
        remaining_basis = max(math.exp(log_book) - salvage, 0.0)
        remaining_life = life - switch_period
        result += remaining_basis * ((end - straight_start) / remaining_life)
        result = min(result, basis)

    return result if math.isfinite(result) else ErrorValue("#NUM!", "VDB result must be finite")


def _depreciation_call(name: str, args: tuple[object, ...]) -> object:
    """Evaluate scalar depreciation kernels after shared coercion and validation."""
    if name == "VDB":
        values: list[float] = []
        for argument in args[:5]:
            number = _number(argument)
            if isinstance(number, ErrorValue):
                return number
            try:
                numeric = float(number)
            except (OverflowError, TypeError, ValueError):
                return ErrorValue("#NUM!", "VDB argument is outside the supported numeric range")
            if not math.isfinite(numeric):
                return ErrorValue("#NUM!", "VDB arguments must be finite")
            values.append(numeric)

        factor = 2.0
        if len(args) >= 6 and args[5] is not _OPTIONAL_OMITTED:
            number = _number(args[5])
            if isinstance(number, ErrorValue):
                return number
            try:
                factor = float(number)
            except (OverflowError, TypeError, ValueError):
                return ErrorValue("#NUM!", "VDB factor is outside the supported numeric range")
            if not math.isfinite(factor):
                return ErrorValue("#NUM!", "VDB arguments must be finite")

        no_switch = False
        if len(args) >= 7 and args[6] is not _OPTIONAL_OMITTED:
            no_switch = _truth(args[6])
            if isinstance(no_switch, ErrorValue):
                return no_switch
            if isinstance(args[6], (int, float)) and not isinstance(args[6], bool):
                if not math.isfinite(float(args[6])):
                    return ErrorValue("#NUM!", "VDB arguments must be finite")

        return _vdb_depreciation(*values, factor, no_switch)

    values: list[float] = []
    for argument in args:
        number = _number(argument)
        if isinstance(number, ErrorValue):
            return number
        try:
            numeric = float(number)
        except (OverflowError, TypeError, ValueError):
            return ErrorValue(
                "#NUM!", "depreciation argument is outside the supported numeric range"
            )
        if not math.isfinite(numeric):
            return ErrorValue("#NUM!", "depreciation arguments must be finite")
        values.append(numeric)

    cost, salvage, life = values[:3]
    if name == "DB":
        month = 12.0 if len(args) == 4 else values[4]
        return _db_depreciation(cost, salvage, life, values[3], month)
    if name == "DDB":
        factor = 2.0 if len(args) == 4 else values[4]
        return _ddb_depreciation(cost, salvage, life, values[3], factor)
    if cost < 0.0 or salvage < 0.0 or life <= 0.0:
        return ErrorValue("#NUM!", "cost and salvage must be nonnegative and life must be positive")

    depreciable_basis = cost - salvage
    if name == "SLN":
        result = depreciable_basis / life
    else:
        period = values[3]
        if period <= 0.0 or period > life:
            return ErrorValue("#NUM!", "period must be greater than zero and no greater than life")
        # Keep the period weight bounded before scaling the basis. Dividing
        # 2 by a tiny fractional life first can overflow even when the final
        # product is finite.
        period_weight = 2.0 * ((life - period + 1.0) / (life + 1.0))
        result = (depreciable_basis / life) * period_weight

    if not math.isfinite(result):
        return ErrorValue("#NUM!", "depreciation result must be finite")
    return result

_STANDARD_WEEKEND = (False, False, False, False, False, True, True)


def _workday_date_serial(value: object, *, out_of_range_code: str = "#VALUE!") -> int | ErrorValue:
    number = _number(value)
    if isinstance(number, ErrorValue):
        return number
    try:
        finite = math.isfinite(number)
    except OverflowError:
        finite = False
    if not finite:
        return ErrorValue("#NUM!", "date argument must be finite")
    serial_day = math.floor(number)
    if not 0 <= serial_day <= _MAX_EXCEL_DATE_SERIAL:
        return ErrorValue(out_of_range_code, "date argument is outside the supported range")
    return serial_day


def _workday_holidays(
    value: object, *, out_of_range_code: str = "#VALUE!"
) -> set[int] | ErrorValue:
    if isinstance(value, ErrorValue):
        return value
    is_range = isinstance(value, _Range)
    # An array constant is a list of values, not a cell range, so text in it
    # is not the ignored text cell of a holiday range.
    if is_range:
        values = value.values
    elif isinstance(value, ArrayValue):
        values = tuple(item for row in value.rows for item in row)
    else:
        values = (value,)
    holidays: set[int] = set()
    for item in values:
        if item is None or item == "":
            continue
        # Text inside a referenced holidays range is ignored as a non-date cell.
        if is_range and isinstance(item, str):
            continue
        serial_day = _workday_date_serial(item, out_of_range_code=out_of_range_code)
        if isinstance(serial_day, ErrorValue):
            return serial_day
        holidays.add(serial_day)
    return holidays


def _is_nonworking_day(serial_day: int, weekend: tuple[bool, ...]) -> bool:
    monday_first_weekday = (_excel_sunday_zero_weekday(serial_day) + 6) % 7
    return weekend[monday_first_weekday]


def _weekend_mask(value: object) -> tuple[bool, ...] | ErrorValue:
    if isinstance(value, str):
        if len(value) != 7 or any(character not in "01" for character in value):
            return ErrorValue("#VALUE!", "weekend mask must contain exactly seven 0/1 characters")
        return tuple(character == "1" for character in value)
    if isinstance(value, _Range):
        return ErrorValue("#VALUE!", "weekend must be a scalar code or mask")
    number = _number(value)
    if isinstance(number, ErrorValue):
        return number
    try:
        finite = math.isfinite(number)
    except OverflowError:
        finite = False
    if not finite or math.trunc(number) != number:
        return ErrorValue("#NUM!", "weekend code must be a supported integer")
    code = int(number)
    if 1 <= code <= 7:
        first_weekend_day = (code - 3) % 7
        return tuple(
            index in {first_weekend_day, (first_weekend_day + 1) % 7} for index in range(7)
        )
    if 11 <= code <= 17:
        weekend_day = (code - 12) % 7
        return tuple(index == weekend_day for index in range(7))
    return ErrorValue("#NUM!", "weekend code must be 1-7 or 11-17")


def _business_days_in_range(
    first_day: int,
    last_day: int,
    holidays: list[int],
    weekend: tuple[bool, ...] = _STANDARD_WEEKEND,
) -> int:
    if first_day > last_day:
        return 0
    length = last_day - first_day + 1
    full_weeks, remaining_days = divmod(length, 7)
    count = full_weeks * (7 - sum(weekend))
    first_remainder_day = first_day + full_weeks * 7
    for offset in range(remaining_days):
        if not _is_nonworking_day(first_remainder_day + offset, weekend):
            count += 1
    first_holiday = bisect_left(holidays, first_day)
    after_last_holiday = bisect_right(holidays, last_day)
    return count - (after_last_holiday - first_holiday)


def _weekday_holidays(
    holidays: set[int], weekend: tuple[bool, ...] = _STANDARD_WEEKEND
) -> list[int]:
    return sorted(holiday for holiday in holidays if not _is_nonworking_day(holiday, weekend))


def _networkdays_count(
    start_day: int,
    end_day: int,
    holidays: set[int],
    weekend: tuple[bool, ...] = _STANDARD_WEEKEND,
) -> int:
    direction = 1 if start_day <= end_day else -1
    first_day, last_day = sorted((start_day, end_day))
    return direction * _business_days_in_range(
        first_day, last_day, _weekday_holidays(holidays, weekend), weekend
    )


def _workday_result(
    start_day: int,
    offset: int,
    holidays: set[int],
    weekend: tuple[bool, ...] = _STANDARD_WEEKEND,
) -> int | None:
    if offset == 0:
        return start_day
    direction = 1 if offset > 0 else -1
    maximum_distance = _MAX_EXCEL_DATE_SERIAL - start_day if direction > 0 else start_day
    if maximum_distance == 0:
        return None
    holiday_days = _weekday_holidays(holidays, weekend)

    def count_at_distance(distance: int) -> int:
        if direction > 0:
            return _business_days_in_range(
                start_day + 1, start_day + distance, holiday_days, weekend
            )
        return _business_days_in_range(start_day - distance, start_day - 1, holiday_days, weekend)

    target = abs(offset)
    if count_at_distance(maximum_distance) < target:
        return None
    low, high = 1, maximum_distance
    while low < high:
        middle = (low + high) // 2
        if count_at_distance(middle) >= target:
            high = middle
        else:
            low = middle + 1
    return start_day + direction * low


def _working_day_call(
    name: str,
    arguments: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    international = name.endswith(".INTL")
    is_workday = name.startswith("WORKDAY")
    maximum_arity = 4 if international else 3
    if not 2 <= len(arguments) <= maximum_arity:
        return _arity(name, f"2 or {maximum_arity}", len(arguments))

    holiday_index = 3 if international else 2
    # Shared precedence: evaluate scalar slots (and a scalar holiday) first,
    # refuse ranges on date/day/weekend, then first error before domain checks.
    start_value = _eval_value(arguments[0], cells, sheet_name, budget)
    second_value = _eval_value(arguments[1], cells, sheet_name, budget)
    weekend_value: object | None = None
    if international and len(arguments) >= 3 and arguments[2].kind != "missing":
        weekend_value = _eval_value(arguments[2], cells, sheet_name, budget)
    holiday_value: object | None = None
    if len(arguments) > holiday_index and arguments[holiday_index].kind != "missing":
        holiday_value = _eval_value(arguments[holiday_index], cells, sheet_name, budget)

    scalar_slots: list[object] = [start_value, second_value]
    if weekend_value is not None:
        scalar_slots.append(weekend_value)
    if any(isinstance(value, (_Range, ArrayValue)) for value in scalar_slots):
        return ErrorValue("#VALUE!", f"{name} date/day/weekend arguments must be scalar")
    if holiday_value is not None and not isinstance(holiday_value, (_Range, ArrayValue)):
        scalar_slots.append(holiday_value)
    for value in scalar_slots:
        if isinstance(value, ErrorValue):
            return value

    date_range_error = "#NUM!" if international else "#VALUE!"
    start_day = _workday_date_serial(start_value, out_of_range_code=date_range_error)
    if isinstance(start_day, ErrorValue):
        return start_day

    if is_workday:
        days = _number(second_value)
        if isinstance(days, ErrorValue):
            return days
        try:
            finite = math.isfinite(days)
        except OverflowError:
            finite = False
        if not finite or abs(days) > _MAX_EXCEL_DATE_SERIAL + 1:
            return ErrorValue("#NUM!", "working-day offset is outside the supported range")
        offset = math.trunc(days)
        if abs(offset) > _MAX_EXCEL_DATE_SERIAL + 1:
            return ErrorValue("#NUM!", "working-day offset is outside the supported range")
    else:
        end_day = _workday_date_serial(second_value, out_of_range_code=date_range_error)
        if isinstance(end_day, ErrorValue):
            return end_day

    weekend = _STANDARD_WEEKEND
    if weekend_value is not None:
        weekend_result = _weekend_mask(weekend_value)
        if isinstance(weekend_result, ErrorValue):
            return weekend_result
        weekend = weekend_result
    if name == "WORKDAY.INTL" and all(weekend):
        return ErrorValue("#VALUE!", "WORKDAY.INTL does not accept a seven-day weekend")

    holidays: set[int] = set()
    if holiday_value is not None:
        holiday_result = _workday_holidays(holiday_value, out_of_range_code=date_range_error)
        if isinstance(holiday_result, ErrorValue):
            return holiday_result
        holidays = holiday_result

    if not is_workday:
        return _networkdays_count(start_day, end_day, holidays, weekend)
    result = _workday_result(start_day, offset, holidays, weekend)
    if result is None:
        return ErrorValue("#NUM!", "WORKDAY result is outside the supported date range")
    return result

# TVM payment family + AMORLINC/AMORDEGRC (peeled from __init__.py).

def _amor_stub_day_count(purchase: int, first_period: int, basis: int) -> tuple[int, int]:
    """Return stub days and the basis denominator, counting serial 60 as 1900-02-29."""
    if basis in (0, 4):
        return _days360_serials(purchase, first_period, european=(basis == 4)), 360
    actual_days = first_period - purchase
    if basis == 1:
        purchase_year, _, _ = _excel_serial_ymd(purchase)
        first_year, _, _ = _excel_serial_ymd(first_period)
        # Serial 60 is the Excel 1900-system phantom February 29 in this profile.
        includes_february_29 = purchase <= 60 <= first_period or any(
            purchase <= _excel_ymd_to_serial(year, 2, 29) <= first_period
            for year in range(purchase_year, first_year + 1)
            if year != 1900 and _is_excel_leap_year(year)
        )
        return actual_days, 366 if includes_february_29 else 365
    return actual_days, 365


def _capped_positive_product(limit: float, factors: tuple[float, ...]) -> float:
    """Multiply positive factors without overflow, saturating the result at limit."""
    if limit <= 0.0 or any(factor == 0.0 for factor in factors):
        return 0.0
    if not math.isfinite(limit):
        return 0.0
    if any(math.isnan(factor) or factor < 0.0 for factor in factors):
        return 0.0
    if any(math.isinf(factor) for factor in factors):
        return limit

    product = 1.0
    for factor in factors:
        product *= factor
        if math.isinf(product):
            log_product = math.fsum(math.log(item) for item in factors)
            if log_product >= math.log(limit):
                return limit
            try:
                recovered = math.exp(log_product)
            except OverflowError:
                return limit
            return min(recovered, limit) if math.isfinite(recovered) else limit
        if product == 0.0:
            return 0.0
    return min(product, limit)


def _amor_depreciation_call(name: str, args: tuple[object, ...]) -> float | ErrorValue:
    """Evaluate AMORLINC or AMORDEGRC under the bounded day-count profile."""
    cost_value = _number(args[0])
    if isinstance(cost_value, ErrorValue):
        return cost_value
    purchase = _day_count_serial(args[1], error_code="#VALUE!")
    if isinstance(purchase, ErrorValue):
        return purchase
    first_period = _day_count_serial(args[2], error_code="#VALUE!")
    if isinstance(first_period, ErrorValue):
        return first_period
    salvage_value = _number(args[3])
    if isinstance(salvage_value, ErrorValue):
        return salvage_value
    period_value = _number(args[4])
    if isinstance(period_value, ErrorValue):
        return period_value
    rate_value = _number(args[5])
    if isinstance(rate_value, ErrorValue):
        return rate_value
    basis_value: object = 0 if len(args) < 7 or args[6] is _OPTIONAL_OMITTED else args[6]
    basis_number = _number(basis_value)
    if isinstance(basis_number, ErrorValue):
        return basis_number

    try:
        cost = float(cost_value)
        salvage = float(salvage_value)
        rate = float(rate_value)
    except (OverflowError, TypeError, ValueError):
        return ErrorValue("#NUM!", "depreciation argument is outside the supported numeric range")
    if not all(math.isfinite(value) for value in (cost, salvage, rate)):
        return ErrorValue("#NUM!", "depreciation arguments must be finite")
    if isinstance(period_value, float) and not math.isfinite(period_value):
        return ErrorValue("#NUM!", "period must be finite")
    if isinstance(basis_number, float) and not math.isfinite(basis_number):
        return ErrorValue("#NUM!", "basis must be finite")
    period = math.trunc(period_value)
    basis = math.trunc(basis_number)

    if cost <= 0.0 or not 0.0 <= salvage < cost or rate <= 0.0:
        return ErrorValue("#NUM!", "profile requires cost>0, 0<=salvage<cost, and rate>0")
    if purchase >= first_period:
        return ErrorValue("#NUM!", "purchase date must precede first_period")
    if not 0 <= period <= 100_000:
        return ErrorValue("#NUM!", "period must be from 0 through 100000")
    if basis not in (0, 1, 3, 4):
        return ErrorValue("#NUM!", "basis must be 0, 1, 3, or 4")

    try:
        raw_life = 1.0 / rate
    except (OverflowError, ZeroDivisionError):
        return ErrorValue("#NUM!", "depreciation life is outside the supported range")
    if not math.isfinite(raw_life) or raw_life > _MAX_EXACT_DEPRECIATION_PERIOD:
        return ErrorValue("#NUM!", "depreciation life exceeds the supported exact-period range")
    effective_life = math.ceil(raw_life)
    if name == "AMORDEGRC" and (raw_life <= 3.0 or 4.0 <= raw_life <= 5.0):
        return ErrorValue("#NUM!", "raw life is outside the AMORDEGRC supported profile")

    if name == "AMORDEGRC":
        if 3 <= effective_life <= 4:
            coefficient = 1.5
        elif 5 <= effective_life <= 6:
            coefficient = 2.0
        elif effective_life > 6:
            coefficient = 2.5
        else:
            coefficient = 1.0
        effective_rate = rate * coefficient
        if not math.isfinite(effective_rate):
            return ErrorValue("#NUM!", "effective depreciation rate must be finite")
    else:
        effective_rate = rate

    if period > effective_life:
        return 0.0
    stub_days, days_in_year = _amor_stub_day_count(purchase, first_period, basis)
    stub_fraction = stub_days / days_in_year
    depreciable_basis = cost - salvage
    if not math.isfinite(stub_fraction):
        return ErrorValue("#NUM!", "stub fraction must be finite")
    prorated_stub_product = _capped_positive_product(
        depreciable_basis, (cost, effective_rate, stub_fraction)
    )

    if name == "AMORLINC":
        stub = prorated_stub_product
        if stub == 0.0:
            stub = _capped_positive_product(depreciable_basis, (cost, rate, 1.0))
        if period == 0:
            return stub
        first_period_basis = max(depreciable_basis - stub, 0.0)
        amount_per_period = _capped_positive_product(depreciable_basis, (cost, rate, 1.0))
        prior_amount = _capped_positive_product(
            first_period_basis, (amount_per_period, float(period - 1), 1.0)
        )
        remaining = max(first_period_basis - prior_amount, 0.0)
        return min(amount_per_period, remaining)

    stub_product = prorated_stub_product
    if stub_product == 0.0:
        stub_product = _capped_positive_product(depreciable_basis, (cost, effective_rate, 1.0))
    stub = (
        depreciable_basis
        if stub_product >= depreciable_basis
        else min(_round_half_away_from_zero(stub_product), depreciable_basis)
    )
    if period == 0:
        return stub
    remaining = cost - stub
    depreciation_rate = effective_rate
    # Reference-derived profile extends only calc_t; period eligibility uses base life above.
    terminal_life = effective_life + int(prorated_stub_product > 0.0)
    amount = 0.0
    for counted_period in range(2, period + 2):
        calc_t = terminal_life - counted_period
        if calc_t == 2:
            amount = remaining * 0.5
            depreciation_rate = 1.0
        else:
            amount = remaining * depreciation_rate
        if not math.isfinite(amount):
            return ErrorValue("#NUM!", "period depreciation must be finite")
        if remaining < salvage:
            amount = min(amount, max(remaining - salvage, 0.0))
        amount = _round_half_away_from_zero(amount)
        remaining -= amount
        if not math.isfinite(remaining):
            return ErrorValue("#NUM!", "remaining depreciation must be finite")
    return amount


def _tvm_call(name: str, args: tuple[object, ...]) -> object:
    """Evaluate scalar time-value-of-money functions under a shared rate profile."""
    values: list[float] = []
    for argument in args:
        number = _number(argument)
        if isinstance(number, ErrorValue):
            return number
        try:
            numeric = float(number)
        except (OverflowError, TypeError, ValueError):
            return ErrorValue("#NUM!", "financial argument is outside the supported numeric range")
        if not math.isfinite(numeric):
            return ErrorValue("#NUM!", "financial arguments must be finite")
        values.append(numeric)

    rate, nper, cash_input = values[:3]
    optional = values[3:] + [0.0] * (2 - len(values[3:]))
    endpoint_value, payment_type = optional
    if rate <= -1.0:
        return ErrorValue("#NUM!", "rate at or below -100% is outside this evaluator profile")
    if nper < 0.0:
        return ErrorValue("#NUM!", "negative payment periods are outside this evaluator profile")
    if payment_type not in (0.0, 1.0):
        return ErrorValue("#NUM!", "type must be 0 or 1 in this evaluator")

    if rate == 0.0:
        if name == "FV":
            result = -(endpoint_value + cash_input * nper)
        elif name == "PV":
            result = -(endpoint_value + cash_input * nper)
        else:
            if nper == 0.0:
                return ErrorValue("#DIV/0!", "PMT has zero payment periods")
            result = -(cash_input + endpoint_value) / nper
    else:
        exponent = nper * math.log1p(rate)
        if not math.isfinite(exponent):
            return ErrorValue("#NUM!", "rate and nper exceed the supported numeric range")
        payment_factor = 1.0 + rate * payment_type
        if not math.isfinite(payment_factor):
            return ErrorValue("#NUM!", "payment timing factor is outside the supported range")
        try:
            if name == "FV":
                growth = math.exp(exponent)
                annuity = math.expm1(exponent) / rate
                result = -(endpoint_value * growth + cash_input * payment_factor * annuity)
            else:
                discount = math.exp(-exponent)
                annuity = -math.expm1(-exponent) / rate * payment_factor
                if name == "PV":
                    result = -(endpoint_value * discount + cash_input * annuity)
                else:
                    if annuity == 0.0:
                        return ErrorValue("#DIV/0!", "PMT annuity factor is zero")
                    result = -(cash_input + endpoint_value * discount) / annuity
        except OverflowError:
            return ErrorValue("#NUM!", "financial result exceeds the supported numeric range")

    if not math.isfinite(result):
        return ErrorValue("#NUM!", "financial result must be finite")
    return result


def _payment_component_call(name: str, args: tuple[object, ...]) -> object:
    """Split a periodic payment into interest and principal under a scalar profile."""
    values: list[float] = []
    for argument in args:
        number = _number(argument)
        if isinstance(number, ErrorValue):
            return number
        try:
            numeric = float(number)
        except (OverflowError, TypeError, ValueError):
            return ErrorValue("#NUM!", "financial argument is outside the supported numeric range")
        if not math.isfinite(numeric):
            return ErrorValue("#NUM!", "financial arguments must be finite")
        values.append(numeric)

    rate, period, nper, present_value = values[:4]
    optional = values[4:] + [0.0] * (2 - len(values[4:]))
    future_value, payment_type = optional
    if rate <= -1.0:
        return ErrorValue("#NUM!", "rate at or below -100% is outside this evaluator profile")
    if payment_type not in (0.0, 1.0):
        return ErrorValue("#NUM!", "type must be 0 or 1 in this evaluator")
    if period < 1.0 or period > nper:
        return ErrorValue("#NUM!", "period must be within 1 through nper in this evaluator")

    payment_due = _tvm_call("PMT", (rate, nper, present_value, future_value, payment_type))
    if isinstance(payment_due, ErrorValue):
        return payment_due
    if rate == 0.0:
        return 0.0 if name == "IPMT" else payment_due

    payment_end = payment_due
    if payment_type == 1.0:
        payment_end = _tvm_call("PMT", (rate, nper, present_value, future_value, 0.0))
        if isinstance(payment_end, ErrorValue):
            return payment_end

    exponent = (period - 1.0) * math.log1p(rate)
    if not math.isfinite(exponent):
        return ErrorValue("#NUM!", "period growth exceeds the supported numeric range")
    try:
        previous_growth = math.exp(exponent)
        previous_growth_delta = math.expm1(exponent)
    except OverflowError:
        return ErrorValue("#NUM!", "period growth exceeds the supported numeric range")

    interest_end = -(present_value * rate * previous_growth + payment_end * previous_growth_delta)
    if payment_type == 1.0:
        interest = 0.0 if period == 1.0 else interest_end / (1.0 + rate)
    else:
        interest = interest_end
    result = interest if name == "IPMT" else payment_due - interest
    if not math.isfinite(result):
        return ErrorValue("#NUM!", "payment component must be finite")
    return result


def _cumulative_payment_call(name: str, args: tuple[object, ...]) -> object:
    """Evaluate cumulative loan components with a closed-form period sum.

    Fractional range endpoints select the integer payment periods they enclose;
    an end period beyond nper is rejected as an explicit evaluator profile.
    """
    values: list[float] = []
    for argument in args:
        number = _number(argument)
        if isinstance(number, ErrorValue):
            return number
        try:
            numeric = float(number)
        except (OverflowError, TypeError, ValueError):
            return ErrorValue("#NUM!", "financial argument is outside the supported numeric range")
        if not math.isfinite(numeric):
            return ErrorValue("#NUM!", "financial arguments must be finite")
        values.append(numeric)

    rate, nper, present_value, start_period, end_period, payment_type = values
    if rate <= 0.0 or nper <= 0.0 or present_value <= 0.0:
        return ErrorValue("#NUM!", "rate, nper, and pv must be positive")
    if start_period < 1.0 or end_period < 1.0 or start_period > end_period:
        return ErrorValue("#NUM!", "period range must be ordered and start at 1 or later")
    if payment_type not in (0.0, 1.0):
        return ErrorValue("#NUM!", "type must be 0 or 1")
    max_exact_period = float(2**53)
    if end_period > nper or end_period > max_exact_period:
        return ErrorValue("#NUM!", "end_period must not exceed nper or the exact period limit")

    first_period = math.ceil(start_period)
    last_period = math.floor(end_period)
    if first_period > last_period:
        return 0.0
    period_count = float(last_period - first_period + 1)

    log_growth = math.log1p(rate)
    horizon = nper * rate
    interest_first = max(first_period, 2) if payment_type == 1.0 else first_period
    if name != "CUMIPMT" or interest_first > last_period:
        cumulative_interest = 0.0
    else:
        interest_count = float(last_period - interest_first + 1)
        if horizon < 1e-12:
            # The exact closed form approaches a simple average balance as the
            # whole loan's rate tends to zero. This branch avoids subtracting
            # log terms whose true sum can be smaller than one ULP.
            midpoint_before_payment = (interest_first - 1.0) + (interest_count - 1.0) / 2.0
            remaining_fraction = (nper - midpoint_before_payment) / nper
            interest_factor = interest_count * remaining_fraction
            cumulative_interest = -present_value * rate * interest_factor
        else:
            first_exponent = (interest_first - 1.0 - nper) * log_growth
            range_log = interest_count * log_growth
            denominator_log = -math.expm1(-nper * log_growth)
            log_average = first_exponent + _log_exprel(range_log) + _log_log1p_over_rate(rate)
            # Each selected period contributes 1 - q**(period-1-nper).
            # Computing the complement through expm1 preserves small values.
            interest_weight = -interest_count * math.expm1(log_average)
            cumulative_interest = -present_value * rate * interest_weight / denominator_log
        if payment_type == 1.0:
            cumulative_interest /= 1.0 + rate
        if not math.isfinite(cumulative_interest):
            return ErrorValue("#NUM!", "cumulative interest must be finite")

    if name != "CUMPRINC":
        cumulative_principal = 0.0
    elif horizon < 1e-12:
        cumulative_principal = -present_value * (period_count / nper)
    else:
        principal_first = max(first_period, 2) if payment_type == 1.0 else first_period
        cumulative_principal = 0.0
        if principal_first <= last_period:
            principal_count = float(last_period - principal_first + 1)
            principal_range_log = principal_count * log_growth
            log_principal_magnitude = (
                math.log(present_value)
                + (last_period - nper) * log_growth
                + _log1mexp_negative(principal_range_log)
                - _log1mexp_negative(nper * log_growth)
            )
            try:
                cumulative_principal = -math.exp(log_principal_magnitude)
            except OverflowError:
                return ErrorValue(
                    "#NUM!", "cumulative principal exceeds the supported numeric range"
                )
            if payment_type == 1.0:
                cumulative_principal /= 1.0 + rate
        if payment_type == 1.0 and first_period <= 1.0 <= last_period:
            payment_due = _tvm_call("PMT", (rate, nper, present_value, 0.0, 1.0))
            if isinstance(payment_due, ErrorValue):
                return payment_due
            cumulative_principal += float(payment_due)

    result = cumulative_interest if name == "CUMIPMT" else cumulative_principal
    if not math.isfinite(result):
        return ErrorValue("#NUM!", "cumulative payment component must be finite")
    return result


def _log_exprel(value: float) -> float:
    """Return log((exp(value)-1)/value) without losing small values."""
    if value < 1e-4:
        square = value * value
        return (
            value / 2.0
            + square / 24.0
            - square * square / 2880.0
            + square * square * square / 181440.0
        )
    if value > 50.0:
        return value + math.log1p(-math.exp(-value)) - math.log(value)
    return math.log(math.expm1(value) / value)


def _log_log1p_over_rate(rate: float) -> float:
    """Return log(log1p(rate)/rate), including its small-rate series."""
    if rate < 1e-4:
        square = rate * rate
        return (
            -rate / 2.0
            + 5.0 * square / 24.0
            - square * rate / 8.0
            + 251.0 * square * square / 2880.0
        )
    return math.log(math.log1p(rate) / rate)


def _log1mexp_negative(value: float) -> float:
    """Return log(1-exp(-value)) for a positive value without cancellation."""
    if value <= math.log(2.0):
        return math.log(-math.expm1(-value))
    return math.log1p(-math.exp(-value))


def _mod_quotient_call(name: str, args: tuple[object, ...]) -> object:
    """MOD / QUOTIENT bodies after eager flatten (twin of Rust).

    Arity / first-error / flatten stay in ``__init__._function``.
    """
    if name == "MOD":
        number, divisor = _number(args[0]), _number(args[1])
        if isinstance(number, ErrorValue):
            return number
        if isinstance(divisor, ErrorValue):
            return divisor
        try:
            numerator, denominator = float(number), float(divisor)
        except (OverflowError, TypeError, ValueError):
            return ErrorValue("#NUM!", "MOD arguments are outside the supported numeric range")
        if not math.isfinite(numerator) or not math.isfinite(denominator):
            return ErrorValue("#NUM!", "MOD arguments must be finite")
        if denominator == 0:
            return ErrorValue("#DIV/0!", "MOD divisor is zero")
        quotient = numerator / denominator
        if not math.isfinite(quotient):
            return ErrorValue("#NUM!", "MOD quotient is outside the supported numeric range")
        result = numerator - denominator * math.floor(quotient)
        return result if math.isfinite(result) else ErrorValue("#NUM!", "MOD result is not finite")
    if name == "QUOTIENT":
        number, divisor = _number(args[0]), _number(args[1])
        if isinstance(number, ErrorValue):
            return number
        if isinstance(divisor, ErrorValue):
            return divisor
        try:
            numerator, denominator = float(number), float(divisor)
        except (OverflowError, TypeError, ValueError):
            return ErrorValue("#NUM!", "QUOTIENT arguments are outside the supported numeric range")
        if not math.isfinite(numerator) or not math.isfinite(denominator):
            return ErrorValue("#NUM!", "QUOTIENT arguments must be finite")
        if denominator == 0:
            return ErrorValue("#DIV/0!", "QUOTIENT divisor is zero")
        quotient = numerator / denominator
        if not math.isfinite(quotient):
            return ErrorValue("#NUM!", "QUOTIENT result is outside the supported numeric range")
        return int(_round_to_whole(quotient, "toward-zero"))
    return ErrorValue("#NAME?", f"unsupported function {name}")


def _positional_text_date_call(
    name: str, args: tuple[object, ...], budget: _WildcardBudget
) -> object:
    """Positional text and date helpers after eager flatten (twin of Rust).

    Name set: LEFT RIGHT MID LEN UPPER LOWER TRIM SUBSTITUTE FIND SEARCH
    DATE MONTH DAY YEAR DAYS EDATE EOMONTH. Arity / first-error / flatten
    stay in ``__init__._function``.
    """
    if name in {"MONTH", "DAY", "YEAR"}:
        serial = _number(args[0])
        if isinstance(serial, ErrorValue):
            return serial
        try:
            floored = math.floor(float(serial))
        except (OverflowError, ValueError):
            return ErrorValue("#NUM!", "date serial is outside supported range")
        # Engine's serial-0 profile (MONTH 1, DAY 0, YEAR 1900), not an Excel observation.
        if floored == 0:
            return {"MONTH": 1, "DAY": 0, "YEAR": 1900}[name]
        try:
            year, month, day = _excel_serial_ymd(float(serial))
        except (OverflowError, ValueError):
            return ErrorValue("#NUM!", "date serial is outside supported range")
        return {"MONTH": month, "DAY": day, "YEAR": year}[name]
    if name == "DAYS":
        end_date, start_date = (_number(value) for value in args)
        if isinstance(end_date, ErrorValue):
            return end_date
        if isinstance(start_date, ErrorValue):
            return start_date
        try:
            end_number, start_number = float(end_date), float(start_date)
        except (OverflowError, TypeError, ValueError):
            return ErrorValue("#NUM!", "date serial is outside supported range")
        if not math.isfinite(end_number) or not math.isfinite(start_number):
            return ErrorValue("#NUM!", "date serial must be finite")
        try:
            _excel_serial_ymd(end_number)
            _excel_serial_ymd(start_number)
        except (OverflowError, ValueError):
            return ErrorValue("#NUM!", "date serial is outside supported range")
        return end_number - start_number
    if name in {"EDATE", "EOMONTH"}:
        start_number, months_number = (_number(value) for value in args)
        if isinstance(start_number, ErrorValue):
            return start_number
        if isinstance(months_number, ErrorValue):
            return months_number
        try:
            serial = float(start_number)
            months_value = float(months_number)
        except (OverflowError, TypeError, ValueError):
            return ErrorValue("#NUM!", "date arguments are outside supported range")
        if not math.isfinite(serial) or not math.isfinite(months_value):
            return ErrorValue("#NUM!", "date arguments must be finite")
        try:
            year, month, day = _excel_serial_ymd(serial)
        except (OverflowError, ValueError):
            code = "#VALUE!" if name == "EDATE" else "#NUM!"
            return ErrorValue(code, "start_date is outside the supported date range")
        month_offset = math.trunc(months_value)
        target_index = year * 12 + (month - 1) + month_offset
        target_year, target_month_zero = divmod(target_index, 12)
        target_month = target_month_zero + 1
        if not 1 <= target_year <= 9999:
            return ErrorValue("#NUM!", "target month is outside the supported date range")
        if name == "EDATE":
            last_day = _days_in_month(target_year, target_month)
            target_day = min(day, last_day)
        else:
            target_day = _days_in_month(target_year, target_month)
        try:
            target_serial = _excel_ymd_to_serial(target_year, target_month, target_day)
        except (OverflowError, ValueError):
            return ErrorValue("#NUM!", "target date is outside the supported date range")
        # Dates before 1899-12-31 (serial 0) have no serial in the 1900 date
        # system; the year check above does not catch them.
        if not 0 <= target_serial <= _MAX_EXCEL_DATE_SERIAL:
            return ErrorValue("#NUM!", "target date is outside the supported date range")
        return target_serial
    if name in {"LEFT", "RIGHT"}:
        text = _text(args[0])
        if isinstance(text, ErrorValue):
            return text
        count = 1 if len(args) == 1 else _whole_number(args[1])
        if isinstance(count, ErrorValue):
            return count
        if not isinstance(count, int) or count < 0:
            return ErrorValue("#VALUE!", "character count must be a non-negative integer")
        return text[:count] if name == "LEFT" else (text[-count:] if count else "")
    if name == "MID":
        text = _text(args[0])
        if isinstance(text, ErrorValue):
            return text
        start, count = _whole_number(args[1]), _whole_number(args[2])
        if isinstance(start, ErrorValue):
            return start
        if isinstance(count, ErrorValue):
            return count
        if not isinstance(start, int) or not isinstance(count, int) or start < 1 or count < 0:
            return ErrorValue("#VALUE!", "MID start must be at least 1 and length non-negative")
        return text[start - 1 : start - 1 + count]
    if name == "LEN":
        text = _text(args[0])
        return text if isinstance(text, ErrorValue) else len(text)
    if name == "UPPER":
        text = _text(args[0])
        return text if isinstance(text, ErrorValue) else _check_text_result(text.upper())
    if name == "LOWER":
        text = _text(args[0])
        return text if isinstance(text, ErrorValue) else _check_text_result(text.lower())
    if name == "TRIM":
        # Excel TRIM removes ASCII spaces at the ends and collapses runs of
        # ASCII spaces internally; it does not normalize every Unicode space.
        text = _text(args[0])
        return text if isinstance(text, ErrorValue) else re.sub(r" +", " ", text.strip(" "))
    if name == "SUBSTITUTE":
        text, old, new = (_text(value) for value in args[:3])
        for value in (text, old, new):
            if isinstance(value, ErrorValue):
                return value
        if len(args) == 3:
            return _substitute_bounded(text, old, new)
        instance = _whole_number(args[3])
        if isinstance(instance, ErrorValue):
            return instance
        if not isinstance(instance, int) or instance < 1:
            return ErrorValue("#VALUE!", "SUBSTITUTE instance_num must be a positive integer")
        return _substitute_bounded(text, old, new, instance)
    if name in {"FIND", "SEARCH"}:
        needle, haystack = _text(args[0]), _text(args[1])
        if isinstance(needle, ErrorValue):
            return needle
        if isinstance(haystack, ErrorValue):
            return haystack
        start = 1 if len(args) < 3 else _whole_number(args[2])
        if isinstance(start, ErrorValue):
            return start
        if not isinstance(start, int) or start < 1 or start > len(haystack) + 1:
            return ErrorValue(
                "#VALUE!", f"{name} start_num must be from 1 through text length plus 1"
            )
        if name == "SEARCH":
            # Microsoft: SEARCH accepts ? (one character), * (any run) and ~
            # to escape either; the result is where the earliest match starts.
            pattern = _wildcard_pattern(needle)
            if isinstance(pattern, ErrorValue):
                return pattern
            if pattern is not None:
                found = _wildcard_search(pattern, haystack, start - 1, budget)
                if isinstance(found, ErrorValue):
                    return found
                return (
                    found + 1
                    if found is not None
                    else ErrorValue("#VALUE!", "SEARCH text was not found")
                )
            needle, haystack = needle.casefold(), haystack.casefold()
        found = haystack.find(needle, start - 1)
        return found + 1 if found >= 0 else ErrorValue("#VALUE!", f"{name} text was not found")
    if name == "DATE":
        numbers = [_number(value) for value in args]
        for value in numbers:
            if isinstance(value, ErrorValue):
                return value
        # ECMA-376 Part 1 18.17.7.74 truncates year, month and day to
        # integers; MS-OI29500 lists no Office exception to that.
        year, month, day = (math.trunc(value) for value in numbers)
        if year < 0 or year > 9999:
            return ErrorValue("#NUM!", "DATE year is outside Excel's supported range")
        # Excel maps years 0..1899 to 1900..3799 and normalizes month overflow.
        year = year + 1900 if year < 1900 else year
        year += (month - 1) // 12
        month = (month - 1) % 12 + 1
        try:
            month_start = date(year, month, 1)
            # Add the day offset in Excel serial space so serial 60 remains
            # the fictional 1900-02-29 during DATE overflow normalization.
            serial = _date_to_excel_serial(month_start) + day - 1
            if not 0 <= serial <= _MAX_EXCEL_DATE_SERIAL:
                return ErrorValue("#NUM!", "DATE result is outside Excel's supported range")
            return serial
        except (OverflowError, ValueError):
            return ErrorValue("#NUM!", "DATE result is outside supported date range")
    return ErrorValue("#NAME?", f"unsupported function {name}")


def _text_extract_call(
    name: str,
    arguments: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """TEXTBEFORE / TEXTAFTER extract (twin of Rust ``text_extract``).

    Arity and early ``_eval`` dispatch stay in ``__init__``. Shared delimiter
    matching lives beside this helper so TEXTSPLIT can call it too.
    """
    if not 2 <= len(arguments) <= 6:
        return _arity(name, "2 through 6", len(arguments))

    def read(index: int) -> tuple[object, bool] | ErrorValue:
        if index >= len(arguments) or arguments[index].kind == "missing":
            return None, False
        value = _eval_value(arguments[index], cells, sheet_name, budget)
        if isinstance(value, _Range):
            return ErrorValue("#VALUE!", f"{name} arguments must be scalar in this evaluator")
        return value, True

    text_arg = read(0)
    delimiter_arg = read(1)
    if isinstance(text_arg, ErrorValue):
        return text_arg
    if isinstance(delimiter_arg, ErrorValue):
        return delimiter_arg
    text_value, _ = text_arg
    delimiter_value, _ = delimiter_arg
    if isinstance(text_value, ErrorValue):
        return text_value
    if isinstance(delimiter_value, ErrorValue):
        return delimiter_value
    text = _text(text_value)
    if isinstance(text, ErrorValue):
        return text
    delimiter = _text(delimiter_value)
    if isinstance(delimiter, ErrorValue):
        return delimiter

    instance_arg = read(2)
    if isinstance(instance_arg, ErrorValue):
        return instance_arg
    instance_value, instance_present = instance_arg
    instance_number = 1
    if instance_present:
        number = _number(instance_value)
        if isinstance(number, ErrorValue):
            return number
        if isinstance(number, float):
            if not math.isfinite(number) or not number.is_integer():
                return ErrorValue("#VALUE!", f"{name} instance_num must be a non-zero integer")
            number = int(number)
        if not isinstance(number, int) or number == 0:
            return ErrorValue("#VALUE!", f"{name} instance_num must be a non-zero integer")
        instance_number = number

    match_arg = read(3)
    if isinstance(match_arg, ErrorValue):
        return match_arg
    match_value, match_present = match_arg
    match_mode = 0
    if match_present:
        number = _number(match_value)
        if isinstance(number, ErrorValue):
            return number
        if number not in (0, 1):
            return ErrorValue("#VALUE!", f"{name} match_mode must be 0 or 1")
        match_mode = int(number)

    end_arg = read(4)
    if isinstance(end_arg, ErrorValue):
        return end_arg
    end_value, end_present = end_arg
    match_end = 0
    if end_present:
        number = _number(end_value)
        if isinstance(number, ErrorValue):
            return number
        if number not in (0, 1):
            return ErrorValue("#VALUE!", f"{name} match_end must be 0 or 1")
        match_end = int(number)

    if text == "":
        return ""
    if abs(instance_number) > len(text):
        return ErrorValue("#VALUE!", f"{name} instance_num exceeds the text length")

    if delimiter == "":
        if abs(instance_number) != 1:
            return _text_extract_fallback(name, arguments, cells, sheet_name, budget)
        if name == "TEXTBEFORE":
            return "" if instance_number > 0 else text
        return text if instance_number > 0 else ""

    matches = _text_delimiter_matches(text, delimiter, match_mode == 1)
    if match_end and not any(end == len(text) for _, end in matches):
        matches.append((len(text), len(text)))
    match_index = instance_number - 1 if instance_number > 0 else instance_number
    if match_index < 0:
        match_index += len(matches)
    if not 0 <= match_index < len(matches):
        return _text_extract_fallback(name, arguments, cells, sheet_name, budget)
    start, end = matches[match_index]
    return text[:start] if name == "TEXTBEFORE" else text[end:]


def _text_extract_fallback(
    name: str,
    arguments: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    if len(arguments) < 6 or arguments[5].kind == "missing":
        return ErrorValue("#N/A", f"{name} delimiter was not found")
    fallback = _eval_value(arguments[5], cells, sheet_name, budget)
    if isinstance(fallback, _Range):
        return ErrorValue("#VALUE!", f"{name} if_not_found must be scalar in this evaluator")
    return fallback


def _text_delimiter_matches(
    text: str, delimiter: str, case_insensitive: bool
) -> list[tuple[int, int]]:
    if not case_insensitive:
        matches: list[tuple[int, int]] = []
        cursor = 0
        while (found := text.find(delimiter, cursor)) >= 0:
            matches.append((found, found + len(delimiter)))
            cursor = found + len(delimiter)
        return matches

    folded_parts: list[str] = []
    source_starts: list[int] = []
    source_ends: list[int] = []
    for source_index, character in enumerate(text):
        folded = character.casefold()
        folded_parts.append(folded)
        source_starts.extend([source_index] * len(folded))
        source_ends.extend([source_index + 1] * len(folded))
    folded_text = "".join(folded_parts)
    folded_delimiter = delimiter.casefold()
    matches = []
    cursor = 0
    while (found := folded_text.find(folded_delimiter, cursor)) >= 0:
        end_offset = found + len(folded_delimiter)
        begins_at_character_boundary = (
            found == 0 or source_starts[found] != source_starts[found - 1]
        )
        ends_at_character_boundary = (
            end_offset == len(source_starts)
            or source_starts[end_offset - 1] != source_starts[end_offset]
        )
        if begins_at_character_boundary and ends_at_character_boundary:
            matches.append((source_starts[found], source_ends[end_offset - 1]))
            cursor = end_offset
        else:
            cursor = found + 1
    return matches
