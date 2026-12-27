---
name: create-vitool
description: >-
  This skill should be used when a contributor or agent asks to "create a new
  vitool", "scaffold a tool in vitools", "add an MCP server to vitools",
  "add a skill to a vitools tool or bundle", or run "vitools new",
  "vitools new-skill", "vitools new-bundle", or "vitools bump". Scaffolds a
  canonical packages/<name>/ package, vitool.toml manifest, companion skill,
  and PNG logos that pass strict validation immediately.
license: MIT
compatibility: Requires Python 3.12+ and the uv workspace in the ViTools repository.
metadata:
  author: Vioxniv
  version: "0.1.0"
  category: meta-authoring
---

# Create a New ViTool

## Purpose

Scaffold a new multi-harness tool inside the ViTools repository that compiles
cleanly across Claude Code, OpenAI Codex, Cursor, Mistral Vibe, Google
Antigravity, OpenCode, Agent Plugins 1.0.0, and skills.sh without duplicating
business logic.

## Architectural Boundaries

1. Place all runtime source code inside `packages/<name>/src/<python_pkg>/`.
2. Declare zero internal workspace runtime dependencies in
   `packages/<name>/pyproject.toml` so `uvx --from "git+<repo>@<tag>#subdirectory=packages/<name>"`
   builds standalone.
3. Target `mcp>=2.2.0,<3.0.0` using `from mcp.server import MCPServer` and
   `from mcp.server.mcpserver.exceptions import ToolError`. Never import the
   removed `mcp.server.fastmcp` module.
4. Direct all server logging to stderr. Never write non-JSON-RPC output to
   stdout.
5. Never hand-edit files under `plugins/`, `.claude-plugin/`,
   `.cursor-plugin/`, `.agents/plugins/`, or `adapters/configs/`; generate
   them exclusively from the authored manifests.

## Step-by-Step Scaffolding Procedure

1. Inspect existing packages under `packages/`, bundles under `bundles/`, and
   skills under `skills/` to confirm no colliding slug exists.
2. Run the deterministic scaffolder from the repository root:

   ```sh
   uv run vitools new <tool-name> --display-name "<Display Name>" --description "<description>" --with-mcp --with-cli
   ```

   The display name must not start with `Antigravity`, `Gemini`, `Claude`, or
   `Cursor`, and must not end with `Plugin` or `MCP`. The description must be
   third-person prose without second-person pronouns; strict validation
   rejects them. Without `--with-mcp` / `--with-cli` no entrypoint is
   scaffolded and the manifest carries an empty `[entrypoints]` table.
3. The scaffolder writes `packages/<tool-name>/` (`pyproject.toml`,
   `vitool.toml`, `LICENSE`, the `src` package, a minimal test, and
   `assets/logo.png` + `assets/logo-antigravity.png` 512x512 PNGs, the
   antigravity variant with ~10% transparent padding) plus
   `skills/<tool-name>/SKILL.md`, claims the companion skill with role
   `tool-usage`, and re-runs the generator so generated files stay
   consistent. Validation passes immediately with no hand edits.
4. Complete `packages/<tool-name>/vitool.toml` using
   `references/manifest-contract.md`: configure `[runtime]` platform markers
   and optional system binaries; configure `[entrypoints.cli]` and
   `[entrypoints.mcp]` binaries, timeouts, and tool names (1-44 characters);
   declare `[permissions]` including the `env_optional` list; link companion
   skills under `[[skills]]`.
5. Implement pure domain logic first, then bind thin CLI (`cli.py`) and MCP
   (`mcp_server.py`) entrypoints following `references/mcp-v2-rules.md` and
   `assets/mcp_server.py.tmpl`.
6. Add further skills with:

   ```sh
   uv run vitools new-skill <skill-name> --into <tool-or-bundle-slug> --description "<description>"
   ```

   Tools claim new skills with role `tool-usage`; bundles with role
   `meta-authoring`. Create skills-only bundles with:

   ```sh
   uv run vitools new-bundle <bundle-name> --display-name "<Display Name>" --description "<description>"
   ```

7. Bump every authored version field together (manifest version, pyproject
   version, `git_ref`, package `__version__`) and re-run the generator with:

   ```sh
   uv run vitools bump <tool-name> <new-version>
   ```

   Release tags follow the per-tool form `<tool>-v<version>` (correction 20).
   For tools with `launch_strategy = "uvx-git"`, `runtime.git_ref` must equal
   that tag — the validator enforces the match for `uvx-git` tools only (other
   launch strategies are not checked).
8. Update the workspace lockfile via `uv lock` and
   `uv sync --all-packages` at the repository root.
9. Run the sync-adapters and validate-vitool procedures to compile harness
   manifests and verify contract compliance.

## Bundled Resources

- `references/manifest-contract.md`: complete field reference for
  `vitool.toml` and `schemas/vitool.schema.json`.
- `references/mcp-v2-rules.md`: MCP Python SDK v2 `MCPServer`,
  `ToolAnnotations`, output schemas, and `ToolError` patterns verified
  against mcp 2.4.1.
- `assets/vitool.toml.tmpl`: base manifest template mirrored by
  `vitools new`.
- `assets/mcp_server.py.tmpl`: stdout-safe MCP v2 server skeleton mirrored by
  `vitools new --with-mcp`.
- `agents/openai.yaml`: Codex skill picker display metadata.
