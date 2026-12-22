#!/usr/bin/env bash
# Local merge gate entry point. Thin wrapper around the repo's own gate,
# tools/gate.sh (native bridge rebuild, Rust examples, pytest with the skip
# check, tools/verify_toolkit.sh, wasm browser engine + Node tests, Formula Lab
# unit tests, whitespace). See tools/gate.sh for the environment it needs.
set -euo pipefail
cd "$(dirname "$0")/.."
exec bash tools/gate.sh "$@"
