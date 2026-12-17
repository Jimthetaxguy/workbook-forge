# How to read the evidence

This folder contains a snapshot of a synthetic experiment against [the original #401 source](https://github.com/Jimthetaxguy/workbook-forge/tree/5d735874384ad100ea7d5e4b1bb4641852afde78). Its location on a separate branch has no bearing on the source used in the experiment. No candidate changes have been applied to the code on this branch.

## Alternatives

Each patch has the same original base. They are alternatives and must be checked separately.

- [Bounded with shared tests](patches/bounded-plus-shared-from-head.patch) checks the signed second total.
- [Format-first experiment](patches/experiment-from-head.patch) also checks residual characters before computing that total.

The complete original patch bytes are included. Both passed a separate `git apply --cached --check` using an isolated index populated from the #401 commit. The 521 source files used in the original snapshot matched the corresponding Git blobs. The [manifest](SHA256SUMS) covers the files in this directory except itself. From this directory, use `shasum -a 256 -c SHA256SUMS` to check a downloaded copy.

## Inputs and outputs

The [matrix](spec/matrix.jsonl) contains 304 synthetic expressions, each requested directly, with IFERROR, and with ERROR.TYPE. The [specification](spec/expressions.json) labels the controls. [Mac displays](spec/mac.json) are separately reported observations. The nine result sets in [evidence](evidence) are keyed by `id` and `route`. Each row retains the expression, synthetic cells, typed outcome and runtime return channel. The recorded observations are evidence for review. They do not define expected behavior.

The original offline run used CPython 3.13.14 and Rust 1.98.1 on macOS arm64. Each variant used its own copy of the Python module and an independent Rust target directory. The Rust observer was built in a disposable source copy using `cargo build --locked --offline --profile dev --example observe` and the corresponding `--profile release` command. Both public evaluators used Sheet1. The Rust observer caught unwinds outside each evaluation. The [panic excerpt](evidence/panics.txt) summarizes repeated diagnostics. Individual panics remain in the result files.

The report and method notes were edited for publication. The character table uses LF line endings. Machine-local scripts, logs with private paths, binaries, dependencies and archives are omitted. All nine JSONL result sets, the input files, both patch files and all other result tables retain their original bytes except for two empty fields in differences.tsv, which are explicitly quoted.
