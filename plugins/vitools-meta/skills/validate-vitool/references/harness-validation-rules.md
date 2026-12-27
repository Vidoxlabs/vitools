# Harness Validation Rules — failure catalog and fixes

Every finding names the FILE, the RULE, and the FIX. Exit codes: 0 success,
1 failed checks, 2 bad usage. This catalog mirrors the rules implemented in
`packages/vitools-core/src/vitools_core/validator.py`, `smoke.py`, and
`generator.py` as of M3.

## Static validation (`vitools validate [--strict] [--check-drift]`)

| Rule | Failure | Fix |
| :-- | :-- | :-- |
| `schema` | manifest does not validate against its JSON Schema | repair the named manifest; the message lists each schema error with its JSON path |
| `version-agreement` | `pyproject.toml` `project.version` != `vitool.toml` `tool.version` | set both to the same SemVer, or run `vitools bump <slug> <version>` |
| `package-isolation` | `packages/*/pyproject.toml` (except vitools-core) declares `[tool.uv.sources]` with `workspace = true` | declare PyPI-resolvable dependencies only |
| `skill-frontmatter` | no `---` on line 1, no closing `---`, or frontmatter not a YAML mapping | open with `---` on line 1 and close with a second `---` |
| `skill-name` | frontmatter `name` != folder name or bad pattern | rename folder or fix the name to `^[a-z0-9]+(-[a-z0-9]+)*$` (max 64) |
| `skill-version` | top-level `version` key present | move it into `metadata.version` or the owning manifest |
| `skill-description` | description missing or outside 1-1024 chars | add a third-person description with trigger phrases |
| `skill-body-lines` | body over 500 lines | move detail into `references/` |
| `skill-file-size` | file over 24,000 bytes | trim the skill; strict harnesses truncate at 24,000 bytes |
| `skill-second-person` | `you`/`your`/`yours`/`yourself`/`yourselves` in description or body (strict only) | rewrite in objective third-person or imperative prose |
| `ownership` | skill claimed more than once, claimed path missing, skill unclaimed, or duplicate unit slug | each skill belongs to exactly one tool or bundle; tool and bundle slugs share one namespace |
| `symlink` | symbolic link anywhere in the tree | replace with a real file copy (generated dirs and caches are skipped) |
| `secret` | credential pattern in a text file | remove the credential, rotate it, read it from an environment variable |
| `git-ref` | `runtime.git_ref` != `<tool>-v<version>` for `uvx-git` | set `git_ref` to the per-tool tag (correction 20) |
| `reserved` | `language` node/rust, `launch_strategy` uvx-pypi/npx, `transport` streamable-http | use implemented values; error in `--strict`, warning otherwise |
| `schema-drift` | bundled schema copy differs from `schemas/` | run `uv run vitools sync` (it refreshes the bundled copies) |
| `check-drift` | generated file differs from disk, or unexpected file in a generated folder | run `uv run vitools sync`; unknown files are never deleted (correction 28) |

## Smoke failures (`vitools smoke <tool> | --all`)

| Failure | Meaning | Fix |
| :-- | :-- | :-- |
| `stray non-JSON output on stdout` | a stdout line did not parse as JSON-RPC 2.0 | remove the print/logging to stdout; log to stderr (fixture prints at import time per correction 13) |
| `declared tool(s) missing from tools/list` | manifest declares tools the server does not advertise | implement the missing tools or fix `entrypoints.mcp.tools` |
| `undeclared tool(s) advertised` | server advertises tools the manifest does not declare | declare them in `entrypoints.mcp.tools` or remove them (parity is exact) |
| `does not advertise ToolAnnotations` | a tool lacks the `annotations` key | pass `annotations=ToolAnnotations(...)` to `@server.tool` |
| `<key> is N bytes (> 16384)` | inputSchema/outputSchema over 16 KiB serialized | shrink descriptions/ enums in the schema |
| `tool name ... exceeds 44 chars` | tool name too long | rename to <= 44 chars matching `^[a-zA-Z0-9_-]{1,44}$` |
| `timeout after Ns waiting for response id=...` | server hung; the child was killed (no orphan) | fix the server startup/handler; check stderr tail in the message |
| `server did not exit on stdin close` | server lingered after stdin closed; killed | exit the run loop on stdin EOF |
| `<flag> exited N (expected 0)` | CLI `--help`/`--version` failed | fix the CLI entrypoint |
| `skipped: skills-only` | bundle units have no code | expected; not a failure |

## Aggregate gate (`vitools check`)

One row per gate — `ruff check`, `ruff format`, `mypy` (every
`packages/*/src`), `pytest` (whole workspace), `validate --strict`, `drift`,
`smoke --all` — exit 0 iff every row passes. A FAIL row names the gate and a
short detail; re-run the underlying command directly for full output.

## Native client validators (optional, not hard gates)

- `claude plugin validate --strict ./plugins/<tool>` — only when the
  `claude` CLI is installed (not installed on the build machine; not
  verified).
- `agy plugin validate --strict ./plugins/<tool>` — Antigravity; fail on
  errors and non-allow-listed warnings only (correction 8); not installed on
  the build machine (not verified).
- MCP Inspector pinned to `@modelcontextprotocol/inspector@2.21.0`
  (correction 11); always pass `--tool-args-json` rather than `--tool-arg`.
  Not yet exercised against a real ViTools tool (no tool exists until M4).
