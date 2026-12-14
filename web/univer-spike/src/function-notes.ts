// What the function reference says about each function Forge implements:
// the arguments in Excel's order (optional ones in brackets) and one plain
// sentence. The list of functions itself comes from catalog/formulas.json
// (`virtual:forge-catalog`); a function with no note here is still listed,
// with its argument count. `limit` states a documented Workbook Forge limit
// from the catalog's coverage note; it is not a claim about Excel.
//
// scripts/check-function-notes.mjs checks every note against the catalog's
// argument counts.

export interface FunctionNote {
  /** Arguments in order, optional ones in brackets, `...` when repeatable. */
  args: string;
  summary: string;
  limit?: string;
}

const ARRAY_LIMIT = 'Returns several values. They are not placed into neighboring cells yet; select the cell to preview them.';
const EXACT_ONLY = 'Exact match only, searching first to last or last to first. Approximate, wildcard and binary modes are refused.';
const SAME_SIZE = 'The two ranges must be the same size.';
const NO_RANGES = 'Takes single values, not ranges.';
const SAME_SIZE_ALL = 'All the ranges must be the same size.';
const OWN_SEARCH = 'The search for the rate is Workbook Forge\'s own and has not been checked against Excel.';
const WHOLE_K = 'k must be a whole number.';

export const FUNCTION_NOTES: Record<string, FunctionNote> = {
  // Math
  ABS: { args: 'number', summary: 'The number without its sign.' },
  COMBIN: { args: 'number, number_chosen', summary: 'How many ways to choose items when order does not matter.' },
  COMBINA: { args: 'number, number_chosen', summary: 'How many ways to choose items, with repeats, when order does not matter.' },
  EVEN: { args: 'number', summary: 'Rounds away from zero to the nearest even whole number.' },
  FACT: { args: 'number', summary: 'The factorial of a number.' },
  FACTDOUBLE: { args: 'number', summary: 'The double factorial of a number.', limit: NO_RANGES },
  GCD: { args: 'number1, [number2], ...', summary: 'The greatest common divisor.', limit: NO_RANGES },
  INT: { args: 'number', summary: 'Rounds down to the nearest whole number.' },
  LCM: { args: 'number1, [number2], ...', summary: 'The least common multiple.', limit: NO_RANGES },
  MOD: { args: 'number, divisor', summary: 'The remainder after division.' },
  ODD: { args: 'number', summary: 'Rounds away from zero to the nearest odd whole number.' },
  QUOTIENT: { args: 'numerator, denominator', summary: 'The whole-number part of a division.' },
  RAND: { args: '', summary: 'A random number from 0 up to 1. Changes on every calculation.' },
  RANDARRAY: { args: '[rows], [columns], [min], [max], [whole_number]', summary: 'A block of random numbers.', limit: ARRAY_LIMIT },
  RANDBETWEEN: { args: 'bottom, top', summary: 'A random whole number between two numbers. Changes on every calculation.' },
  ROUND: { args: 'number, num_digits', summary: 'Rounds to a number of digits.' },
  ROUNDDOWN: { args: 'number, num_digits', summary: 'Rounds toward zero.' },
  ROUNDUP: { args: 'number, num_digits', summary: 'Rounds away from zero.' },
  SEQUENCE: { args: 'rows, [columns], [start], [step]', summary: 'A list of numbers in order, such as 1, 2, 3.', limit: ARRAY_LIMIT },
  AGGREGATE: { args: 'function_num, options, ref1, [ref2], ...', summary: 'An aggregate that can ignore errors; hidden-row options are accepted but do not change results yet.', limit: 'function_num 16-19 (percentiles/quartiles) are refused.' },
  SUBTOTAL: { args: 'function_num, ref1, [ref2], ...', summary: 'A subtotal using function_num 1-11 or 101-111; hidden-row variants currently match the include-hidden forms.', limit: 'Row hidden/filter state is not modeled.' },
  SUM: { args: 'number1, [number2], ...', summary: 'Adds numbers and ranges.' },
  SUMIF: { args: 'range, criteria, [sum_range]', summary: 'Adds the cells that meet one condition.', limit: SAME_SIZE },
  SUMIFS: { args: 'sum_range, criteria_range1, criteria1, ...', summary: 'Adds the cells that meet every condition.' },
  TRUNC: { args: 'number, [num_digits]', summary: 'Cuts a number off at a number of digits without rounding.' },

  CEILING: { args: 'number, significance', summary: 'Rounds up to the nearest multiple.' },
  'CEILING.MATH': { args: 'number, [significance], [mode]', summary: 'Rounds up to the nearest whole number or multiple.' },
  'CEILING.PRECISE': { args: 'number, [significance]', summary: 'Rounds up using the absolute significance, toward +∞ for positives and toward 0 for negatives.' },
  EXP: { args: 'number', summary: 'e raised to a power.' },
  FLOOR: { args: 'number, significance', summary: 'Rounds down to the nearest multiple.' },
  'FLOOR.MATH': { args: 'number, [significance], [mode]', summary: 'Rounds down to the nearest whole number or multiple.' },
  'FLOOR.PRECISE': { args: 'number, [significance]', summary: 'Rounds down using the absolute significance (mathematical floor).' },
  'ISO.CEILING': { args: 'number, [significance]', summary: 'Same mathematical ceiling as CEILING.PRECISE.' },
  LN: { args: 'number', summary: 'The natural logarithm.' },
  LOG: { args: 'number, [base]', summary: 'The logarithm to a base, 10 unless you give one.' },
  LOG10: { args: 'number', summary: 'The base-10 logarithm.' },
  MROUND: { args: 'number, multiple', summary: 'Rounds to the nearest multiple.' },
  PI: { args: '', summary: 'The number pi, 3.14159265358979.' },
  POWER: { args: 'number, power', summary: 'A number raised to a power.' },
  PRODUCT: { args: 'number1, [number2], ...', summary: 'Multiplies its numbers together.' },
  SIGN: { args: 'number', summary: '1 for a positive number, 0 for zero, -1 for a negative number.' },
  SQRT: { args: 'number', summary: 'The positive square root.' },
  SQRTPI: { args: 'number', summary: 'The square root of number times pi.' },
  ARABIC: { args: 'text', summary: 'Converts a Roman numeral to an Arabic number.' },
  ROMAN: { args: 'number, [form]', summary: 'Converts a number to Roman numerals as text.' },
  MULTINOMIAL: { args: 'number1, [number2], ...', summary: 'The multinomial coefficient of the arguments.' },
  SERIESSUM: { args: 'x, n, m, coefficients', summary: 'The sum of a power series.' },
  SUMX2MY2: { args: 'array_x, array_y', summary: 'Sum of the difference of squares of corresponding values.' },
  SUMX2PY2: { args: 'array_x, array_y', summary: 'Sum of the sum of squares of corresponding values.' },
  SUMXMY2: { args: 'array_x, array_y', summary: 'Sum of squares of differences of corresponding values.' },
  DELTA: { args: 'number1, [number2]', summary: '1 when two numbers are equal; otherwise 0.' },
  GESTEP: { args: 'number, [step]', summary: '1 when number is greater than or equal to step; otherwise 0.' },
  SIN: { args: 'number', summary: 'The sine of an angle in radians.' },
  COS: { args: 'number', summary: 'The cosine of an angle in radians.' },
  TAN: { args: 'number', summary: 'The tangent of an angle in radians.' },
  ASIN: { args: 'number', summary: 'The angle, in radians, whose sine is the number.' },
  ACOS: { args: 'number', summary: 'The angle, in radians, whose cosine is the number.' },
  ATAN: { args: 'number', summary: 'The angle, in radians, whose tangent is the number.' },
  ATAN2: { args: 'x_num, y_num', summary: 'The angle, in radians, from the x-axis to a point.' },
  SINH: { args: 'number', summary: 'The hyperbolic sine of a number.' },
  COSH: { args: 'number', summary: 'The hyperbolic cosine of a number.' },
  TANH: { args: 'number', summary: 'The hyperbolic tangent of a number.' },
  ASINH: { args: 'number', summary: 'The inverse hyperbolic sine of a number.' },
  ACOSH: { args: 'number', summary: 'The inverse hyperbolic cosine of a number at least 1.' },
  ATANH: { args: 'number', summary: 'The inverse hyperbolic tangent of a number between -1 and 1.' },
  COT: { args: 'number', summary: 'The cotangent of an angle in radians.' },
  CSC: { args: 'number', summary: 'The cosecant of an angle in radians.' },
  SEC: { args: 'number', summary: 'The secant of an angle in radians.' },
  ACOT: { args: 'number', summary: 'The angle, in radians from 0 to pi, whose cotangent is the number.' },
  COTH: { args: 'number', summary: 'The hyperbolic cotangent of a number.' },
  CSCH: { args: 'number', summary: 'The hyperbolic cosecant of a number.' },
  SECH: { args: 'number', summary: 'The hyperbolic secant of a number.' },
  ACOTH: { args: 'number', summary: 'The inverse hyperbolic cotangent of a number with absolute value greater than 1.' },
  DEGREES: { args: 'angle', summary: 'Converts radians to degrees.' },
  RADIANS: { args: 'angle', summary: 'Converts degrees to radians.' },
  BASE: { args: 'number, radix, [min_length]', summary: 'Converts a number to text in another base, with optional zero padding.' },
  DECIMAL: { args: 'text, radix', summary: 'Converts text written in another base into a decimal number.' },
  SUMPRODUCT: { args: 'array1, [array2], ...', summary: 'Multiplies matching cells in its ranges and adds up the results.', limit: SAME_SIZE_ALL },
  SUMSQ: { args: 'number1, [number2], ...', summary: 'Adds up the squares of its numbers.' },
  // Engineering
  BITAND: { args: 'number1, number2', summary: 'A bitwise AND of two whole numbers.' },
  BITLSHIFT: { args: 'number, shift_amount', summary: 'Shifts a whole number left by a number of bits.' },
  BITOR: { args: 'number1, number2', summary: 'A bitwise OR of two whole numbers.' },
  BITRSHIFT: { args: 'number, shift_amount', summary: 'Shifts a whole number right by a number of bits.' },
  BITXOR: { args: 'number1, number2', summary: 'A bitwise XOR of two whole numbers.' },
  // Financial
  AMORDEGRC: { args: 'cost, date_purchased, first_period, salvage, period, rate, [basis]', summary: 'Depreciation for a period under the French declining method.' },
  AMORLINC: { args: 'cost, date_purchased, first_period, salvage, period, rate, [basis]', summary: 'Depreciation for a period under the French straight-line method.' },
  COUPDAYBS: { args: 'settlement, maturity, frequency, [basis]', summary: 'Days from the start of the coupon period to settlement.' },
  COUPDAYS: { args: 'settlement, maturity, frequency, [basis]', summary: 'Days in the coupon period that holds the settlement date.' },
  COUPDAYSNC: { args: 'settlement, maturity, frequency, [basis]', summary: 'Days from settlement to the next coupon date.' },
  COUPNCD: { args: 'settlement, maturity, frequency, [basis]', summary: 'The next coupon date after settlement.' },
  COUPNUM: { args: 'settlement, maturity, frequency, [basis]', summary: 'Coupons payable between settlement and maturity.' },
  COUPPCD: { args: 'settlement, maturity, frequency, [basis]', summary: 'The last coupon date before settlement.' },
  CUMIPMT: { args: 'rate, nper, pv, start_period, end_period, type', summary: 'Total interest paid on a loan between two periods.' },
  CUMPRINC: { args: 'rate, nper, pv, start_period, end_period, type', summary: 'Total principal paid on a loan between two periods.' },
  DB: { args: 'cost, salvage, life, period, [month]', summary: 'Depreciation for a period, fixed declining balance.' },
  DDB: { args: 'cost, salvage, life, period, [factor]', summary: 'Depreciation for a period, double declining balance.' },
  DISC: { args: 'settlement, maturity, pr, redemption, [basis]', summary: 'The discount rate for a security.' },
  DOLLARDE: { args: 'fractional_dollar, fraction', summary: 'Converts a fractional dollar price into a decimal price.' },
  DOLLARFR: { args: 'decimal_dollar, fraction', summary: 'Converts a decimal dollar price into a fractional price.' },
  EFFECT: { args: 'nominal_rate, npery', summary: 'The effective annual rate for a nominal rate and compounding frequency.' },
  FV: { args: 'rate, nper, pmt, [pv], [type]', summary: 'The future value of an investment with level payments.' },
  FVSCHEDULE: { args: 'principal, schedule', summary: 'Future value after applying a series of compound interest rates.' },
  INTRATE: { args: 'settlement, maturity, investment, redemption, [basis]', summary: 'The interest rate for a fully invested security.' },
  IPMT: { args: 'rate, per, nper, pv, [fv], [type]', summary: 'The interest part of one loan payment.' },
  ISPMT: { args: 'rate, per, nper, pv', summary: 'Interest for one period of a loan with even principal payments.' },
  NOMINAL: { args: 'effect_rate, npery', summary: 'The nominal annual rate for an effective rate and compounding frequency.' },
  NPER: { args: 'rate, pmt, pv, [fv], [type]', summary: 'How many periods an investment or loan runs.' },
  ACCRINT: { args: 'issue, first_interest, settlement, rate, par, frequency, [basis], [calc_method]', summary: 'Accrued interest for a security that pays periodic coupons.', limit: 'Settlement after first_interest is refused.' },
  ACCRINTM: { args: 'issue, settlement, rate, par, [basis]', summary: 'Accrued interest for a security that pays interest at maturity.' },
  DURATION: { args: 'settlement, maturity, coupon, yld, frequency, [basis]', summary: 'Macauley duration for a $100 par bond.' },
  MDURATION: { args: 'settlement, maturity, coupon, yld, frequency, [basis]', summary: 'Modified Macauley duration for a $100 par bond.' },
  PDURATION: { args: 'rate, pv, fv', summary: 'How many periods an investment needs to reach a future value.' },
  PMT: { args: 'rate, nper, pv, [fv], [type]', summary: 'The level payment on a loan.' },
  PPMT: { args: 'rate, per, nper, pv, [fv], [type]', summary: 'The principal part of one loan payment.' },
  PRICE: { args: 'settlement, maturity, rate, yld, redemption, frequency, [basis]', summary: 'The price per $100 face value of a coupon bond.' },
  PRICEDISC: { args: 'settlement, maturity, discount, redemption, [basis]', summary: 'The price of a discounted security per $100 face value.' },
  PRICEMAT: { args: 'settlement, maturity, issue, rate, yld, [basis]', summary: 'The price of a security that pays interest at maturity.' },
  PV: { args: 'rate, nper, pmt, [fv], [type]', summary: 'The present value of level payments.' },
  RECEIVED: { args: 'settlement, maturity, investment, discount, [basis]', summary: 'The amount received at maturity for a fully invested security.' },
  RRI: { args: 'nper, pv, fv', summary: 'An equivalent interest rate for growth from present to future value.' },
  SLN: { args: 'cost, salvage, life', summary: 'Straight-line depreciation for one period.' },
  SYD: { args: 'cost, salvage, life, per', summary: "Sum-of-years' digits depreciation for a period." },
  TBILLEQ: { args: 'settlement, maturity, discount', summary: 'The bond-equivalent yield for a Treasury bill.' },
  TBILLPRICE: { args: 'settlement, maturity, discount', summary: 'The price of a Treasury bill per $100 face value.' },
  TBILLYIELD: { args: 'settlement, maturity, pr', summary: 'The yield for a Treasury bill.' },
  VDB: { args: 'cost, salvage, life, start_period, end_period, [factor], [no_switch]', summary: 'Declining balance depreciation between any two points in time.' },
  YIELD: { args: 'settlement, maturity, rate, pr, redemption, frequency, [basis]', summary: 'The yield on a coupon bond.', limit: OWN_SEARCH },
  YIELDDISC: { args: 'settlement, maturity, pr, redemption, [basis]', summary: 'The annual yield for a discounted security.' },
  YIELDMAT: { args: 'settlement, maturity, issue, rate, pr, [basis]', summary: 'The annual yield of a security that pays interest at maturity.' },

  IRR: { args: 'values, [guess]', summary: 'The rate of return of cash flows at regular periods.', limit: OWN_SEARCH },
  MIRR: { args: 'values, finance_rate, reinvest_rate', summary: 'The rate of return when money is borrowed and reinvested at different rates.' },
  NPV: { args: 'rate, value1, [value2], ...', summary: 'The value today of future cash flows at regular periods.' },
  RATE: { args: 'nper, pmt, pv, [fv], [type], [guess]', summary: 'The interest rate per period of a loan or investment.', limit: OWN_SEARCH },
  XIRR: { args: 'values, dates, [guess]', summary: 'The rate of return of cash flows on given dates.', limit: OWN_SEARCH },
  XNPV: { args: 'rate, values, dates', summary: 'The value today of cash flows on given dates.' },
  // Logical
  AND: { args: 'logical1, [logical2], ...', summary: 'TRUE when every condition is true.' },
  IF: { args: 'logical_test, value_if_true, [value_if_false]', summary: 'One value when a condition is true, another when it is false.' },
  IFERROR: { args: 'value, value_if_error', summary: 'A fallback when a formula returns an error.' },
  IFNA: { args: 'value, value_if_na', summary: 'A fallback when a formula returns #N/A.' },
  IFS: { args: 'logical_test1, value_if_true1, ...', summary: 'The value for the first condition that is true.' },
  NOT: { args: 'logical', summary: 'Reverses TRUE and FALSE.' },
  OR: { args: 'logical1, [logical2], ...', summary: 'TRUE when any condition is true.' },
  SWITCH: { args: 'expression, value1, result1, ...', summary: 'The result paired with the first matching value, or a default.' },

  FALSE: { args: '', summary: 'The logical value FALSE.' },
  TRUE: { args: '', summary: 'The logical value TRUE.' },
  XOR: { args: 'logical1, [logical2], ...', summary: 'TRUE when an odd number of its conditions are true.' },
  // Statistical
  AVERAGE: { args: 'number1, [number2], ...', summary: 'The arithmetic mean.' },
  AVERAGEIF: { args: 'range, criteria, [average_range]', summary: 'The mean of the cells that meet one condition.', limit: SAME_SIZE },
  AVERAGEIFS: { args: 'average_range, criteria_range1, criteria1, ...', summary: 'The mean of the cells that meet every condition.' },
  COUNT: { args: 'value1, [value2], ...', summary: 'How many cells hold numbers.' },
  COUNTA: { args: 'value1, [value2], ...', summary: 'How many cells are not empty.' },
  COUNTBLANK: { args: 'range', summary: 'How many cells in a range are empty.' },
  COUNTIF: { args: 'range, criteria', summary: 'How many cells meet one condition.' },
  COUNTIFS: { args: 'criteria_range1, criteria1, ...', summary: 'How many rows meet every condition.' },
  MAX: { args: 'number1, [number2], ...', summary: 'The largest number.' },
  MAXIFS: { args: 'max_range, criteria_range1, criteria1, ...', summary: 'The largest number among cells that meet every condition.' },
  MIN: { args: 'number1, [number2], ...', summary: 'The smallest number.' },
  MINIFS: { args: 'min_range, criteria_range1, criteria1, ...', summary: 'The smallest number among cells that meet every condition.' },
  PERMUT: { args: 'number, number_chosen', summary: 'How many ways to choose items when order matters.' },
  PERMUTATIONA: { args: 'number, number_chosen', summary: 'How many ways to choose items, with repeats, when order matters.' },

  AVERAGEA: { args: 'value1, [value2], ...', summary: 'The average, counting text as 0 and TRUE as 1.' },
  LARGE: { args: 'array, k', summary: 'The k-th largest value.', limit: WHOLE_K },
  MEDIAN: { args: 'number1, [number2], ...', summary: 'The middle value.' },
  'MODE.SNGL': { args: 'number1, [number2], ...', summary: 'The value that appears most often.' },
  RANK: { args: 'number, ref, [order]', summary: 'The position of a number in a list of numbers.' },
  'RANK.EQ': { args: 'number, ref, [order]', summary: 'The position of a number in a list of numbers; equal numbers share a position.' },
  SMALL: { args: 'array, k', summary: 'The k-th smallest value.', limit: WHOLE_K },
  'STDEV.P': { args: 'number1, [number2], ...', summary: 'The standard deviation of a whole population.' },
  'STDEV.S': { args: 'number1, [number2], ...', summary: 'The standard deviation of a sample.' },
  'VAR.P': { args: 'number1, [number2], ...', summary: 'The variance of a whole population.' },
  'VAR.S': { args: 'number1, [number2], ...', summary: 'The variance of a sample.' },
  // Text
  CONCAT: { args: 'text1, [text2], ...', summary: 'Joins text from cells and ranges.' },
  FIND: { args: 'find_text, within_text, [start_num]', summary: 'Where one text starts inside another. Case matters.' },
  LEFT: { args: 'text, [num_chars]', summary: 'The first characters of a text.' },
  LEN: { args: 'text', summary: 'How many characters a text has.' },
  LOWER: { args: 'text', summary: 'Text in lower case.' },
  MID: { args: 'text, start_num, num_chars', summary: 'Characters from the middle of a text.' },
  RIGHT: { args: 'text, [num_chars]', summary: 'The last characters of a text.' },
  SEARCH: { args: 'find_text, within_text, [start_num]', summary: 'Where one text starts inside another. Case does not matter.' },
  SUBSTITUTE: { args: 'text, old_text, new_text, [instance_num]', summary: 'Replaces one piece of text with another.' },
  T: { args: 'value', summary: 'Returns the text when the value is text; otherwise empty text.' },
  TEXTAFTER: { args: 'text, delimiter, [instance_num], [match_mode], [match_end], [if_not_found]', summary: 'The text after a delimiter.' },
  TEXTBEFORE: { args: 'text, delimiter, [instance_num], [match_mode], [match_end], [if_not_found]', summary: 'The text before a delimiter.' },
  TEXTJOIN: { args: 'delimiter, ignore_empty, text1, ...', summary: 'Joins text with a separator between each piece.' },
  TEXT: { args: 'value, format_text', summary: 'Formats a number as text.', limit: 'Bounded codes: 0/#/./,/$/%, mixed 0/# trim, # ?/? fractions, and Y/M/D plus English mmm/dddd names; scientific and AM/PM are refused.' },
  TRIM: { args: 'text', summary: 'Removes extra spaces.' },
  UPPER: { args: 'text', summary: 'Text in upper case.' },

  CHAR: { args: 'number', summary: 'The character for a code number.', limit: 'Codes 1 to 127 only.' },
  CLEAN: { args: 'text', summary: 'Text with ASCII codes 0 through 31 removed.', limit: 'Unicode 127 and the C1 controls stay; Microsoft documents that CLEAN does not remove them.' },
  CODE: { args: 'text', summary: 'The code number of the first character.', limit: 'Characters with codes 1 to 127 only.' },
  DOLLAR: { args: 'number, [decimals]', summary: 'Currency text with a $ sign; negatives in parentheses.', limit: 'Always US $ and commas; not locale currency symbols.' },
  FIXED: { args: 'number, [decimals], [no_commas]', summary: 'Rounds a number and returns it as decimal text.' },
  NUMBERVALUE: { args: 'text, [decimal_separator], [group_separator]', summary: 'Turns locale-styled number text into a number.', limit: 'Omitted separators use a US/en profile (dot decimal, comma group).' },
  UNICHAR: { args: 'number', summary: 'The Unicode character for a code point.', limit: 'Surrogates return #N/A; 0 and numbers outside 1..1,114,111 return #VALUE!.' },
  UNICODE: { args: 'text', summary: 'The Unicode code point of the first character.' },
  CONCATENATE: { args: 'text1, [text2], ...', summary: 'Joins pieces of text into one.' },
  EXACT: { args: 'text1, text2', summary: 'TRUE when two pieces of text match exactly, capitals included.' },
  PROPER: { args: 'text', summary: 'Capitalizes the first letter of each word.' },
  REPLACE: { args: 'old_text, start_num, num_chars, new_text', summary: 'Swaps part of a text, by position, for new text.' },
  REPT: { args: 'text, number_times', summary: 'Repeats text a number of times.' },
  VALUE: { args: 'text', summary: 'Turns text that looks like a number into a number.', limit: 'Dates and currency symbols other than $ are refused.' },
  // Date and time
  DATE: { args: 'year, month, day', summary: 'A date from a year, a month and a day.' },
  DATEDIF: { args: 'start_date, end_date, unit', summary: 'Whole days, months or years between two dates.' },
  DATEVALUE: { args: 'date_text', summary: 'A date written as text, as a date.' },
  DAY: { args: 'serial_number', summary: 'The day of the month, 1 to 31.' },
  DAYS: { args: 'end_date, start_date', summary: 'Days between two dates.' },
  DAYS360: { args: 'start_date, end_date, [method]', summary: 'Days between two dates on a 360-day year.' },
  EDATE: { args: 'start_date, months', summary: 'The same day a number of months earlier or later.' },
  EOMONTH: { args: 'start_date, months', summary: 'The last day of a month, a number of months away.' },
  HOUR: { args: 'serial_number', summary: 'The hour of a time, 0 to 23.' },
  ISOWEEKNUM: { args: 'date', summary: 'The ISO week number of a date.' },
  MINUTE: { args: 'serial_number', summary: 'The minute of a time, 0 to 59.' },
  MONTH: { args: 'serial_number', summary: 'The month of a date, 1 to 12.' },
  NETWORKDAYS: { args: 'start_date, end_date, [holidays]', summary: 'Working days between two dates.' },
  'NETWORKDAYS.INTL': { args: 'start_date, end_date, [weekend], [holidays]', summary: 'Working days between two dates, with your own weekend.' },
  NOW: { args: '', summary: 'The current date and time. Changes on every calculation.' },
  SECOND: { args: 'serial_number', summary: 'The second of a time, 0 to 59.' },
  TIME: { args: 'hour, minute, second', summary: 'A time from hours, minutes and seconds.' },
  TIMEVALUE: { args: 'time_text', summary: 'A time written as text, as a time.' },
  TODAY: { args: '', summary: "Today's date. Changes each day." },
  WEEKDAY: { args: 'serial_number, [return_type]', summary: 'The day of the week as a number.' },
  WEEKNUM: { args: 'serial_number, [return_type]', summary: 'The week number of a date.' },
  WORKDAY: { args: 'start_date, days, [holidays]', summary: 'The date a number of working days away.' },
  'WORKDAY.INTL': { args: 'start_date, days, [weekend], [holidays]', summary: 'The date a number of working days away, with your own weekend.' },
  YEAR: { args: 'serial_number', summary: 'The year of a date.' },
  YEARFRAC: { args: 'start_date, end_date, [basis]', summary: 'The fraction of a year between two dates.' },

  // Lookup
  FILTER: { args: 'array, include, [if_empty]', summary: 'The rows or columns that meet a condition.', limit: ARRAY_LIMIT },
  INDEX: { args: 'array, row_num, [column_num], [area_num]', summary: 'The value at a row and column of a range.' },
  MATCH: { args: 'lookup_value, lookup_array, [match_type]', summary: 'The position of a value in a row or column.' },
  SORT: { args: 'array, [sort_index], [sort_order], [by_col]', summary: 'A range sorted by one of its columns or rows.', limit: ARRAY_LIMIT },
  UNIQUE: { args: 'array, [by_col], [exactly_once]', summary: 'The distinct rows or columns of a range.', limit: ARRAY_LIMIT },
  VLOOKUP: { args: 'lookup_value, table_array, col_index_num, [range_lookup]', summary: 'Finds a value in the first column and returns one from the same row.' },
  XLOOKUP: { args: 'lookup_value, lookup_array, return_array, [if_not_found], [match_mode], [search_mode]', summary: 'Finds a value in one range and returns the matching item from another.', limit: EXACT_ONLY },
  XMATCH: { args: 'lookup_value, lookup_array, [match_mode], [search_mode]', summary: 'The position of a value in a row or column.', limit: EXACT_ONLY },

  AREAS: { args: 'reference', summary: 'How many blocks of cells a reference names.', limit: 'Union references are not parsed, so a comma-separated list of areas cannot be entered.' },
  CHOOSE: { args: 'index_num, value1, [value2], ...', summary: 'Picks one of its values by position.', limit: 'The position must be a single value, not a range.' },
  CHOOSECOLS: { args: 'array, col_num1, [col_num2], ...', summary: 'Selected columns from an array, in the order you name.', limit: ARRAY_LIMIT },
  CHOOSEROWS: { args: 'array, row_num1, [row_num2], ...', summary: 'Selected rows from an array, in the order you name.', limit: ARRAY_LIMIT },
  ADDRESS: { args: 'row_num, column_num, [abs_num], [a1], [sheet_text]', summary: 'A cell address as text from row and column numbers.' },
  COLUMN: { args: '[reference]', summary: 'The column number of a reference, or of the formula cell when omitted.' },
  COLUMNS: { args: 'array', summary: 'How many columns a range has.' },
  DROP: { args: 'array, rows, [columns]', summary: 'An array with rows or columns removed from the start or end.', limit: ARRAY_LIMIT },
  EXPAND: { args: 'array, rows, [columns], [pad_with]', summary: 'Pads an array out to a larger size. Error pad_with values fill cells; rows/columns errors still fail.', limit: ARRAY_LIMIT },
  ROW: { args: '[reference]', summary: 'The row number of a reference, or of the formula cell when omitted.' },
  HLOOKUP: { args: 'lookup_value, table_array, row_index_num, [range_lookup]', summary: 'Finds a value in the top row of a table and returns the value below it.' },
  HSTACK: { args: 'array1, [array2], ...', summary: 'Arrays joined side by side into one wider array.', limit: ARRAY_LIMIT },
  OFFSET: { args: 'reference, rows, cols, [height], [width]', summary: 'A range a number of rows and columns away from a starting cell or range.', limit: 'The starting reference must be written in the formula; INDEX and CHOOSE results are not accepted.' },
  ROWS: { args: 'array', summary: 'How many rows a range has.' },
  TAKE: { args: 'array, rows, [columns]', summary: 'The first or last rows or columns of an array.', limit: ARRAY_LIMIT },
  TOCOL: { args: 'array, [ignore], [scan_by_column]', summary: 'An array flattened into one column.', limit: ARRAY_LIMIT },
  TOROW: { args: 'array, [ignore], [scan_by_column]', summary: 'An array flattened into one row.', limit: ARRAY_LIMIT },
  TRANSPOSE: { args: 'array', summary: 'Rows turned into columns, and columns into rows.', limit: ARRAY_LIMIT },
  VSTACK: { args: 'array1, [array2], ...', summary: 'Arrays stacked one under another into one taller array.', limit: ARRAY_LIMIT },
  // Information
  'ERROR.TYPE': { args: 'error_val', summary: 'The number that identifies an error value, or #N/A when there is no error.' },
  ISBLANK: { args: 'value', summary: 'TRUE when a cell is empty.' },
  ISERR: { args: 'value', summary: 'TRUE for any error except #N/A.' },
  ISERROR: { args: 'value', summary: 'TRUE for any error.' },
  ISEVEN: { args: 'number', summary: 'TRUE when a number is even.' },
  ISLOGICAL: { args: 'value', summary: 'TRUE for TRUE or FALSE.' },
  ISNA: { args: 'value', summary: 'TRUE for the #N/A error.' },
  ISNONTEXT: { args: 'value', summary: 'TRUE when a value is not text, including blank cells.' },
  ISNUMBER: { args: 'value', summary: 'TRUE for a number.' },
  ISODD: { args: 'number', summary: 'TRUE when a number is odd.' },
  ISTEXT: { args: 'value', summary: 'TRUE for text.' },
  N: { args: 'value', summary: 'Converts a value to a number: TRUE is 1, FALSE is 0, text is 0.' },
  NA: { args: '', summary: 'The #N/A error, meaning no value is available.' },
  TYPE: { args: 'value', summary: 'A number for the type of a value: 1 number, 2 text, 4 logical, 16 error, 64 array.' },
};

/** Catalog category ids -> the headings the reference shows, in display order. */
export const CATEGORY_LABELS: [id: string, label: string][] = [
  ['math-trigonometry', 'Math'],
  ['statistical', 'Statistics'],
  ['logical', 'Logic'],
  ['lookup-reference', 'Lookup'],
  ['text', 'Text'],
  ['date-time', 'Date and time'],
  ['financial', 'Financial'],
  ['information', 'Information'],
  ['engineering', 'Engineering'],
  ['database', 'Database'],
  ['compatibility', 'Compatibility'],
  ['cube', 'Cube'],
  ['web', 'Web'],
  ['add-in-automation', 'Add-in'],
];

/** "2 arguments", "1 to 3 arguments", "2 or more arguments". */
export function arityText(min: number, max: number | null): string {
  const plural = (n: number) => `${n} argument${n === 1 ? '' : 's'}`;
  if (max === null || max >= 254) return min === 0 ? 'Any number of arguments' : `${min} or more arguments`;
  if (min === max) return min === 0 ? 'No arguments' : plural(min);
  return `${min} to ${plural(max)}`;
}

export interface FunctionArgument {
  name: string;
  optional: boolean;
  /** The argument may be given again and again (a trailing `...` in the note). */
  repeat: boolean;
}

/** `'number1, [number2], ...'` -> number1 (required), number2 (optional, repeatable). */
export function parseArguments(args: string): FunctionArgument[] {
  const parts = args.split(',').map((part) => part.trim()).filter(Boolean);
  const repeat = parts.at(-1) === '...';
  const named = repeat ? parts.slice(0, -1) : parts;
  return named.map((part, index) => {
    const optional = part.startsWith('[') && part.endsWith(']');
    return { name: optional ? part.slice(1, -1) : part, optional, repeat: repeat && index === named.length - 1 };
  });
}
