"""Text, lookup and simple-financial worksheet helpers for the Python evaluator.

Twin of the text / lookup / reference / simple-financial slice in
``rust/src/worksheet_functions.rs``. Scalar math, aggregates and iterative
cash-flow finance stay in ``__init__`` until a later extract. Public evaluate
APIs remain on the package root.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping

from . import (
    ArrayValue,
    ErrorValue,
    FormulaReference,
    MAX_TEXT_LENGTH_UNITS,
    Scalar,
    _CELL_RE,
    _Node,
    _Range,
    _Referenced,
    _WildcardBudget,
    _arity_range,
    _binary64,
    _canonical_function_name,
    _cell_value,
    _column_name,
    _coordinate,
    _date_time_text_call,
    _dereference,
    _eval,
    _eval_value,
    _excel_text_length_units,
    _finite_number,
    _join_text_bounded,
    _number_argument,
    _number_arguments,
    _range_value,
    _returns_reference,
    _scalar_argument,
    _scalar_arguments,
    _text,
    _text_length_error,
    _truth,
    _wildcard_matches,
    _wildcard_pattern,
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
    "UNICHAR": (1, 1),
    "UNICODE": (1, 1),
}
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


def _text_call(
    name: str,
    children: tuple[_Node, ...],
    cells: Mapping[str, Scalar],
    sheet_name: str,
    budget: _WildcardBudget,
) -> object:
    """CONCATENATE, EXACT, PROPER, REPT, REPLACE, VALUE, CHAR, CLEAN, CODE, UNICHAR and UNICODE."""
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
        if rows * columns > 100_000:
            return ErrorValue("#NUM!", "range exceeds the 100000-cell evaluation limit")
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

    A cell or range written in the formula is one area and is not read. Union
    references and space intersection are not parsed, so Microsoft's
    AREAS((B2:D4,E5,F6:I9))=3 example cannot be entered. A successful INDEX or
    OFFSET result counts as one area. A computed error that is not a selected
    cell is returned. A typed value or computed array is #VALUE!.
    """
    arity_error = _arity_range("AREAS", 1, 1, len(children))
    if arity_error is not None:
        return arity_error
    child = children[0]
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
    origin = _offset_origin(children[0])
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

