# Adapter Mapping Matrix — manifest field -> harness output

Source of truth: the eight adapter modules under
`packages/vitools-core/src/vitools_core/adapters/` plus the shared helpers in
`adapters/common.py`. This matrix summarizes what M2 implemented; items
marked "inference" are reasonable readings of the RFC that have NOT been
validated against live client schemas (recorded in docs/decisions.md).

## Universal rules (all eight harnesses)

| Manifest field | Generated value |
| :-- | :-- |
| `runtime.git_repo` + `runtime.git_ref` + `runtime.package_dir` | launch source `git+<repo>@<ref>#subdirectory=<dir>`; `git_ref` must be `<tool>-v<version>` (correction 20) |
| launch command | bare `uvx` (RFC 1.3), args `["--from", <source>, <mcp-binary>]`; never `${PLUGIN_ROOT}`-style variables |
| `author` | only `name` + optional `url` are emitted; `email` is never copied into generated files |
| skills + assets | byte-identical file copies into `plugins/<slug>/skills/<name>/` and `plugins/<slug>/assets/`; zero symlinks |
| determinism | UTF-8, LF, fixed JSON key order (insertion order, not sort_keys), no timestamps; `.generated.sha256` lists every bundle file except itself (correction 19) |
| targets | a harness emits files only when its id is in `adapters.targets` (intersected with the catalog's `enabled_harnesses`) |

## Per-harness mapping

| Harness id | Files owned | Notes |
| :-- | :-- | :-- |
| `agent-plugins` | `plugins/<slug>/plugin.json`, `mcp.json` | Closed Agent Plugins 1.0.0 schemas; no top-level `displayName`; `mcp.json` has no timeout field (correction 7). Root envelope emitted when `agent-plugins` OR `mistral-vibe` is targeted |
| `mistral-vibe` | `.vibe-plugin/` marker files + root extension `ai.mistral.vibe` | Extension requires `schemaVersion: 1`, `displayName`, `toolNamespace` (correction 1). Standalone config carries `startup_timeout_sec` / `tool_timeout_sec` (correction 4) |
| `claude-code` | `.claude-plugin/plugin.json`, `.mcp.json`, root `marketplace.json`, `adapters/configs/claude-code.mcp.json` | Per-server `timeout` in milliseconds (correction 5); no `version` in marketplace plugin entries (correction 6); `MCP_TIMEOUT=60000` documented in docs/install.md |
| `codex` | `.codex-plugin/plugin.json`, `adapters/configs/codex.config.toml` | Display fields nest under `extensions."com.openai".interface` (correction 2); asset paths start with `./` |
| `cursor` | `.cursor-plugin/plugin.json`, root `marketplace.json`, `adapters/configs/cursor.mcp.json`, `cursor-deeplinks.md` | Marketplace requires `name`, `owner.name`, `plugins[]` with `name`/`source`; description/version under `metadata` (correction 9). Deeplinks are Base64 (inference) |
| `antigravity` | `.antigravity-plugin/plugin.json`, `plugins/<slug>/mcp_config.json`, `adapters/configs/antigravity.mcp_config.json` | `timeoutSeconds` = max(connect, call) (correction 8); `mcp_config.json` sits at the plugin root, not inside `.antigravity-plugin/`; display_name forbidden prefixes/suffixes enforced by the schema |
| `opencode` | `adapters/configs/opencode.jsonc` | `timeout` is an object in milliseconds: `startup` and `catalog` = `startup_timeout_seconds * 1000`, `execution` = `timeout_seconds * 1000` (correction 3); servers under `mcp.servers.<id>` |
| `skills-sh` | root `skills.sh.json` | `$schema` `https://skills.sh/schemas/skills.sh.schema.json`; `groupings[]` with `title`, `description`, `skills` (correction 10) |

## Timeouts summary

| Manifest field | claude-code | codex | cursor | mistral-vibe | antigravity | opencode |
| :-- | :-- | :-- | :-- | :-- | :-- | :-- |
| `startup_timeout_seconds` | connect budget (ms) | startup (ms) | connect (ms) | `startup_timeout_sec` | part of `timeoutSeconds` max | `startup` + `catalog` (ms) |
| `timeout_seconds` | call `timeout` (ms) | execution (ms) | call (ms) | `tool_timeout_sec` | part of `timeoutSeconds` max | `execution` (ms) |

Agent Plugins `mcp.json` carries NO timeout field (closed schema,
correction 7); docs/install.md warns about default client limits and against
enabling plugin + standalone server together.

## Not verified

- The exact field sets of `.claude-plugin/plugin.json`,
  `.codex-plugin/plugin.json`, and `.cursor-plugin/plugin.json` are
  inferences from the RFC; no live client schema validated them (M2
  decision).
- No harness client was run on the build machine; see docs/install.md for
  the tested-locally vs not-verified legend.
