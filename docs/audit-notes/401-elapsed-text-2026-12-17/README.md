---
title: "Workbook Forge #401 | Unicode, omitted arguments and mixed errors"
author: Codex
date: 2026-12-17
type: offline experiment
status: "Held for review, no policy selected"
scope: "Synthetic scalar TEXT evaluations across three retained source sets"
---

# Elapsed TEXT in Workbook Forge #401

[Direct results](direct.tsv) · [All 8,208 observations](all.tsv) · [Mac comparisons](mac.tsv) · [Two alternative patches](patches) · [Methods](methods.md)

The Unicode and trailing-omission differences already exist on the retained #401 head. Format-first extends the Unicode difference to 25 additional direct cases in this matrix. Both bundles avoid the original debug panic and the corresponding negative release strings on these inputs.

## Sources and isolation

The experiment used [#401 at 5d73587438](https://github.com/Jimthetaxguy/workbook-forge/commit/5d735874384ad100ea7d5e4b1bb4641852afde78). Both bundles start from that same source. The evaluation excluded current main, #398 and any merged version.

| Copy | Retained input | SHA-256 of standalone patch | Formula rows present |
|---|---|---|---:|
| head | original #401 | original Git blob IDs | 4,740 |
| bounded | mit-shared | 4dc99c135cff528fdbe700211d252928c998194670e3c703c40ad35e0b324a88 | 4,775 |
| format | alternative, format-first | d35880efd1e35ed713173e866f8de3e006f995cb3a1f22c5e7030898469f26f3 | 4,783 |

Each source snapshot contained 521 materialized files. Both standalone patches were checked independently against the original #401 commit. This branch preserves them as files for review.

## Five reported Excel for Mac 16.115.3 displays

O denotes 106751991167300+3/4. Backslashes in this table represent actual characters. The [reference file](spec/mac.json) contains the supplied observations, including the two reconstructed oversized expressions. These are GUI displays. The engine results distinguish typed errors from strings. Both Rust modes agree within each candidate over the entire matrix.

| TEXT arguments | Mac display | #401 Python | #401 Rust debug | #401 Rust release | Bounded, all three | Format-first, all three |
|---|---|---|---|---|---|---|
| 1, "`[h]\:Ⅰ`" | 24:Ⅰ | `24\:Ⅰ` | #VALUE! | #VALUE! | Python `24\:Ⅰ`, Rust #VALUE! | Python `24\:Ⅰ`, Rust #VALUE! |
| 1, "`[ss]\:mm`" | 00:720 | #VALUE! | #VALUE! | #VALUE! | #VALUE! | #VALUE! |
| #REF!, omitted | #REF! | #REF! | #VALUE! | #VALUE! | Python #REF!, Rust #VALUE! | Python #REF!, Rust #VALUE! |
| O, "`[ss]\:mm`" | #VALUE! | #VALUE! | panic | #VALUE! | #NUM! | #VALUE! |
| O, "`[h]\:mm`" | #VALUE! | `2562047788015218\:00` | panic | `-2562047788015213\:00` | #NUM! | #NUM! |

[All five exact joins](mac.tsv) preserve raw input identities. Forge also returns #VALUE! for `[ss]\:mm` at 1 where the reported Mac result is 00:720. Matching the oversized display therefore cannot identify the cause of that Excel result. No Excel installation was exercised. No precedence or compatibility rule follows from these displays.

## Unicode, separators and ASCII controls

- For U+2160, U+2170 and U+0345 the local standard libraries returned false from Python str.isalpha and true from Rust char::is_alphabetic in both profiles. The [character observations](letters.tsv) cover 12 code points. The reported Unicode tables are 15.1.0 for Python and 17.0.0 for Rust. This does not isolate version effects from differences between the predicates.
- At 1, all three Python trees return the text 24:Ⅰ for `[h]:Ⅰ` and `24\:Ⅰ` for `[h]\:Ⅰ`. All six Rust runs return #VALUE! for both. The same distinction occurs at the last tested fitting serial and with the format supplied via A1 at 1. In 108 paired formats across all modes, trees and routes, the backslash stayed in successfully rendered text. Changing only the separator produced no error or panic changes.
- At 1, ASCII I, i and X, plus é, 一 and ſ all give #VALUE! after `[h]`:. ASCII 1 gives 24:1, s gives 24:0, mm gives 24:00, `[H]:MM` gives 24:00, and `[mm]:ss` gives 1440:00. U+0301 remains a literal on both sides. These results agree on all nine runs.
- With O and `[h]:Ⅰ`, the original yields Python text 2562047788015218:Ⅰ, a Rust debug panic and Rust release #VALUE!. Bounded gives #NUM! throughout. Format-first gives Python #NUM! and Rust #VALUE!. The latter split includes three Unicode tokens times two separators times four oversized serials plus an A1 format case. All 25 return caught with IFERROR on either candidate.
- With O and ASCII `[h]:I` or `[ss]:mm`, bounded gives #NUM! and format-first gives #VALUE! in all runtimes. `[Red][h]:mm` and `[h]:[mm]` give #VALUE! even on the original. Each candidate gives #NUM! for `[h]:mm` and `[mm]:ss` with O. The same error outcomes hold with a backslash.

Source locations in the scratch trees are head/python/workbook_forge/worksheet_functions.py line 1077, head/rust/src/worksheet_functions.rs line 7817, format/python/workbook_forge/worksheet_functions.py lines 1024–1027 and 1077–1084, and format/rust/src/worksheet_functions.rs lines 7758–7769 and 7821–7829. Format-first runs the residual letter check before computing the total.

## Missing arguments and competing errors

- Nine of 50 omission controls differ by language in each tree. For a missing second slot, Python propagates #REF!, #N/A, #DIV/0! or #NUM! from the first slot, whether a literal or A1 error. TEXT(1/0,) gives #DIV/0! in Python as well. Rust returns #VALUE! for all nine. A supplied #VALUE! first produces equal error codes and cannot discriminate between paths.
- All nine runs agree on TEXT(,#REF!), TEXT(#REF!), TEXT(1,), TEXT(,), TEXT() and TEXT(O,), each giving #VALUE!. TEXT(#REF!,"") and TEXT(#REF!,B1) with B1 blank give #REF!. In the first slot a blank cell with "`[h]:mm`" returns 0:00 while missing or empty text returns #VALUE!.
- With two explicit error arguments in either order, the first wins in the tested pairs, including the two error-valued cells. TEXT(O,#REF!) returns #REF!, TEXT(O,A1) with A1 holding #DIV/0! returns #DIV/0!, and TEXT(#REF!,"`[h]\:Ⅰ`") returns #REF! throughout. A missing slot behaves differently from an explicitly supplied error.
- Python records a missing required slot as #VALUE! in the ordered values and then checks errors in order. Rust rejects any missing slot in this dispatch before scalar argument evaluation. See head/python/workbook_forge/__init__.py lines 996–1011 and 4906–4927, head/rust/src/lib.rs lines 981–1000 and head/rust/src/worksheet_functions.rs lines 8458–8475.

## Arithmetic and wrapper checks

The final whole day D is 106751991167300 with 55,807 whole seconds left below or at the signed 64-bit limit. D+41/64 and D+42/64 are adjacent binary64 inputs. The other serials are 1, O, D+1 and 1E308.

| Bare `[ss]` | Python head | Rust debug head | Rust release head | Both candidates, all modes |
|---|---|---|---|---|
| D+41/64 | 9223372036854775350 | 9223372036854775350 | 9223372036854775350 | 9223372036854775350 |
| D+42/64 | 9223372036854776700 | panic | -9223372036854774916 | #NUM! |
| O | 9223372036854784800 | panic | -9223372036854766816 | #NUM! |
| D+1 or 1E308 | #NUM! | #NUM! | #NUM! | #NUM! |

The debug harness caught 71 direct panics plus 71 for each wrapper, all at head/rust/src/worksheet_functions.rs line 7789, addition overflow. Of the same 71 direct expressions in release Rust, 30 returned negative text and 41 gave #VALUE!. The panic and successful text both bypass IFERROR's error fallback. The test harness caught panics outside the evaluator to retain each result. See [panic summary](evidence/panics.txt), bounded/python/workbook_forge/worksheet_functions.py lines 1034–1049 and bounded/rust/src/worksheet_functions.rs lines 7775–7791.

| Typed disagreements out of 304 per route | Direct | IFERROR | ERROR.TYPE |
|---|---:|---:|---:|
| Original Python vs Rust debug | 93 | 84 | 93 |
| Original Python vs Rust release | 65 | 56 | 35 |
| Original Rust debug vs release | 71 | 71 | 71 |
| Bounded Python vs either Rust | 22 | 13 | 22 |
| Format-first Python vs either Rust | 47 | 13 | 47 |
| Rust debug vs release in either candidate | 0 | 0 | 0 |
| Bounded vs format-first, Python | 56 | 0 | 56 |
| Bounded vs format-first, either Rust | 81 | 0 | 81 |

Every direct change between candidates was #NUM! to #VALUE!. ERROR.TYPE returned 6 versus 3 and IFERROR returned caught on both. For TEXT(#REF!,) the codes are 4 in Python and 3 in Rust. For in-range U+2160 Python text survives IFERROR and gives #N/A under ERROR.TYPE, while Rust returns caught and code 3. These checks concern observed results. They do not measure fallback evaluation or caching.

## Evidence and limits

The [methods](methods.md), [counts](counts.tsv), [direct table](direct.tsv), [full table](all.tsv), [differences with case IDs](differences.tsv), [analysis](evidence/analysis.txt) and [post-run checks](evidence/verification.txt) accompany the raw JSONL files. Formula columns in TSV files omit the leading equals sign. The frozen [matrix](spec/matrix.jsonl) and JSONL results retain it. Each test uses a public scalar evaluator, fresh fabricated cells and Sheet1. Rust results retain the return channel. Numeric type codes compare by value. The observer is the sole extra file in each Rust runner.

The 304 inputs comprise 216 format cases, 18 bare valid formats, 50 omitted-slot and related controls, and 20 mixed arguments. Each ran directly, under IFERROR with a constant fallback and under ERROR.TYPE for 8,208 evaluations. The probes cover selected scalar values and Unicode characters only. The prior fixture sets were verified as inputs. No full fixture suite, current-base test, workbook I/O, browser, locale matrix, live Excel check, integration or deployment ran. The permitted character grammar, escape handling, invalid residuals, omitted argument precedence and numeric range remain open questions. The experiment did not change a PR, set a policy or grant approval.
