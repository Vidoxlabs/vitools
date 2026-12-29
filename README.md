# ViTools

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="site/visuals/vitools/banner-dark.svg">
  <img src="site/visuals/vitools/banner-light.svg" alt="ViTools banner with the Vioxniv cat-ear V mark, tagline One authored core compiled for eight harnesses, VWXYZ five-bar stripe, and monoline eight-harness fan-out glyph." width="1280" height="320">
</picture>

One authored core compiled for eight harnesses.

**Pre-release.** ViTools (`Vidoxlabs/vitools`) is an MIT-licensed monorepo of multi-harness agent plugins, Model Context Protocol (MCP) servers, and portable Agent Skills. You write a tool and its skills once; `uv run vitools sync` compiles native plugin bundles, marketplace catalogs, and standalone client configs for eight coding assistants.

> **Status: pre-release. Remote installs do not work for other people yet.**
> Every stdio MCP server launches via
> `uvx --from git+https://github.com/Vidoxlabs/vitools.git@<git_ref>#subdirectory=packages/<slug>`,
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

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="site/visuals/vitools/how-it-works-dark.svg">
  <img src="site/visuals/vitools/how-it-works-light.svg" alt="ViTools compiler pipeline diagram: Author once (catalog.toml, packages/, skills/ and bundles/), Validate (schemas, isolation, skills, secret checks, strict drift gate), Compile (vitools sync, pure adapters, LF, SHA-256 manifest), and Install natively across claude-code, codex, cursor, mistral-vibe, antigravity, opencode, agent-plugins, and skills-sh." width="1120" height="340">
</picture>

1. **Author once** — define catalog metadata in `catalog.toml`, tool code and `vitool.toml` under `packages/`, skills under `skills/`, and skills-only bundles under `bundles/`.
2. **Validate** — `uv run vitools validate --strict` verifies schemas, version agreement, standalone package isolation, skill rules, ownership, symlinks, and secrets.
3. **Compile** — `uv run vitools sync` runs pure per-harness adapters and writes deterministic UTF-8/LF files plus a per-bundle `.generated.sha256` manifest.
4. **Install natively** — each supported harness reads its own generated plugin directory, marketplace entry, standalone MCP config, or skills registry entry.

## What is in the catalog today

| Slug | Kind | Version | Display name | What it does | Skills included | Targets |
| :-- | :-- | :-- | :-- | :-- | :-- | :-- |
| `yt-md` | tool | `0.1.0` | YouTube to Markdown | Converts YouTube videos into Markdown notes on disk (captions-first via `youtube-transcript-api`, with optional local `yt-dlp` and MLX/Faster-Whisper fallback). | `yt-md`, `roblox-video-miner` | all 8 |
| `vitools-meta` | bundle (skills-only) | `0.1.0` | ViTools Meta | Packages the repository's four meta-authoring skills for adding, syncing, validating, and illustrating tools and bundles. | `create-vitool`, `sync-adapters`, `validate-vitool`, `tool-visuals` | all 8 |

Run `uv run vitools list` for the live table or read the generated [docs/catalog.md](docs/catalog.md).

### Spotlight: `yt-md`

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="site/visuals/yt-md/cover-dark.svg">
  <img src="site/visuals/yt-md/cover-light.svg" alt="yt-md cover showing a film strip folding across a violet bridge into a crisp layered stack of Markdown note sheets, with the tagline Captions-first YouTube notes with explicit trust boundaries." width="1280" height="720">
</picture>

`yt-md` exposes three MCP tools (`yt_transcribe`, `yt_metadata`, `yt_doctor`) and an equivalent CLI (`yt-md transcribe`, `yt-md metadata`, `yt-md doctor`), plus the CLI-only `yt-md batch <manifest>` for resumable batch transcription of a list of videos (text/JSON/CSV manifests, per-video state file, stops on the first IP block and prints the exact resume command), the CLI-only, fully offline `yt-md index <manifest>` which generates the Research Reference Table (RRT: Ref ID / YouTube Video Link / Transcript File Link / Status / Date Added) as static HTML, Markdown, or CSV by joining the same manifest formats with the notes on disk, and the CLI-only `yt-md sheets sync --manifest <file>` which syncs that same RRT to Google Sheets and uploads the transcript notes to Google Drive (optional `[sheets]` extra). Every generated note wraps untrusted YouTube transcript text between explicit `UNTRUSTED_EXTERNAL_TRANSCRIPT` markers and records a body `sha256` hash so caches invalidate cleanly if edited.

- **Base install (default):** captions, metadata, doctor, CLI, MCP server, and `yt-dlp` — **57 MiB installed / ~18 MB download** on macOS arm64 (measured 2026-12-27).
- **Optional `[asr]` extra:** adds local Whisper fallback (`mlx-whisper` on macOS arm64, `faster-whisper` on non-macOS; Intel macOS is captions-only) — **~1.1 GiB installed total / ~314 MB download** on macOS arm64 (the extra adds ~1087 MiB installed / ~296 MB download). Linux x86_64 numbers are resolution dry-run only (~19 MB base, ~134 MB with `[asr]`).
- **Optional `[sheets]` extra:** adds the Google Sheets/Drive RRT sync (`google-auth` + `requests`) — **~2.7 MiB installed / ~0.55 MB download** on macOS arm64 (measured 2026-12-27; `requests` is already transitive via `youtube-transcript-api`).
- Without `[asr]`, a captions-missing request with `max_tier="asr"` fails fast with `YT_ASR_NOT_INSTALLED` (exit 6) before downloading any audio. Without `[sheets]`, `yt-md sheets sync` fails fast with `YT_SHEETS_NOT_INSTALLED` (exit 6) before any network activity. Print standalone configs with an extra via `uv run vitools configs --extra yt-md:asr` / `--extra yt-md:sheets`.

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

- **Claude Code:** `claude plugin marketplace add Vidoxlabs/vitools`, then `claude plugin install yt-md@vitools` (or `vitools-meta@vitools`).
- **OpenAI Codex:** `codex plugin marketplace add https://github.com/Vidoxlabs/vitools`, then `codex plugin add yt-md@vitools`.
- **Cursor:** copy `plugins/<slug>/` into `~/.cursor/plugins/local/` or open a deeplink from `adapters/configs/cursor-deeplinks.md` (Teams/Enterprise use marketplace import).
- **Mistral Vibe:** load `plugins/<slug>/` or drop `adapters/configs/mistral-vibe.config.toml` into `~/.vibe/config.d/vitools.toml`.
- **Google Antigravity:** place `plugins/<slug>/` in `.agents/plugins/` or `~/.gemini/config/plugins/`.
- **OpenCode:** merge `adapters/configs/opencode.jsonc` (OpenCode 1.18.25+ V2 shape); install skills with `npx skills add Vidoxlabs/vitools --skill <name>`.
- **Generic Agent Plugins / `npx skills`:** load `plugins/<slug>/` directly or install skills from root `skills.sh.json`.

To export validated guides, visuals, metadata, and (when public) allow-listed tracked source files for a website build:

```sh
uv run vitools site export --out <folder> --visibility private
```

Private mode (the default) writes zero source files into `files/`. Gitignored local files are never exported in either mode.

## Visual assets

ViTools keeps its visual system under `site/` — completely separate from the installable tools. Nothing from `site/` enters built wheels or generated `plugins/**` bundles.

The system follows **Direction A · Option 3 (Vioxniv Personal Sister-Kit — Dual-Theme Parity)**: personal `vioxniv.com` identity (`Familjen Grotesk`, Nocturne dark / Editorial Daylight light, cat-ear `V` monogram) paired with `Vidoxlabs/videsign` open-source flat geometric editorial rules (uniform-stroke monoline glyphs, VWXYZ five-bar signature stripe seated on a `#121214` chip on light surfaces, zero glow/3D/glass, WCAG 1.4.3/1.4.11 contrast, and `@media (forced-colors: active)` support). Dark and light pairs share identical geometry so nothing shifts under `prefers-color-scheme`.

Read the full specification in **[site/STYLE.md](site/STYLE.md)**. Every asset is recorded with its SHA-256 hash, size, dimensions, theme, alt text, and provenance in **[site/visuals/manifest.json](site/visuals/manifest.json)**.

| Pair | Type | Dimensions | Dark size | Light size | Shows |
| :-- | :-- | :-- | :-- | :-- | :-- |
| `vitools/banner-{dark,light}.svg` | Banner | `1280×320` | 3.1 KB | 3.2 KB | Dual-theme GitHub README header with Vioxniv mark, five-bar stripe, and 8-harness fan-out glyph |
| `vitools/cover-{dark,light}.svg` | Cover | `1280×720` | 6.1 KB | 6.2 KB | One authored source block splitting across a violet seam into eight harness targets |
| `vitools/spot-sync-{dark,light}.svg` | Spot | `512×512` | 2.2 KB | 2.2 KB | Monoline 64-unit glyph: `8-harness fan-out` |
| `vitools/how-it-works-{dark,light}.svg` | Diagram | `1120×340` | 6.8 KB | 6.8 KB | Four-stage compiler pipeline and 8-target harness chip strip |
| `yt-md/cover-{dark,light}.svg` | Cover | `1280×720` | 4.5 KB | 4.6 KB | Film strip folding across a violet bridge into layered Markdown note sheets |
| `yt-md/how-it-works-{dark,light}.svg` | Diagram | `1120×340` | 6.6 KB | 6.6 KB | Four-stage `yt-md` pipeline (`Validate & cache`, `Captions first`, `Optional [asr]`, `Untrusted note`) and chip strip |
| `yt-md/spot-boundary-{dark,light}.svg` | Spot | `512×512` | 2.0 KB | 2.0 KB | Monoline 64-unit glyph: `Untrusted transcript boundary` |
| `vitools/social-dark.png` | Social card | `1200×630` | 27.4 KB | — | Composed dark Nocturne OpenGraph card for ViTools |
| `yt-md/social-dark.png` | Social card | `1200×630` | 27.1 KB | — | Composed dark Nocturne OpenGraph card for `yt-md` |

Package and bundle plugin icons follow the same Option 3 Nocturne style (replacing the earlier `#FF0033` red diamonds and `#1A73E8` blue tile): `packages/yt-md/assets/logo.png` (`512×512` opaque, `11.3 KB`), `packages/yt-md/assets/logo-antigravity.png` (`512×512` with ~10% transparent padding, `15.8 KB`), and `bundles/vitools-meta/assets/logo.png` (`512×512` opaque with the Vioxniv cat-ear `V` mark and five-bar stripe, `18.0 KB`). Generated plugin icons under `plugins/*/.claude-plugin/icon.png` are updated automatically by `uv run vitools sync`.

*All 16 assets in `site/visuals/` are standalone SVGs or script-composed PNGs with real text, zero scripts, and zero external references. Diagrams and outputs reflect real repository behavior.*

## Contributing

- **Add a tool:** [docs/adding-a-tool.md](docs/adding-a-tool.md)
- **Add tool visuals and a site guide:** [docs/adding-tool-visuals.md](docs/adding-tool-visuals.md)
- **Tool guides (site source):** [site/guides/vitools.md](site/guides/vitools.md), [site/guides/yt-md.md](site/guides/yt-md.md)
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
