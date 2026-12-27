# ViTools installation guide

Per-harness install, update, verify, and remove instructions for the generated
ViTools plugins (`plugins/<slug>/`) and standalone MCP configs
(`adapters/configs/`). All generated files come from `uv run vitools sync`; never
edit them by hand. Examples below use the real catalog units `yt-md` (tool) and
`vitools-meta` (skills-only bundle); substitute your own slug where different.

> **Pre-release warning (correction 21).** Installs do **not** work yet. Every
> stdio server launches via
> `uvx --from git+https://github.com/Vioxniv/vitools.git@<git_ref>#subdirectory=packages/<slug> <binary>`,
> which requires (a) the repository to be **public** and (b) a per-tool git tag
> (`<tool>-v<version>`, e.g. `yt-md-v0.1.0`) to exist. Until both are true,
> `uvx` cannot fetch the package and every install below fails at launch. Local
> proof before release (correction 21):
> `uvx --from "git+file:///abs/path/to/vitools@<ref>#subdirectory=packages/<slug>" <binary>`.

## What was tested locally vs. not verified

- **Tested locally (M2, this repo):** generated file shapes (every JSON parses
  with `json.loads`, every TOML with `tomllib`), golden files compared
  byte-for-byte, the Cursor deeplink base64 round-trip, all timeout mappings,
  determinism (`sync` twice produces identical bytes), drift detection, and
  stale-file safety. See `packages/vitools-core/tests/test_generator.py`.
- **Not verified:** no harness client was installed or run on the build machine.
  Every install/update/verify/remove command below is taken from
  `docs/vitools-rfc.md` §1.2 and the official docs it cites; none was executed
  against a live client. The exact field schemas of `.claude-plugin/plugin.json`,
  `.codex-plugin/plugin.json`, and `.cursor-plugin/plugin.json` are reasonable
  inferences from the RFC, **not** validated against the live client schemas.

Reference specs: Agent Skills <https://agentskills.io/specification>, Agent
Plugins <https://agent-plugins.org/specification>, `npx skills`
<https://github.com/vercel-labs/skills>.

## Base install vs. the `[asr]` speech extra (yt-md, round-2 M2)

`yt-md` ships two install forms. Every generated config installs the **base**
by default; the speech libraries live in the optional `[asr]` extra.

| Form | What it installs | Installed size | Compressed download size |
| :-- | :-- | :-- | :-- |
| Base (default) | captions, metadata, doctor, CLI, MCP server, `yt-dlp` | **57 MiB** (fresh venv `du`, macOS arm64, measured 2026-12-27) | **~18 MB** (sum of wheel Content-Lengths, same env) |
| `[asr]` extra | base + `mlx-whisper` (macOS arm64) or `faster-whisper` (other platforms) | **~1.1 GiB total** — the extra adds **~1087 MiB** (du delta of the two fresh venvs) | **~314 MB total** (~296 MB for the extra) |

Linux x86_64 was measured by **resolution dry-run only** (no Docker on the
build machine, so no real Linux install): base resolves 42 packages / ~19 MB
download; with `[asr]` 56 packages / ~134 MB download (adds `faster-whisper`
+ `onnxruntime`). Linux **installed** size is **not verified**.

To print standalone configs that include the extra, thread it through:

```sh
uv run vitools configs --extra yt-md:asr
```

Every harness whose standalone config carries a server entry then emits the
PEP 508 direct-reference install form (verified to resolve with `uvx` against
a `git+file://` remote):

```sh
uvx --from "vitools-yt-md[asr] @ git+https://github.com/Vioxniv/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md" yt-md-mcp
```

Affected files: `adapters/configs/claude-code.mcp.json`,
`cursor.mcp.json` (+ `cursor-deeplinks.md`), `codex.config.toml`,
`mistral-vibe.config.toml`, `antigravity.mcp_config.json`, `opencode.jsonc`.
Without the extra, an ASR fallback request (captions unavailable +
`max_tier="asr"`) fails fast with `YT_ASR_NOT_INSTALLED` (exit 6) **before any
audio download**; the error remediation and `yt_doctor`'s `asr.fix_command`
give the exact command above. Captions-only use never needs the extra, and
`yt_doctor` reports `asr.status` as `installed` / `not_installed` /
`unsupported_platform` (Intel macOS) with its `fix_command`.

## Timeout behavior per harness

| Harness | Where the timeout lives | Value emitted by `sync` | Client default if unset |
| :-- | :-- | :-- | :-- |
| Claude Code | `.mcp.json` / `claude-code.mcp.json` per-server `timeout` (ms) | `timeout_seconds * 1000` (correction 5) | `MCP_TIMEOUT` 30 s local / 60 s remote |
| Codex | `codex.config.toml` `startup_timeout_sec` / `tool_timeout_sec` | manifest values (s) | 10 s startup / 60 s tool |
| Cursor | **none** in Cursor files (correction 5) | — | client default |
| Mistral Vibe | plugin `mcp.json`: **none** (correction 7); standalone `mistral-vibe.config.toml` `startup_timeout_sec` / `tool_timeout_sec` | manifest values (s) in standalone | 60 s per call for plugin-installed servers |
| Antigravity | `mcp_config.json` `timeoutSeconds` | `max(startup_timeout_seconds, timeout_seconds)` (correction 8) | 180 s per call / 300 s connect |
| OpenCode | `opencode.jsonc` `timeout` object (ms) | `{startup, catalog: startup*1000, execution: timeout*1000}` (correction 3) | ~2 s uncached startup; older v1.1.21 needs a global timeout (RFC §1.3, issue #8701) |

## Read first: correction-7 warnings

The root Agent Plugins `mcp.json` uses a **closed schema with no timeout field**
(correction 7). Consequently:

1. **Client default limits apply** to plugin-installed servers (e.g. 60 s per
   call in Mistral Vibe). A long local transcription can be cut off mid-call.
2. **For long local transcription, use the standalone config or the CLI
   instead** of the plugin — the standalone configs (`adapters/configs/`)
   carry explicit per-server timeouts.
3. **Never enable the plugin and the standalone server for the same tool at the
   same time** — that registers the same tools twice (duplicate tool
   registration).

For Claude Code slow first starts (cold `uvx` cache), raise the client timeout,
and set `MCP_TIMEOUT=60000` (correction 5):

```sh
export MCP_TIMEOUT=60000
```

## Claude Code

- **Install:** `claude plugin marketplace add Vioxniv/vitools`, then
  `claude plugin install yt-md@vitools` (or `vitools-meta@vitools` for the
  skills-only bundle).
- **Update:** `claude plugin update yt-md@vitools` (after a new per-tool tag).
- **Verify:** `claude plugin list`; the tool's skills appear under
  `<plugin>:<skill>` (e.g. `yt-md:yt-md`) and its MCP tools are prefixed by
  the plugin.
- **Remove:** `claude plugin uninstall yt-md@vitools`.
- **Timeout:** per-server `timeout` (ms) is set in `.mcp.json`; see the table and
  `MCP_TIMEOUT=60000` above. *Command source: RFC §1.2; not run locally.*

## Codex

- **Install:** `codex plugin marketplace add https://github.com/Vioxniv/vitools`,
  then `codex plugin add yt-md@vitools`.
- **Update:** re-run `codex plugin add yt-md@vitools` after a new tag.
- **Verify:** `codex plugin list`; Codex reads display fields from
  `extensions["com.openai"].interface` in the root `plugin.json` when present,
  otherwise from `.codex-plugin/plugin.json` (the two are generated from one
  function and never disagree — correction 2).
- **Remove:** `codex plugin remove yt-md@vitools`.
- **Standalone:** merge `adapters/configs/codex.config.toml` into
  `~/.codex/config.toml`; it sets explicit `startup_timeout_sec` /
  `tool_timeout_sec` and forwards optional env var **names** (never values).
  *Command source: RFC §1.2; not run locally.*

## Cursor

Cursor has two distinct install paths (RFC §1.3):

- **Free / Pro (local):** copy `plugins/yt-md/` into
  `~/.cursor/plugins/local/yt-md/`, or open a one-click deeplink from
  `adapters/configs/cursor-deeplinks.md`
  (`cursor://anysphere.cursor-deeplink/mcp/install?name=...&config=...`). For a
  standalone server, copy `adapters/configs/cursor.mcp.json` into
  `~/.cursor/mcp.json`.
- **Teams / Enterprise (marketplace):** import the team marketplace from the
  GitHub repo (GitHub-repo Team Marketplace imports are restricted to
  Teams/Enterprise plans; Teams plans are limited to 1 team marketplace).
- **Update:** re-copy the plugin folder or re-open the deeplink after a new tag.
- **Verify:** the MCP server appears in Cursor's MCP settings; approval prompts
  are prefixed `plugin-<plugin>-<server>`.
- **Remove:** delete `~/.cursor/plugins/local/yt-md/` (Free/Pro) or remove the
  marketplace entry (Teams/Enterprise).
- **Timeout:** Cursor files carry **no** timeout field (correction 5); client
  defaults apply. *Command source: RFC §1.2/§1.3; not run locally.*

## Mistral Vibe

- **Install:** Vibe loads Agent Plugins directories directly. Point Vibe at
  `plugins/yt-md/` (native Agent Plugins folder) or use `/vibe:import`. Vibe
  requires a root Agent Plugins `plugin.json` in multi-marker folders, which
  `sync` generates (RFC §1.3).
- **Standalone:** drop `adapters/configs/mistral-vibe.config.toml` into
  `~/.vibe/config.d/vitools.toml`; Vibe merges it below `~/.vibe/config.toml`
  without clobbering UI-saved settings. It sets explicit `startup_timeout_sec`
  and `tool_timeout_sec` (correction 4).
- **Verify:** the tool namespace is the slug with underscores (e.g. `yt_md`,
  correction 1); tools appear under that namespace.
- **Remove:** remove the plugin folder or the `config.d` fragment.
- **Timeout:** plugin-installed servers use the client default (60 s per call)
  because the plugin `mcp.json` has no timeout field (correction 7) — see the
  correction-7 warnings above. *Command source: RFC §1.2; not run locally.*

## Google Antigravity

- **Install:** place `plugins/yt-md/` in `.agents/plugins/yt-md/` (workspace)
  or `~/.gemini/config/plugins/yt-md/` (global), or use `agy mcp add`.
- **Verify:** Antigravity reads `.antigravity-plugin/plugin.json` before the root
  `plugin.json`; bundled tools are prefixed `<plugin>_<tool>`.
- **Remove:** delete the plugin folder.
- **Timeout:** `mcp_config.json` sets `timeoutSeconds = max(startup, timeout)`
  (correction 8). Antigravity documents that some warnings are expected in
  multi-harness folders (e.g. an ignored `.mcp.json`); `agy plugin validate
  --strict` is **not** a hard gate — fail only on errors and on warnings outside
  a short commented allow-list (correction 8). *Command source: RFC §1.2; not
  run locally.*

## OpenCode

- **Install (standalone):** merge `adapters/configs/opencode.jsonc` into
  `opencode.json(c)` or `~/.config/opencode/opencode.jsonc`; servers sit under
  `mcp.servers.<id>` with `"type": "local"`, a string-array `command`,
  `codemode: false`, and a millisecond `timeout` object (correction 3).
- **Install (skills):** `npx skills add Vioxniv/vitools --skill yt-md` (or
  `--skill roblox-video-miner`, `--skill create-vitool`, etc.).
- **Verify:** `opencode mcp list`.
- **Remove:** remove the `mcp.servers.<id>` entry.
- **Timeout:** the `timeout` object sets `startup`/`catalog`/`execution` in ms.
  Older OpenCode v1.1.21 releases also require a global timeout for multi-minute
  tools (RFC §1.3, issue #8701) — **not verified** against a live client.
  *Command source: RFC §1.2; not run locally.*

## Generic Agent Plugins clients

Any client implementing the Agent Plugins 1.0.0 spec
(<https://agent-plugins.org/specification>) can load `plugins/yt-md/` or
`plugins/vitools-meta/` directly:
the root `plugin.json` and `mcp.json` conform to the closed 1.0.0 schemas
(`$schema`, `name`, `version`, `description`, `author`, `homepage`,
`repository`, `license`, `keywords`, `extensions`; and `$schema` +
`mcpServers` with explicit `"type": "stdio"` and no timeout field). If one MCP
server fails to start, a conformant client isolates the failure and still loads
the plugin's skills. *Not run against a live generic client.*

## `npx skills`

- **Install a skill:** `npx skills add Vioxniv/vitools --skill yt-md` (real
  skills: `yt-md`, `roblox-video-miner`, `create-vitool`, `sync-adapters`,
  `validate-vitool`).
- **Registry:** the root `skills.sh.json` (correction 10) groups the repo's
  skills with their paths for `npx skills` / skills.sh
  (<https://github.com/vercel-labs/skills>); `$schema` is
  `https://skills.sh/schemas/skills.sh.schema.json`.
- **Update / remove:** re-run `npx skills add` after a new tag; remove via the
  skills CLI. *Command source: RFC §1.1/§1.2; not run locally.*
