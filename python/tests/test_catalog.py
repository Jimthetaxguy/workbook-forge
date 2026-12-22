import json
from pathlib import Path

from workbook_forge.catalog import (
    PERMISSIVE_LICENSES,
    function_status,
    implementation_patterns,
    inventory_metadata,
    list_functions,
    lookup_function,
)


def test_official_inventory_is_versioned_and_source_linked():
    metadata = inventory_metadata()
    assert metadata["profile"] == "excel-microsoft-365-desktop"
    assert metadata["refresh_required"] is True
    assert len(list_functions()) == 521
    assert lookup_function("xlookup")["category"] == "Lookup and reference"


def test_catalog_presence_is_not_evaluator_support():
    assert function_status("SUM", "python") == "conformance-tested"
    assert function_status("VLOOKUP", "rust") == "conformance-tested"
    assert function_status("TEXTJOIN", "python") == "conformance-tested"
    assert function_status("IFNA", "rust") == "conformance-tested"
    assert function_status("XMATCH", "python") == "conformance-tested"
    assert function_status("XLOOKUP", "rust") == "conformance-tested"
    assert function_status("CONCAT", "python") == "conformance-tested"
    assert function_status("COUNTBLANK", "rust") == "conformance-tested"
    assert function_status("MINIFS", "python") == "conformance-tested"
    assert function_status("MAXIFS", "rust") == "conformance-tested"
    assert function_status("TEXTBEFORE", "python") == "conformance-tested"
    assert function_status("TEXTAFTER", "rust") == "conformance-tested"
    assert function_status("ISNA", "python") == "conformance-tested"
    assert function_status("ISERR", "rust") == "conformance-tested"
    assert function_status("ISERROR", "python") == "conformance-tested"
    assert function_status("NA", "rust") == "conformance-tested"
    assert function_status("ARRAYTOTEXT", "rust") == "catalogued"
    assert function_status("TEXTSPLIT", "python") == "conformance-tested"
    assert function_status("TEXTSPLIT", "rust") == "conformance-tested"
    assert function_status("REGEXTEST", "python") == "conformance-tested"
    assert function_status("REGEXEXTRACT", "rust") == "conformance-tested"
    assert function_status("REGEXREPLACE", "python") == "conformance-tested"


def test_filter_glossary_records_bounded_implementation_and_sources():
    assert function_status("FILTER", "python") == "conformance-tested"
    assert function_status("FILTER", "rust") == "conformance-tested"
    spec = lookup_function("FILTER")["semantic_spec"]
    assert "ms-filter" in spec["source_refs"]
    assert "ms-array-formula-examples" in spec["source_refs"]
    assert "one column" in spec["semantics"]["shape_profile"]
    assert "blank and empty text" in spec["semantics"]["include_coercion_profile"]
    assert "array fallback shape are Workbook Forge profiles" in spec["semantics"]["empty_result_profile"]
    assert "100000 cells" in spec["semantics"]["allocation_profile"]
    assert "No direct Excel spot-checks" in spec["semantics"]["compatibility_limit"]


def test_conditional_aggregation_glossary_has_behavior_and_provenance():
    entry = lookup_function("countifs")
    assert function_status("COUNTIFS", "python") == "conformance-tested"
    assert function_status("AVERAGEIFS", "rust") == "conformance-tested"
    spec = entry["semantic_spec"]
    assert spec["returns"] == {"kind": "number", "shape": "scalar"}
    assert spec["semantics"]["criteria"]["text_comparison"] == "case-insensitive"
    assert spec["semantics"]["criteria"]["wildcards"]["~"] == "escapes *, ?, or ~"
    assert "ms-count-criteria" in spec["source_refs"]


def test_date_semantics_record_serial_zero_engine_profile():
    date = lookup_function("DATE")["semantic_spec"]
    assert "0 through 1899 are offset by 1900" in date["semantics"]["year_rules"]
    assert "serial 60" in date["semantics"]["serial_60"]
    assert lookup_function("DAY")["semantic_spec"]["semantics"]["serial_zero"] == (
        "Serial 0 is an engine profile, not an Excel observation. Both engines return DAY(0) as 0."
    )
    assert lookup_function("MONTH")["semantic_spec"]["semantics"]["serial_zero"] == (
        "Serial 0 is an engine profile, not an Excel observation. Both engines return MONTH(0) as 1."
    )
    assert lookup_function("YEAR")["semantic_spec"]["semantics"]["serial_zero"] == (
        "Serial 0 is an engine profile, not an Excel observation. Both engines return YEAR(0) as 1900."
    )


def test_ifs_and_switch_glossary_records_profile_choices():
    ifs = lookup_function("IFS")["semantic_spec"]
    switch = lookup_function("SWITCH")["semantic_spec"]
    assert ifs["arguments"][1]["empty_allowed"] is True
    assert "not specified by Microsoft" in ifs["semantics"]["evaluation_profile"]
    assert switch["arguments"][2]["empty_allowed"] is True
    assert switch["arguments"][-1]["empty_allowed"] is True
    assert "ASCII text compares without case" in switch["semantics"]["comparison_profile"]
    assert "non-ASCII text compares exactly" in switch["semantics"]["comparison_profile"]
    assert "not been spot-checked in Excel" in switch["semantics"]["evaluation_profile"]


def test_time_function_glossary_records_source_facts_and_profile_gaps():
    expected_sources = {
        "HOUR": "ms-hour",
        "MINUTE": "ms-minute",
        "SECOND": "ms-second",
        "TIME": "ms-time",
    }
    for name, source_id in expected_sources.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert source_id in entry["semantic_spec"]["source_refs"]

    hour = lookup_function("HOUR")["semantic_spec"]
    assert "0 through 23" in hour["semantics"]["result"]
    assert "not parsed here" in hour["semantics"]["text_time_parsing"]
    assert "not been spot-checked in Excel" in hour["semantics"]["whole_second_profile"]
    assert "unverified profile rule" in hour["semantics"]["serial_range"]

    minute = lookup_function("MINUTE")["semantic_spec"]
    second = lookup_function("SECOND")["semantic_spec"]
    assert "0 through 59" in minute["semantics"]["result"]
    assert "0 through 59" in second["semantics"]["result"]

    time = lookup_function("TIME")["semantic_spec"]
    assert time["semantics"]["component_range"].startswith("each coerced component")
    assert "wrap modulo one day" in time["semantics"]["overflow"]
    assert "not been spot-checked in Excel" in time["semantics"]["fractional_components"]


def test_week_function_glossary_records_selectors_and_date_profiles():
    expected_sources = {
        "WEEKDAY": "ms-weekday",
        "WEEKNUM": "ms-weeknum",
        "ISOWEEKNUM": "ms-isoweeknum",
    }
    for name, source_id in expected_sources.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert source_id in entry["semantic_spec"]["source_refs"]

    weekday = lookup_function("WEEKDAY")["semantic_spec"]
    assert weekday["semantics"]["valid_return_types"] == [1, 2, 3, 11, 12, 13, 14, 15, 16, 17]
    assert "before March 1, 1900" in weekday["semantics"]["historical_weekday"]
    assert "not been spot-checked in Excel" in weekday["semantics"]["return_type_fractional_profile"]
    assert "Serial 60" in weekday["semantics"]["serial_60"]

    weeknum = lookup_function("WEEKNUM")["semantic_spec"]
    assert weeknum["semantics"]["valid_return_types"] == [1, 2, 11, 12, 13, 14, 15, 16, 17, 21]
    assert "first Thursday" in weeknum["semantics"]["system_2"]
    assert "Serial 60" in weeknum["semantics"]["serial_60_and_1900_boundary"]

    iso = lookup_function("ISOWEEKNUM")["semantic_spec"]
    assert "first Thursday" in iso["semantics"]["week_rule"]
    assert "not been spot-checked in Excel" in iso["semantics"]["serial_60_and_1900_boundary"]


def test_business_day_glossary_records_source_facts_and_unverified_profiles():
    for name, source_id in {
        "WORKDAY": "ms-workday",
        "NETWORKDAYS": "ms-networkdays",
    }.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert source_id in entry["semantic_spec"]["source_refs"]

    workday = lookup_function("WORKDAY")["semantic_spec"]
    assert "truncation of noninteger days" in workday["semantics"]["offset"]
    assert "has not been spot-checked in Excel" in workday["semantics"]["zero_offset_profile"]
    assert "computed array such as an array constant of holiday serials" in workday["semantics"]["holidays"]
    assert "non-finite date expression returns #NUM!" in workday["semantics"]["nonfinite_date_profile"]
    assert "binary64 numeric domain" in workday["semantics"]["nonfinite_date_profile"]

    networkdays = lookup_function("NETWORKDAYS")["semantic_spec"]
    assert "inclusively" in networkdays["semantics"]["interval"]
    assert "does not specify reversed-range sign" in networkdays["semantics"]["reversed_range_profile"]
    assert "not been spot-checked in Excel" in networkdays["semantics"]["holiday_cells_profile"]
    assert "non-finite date expression returns #NUM!" in networkdays["semantics"]["nonfinite_date_profile"]


def test_custom_weekend_glossary_separates_documented_facts_and_profiles():
    for name, source_id in {
        "WORKDAY.INTL": "ms-workday-intl",
        "NETWORKDAYS.INTL": "ms-networkdays-intl",
    }.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["arity"] == {"min": 2, "max": 4}
        assert source_id in entry["semantic_spec"]["source_refs"]
        assert "not been spot-checked in Excel" in entry["semantic_spec"]["semantics"]["nonfinite_date_profile"]

    networkdays = lookup_function("NETWORKDAYS.INTL")["semantic_spec"]
    assert "1-7" in networkdays["semantics"]["weekend_codes"]
    assert "11-17" in networkdays["semantics"]["weekend_codes"]
    assert "negative counts" in networkdays["semantics"]["interval"]
    assert "all-one mask returns zero" in networkdays["semantics"]["weekend_mask"]
    assert "Microsoft does not specify" in networkdays["semantics"]["invalid_numeric_weekend_profile"]
    assert "does not specify this holiday case" in networkdays["semantics"]["holiday_range_profile"]
    assert "prose says 22" in networkdays["semantics"]["microsoft_example_note"]

    workday = lookup_function("WORKDAY.INTL")["semantic_spec"]
    assert "truncation of noninteger days" in workday["semantics"]["offset"]
    assert "all-one mask is invalid" in workday["semantics"]["weekend_mask"]
    assert "does not state its exact error code" in workday["semantics"]["all_weekend_error_profile"]
    assert "computed array such as an array constant of holiday serials" in workday["semantics"]["holidays"]


def test_support_catalog_points_to_checked_in_schema():
    schema = Path(__file__).parents[2] / "catalog" / "formula-support.schema.json"
    assert schema.is_file()


def test_open_source_pattern_catalog_enforces_license_and_provenance_policy():
    root = Path(__file__).parents[2]
    patterns = implementation_patterns()
    schema = json.loads((root / "catalog" / "open-source-patterns.schema.json").read_text())
    assert set(patterns["eligibility_policy"]["allowed_licenses"]) == PERMISSIVE_LICENSES
    assert set(schema["$defs"]["permissiveLicense"]["enum"]) == PERMISSIVE_LICENSES
    assert schema["properties"]["eligibility_policy"]["properties"]["code_copied"] == {"const": False}
    source_ids = {source["id"] for source in patterns["sources"]}
    assert len(source_ids) == len(patterns["sources"])
    for source in patterns["sources"]:
        assert source["licenses"]
        assert set(source["licenses"]) <= PERMISSIVE_LICENSES
        assert source["license_evidence_url"].startswith("https://")
    for pattern in patterns["patterns"]:
        assert set(pattern["source_refs"]) <= source_ids
        assert pattern["code_copied"] is False


def test_blank_and_conditional_extrema_glossary_records_edge_behavior():
    blank = lookup_function("COUNTBLANK")["semantic_spec"]
    assert "empty text" in blank["semantics"]["blank_values"]
    assert "zero" in blank["semantics"]["excluded_values"]

    minimum = lookup_function("MINIFS")["semantic_spec"]
    assert minimum["semantics"]["criteria_pair_limit"] == {
        "required_pairs": 1,
        "additional_pairs": 126,
        "total_pairs": 127,
        "maximum_arguments": 255,
    }
    assert minimum["semantics"]["no_numeric_matches"] == "returns 0"
    assert "ms-minifs" in minimum["source_refs"]


def test_text_delimiter_glossary_records_optional_argument_semantics():
    before = lookup_function("TEXTBEFORE")["semantic_spec"]
    after = lookup_function("TEXTAFTER")["semantic_spec"]
    assert before["arguments"][-1]["default"] == "#N/A"
    assert before["semantics"]["match_mode"]["default"] == 0
    assert before["semantics"]["instance_num"]["negative"] == "searches from the end"
    assert after["semantics"]["empty_delimiter"]["positive_instance"] == "returns the entire text"
    assert "ms-textbefore-textafter" in before["source_refs"]


def test_error_predicate_glossary_distinguishes_na_from_other_errors():
    isna = lookup_function("ISNA")["semantic_spec"]
    iserr = lookup_function("ISERR")["semantic_spec"]
    iserror = lookup_function("ISERROR")["semantic_spec"]
    na = lookup_function("NA")["semantic_spec"]
    assert isna["semantics"]["matches"] == "#N/A only"
    assert iserr["semantics"]["excludes"] == "#N/A"
    assert iserror["semantics"]["matches"] == "all supported Excel error values"
    assert na["returns"] == {"kind": "error", "shape": "scalar"}


def test_day_count_glossary_separates_documented_rules_from_profiles():
    days360 = lookup_function("DAYS360")
    yearfrac = lookup_function("YEARFRAC")
    for entry, source_id in [(days360, "ms-days360"), (yearfrac, "ms-yearfrac")]:
        assert function_status(entry["name"], "python") == "conformance-tested"
        assert function_status(entry["name"], "rust") == "conformance-tested"
        assert entry["implementation"]["arity"] == {"min": 2, "max": 3}
        assert source_id in entry["semantic_spec"]["source_refs"]

    days_semantics = days360["semantic_spec"]["semantics"]
    assert "negative day count" in days_semantics["direction"]
    assert "numeric text" in days_semantics["method_profile"]
    assert "blank cell" in days_semantics["method_profile"]
    assert "Formula errors propagate" in days_semantics["method_profile"]
    assert "not been spot-checked" in days_semantics["method_profile"]
    assert "truncated toward zero" in days_semantics["fractional_serial_profile"]

    year_semantics = yearfrac["semantic_spec"]["semantics"]
    assert year_semantics["basis_mapping"]["1"] == "Actual/Actual"
    assert "truncated to integers" in year_semantics["argument_truncation"]
    assert "does not specify this multi-year algorithm" in year_semantics["actual_actual_profile"]
    assert "does not specify the sign behavior" in year_semantics["signed_reverse_profile"]
    assert "may return an incorrect result" in year_semantics["february_warning"]


def test_scalar_math_glossary_separates_documented_rules_from_profiles():
    expected_arity = {
        "SQRT": (1, 1), "POWER": (2, 2), "EXP": (1, 1), "LN": (1, 1), "LOG": (1, 2),
        "LOG10": (1, 1), "PI": (0, 0), "SIGN": (1, 1),
        "SIN": (1, 1), "COS": (1, 1), "TAN": (1, 1), "ASIN": (1, 1), "ACOS": (1, 1),
        "ATAN": (1, 1), "SINH": (1, 1), "COSH": (1, 1), "TANH": (1, 1), "ASINH": (1, 1),
        "ACOSH": (1, 1), "ATANH": (1, 1), "COT": (1, 1), "CSC": (1, 1), "SEC": (1, 1),
        "ACOT": (1, 1), "COTH": (1, 1), "CSCH": (1, 1), "SECH": (1, 1), "ACOTH": (1, 1),
        "ATAN2": (2, 2), "DEGREES": (1, 1), "RADIANS": (1, 1),
        "CEILING": (2, 2), "FLOOR": (2, 2),
        "CEILING.MATH": (1, 3), "FLOOR.MATH": (1, 3), "MROUND": (2, 2), "TRUE": (0, 0),
        "FALSE": (0, 0), "XOR": (1, 254),
    }
    for name, (minimum, maximum) in expected_arity.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert entry["implementation"]["evidence_grade"] == "dual_engine"
        source_id = "ms-" + name.lower().replace(".", "-")
        assert source_id in entry["semantic_spec"]["source_refs"]
        assert "Microsoft documents" in entry["semantic_spec"]["semantics"]["documented_behavior"]

    for name in ("CEILING", "FLOOR", "CEILING.MATH", "FLOOR.MATH"):
        semantics = lookup_function(name)["semantic_spec"]["semantics"]
        assert "unverified Workbook Forge profile" in semantics["sign_profile"]
        assert "unverified Workbook Forge profile" in semantics["rounding_profile"]
    mround = lookup_function("MROUND")["semantic_spec"]["semantics"]
    assert "MROUND(6.05,0.1)=6.0 and MROUND(7.05,0.1)=7.1" in mround["documented_behavior"]
    assert "unverified Workbook Forge profile" in mround["rounding_profile"]
    power = lookup_function("POWER")["semantic_spec"]["semantics"]
    # POWER(0,0) and POWER(-8,1/3) were observed in Excel; ^ follows POWER
    # without its own observation, and the unobserved cases stay profiles.
    assert "returned #NUM! for POWER(0,0) and -1.9999999999999998 for POWER(-8,1/3)" in power["domain_profile"]
    assert "the ^ operator follows the same rule" in power["domain_profile"]
    assert "The ^ operator was not itself observed" in power["domain_profile"]
    assert "third-party reports say Excel returns #DIV/0! for POWER(0,-1)" in power["domain_profile"]
    assert "have not been checked in Excel" in power["domain_profile"]
    floor_math = lookup_function("FLOOR.MATH")["semantic_spec"]["semantics"]
    assert "By using 0 or a negative number as the Mode argument" in floor_math["documentation_conflict"]
    assert "using a non-zero Mode, which reverses rounding direction" in floor_math["documentation_conflict"]
    assert "follows the example" in floor_math["documentation_conflict"]
    ceiling_math = lookup_function("CEILING.MATH")["semantic_spec"]["semantics"]
    assert "(must be between -2.229E-308.and 9.99E+307.)" in ceiling_math["number_range_profile"]
    assert "does not apply that range" in ceiling_math["number_range_profile"]
    printed = {
        "SIN": "SIN(PI())=0.0",
        "COS": "COS(1.047)=0.5001711",
        "TAN": "TAN(0.785)=0.99920",
        "ASIN": "ASIN(-0.5)=-0.523598776",
        "ACOS": "ACOS(-0.5)=2.094395102",
        "ATAN": "ATAN(1)=0.785398163",
        "ATAN2": "ATAN2(1, 1)=0.785398163",
        "SINH": "2.868*SINH(0.0342*1.03)=0.1010491",
        "COSH": "COSH(4)=27.308233",
        "TANH": "TANH(-2)=-0.964028",
        "ASINH": "ASINH(-2.5)=-1.647231146",
        "ACOSH": "ACOSH(1)=0",
        "ATANH": "ATANH(0.76159416)=1.00000001",
        "COT": "COT(30)=-0.156",
        "CSC": "CSC(15)=1.538",
        "SEC": "SEC(45)=1.90359",
        "ACOT": "ACOT(2)=0.4636",
        "COTH": "COTH(2)=1.037",
        "CSCH": "CSCH(1.5)=0.4696",
        "SECH": "SECH(45)=5.73E-20",
        "ACOTH": "ACOTH(6)=0.168",
        "DEGREES": "DEGREES(PI())=180",
        "RADIANS": "RADIANS(270)=4.712389",
    }
    for name, snippet in printed.items():
        assert snippet in lookup_function(name)["semantic_spec"]["semantics"]["documented_behavior"]
    for name in ("ASIN", "ACOS"):
        domain = lookup_function(name)["semantic_spec"]["semantics"]["domain_profile"]
        assert "must be from -1 to 1" in domain
        assert "does not name the error" in domain
    acosh_domain = lookup_function("ACOSH")["semantic_spec"]["semantics"]["domain_profile"]
    assert "greater than or equal to 1" in acosh_domain
    assert "does not name the error" in acosh_domain
    atanh_domain = lookup_function("ATANH")["semantic_spec"]["semantics"]["domain_profile"]
    assert "excluding the endpoints" in atanh_domain
    assert "does not name the error" in atanh_domain
    for name in ("COT", "CSC", "SEC", "COTH", "CSCH", "SECH"):
        magnitude = lookup_function(name)["semantic_spec"]["semantics"]["magnitude_profile"]
        assert "2^27" in magnitude
    assert "#DIV/0!" in lookup_function("COT")["semantic_spec"]["semantics"]["documented_behavior"]
    acoth_domain = lookup_function("ACOTH")["semantic_spec"]["semantics"]["domain_profile"]
    assert "greater than 1" in acoth_domain
    assert "#NUM!" in acoth_domain
    atan2 = lookup_function("ATAN2")["semantic_spec"]["semantics"]
    assert "#DIV/0!" in atan2["documented_behavior"]
    assert "x_num, then y_num" in atan2["argument_order"]
    xor = lookup_function("XOR")["semantic_spec"]["semantics"]
    assert "odd number" in xor["definition"]
    assert "unverified Workbook Forge profiles" in xor["coercion_profile"]


def test_range_statistics_glossary_separates_documented_rules_from_profiles():
    expected_arity = {
        "PRODUCT": (1, 255), "SUMSQ": (1, 255), "SUMPRODUCT": (1, 255), "MEDIAN": (1, 255),
        "LARGE": (2, 2), "SMALL": (2, 2), "RANK.EQ": (2, 3), "RANK": (2, 3),
        "STDEV.S": (1, 254), "STDEV.P": (1, 254), "VAR.S": (1, 254), "VAR.P": (1, 254),
        "AVERAGEA": (1, 255), "MODE.SNGL": (1, 254),
    }
    for name, (minimum, maximum) in expected_arity.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert entry["implementation"]["evidence_grade"] == "dual_engine"
        source_id = "ms-" + name.lower().replace(".", "-")
        assert source_id in entry["semantic_spec"]["source_refs"]
        semantics = entry["semantic_spec"]["semantics"]
        assert "Microsoft documents" in semantics["documented_behavior"]
        assert semantics["compatibility_limit"] == "No behaviour of this function has been spot-checked in Excel."

    # Microsoft says error values in a reference are ignored; this evaluator
    # returns them, and the spec must say so instead of claiming Excel parity.
    for name in ("SUMSQ", "STDEV.S", "STDEV.P", "VAR.S", "VAR.P"):
        semantics = lookup_function(name)["semantic_spec"]["semantics"]
        assert "error values are ignored" in semantics["documented_behavior"]
        assert "Workbook Forge propagates them" in semantics["error_profile"]
        assert "unverified Workbook Forge profile" in semantics["error_profile"]
    for name in ("LARGE", "SMALL"):
        semantics = lookup_function(name)["semantic_spec"]["semantics"]
        assert "not a whole number returns #NUM!" in semantics["position_profile"]
    assert "appears first" in lookup_function("MODE.SNGL")["semantic_spec"]["semantics"]["tie_profile"]
    averagea = lookup_function("AVERAGEA")["semantic_spec"]["semantics"]
    assert "would be 7" in averagea["documentation_conflict"]
    assert "follows the example" in averagea["documentation_conflict"]
    sumproduct = lookup_function("SUMPRODUCT")["semantic_spec"]["semantics"]
    assert "not used as fixture values" in sumproduct["documented_behavior"]
    assert lookup_function("RANK")["implementation"]["category"] == "compatibility"
    for name in ("RANK.EQ", "RANK"):
        ref_profile = lookup_function(name)["semantic_spec"]["semantics"]["ref_profile"]
        assert "An error value given as ref itself, such as NA() or #N/A, is also returned" in ref_profile
        assert "unverified Workbook Forge profile" in ref_profile
    rank_ref = lookup_function("RANK")["semantic_spec"]["semantics"]["ref_profile"]
    assert '"A reference to a list of numbers."' in rank_ref
    assert "departs from that sentence" in rank_ref


def test_core_text_lookup_semantic_spec_backfill_records_contracts_and_profiles():
    expected = {
        "ABS": (1, 1, "ms-abs"),
        "SUM": (1, 255, "ms-sum"),
        "LEFT": (1, 2, "ms-left"),
        "RIGHT": (1, 2, "ms-right"),
        "MID": (3, 3, "ms-mid"),
        "FIND": (2, 3, "ms-find"),
        "SEARCH": (2, 3, "ms-search"),
        "SUBSTITUTE": (3, 4, "ms-substitute"),
        "TEXTJOIN": (3, 254, "ms-textjoin"),
        "LEN": (1, 1, "ms-len"),
        "UPPER": (1, 1, "ms-upper"),
        "LOWER": (1, 1, "ms-lower"),
        "TRIM": (1, 1, "ms-trim"),
        "INDEX": (2, 4, "ms-index"),
        "MATCH": (2, 3, "ms-match"),
        "VLOOKUP": (3, 4, "ms-vlookup"),
        "XLOOKUP": (3, 6, "ms-xlookup"),
        "XMATCH": (2, 4, "ms-xmatch"),
    }
    for name, (minimum, maximum, source_id) in expected.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert source_id in entry["semantic_spec"]["source_refs"]
        semantics = entry["semantic_spec"]["semantics"]
        assert "Microsoft" in json.dumps(semantics)
        assert any("profile" in key or "Profile" in str(value) or "unverified" in str(value) or "not been" in str(value)
                   for key, value in semantics.items())

    assert "selected_reference_profile" in lookup_function("SUM")["semantic_spec"]["semantics"]
    assert "implemented_subset" in lookup_function("XLOOKUP")["semantic_spec"]["semantics"]
    assert "approximate" in lookup_function("XLOOKUP")["semantic_spec"]["semantics"]["implemented_subset"].lower()
    assert "error_profile" in lookup_function("VLOOKUP")["semantic_spec"]["semantics"]
    assert "delimiter_profile" in lookup_function("TEXTJOIN")["semantic_spec"]["semantics"]


def test_remaining_implemented_functions_have_semantic_specs_with_profiles():
    expected = {
        "AND": (1, 255, "ms-and"),
        "OR": (1, 255, "ms-or"),
        "NOT": (1, 1, "ms-not"),
        "COUNT": (1, 255, "ms-count"),
        "COUNTA": (1, 255, "ms-counta"),
        "MIN": (1, 255, "ms-min"),
        "MAX": (1, 255, "ms-max"),
        "ISBLANK": (1, 1, "ms-is-functions"),
        "ISLOGICAL": (1, 1, "ms-is-functions"),
        "ISNUMBER": (1, 1, "ms-is-functions"),
        "ISTEXT": (1, 1, "ms-is-functions"),
        "DATEDIF": (3, 3, "ms-datedif"),
        "DATEVALUE": (1, 1, "ms-datevalue"),
        "TIMEVALUE": (1, 1, "ms-timevalue"),
        "NOW": (0, 0, "ms-now"),
        "TODAY": (0, 0, "ms-today"),
        "RAND": (0, 0, "ms-rand"),
        "RANDBETWEEN": (2, 2, "ms-randbetween"),
        "RANDARRAY": (0, 5, "ms-randarray"),
    }
    for name, (minimum, maximum, source_id) in expected.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert entry["semantic_spec"] is not None
        assert source_id in entry["semantic_spec"]["source_refs"]
        semantics = entry["semantic_spec"]["semantics"]
        blob = json.dumps(semantics)
        assert "profile" in blob.lower() or "unverified" in blob.lower() or "not been" in blob.lower()

    assert "md_profile" in lookup_function("DATEDIF")["semantic_spec"]["semantics"]
    assert "pass_context_profile" in lookup_function("NOW")["semantic_spec"]["semantics"]
    assert "spill_profile" in lookup_function("RANDARRAY")["semantic_spec"]["semantics"]
    assert "older gap" in lookup_function("MIN")["semantic_spec"]["semantics"]["value_profile"]


def test_text_and_lookup_glossary_separates_documented_rules_from_profiles():
    expected_arity = {
        "CONCATENATE": (1, 255), "EXACT": (2, 2), "PROPER": (1, 1), "REPT": (2, 2),
        "REPLACE": (4, 4), "VALUE": (1, 1), "CHAR": (1, 1), "CLEAN": (1, 1),
        "CODE": (1, 1), "UNICHAR": (1, 1), "UNICODE": (1, 1),
        "CHOOSE": (2, 255), "HLOOKUP": (3, 4), "ROWS": (1, 1), "COLUMNS": (1, 1),
        "AREAS": (1, 1), "OFFSET": (3, 5),
    }
    for name, (minimum, maximum) in expected_arity.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert entry["implementation"]["evidence_grade"] == "dual_engine"
        assert "ms-" + name.lower() in entry["semantic_spec"]["source_refs"]
        semantics = entry["semantic_spec"]["semantics"]
        assert "Microsoft documents" in semantics["documented_behavior"]
        assert semantics["compatibility_limit"] == "No behaviour of this function has been spot-checked in Excel."

    # Where the evaluator refuses or departs from the page, the spec says so.
    concatenate = lookup_function("CONCATENATE")["semantic_spec"]["semantics"]
    assert "Hauser, Andreas" in concatenate["documentation_conflict"]
    for name in ("CHAR", "CODE"):
        semantics = lookup_function(name)["semantic_spec"]["semantics"]
        assert "refuses" in semantics["code_profile"]
        assert "Excel returns a" in semantics["code_profile"]
    clean = lookup_function("CLEAN")["semantic_spec"]["semantics"]
    assert "0 through 31" in clean["documented_behavior"]
    assert "127" in clean["code_profile"]
    unichar = lookup_function("UNICHAR")["semantic_spec"]["semantics"]
    assert "Surrogates return #N/A" in unichar["code_profile"]
    unicode_spec = lookup_function("UNICODE")["semantic_spec"]["semantics"]
    assert "Empty text" in unicode_spec["code_profile"]
    value = lookup_function("VALUE")["semantic_spec"]["semantics"]
    assert "regional settings" in value["number_text_profile"]
    assert "refused with #VALUE! rather than guessed" in value["number_text_profile"]
    assert "DATEVALUE and TIMEVALUE" in value["date_time_text_profile"]
    hlookup = lookup_function("HLOOKUP")["semantic_spec"]["semantics"]
    assert "not asserted as Excel results" in hlookup["approximate_profile"]
    assert "unverified Workbook Forge profiles" in hlookup["comparison_profile"]
    choose = lookup_function("CHOOSE")["semantic_spec"]["semantics"]
    assert "evaluates only the selected value" in choose["evaluation_profile"]
    assert "not supported by the formula parser" in choose["reference_profile"]
    assert "SUM(A2:CHOOSE(2,A3,A4,A5))=80, is refused and has no fixture" in choose["reference_profile"]
    for name in ("ROWS", "COLUMNS"):
        semantics = lookup_function(name)["semantic_spec"]["semantics"]
        assert "without reading its cells" in semantics["reference_profile"]
    areas = lookup_function("AREAS")["semantic_spec"]["semantics"]
    assert "AREAS((B2:D4,E5,F6:I9)) is 3" in areas["reference_profile"]
    assert "only as the whole argument of AREAS" in areas["reference_profile"]
    assert "AREAS(B2:D4 B2) is 1" in areas["reference_profile"]
    offset = lookup_function("OFFSET")["semantic_spec"]["semantics"]
    assert "must be a cell or range written in the formula" in offset["reference_profile"]
    assert "not treated as volatile" in offset["volatility_profile"]


def test_math_engineering_glossary_separates_documented_rules_from_profiles():
    expected_arity = {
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
    printed = {
        "SQRTPI": "SQRTPI(1)=1.772454",
        "ARABIC": "ARABIC(\"LVII\")=57",
        "ROMAN": "ROMAN(499,0..4)=CDXCIX",
        "MULTINOMIAL": "MULTINOMIAL(2,3,4)=1260",
        "SERIESSUM": "0.707103",
        "SUMX2MY2": "-55",
        "SUMX2PY2": "521",
        "SUMXMY2": "79",
        "DELTA": "DELTA(5,5)=1",
        "GESTEP": "GESTEP(5,4)=1",
    }
    for name, (minimum, maximum) in expected_arity.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert entry["implementation"]["evidence_grade"] == "dual_engine"
        source_id = "ms-" + name.lower().replace(".", "-")
        assert source_id in entry["semantic_spec"]["source_refs"]
        semantics = entry["semantic_spec"]["semantics"]
        assert "Microsoft documents" in semantics["documented_behavior"]
        assert printed[name] in semantics["documented_behavior"]
    assert "360/frequency" in lookup_function("ACCRINT")["semantic_spec"]["semantics"][
        "basis2_denominator_profile"
    ]
    assert "first_interest" in lookup_function("ACCRINT")["semantic_spec"]["semantics"][
        "first_interest_anchor_profile"
    ]
    assert "skips error cells" in lookup_function("SUBTOTAL")["semantic_spec"]["semantics"][
        "count_error_cells_profile"
    ]


def test_stat_dist_erf_glossary_separates_documented_rules_from_profiles():
    expected_arity = {
        "ERF": (1, 2),
        "ERF.PRECISE": (1, 1),
        "ERFC": (1, 1),
        "ERFC.PRECISE": (1, 1),
        "NORM.DIST": (4, 4),
        "NORM.INV": (3, 3),
        "NORM.S.DIST": (2, 2),
        "NORM.S.INV": (1, 1),
        "STANDARDIZE": (3, 3),
        "GAMMA": (1, 1),
        "GAMMALN": (1, 1),
        "GAMMA.DIST": (4, 4),
        "BINOM.DIST": (4, 4),
        "POISSON.DIST": (3, 3),
        "CHISQ.DIST.RT": (2, 2),
        "CONFIDENCE.NORM": (3, 3),
        "CONFIDENCE.T": (3, 3),
        "WEIBULL.DIST": (4, 4),
        "EXPON.DIST": (3, 3),
        "T.DIST": (3, 3),
        "F.DIST": (4, 4),
        "BETA.DIST": (4, 6),
    }
    printed = {
        "ERF": "ERF(0.745)=0.70792892",
        "ERF.PRECISE": "ERF.PRECISE(0.745)=0.70792892",
        "ERFC": "ERFC(1)=0.15729921",
        "ERFC.PRECISE": "ERFC.PRECISE(1)=0.15729921",
        "NORM.DIST": "NORM.DIST(42,40,1.5,TRUE)=0.9087888",
        "NORM.INV": "NORM.INV(0.908789,40,1.5)=42.000002",
        "NORM.S.DIST": "NORM.S.DIST(1.333333,TRUE)=0.908788726",
        "NORM.S.INV": "NORM.S.INV(0.908789)=1.3333347",
        "STANDARDIZE": "STANDARDIZE(42,40,1.5)=1.33333333",
        "GAMMA": "GAMMA(2.5)=1.329",
        "GAMMALN": "GAMMALN(4)=1.7917595",
        "GAMMA.DIST": "GAMMA.DIST(10.00001131,9,2,FALSE)=0.032639",
        "BINOM.DIST": "BINOM.DIST(6,10,0.5,FALSE)=0.2050781",
        "POISSON.DIST": "POISSON.DIST(2,5,FALSE)=0.084224",
        "CHISQ.DIST.RT": "CHISQ.DIST.RT(18.307,10)=0.0500006",
        "CONFIDENCE.NORM": "CONFIDENCE.NORM(0.05,2.5,50)=0.692951912",
        "CONFIDENCE.T": "CONFIDENCE.T(0.05,1,50)=0.284196855",
        "WEIBULL.DIST": "WEIBULL.DIST(105,20,100,TRUE)=0.92958139",
        "EXPON.DIST": "EXPON.DIST(0.2,10,TRUE)=0.86466472",
        "T.DIST": "T.DIST(60,1,TRUE)=0.99469533",
        "F.DIST": "F.DIST returns the F density or CDF",
        "BETA.DIST": "BETA.DIST returns the beta density or CDF",
    }
    for name, (minimum, maximum) in expected_arity.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert entry["implementation"]["evidence_grade"] == "dual_engine"
        assert "ms-" + name.lower().replace(".", "-") in entry["semantic_spec"]["source_refs"]
        semantics = entry["semantic_spec"]["semantics"]
        assert "Microsoft documents" in semantics["documented_behavior"]
        assert printed[name] in semantics["documented_behavior"]
        assert "numeric_kernel_profile" in semantics


def test_complex_convert_glossary_separates_documented_rules_from_profiles():
    expected_arity = {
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
        "CONVERT": (3, 3),
    }
    printed = {
        "COMPLEX": "COMPLEX(3,4)=3+4i",
        "IMABS": "IMABS(\"5+12i\")=13",
        "IMAGINARY": "IMAGINARY(\"3+4i\")=4",
        "IMARGUMENT": "IMARGUMENT",
        "IMCONJUGATE": "IMCONJUGATE",
        "IMCOS": "IMCOS(\"1+i\")=0.833730025131149-0.988897705762865i",
        "IMCOSH": "IMCOSH",
        "IMCOT": "IMCOT",
        "IMCSC": "IMCSC",
        "IMCSCH": "IMCSCH",
        "IMDIV": "IMDIV(\"-238+240i\",\"10+24i\")=5+12i",
        "IMEXP": "IMEXP(\"1+i\")=1.46869393991589+2.28735528717884i",
        "IMLN": "IMLN(\"3+4i\")=1.6094379124341+0.927295218001612i",
        "IMLOG10": "IMLOG10",
        "IMLOG2": "IMLOG2",
        "IMPOWER": "IMPOWER(\"2+3i\",3)=-46+9.00000000000001i",
        "IMPRODUCT": "IMPRODUCT",
        "IMREAL": "IMREAL(\"6-9i\")=6",
        "IMSEC": "IMSEC",
        "IMSECH": "IMSECH",
        "IMSIN": "IMSIN(\"4+3i\")=-7.61923172032141-6.548120040911i",
        "IMSINH": "IMSINH",
        "IMSQRT": "IMSQRT(\"1+i\")=1.09868411346781+0.455089860562227i",
        "IMSUB": "IMSUB(\"13+4i\",\"5+3i\")=8+i",
        "IMSUM": "IMSUM(\"3+6i\",\"5-2i\")=8+4i",
        "IMTAN": "IMTAN",
        "CONVERT": "CONVERT(68,\"F\",\"C\")=20",
    }
    for name, (minimum, maximum) in expected_arity.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert entry["implementation"]["evidence_grade"] == "dual_engine"
        assert "ms-" + name.lower() in entry["semantic_spec"]["source_refs"]
        semantics = entry["semantic_spec"]["semantics"]
        assert "Microsoft documents" in semantics["documented_behavior"]
        assert printed[name] in semantics["documented_behavior"]
        if name.startswith("IM") or name == "COMPLEX":
            assert "complex_text_profile" in semantics
        if name == "CONVERT":
            assert "unit_ratio_profile" in semantics


def test_coupon_bond_and_subtotal_glossary_separates_documented_rules_from_profiles():
    expected_arity = {
        "PRICE": (6, 7),
        "YIELD": (6, 7),
        "DURATION": (5, 6),
        "MDURATION": (5, 6),
        "ACCRINTM": (4, 5),
        "ACCRINT": (6, 8),
        "SUBTOTAL": (2, 255),
        "AGGREGATE": (3, 255),
    }
    printed = {
        "PRICE": "94.63",
        "YIELD": "6.5%",
        "DURATION": "10.9191453",
        "MDURATION": "5.736",
        "ACCRINTM": "20.54794521",
        "ACCRINT": "16.666667",
        "SUBTOTAL": "SUBTOTAL(9,A2:A5)=303",
        "AGGREGATE": "AGGREGATE(4,6,A1:A11)=96",
    }
    for name, (minimum, maximum) in expected_arity.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert entry["implementation"]["evidence_grade"] == "dual_engine"
        assert "ms-" + name.lower() in entry["semantic_spec"]["source_refs"]
        semantics = entry["semantic_spec"]["semantics"]
        assert "Microsoft documents" in semantics["documented_behavior"]
        assert semantics["compatibility_limit"] == (
            "No behaviour of this function has been spot-checked in Excel."
        )
        assert printed[name] in semantics["documented_behavior"]
    assert "Settlement after first_interest" in lookup_function("ACCRINT")[
        "semantic_spec"
    ]["semantics"]["settlement_limit_profile"]
    assert "101-111" in lookup_function("SUBTOTAL")["semantic_spec"]["semantics"][
        "hidden_row_profile"
    ]
    assert "16-19" in lookup_function("AGGREGATE")["semantic_spec"]["semantics"][
        "supported_subset_profile"
    ]


def test_discount_maturity_glossary_separates_documented_rules_from_profiles():
    expected_arity = {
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
    printed = {
        "TBILLPRICE": "TBILLPRICE with settlement 3/31/2008, maturity 6/1/2008 and discount 9% = 98.45",
        "TBILLYIELD": "pr 98.45 = 0.0914",
        "TBILLEQ": "discount 9.14% = 0.09415",
        "DISC": "0.001038",
        "INTRATE": "basis 2 = 0.05768",
        "RECEIVED": "1014584.65",
        "PRICEDISC": "basis 2 = 99.80",
        "YIELDDISC": "basis 2 = 0.052823",
        "PRICEMAT": "basis 0 = 99.98",
        "YIELDMAT": "basis 0 = 0.060954",
    }
    for name, (minimum, maximum) in expected_arity.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["category"] == "financial"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert entry["implementation"]["evidence_grade"] == "dual_engine"
        assert "ms-" + name.lower() in entry["semantic_spec"]["source_refs"]
        semantics = entry["semantic_spec"]["semantics"]
        assert "Microsoft documents" in semantics["documented_behavior"]
        assert semantics["compatibility_limit"] == (
            "No behaviour of this function has been spot-checked in Excel."
        )
        assert printed[name] in semantics["documented_behavior"]
    assert "DSM > 182" in lookup_function("TBILLEQ")["semantic_spec"]["semantics"][
        "long_bill_profile"
    ]
    assert "1/1/2038" in lookup_function("DISC")["semantic_spec"]["semantics"][
        "documented_behavior"
    ]
    assert "DaysInYear(issue, settlement)" in lookup_function("PRICEMAT")[
        "semantic_spec"
    ]["semantics"]["equation"]


def test_simple_financial_leftovers_glossary_separates_documented_rules_from_profiles():
    expected_arity = {
        "EFFECT": (2, 2),
        "NOMINAL": (2, 2),
        "RRI": (3, 3),
        "PDURATION": (3, 3),
        "FVSCHEDULE": (2, 2),
        "DOLLARDE": (2, 2),
        "DOLLARFR": (2, 2),
        "ISPMT": (4, 4),
    }
    printed = {
        "EFFECT": "EFFECT(0.0525,4)=0.0535427",
        "NOMINAL": "NOMINAL(0.053543,4)=0.05250032",
        "RRI": "RRI(96,10000,11000)=0.0009933",
        "PDURATION": "PDURATION(2.5%,2000,2200)=3.86",
        "FVSCHEDULE": "FVSCHEDULE(1,{0.09,0.11,0.1})=1.3309",
        "DOLLARDE": "DOLLARDE(1.02,16)=1.125",
        "DOLLARFR": "DOLLARFR(1.125,16)=1.02",
    }
    for name, (minimum, maximum) in expected_arity.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["category"] == "financial"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert entry["implementation"]["evidence_grade"] == "dual_engine"
        assert "ms-" + name.lower() in entry["semantic_spec"]["source_refs"]
        semantics = entry["semantic_spec"]["semantics"]
        assert "Microsoft documents" in semantics["documented_behavior"]
        assert semantics["compatibility_limit"] == (
            "No behaviour of this function has been spot-checked in Excel."
        )
        if name in printed:
            assert printed[name] in semantics["documented_behavior"]
    assert "counts each period beginning with zero" in lookup_function("ISPMT")[
        "semantic_spec"
    ]["semantics"]["documented_behavior"]
    assert "blank cells" in lookup_function("FVSCHEDULE")["semantic_spec"]["semantics"][
        "documented_behavior"
    ]


def test_cash_flow_glossary_separates_documented_rules_from_profiles():
    expected_arity = {
        "NPV": (2, 255), "IRR": (1, 2), "XNPV": (3, 3), "XIRR": (2, 3), "RATE": (3, 6), "MIRR": (3, 3),
    }
    for name, (minimum, maximum) in expected_arity.items():
        entry = lookup_function(name)
        assert function_status(name, "python") == "conformance-tested"
        assert function_status(name, "rust") == "conformance-tested"
        assert entry["implementation"]["category"] == "financial"
        assert entry["implementation"]["arity"] == {"min": minimum, "max": maximum}
        assert entry["implementation"]["evidence_grade"] == "dual_engine"
        assert "ms-" + name.lower() in entry["semantic_spec"]["source_refs"]
        semantics = entry["semantic_spec"]["semantics"]
        assert "Microsoft documents" in semantics["documented_behavior"]
        if name == "RATE":
            # One RATE result was observed in Excel for Mac 16.118 on 2026-12-20.
            assert semantics["compatibility_limit"].startswith("One result has been checked in Excel")
            assert "excel-mac-16118-receipts-2026-12-20" in entry["semantic_spec"]["source_refs"]
        else:
            assert semantics["compatibility_limit"] == "No behaviour of this function has been spot-checked in Excel."

    # Microsoft names an accuracy and a number of tries, not a technique. The
    # specs say which technique Workbook Forge chose and that it is a profile.
    limits = {"IRR": ("0.0000001 (0.00001 percent)", "20"), "XIRR": ("0.00000001 (0.000001 percent)", "100"),
              "RATE": ("0.0000001", "20")}
    for name, (tolerance, tries) in limits.items():
        iteration = lookup_function(name)["semantic_spec"]["semantics"]["iteration_profile"]
        assert "Excel's internal method is not known" in iteration
        assert "Newton's method on the rate" in iteration
        assert f"by no more than {tolerance}" in iteration
        assert f"After {tries} tries" in iteration
        assert "halfway to -100 percent" in iteration

    # Where the evaluator departs from the page, the spec says so.
    npv = lookup_function("NPV")["semantic_spec"]["semantics"]
    assert "Microsoft's page says error values in an array or reference are ignored" in npv["error_profile"]
    assert "text that cannot be translated into numbers are ignored." in npv["value_profile"]
    assert "departs from it as written" in npv["value_profile"]
    irr = lookup_function("IRR")["semantic_spec"]["semantics"]
    assert "without naming the error, so #NUM! is an unverified Workbook Forge profile" in irr["sign_profile"]
    xirr = lookup_function("XIRR")["semantic_spec"]["semantics"]
    assert "0.373362535" in xirr["documented_behavior"]
    assert "0.3733625335" in xirr["documentation_note"]
    xnpv = lookup_function("XNPV")["semantic_spec"]["semantics"]
    assert "does not enforce it" in xnpv["sign_profile"]
    assert "All other dates must be later than this date" in xnpv["same_day_profile"]
    assert "departs from the sentence as written" in xnpv["same_day_profile"]
    assert "has not been checked" in xnpv["rate_profile"]
    for name in ("XNPV", "XIRR"):
        schedule = lookup_function(name)["semantic_spec"]["semantics"]["schedule_profile"]
        assert "neither skipped nor read as zero" in schedule
    rate = lookup_function("RATE")["semantic_spec"]["semantics"]
    assert "including guess, returns #VALUE!" in rate["argument_profile"]
    assert "settles within 0.0000001 of -100 percent therefore returns #NUM!" in rate["iteration_profile"]
    assert "a second, safeguarded search runs with its own 20 tries" in rate["iteration_profile"]
    mirr = lookup_function("MIRR")["semantic_spec"]["semantics"]
    assert "shows the formula as an image" in mirr["equation"]
