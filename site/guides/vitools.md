---
title: ViTools
summary: One authored tool and skill core compiled deterministically for eight coding harnesses.
status: pre-release
reading_time: 4 min
visuals:
  - vitools/banner-dark.svg
  - vitools/banner-light.svg
  - vitools/cover-dark.svg
  - vitools/cover-light.svg
  - vitools/how-it-works-dark.svg
  - vitools/how-it-works-light.svg
  - vitools/spot-sync-dark.svg
  - vitools/spot-sync-light.svg
  - vitools/social-dark.png
---

# ViTools

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../visuals/vitools/cover-dark.svg">
  <img src="../visuals/vitools/cover-light.svg" alt="ViTools cover showing one authored source block splitting across a violet seam into eight harness target plates." width="1280" height="720">
</picture>

ViTools is an MIT-licensed monorepo of multi-harness agent plugins, Model Context Protocol (MCP) servers, and portable Agent Skills. Each tool and skill is authored once, then compiled by `uv run vitools sync` into native plugin bundles, marketplace catalogs, and standalone MCP configs for eight coding assistants.

> **Pre-release notice:** Remote install commands do not work for other people yet. The repository must be public and have a per-tool release tag (`<tool>-v<version>`, such as `yt-md-v0.1.0`) before `uvx` can install from GitHub. Everything runs locally from source today.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../visuals/vitools/how-it-works-dark.svg">
  <img src="../visuals/vitools/how-it-works-light.svg" alt="ViTools compiler pipeline diagram: Author once, Validate, Compile, and Install natively across eight coding harnesses." width="1120" height="340">
</picture>

1. **Author once:** keep tool code and `vitool.toml` under `packages/`, skills under `skills/`, bundles under `bundles/`, and repository metadata in `catalog.toml`.
2. **Validate:** `uv run vitools validate --strict` checks schemas, version agreement, standalone package isolation, skill rules, ownership, symlinks, and secret patterns.
3. **Compile:** `uv run vitools sync` runs pure per-harness adapters and emits deterministic UTF-8/LF files plus a `.generated.sha256` manifest per plugin.
4. **Install natively:** each supported harness reads its own generated plugin folder, marketplace catalog, standalone config, or skills registry entry.

## What is in the catalog

| Slug | Kind | Version | Summary | Skills |
| :-- | :-- | :-- | :-- | :-- |
| `yt-md` | tool | `0.1.0` | Captions-first YouTube-to-Markdown notes with explicit trust boundaries and optional local Whisper fallback. | `yt-md`, `roblox-video-miner` |
| `vitools-meta` | bundle | `0.1.0` | Meta-authoring skills for creating, syncing, validating, and illustrating ViTools packages. | `create-vitool`, `sync-adapters`, `validate-vitool`, `tool-visuals` |

## Harness support

Results below come from automated checks recorded in `docs/reports/VITOOLS-02.md` (macOS arm64, isolated temporary home, no credentials, 2026-12-27):

| Harness | Support tier | Pinned version | What was verified |
| :-- | :-- | :-- | :-- |
| Claude Code (`claude-code`) | Tested | `2.1.358` | Strict plugin and marketplace validation, local marketplace add, install, list, and details (all skills). |
| OpenAI Codex (`codex`) | Tested | `0.180.0` | Local marketplace add, plugin add, plugin list, and MCP server registration list. |
| OpenCode (`opencode`) | Tested | `1.19.6` | Generated V2 `mcp.servers.<id>` config accepted and live MCP connection verified via local override. |
| Mistral Vibe (`mistral-vibe`) | Partly tested | `3.2.9` | Generated `mistral-vibe.config.toml` validates against Vibe's own config schema; plugin loading needs sign-in. |
| Cursor (`cursor`) | Not tested | None | Manual procedure only; no automated credential-free client check. |
| Google Antigravity (`antigravity`) | Not tested | None | Manual procedure only; no automated credential-free client check. |
| Generic Agent Plugins (`agent-plugins`) | Not tested | None | Closed 1.0.0 manifest shape verified in unit tests; no live generic client run. |
| `npx skills` (`skills-sh`) | Not tested | None | Root `skills.sh.json` shape verified in unit tests; `npx skills` not run locally. |

## Run locally from source

Requires Python 3.12+ and `uv`.

```sh
uv sync --all-packages
uv run vitools list
uv run vitools configs --local
uv run vitools check
```

## Add a tool or visual set

- Follow `docs/adding-a-tool.md` to scaffold a standalone tool package, skill, tests, and generated harness outputs.
- Follow `docs/adding-tool-visuals.md` to add matching Direction A · Option 3 dual-theme SVGs, plugin PNG icons, a site guide, and verified `vitools site export` output.
