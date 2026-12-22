---
author: unknown
created: null
agent: codex/Codex
date: 2026-09-28
type: behavior-reference
status: active
summary: Current evaluator and workbook boundaries, distinguishing shared fixtures from independent Excel evidence.
provenance_note: Original creator and creation time were not recorded; these notes were consolidated on 2026-09-25.
---
# Workbook Forge behavior profiles

This page explains the supported evaluator behavior and workbook boundaries.
The [formula catalog](../catalog/formulas.json) (`semantic_specs`) is the maintained
per-function record. A *profile* declares Workbook Forge's rules; it does not by
itself establish Excel compatibility. Each function's `evidence_grade` (`profile`,
`dual_engine`, `expected_value`, `excel_observed`) and `profile_class` (`semantic`,
`cosmetic`, `unclassified`) are recorded in the catalog; see
[evidence grades](evidence-grades.md). The [native primitive guide](primitives.md)
describes the smaller direct-call and named-input interface over these evaluators.

## General

Unsupported syntax returns typed errors instead of approximations. Shared fixtures
verify Python and Rust agreement and their stated expected results. No Excel
receipt for a function family is committed. The catalog grade is `dual_engine`.
Broader function-family checks and the complete workbook round trip remain
outstanding. See [Excel observations](excel-observations.md). The engines are
not full Excel calculation engines.

Both evaluators cap formula length at 8,192 UTF-16 code units and function nesting
at 64 levels. Parenthesis nesting is limited to 96 levels, and wildcard matching
to 5,000,000 matching-state steps per evaluation. The latter two limits are
Workbook Forge safety profiles. Resource limits also apply at the workbook,
agent transport and native composition boundaries; one interface's larger input
budget does not raise the evaluator limit. The toolkit expression tree is capped
at 96 levels counted from the root as level 1 in both engines, so a flat
`1+1+...` chain of 96 terms is accepted and one of 97 terms is refused with
`resource_limit`; the evaluator itself limits parenthesis nesting, not chain length.

Arithmetic (`+`, `-`, `*`, `/`, `^`) returns `#NUM!` whenever its binary64 result
is not finite, so an overflow such as `1E308*10` is an error rather than an
infinite number; no formula value is ever non-finite. Text that a language float
parser would read as infinity or NaN (`"inf"`, `"Infinity"`, `"nan"`) is not
numeric text and coerces to `#VALUE!` like any other non-numeric text. Microsoft
documents 9.99999999999999E+307 as the largest allowed number but not the exact
error for an overflowing operator; the `#NUM!` choice is a Workbook Forge profile.

No result is negative zero. Binary64 has a -0, which `=0*-1`, `=0/-1`, `=-A1`
over a blank cell or an underflow such as `=-1E-300*1E-300` would produce; both
engines, and the generated source runtimes, return 0 instead, in every cell of
an array result as well, because
[Microsoft says](https://learn.microsoft.com/en-us/office/troubleshoot/excel/floating-point-arithmetic-inaccurate-result)
"IEEE has a concept of -0, and Excel doesn't".

Each operator rounds its operands and its result to binary64, the format behind
the 15-digit precision in
[Microsoft's specifications and limits](https://support.microsoft.com/en-us/excel/excel-specifications-and-limits),
so `=2^53+1-2^53` and `=10^20+1-10^20` are 0 and `=2^1024-2^1024` is `#NUM!`:
`2^53+1` and `10^20+1` are not representable
and round back to `2^53` and `10^20`. An integer literal beyond 2^53 is read as
its nearest binary64 value. The only exception is the exact-integer profile for
literal arguments of `GCD`, `LCM`, `FACT`, `FACTDOUBLE`, `COMBIN`, `COMBINA`,
`PERMUT` and `PERMUTATIONA` described in their semantic specs, where
`=COMBIN(2^1024/2^1024,1)` is 1.

A function that reads one value per argument, such as `ABS`, `NOT`, `ROUND`,
`ROUNDUP`, `ROUNDDOWN`, `INT`, `MOD`, `QUOTIENT`, `LEFT`, `RIGHT`, `MID`, `LEN`,
`UPPER`, `LOWER`, `TRIM`, `SUBSTITUTE`, `FIND`, `SEARCH`, `DATE`, `MONTH`, `DAY`,
`YEAR`, `DAYS`, `EDATE` or `EOMONTH`, checks its arguments in a fixed order: a
range or array argument, including a one-cell range such as `B1:B1`, returns
`#VALUE!`; then the first error value in argument order is returned; then the
arguments are converted left to right. So `=EDATE(A1:A2,1)` and
`=ROUND(A1,B1:B1)` are `#VALUE!`, `=MOD(NA(),A1:A2)` is `#VALUE!`,
`=ROUND(NA(),1/0)` is `#N/A` and `=MOD("x",1/0)` is `#DIV/0!`. Excel 365 would
lift such a range into an array result and older Excel would intersect it with
the formula's row or column; this evaluator does neither, and the order is a
Workbook Forge profile that has not been checked in Excel. `COUNTA` counts an
error argument whether it is typed, read from a cell or computed, so
`=COUNTA(1/0,SQRT(-1),1)` is 3.

A character count, position or occurrence argument (`LEFT`, `RIGHT`, `MID`,
`SUBSTITUTE`, `FIND`, `SEARCH`, the column of `VLOOKUP` and the area of
`INDEX`) that holds a whole number is that number however it was produced, so
`=LEFT(A1,8/2)` is `=LEFT(A1,4)` and `=MID(A1,14/2,SUM(10,10))` is
`=MID(A1,7,20)`. A fractional one returns `#VALUE!` in both engines for those
slots: Microsoft documents an integer and does not define a fraction, so the
engines refuse rather than guess (the same profile used for a fractional
`LARGE`/`SMALL` k). `REPT`, `REPLACE` and `INDEX` row/column positions still
truncate where Microsoft or an Excel observation already settles that rule.
Excel has not been checked for the refused slots.

Known OOXML compatibility prefixes are normalized for function dispatch and
support lookup while imported formula text remains intact. A catalog entry or
recognized prefix does not imply that an unsupported function can calculate.

An array constant such as `{1,2,3;4,5,6}` follows the grammar of ECMA-376 Part 1
§18.17.2.1 and Microsoft's
[array constants](https://support.microsoft.com/en-us/excel/use-array-constants-in-array-formulas)
article: commas separate columns, semicolons end rows, every row has the same
length, and each item is one number, text, logical or error value. A number may
carry one `+` or `-`; a reference, formula, percent sign, parenthesis, empty
item or nested array makes the formula a parse error. An item beyond the
binary64 range is `#NUM!` in its cell. The constant is an array value like any
computed array, so each function treats it as it treats a computed array.
`MATCH`, `INDEX`, `VLOOKUP` and the holiday arguments of `WORKDAY`,
`NETWORKDAYS`, `WORKDAY.INTL` and `NETWORKDAYS.INTL` accept that array.
`INDEX` returns the value at the row and column, or the whole row or column
when that number is 0. `MATCH` requires one row or one column, the same rule
it uses for a range. `VLOOKUP` reads the first column and returns the requested
column. A holiday array is a list of values: blank and empty text are skipped,
and other text is not ignored the way text in a holiday cell range is.

## Text limits and number-to-text conversion

Python and Rust cap formula-produced text at 32,767 UTF-16 code units. The canonical hydrator refuses a cell or formula-result string over that limit with `resource_limit` (same count; wire shape unchanged). XLSX intake refuses an oversized shared-string item or `inlineStr` / `str` cell text with the same code before retaining it. Refusal messages use the Spec 03 limit name and observed size (`cell_text_utf16 exceeded: observed N (limit 32767)`), with `sheet!address` when known; Diagnostic wire fields are unchanged. `&`, `CONCAT`, `TEXTJOIN`, and `SUBSTITUTE` preflight result size before building joined or replaced strings; the evaluator boundary also checks literal, case-converted, and array text results. This follows [Excel's documented 32,767-character cell limit](https://support.microsoft.com/en-us/excel/excel-specifications-and-limits) while counting supplementary Unicode characters as two UTF-16 units.

| Limit name | Value | Where enforced | Profile |
| --- | ---: | --- | --- |
| `cell_text_utf16` | 32,767 UTF-16 code units | Intake SST / inlineStr / `str`; canonical hydrate; evaluator / toolkit text results | Excel-documented count; Forge counts UTF-16 units |
| `array_value_elements` | 100,000 (`rows × cols`) | `ArrayValue` construction; SEQUENCE / RANDARRAY / TEXTSPLIT and array-shaping builders before materialising when shape is known; calc diagnostics when cell-tied | Workbook Forge safety (same budget as primitives `max_value_elements` / `MAX_VALUES` / `MAX_ELEMENTS`) |
| `array_value_json_bytes` | 1,048,576 compact UTF-8 JSON | serialize/admit array-shaped results (`{"rows":…}` wire); primitives interchange (`MAX_JSON_BYTES` / `MAX_INTERCHANGE_BYTES`) | Workbook Forge safety |
| `workbook_populated_cells` | 1,000,000 (`MAX_WORKBOOK_CELLS`) | XLSX intake sheetData walk (Python package reader + Rust import); toolkit / Python engine validate | Workbook Forge scale profile ([performance.md](performance.md); Wave 6) |

Oversized array results refuse with `resource_limit` and the pinned message
`array_value_elements exceeded: observed N (limit 100000)`, with `sheet` /
`address` when the failure is tied to a calculated cell. The element cap still
wins on oversize **shape**. The compact JSON byte cap applies when compact
UTF-8 JSON for an **admitted** array-shaped value would exceed 1 MiB
(including under-element-cap cases such as text-heavy arrays). Refusal message:
`array_value_json_bytes exceeded: observed N (limit 1048576)`, with `sheet` /
`address` when cell-tied. Dense numeric arrays under the element cap usually
stay under 1 MiB JSON, so fixtures that only oversize shape never reach the
byte check; that ordering does not skip the check. Package/XML byte caps remain
separate (`package_limit`).

A workbook whose populated cell count exceeds `workbook_populated_cells`
refuses with `resource_limit` and the pinned message
`workbook_populated_cells exceeded: observed N (limit 1000000)`. The failure is
workbook-wide, so intake and validate messages omit `sheet` / `address`.

An error value passed to a text function or to `&` propagates unchanged: `LEN(NA())` is `#N/A`, and `MID(A1,1,2)` on an error cell returns that error, never the first characters of the error's name. This matches Microsoft's general rule that an error in an argument is the result.

`TEXTJOIN` accepts a range or array as its delimiter. The delimiters are read in row-major order and used one per gap between joined items, starting again at the first when they run out, as in [Microsoft's TEXTJOIN example 3](https://support.microsoft.com/en-us/excel/functions/textjoin-function). With `ignore_empty` TRUE, a skipped empty item does not use up a delimiter; Microsoft's examples do not show this either way, so it is a Workbook Forge profile not yet checked in Excel. An error value anywhere in the arguments, including among the delimiters, is returned first. `ignore_empty` must be one value; a range there returns `#VALUE!`.

Numeric-to-text conversion is shared across Python and Rust for `CONCAT`, `TEXTJOIN`, `&`, and text functions: it uses shortest round-tripping decimal text, omits `.0` for integer-valued numbers, renders negative zero as `0`, and uses lowercase scientific notation with at least two exponent digits. Finite numeric values use binary64; integer literals outside its finite range return `#NUM!`. Microsoft says concatenation uses the underlying number value and recommends `TEXT` when explicit display formatting is needed ([combine text and numbers](https://support.microsoft.com/en-us/excel/combine-text-and-numbers)); the exact default spelling is a Workbook Forge profile and has not been checked directly in Excel.

## Functions by family

### Logical selection (IFS, SWITCH)

`IFS` returns the first true condition's value; `SWITCH` returns the result for the first matching value, with optional defaults. Both use a documented short-circuiting profile that still needs an Excel spot-check; their selected branches may return shaped arrays through `evaluate_result`. The SWITCH comparison profile treats ASCII text without case and non-ASCII text exactly; it does not coerce across types or apply locale collation, and it still needs an Excel spot-check.

### Counting (COUNT, COUNTA)

`COUNT` counts numbers and does not count error values or logical values found in a range; `COUNTA` counts every non-empty cell, including error values. Neither returns an error found in its arguments. This follows Microsoft's COUNT and COUNTA examples, in which a range holding a date, two numbers, TRUE and `#DIV/0!` counts as 3 and 5. `SUM`, `AVERAGE`, `MIN` and `MAX` still return the first error in their range.

### Selected references in SUM and AVERAGE

A one-cell reference chosen by `IF`, `IFERROR`, `IFNA`, `IFS`, `SWITCH`, `CHOOSE` or `XLOOKUP`, and the cell `INDEX` returns from a range, is still a reference when `SUM` or `AVERAGE` receives it. `INDEX` counts only when its first argument is a range: `=SUM(INDEX(A1:A2,1),2)` with `A1` holding TRUE is 2. With `A1` holding TRUE, `=SUM(A1)`, `=SUM(IF(TRUE,A1))` and `=SUM(CHOOSE(1,A1))` are all 0, and `=AVERAGE(IF(TRUE,A1),10)` is 10. The same holds when `A1` holds the text `5` or other text. A selected empty cell is also still a reference, so `=AVERAGE(IF(TRUE,A1),10)` with `A1` empty is 10, not 5; a selected cell holding zero is counted, and an error value in the selected cell is returned. A value typed directly and selected the same way stays a typed value: `=SUM(IF(TRUE,TRUE))` is 1, `=SUM(IF(TRUE,"5"))` is 5 and `=AVERAGE(IF(TRUE,TRUE),10)` is 5.5.

Microsoft states the two halves of this rule but not the selected case. Its page [Use the SUM function to sum numbers in a range](https://support.microsoft.com/en-us/excel/use-the-sum-function-to-sum-numbers-in-a-range) gives `=SUM("5", 15, TRUE)` as 21 ("The text value "5" is first translated into a number, and the logical value TRUE is first translated into the number 1.") and `=SUM(A5,A6, 2)` as 2, because "non-numeric values in references are not translated" and "the values in those cells are ignored". The [AVERAGE page](https://support.microsoft.com/en-us/excel/functions/average-function) says "If a range or cell reference argument contains text, logical values, or empty cells, those values are ignored; however, cells with the value zero are included." The [CHOOSE page](https://support.microsoft.com/en-us/excel/functions/choose-function) says of `=SUM(CHOOSE(2,A1:A10,B1:B10,C1:C10))`: "The CHOOSE function is evaluated first, returning the reference B1:B10." No Microsoft sentence says what `SUM` or `AVERAGE` does with a one-cell reference selected by `IF` or the other functions. Treating it as a reference is a Workbook Forge profile. It is the rule this evaluator already applied to `COUNT`, `AND`, `OR`, `XOR` and the range statistics, and it has not been checked in Excel.

The marker that carries "this value came from a cell" now also travels with a selected empty cell. That moves more than `AVERAGE`. Every result below was run on `main` and on this change, with `A1` empty, and each now equals what the same cell named directly gives. The list holds the cases that were found, and it is not claimed to be complete.

- Both engines: `=XOR(IF(TRUE,A1))` is `#VALUE!` instead of FALSE; `=RANK(1,IF(TRUE,A1))` and `=RANK.EQ(1,IF(TRUE,A1))` are `#N/A` instead of `#VALUE!`; `=HLOOKUP(1,IF(TRUE,A1),1)` is `#N/A` and `=HLOOKUP(1,IF(TRUE,A1),2)` is `#REF!`, both instead of `#VALUE!`.
- Rust only, where Python already gave the new result: `=AND(IF(TRUE,A1),TRUE)` is TRUE instead of FALSE; `=AND(IF(TRUE,A1))` and `=OR(IF(TRUE,A1))` are `#VALUE!` instead of FALSE; `=COUNTIF(IF(TRUE,A1),1)` and `=COUNTIFS(IF(TRUE,A1),1)` are 0 and `=COUNTIF(IF(TRUE,A1),"")` is 1; `=SUMIF(IF(TRUE,A1),1)` is 0, and so is `=SUMIF(B1:B1,1,IF(TRUE,A1))` with `B1` holding 1, where the selected cell is the sum range; `=AVERAGEIF(IF(TRUE,A1),1)` is `#DIV/0!`; `=SUMIFS(IF(TRUE,A1),IF(TRUE,A1),"")`, `=MAXIFS(IF(TRUE,A1),IF(TRUE,A1),"")` and `=MINIFS(IF(TRUE,A1),IF(TRUE,A1),"")` are 0 and `=AVERAGEIFS(IF(TRUE,A1),IF(TRUE,A1),"")` is `#DIV/0!`. Each of these was `#VALUE!` in Rust before, so an older difference between the engines is gone.

Boundaries that this rule does not change, and limits of the rule itself:

- `IFERROR` returns empty text, a typed value, when the cell it selects is empty. `=AVERAGE(IFERROR(A1,0),10)` with `A1` empty is therefore `#VALUE!`, and `=SUM(IFERROR(A1,0),10)` is 10.
- `IFNA` does not do the same in either engine. Microsoft's [IFNA page](https://support.microsoft.com/en-us/excel/functions/ifna-function) says "If value or value_if_na is an empty cell, IFNA treats it as an empty string value ("")." Both engines instead keep the empty cell as an empty reference: `=ISBLANK(IFNA(A1,1))` is TRUE while `=ISBLANK(IFERROR(A1,1))` is FALSE. That is older than this rule and was not changed. One result that depends on it did move: `=AVERAGE(IFNA(A1,0),10)` with `A1` empty was 5 and is now 10 in both engines. Neither value follows from Microsoft's sentence, under which the result would be `#VALUE!` as for `IFERROR`, so no fixture pins it.
- Nothing here was observed in Excel. The `IFERROR` and `IFNA` cases are the first to check there: it is a judgement that has not been verified, not a fact, that these two functions may hand back a value and not a reference in Excel, in which case `=SUM(IFERROR(A1,0))` with `A1` holding TRUE would be 1 there and not 0.
- `INDEX` accepts one cell or a typed value as its first argument in both engines. One cell is a reference of one row and one column, as on Microsoft's INDEX page, so `=INDEX(A1,1)` is the value of `A1`, `=INDEX(A1,2)` is `#REF!`, and directly inside `SUM` or `AVERAGE` the result is a reference: `=SUM(INDEX(A1,1),2)` with `A1` holding TRUE is 2. A typed value is an array of one element and stays typed: `=SUM(INDEX(TRUE,1))` is 1, `=SUM(INDEX("5",1))` is 5 and `=AVERAGE(INDEX(TRUE,1),10)` is 5.5, the same as the typed values without `INDEX`. The typed-value half was not observed in Excel. Until 2026-12-08 the Python engine returned `#VALUE!` for both forms, and Rust read `INDEX` over one cell inside `SUM` and `AVERAGE` as a typed value.
- `INDEX` carries a second mark so typed and reference results stay distinct behind selecting functions and for `COUNT`/`AND`/`OR`. Over a range, cell, or always-reference expression such as one-cell `OFFSET` (which returns a bare scalar and relies on AST `returns_reference`), `INDEX` returns reference provenance (`_Referenced` / `CalcValue::Referenced`); over a typed value or computed array it stays typed. Selecting functions (`IF`, `IFERROR`, `IFNA`, `IFS`, `SWITCH`, `CHOOSE`, `XLOOKUP`) pass that mark through instead of treating every `INDEX` as a reference. So `=SUM(IF(TRUE,INDEX(TRUE,1)))` is 1, `=COUNT(INDEX(OFFSET(A1,0,0),1))` with `A1` holding TRUE is 0 like `=COUNT(OFFSET(A1,0,0))`, and `=SUM(IF(TRUE,INDEX(A1,1)),2)` with `A1` holding the text `bad` is 2. With `A1` empty, `INDEX(A1,1)` behind a selecting function is still an empty reference: `=COUNTIF(IF(TRUE,INDEX(A1,1)),"")` is 1, and the `SUMIF`/`SUMIFS`/`AVERAGEIF`/`RANK`/`RANK.EQ`/`HLOOKUP` empty-reference cases stay as listed for selected empty cells. Until the second mark, selecting functions marked every `INDEX` result as a reference, so `=SUM(IF(TRUE,INDEX(TRUE,1)))` was 0. The typed half was not observed in Excel.
- `XLOOKUP` accepts one cell or a typed value as `lookup_array` and `return_array` in both engines: Microsoft's XLOOKUP page calls each "the array or range", and one cell is a range of one cell. `=XLOOKUP(1,A1,B1)` is the value of `B1` when `A1` holds 1 and `#N/A` otherwise. A cell found in a one-cell return range is a reference, so with `C1` holding 1 and `A1` holding the text `bad`, `=SUM(XLOOKUP(1,C1,A1))` is 0 and `=AVERAGE(XLOOKUP(1,C1,A1),10)` is 10. A typed value as `return_array` stays typed: `=SUM(XLOOKUP(1,1,TRUE))` is 1. The typed-value half was not observed in Excel. Until 2026-12-09 the Python engine returned `#VALUE!` for all of these. A one-dimensional computed array is the same array: `=XLOOKUP(2,{1,2,3},{10,20,30})` is 20, a miss is `#N/A` unless `if_not_found` is supplied, and `search_mode` -1 starts at the last item. `XMATCH` uses that lookup array too, so `=XMATCH(2,{1,2,3})` is 2. The found array item is a value, not a cell, so `=SUM(XLOOKUP(1,{1},{TRUE}))` is 1. A two-dimensional lookup array stays `#VALUE!`. A multi-column (or multi-row) return aligned on a one-dimensional lookup returns a bounded `ArrayValue` row or column without worksheet spill: `=XLOOKUP(2,{1;2;3},{10,100;20,200;30,300})` is the 1×2 array `{20,200}`.
- `XLOOKUP`/`XMATCH` match modes: exact (`0`, default), approximate next-smaller (`-1`) and next-larger (`1`), and wildcard (`2`) with linear `search_mode` `1`/`-1`. Approximate picks the extreme qualifying same-type value (Microsoft's `XMATCH(4.5,{5,4,3,2,1},1)` → 1); ties follow search direction; error cells and mixed types are skipped; text order is case-insensitive. This is not MATCH's ordered-scan approximate profile. Exact match also accepts binary `search_mode` `2` (ascending) and `-2` (descending): Microsoft's [XLOOKUP](https://support.microsoft.com/en-us/office/xlookup-function-b7fd680e-6d10-43e6-84f9-88eae8bf5929) page requires a sorted `lookup_array` for those modes and warns that unsorted inputs yield invalid results — Workbook Forge fixtures claim only authored same-type sorted vectors with independent hit positions; unsorted behavior is undefined and unclaimed. An incomparable (mixed-type) midpoint during binary search is a typed `unsupported_formula` refusal rather than `#N/A`, because this profile defines no cross-type binary order. Approximate or wildcard combined with binary `search_mode` remains a typed `unsupported_formula` refusal. None of these modes was observed in Excel.
- `MATCH`, `XMATCH` and `VLOOKUP` accept the same typed-scalar one-element array profile in both engines: `=MATCH(1,1,0)` and `=XMATCH(1,1)` are 1, and `=VLOOKUP(1,1,1,FALSE)` is 1. Rust already flattened scalars; Python previously returned `#VALUE!` for those forms while XLOOKUP already wrapped them. A miss stays `#N/A` (`=MATCH(1,TRUE,0)`), and a column past a one-cell VLOOKUP table stays `#REF!`. `HLOOKUP` still refuses a typed scalar table (`=HLOOKUP(1,1,1)` is `#VALUE!` in both). The typed-scalar half was not observed in Excel.
- Approximate `MATCH` type 1 and `VLOOKUP` TRUE scan left to right for the last value ≤ the lookup among same-type cells, and stop at the first same-type value that is greater (Microsoft requires an ascending array/column). Exact hits do not end the scan early, so duplicate keys and unsorted tails that stay ≤ the lookup keep the last qualifying row (same rule in both engines). Type -1 scans for the last value ≥ the lookup and stops at the first smaller value (descending required). Microsoft's MATCH example `=MATCH(40,B2:B5,-1)` on ascending 25/38/40/41 is `#N/A` in both engines. Rust previously took the last qualifying value without that stop (wrong-order ranges could disagree with Python); Python VLOOKUP previously broke on the first exact hit. Logical values among numbers are skipped (same-type profile; Python must not treat `TRUE` as `1`). `HLOOKUP` approximate still takes the rightmost qualifying value regardless of row order; Microsoft warns unsorted rows may be wrong, so those results stay unasserted as Excel fact.
- `INDEX` over an array constant selects from it in both engines. Microsoft's array form says the array is a range of cells or an array constant, and the example `=INDEX({1,2;3,4},0,2)` returns 2 and 4. `=INDEX({1,2},1,2)` is 2, the value in row 1 and column 2. The result is a value, not a reference, so `=SUM(INDEX({TRUE},1,1))` is 1. An error in `row_num`, `column_num` or `area_num` is still returned first: `=INDEX({1,2},1/0)` is `#DIV/0!`. A position outside the array is `#REF!`. With one row and no `column_num`, the single position is the column, as in Excel: `=INDEX({1,2},2)` is 2 and `=INDEX(A1:C1,2)` is `B1`. Microsoft's `WorksheetFunction.Index` page gives `INDEX(reference,column_num)` for a single row reference; the array-constant case was reported from Excel and has no committed receipt. A position past the last column is `#REF!`, so `=INDEX({1,2},3)` is `#REF!`. Leaving the row blank selects the same column: `=INDEX(A1:C1,,2)` and `=INDEX({1,2},,2)` are column 2. The same page makes `column_num` optional for a one-column reference, and returns the whole area when both positions are omitted. With more than one row and more than one column and only `row_num`, the single position is the row and `INDEX` returns that whole row, as Microsoft's INDEX page says: `=INDEX({1,2;3,4},2)` is `{3,4}` and `=INDEX(A1:B2,2)` is `A2:B2`. Excel for Mac 16.118 spilled `{3,4}` for the array constant when it was entered as a dynamic-array formula and showed 3 when it was entered as a legacy formula (receipts/excel-desktop-vs-forge-2026-12-20); Workbook Forge returns the row, and a legacy single-cell entry reads its first value.
- `COUNT`, `AND`, `OR`, `XOR` and the range statistics honor the INDEX second mark: `=COUNT(INDEX(TRUE,1))` is 1 like `=COUNT(TRUE)`, and `=AND(INDEX("x",1),TRUE)` is `#VALUE!` like `=AND("x",TRUE)`, while `=COUNT(INDEX(A1,1))` with `A1` holding TRUE is 0 and `=AND(INDEX(A1,1),TRUE)` with `A1` holding `x` is TRUE. Before the second mark every `INDEX` was read as a reference, so typed forms disagreed with the bare typed values.
- `MIN` and `MAX` ignore every value that is not a number, typed or referenced, so `=MIN(TRUE,5)` and `=MAX("7",5)` are 5. Microsoft's [MIN page](https://support.microsoft.com/en-us/office/min-function-61635d12-920f-4ce2-a70f-96f202dcc152) says "Logical values and text representations of numbers that you type directly into the list of arguments are counted." That older gap is not a selected-reference question and is left as it was.
- A one-cell `INDEX` keeps reference provenance, so `HLOOKUP` accepts it as a one-by-one table the same way as a direct cell: with `A1` holding 1, `=HLOOKUP(1,INDEX(A1:A2,1),1)` is 1 like `=HLOOKUP(1,A1,1)`. Typed `INDEX` is not a table (`=HLOOKUP(1,INDEX(TRUE,1),1)` is `#VALUE!`). Criteria ranges accept that same one-cell `INDEX` (and `OFFSET`): `=COUNTIF(INDEX(A1:A2,1),1)` is 1. A typed literal or typed `INDEX` where a criteria or sum range belongs is `#VALUE!` (`=COUNTIF(1,1)`, `=COUNTIF(INDEX(TRUE,1),1)`, `=SUMIF(A1,1,2)`): Microsoft's COUNTIF/SUMIF pages ask for a range of cells. Python wraps worksheet cells, reference-marked INDEX/OFFSET, and IF-family selected references into a one-cell range before `_function` strips `_Referenced`; bare typed scalars stay refused. `=COUNTIF(IF(TRUE,A1),1)` stays 1; `=COUNTIF(IF(TRUE,1),1)` is `#VALUE!`.
- The source compiler runtimes (profiles 3 to 6) read a selected cell as a value, so compiled `SUM(IF(TRUE,A1))` still counts a logical value in `A1`. Those runtimes are versioned and were not changed.

### Criteria and conditional aggregation

Criteria support comparison operators, case-insensitive text, `*` and `?` wildcards, and `~` escapes. `COUNTBLANK` counts empty cells and empty text but excludes zero. `MINIFS` and `MAXIFS` require equal-shaped ranges and return zero when no numeric result matches.

A criterion operand takes the type its text spells: `TRUE` and `FALSE` are logical, numeric text such as `">1"` is a number, and anything else is text. A cell is compared only against an operand of its own type; a cell of another type is unequal, so `<>` selects it and every other operator skips it. `COUNTIF(A1:A7,">1")` over 5, 7, `fig`, `kiwi`, TRUE, the text `TRUE` and the text `2` is therefore 2, and `COUNTIF(A7,2)` over the text `2` is 0. This is a Workbook Forge profile shared by both engines; it has not been checked in Excel, which is reported to count numbers stored as text against a numeric criterion.

An error cell in a criteria range never propagates: it is skipped by every criterion except `<>`, which counts it as unequal, and an error criterion. Criterion text spelling an Excel error code (`"#N/A"`, `"<>#N/A"`) or an error value (`NA()`) selects cells holding that error; errors have no order, so a relational operator with an error operand selects nothing. An error in the summed, averaged, or min/max range is read only for matched cells, and then propagates. The error rules are a Workbook Forge profile that has not been checked in Excel. A cell named where a range belongs is a range of one cell, so the same holds for `COUNTIF(A1,1)` when A1 holds an error. A computed error is treated by position: as a criterion it selects cells holding that error, as the same error read from a cell does, and where a range belongs it is the call's result. Each range and its criterion are read in argument order. In every other function, an error given as one argument value is returned in argument order whether it was read from a cell or computed. None of this was observed in Excel.

`SUMIF` and `AVERAGEIF` currently require matching criteria and value-range shapes even though Excel aligns differently sized value ranges from their top-left cell; that gap is explicit in the semantic catalog.

### Text (TEXTBEFORE, TEXTAFTER)

`TEXTBEFORE` and `TEXTAFTER` support omitted optional arguments, negative occurrence numbers, end-of-text matching, and lazy fallback evaluation; locale-specific collation is not modeled.

### Rounding and remainders

`INT` floors toward negative infinity; `TRUNC` and `ROUNDDOWN` move toward zero; `ROUNDUP` moves away from zero; `MOD` follows the divisor's sign; and `QUOTIENT` truncates its quotient toward zero. Decimal precision is bounded to -308 through 308, and fractional `num_digits` values are truncated toward zero by this implementation; Microsoft does not specify that fractional case, and it has not been checked in Excel.

`ROUND`, `ROUNDUP`, `ROUNDDOWN`, `TRUNC`, `INT`, `EVEN`, `ODD` and `QUOTIENT` share one rounding rule. The stored binary value is rounded exactly, with one exception: a number within two binary64 values of a boundary is taken as lying on that boundary. The boundaries are the multiples of the requested place and, for `ROUND`, the halves between them. When more than one boundary is that close, the one fewest values away is taken, and a multiple before a half. A whole number below 2^53 is stored exactly and is always rounded exactly. Nothing but zero is taken as zero, and a result of zero carries no sign.

The exception exists because a decimal number is rarely stored exactly. 19.99 is stored as 19.989999999999998, which is the binary64 value nearest to it, so `TRUNC(19.99,2)` is 19.99 and not 19.98. In the same way `ROUNDUP(0.07,2)` is 0.07 and `ROUND(1.005,2)` is 1.01. Two values of allowance also cover one operation on written numbers: `ROUNDUP(0.1+0.2,1)` is 0.3 and `INT(4.35*100)` is 435.

What follows from the rule:

- A number written with up to 15 significant digits is always rounded as decimal arithmetic on the written number would round it, at any magnitude and any number of places.
- A number that differs from a boundary by more than two binary64 values is rounded exactly. `ROUND(123456789012.3449,2)` is 123456789012.34, and `ROUNDUP(1000000000000004,-2)` is 1000000000000100.
- A number with 16 or 17 significant digits that sits within two values of a boundary is taken as lying on it. `TRUNC(0.9999999999999999)` and `INT(0.9999999999999999)` are 1.
- Noise from a longer chain of operations can exceed two values. `ROUNDDOWN` of a long sum can then land a cent low. Use `ROUND` on the sum first.

This is a Workbook Forge rule. Microsoft states that Excel keeps 15 significant digits ([specifications and limits](https://support.microsoft.com/en-us/excel/excel-specifications-and-limits)) and does not state how the rounding functions treat the digits past them, and the rule has not been checked in Excel. Observations that would settle it: `ROUNDUP(0.1+0.2,1)`, `TRUNC(4.35*100)`, `INT(4.35*100)`, `ROUND(123456789012+0.3449,2)`, `ROUNDUP(1E15+4,-2)` and `TRUNC(1-2^-53)`.

Python and Rust implement the rule separately, Python with decimal arithmetic and Rust on decimal digits, and agree bit for bit. Expected values in the fixtures and tests come from Microsoft's published examples and from decimal or integer arithmetic on the written number, never from either engine.

`MOD` still works on the stored value: `MOD(19.99*100,1)` is 0.9999999999997726 while `INT(19.99*100)` is 1999. `DB` rounds its rate to three places by the same rule, but it computes the rate with logarithms, and that noise can exceed two values when the rate falls on a half.

### Dates and times

`DATE` truncates a fractional year, month or day toward zero before it
normalizes them, so `DATE(2008,1.9,2.7)` is `DATE(2008,1,2)` and
`DATE(2008,14,-0.5)` is `DATE(2008,14,0)`, January 31, 2009. ECMA-376 Part 1
section 18.17.7.74 says each argument is "truncated to integer", and
Microsoft's implementer notes for that section ([MS-OI29500](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oi29500/4bbbb410-cf9c-45ec-b96d-8aa62d0d8cfa))
list no Office exception to it. Excel has not been checked directly.

`MONTH`, `DAY`, and `YEAR` read the integer date portion of numeric serials; `DAYS` subtracts numeric serials, preserving time fractions; `EDATE` clamps to the target month; and `EOMONTH` returns the target month's last day. Serial 0 is an engine profile, not an Excel observation. Both engines return `MONTH(0)` as 1, `DAY(0)` as 0, and `YEAR(0)` as 1900 before the EDATE and EOMONTH conversion. `HOUR`, `MINUTE`, and `SECOND` extract whole-second components from date/time serials; the 1900 serial ceiling and negative/non-finite error behavior are unverified evaluator boundaries. `TIME` normalizes components and returns a fraction of a day. The extractor's half-ULP precision correction and `TIME` fractional-component truncation are evaluator profile rules that need Excel spot-checks. `WEEKDAY` supports return types 1, 2, 3, and 11–17; `WEEKNUM` supports System 1 selectors 1, 2, and 11–17 plus ISO selector 21; and `ISOWEEKNUM` uses ISO week-year rules. These functions floor time fractions. Fractional selector truncation and exact results around the fictional serial 60 remain unverified evaluator-profile choices. Human-readable time strings such as `6:45 PM` are documented by Microsoft for the extractors but are not parsed here; numeric text follows the shared number coercion. `EDATE` and `EOMONTH` truncate fractional month offsets toward zero. Their date semantics use the 1900 system, preserve serial 60, and do not model workbook-specific 1904 settings or locale-sensitive text dates. `EDATE` and `EOMONTH` return whole-day serials and discard start-date time fractions as profile behavior that still needs an Excel spot-check. Both refuse a result before 1899-12-31 (serial 0) with `#NUM!`, which Microsoft documents for a result outside the supported range; `EOMONTH(1,-1)` is the lowest result, 0, and `EDATE(1,-1)` is `#NUM!` in both engines. DATEDIF, DATEVALUE and TIMEVALUE are specified in [date and text functions](date-text-functions.md), and NOW, TODAY, RAND, RANDBETWEEN and RANDARRAY in [volatile functions](volatile-functions.md).

### Error predicates

`ISNA`, `ISERR`, and `ISERROR` distinguish the `#N/A` error from other supported Excel error values.

### Business calendars (WORKDAY, NETWORKDAYS, and the .INTL variants)

`WORKDAY` uses Saturday/Sunday weekends, truncates fractional `days` as Microsoft documents, and excludes holiday dates; its zero-offset weekend result, fractional date handling, and holiday-cell coercion still need Excel spot-checks. `NETWORKDAYS` counts weekday endpoints inclusively; reversed-range sign and fractional holiday handling are evaluator profiles. Non-finite numeric date expressions return `#NUM!` as an evaluator profile that Microsoft does not specify and that has not been checked in Excel. Scalar start/days/end/weekend arguments (and a scalar holiday) follow the shared left-to-right error-precedence helper before domain checks; error cells inside a holiday *range* are still read while building the holiday set and remain an Excel-unchecked detail. `WORKDAY.INTL` and `NETWORKDAYS.INTL` support numeric weekend selectors 1-7 and 11-17 or Monday-first seven-character masks. The all-one mask returns zero in `NETWORKDAYS.INTL`; `WORKDAY.INTL` rejects it, though Microsoft does not specify the exact error code. Both accept a scalar, a cell range, or a computed array of holidays. Microsoft documents an array constant of holiday serials; the shared cases use the serials from the published range examples, written as that array, and the published results. Text in an array is not ignored the way text in a holiday cell range is. Weekend coercion, fractional date handling, holiday-cell details, and serial boundaries are marked as profiles pending Excel spot-checks. Microsoft’s last NETWORKDAYS.INTL example says 22 in the prose but 20 in the result column; the shared case follows the result column. Both use the 1900 date system, reject locale date text, and have unverified boundaries at serials 0 and 60.

### Day count (DAYS360, YEARFRAC)

`DAYS360` implements the default US NASD and European methods, and `YEARFRAC` implements bases 0–4 with Microsoft’s documented argument truncation and error codes. The fixture corpus includes Microsoft’s published examples. DAYS360 accepts omitted, blank-cell, FALSE, or numeric 0 method values for US NASD and TRUE or numeric 1 for European; text selectors, including numeric text, return #VALUE! as an evaluator profile. The year-segmented basis-1 calculation, negative YEARFRAC direction, fractional DAYS360 date handling, and serial-60 behavior are explicit evaluator profiles; direct Excel spot-checks have not been run.

### Coupon schedules

`COUPDAYBS`, `COUPDAYS`, `COUPDAYSNC`, `COUPNCD`, `COUPNUM`, and `COUPPCD` share a maturity-anchored schedule in this evaluator and calculate their outputs separately. Microsoft documents the argument truncation, frequency and basis ranges, output meanings, and principal errors; exact coupon-date generation, equality behavior, basis details, serial 60, and leap-year COUPDAYS behavior remain evaluator profiles until checked against Excel. Mixed formula-error vs domain-error order follows the shared left-to-right precedence helper (formula errors before domain), matching the DB `error-precedes-domain` profile.

### Time value of money and payment components

FV, PV, and PMT use per-period rates and payment counts, documented cash-flow signs, and beginning/end payment timing. Their shared factors use an exact zero-rate branch and stable logarithmic/exponential calculations. NPER solves the inverse equation and preserves negative and fractional period counts; zero-rate limits, logarithm-domain errors, non-unique cases, coercion, and finite-range boundaries are explicitly marked evaluator profiles. Its normalized operands and log1p/log-difference strategy are independently implemented in Python and Rust. These numerical choices and exact internal precision still need direct Excel checks. IPMT and PPMT divide each payment into interest and principal, with `PPMT = PMT - IPMT`; timing, period bounds, coercion, and numerical edge cases are recorded as evaluator profiles where Microsoft leaves behavior unspecified. `CUMIPMT` and `CUMPRINC` aggregate payment components over inclusive intervals with stable O(1) geometric sums. Their exact identity is `CUMPRINC = period_count × PMT - CUMIPMT`, while the evaluator computes principal directly to avoid cancellation. Beginning-of-period interest skips period 1. Fractional endpoints select enclosed whole periods, empty fractional ranges return zero, and `end_period > nper` is rejected as an evaluator profile. Numeric coercion and exact binary64 period limits remain profiles. Argument error precedence for TVM, payment components, coupon schedules, and WORKDAY/NETWORKDAYS now uses the shared left-to-right helper also used by scalar math: hold Excel errors as values, refuse ranges/arrays first, then the first error in argument order, then coercion, then domain checks (so a later `#N/A` wins over an earlier domain `#VALUE!`/`#NUM!`, and an earlier `#N/A` wins over a later `1/0`). Microsoft does not specify mixed-error order; Excel has not been spot-checked. Apache ExcelFinancialFunctions informed the component-sum pattern; no source code was copied.

`EFFECT` and `NOMINAL` convert between nominal and effective annual rates with truncated `npery`; `RRI` and `PDURATION` are closed-form growth inverses; `FVSCHEDULE` compounds a principal over a rate schedule (blanks as zero); `DOLLARDE`/`DOLLARFR` convert fractional dollar prices with denominator digit scaling; `ISPMT` is even-principal period interest via `pv*rate*(per/nper-1)`. Expected values are Microsoft's printed examples and independent arithmetic. Profiles include binary64 rounding of DOLLARDE's scaled numerator, accepting a scalar FVSCHEDULE schedule, `ISPMT` without an extra 1..nper gate (Microsoft conflicts zero-based counting with a 1..nper table), and `#DIV/0!` when `ISPMT`'s `nper` is 0. None of these financial functions has been spot-checked in Excel.

`TBILLPRICE`, `TBILLYIELD` and `TBILLEQ` price and yield Treasury bills with actual DSM days and a 360-day year; maturity must fall within one calendar year of settlement. `DISC`, `INTRATE`, `RECEIVED`, `PRICEDISC` and `YIELDDISC` use basis-specific day counts (DAYS360 for 0/4, actual/360, actual/365, and Actual/Actual DaysInYear). `PRICEMAT`/`YIELDMAT` use issue/settlement/maturity day counts with `B = DaysInYear(issue, settlement)`. Expected values are Microsoft's printed examples and independent arithmetic (the DISC page's printed 0.001038 matches maturity 1/1/2038 under that arithmetic; the table currently lists 2048). Profiles include refusing settlement >= maturity for T-bills, the DSM>182 TBILLEQ bond-equivalent branch, and refusing RECEIVED when `discount*DIM/B >= 1`. None has been spot-checked in Excel.

`PRICE`, `YIELD`, `DURATION` and `MDURATION` reuse the maturity-anchored coupon schedule already used by `COUP*`, with `DSC = E - A` for the PRICE equation. `YIELD` uses the N=1 closed form or a Newton search on `PRICE` (Workbook Forge search profile). `ACCRINTM` is `par * rate * A/D` via the shared security day-count helper. `ACCRINT` covers settlement on or before `first_interest` (Microsoft's printed examples); settlement after `first_interest` is refused with `#NUM!`. Basis 2 uses `NL = 360/frequency` with actual accrued days; multi-period walks keep the `first_interest` day-of-month / EOM anchor (not each cursor's own month-end). `SUBTOTAL` maps function_num 1-11 and 101-111 onto AVERAGE…VARP; because the model has no row-hidden flag, 101-111 match 1-11. COUNT/COUNTA modes skip or count error cells like Excel COUNT/COUNTA. `AGGREGATE` implements function_num 1-15 with error-ignoring options; 16-19 are refused and hidden-row option bits are no-ops. Nested SUBTOTAL/AGGREGATE ignore is not applied on the value-only evaluate path.

### Depreciation

`SLN` spreads depreciable cost evenly across life periods; `SYD` applies decreasing sum-of-years-digits weights; `DB` uses Microsoft’s three-decimal declining rate with partial first/final periods; and `DDB` applies a factor-based declining rate capped at the salvage basis. DB/DDB input bounds, truncation, coercion, and errors remain evaluator profiles where Microsoft is silent or contradictory. VDB adds fractional-interval depreciation and optional switching to straight-line depreciation when its amount exceeds declining-balance depreciation; its default factor is 2. The evaluator uses a bounded geometric kernel and a logarithmic-time switch search. Fractional interval allocation and undocumented limits remain evaluator profiles; shared logical coercion makes `no_switch` true for any nonzero number and rejects nonempty text. An Apache-2.0 compatibility reference reports an Excel discrepancy for split intervals. Apache-2.0 ExcelFinancialFunctions and dual MIT/Apache Formualizer inform kernel organization and compatibility probes only; no source code is copied. AMORLINC and deprecated AMORDEGRC add date-prorated French depreciation: AMORLINC retains fractional currency values, while AMORDEGRC selects a life coefficient and rounds each step half up to whole units. Basis 1 uses a 366-day denominator only when the inclusive interval contains February 29, otherwise 365; serial 60 remains an explicit 1900-system evaluator profile. The Apache reference profile uses a full-rate first amount when the raw stub is exactly zero, extends AMORDEGRC schedule life only for a positive raw stub, and stops later amounts after book value falls below salvage. These detailed profiles have not been checked in Excel. Microsoft marks AMORDEGRC deprecated and retained for compatibility with old workbooks.

### Scalar math and logical constants

`SQRT`, `POWER`, `EXP`, `LN`, `LOG`, `LOG10`, `PI`, `SIGN`, `CEILING`, `FLOOR`, `CEILING.MATH`, `FLOOR.MATH`, `MROUND`, `TRUE`, `FALSE` and `XOR` follow Microsoft's pages for their definitions, defaults and documented errors ([SQRT](https://support.microsoft.com/en-us/excel/functions/sqrt-function), [POWER](https://support.microsoft.com/en-us/excel/functions/power-function), [EXP](https://support.microsoft.com/en-us/excel/functions/exp-function), [LN](https://support.microsoft.com/en-us/excel/functions/ln-function), [LOG](https://support.microsoft.com/en-us/excel/functions/log-function), [LOG10](https://support.microsoft.com/en-us/excel/functions/log10-function), [PI](https://support.microsoft.com/en-us/excel/functions/pi-function), [SIGN](https://support.microsoft.com/en-us/excel/functions/sign-function), [CEILING](https://support.microsoft.com/en-us/excel/functions/ceiling-function), [FLOOR](https://support.microsoft.com/en-us/excel/functions/floor-function), [CEILING.MATH](https://support.microsoft.com/en-us/excel/functions/ceiling-math-function), [FLOOR.MATH](https://support.microsoft.com/en-us/excel/functions/floor-math-function), [MROUND](https://support.microsoft.com/en-us/excel/functions/mround-function), [TRUE](https://support.microsoft.com/en-us/excel/functions/true-function), [FALSE](https://support.microsoft.com/en-us/excel/functions/false-function), [XOR](https://support.microsoft.com/en-us/excel/functions/xor-function)). The rest is a Workbook Forge profile that has not been checked in Excel.

Each scalar argument is one value. The checks run in a fixed order: a wrong argument count returns `#VALUE!`; then a range or array argument returns `#VALUE!`; then the first error value in argument order is returned; then the arguments are converted left to right with the shared numeric conversion (blank is 0, logical values are 1 and 0, ASCII numeric text is its number, other text is `#VALUE!`); then the function's own domain is checked. An explicitly empty argument returns `#VALUE!`. A zero result carries no sign. A result that is not a finite binary64 number returns `#NUM!`.

- `SQRT` of a negative number, `LN` and `LOG10` of a number at or below zero, and `LOG` with a number or base at or below zero return `#NUM!`. `LOG` with base 1 returns `#DIV/0!`. `EXP` and `POWER` return `#NUM!` when the result overflows or is not real. Excel for Mac 16.118 returned `#NUM!` for `POWER(0,0)` and -1.9999999999999998 for `POWER(-8,1/3)`, in dynamic and legacy entry, on 2026-12-20 ([receipt](https://github.com/Jimthetaxguy/workbook-forge/blob/dd9b849/receipts/excel-desktop-vs-forge-2026-12-20/summary.md)); third-party reports had said the same of `POWER(0,0)` ([a question in Microsoft's community forum](https://learn.microsoft.com/en-us/answers/questions/4850441/excel-formula-bug-00-gives-num), [Trump Excel](https://trumpexcel.com/excel-functions/power/), [Better Solutions](https://bettersolutions.com/excel/functions/power-function.htm)). So `POWER(0,0)` is `#NUM!`, and a negative base gives its real odd root when the exponent is the reciprocal of an odd integer (1/exponent is an odd whole number in binary64). That root is formed as `-exp(exponent*ln|base|)`, which reproduces Excel's last digit where the platform power would give exactly -2. Any other fractional exponent of a negative base, such as `POWER(-8,2/3)`, stays `#NUM!`; that and a negative reciprocal such as `POWER(-8,-1/3)` (-0.5000000000000001) are Workbook Forge profiles, not observed. `POWER(0,-1)` is `#NUM!`, a Workbook Forge profile; third-party reports say Excel returns `#DIV/0!`. `POWER` is kept equal to `^`: the `^` operator was not itself observed, and it follows `POWER`'s observed results, so `=0^0` is `#NUM!` and `=(-8)^(1/3)` is -1.9999999999999998, also inside the integer functions' literal arguments. `PERMUTATIONA(0,0)` keeps its own 1, which does not go through `^`.
- `PI()`, `TRUE()` and `FALSE()` take no arguments; any argument returns `#VALUE!`.
- `XOR` takes 1 to 254 arguments. Inside a reference, text and empty cells are ignored, and a range with no logical values returns `#VALUE!`, as documented. Numbers are read as logical values, nonzero as TRUE. Text typed directly returns `#VALUE!`, except empty text, which is FALSE.
- `FLOOR` returns `#NUM!` for a positive number with a negative significance, as Microsoft documents; `CEILING` applies the same rule, which its page does not state. A significance of 0 returns 0 in `CEILING` and `#DIV/0!` in `FLOOR`; Microsoft documents neither. `CEILING.MATH` and `FLOOR.MATH` use the absolute value of significance, return 0 for significance 0, and reverse the direction for negative numbers when mode is not zero; a mode of 0 is the same as no mode. `CEILING.PRECISE`, `FLOOR.PRECISE` and `ISO.CEILING` also use absolute significance with no mode argument; Microsoft's printed examples match mathematical ceiling/floor (so `CEILING.PRECISE(-4.3)=-4` and `FLOOR.PRECISE(-3.2)=-4`).
- Microsoft's `FLOOR.MATH` page contradicts itself about mode. Its remark says "By using 0 or a negative number as the Mode argument, you can change the direction of the rounding for negative numbers." Its example describes `FLOOR.MATH(-5.5,2,-1)` as "using a non-zero Mode, which reverses rounding direction". The evaluator follows the example, so `FLOOR.MATH(-5.5,2,0)` is -6 and `FLOOR.MATH(-5.5,2,1)` is -4. Neither reading has been checked in Excel.
- Microsoft's `CEILING.MATH` page says number "must be between -2.229E-308.and 9.99E+307." That range excludes the page's own examples -8.1 and -5.5 and is not applied; any finite number is rounded.
- The multiple functions divide and multiply in binary64. A quotient within two binary64 values of a whole number is taken as that whole number, so `FLOOR(0.3,0.1)` is 0.3 although the stored quotient is 2.9999999999999996. A product within two binary64 values of its 15-digit decimal form is returned as that decimal. `MROUND` rounds the plain binary64 quotient half away from zero without that allowance, which reproduces Microsoft's own remark that `MROUND(6.05,0.1)` is 6.0 while `MROUND(7.05,0.1)` is 7.1. `MROUND` with a number and multiple of opposite signs returns `#NUM!`, as documented; a zero multiple returns 0.

### Type and information predicates

`TYPE`, `N`, `T`, `ERROR.TYPE` and `ISNONTEXT` follow Microsoft's pages ([TYPE](https://support.microsoft.com/en-us/excel/functions/type-function), [N](https://support.microsoft.com/en-us/excel/functions/n-function), [T](https://support.microsoft.com/en-us/excel/functions/t-function), [ERROR.TYPE](https://support.microsoft.com/en-us/excel/functions/error-type-function), [IS functions](https://support.microsoft.com/en-us/excel/functions/is-functions)). They complete the scalar type and information family beside the existing `IS*` predicates. Expected values are Microsoft's printed examples and table codes. None of this has been checked in Excel.

- `TYPE` returns 1 for a number, 2 for text, 4 for a logical value, 16 for an error and 64 for an array constant. An error argument is inspected, not propagated. A blank cell returns 1; Microsoft's table does not list blank, so that choice is a Workbook Forge profile. Compound data (128) is not produced. A worksheet range returns `#VALUE!` as a local scalar boundary.
- `N` returns the number unchanged, 1 for TRUE, 0 for FALSE, the error unchanged for an error, and 0 for anything else, including text and blank. Microsoft's date example for 4/17/2011 returns serial 40650.
- `T` returns text unchanged and empty text for a non-text value. An error argument is propagated rather than converted to empty text; Microsoft's remark does not name error arguments, so that choice is a Workbook Forge profile.
- `ERROR.TYPE` returns Microsoft's codes 1 through 7 for `#NULL!`, `#DIV/0!`, `#VALUE!`, `#REF!`, `#NAME?`, `#NUM!` and `#N/A`, and `#N/A` for a non-error. `#CALC!` and `#SPILL!` are not on that table, so they follow the documented "anything else" row. `#GETTING_DATA` is not produced by this evaluator.
- `ISNONTEXT` returns TRUE for any non-text value, including blank and error, and does not coerce numeric text. It pairs with `ISTEXT`.

### Bitwise operators and base conversion

`BITAND`, `BITOR`, `BITXOR`, `BITLSHIFT`, `BITRSHIFT`, `BASE` and `DECIMAL` follow Microsoft's pages ([BITAND](https://support.microsoft.com/en-us/excel/functions/bitand-function), [BITOR](https://support.microsoft.com/en-us/excel/functions/bitor-function), [BITXOR](https://support.microsoft.com/en-us/excel/functions/bitxor-function), [BITLSHIFT](https://support.microsoft.com/en-us/excel/functions/bitlshift-function), [BITRSHIFT](https://support.microsoft.com/en-us/excel/functions/bitrshift-function), [BASE](https://support.microsoft.com/en-us/excel/functions/base-function), [DECIMAL](https://support.microsoft.com/en-us/excel/functions/decimal-function)). Expected values are Microsoft's printed examples and independent binary arithmetic. None of this has been checked in Excel.

- Bitwise arguments must be whole numbers from 0 through `(2^48)-1`. A fractional, negative or oversized argument returns `#NUM!`; a non-numeric argument returns `#VALUE!`. `BASE` truncates a fractional number; the bitwise family does not.
- `|shift_amount|` greater than 53 returns `#NUM!`. A negative `shift_amount` reverses direction, as Microsoft documents for both shift functions.
- A left shift (including a right shift with a negative amount) whose result would exceed `(2^48)-1` returns `#NUM!`. Microsoft constrains the input number to that bound; applying the same bound to the result is a Workbook Forge profile until Excel-observed.
- `BASE` converts a number in `[0, 2^53)` to text in radix 2–36, with optional zero-padding `min_length` from 0 to 255. Digits above 9 use `A`–`Z`. A negative `number`, `radix` or `min_length` returns `#NUM!` before truncation, so `BASE(-0.5,2)` is `#NUM!`, not `"0"` (a Workbook Forge profile of Microsoft's "greater than or equal to 0" rule).
- `DECIMAL` converts text (at most 255 characters, counted in UTF-16 units as Excel counts text length) in radix 2–36 to a number below `2^53`. Letters are case-insensitive. A whole number typed as the text argument is accepted as its full decimal spelling (not narrowed through a fixed-width integer), matching Microsoft's `DECIMAL(111,2)` example and independent arithmetic such as `DECIMAL(1E20,2)=1048576`. Only ASCII letters and digits are digits: any other character, such as `İ`, `ı`, `Ł` or `ſ`, returns `#NUM!` in both engines rather than being truncated or case-mapped onto an ASCII digit. An invalid digit or an out-of-range result returns `#NUM!`.

### Circular trigonometry

`SIN`, `COS`, `TAN`, `ASIN`, `ACOS`, `ATAN`, `ATAN2`, `DEGREES` and `RADIANS` follow Microsoft's pages ([SIN](https://support.microsoft.com/en-us/excel/functions/sin-function), [COS](https://support.microsoft.com/en-us/excel/functions/cos-function), [TAN](https://support.microsoft.com/en-us/excel/functions/tan-function), [ASIN](https://support.microsoft.com/en-us/excel/functions/asin-function), [ACOS](https://support.microsoft.com/en-us/excel/functions/acos-function), [ATAN](https://support.microsoft.com/en-us/excel/functions/atan-function), [ATAN2](https://support.microsoft.com/en-us/excel/functions/atan2-function), [DEGREES](https://support.microsoft.com/en-us/excel/functions/degrees-function), [RADIANS](https://support.microsoft.com/en-us/excel/functions/radians-function)). Angles for `SIN`, `COS` and `TAN` are in radians. `ASIN`, `ACOS` and `ATAN` return radians. `DEGREES` and `RADIANS` convert between the two, using the same pi as `PI()`.

The scalar checks are the same as for the other scalar math functions. Each engine calls its platform's binary64 sine, cosine, tangent or inverse, and neither engine calls the other. A result that is not finite returns `#NUM!`. Shared fixtures compare Microsoft's printed examples after rounding to the digits on the page, and exact identities such as the sine of 0. An 80-digit series for `cos(1.047)`, `tan(0.785)`, `pi/6`, `2*pi/3`, `pi/4`, `3*pi/4` and `3*pi/2` rounds to those same digits. None of this has been checked in Excel.

- `ASIN` and `ACOS` require an argument from -1 to 1, as Microsoft states. A number outside that range returns `#NUM!`. The pages do not name that error; `#NUM!` is the code this evaluator already uses for a math argument outside its documented domain.
- `ATAN2` takes `x_num`, then `y_num`. Microsoft says the result is the angle from the x-axis to `(x_num, y_num)`, between -pi and pi, excluding -pi, and that `ATAN2(a,b)` equals `ATAN(b/a)` except that `a` can be 0. If both arguments are 0, the result is `#DIV/0!`, as Microsoft documents. A zero coordinate is read as unsigned zero before the call, so a negative `x_num` and a zero `y_num` is +pi rather than the excluded endpoint -pi. The platform arctangent takes the opposite argument order, and each engine swaps the arguments before calling it. Signed zero has not been checked in Excel.
- `DEGREES` and `RADIANS` multiply by the conversion factor `180/pi` or `pi/180` after that factor has been formed. Multiplying the angle by 180 or by pi first overflows binary64 for some angles whose converted value still fits, such as `DEGREES(2E306)` and `RADIANS(1E308)`. Those two results are independent arithmetic, and neither has been checked in Excel.

### Hyperbolic trigonometry

`SINH`, `COSH`, `TANH`, `ASINH`, `ACOSH` and `ATANH` follow Microsoft's pages ([SINH](https://support.microsoft.com/en-us/excel/functions/sinh-function), [COSH](https://support.microsoft.com/en-us/excel/functions/cosh-function), [TANH](https://support.microsoft.com/en-us/excel/functions/tanh-function), [ASINH](https://support.microsoft.com/en-us/excel/functions/asinh-function), [ACOSH](https://support.microsoft.com/en-us/excel/functions/acosh-function), [ATANH](https://support.microsoft.com/en-us/excel/functions/atanh-function)). Microsoft documents the forward formulas `SINH(number)=(e^number-e^(-number))/2`, `COSH(number)=(e^number+e^(-number))/2` and `TANH(number)=SINH(number)/COSH(number)`, and states that each inverse undoes its forward function.

The scalar checks are the same as for circular trigonometry. Each engine calls its platform's binary64 hyperbolic function, and neither engine calls the other. A result that is not finite returns `#NUM!`. Shared fixtures compare Microsoft's printed examples after rounding to the digits on the page, exact zeros and ones, and rounded inverse round-trips. None of this has been checked in Excel.

- `ACOSH` requires an argument greater than or equal to 1, as Microsoft states. A number below 1 returns `#NUM!`. The page does not name that error.
- `ATANH` requires an argument between -1 and 1 excluding the endpoints, as Microsoft states. A number outside that open interval returns `#NUM!`. The page does not name that error.

### Reciprocal trigonometry

`COT`, `CSC`, `SEC`, `ACOT`, `COTH`, `CSCH`, `SECH` and `ACOTH` follow Microsoft's pages ([COT](https://support.microsoft.com/en-us/excel/functions/cot-function), [CSC](https://support.microsoft.com/en-us/excel/functions/csc-function), [SEC](https://support.microsoft.com/en-us/excel/functions/sec-function), [ACOT](https://support.microsoft.com/en-us/excel/functions/acot-function), [COTH](https://support.microsoft.com/en-us/excel/functions/coth-function), [CSCH](https://support.microsoft.com/en-us/excel/functions/csch-function), [SECH](https://support.microsoft.com/en-us/excel/functions/sech-function), [ACOTH](https://support.microsoft.com/en-us/excel/functions/acoth-function)). Arguments are angles in radians (or a real cotangent for `ACOT` / `ACOTH`). Microsoft documents `|number| < 2^27` for the six forward reciprocal and hyperbolic-reciprocal functions (Excel does not apply it to the three hyperbolic ones; see below), `COT(0)=#DIV/0!`, `CSC(n)=1/SIN(n)`, and `ACOT` results in `[0, pi]`.

Each engine forms the reciprocal from its platform sine, cosine, sinh or cosh, or from the hand-written inverses `pi/2 - atan(number)` and `0.5*ln((x+1)/(x-1))`. Neither engine calls the other. Shared fixtures compare Microsoft's printed examples after rounding, independent reciprocal identities, the magnitude bound, zero/domain refusals, and hyperbolic overflow. Only the three hyperbolic results named below have been checked in Excel.

- `|number| >= 2^27` returns `#NUM!` for `COT`, `CSC` and `SEC`, as Microsoft documents. That magnitude bound is not applied to `ACOT` or `ACOTH`, nor to `COTH`, `CSCH` and `SECH`: Excel for Mac 16.118 returned `COTH(2^27)` = 1, `CSCH(2^27)` = 0 and `SECH(200000000)` = 0 in dynamic and legacy entry on 2026-12-20 ([receipt](https://github.com/Jimthetaxguy/workbook-forge/blob/dd9b849/receipts/excel-desktop-vs-forge-2026-12-20/summary.md)). `COT`, `CSC` and `SEC` at that magnitude were not observed.
- `COT(0)` returns `#DIV/0!`, as Microsoft documents. `CSC(0)`, `COTH(0)` and `CSCH(0)` also return `#DIV/0!` as Workbook Forge profiles; those pages do not name the zero case.
- When `sinh` or `cosh` overflows binary64 before the reciprocal is formed, `COTH` returns the sign of the number and `CSCH` and `SECH` return 0, their limits, as the observed results above show. `COTH(-1000)` = -1 and the other overflow results below 2^27, such as `CSCH(1000)` = 0, follow that rule as Workbook Forge profiles; they were not observed. `SINH` and `COSH` themselves still return `#NUM!` on overflow.
- `ACOTH` requires `|number| > 1`. An absolute value of 1 or less returns `#NUM!`. Microsoft's page also has a conflicting sentence that names `ACOT` and `#VALUE!`; the absolute-value domain and `#NUM!` wording are followed.

### Range statistics and aggregates

`PRODUCT`, `SUMSQ`, `SUMPRODUCT`, `MEDIAN`, `LARGE`, `SMALL`, `RANK.EQ`, `RANK`, `STDEV.S`, `STDEV.P`, `VAR.S`, `VAR.P`, `AVERAGEA` and `MODE.SNGL` follow Microsoft's pages ([PRODUCT](https://support.microsoft.com/en-us/excel/functions/product-function), [SUMSQ](https://support.microsoft.com/en-us/excel/functions/sumsq-function), [SUMPRODUCT](https://support.microsoft.com/en-us/excel/functions/sumproduct-function), [MEDIAN](https://support.microsoft.com/en-us/excel/functions/median-function), [LARGE](https://support.microsoft.com/en-us/excel/functions/large-function), [SMALL](https://support.microsoft.com/en-us/excel/functions/small-function), [RANK.EQ](https://support.microsoft.com/en-us/excel/functions/rank-eq-function), [RANK](https://support.microsoft.com/en-us/excel/functions/rank-function), [STDEV.S](https://support.microsoft.com/en-us/excel/functions/stdev-s-function), [STDEV.P](https://support.microsoft.com/en-us/excel/functions/stdev-p-function), [VAR.S](https://support.microsoft.com/en-us/excel/functions/var-s-function), [VAR.P](https://support.microsoft.com/en-us/excel/functions/var-p-function), [AVERAGEA](https://support.microsoft.com/en-us/excel/functions/averagea-function), [MODE.SNGL](https://support.microsoft.com/en-us/excel/functions/mode-sngl-function)). `RANK` is catalogued as a separate compatibility function with the same rules as `RANK.EQ`.

Arguments are read left to right and the first problem met is returned. A value typed directly counts when it is a number, a logical value (1 or 0) or text holding a plain decimal number; other text returns `#VALUE!`, and so does an explicitly empty argument. Inside a reference or array only numbers count; text, logical values and empty cells are ignored. An error value anywhere, including inside a reference, is returned. Microsoft's function pages disagree on this point: several, including `SUMSQ`, `STDEV.S` and `VAR.S`, say that error values in a reference are ignored. Returning them is a Workbook Forge profile chosen so that a broken input never yields a number, and it has not been checked in Excel.

- `PRODUCT` with no number returns 0. `MEDIAN` with no number returns `#NUM!`. `STDEV.S` and `VAR.S` need two numbers and `STDEV.P` and `VAR.P` one; fewer returns `#DIV/0!`. Microsoft documents none of these three cases. Means and sums are plain left-to-right binary64 sums; an overflow returns `#NUM!`.
- `MODE.SNGL` returns the value that appears most often and, among equally frequent values, the one that appears first; when nothing repeats it returns `#N/A`, as documented.
- `LARGE` and `SMALL` return `#NUM!` for an empty array and for k below 1 or above the count, as documented. A k that is not a whole number also returns `#NUM!`: Microsoft does not say how a fractional k is rounded, so it is refused rather than guessed.
- `RANK.EQ` compares with exact binary64 equality and returns `#N/A` when the number is not in the list. A nonzero order ranks ascending, as documented. A value typed directly as ref returns `#VALUE!`, but an error value given as ref, such as `NA()`, is returned; Microsoft's pages are silent on that. Microsoft's `RANK` page describes ref as "A reference to a list of numbers."; `RANK` also accepts a computed array, as the `RANK.EQ` page allows.
- `AVERAGEA` counts text in a reference as 0 and logical values as 1 and 0 and skips empty cells; with nothing to count it returns `#DIV/0!`. Microsoft's page contradicts itself on its own example; the evaluator follows the example, and the semantic spec records the conflict.
- `SUMPRODUCT` requires arrays of the same dimensions and returns `#VALUE!` otherwise, as documented; that check comes before any error value. Entries that are not numbers count as zero, as documented. A single value is a one-by-one array. The data of Microsoft's example are published as images, so they are not used as fixture values.

### Text, selection and dimensions

`CONCATENATE`, `EXACT`, `PROPER`, `REPT`, `REPLACE`, `VALUE`, `CHAR`, `CLEAN`, `CODE`, `UNICHAR`, `UNICODE`, `CHOOSE`, `HLOOKUP`, `ROW`, `COLUMN`, `ADDRESS`, `ROWS`, `COLUMNS`, `AREAS` and `OFFSET` follow Microsoft's pages ([CONCATENATE](https://support.microsoft.com/en-us/excel/functions/concatenate-function), [EXACT](https://support.microsoft.com/en-us/excel/functions/exact-function), [PROPER](https://support.microsoft.com/en-us/excel/functions/proper-function), [REPT](https://support.microsoft.com/en-us/excel/functions/rept-function), [REPLACE](https://support.microsoft.com/en-us/excel/functions/replace-function), [VALUE](https://support.microsoft.com/en-us/excel/functions/value-function), [CHAR](https://support.microsoft.com/en-us/excel/functions/char-function), [CLEAN](https://support.microsoft.com/en-us/excel/functions/clean-function), [CODE](https://support.microsoft.com/en-us/excel/functions/code-function), [UNICHAR](https://support.microsoft.com/en-us/excel/functions/unichar-function), [UNICODE](https://support.microsoft.com/en-us/excel/functions/unicode-function), [CHOOSE](https://support.microsoft.com/en-us/excel/functions/choose-function), [HLOOKUP](https://support.microsoft.com/en-us/excel/functions/hlookup-function), [ROW](https://support.microsoft.com/en-us/excel/functions/row-function), [COLUMN](https://support.microsoft.com/en-us/excel/functions/column-function), [ADDRESS](https://support.microsoft.com/en-us/excel/functions/address-function), [ROWS](https://support.microsoft.com/en-us/excel/functions/rows-function), [COLUMNS](https://support.microsoft.com/en-us/excel/functions/columns-function), [AREAS](https://support.microsoft.com/en-us/excel/functions/areas-function), [OFFSET](https://support.microsoft.com/en-us/excel/functions/offset-function)). The scalar text functions use the same order of checks as the scalar math functions and the shared number-to-text conversion. A result longer than 32,767 UTF-16 units returns `#VALUE!`. Character positions count Unicode scalar values, as `LEN` and `MID` do in this evaluator.

- `CONCATENATE` takes 1 to 255 items, as documented. The documented 8,192-character total ("up to a total of 8,192 characters") is not applied; the 32,767-unit result limit is. One example on Microsoft's page prints a result that does not match its formula, and the spec records it.
- `EXACT` compares code points after converting both values to text, so `EXACT(1,"1")` is TRUE.
- `PROPER` capitalises the first letter of the text and any letter that follows a character that is not a letter, and lowercases the other letters, as documented. A letter here is a character with the Unicode Lowercase or Uppercase property, mapped one character at a time; Excel's own letter classes are not known.
- `REPT` truncates the count, as documented; a negative count returns `#VALUE!`. `REPLACE` truncates fractional positions and returns `#VALUE!` for a start below 1 or a negative count.
- `VALUE` reads one fixed number grammar: optional surrounding spaces, a sign, a `$`, comma thousands groups, a decimal point, an exponent and a trailing `%`. Text that is not such a number is tried as the unambiguous date and time forms `DATEVALUE` and `TIMEVALUE` accept. Anything else, including a date whose day and month order depends on regional settings, is refused with `#VALUE!` rather than guessed. A logical value returns `#VALUE!` and an empty cell returns 0.
- `FIXED` and `DOLLAR` round with the shared ROUND nearest / half-away rule, default to 2 decimals, and emit US comma grouping. `DOLLAR` always uses ASCII `$` and wraps negatives in parentheses (`($1,234.57)`); Microsoft notes locale currency symbols, which are not modelled. `NUMBERVALUE` follows Microsoft's separator and percent remarks; omitted separators use a US/en profile (`.` decimal, `,` group).
- `TEXT` accepts a bounded ledger subset: number codes `0`, `#`, `.`, `,`, `$`, trailing `%` and scaling commas (mixed `0`/`#` drops trailing zeros only on `#`); scientific codes such as `0.00E+00` / `##0.0E+0` (mantissa `0`/`#` placeholders, required `E`/`e` with `+` or `-` and exponent-width zeros; `E+` always shows the sign, `E-` only for negative exponents; exponent snaps to a multiple of the integer-placeholder count; mantissa prefers `magnitude / decimal_pow10(raw_exp)` (correctly rounded decimal `10**exp`, not integer `powi`) when that scale is a finite normal, else `10^(log10 − floor(log10))` when the scale is zero/non-finite/subnormal; integer-placeholder groups above 308 return `#NUM!` because `10**group` is not finite in binary64); date codes `Y`/`YY`/`YYY`/`YYYY`, `M`/`MM`/`MMM`/`MMMM`/`MMMMM`, `D`/`DD`/`DDD`/`DDDD` with non-letter literals (English month/weekday names); fraction codes such as `# ?/?` with best-fraction independent arithmetic; 12-hour clocks with `AM/PM` or `A/P` plus `H`/`HH` and optional `M`/`MM` minutes and `S`/`SS` (Microsoft times subset; `M` beside `H` means minutes; both engines compare the serial with the half-second boundary and round exact ties forward before choosing the meridiem; meridiem spelling is uppercase as a Workbook Forge profile matching the `1:29 PM` overview shape); 24-hour clocks with the same `H`/`HH` / `M`/`MM` / `S`/`SS` tokens and **no** meridiem (emit `hour24`); elapsed clocks with exactly one of `[h]` / `[mm]` / `[ss]` (case-insensitive) plus residual unbracketed `mm`/`ss` (or unpadded `m`/`s`) using full-serial day→second arithmetic with no 24-hour wrap (serial-unit half-second ties (matching TEXT AM/PM clocks) so ULP-low products and exact halves do not drop a whole second; day magnitudes outside signed-64-bit second range return `#NUM!`; elapsed unit unpadded; residual minutes/seconds zero-padded to two digits as a Workbook Forge profile quoting Microsoft's elapsed shape tables; positive and zero serials only). Colour/condition/locale brackets, fractional-second elapsed, section separators and `@` return `#VALUE!` as a Workbook Forge profile.
- `CHAR` returns characters 1 through 127 only and `CODE` reads an ASCII first character only. For 128 through 255 and for other characters Excel returns a value from the computer's character set (Microsoft names ANSI for Windows and the Macintosh character set); the evaluator has no character set to consult, so it refuses those with `#VALUE!`.
- `CLEAN` drops Unicode scalars 0 through 31, as Microsoft documents for the first 32 ASCII nonprinting characters. Characters 127, 129, 141, 143, 144 and 157 stay in the text; Microsoft says CLEAN does not remove those by itself.
- `UNICHAR` truncates the number toward zero and returns the Unicode scalar for 1 through 1,114,111, except UTF-16 surrogates which return `#N/A` as Microsoft's partial-surrogate sentence. 0 and a number outside that range return `#VALUE!`. `UNICODE` returns the first scalar's code point, including values above 127; empty text is `#VALUE!` as a Workbook Forge profile.
- `CHOOSE` takes 2 to 255 arguments, truncates the index, returns `#VALUE!` for an index below 1 or above the number of values, as documented, and evaluates only the selected value. A selected reference stays a reference, so `SUM(CHOOSE(2,A1:A3,B1:B3))` sums the second range. One selected cell is a reference too: with `A1` holding TRUE, `SUM(CHOOSE(1,A1))` is 0 and `AVERAGE(CHOOSE(1,A1),10)` is 10; see [Selected references in SUM and AVERAGE](#selected-references-in-sum-and-average). An array index is not supported. The formula parser does not accept a function as a range endpoint, so Microsoft's Example 2, `=SUM(A2:CHOOSE(2,A3,A4,A5))` with the result 80, is refused and has no fixture.
- `HLOOKUP` searches the first row. An exact search (range_lookup FALSE) returns the leftmost match, with `?`, `*` and `~` wildcards for text, as documented, and returns an error cell reached before a match (same profile as exact `MATCH`/`VLOOKUP`). An approximate search returns the largest value that is not above the lookup value among values of the same type, skips error cells, and takes the rightmost of equal values, whatever the order of the row; Microsoft says an unsorted row may give a wrong value, so results on unsorted rows are not asserted as Excel results. A row index below 1 returns `#VALUE!` and one beyond the table returns `#REF!`, as documented.
- `INDEX`, `MATCH` and `VLOOKUP` return an error value only from a cell they read. `INDEX` reads only the cell, row or column it selects, as Microsoft defines it, so `=INDEX(A1:A3,2)` is the value of `A2` whatever `A1` holds. `VLOOKUP` reads the first column up to the match and then the one cell it returns, and an error in that cell is the result. `MATCH` reads the lookup array up to the match. An exact `MATCH`, `VLOOKUP` or `HLOOKUP` that reaches an error cell before a match returns that error. An approximate search skips error cells and compares only values of the same type as the lookup value, which is a Workbook Forge profile; Excel has not been checked for these error or mixed-type cases.
- `ROWS` and `COLUMNS` measure a reference from its addresses without reading its cells, and a computed array from its shape. A single value counts as 1. A reference of more than 100,000 cells returns `#NUM!`, the evaluator's range limit; whole-row and whole-column references are not supported. Microsoft's array-constant examples for these functions and for `HLOOKUP` are shared cases.
- `ROW` and `COLUMN` return the row or column number of a cell or range reference without reading its cells. An omitted argument uses the formula's `Sheet!A1` cell key (treated as `A1` when no key is supplied). A multi-cell range returns the first/top row or leftmost column in scalar mode, matching Microsoft's COLUMN non-array rule; vertical/horizontal array results and multi-area references are outside this slice. A non-reference argument returns `#VALUE!`.
- `ADDRESS` builds A1 or R1C1 text from Microsoft's abs_num table. Row and column must lie in 1..1,048,576 and 1..16,384. Fractional row, column and abs_num are truncated toward zero as a Workbook Forge profile. Sheet names that are simple identifiers stay unquoted (`Sheet2!$A$1`); others are single-quoted.
- `AREAS` counts contiguous blocks in a reference. A cell or range written in the formula is one area and is not read. A reference union in extra parentheses counts its references, so Microsoft's `AREAS((B2:D4,E5,F6:I9))` is 3; a union is calculated only as the whole argument of `AREAS` and is refused as `unsupported_formula` anywhere else. A space intersection is one area (`AREAS(B2:D4 B2)` is 1), or `#NULL!` when its references do not overlap. A successful `INDEX` or `OFFSET` result counts as one area. A typed value or computed array is `#VALUE!`.
- `OFFSET` returns a reference shifted by rows and columns. The first argument must be a cell or range written in the formula; `INDEX` and `CHOOSE` results have no addresses here and return `#VALUE!`. Height and width omitted keep the reference size; after truncating toward zero they must be at least 1. A result that leaves Excel's 1,048,576 × 16,384 grid is `#REF!`. A one-cell result is a selected cell, so `SUM(OFFSET(A1,0,0),2)` with `A1` holding TRUE is 2; several cells are a range. `OFFSET` is not treated as volatile.

### Cash-flow finance

`NPV`, `IRR`, `XNPV`, `XIRR`, `RATE` and `MIRR` follow Microsoft's pages ([NPV](https://support.microsoft.com/en-us/excel/functions/npv-function), [IRR](https://support.microsoft.com/en-us/excel/functions/irr-function), [XNPV](https://support.microsoft.com/en-us/excel/functions/xnpv-function), [XIRR](https://support.microsoft.com/en-us/excel/functions/xirr-function), [RATE](https://support.microsoft.com/en-us/excel/functions/rate-function), [MIRR](https://support.microsoft.com/en-us/excel/functions/mirr-function)). One `RATE` result, described below, has been checked in Excel; no other result of these functions has.

`NPV`, `IRR` and `MIRR` read their cash flows by the aggregate rule above: inside a reference only numbers count, and text, logical values and empty cells are skipped and take no period, as documented. `XNPV` and `XIRR` pair values with dates, so nothing can be skipped: every value and every date must be a number, and text, a logical value or an empty cell returns `#VALUE!`. Dates are truncated to whole days; a date outside serial numbers 0 through 2,958,465 returns `#VALUE!`; a different number of values and dates, or a date before the first date, returns `#NUM!`, as documented. An error value anywhere in the arguments is returned. Microsoft's `NPV` page says error values in a reference are ignored; returning them is a Workbook Forge profile.

- `NPV` at a rate of -100 percent returns `#DIV/0!`; below -100 percent the equation is evaluated as written; with no numbers the result is 0. Microsoft documents none of these. For values typed directly, Microsoft's page says "Arguments that are empty cells, logical values, or text representations of numbers, error values, or text that cannot be translated into numbers are ignored." The evaluator departs from that sentence as written: `NPV(1,TRUE,"4")` counts both values and is 1.5, `NPV(1,"abc")` is `#VALUE!`, and an error value typed directly is returned, as in the other aggregates.
- `XNPV` returns `#NUM!` for a rate at or below -100 percent and evaluates a negative rate above it. Microsoft says the values must hold a positive and a negative value but names no error for `XNPV`, so the evaluator does not enforce it there. Excel's handling of negative rates has not been checked. Microsoft says of dates "All other dates must be later than this date, but they may occur in any order." and names an error only for a date before the first; the evaluator accepts a later payment dated on the first date and does not discount it.
- `IRR` and `XIRR` return `#NUM!` without both a positive and a negative value (documented for `XIRR`; for `IRR` Microsoft states the requirement without naming the error, so `#NUM!` there is a profile). `MIRR` returns `#DIV/0!` in that case, as documented, and `#NUM!` for a rate at or below -100 percent.
- `RATE` needs a positive number of periods and a type of 0 or 1; otherwise it returns `#NUM!`. An empty fv or type is 0, as in `PMT`. An empty pmt is 0 only when fv is given.

Microsoft documents the accuracy and the number of tries of the three iterative functions, and no technique: `IRR` is accurate within 0.00001 percent and gives up after 20 tries, `XIRR` within 0.000001 percent after 100 tries, and `RATE` converges to within 0.0000001 in 20 iterations; each returns `#NUM!` when it gives up, and the guess defaults to 10 percent. The technique is a Workbook Forge profile. Both engines use Newton's method on the rate with the analytic slope, starting from the guess. A try is one Newton step. A step that would put the rate at or below -100 percent moves it halfway to -100 percent instead and still counts as a try. The result is the rate after a step that moved it by no more than the documented accuracy (0.0000001 for `IRR` and `RATE`, 0.00000001 for `XIRR`). A guess at or below -100 percent, a zero slope and a value that is not finite return `#NUM!`. An explicitly empty guess returns `#VALUE!`. `RATE` also returns `#NUM!` when the search settles within 0.0000001 of -100 percent, because the annuity equation can hold at -100 percent itself and that is not a rate.

Excel for Mac 16.118 returned 0.06 for `=ROUND(RATE(360,-1798.65,300000)*12,4)` in dynamic and legacy entry on 2026-12-20 ([receipt](https://github.com/Jimthetaxguy/workbook-forge/blob/dd9b849/receipts/excel-desktop-vs-forge-2026-12-20/summary.md)), where twenty Newton steps from the default guess of 0.1 have not settled (they need 38). So when Newton's method fails, `RATE` (and only `RATE`) runs a second, safeguarded search with its own 20 tries. It steps outward from the guess on both sides at widths that double from 0.001 in ln(1 + rate), so every rate tried stays above -100 percent, until the equation changes sign; the sign change nearest the guess brackets a root. Newton's method then runs inside that bracket, and a step that would leave it bisects the bracket instead. Each doubling and each step inside the bracket counts as one of the 20 tries, and the result is the rate after a step that moved it by no more than 0.0000001, as before. No bracket, or no result within the 20 tries, is `#NUM!`. The observed case brackets after 8 doublings and settles 10 steps later. The shared budget keeps the unobserved profile `RATE(5,0,-100,100,0,-0.99)` at `#NUM!`: its root at 0 needs 14 doublings to bracket. A rate that plain Newton finds is unchanged.

What this means in practice: where a cash-flow series has one rate and Excel finds it, the results should agree to the documented accuracy, not to the last digit. Where there are several rates, or the search wanders, Excel may return a different rate, or a rate where Workbook Forge returns `#NUM!`, or the reverse. Fixtures therefore round iterative results to the documented accuracy, and their expected values come from Microsoft's examples, closed forms, or roots computed separately in 60-digit decimal arithmetic. Microsoft's `XIRR` example prints 0.373362535; its equation solves to 0.3733625335, inside the documented accuracy, and the evaluator returns the latter.

Python and Rust implement the same steps in the same order. `IRR`, `NPV` and the cost side of `MIRR` use only addition, multiplication and division, so the engines agree bit for bit. `XNPV`, `XIRR`, `RATE` and the root in `MIRR` use the platform's power, exponential and logarithm functions, which can differ in the last digit between the Python engine, native Rust and the WebAssembly build.

## Workbook adapter

Two public workbook surfaces serve different needs:

| Surface | Purpose and limits |
| --- | --- |
| Python `WorkbookModel` and `workbook_forge.xlsx`; Rust `toolkit` and `xlsx` | Independent workbook authoring, full/incremental calculation, revisioned sessions, import, generation and preservation-aware export |
| Python `workbook_forge.workbook.Workbook` | Lower-level package inspection, supported cell patches, and targeted scalar calculation with `calculate_cells_to` |

The [programmable workbook guide](../README.md#programmable-workbooks) shows the
first surface. The lower-level Python `Workbook` is also the package foundation
used by its toolkit adapter; it is not a second Python calculation engine.
A toolkit session can invalidate affected dependencies and reuse unrelated results.
The lower-level `calculate_cells_to` operation computes a requested closure for
one output file and has no incremental session of its own.

### Package handling and preservation

Both languages support conservative reading and patching of macro-free transitional
`.xlsx` packages. They validate relationships and content types, preserve untouched
package-part payloads, and write to a new output path. This preserves the bytes of
untouched uncompressed parts; it does not promise an identical ZIP archive.
Imported models retain an immutable source baseline. Directly changing the original
Python `Workbook` object does not update an already imported model; reimport after
such changes to establish a new baseline.

Cell text in shared strings, inline strings and string formula caches is read
with the OOXML `_xHHHH_` escapes decoded (ECMA-376 part 1, ST_Xstring): `_x0009_`
is a tab, `_x000D_` a carriage return, and `_x005F_x0041_` the literal text
`_x0041_`. Decoding is one pass from the left, so the six characters after a
decoded `_x005F_` are never rescanned. An escape that names a lone surrogate is
left as written. Both writers use the same escapes for the characters XML 1.0
cannot hold, for the carriage return, and for any literal `_xHHHH_`, so text
survives a round trip. Excel's 32,767-character limit is measured on the text,
not on its escaped spelling.

Package limits include 130 MiB compressed input, 128 MiB expanded contents,
32 MiB XML parts and central directory, and 10,000 entries. XML parsing is bounded
to 1,000,000 elements and depth 128 per part. The Python reader scans directory
records before constructing ZIP entry objects and reads members in requests of
at most 64 KiB. Its ZIP64 footer handling uses a guarded CPython `zipfile` helper;
runtimes without that helper refuse the operation. Rust retains its own bounded
ZIP/XML implementation and UTF-8 XML profile. These bounds do not constitute full
OOXML schema validation; see the [extraction contract](extraction-patterns.md).

### Calculation and edits

Authored values, formulas, imported caches and calculated results remain distinct.
Caches are not calculation inputs. Exported results must match the model revision
and supported meaning; a stale or unsupported result refuses export. Supported
edits invalidate stale calculation-chain metadata and request Excel recalculation
on next open. A scalar formula reference to a blank cell is cached as numeric zero.
An explicit empty string remains a string cache.
The canonical model follows the same rule: a scalar formula whose value is a
blank reference (`=B1`, `=IF(TRUE,B1)` with B1 empty) has `Formula.result` 0 in
both engines, never `null`, so a null result always means "not calculated".
Text context is the evaluator's own coercion: `=B1&"x"` is `"x"`. The referenced
cell itself stays an authored blank.

Python `calculate_cells_to` accepts only functions marked `conformance-tested`
for Python and evaluates the requested scalar formula cells and their transitive
formula dependencies. Its preparation limits include 100,000 formula characters,
100,000 cells per reference, 250,000 total range-expansion cells counting repeated
and overlapping ranges, 100,000 formula-to-cell dependency edges, and 250,000
grouped/table range checks. The evaluator's stricter formula-length limit still
applies. Dependency discovery includes references in lazy branches, so static
cycles or unsupported content in the closure can prevent calculation even when
a branch would not be selected at runtime.

Both toolkit sessions cap populated workbook cells at 1,000,000
(`workbook_populated_cells` / `MAX_WORKBOOK_CELLS`) and single-cell dependency
edges at 100,000. Atomic engine edit batches contain at most 10,000 edits; the
[agent contract](agent-protocol.md) imposes a smaller limit of 100. Imported
agent edits permit value/formula changes to existing cells and to absent cells
inside Excel's grid (inserted on export); style edits, grouped/table results,
preserved-only cells, and merged non-anchor cells fail before mutation. Rust preservation-aware edits
accept existing-cell content edits and absent-cell value/formula insertion
within the session grid bound, and refuse insertion into merged non-anchor
cells or outside that bound (`out_of_bounds`), imported style/layout/validation
changes, and grouped/table result edits. Structure edits remain refused.
Supported fresh-generation styles do not imply unrestricted imported-style
editing.

Macros and external data are never executed or fetched by either SDK. Excel may
recalculate formulas and update workbook-defined external links when a person opens
the output, depending on Excel settings. Macro-enabled `.xlsm` and legacy `.xls`
remain outside the supported workbook profile. Dialog sheets, macro sheets and
Strict OOXML are refused. Chartsheets are listed and preserved byte-for-byte;
they are not modeled as worksheets. Structured table references, grouped/table
formula calculation, worksheet spill placement and 1904-date formula calculation
remain outside the supported workbook profile. In-cell arrays and Compatibility
Version 3 are described in [in-cell arrays](in-cell-arrays.md). Unsupported
formula text can be retained for inspection and preservation; calculation
depending on it is refused.

Array results such as FILTER, SORT and UNIQUE are supported by the shape-preserving
formula API. That does not imply that the workbook adapters can place or edit
worksheet spill cells. Input bindings remain explicit application metadata and
must be supplied when importing XLSX; Excel defined names do not establish those
bindings automatically.


### Array shaping (TRANSPOSE, TOCOL, TOROW, HSTACK, VSTACK, CHOOSE*, TAKE, DROP, EXPAND, WRAPCOLS, WRAPROWS, SORTBY, TRIMRANGE)

Bounded `ArrayValue` results only; worksheet spill is unsupported. Blank cells
become 0 in TOCOL/TOROW (ignore 0), in HSTACK/VSTACK source cells, and in
WRAPCOLS/WRAPROWS vectors, as Microsoft's pages state for the stack/flatten
family. HSTACK/VSTACK pad shorter/narrower arrays with `#N/A`. WRAPCOLS/
WRAPROWS require a one-row or one-column vector; `wrap_count < 1` is `#NUM!`;
the default pad is `#N/A`. TAKE(…,0) is `#CALC!`. DROP(…,0) keeps the array
(Workbook Forge profile; Microsoft's DROP page copies TAKE's zero wording).
EXPAND `pad_with` that evaluates to an Excel error (including `1/0`,
`IF(TRUE,1/0)`, `"x"&1/0`) fills padded cells with that error value;
rows/columns argument errors still fail the whole call. CHOOSECOLS/CHOOSEROWS
accept scalar whole-number indices only in this slice; array-constant index
packs are `#VALUE!`. SORTBY reuses SORT's numeric-or-text key rule and accepts
repeated `by_array` / optional `sort_order` pairs. A scalar after `by_array`
that coerces to `1` or `-1` (including bool and numeric text) is `sort_order`;
other whole numbers are `#VALUE!`; a non-numeric scalar is the next `by_array`.
TRIMRANGE trims only true blank outer edges (empty text is kept); an all-blank
result is `#CALC!` (Workbook Forge profile). Trim-ref syntax (`.:.`) is not
parsed.
`VALUETOTEXT` is dual-engine (concise format 0 / strict format 1 from
Microsoft examples; numbers use the shared General digit profile).
`TEXTSPLIT` is dual-engine: it returns a bounded `ArrayValue` (no worksheet
spill) from column and/or row delimiters, optional `ignore_empty` /
`match_mode` / `pad_with`, and array-constant delimiter lists. Empty delimiter
strings are refused with `#VALUE!` (Workbook Forge profile; Microsoft does not
define that case). Default `pad_with` is `#N/A`; an evaluated error pad fills
padded cells as with EXPAND. Expected values come from Microsoft TEXTSPLIT
examples or independent split arithmetic.
`REGEXTEST`, `REGEXEXTRACT`, and `REGEXREPLACE` are dual-engine under an
explicit **Excel-regex profile**, not a full PCRE2 claim (Microsoft documents
PCRE2 flavor). The shared subset covers Microsoft's printed examples: literals,
character classes, quantifiers, anchors, numbered capturing groups, and `$n` /
`$$` replacement (not `${n}` / named replacement tails). `$` is absolute
end-of-text in both engines. Shorthand classes `\w` / `\W` / `\d` / `\D` /
`\s` / `\S` and word boundaries `\b` / `\B` are ASCII-only in both engines
(Python `re.ASCII`; Rust rewrites those shorthands/boundaries to ASCII-explicit
forms while keeping Unicode mode on so `.`, negated classes, and complements
still compile) so Unicode word/digit/space sets cannot diverge. Case-insensitive
matching folds ASCII letters only, including letters in character classes.
Lookaround, PCRE `(?<name>…)` named
capturing groups, pattern backreferences, possessive and lazy quantifiers, nested
quantified groups (a group that contains a quantifier and is itself quantified
— refused so Python `re` cannot catastrophically backtrack), recursion/verbs,
Unicode property escapes, and empty patterns are refused with `#VALUE!`.
Refuse-list scans are escape- and character-class-aware so patterns such as
`\++` and `[?+]` stay usable. Match iteration includes an empty match
immediately after a nonempty match (Python `re.finditer` / PCRE-like), so both
engines agree on `REGEXREPLACE("a","a*","x")` → `xx` and on `REGEXEXTRACT`
return_mode `1` widths. `REGEXREPLACE` tracks UTF-16 length while building and
refuses with `#VALUE!` before the result would exceed 32,767 units.
`REGEXEXTRACT` return_mode `1`/`2` return a bounded `1×n` `ArrayValue` (no
spill); no match is `#N/A`; mode `2` with no capturing groups is `#N/A`
(Workbook Forge profile). Expected values come from Microsoft REGEX* pages or
independent match arithmetic. Catalog `profile_class` for these three names is
`semantic` (value-changing Forge rules; see [evidence grades](evidence-grades.md)).
`ARRAYTOTEXT` remains catalog-only: concise format needs locale General
rendering including thousands separators (Microsoft maps a currency-formatted
1123 to `1,123`). Expected array-shaping values come from Microsoft examples
or independent SEQUENCE/array-constant arithmetic.

### Engineering base conversion (BIN2*, DEC2*, HEX2*, OCT2*)

The twelve Analysis ToolPak conversions use Microsoft's 10-character
two's-complement digit strings (10-bit binary, 30-bit octal, 40-bit hex).
Expected values are Microsoft's printed examples and independent radix
arithmetic. Negatives ignore `places` and return the full 10-character
destination string. `places` is truncated; `places < 1` or a result that needs
more characters than `places` returns `#NUM!`. Cross-base helpers share one
parse/format path in each engine. `BASE`/`DECIMAL` (arbitrary radix 2–36)
remain the earlier bitwise/base batch and are unchanged. None of this has been
checked in Excel.

### Statistical distributions and ERF

`ERF`/`ERF.PRECISE`/`ERFC`/`ERFC.PRECISE` and the normal / lognormal /
exponential / Weibull / gamma / beta / binomial / Poisson / chi-square /
Student-t / F / confidence / standardize family share hand-written kernels:
erf via the regularized incomplete gamma \(P(1/2,x^2)\), complementary erf via
\(Q(1/2,x^2)\) (so large positive `ERFC` does not cancel through `1-P`),
Lanczos \(\ln|\Gamma|\) in Rust (Python uses the language `lgamma`/`gamma`),
incomplete beta/gamma continued fractions, and Acklam's normal quantile.
Compatibility aliases (`NORMDIST`, `NORMSDIST`, `BINOMDIST`, `POISSON`, …)
dispatch to the same kernels. Degrees of freedom for chi-square / t / F are
truncated toward zero as Microsoft documents; `CHISQ.*` also refuses
`deg_freedom > 10^10`. `T.DIST.2T` refuses negative `x` with `#NUM!`.
`BINOM.*` / `POISSON.*` truncate non-negative count arguments.
Excel for Mac 16.118 results observed in dynamic and legacy entry on 2026-12-20
([receipt](https://github.com/Jimthetaxguy/workbook-forge/blob/dd9b849/receipts/excel-desktop-vs-forge-2026-12-20/summary.md))
set three boundaries: `GAMMA.INV(0,9,2)` and `GAMMAINV(0,9,2)` are 0, the
lower end of the support, so a probability of 0 is accepted (1 is still
`#NUM!`); `BINOM.INV(6,1,0.75)` and `CRITBINOM(6,0,0.75)` are `#NUM!`, so
probability_s must lie strictly between 0 and 1; and `TINV(1.5,60)` is
-0.6786007206481388, so `TINV` also accepts a probability between 1 and 2 and
returns the negative value `T.INV(1-p/2, df)`. `TINV` at 1 or at 2 and above,
and `T.INV.2T` above 1, stay `#NUM!`; those were not observed.
Inverse Microsoft examples for `LOGNORM.INV` and `CHISQ.INV.RT` are pinned with
`ROUND` fixtures; CDF round-trip fixtures remain as independent checks. None of
this has been spot-checked in Excel apart from the observed boundaries above.

### Hypothesis tests, percentiles, and regression

`CHISQ.TEST`/`T.TEST`/`F.TEST`/`Z.TEST` (and compatibility aliases) and
`BINOM.DIST.RANGE` reuse the incomplete-gamma / Student-t / F / normal CDF
kernels from the distributions batch. Paired actual/expected cells for
`CHISQ.TEST` must share shape or return `#N/A`. `T.TEST` types 1–3 follow
Microsoft's paired / two-sample equal-variance / unequal-variance forms;
`tails` is 1 or 2. `PERCENTILE.INC`/`EXC` and `QUARTILE.INC`/`EXC` use the
documented inclusive vs exclusive rank formulas; exclusive `k` must satisfy
`1/(n+1) ≤ k ≤ n/(n+1)` (endpoints return min/max) or `#NUM!`. Compatibility
aliases `PERCENTILE`/`QUARTILE` dispatch to the inclusive forms.
`STDEV`/`STDEVP`/`VAR`/`VARP` are the compatibility aliases of
`STDEV.S`/`STDEV.P`/`VAR.S`/`VAR.P` under the same typed-arg vs ref/array
ignore and sample-size floor rules. Linear regression helpers
(`SLOPE`/`INTERCEPT`/`FORECAST.LINEAR`/`STEYX`/`RSQ`) and
`CORREL`/`PEARSON`/`COVARIANCE.*` pair only numeric cells at matching
positions. `MODE.MULT` returns every mode that shares the highest frequency
as a column array (no spill placement). `KURT` uses Microsoft's sample excess
kurtosis formula. Descriptive / moment siblings `AVEDEV`/`DEVSQ`/`GEOMEAN`/
`HARMEAN`/`TRIMMEAN`/`SKEW`/`SKEW.P`/`FISHER`/`FISHERINV` share the same
range-statistics collector profiles (dual-engine hand kernels; Microsoft
sample pins where published). `PROB` sums matching probabilities and requires the
probability range to total 1 within a 1e-9 tolerance. A single probability
outside (0, 1] is not rejected: Excel for Mac 16.118 returned 0.1 for
probabilities 1.5, 0.3, 0.1 and -0.9 on 2026-12-20 (dynamic and legacy entry),
although Microsoft's page says such a value returns `#NUM!`. `FREQUENCY` returns a
vertical count array (no spill placement). `HYPGEOM.DIST`/`NEGBINOM.DIST`
(and compatibility PMF forms) truncate count arguments toward zero.
`MAXA`/`MINA`/`STDEVA`/`STDEVPA`/`VARA`/`VARPA`, like `AVERAGEA`, count
logicals in references as 1 and 0 and count text there (including empty text
`""`) as 0, as Microsoft's pages say ("Arguments that contain text evaluate as
0") and Excel for Mac 16.118 returned on 2026-12-20 (dynamic and legacy entry;
`receipts/excel-desktop-vs-forge-2026-12-20/`); blank cells stay ignored, and
empty `MAXA`/`MINA` return 0. The non-A `MAX`/`MIN`/`STDEV*`/`VAR*` still
ignore text and logicals in references. `LOGINV` is the
compatibility alias of `LOGNORM.INV`. Database `D*` functions (`DSUM`…`DPRODUCT`, plus variance
remainders `DSTDEV`/`DSTDEVP`/`DVAR`/`DVARP`) match criteria
rows with OR across rows and AND within a row; bare text criteria are
begins-with matches; blank criteria cells are unconstrained; computed criteria
formulas are not evaluated. `LINEST` covers single-x and multi-x least squares (stats block included;
coefficients ordered `{mn,...,m1,b}`); singular multi-x designs return `#NUM!`
rather than Microsoft's collinear-column drop. Multi-x with `const` TRUE centers
predictors before normal equations so large-offset known_x stay well-conditioned
(predictor and response means formed after an observation-sized anchor when
every difference stays finite and `anchor+(value-anchor)` restores each
observation exactly — otherwise a zero-anchor fallback — so wide-range
responses cannot round away smaller contributions; divide-before-sum
averaging so huge finite shifts cannot overflow a representable mean; the
intercept is reconstructed from those anchors and mean-shifts with a
frexp-aligned compensated sum of Dekker-exact signed products so
mixed-magnitude anchors cannot round away a representable intercept and
canceling huge `slope·anchor` products cannot overflow before the sum);
    exact constant predictors stay zero after centering so scale normalization
cannot invent a unit column collinear with the intercept. Predictor columns are then max-abs scaled before mean subtraction
(so huge finite predictors cannot overflow `value−mean` into Inf). Response
means are formed in scaled units; centering stays in original units when
finite and only falls back to scaled-centered working y (restoring slopes)
when subtraction overflows — so asymmetric opposite-sign y near ±1.7e308
stays finite without underflowing wide-range responses. Working slopes come
from a direct solve of the scaled normal equations (not `inv·X'y`, which can
turn exact zeros into ~1e-16 noise). Then the scale-aware `(X'X)^-1` pivot
floor (kept for SE). `X'X` / `X'y` accumulate via frexp
`design·design/(scale·scale)` and `design·y/scale` (never a materialized
`x/x_scale`, which underflows tiny predictors under a wide-range column;
never a materialized `y/y_scale`, which underflows small responses);
frexp mantissa terms fold via a two-sum `(mantissa, exp)` expansion so
canceling large products do not underflow smaller contributions before the
sum and same-exponent rounding residuals survive across magnitude buckets;
the complete expansion is rounded before any range check so a leading
overflow-scale component with a canceling residual cannot reject a
representable near-`MAX_FLOAT` sum;
compensated sums keep canceling huge y contributions from rounding away a
representable cross-product so huge finite y and canceling scale ratios
still yield representable coefficients. When the response was
scale-centered, slope restore frexp-folds `working·response_scale/x_scale`
together (never `/x_scale` then `×response_scale`, which can underflow a
nonzero working slope to zero before units are restored); a zero working
slope stays zero. Residual fits use the
same working coordinates when the ordinary path succeeds, otherwise frexp
products against working_x; residual/total sums of squares are accumulated
in response-scaled coordinates (scale restored into `sey` and displayed SS
via range-safe `value·scale·scale`, never a materialized `y_scale²` that
overflows near `1e154`) so tiny finite responses cannot underflow both
sums into a false perfect fit and huge finite SS stay representable; residual squares and the scaled inverse are built only when stats are
requested; standard errors use `(sey·√diag_scaled)/scale` so an
unrepresentable original-space covariance cannot wipe a representable SE.
Mixed-unit full-rank designs succeed while centered collinear / constant
predictors still refuse with `#NUM!`.
Equal-length single-predictor vectors keep the one-variable path even when
orientations differ. Multi-x predictor count is capped at the same
64-dimension bound as matrix functions, and underdetermined designs
(`n < k+1` with const, or `n < k` without) return `#NUM!` before allocating
normal equations. Multi-x stats treat a residual below `1e-14` of `sstotal`
as a perfect fit (`sey`/`se*=0`, `F`=`#NUM!`) so exact models are not
poisoned by binary64 noise. `LOGEST` covers the same single-x and multi-x
shapes (coefficients are `exp` of the LINEST fit on `ln(y)`; const FALSE
forces `b=1`). Multi-x `TREND`/`GROWTH` predict along that fit (new_x
width/height must match known_x; mismatch `#REF!`); single-x `TREND`/
`GROWTH` still return a column vector even when new_x is a row. Odd
first/last coupon
(`ODDF*`/`ODDL*`), matrix
(`MMULT`/`MINVERSE`/`MDETERM`/`MUNIT`), `LOOKUP`, and `PERCENTOF` are
dual-engine with Microsoft or independent fixtures; results are preview
arrays where applicable (no worksheet spill). `PERCENTOF` follows SUM's
reference rule (direct logicals and plain numeric text coerce; referenced
non-numbers are ignored). Approximate `LOOKUP` picks the largest same-type
key ≤ the lookup (unsorted inputs are a Workbook Forge profile; Microsoft
warns they may be wrong) and skips error cells in the lookup vector.
`BESSELI`/`BESSELK`/`BESSELY` are dual-engine via independent series (Microsoft
examples compared after `ROUND`). `BESSELJ` stays catalog-only: Microsoft's
printed `BESSELJ(1.9,2)=0.329925829` disagrees with independent
`J_2(1.9)≈0.329925728` at ~1e-7 until an Excel observation settles it.
`PHI`/`GAUSS` share the normal special-function kernels beside
`STANDARDIZE`/`NORM.S.*`. `GAMMALN`/`GAMMALN.PRECISE` use the Lanczos
\(\ln|\Gamma|\) path already profiled with the gamma / ERF family;
`GAMMA` is the matching \(\Gamma\) surface on that path. Compatibility
`CHIDIST`/`CHIINV` alias `CHISQ.DIST.RT`/`CHISQ.INV.RT` (same truncated-df
/ refuse kernels). `RANK.AVG` averages tied ranks on the same collector as `RANK.EQ`;
`PERCENTRANK.INC`/`EXC` (and compatibility `PERCENTRANK`) follow the
inclusive/exclusive percent-rank formulas beside the percentile/quartile
family. `CONVERT` uses the shared Microsoft unit table with metric/binary
prefixes (unknown or mismatched units refuse); `DELTA`/`GESTEP` are the
exact Kronecker / unit-step engineering predicates (optional second
argument defaults to 0). `SQRTPI` uses the shared scalar numeric coercer
(`#NUM!` for `number < 0`) with independent \(\sqrt{n\pi}\). `ARABIC`/
`ROMAN` convert Roman↔Arabic (ROMAN concise-form replacement tables;
ARABIC trim/case/minus refuse). `MULTINOMIAL` truncates args toward zero
and uses an exact-integer factorial ratio. `SERIESSUM` is the power-series
sum; a negative base with a non-integer exponent returns `#NUM!` (Forge;
no complex leak). `SUMX2MY2`/`SUMX2PY2`/`SUMXMY2` are pairwise array sums
(length mismatch → `#N/A`; ignore text/logical/blank, keep zeros). `LET`
binds names at runtime (not LAMBDA closures); name values that are Excel
errors are stored as values so `IFERROR`/`IFNA` in a later pair or the
calculation can catch them, and an unused error binding does not poison the
result. `VALUETOTEXT` General digits use uppercase `E` exponents (shared with
`COMPLEX` / `xlsx_features.general_text`). Beyond `COMPLEX`/`IMABS`, the
remaining `IM*` arithmetic/parts/trig/log surfaces (`IMSUM`/`IMPRODUCT`/
`IMSUB`/`IMDIV`, `IMREAL`/`IMAGINARY`/`IMCONJUGATE`/`IMARGUMENT`,
`IMSQRT`/`IMEXP`/`IMLN`/`IMLOG10`/`IMLOG2`/`IMPOWER`, `IMSIN`/`IMCOS`/
`IMTAN`) and hyperbolic/reciprocal siblings (`IMCOSH`/`IMSINH`,
`IMCOT`/`IMCSC`/`IMSEC`, `IMCSCH`/`IMSECH`) share that inumber
parse/format path (unit-imag spelling; `IMARGUMENT` of zero → `#DIV/0!`;
`IMSUM`/`IMPRODUCT` flatten ranges/arrays). Compatibility aliases
(`BETADIST`, `GAMMAINV`, `CRITBINOM`, `BINOM.INV`, `HYPGEOMDIST`,
`NEGBINOMDIST`, `CHITEST`, `FTEST`, `TTEST`, `ZTEST`, `CONFIDENCE`,
`COVAR`, `MODE`, …) dispatch to the same kernels already profiled above.
Workbook-metadata helpers `FORMULATEXT`/`ISFORMULA`/`ISREF`/`SHEET`/
`SHEETS` use the authored-formula and sheet-order pack documented in
[run-history.md](run-history.md) (evaluate `formulas=` / `sheet_names=`;
authored `cell.formula` casing/spacing; out-of-grid `ISREF` false under
standalone evaluate; single-sheet `SHEETS`; 3-D `SHEETS` spans unparsed).
Zero-arg / scalar volatiles `NOW`/`TODAY`/`RAND`/`RANDBETWEEN` (and shaped
`RANDARRAY`) follow the pass-context clock and seed rules in
[volatile-functions.md](volatile-functions.md); those rules can change
calculated values, so their `profile_class` is `semantic`.
`ENCODEURL` percent-encodes UTF-8 octets outside the RFC 3986 unreserved set
`A–Z a–z 0–9 - . _ ~` with uppercase hex; that profile reproduces Microsoft's
printed SharePoint example and has not been spot-checked against Windows
`UrlEscape`. `ARRAYTOTEXT`, `FORECAST.ETS*`, cube, remaining web
(`WEBSERVICE`; `FILTERXML` is dual-engine under a bounded local XML +
XPath profile), and LAMBDA runtime remain catalog-only. None of
this has been spot-checked in Excel.

### FILTERXML local XML + bounded XPath

`FILTERXML(xml, xpath)` parses local XML text (no network) and walks a
Workbook Forge xpath profile: unprefixed name tests, `/` child steps, `//`
descendant shortcuts, and `@attr` only. Predicates, axes, functions,
namespaces, and wildcards return `#VALUE!`. Invalid XML and undeclared
namespace prefixes return `#VALUE!` per Microsoft. Zero matches return
`#VALUE!` as a Forge profile (Microsoft page silent). One match is scalar
text; two or more are a column `ArrayValue` without worksheet spill.
Numeric-looking element text stays text.

