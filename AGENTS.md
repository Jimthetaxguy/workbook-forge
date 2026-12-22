# AGENTS.md — Workbook Forge

Source of truth: `CONTEXT.md` (current state, terms, boundaries) and
`README.md`. Specs in force: `docs/specs/`. Next work: proposed specs in
`docs/specs/proposed/` (start with its README for the order and the decisions
waiting on James).

## House rules

- Work on a branch, never directly on `main`. Open a PR; James merges.
- Never delete gitignored files (`.venv`, `.env`, `.verification/`, tool
  config, data). If an environment is broken, rebuild beside it or ask.
- No secrets, tokens, home-directory paths or personal details in tracked
  files. The Jev key comes from `TYPESAFE_API_KEY`, `.env`, or
  `TYPESAFE_KEY_COMMAND`, never from a file in the repo.
- Run checks locally before asking for a merge, and paste the results in the
  PR (see "Local merge gate" below; `scripts/verify.sh` runs `tools/gate.sh`):
  - `python -m ruff check python tools examples setup.py` (ruff pinned in
    `requirements-dev.lock`, currently 0.17.0)
  - `python -m pytest -q`
  - `cargo test --locked` in `rust/` (with `CARGO_TARGET_DIR` inside the checkout)
  - or the whole gate: `bash tools/gate.sh`
- Do not bump `schema_version` or `model_version` without James's approval.
- Permissive licenses only for any dependency; see README.md.
- Expected values come from Microsoft examples, independent arithmetic or an
  Excel observation, never from either engine.

## Local merge gate (in addition to hosted CI)

This repo is public. Its hosted GitHub Actions CI stays on, and the local check below runs in addition to it, not instead of it.

Before you open a PR, and again before you merge one:

1. Work out what the change touches: code paths, the UI, data or schema, config, or deploy.
2. Run `scripts/verify.sh`, or the repo's own verify command (`just verify`, `make verify`, `npm run verify`). It must exit 0.
3. Then test what verify does not cover:
   - Web: start the app locally and load each page or route you changed.
   - iOS/macOS: build the scheme on this Mac (`xcodebuild ... build test`) and launch it in the Simulator when the UI changed.
   - Data, schema, or migrations: run them against a local copy, never prod.
4. Put a "Local gate" block in the PR body: the commands you ran, the commit SHA, pass or fail, and anything you could not test, with the reason.
5. Merge only when the gate passed on the PR's head commit. If you push again, run it again.

Rules:
- Never add or re-enable a GitHub Actions workflow without Jim's OK. The exception is resume-site, which is public.
- Never merge red. If verify fails on code you didn't touch, say so in the PR and stop.
- After a Railway deploy, smoke-test the live URL: it loads, sign-in works, and real data shows. If it fails, roll back to the last good deploy and open a fix PR.
- Codex and Cursor review comments still count. Fix the real issues before merging.
