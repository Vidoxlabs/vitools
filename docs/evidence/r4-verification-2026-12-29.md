# R4 Verification Evidence — 2026-12-29

Branch: feat/round4-multimodal-loop @ 5e7945a (stacked on ccbeed1)

## Test Results (all green)

| Suite | Command | Result | Duration |
|---|---|---|---|
| All packages | `uv run pytest packages/` | 1781 passed | ~71s |
| All + ambient env | `OPENCODE=1 CLAUDECODE=1 CODEX_HOME=/tmp/fake uv run pytest packages/` | 1781 passed | ~70s |
| yt-md | `uv run pytest packages/yt-md/tests` | 505 passed | — |
| visceral | `uv run pytest packages/visceral/tests` | 365 passed | ~6s |
| crucible | `uv run pytest packages/crucible/tests` | 574 passed | ~38s |
| vitools-core | `uv run pytest packages/vitools-core/tests` | 337 passed | ~26s |

## Static Analysis (all green)

| Check | Command | Result |
|---|---|---|
| Validate | `uv run vitools validate --strict` | 0 errors, 0 warnings |
| Lint | `uv run ruff check .` | All checks passed |
| Format | `uv run ruff format --check .` | 268 files already formatted |
| Types | `uv run mypy packages/vitools-core/src` | Success: no issues in 23 files |
| Sync drift | `uv run vitools sync && git diff --exit-code` | Clean (0 written, 103 unchanged) |

## Site Export Determinism

Two consecutive `vitools site export --visibility public` runs produced identical output:
- guides=4, visuals=24, source_files=139, total_files=169
- `diff -ru` between runs: no differences

## Release Dry-Runs (local, non-mutating)

All three tools passed `--dry-run --verify-install` with clean-venv wheel proof:
- yt-md-v0.1.0: wheel installs, `yt-md --version` → 0.1.0, MCP handshake OK (3 tools)
- visceral-v0.1.0: wheel installs, `visceral --version` → 0.1.0, MCP handshake OK (8 tools)
- crucible-v0.1.0: wheel installs, `crucible --version` → 0.1.0, MCP handshake OK (8 tools)

Artifacts in /tmp/release-{yt-md,visceral,crucible}/ (outside repo, not tracked).
No tags created. No releases published.

## Environment

- Studio batch (Chase the Bag) was ACTIVE during verification — RobloxStudio at ~38% CPU
- All ViTools tests are offline (no Studio, no network)
- No resource contention observed

## Known Issues

1. Commit 5e7945a message says "subagent code" but touches vitools-core test files (import reordering)
2. Commit ae73c03 is a historical no-op (file reverted in 97a8ce8)
3. dist/ was cleaned before final dry-runs; original artifacts moved to /tmp/release-*/
