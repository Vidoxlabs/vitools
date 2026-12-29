# ViTools installation guide

Per-harness install, update, verify, and remove instructions for the generated
ViTools plugins (`plugins/<slug>/`) and standalone MCP configs
(`adapters/configs/`). All generated files come from `uv run vitools sync`; never
edit them by hand. Examples below use the real catalog units `yt-md` (tool) and
`vitools-meta` (skills-only bundle); substitute your own slug where different.

> **Pre-release warning (correction 21).** Installs do **not** work yet. Every
> stdio server launches via
> `uvx --from git+https://github.com/Vidoxlabs/vitools.git@<git_ref>#subdirectory=packages/<slug> <binary>`,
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
- **Tested against REAL clients (round-2 M3, 2026-12-27, macOS arm64):** the
  pinned clients below were downloaded from their official registries and run
  against the real generated files in an isolated temporary home (no sign-in,
  no API key) via `uv run vitools clients`:

  | Client (pinned in `clients.toml`) | What the real client proved |
  | :-- | :-- |
  | Claude Code 2.1.358 | `plugin validate --strict` passes on the root marketplace and both plugins; local marketplace add + install of `yt-md@vitools` and `vitools-meta@vitools`; `plugin list --json` reports both with version 0.1.0, enabled, and the `yt-md` MCP server (uvx + args + timeout 600000); `plugin details` reports all 5 skills. The generated `.claude-plugin/icon.png` and README install line satisfy the validator (no ICON_MISSING warning, no README advice). |
  | Codex 0.180.0 | Local marketplace add + `plugin add` of both plugins; `plugin list --json` reports both (version, enabled, installPolicy AVAILABLE / authPolicy ON_INSTALL — echoing the generated marketplace entries); `mcp list --json` reports the `yt-md` server enabled, launched via `uvx` from the plugin's `.mcp.json`. |
  | OpenCode 1.19.6 | The generated `adapters/configs/opencode.jsonc` (V2 `mcp.servers.<id>` shape) is ACCEPTED (server registered); with the `vitools configs --local` command in a temp project config, `opencode mcp list` reports `yt-md` **connected** — a real MCP handshake through the client. |
  | Mistral Vibe 3.2.9 | Runs credential-free; the generated `mistral-vibe.config.toml` VALIDATES against Vibe's own `vibe config schema`. Plugin loading is NOT verifiable without sign-in — see `docs/manual-checks.md`. |

- **Not verified:** Cursor and Antigravity have no automated credential-free
  client (manual procedures in `docs/manual-checks.md`); Vibe plugin loading
  (needs sign-in); actual server connections through the committed configs
  fail pre-release by design (correction 21: the repo is private and untagged,
  so `uvx --from git+https://...` cannot fetch yet — the OpenCode connection
  test therefore uses the local-workspace command). The OpenCode V2-shape
  version boundary (1.18.25+) is owner-provided context; only 1.19.6 was
  executed here.

Reference specs: Agent Skills <https://agentskills.io/specification>, Agent
Plugins <https://agent-plugins.org/specification>, `npx skills`
<https://github.com/vercel-labs/skills>.

## `vitools clients` — real client checks (round-2 M3)

```sh
uv run vitools clients              # every client pinned in clients.toml
uv run vitools clients --client codex   # one client
```

- **What it does:** downloads each pinned client from its official registry
  (versions pinned in the repo-root `clients.toml` — the single source of
  truth for the command, CI, and these docs) and runs it against the REAL
  generated files of this repository, printing ONE table:
  `client | version | result (pass / fail / not available / not verified) | detail`.
- **Isolation (owner limit 8):** every client subprocess runs with `HOME`,
  `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME`,
  `XDG_CACHE_HOME` (and the npm/uv caches) pointing at a fresh per-run
  temporary directory that is deleted afterwards; credential-like environment
  variables are stripped. NO sign-in, NO API key, NO token — the user's real
  config folders are never read or written.
- **Exit codes:** 0 when no available client failed, 1 when any available
  client failed, 2 on bad usage. A client that cannot run here (missing
  npx/uvx, no network, registry missing the pinned version) reports
  "not available" — not a failure. "not verified" (Vibe plugin loading) is
  also not a failure; it names what remains manually checked.
- **Why separate from `vitools check`:** `check` is fully OFFLINE (lint,
  types, tests, validate, drift, smoke against workspace packages). `clients`
  needs network to download the pinned clients, so CI runs it in a separate
  `clients` job (ubuntu-latest only) — the `verify` matrix never runs clients.
  The workflow also has a weekly `schedule:` trigger; **GitHub only starts
  scheduled runs once the workflow file is on the default branch (`main`)** —
  until this branch merges, the schedule does not fire.
- **Cost:** first runs download the client packages into the per-run temporary
  cache (minutes); the OpenCode connection test additionally syncs the local
  workspace venv via `uv run --directory <repo>` (writes only gitignored
  `.venv`/cache content).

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
uvx --from "vitools-yt-md[asr] @ git+https://github.com/Vidoxlabs/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md" yt-md-mcp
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

## The `[sheets]` sync extra (yt-md, round-3 M5)

`yt-md sheets sync` (CLI-only) syncs the Research Reference Table to Google
Sheets and uploads transcript notes to Google Drive. It lives in the optional
`[sheets]` extra — the base install never imports its libraries and the
command fails fast without them.

| Form | What it installs | Installed size | Compressed download size |
| :-- | :-- | :-- | :-- |
| Base (default) | captions, metadata, doctor, CLI, MCP server, `yt-dlp` | **57.0 MiB** (fresh venv `du -sk`, macOS arm64, measured 2026-12-27) | ~18 MB (round-2 M2 measurement) |
| `[sheets]` extra | base + `google-auth` (+ `pyasn1`, `pyasn1-modules`) | **59.7 MiB total** — the extra adds **~2.7 MiB** (du delta of two fresh venvs measured immediately after install) | **~0.55 MB for the extra** (sum of wheel Content-Lengths: google-auth 283 kB + pyasn1 85 kB + pyasn1-modules 181 kB) |

`requests` is already present transitively (via `youtube-transcript-api`), so
the extra's real delta is `google-auth` 2.63.7 + `pyasn1` 0.6.5 +
`pyasn1-modules` 0.4.2 — no `google-api-python-client`, no `gspread`.
Measurement method: two fresh `uv venv --python 3.12` environments, `du -sk`
immediately after `uv pip install ./packages/yt-md` (58364 KB) vs
`uv pip install "./packages/yt-md[sheets]"` (61084 KB) = 2720 KB delta;
download size = HEAD Content-Length of the three added wheel URLs from a
cold-cache `uv pip install -v` log.

To print standalone configs that include the extra:

```sh
uv run vitools configs --extra yt-md:sheets
uvx --from "vitools-yt-md[sheets] @ git+https://github.com/Vidoxlabs/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md" yt-md
```

Configuration (CLI argument wins over the env var; neither set is a clean
exit-2 error before any network):

| Flag | Env var | Purpose |
| :-- | :-- | :-- |
| `--spreadsheet-id` | `YT_MD_SHEETS_SPREADSHEET_ID` | Target spreadsheet ID |
| `--drive-folder-id` | `YT_MD_DRIVE_FOLDER_ID` | Target Drive folder ID |
| `--credentials` | `YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON` | Service-account JSON key file path (the file is the secret; never commit it) |

The spreadsheet and Drive folder must be shared with the service-account
email. Without the extra, `yt-md sheets sync` fails fast with
`YT_SHEETS_NOT_INSTALLED` (exit 6) **before any network activity**; Google
API failures (403/429/5xx, network) map to `YT_SHEETS_SYNC_FAILED` (exit 7).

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

- **Install:** `claude plugin marketplace add Vidoxlabs/vitools`, then
  `claude plugin install yt-md@vitools` (or `vitools-meta@vitools` for the
  skills-only bundle). One step on Claude Code 2.1.275+: each generated plugin
  README carries the line `` `/plugin install <slug> --marketplace Vidoxlabs/vitools` ``
  (owner/repo derived from `catalog.toml`).
- **Update:** `claude plugin update yt-md@vitools` (after a new per-tool tag).
- **Verify:** `claude plugin list`; the tool's skills appear under
  `<plugin>:<skill>` (e.g. `yt-md:yt-md`) and its MCP tools are prefixed by
  the plugin.
- **Remove:** `claude plugin uninstall yt-md@vitools`.
- **Timeout:** per-server `timeout` (ms) is set in `.mcp.json`; see the table and
  `MCP_TIMEOUT=60000` above.
- **Icon:** `sync` emits `plugins/<slug>/.claude-plugin/icon.png` — the unit's
  declared `logo` asset copied byte-identical when it already satisfies the
  client rule (square PNG, 512–2048 px per side, under 2 MB; a non-compliant
  logo fails generation naming the file), or a deterministic generated brand
  tile for units without a logo. Verified against the real 2.1.358 validator
  (no ICON_MISSING warning). *Commands verified against the real client
  2026-12-27 via `vitools clients`.*

## Codex

- **Install:** `codex plugin marketplace add https://github.com/Vidoxlabs/vitools`,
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
  *Marketplace add / plugin add / list / mcp list verified against the real
  client 0.180.0 on 2026-12-27 via `vitools clients`.*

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
  defaults apply. *No automated credential-free Cursor client exists — manual
  procedure in `docs/manual-checks.md`.*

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
  correction-7 warnings above. *Verified against the real client 3.2.9
  2026-12-27: runs credential-free and the generated standalone config
  validates against `vibe config schema`; plugin loading needs sign-in —
  manual five-line check in `docs/manual-checks.md`.*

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
  a short commented allow-list (correction 8). *No automated credential-free
  Antigravity client exists — manual procedure in `docs/manual-checks.md`.*

## OpenCode

- **Version requirement: OpenCode 1.18.25 or later.** The generated
  `adapters/configs/opencode.jsonc` uses the V2 shape (`mcp.servers.<id>`),
  which OpenCode 1.18.25+ accepts and older versions reject (owner-verified
  boundary; executed here against the pinned 1.19.6 — accepted, server
  registered, and a real connection established with the local-workspace
  command via `vitools clients`). Keep the V2 shape; do not downgrade the
  generator to the flat shape.
- **Install (standalone):** merge `adapters/configs/opencode.jsonc` into
  `opencode.json(c)` or `~/.config/opencode/opencode.jsonc`; servers sit under
  `mcp.servers.<id>` with `"type": "local"`, a string-array `command`,
  `codemode: false`, and a millisecond `timeout` object (correction 3).
- **Older OpenCode (before 1.18.25) — flat-shape snippet:** hand-write the
  server entry in the deprecated V1 shape instead of merging the generated
  file (the generator deliberately keeps V2):

  ```jsonc
  {
    "mcp": {
      "yt-md": {
        "type": "local",
        "command": [
          "uvx",
          "--from",
          "git+https://github.com/Vidoxlabs/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md",
          "yt-md-mcp"
        ],
        "enabled": true
      }
    }
  }
  ```

  (Confirmed: 1.19.6 still accepts this flat shape too, but V2 is the
  documented current shape — use it whenever the client version allows.)
- **Install (skills):** `npx skills add Vidoxlabs/vitools --skill yt-md` (or
  `--skill roblox-video-miner`, `--skill create-vitool`, etc.).
- **Verify:** `opencode mcp list`.
- **Remove:** remove the `mcp.servers.<id>` entry.
- **Timeout:** the `timeout` object sets `startup`/`catalog`/`execution` in ms.
  Older OpenCode v1.1.21 releases also require a global timeout for multi-minute
  tools (RFC §1.3, issue #8701) — **not verified** against a live client.
  *Config acceptance and a real local connection verified against 1.19.6 on
  2026-12-27 via `vitools clients`.*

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

- **Install a skill:** `npx skills add Vidoxlabs/vitools --skill yt-md` (real
  skills: `yt-md`, `roblox-video-miner`, `create-vitool`, `sync-adapters`,
  `validate-vitool`).
- **Registry:** the root `skills.sh.json` (correction 10) groups the repo's
  skills with their paths for `npx skills` / skills.sh
  (<https://github.com/vercel-labs/skills>); `$schema` is
  `https://skills.sh/schemas/skills.sh.schema.json`.
- **Update / remove:** re-run `npx skills add` after a new tag; remove via the
  skills CLI. *Command source: RFC §1.1/§1.2; not run locally.*
