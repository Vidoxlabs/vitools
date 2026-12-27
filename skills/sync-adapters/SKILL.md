---
name: sync-adapters
description: >-
  This skill should be used when a contributor or agent asks to "sync vitools
  adapters", "regenerate plugin.json or marketplace.json", "update install
  configs and Cursor deeplinks", "fix adapter drift", or run "vitools sync"
  or "vitools configs". Compiles vitool.toml and bundle.toml manifests plus
  skills/ into plugins/, root marketplaces, skills.sh.json, and
  adapters/configs/ deterministically.
license: MIT
compatibility: Requires Python 3.12+ and the uv workspace in the ViTools repository.
metadata:
  author: Vioxniv
  version: "0.1.0"
  category: meta-authoring
---

# Synchronize Multi-Harness Adapters

## Purpose

Deterministically compile every `packages/*/vitool.toml` and
`bundles/*/bundle.toml` manifest plus canonical `skills/*/` folders into
multi-harness plugin bundles, root marketplace catalogs, `skills.sh.json`,
and standalone client configurations without manual drift.

## Generated Targets

1. Per-unit directory `plugins/<slug>/`:
   - `plugin.json` and `mcp.json` targeting Agent Plugins `1.0.0` (closed
     schemas; no `1.1.0`-only top-level keys such as `displayName`).
   - `.claude-plugin/plugin.json` and `.mcp.json` for Claude Code.
   - `.codex-plugin/plugin.json` for OpenAI Codex and ChatGPT Workspace
     GitHub imports.
   - `.cursor-plugin/plugin.json` for Cursor Marketplace imports.
   - `.antigravity-plugin/plugin.json` and `mcp_config.json`
     (`timeoutSeconds`) for Google Antigravity.
   - `skills/<skill>/` and `assets/` populated via byte-identical file
     copies (zero symbolic links or junctions).
   - `.generated.sha256` recording SHA-256 hashes of every generated file in
     the bundle.
   - `README.md` summarizing the unit.
2. Root catalogs: `.claude-plugin/marketplace.json`,
   `.cursor-plugin/marketplace.json`, `.agents/plugins/marketplace.json`,
   and `skills.sh.json`.
3. Standalone configs under `adapters/configs/`: `claude-code.mcp.json`,
   `codex.config.toml`, `cursor.mcp.json`, `cursor-deeplinks.md`,
   `mistral-vibe.config.toml`, `antigravity.mcp_config.json`, and
   `opencode.jsonc`.
4. `docs/catalog.md` and the bundled schema copies under
   `packages/vitools-core/src/vitools_core/schemas/`.

## Synchronization Procedure

1. Confirm all changes were authored inside `packages/<tool>/vitool.toml`,
   `bundles/<bundle>/bundle.toml`, or `skills/<skill>/`, never in generated
   directories. Note that the M3 scaffolders (`vitools new`, `new-skill`,
   `new-bundle`, `bump`) already re-run the generator after writing.
2. Run the generator from the repository root:

   ```sh
   uv run vitools sync
   ```

   Use `uv run vitools sync --dry-run` to preview writes without touching
   disk. `sync` removes stale generated files only when a previous
   `.generated.sha256` or the generator lists them (correction 28); an
   unknown file inside a generated folder stops the run, named, exit 1.
3. Verify zero drift across all generated surfaces:

   ```sh
   uv run vitools validate --check-drift
   ```

4. Print the standalone client configs (nothing is written to user config
   folders) with `uv run vitools configs`, or print local-development
   overrides that run uncommitted code with `uv run vitools configs --local`.
5. Inspect `git diff` on `plugins/ adapters/configs/ .claude-plugin/
   .cursor-plugin/ .agents/ skills.sh.json` against
   `references/adapter-mapping-matrix.md` to confirm synchronized versions,
   `git_ref` tags (`<tool>-v<version>`, correction 20), timeouts, and tool
   names.

## Bundled Resources

- `references/adapter-mapping-matrix.md`: field-by-field mapping rules from
  the manifests to all eight target formats and Base64 Cursor deeplinks.
- `agents/openai.yaml`: Codex skill picker display metadata.
