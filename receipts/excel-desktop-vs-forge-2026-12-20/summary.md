# Excel Desktop vs Workbook Forge

- Excel: 16.118 (16.118.26121439) (calculation version 191029)
- OS: macOS 27.2 (arm64)
- Date (UTC): 2026-12-20
- Forge: 0.2.0 at `572c07e1f198`, engines python, rust
- Harness: `excel_forge_compare_v1` (`tools/excel_forge_compare.py`); formulas entered by Excel's parser, values read from Excel's saved caches.

## Mode: dynamic (observed, 61 cases)

| engine | agree | both_reject | disagree |
|---|---|---|---|
| python | 4 | 1 | 56 |
| rust | 4 | 1 | 56 |

Excel Desktop vs Excel for the web (evals oracle): 53 same, 5 different.

| case | formula | Excel Desktop | Forge (python / rust) | Excel web |
|---|---|---|---|---|
| INDEX_array_constant_row | `=INDEX({1,2;3,4},2)` | {3,4} | 3 / 3 |  |
| AMORDEGRC_life_between_2_and_3_num | `=AMORDEGRC(A2,A3,A4,A5,A6,0.4,A8)` | 937 | #NUM! / #NUM! | 937 |
| AMORDEGRC_life_between_4_and_5_num | `=AMORDEGRC(A2,A3,A4,A5,A6,0.22,A8)` | 886 | #NUM! / #NUM! | 886 |
| AND_literal_text_error | `=AND(TRUE,"abc")` | TRUE | #VALUE! / #VALUE! | TRUE |
| BINOM.INV_probability_one_num | `=BINOM.INV(6,1,0.75)` | #NUM! | 6 / 6 | #NUM! |
| CONFIDENCE.NORM_doc_example | `=ROUND(CONFIDENCE.NORM(A2,A3,A4),9)` | 0.692951912 | 0.692951913 / 0.692951913 | 0.692951912 |
| CONFIDENCE.NORM_size_truncated | `=ROUND(CONFIDENCE.NORM(A2,A3,50.9),9)` | 0.692951912 | 0.692951913 / 0.692951913 | 0.692951912 |
| CONFIDENCE.T_size_one_div0 | `=CONFIDENCE.T(0.05,1,1)` | #DIV/0! | #NUM! / #NUM! | #DIV/0! |
| CONFIDENCE_doc_example | `=ROUND(CONFIDENCE(A2,A3,A4),9)` | 0.692951912 | 0.692951913 / 0.692951913 | 0.692951912 |
| CONFIDENCE_size_truncated | `=ROUND(CONFIDENCE(A2,A3,50.9),9)` | 0.692951912 | 0.692951913 / 0.692951913 | 0.692951912 |
| COTH_out_of_range_num | `=COTH(2^27)` | 1 | #NUM! / #NUM! | 1 |
| CRITBINOM_probability_zero_num | `=CRITBINOM(A2,0,A4)` | #NUM! | 0 / 0 | #NUM! |
| CSCH_out_of_range_num | `=CSCH(2^27)` | 0 | #NUM! / #NUM! | 0 |
| DAYS_doc_example_text_dates | `=DAYS("15-MAR-2021","1-FEB-2021")` | 42 | #VALUE! / #VALUE! | 42 |
| DCOUNTA_field_omitted | `=DCOUNTA(A6:E12,,A3:F4)` | 1 | #VALUE! / #VALUE! | 1 |
| FDIST_df_too_large_num | `=FDIST(15.20686486,10000000000,4)` | 0.007926504197833037 | 0.00792651499184116 / 0.00792651499184116 | 0.007926504197833037 |
| FILTER_all_false_no_default | `=FILTER(A1:A3,B1:B3>100)` | #VALUE! | #CALC! / #CALC! | #VALUE! |
| FINV_df_too_large_num | `=FINV(0.01,10000000000,4)` | 13.46305070195854 | 13.463047136398156 / 13.463047136398156 | 13.46305070195854 |
| GAMMA.INV_probability_zero | `=GAMMA.INV(0,9,2)` | 0 | #NUM! / #NUM! | 0 |
| GAMMAINV_probability_zero | `=GAMMAINV(0,9,2)` | 0 | #NUM! / #NUM! | 0 |
| GROWTH_exact_exponential | `=ROUND(GROWTH(B1:B3,A1:A3,4),6)` | 16 | #VALUE! / #VALUE! | 16 |
| HYPGEOM.DIST_sample_successes_too_large_num | `=HYPGEOM.DIST(5,4,8,20,TRUE)` | 1 | #NUM! / #NUM! | 1 |
| HYPGEOMDIST_sample_size_zero_num | `=HYPGEOMDIST(1,0,8,20)` | 0 | #NUM! / #NUM! | 0 |
| HYPGEOMDIST_sample_successes_too_large_num | `=HYPGEOMDIST(5,4,8,20)` | 0 | #NUM! / #NUM! | 0 |
| IMCOT_doc_example | `=IMCOT("4+3i")` | "0.00490118239430447-0.999266927805902i" | "0.0049011823943044-0.999266927805902i" / "0.0049011823943044-0.999266927805902i" | "0.00490118239430447-0.999266927805902i" |
| IMSEC_doc_example | `=IMSEC("4+3i")` | "-0.0652940278579471-0.0752249603027732i" | "-0.065294027857947-0.0752249603027732i" / "-0.065294027857947-0.0752249603027732i" | "-0.0652940278579471-0.0752249603027732i" |
| LOGINV_full_precision | `=ROUND(LOGINV(A2,A3,A4),10)` | 4.0000252187 | 4.0000252098 / 4.0000252098 | 4.0000252187 |
| LOGINV_roundtrip_with_LOGNORMDIST | `=ROUND(LOGINV(LOGNORMDIST(4,3.5,1.2),3.5,1.2),10)` | 4 | 3.9999999911 / 3.9999999911 | 4 |
| LOGNORM.INV_full_precision | `=ROUND(LOGNORM.INV(A2,A3,A4),10)` | 4.0000252187 | 4.0000252098 / 4.0000252098 | 4.0000252187 |
| LOGNORM.INV_roundtrip_with_LOGNORM.DIST | `=ROUND(LOGNORM.INV(LOGNORM.DIST(4,3.5,1.2,TRUE),3.5,1.2),10)` | 4 | 3.9999999911 / 3.9999999911 | 4 |
| MAXA_text_in_range_counts_as_zero | `=MAXA(A1:A3)` | 0 | -3 / -3 | 0 |
| MINA_text_in_range_counts_as_zero | `=MINA(A1:A3)` | 0 | 3 / 3 | 0 |
| MULTINOMIAL_from_range | `=MULTINOMIAL(A1:A2)` | 5.999999999999998 | #VALUE! / #VALUE! | 5.999999999999998 |
| NORMSINV_full_precision | `=ROUND(NORMSINV(0.9088),8)` | 1.33340175 | 1.33340174 / 1.33340174 | 1.33340175 |
| PERCENTRANK.EXC_empty_array | `=PERCENTRANK.EXC(D20:D25,7)` | #N/A | #NUM! / #NUM! | #N/A |
| PERCENTRANK.INC_empty_array | `=PERCENTRANK.INC(D20:D25,2)` | #N/A | #NUM! / #NUM! | #N/A |
| PERMUTATIONA_zero_objects_one_chosen | `=PERMUTATIONA(0,1)` | 0 | #NUM! / #NUM! | 0 |
| PERMUT_zero_objects | `=PERMUT(0,0)` | 1 | #NUM! / #NUM! | 1 |
| POWER_negative_base_fractional_exponent | `=POWER(-8,1/3)` | -1.9999999999999998 | #NUM! / #NUM! | -1.9999999999999998 |
| POWER_zero_to_zero | `=POWER(0,0)` | #NUM! | 1 / 1 | #NUM! |
| PROB_probability_above_one | `=PROB(A3:A6,D3:D6,2)` | 0.1 | #NUM! / #NUM! | 0.1 |
| RATE_recover_annual_rate | `=ROUND(RATE(360,-1798.65,300000)*12,4)` | 0.06 | #NUM! / #NUM! | 0.06 |
| SECH_argument_outside_documented_range | `=SECH(200000000)` | 0 | #NUM! / #NUM! | 0 |
| SORT_empty_range_error | `=SORT(A1:A1)` | 0 | #VALUE! / #VALUE! | 0 |
| STDEVA_counts_text_as_zero | `=STDEVA(A1:A3)` | 2 | 1.4142135623730951 / 1.4142135623730951 | 2 |
| STDEVPA_counts_text_as_zero | `=STDEVPA(A1:A5)` | 2 | 0 / 0 | 2 |
| SUBTOTAL_ignores_nested_subtotal | `=SUBTOTAL(9,A1:A5)` | 100 | 200 / 200 | 100 |
| SUMPRODUCT_boolean_double_negative_count | `=SUMPRODUCT(--(A1:A5>2))` | 3 | #VALUE! / #VALUE! | 3 |
| T.INV_median_is_zero | `=ROUND(T.INV(0.5,7),12)` | 0 | -2.1073e-08 / -2.1073e-08 | 0 |
| TINV_probability_out_of_range | `=TINV(1.5,60)` | -0.6786007206481388 | #NUM! / #NUM! | -0.6786007206481388 |
| TRANSPOSE_blank_cell_becomes_zero | `=TRANSPOSE(A1:B1)` | {5;0} | {5;blank} / {5;blank} | {5;0} |
| TRIM_nonbreaking_space_not_removed | `=TRIM(CHAR(160)&"Hello"&CHAR(160))` | "†Hello†" | #VALUE! / #VALUE! | " Hello " |
| TYPE_array | `=TYPE(A1:A3)` | 64 | #VALUE! / #VALUE! | 1 |
| VALUETOTEXT_error_value_row_not_asserted | `=VALUETOTEXT(A5,0)` | "#VALUE!" | #VALUE! / #VALUE! | #VALUE! |
| VARA_counts_text_as_zero | `=VARA(A1:A3)` | 4 | 2 / 2 | 4 |
| VARPA_text_counted_as_zero | `=ROUND(VARPA(A1:A4),4)` | 1.25 | 0.6667 / 0.6667 | 1.25 |

## Mode: legacy (observed, 61 cases)

| engine | agree | both_reject | disagree |
|---|---|---|---|
| python | 5 | 1 | 55 |
| rust | 5 | 1 | 55 |

Excel Desktop vs Excel for the web (evals oracle): 54 same, 4 different.

| case | formula | Excel Desktop | Forge (python / rust) | Excel web |
|---|---|---|---|---|
| AMORDEGRC_life_between_2_and_3_num | `=AMORDEGRC(A2,A3,A4,A5,A6,0.4,A8)` | 937 | #NUM! / #NUM! | 937 |
| AMORDEGRC_life_between_4_and_5_num | `=AMORDEGRC(A2,A3,A4,A5,A6,0.22,A8)` | 886 | #NUM! / #NUM! | 886 |
| AND_literal_text_error | `=AND(TRUE,"abc")` | TRUE | #VALUE! / #VALUE! | TRUE |
| BINOM.INV_probability_one_num | `=BINOM.INV(6,1,0.75)` | #NUM! | 6 / 6 | #NUM! |
| CONFIDENCE.NORM_doc_example | `=ROUND(CONFIDENCE.NORM(A2,A3,A4),9)` | 0.692951912 | 0.692951913 / 0.692951913 | 0.692951912 |
| CONFIDENCE.NORM_size_truncated | `=ROUND(CONFIDENCE.NORM(A2,A3,50.9),9)` | 0.692951912 | 0.692951913 / 0.692951913 | 0.692951912 |
| CONFIDENCE.T_size_one_div0 | `=CONFIDENCE.T(0.05,1,1)` | #DIV/0! | #NUM! / #NUM! | #DIV/0! |
| CONFIDENCE_doc_example | `=ROUND(CONFIDENCE(A2,A3,A4),9)` | 0.692951912 | 0.692951913 / 0.692951913 | 0.692951912 |
| CONFIDENCE_size_truncated | `=ROUND(CONFIDENCE(A2,A3,50.9),9)` | 0.692951912 | 0.692951913 / 0.692951913 | 0.692951912 |
| COTH_out_of_range_num | `=COTH(2^27)` | 1 | #NUM! / #NUM! | 1 |
| CRITBINOM_probability_zero_num | `=CRITBINOM(A2,0,A4)` | #NUM! | 0 / 0 | #NUM! |
| CSCH_out_of_range_num | `=CSCH(2^27)` | 0 | #NUM! / #NUM! | 0 |
| DAYS_doc_example_text_dates | `=DAYS("15-MAR-2021","1-FEB-2021")` | 42 | #VALUE! / #VALUE! | 42 |
| DCOUNTA_field_omitted | `=DCOUNTA(A6:E12,,A3:F4)` | 1 | #VALUE! / #VALUE! | 1 |
| FDIST_df_too_large_num | `=FDIST(15.20686486,10000000000,4)` | 0.007926504197833037 | 0.00792651499184116 / 0.00792651499184116 | 0.007926504197833037 |
| FILTER_all_false_no_default | `=FILTER(A1:A3,B1:B3>100)` | #VALUE! | #CALC! / #CALC! | #VALUE! |
| FINV_df_too_large_num | `=FINV(0.01,10000000000,4)` | 13.46305070195854 | 13.463047136398156 / 13.463047136398156 | 13.46305070195854 |
| GAMMA.INV_probability_zero | `=GAMMA.INV(0,9,2)` | 0 | #NUM! / #NUM! | 0 |
| GAMMAINV_probability_zero | `=GAMMAINV(0,9,2)` | 0 | #NUM! / #NUM! | 0 |
| GROWTH_exact_exponential | `=ROUND(GROWTH(B1:B3,A1:A3,4),6)` | 16 | #VALUE! / #VALUE! | 16 |
| HYPGEOM.DIST_sample_successes_too_large_num | `=HYPGEOM.DIST(5,4,8,20,TRUE)` | 1 | #NUM! / #NUM! | 1 |
| HYPGEOMDIST_sample_size_zero_num | `=HYPGEOMDIST(1,0,8,20)` | 0 | #NUM! / #NUM! | 0 |
| HYPGEOMDIST_sample_successes_too_large_num | `=HYPGEOMDIST(5,4,8,20)` | 0 | #NUM! / #NUM! | 0 |
| IMCOT_doc_example | `=IMCOT("4+3i")` | "0.00490118239430447-0.999266927805902i" | "0.0049011823943044-0.999266927805902i" / "0.0049011823943044-0.999266927805902i" | "0.00490118239430447-0.999266927805902i" |
| IMSEC_doc_example | `=IMSEC("4+3i")` | "-0.0652940278579471-0.0752249603027732i" | "-0.065294027857947-0.0752249603027732i" / "-0.065294027857947-0.0752249603027732i" | "-0.0652940278579471-0.0752249603027732i" |
| LOGINV_full_precision | `=ROUND(LOGINV(A2,A3,A4),10)` | 4.0000252187 | 4.0000252098 / 4.0000252098 | 4.0000252187 |
| LOGINV_roundtrip_with_LOGNORMDIST | `=ROUND(LOGINV(LOGNORMDIST(4,3.5,1.2),3.5,1.2),10)` | 4 | 3.9999999911 / 3.9999999911 | 4 |
| LOGNORM.INV_full_precision | `=ROUND(LOGNORM.INV(A2,A3,A4),10)` | 4.0000252187 | 4.0000252098 / 4.0000252098 | 4.0000252187 |
| LOGNORM.INV_roundtrip_with_LOGNORM.DIST | `=ROUND(LOGNORM.INV(LOGNORM.DIST(4,3.5,1.2,TRUE),3.5,1.2),10)` | 4 | 3.9999999911 / 3.9999999911 | 4 |
| MAXA_text_in_range_counts_as_zero | `=MAXA(A1:A3)` | 0 | -3 / -3 | 0 |
| MINA_text_in_range_counts_as_zero | `=MINA(A1:A3)` | 0 | 3 / 3 | 0 |
| MULTINOMIAL_from_range | `=MULTINOMIAL(A1:A2)` | 5.999999999999998 | #VALUE! / #VALUE! | 5.999999999999998 |
| NORMSINV_full_precision | `=ROUND(NORMSINV(0.9088),8)` | 1.33340175 | 1.33340174 / 1.33340174 | 1.33340175 |
| PERCENTRANK.EXC_empty_array | `=PERCENTRANK.EXC(D20:D25,7)` | #N/A | #NUM! / #NUM! | #N/A |
| PERCENTRANK.INC_empty_array | `=PERCENTRANK.INC(D20:D25,2)` | #N/A | #NUM! / #NUM! | #N/A |
| PERMUTATIONA_zero_objects_one_chosen | `=PERMUTATIONA(0,1)` | 0 | #NUM! / #NUM! | 0 |
| PERMUT_zero_objects | `=PERMUT(0,0)` | 1 | #NUM! / #NUM! | 1 |
| POWER_negative_base_fractional_exponent | `=POWER(-8,1/3)` | -1.9999999999999998 | #NUM! / #NUM! | -1.9999999999999998 |
| POWER_zero_to_zero | `=POWER(0,0)` | #NUM! | 1 / 1 | #NUM! |
| PROB_probability_above_one | `=PROB(A3:A6,D3:D6,2)` | 0.1 | #NUM! / #NUM! | 0.1 |
| RATE_recover_annual_rate | `=ROUND(RATE(360,-1798.65,300000)*12,4)` | 0.06 | #NUM! / #NUM! | 0.06 |
| SECH_argument_outside_documented_range | `=SECH(200000000)` | 0 | #NUM! / #NUM! | 0 |
| SORT_empty_range_error | `=SORT(A1:A1)` | 0 | #VALUE! / #VALUE! | 0 |
| STDEVA_counts_text_as_zero | `=STDEVA(A1:A3)` | 2 | 1.4142135623730951 / 1.4142135623730951 | 2 |
| STDEVPA_counts_text_as_zero | `=STDEVPA(A1:A5)` | 2 | 0 / 0 | 2 |
| SUBTOTAL_ignores_nested_subtotal | `=SUBTOTAL(9,A1:A5)` | 100 | 200 / 200 | 100 |
| SUMPRODUCT_boolean_double_negative_count | `=SUMPRODUCT(--(A1:A5>2))` | 3 | #VALUE! / #VALUE! | 3 |
| T.INV_median_is_zero | `=ROUND(T.INV(0.5,7),12)` | 0 | -2.1073e-08 / -2.1073e-08 | 0 |
| TINV_probability_out_of_range | `=TINV(1.5,60)` | -0.6786007206481388 | #NUM! / #NUM! | -0.6786007206481388 |
| TRANSPOSE_blank_cell_becomes_zero | `=TRANSPOSE(A1:B1)` | {5;0} | {5;blank} / {5;blank} | {5;0} |
| TRIM_nonbreaking_space_not_removed | `=TRIM(CHAR(160)&"Hello"&CHAR(160))` | "†Hello†" | #VALUE! / #VALUE! | " Hello " |
| TYPE_array | `=TYPE(A1:A3)` | 1 | #VALUE! / #VALUE! | 1 |
| VALUETOTEXT_error_value_row_not_asserted | `=VALUETOTEXT(A5,0)` | "#VALUE!" | #VALUE! / #VALUE! | #VALUE! |
| VARA_counts_text_as_zero | `=VARA(A1:A3)` | 4 | 2 / 2 | 4 |
| VARPA_text_counted_as_zero | `=ROUND(VARPA(A1:A4),4)` | 1.25 | 0.6667 / 0.6667 | 1.25 |
