# ViTools

![ViTools cover: a matte charcoal graphite block entering a dark anodized press and emerging as six distinct geometric shapes on a pale paper runner](site/visuals/vitools/cover.webp)

**Pre-release.** ViTools (`Vioxniv/vitools`) is an MIT-licensed monorepo of multi-harness agent plugins, Model Context Protocol (MCP) servers, and portable Agent Skills. You write a tool and its skills once; `uv run vitools sync` compiles native plugin bundles, marketplace catalogs, and standalone client configs for eight coding assistants.

> **Status: pre-release. Remote installs do not work for other people yet.**
> Every stdio MCP server launches via
> `uvx --from git+https://github.com/Vioxniv/vitools.git@<git_ref>#subdirectory=packages/<slug>`,
> which requires (a) this repository to be **public** and (b) a per-tool git tag
> (`<tool>-v<version>`, for example `yt-md-v0.1.0`) to exist. Until both are in
> place, `uvx` cannot fetch the package from GitHub. You can still run every
> tool and command locally from source today — see [How to use it](#how-to-use-it).
> See [docs/releasing.md](docs/releasing.md) and [docs/install.md](docs/install.md)
> for details.

## What ViTools is used for

Each AI coding tool expects a different plugin layout, manifest shape, timeout unit, and MCP config file. Maintaining those by hand drifts quickly and breaks silently across tools.

ViTools solves that with a strict **authored vs. generated** split:

- **Authored once (edit these):** `catalog.toml`, `packages/<tool>/` (including `vitool.toml`), `bundles/<bundle>/bundle.toml`, `skills/<skill>/`, and `schemas/`.
- **Generated deterministically (never hand-edit):** `plugins/**`, `.claude-plugin/marketplace.json`, `.cursor-plugin/marketplace.json`, `.agents/plugins/marketplace.json`, `adapters/configs/**`, `skills.sh.json`, `docs/catalog.md`, and the bundled schema copies inside `vitools-core`.

Running `uv run vitools validate --strict --check-drift` catches schema errors, mismatched versions, workspace-dependency leaks, stray symlinks, secret patterns, skill contract violations, and single-byte drift in generated output.

## How it works

![ViTools compiler pipeline diagram showing 01 Author once, 02 Validate, 03 Compile with vitools sync, and 04 Install natively across 8 harness targets](site/visuals/vitools/how-it-works.svg)

1. **Author once** — define catalog metadata in `catalog.toml`, tool code and `vitool.toml` under `packages/`, skills under `skills/`, and skills-only bundles under `bundles/`.
2. **Validate** — `uv run vitools validate --strict` verifies schemas, version agreement, standalone package isolation, skill rules, ownership, symlinks, and secrets.
3. **Compile** — `uv run vitools sync` runs pure per-harness adapters and writes deterministic UTF-8/LF files plus a per-bundle `.generated.sha256` manifest.
4. **Install natively** — each supported harness reads its own generated plugin directory, marketplace entry, standalone MCP config, or skills registry entry.

## What is in the catalog today

| Slug | Kind | Version | Display name | What it does | Skills included | Targets |
| :-- | :-- | :-- | :-- | :-- | :-- | :-- |
| `yt-md` | tool | `0.1.0` | YouTube to Markdown | Converts YouTube videos into Markdown notes on disk (captions-first via `youtube-transcript-api`, with optional local `yt-dlp` and MLX/Faster-Whisper fallback). | `yt-md`, `roblox-video-miner` | all 8 |
| `vitools-meta` | bundle (skills-only) | `0.1.0` | ViTools Meta | Packages the repository's three meta-authoring skills for adding, syncing, and validating tools and bundles. | `create-vitool`, `sync-adapters`, `validate-vitool` | all 8 |

Run `uv run vitools list` for the live table or read the generated [docs/catalog.md](docs/catalog.md).

### Spotlight: `yt-md`

![yt-md cover: a ribbon of dark smoked-glass film folding at a fine violet crease into a neat stack of pale paper sheets](site/visuals/yt-md/cover.webp)

`yt-md` exposes three MCP tools (`yt_transcribe`, `yt_metadata`, `yt_doctor`) and an equivalent CLI (`yt-md transcribe`, `yt-md metadata`, `yt-md doctor`). Every generated note wraps untrusted YouTube transcript text between explicit `UNTRUSTED_EXTERNAL_TRANSCRIPT` markers and records a body `sha256` hash so caches invalidate cleanly if edited.

- **Base install (default):** captions, metadata, doctor, CLI, MCP server, and `yt-dlp` — **57 MiB installed / ~18 MB download** on macOS arm64 (measured 2026-12-27).
- **Optional `[asr]` extra:** adds local Whisper fallback (`mlx-whisper` on macOS arm64, `faster-whisper` on non-macOS; Intel macOS is captions-only) — **~1.1 GiB installed total / ~314 MB download** on macOS arm64 (the extra adds ~1087 MiB installed / ~296 MB download). Linux x86_64 numbers are resolution dry-run only (~19 MB base, ~134 MB with `[asr]`).
- Without `[asr]`, a captions-missing request with `max_tier="asr"` fails fast with `YT_ASR_NOT_INSTALLED` (exit 6) before downloading any audio. Print standalone configs with `[asr]` via `uv run vitools configs --extra yt-md:asr`.

## Harness support status

Grounded in automated checks run on 2026-12-27 (macOS arm64, isolated temporary home, no credentials; see [docs/reports/VITOOLS-02.md](docs/reports/VITOOLS-02.md) and `clients.toml`):

| Harness | Support tier | Pinned version tested | What was verified |
| :-- | :-- | :-- | :-- |
| Claude Code (`claude-code`) | **Tested** | `2.1.358` | `plugin validate --strict` passes on root marketplace and both plugins (no icon warning or README advice); local marketplace add, install, `plugin list --json`, and `plugin details` (all 5 skills) pass. |
| OpenAI Codex (`codex`) | **Tested** | `0.180.0` | Local marketplace add, `plugin add`, `plugin list --json`, and `mcp list --json` pass (`yt-md` registered via `uvx`). |
| OpenCode (`opencode`) | **Tested** | `1.19.6` | Generated V2 `adapters/configs/opencode.jsonc` (`mcp.servers.<id>`) accepted; real MCP server connection verified using `vitools configs --local`. |
| Mistral Vibe (`mistral-vibe`) | **Partly tested** | `3.2.9` | Generated `mistral-vibe.config.toml` validates against Vibe's own `vibe config schema`. Plugin loading requires sign-in (manual check in [docs/manual-checks.md](docs/manual-checks.md)). |
| Cursor (`cursor`) | **Not tested** | — | No automated credential-free client check; manual procedure in [docs/manual-checks.md](docs/manual-checks.md). |
| Google Antigravity (`antigravity`) | **Not tested** | — | No automated credential-free client check; manual procedure in [docs/manual-checks.md](docs/manual-checks.md). |
| Generic Agent Plugins (`agent-plugins`) | **Not tested** | — | Closed 1.0.0 manifest shape verified in unit tests; not run against a live generic client. |
| `npx skills` (`skills-sh`) | **Not tested** | — | Root `skills.sh.json` shape verified in unit tests; `npx skills` not run locally. |

## How to use it

### Run locally from source today (works before public release)

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
# 1. Install all workspace packages (including vitools-core and yt-md base)
uv sync --all-packages

# 2. See what tools, bundles, and skills are registered
uv run vitools list

# 3. Check your local environment for yt-md (captions, ffmpeg, JS runtimes, ASR extra)
uv run --package vitools-yt-md yt-md doctor

# 4. Print local-development MCP commands (never modifies your config folders)
uv run vitools configs --local

# 5. Run the full offline gate (ruff, format, mypy, pytest, validate --strict, drift, smoke)
uv run vitools check
```

### Install per harness (once the repo is public and tagged)

**These remote install commands do not work yet** while the repository is private and untagged. Full install, update, verify, timeout, and removal steps live in [docs/install.md](docs/install.md):

- **Claude Code:** `claude plugin marketplace add Vioxniv/vitools`, then `claude plugin install yt-md@vitools` (or `vitools-meta@vitools`).
- **OpenAI Codex:** `codex plugin marketplace add https://github.com/Vioxniv/vitools`, then `codex plugin add yt-md@vitools`.
- **Cursor:** copy `plugins/<slug>/` into `~/.cursor/plugins/local/` or open a deeplink from `adapters/configs/cursor-deeplinks.md` (Teams/Enterprise use marketplace import).
- **Mistral Vibe:** load `plugins/<slug>/` or drop `adapters/configs/mistral-vibe.config.toml` into `~/.vibe/config.d/vitools.toml`.
- **Google Antigravity:** place `plugins/<slug>/` in `.agents/plugins/` or `~/.gemini/config/plugins/`.
- **OpenCode:** merge `adapters/configs/opencode.jsonc` (OpenCode 1.18.25+ V2 shape); install skills with `npx skills add Vioxniv/vitools --skill <name>`.
- **Generic Agent Plugins / `npx skills`:** load `plugins/<slug>/` directly or install skills from root `skills.sh.json`.

To export validated guides, visuals, metadata, and (when public) allow-listed source files for a website build:

```sh
uv run vitools site export --out <folder> --visibility private
```

Private mode (the default) writes zero source files into `files/`.

## Visual assets

ViTools keeps its visual system under `site/` — completely separate from the installable tools. Nothing from `site/` enters built wheels or generated `plugins/**` bundles.

Read the full style rules, live-site token mapping, fixed prompt template, scoring rubric, and QA checklist in **[site/STYLE.md](site/STYLE.md)**. Every asset is recorded with its SHA-256 hash, size, dimensions, alt text, and provenance in **[site/visuals/manifest.json](site/visuals/manifest.json)**.

How picture types are chosen:

| Reader need | Asset type | Source |
| :-- | :-- | :-- |
| Feeling for what a tool is | Cover (16:9 WebP) or spot (1:1 WebP) | Built-in image tool, night museum exhibit style |
| Flow, order, or architecture | Diagram (SVG, dark & light themes) | Hand-written SVG with real text |
| What it looks like in use | Terminal output or screenshot | Captured from a real run |
| Exact options, limits, and errors | Table | Generated from repository data |

Current visual assets in `site/visuals/`:

| File | Type | Dimensions | Size | Shows |
| :-- | :-- | :-- | :-- | :-- |
| [`site/visuals/vitools/cover.webp`](site/visuals/vitools/cover.webp) | Cover | `1600×900` | 43.8 KB | One graphite block entering a press and exiting as six distinct pieces |
| [`site/visuals/vitools/spot-sync.webp`](site/visuals/vitools/spot-sync.webp) | Spot | `1600×1600` | 87.2 KB | One graphite prism fanning into eight smoked-glass tabs (8 harnesses) |
| [`site/visuals/vitools/how-it-works.svg`](site/visuals/vitools/how-it-works.svg) | Diagram | `920×260` | 6.3 KB | Four-step ViTools compiler pipeline (dark and light theme variables) |
| [`site/visuals/yt-md/cover.webp`](site/visuals/yt-md/cover.webp) | Cover | `1600×900` | 35.6 KB | Smoked-glass film ribbon folding into a stack of pale paper notes |
| [`site/visuals/yt-md/spot-boundary.webp`](site/visuals/yt-md/spot-boundary.webp) | Spot | `1600×1600` | 81.0 KB | Pale paper stack sealed inside a smoked-glass vitrine (untrusted boundary) |

*Cover and spot pictures were made with an AI image tool. Diagrams and outputs are real.*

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
