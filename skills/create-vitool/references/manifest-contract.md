# Manifest Contract — vitool.toml field reference

Authoritative schema: `schemas/vitool.schema.json` (Draft 2020-12). The
validator loads every `packages/*/vitool.toml` against it; `bundle.toml`
files follow `schemas/bundle.schema.json`. This reference mirrors the schema
as implemented in M1-M3; where the RFC text differs, the schema wins.

## Top level

| Field | Rule |
| :-- | :-- |
| `schema_version` | const `"1.0"` |
| `tool` | required table (see below) |
| `author` | required; `name` required, `url` optional; never commit an `email` |
| `runtime` | required table (tools only) |
| `entrypoints` | required table; may be empty when no entrypoint exists yet |
| `permissions` | required table (tools only) |
| `skills` | optional `[[skills]]` array (see roles below) |
| `adapters` | required; `targets` from the eight-value enum |

## [tool]

| Field | Rule |
| :-- | :-- |
| `name` | `^[a-z0-9]+(-[a-z0-9]+)*$`, max 64 chars; unique across tools AND bundles |
| `display_name` | 2-80 chars; must NOT start with `Antigravity`/`Gemini`/`Claude`/`Cursor` and must NOT end with `Plugin`/`MCP` (Antigravity rule) |
| `version` | SemVer `MAJOR.MINOR.PATCH` with optional `-prerelease`/`+build`; must equal `project.version` in the same package's `pyproject.toml` |
| `description` | 10-1024 chars |
| `short_description` | optional, max 125 chars |
| `license` | const `"MIT"` |
| `category` | free string |
| `keywords` | optional, max 16 |
| `homepage`, `repository` | optional URIs |
| `logo`, `antigravity_logo` | optional paths (scaffolded tools use `assets/logo.png` + `assets/logo-antigravity.png`) |
| `brand_color` | optional `^#[0-9A-Fa-f]{6}$` |
| `suggested_prompts` | optional, max 3 |

## [runtime]

| Field | Rule |
| :-- | :-- |
| `language` | `"python"` implemented; `node`/`rust` are reserved (strict error) |
| `requires_python` | e.g. `">=3.12"` |
| `package_name` | PyPI-style distribution name, e.g. `vitools-<slug>` |
| `package_dir` | e.g. `packages/<slug>` |
| `launch_strategy` | `"uvx-git"` or `"local-uv"` implemented; `uvx-pypi`/`npx` reserved |
| `git_repo` | repository URI used by `uvx --from git+...` |
| `git_ref` | MUST equal `<tool>-v<version>` for `uvx-git` (correction 20; validator rule `git-ref`) |
| `system_dependencies` | optional; `optional_binaries` entries with `name`/`purpose`/`check_cmd` |
| `platforms` | optional per-platform marker tables |

## [entrypoints]

| Table | Fields |
| :-- | :-- |
| `[entrypoints.cli]` | `binary`, `module` (e.g. `<pkg>.cli:main`) |
| `[entrypoints.mcp]` | `server_name` (kebab slug), `binary`, `module`, `transport` (`"stdio"` implemented; `streamable-http` reserved), `startup_timeout_seconds` (min 5, default 60), `timeout_seconds` (min 10, default 300), `tools` (each `^[a-zA-Z0-9_-]{1,44}$`) |

The smoke gate asserts tool-list parity: the set of tools advertised by
`tools/list` must equal `entrypoints.mcp.tools` exactly.

## [permissions]

Required keys: `network_outbound`, `filesystem_read`, `filesystem_write`,
`executes_subprocesses`, `untrusted_output`, `capabilities` (enum `Read` /
`Write` / `Interactive`). Optional: `secrets_required`, `secrets_optional`,
and `env_optional` (correction 23: non-secret env var names the tool reads,
e.g. `YT_MD_WORKSPACE`). Scaffolded tools ship all lists empty except
`filesystem_read = ["workspace"]` and `capabilities = ["Read"]`.

## [[skills]]

| Field | Rule |
| :-- | :-- |
| `name` | must equal an existing `skills/<name>/` folder containing `SKILL.md` |
| `path` | e.g. `skills/<name>` |
| `role` | `tool-usage`, `domain-workflow`, or `meta-authoring` |

Ownership rule: every skill folder must be claimed by EXACTLY ONE tool or
bundle. `vitools new` claims the companion skill with `tool-usage`;
`vitools new-skill --into <tool>` uses `tool-usage`, `--into <bundle>` uses
`meta-authoring`.

## [adapters]

`targets` items enum (eight values, binding M1 addition):
`claude-code`, `codex`, `cursor`, `mistral-vibe`, `antigravity`, `opencode`,
`agent-plugins`, `skills-sh`. Scaffolded units target all eight.

## bundle.toml differences

`bundles/<slug>/bundle.toml` uses a `[bundle]` table with the same display
fields (no `runtime`/`entrypoints`/`permissions`), optional `skills`
(an empty bundle is valid since M3: `vitools new-bundle` scaffolds before
any skill exists; `vitools new-skill --into` appends the first `[[skills]]`
entry), required `author` (`name` + optional `url` only), and `adapters`.
