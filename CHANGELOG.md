# Changelog

All notable changes to ViTools are documented in this file. The format is
based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.0] - 2026-12-26 (pre-release)

First built milestone set (M1–M4). Pre-release: installs do not work yet for
other people until the repository is public and per-tool tags
(`<tool>-v<version>`) exist.

### Added

- **Workspace and schemas:** uv workspace + lockfile, `catalog.toml`, four
  JSON Schemas (`vitool`, `bundle`, `catalog`, `yt-md-note`).
- **vitools-core CLI** with all commands: `validate` ( `--strict`,
  `--check-drift`), `list`, `sync`, `configs`, `new`, `new-skill`,
  `new-bundle`, `bump`, `smoke`, `check`.
- **8 harness adapters + deterministic generator:** Claude Code, Codex,
  Cursor, Mistral Vibe, Antigravity, OpenCode, Agent Plugins, skills.sh;
  conflict rejection, stale-file safety, drift detection, golden fixtures.
- **Scaffolders, smoke tester, aggregate check:** `new`/`new-skill`/
  `new-bundle`/`bump` with in-memory validation and auto re-sync; live MCP
  stdio handshake smoke tests; `vitools check` one-table gate.
- **vitools-meta bundle (0.1.0):** skills-only bundle with three
  meta-authoring skills (`create-vitool`, `sync-adapters`, `validate-vitool`).
- **yt-md tool (0.1.0):** tiered YouTube-to-Markdown pipeline (metadata →
  captions → ephemeral audio → local ASR) with three MCP tools
  (`yt_transcribe`, `yt_metadata`, `yt_doctor`) and an equivalent CLI; two
  skills (`yt-md` tool-usage, `roblox-video-miner` domain-workflow).
- **CI and release workflows:** three-OS CI matrix with pinned action SHAs,
  drift gate, aggregate check; per-tool-tag release workflow with tag
  verification, wheel build, CycloneDX 1.5 SBOM, and SHA-256 digests (not yet
  exercised — no tags exist).
