# ViTools

**Pre-release.** ViTools (`Vioxniv/vitools`) is an MIT-licensed monorepo of
multi-harness agent plugins, Model Context Protocol (MCP) servers, and portable
Agent Skills. A single tool implementation installs natively across eight
harnesses: Claude Code, OpenAI Codex, Cursor, Mistral Vibe, Google Antigravity,
OpenCode, generic Agent Plugins clients, and `npx skills` / skills.sh.

Authors maintain only the authored core — `catalog.toml`, `packages/<tool>/`,
`bundles/<bundle>/`, `skills/<skill>/`, and `schemas/` — while
`uv run vitools sync` deterministically generates every harness-specific plugin
bundle, marketplace catalog, and standalone client config. Never hand-edit a
generated file; fix the authored source and re-run `sync`.

> **Status: pre-release. Installs do not work yet for other people.**
> Every stdio server launches via
> `uvx --from git+https://github.com/Vioxniv/vitools.git@<git_ref>#subdirectory=packages/<slug>`,
> which requires (a) the repository to be **public** and (b) a per-tool git tag
> (`<tool>-v<version>`, e.g. `yt-md-v0.1.0`) to exist. Until both are true,
> `uvx` cannot fetch the package and every install command fails at launch
> (correction 21). See [docs/releasing.md](docs/releasing.md) for the release
> procedure and [docs/install.md](docs/install.md) for the per-harness detail.

## What is in the catalog today

| Slug | Kind | Version | Display name | Description | Adapter targets |
| :-- | :-- | :-- | :-- | :-- | :-- |
| `yt-md` | tool | 0.1.0 | YouTube to Markdown | Tiered YouTube-to-Markdown transcription and Roblox research mining tool (captions-first via youtube-transcript-api with local yt-dlp and MLX/Faster-Whisper fallback). | all 8 harnesses |
| `vitools-meta` | bundle (skills-only) | 0.1.0 | ViTools Meta | Skills-only bundle packaging the three ViTools meta-authoring skills (create-vitool, sync-adapters, validate-vitool) for every harness. | all 8 harnesses |

The 8 adapter targets are: `claude-code`, `codex`, `cursor`, `mistral-vibe`,
`antigravity`, `opencode`, `agent-plugins`, `skills-sh`. Values above are read
from the authored manifests (`packages/yt-md/vitool.toml`,
`bundles/vitools-meta/bundle.toml`); run `uv run vitools list` for the live
table. The full generated catalog is [docs/catalog.md](docs/catalog.md).

`yt-md` ships two skills (`yt-md` tool-usage, `roblox-video-miner`
domain-workflow); `vitools-meta` ships three meta-authoring skills
(`create-vitool`, `sync-adapters`, `validate-vitool`).

## Install per harness

Per-harness install, update, verify, and remove commands — with an explicit
tested-locally vs. not-verified legend — live in
**[docs/install.md](docs/install.md)**. Summary:

- **Claude Code / Codex:** marketplace add + plugin install from the GitHub repo.
- **Cursor:** copy `plugins/<slug>/` into `~/.cursor/plugins/local/` or use the
  generated deeplink; Teams/Enterprise use a marketplace import.
- **Mistral Vibe:** point Vibe at `plugins/<slug>/` or drop the standalone
  config into `~/.vibe/config.d/`.
- **Antigravity:** place `plugins/<slug>/` in `.agents/plugins/` or
  `~/.gemini/config/plugins/`.
- **OpenCode:** merge `adapters/configs/opencode.jsonc`; skills via
  `npx skills add`.
- **Generic Agent Plugins clients / `npx skills`:** load `plugins/<slug>/`
  directly or install skills from the root `skills.sh.json` registry.

**Base vs. `[asr]` (yt-md, round-2 M2):** every generated config installs the
captions-only **base** by default (~57 MiB installed / ~18 MB download on
macOS arm64, measured 2026-12-27). The local Whisper fallback lives in the
optional `[asr]` extra (~1.1 GiB installed total); print configs that include
it with `uv run vitools configs --extra yt-md:asr`, which emits the
`uvx --from "vitools-yt-md[asr] @ git+…#subdirectory=packages/yt-md" yt-md-mcp`
direct-reference form for every harness. Without the extra, an ASR fallback
request fails fast with `YT_ASR_NOT_INSTALLED` (exit 6) before any audio
download; `yt_doctor` reports `asr.status` + `fix_command`. See
[docs/install.md](docs/install.md) for the full size table (installed vs
download, macOS measured / Linux resolution-only).

**None of these work yet** — see the pre-release banner above.

## Contributing

- **Add a tool:** [docs/adding-a-tool.md](docs/adding-a-tool.md)
- **Add a skill:** [docs/adding-a-skill.md](docs/adding-a-skill.md)
- **Add a harness adapter:** [docs/adding-a-harness.md](docs/adding-a-harness.md)
- **Cut a release:** [docs/releasing.md](docs/releasing.md)
- **Understand the architecture:** [docs/architecture.md](docs/architecture.md)
- **Contributing rules:** [CONTRIBUTING.md](CONTRIBUTING.md)

## Links

- Engineering specification: [docs/vitools-rfc.md](docs/vitools-rfc.md)
- Build status: [docs/STATUS.md](docs/STATUS.md)
- Decisions and corrections log: [docs/decisions.md](docs/decisions.md)
- Security model: [docs/security.md](docs/security.md)
- Changelog: [CHANGELOG.md](CHANGELOG.md)
- License: [MIT](LICENSE)
