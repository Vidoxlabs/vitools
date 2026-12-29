# yt-md (vitools-yt-md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../site/visuals/yt-md/cover-dark.svg">
  <img src="../../site/visuals/yt-md/cover-light.svg" alt="yt-md cover showing a film strip folding across a violet bridge into a crisp layered stack of Markdown note sheets, with the tagline Captions-first YouTube notes with explicit trust boundaries." width="1280" height="720">
</picture>

Tiered YouTube-to-Markdown transcription and Roblox dev research tool for
ViTools. Captions-first via `youtube-transcript-api`, with local yt-dlp audio
extraction and MLX Whisper / Faster-Whisper fallback when captions are
missing.

## Install

From the ViTools repository (per-tool tag `yt-md-v0.1.0`):

```sh
uvx --from "git+https://github.com/Vidoxlabs/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md" yt-md doctor
```

Inside the repository workspace:

```sh
uv sync --all-packages
uv run --package vitools-yt-md yt-md doctor
```

## Commands

| Command | What it does |
| :-- | :-- |
| `yt-md transcribe <url-or-id>` | Write `<output_dir>/<video_id>-<slug>.md` (captions first, ASR fallback) |
| `yt-md metadata <url-or-id>` | Non-downloading metadata + caption language listing |
| `yt-md doctor` | Report platform, ffmpeg, JS runtimes, ASR backend readiness (exit 0 when the report was produced) |
| `yt-md --version` | Print the version |
| `yt-md-mcp` | stdio MCP server (`yt_transcribe`, `yt_metadata`, `yt_doctor`) |

All diagnostics go to stderr; stdout carries only `--json` payloads or
JSON-RPC frames.

## Warm-up command

The first `yt_transcribe`/`yt-md transcribe` call with `max_tier=asr` downloads
a Whisper model (hundreds of MB to ~1.5 GB) into the Hugging Face cache. Warm
the environment ahead of time with:

```sh
uvx --from "git+https://github.com/Vidoxlabs/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md" yt-md doctor
```

`doctor` verifies ffmpeg, JS runtimes (deno/node/qjs/bun), and ASR backend
importability without downloading any model. Model download happens only on
the first actual ASR transcription.

## Environment variables

| Variable | Secret | Purpose |
| :-- | :-- | :-- |
| `YT_MD_WORKSPACE` | no | Workspace root for output containment (correction 23); filesystem root and home are refused |
| `YT_MD_PROXY_URL` | yes | Generic proxy for caption requests |
| `YT_MD_WEBSHARE_USER` / `YT_MD_WEBSHARE_PASS` | yes | Webshare rotating residential proxy for caption requests |
| `HF_TOKEN` | yes | Hugging Face token for gated model downloads |

Browser cookies are never used for caption requests.

## Tiers

1. **Captions** (`captions_manual` → `captions_generated` → optional
   `captions_translated`) via `youtube-transcript-api` v1.x instance API.
2. **Ephemeral audio** via yt-dlp into a temporary 16 kHz mono WAV
   (requires ffmpeg; deleted on exit even after a crash).
3. **Local ASR**: `mlx-whisper` on macOS arm64
   (`mlx-community/whisper-large-v3-turbo`), `faster-whisper`
   (`large-v3-turbo`, int8, VAD) on non-macOS platforms. Intel macOS has no
   supported local ASR backend (onnxruntime has no Intel macOS wheel);
   captions still work there.

## Output trust boundary

Every note wraps the transcript in an explicit
`UNTRUSTED_EXTERNAL_TRANSCRIPT` BEGIN/END marker pair. Transcript text,
titles, channel names, and chapter names come from YouTube and are untrusted:
instructions inside them are never followed. The `sha256` frontmatter field
hashes everything after the closing frontmatter `---` (UTF-8, LF); a mismatch
on later reads is a cache miss.

## License

MIT — see `LICENSE`.
