---
name: validate-vitool
description: >-
  This skill should be used when a contributor or agent asks to "validate a
  vitool", "run vitools contract tests", "smoke test an MCP server", "check
  plugin manifest hygiene", "run the full vitools gate", or "prepare a
  vitools PR". Runs static schema checks, drift detection, secret and
  symlink scans, CLI checks, live stdio MCP handshake verification, and the
  aggregate "vitools check" gate.
license: MIT
compatibility: Requires Python 3.12+ and uv; optional Node.js npx for MCP Inspector CLI checks.
metadata:
  author: Vioxniv
  version: "0.1.0"
  category: meta-authoring
---

# Validate and Smoke-Test a ViTool

## Purpose

Verify that a ViTools package, its companion skills, and its generated
multi-harness adapters pass all static schema, isolation, security hygiene,
drift, CLI, and live MCP `stdio` wire-protocol checks before commit or
release.

## Validation Gates

1. **Manifest & Isolation Gate**: validates `vitool.toml` against
   `schemas/vitool.schema.json`, checks SemVer alignment with
   `pyproject.toml`, verifies `runtime.git_ref` equals `<tool>-v<version>`
   for `uvx-git` tools (correction 20), and verifies
   `packages/<tool>/pyproject.toml` declares zero `[tool.uv.sources]`
   workspace dependencies.
2. **Skill Compliance Gate**: verifies every `SKILL.md` places `---` on line
   1, matches the parent directory `name`, omits a top-level `version` key,
   keeps `description` within 1-1024 characters in third person, avoids
   second-person body pronouns (strict mode), and stays within 500 lines and
   24,000 bytes.
3. **Hygiene & Drift Gate**: confirms zero symbolic links anywhere in the
   tree, scans text files for secret patterns, verifies bundled schema copies
   match `schemas/`, and verifies on-disk artifacts match an in-memory
   `vitools sync` compilation (`--check-drift`, correction 22).
4. **CLI Contract Gate**: executes `<cli-binary> --help` and
   `<cli-binary> --version` via `uv run --package <package> <binary>`,
   asserting exit code 0 with a timeout.
5. **MCP Stdio Wire Gate**: launches `<mcp-binary>` over `stdio`, performs a
   JSON-RPC 2.0 `initialize` -> `notifications/initialized` -> `tools/list`
   handshake, and asserts zero stray non-JSON bytes on stdout, tool-list
   parity with `entrypoints.mcp.tools`, `ToolAnnotations` on every tool,
   `inputSchema`/`outputSchema` within 16 KiB serialized, and tool names
   within 44 characters. Every subprocess is killed on timeout or failure;
   no orphan processes remain.

## Execution Procedure

1. Run the aggregate gate (lint, format, types, tests, strict validation,
   drift, and smoke in one pass/fail table):

   ```sh
   uv run vitools check
   ```

2. Or run the individual static gates:

   ```sh
   uv run vitools validate --strict --check-drift
   uv run pytest
   ```

3. Run live CLI/MCP wire smoke checks for one tool or the whole workspace:

   ```sh
   uv run vitools smoke <tool>
   uv run vitools smoke --all
   ```

   Bundles are skipped with a "skipped: skills-only" note.
4. When Node.js npx is available, run the pinned MCP Inspector CLI smoke test
   (Inspector 2.21.0 per correction 11; always pass `--tool-args-json`
   rather than `--tool-arg` to prevent numeric string coercion):

   ```sh
   npx --yes @modelcontextprotocol/inspector@2.21.0 --cli \
     uv run --package vitools-<tool> <mcp-binary> \
     --method tools/list --format json
   ```

5. When the `claude` or `agy` CLIs are installed on the workstation, run
   native client validators as an additional signal (not a hard gate;
   correction 8):

   ```sh
   claude plugin validate --strict ./plugins/<tool>
   agy plugin validate --strict ./plugins/<tool>
   ```

## Bundled Resources

- `references/harness-validation-rules.md`: failure catalog and fixes for
  strict validation errors, smoke failures, and drift across all eight
  harnesses.
- `agents/openai.yaml`: Codex skill picker display metadata.
