---
title: YouTube to Markdown (yt-md)
summary: Convert YouTube videos into Markdown notes on disk, captions-first with optional local Whisper fallback and explicit trust boundaries.
status: pre-release
reading_time: 6 min
visuals:
  - yt-md/cover-dark.svg
  - yt-md/cover-light.svg
  - yt-md/how-it-works-dark.svg
  - yt-md/how-it-works-light.svg
  - yt-md/spot-boundary-dark.svg
  - yt-md/spot-boundary-light.svg
  - yt-md/social-dark.png
---

# YouTube to Markdown (`yt-md`)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../visuals/yt-md/cover-dark.svg">
  <img src="../visuals/yt-md/cover-light.svg" alt="yt-md cover showing a film strip folding across a violet bridge into layered Markdown note sheets." width="1280" height="720">
</picture>

## What it does

`yt-md` turns a YouTube URL or 11-character video ID into a structured Markdown note on disk, preferring existing captions before touching audio. Every note wraps transcript text inside explicit `UNTRUSTED_EXTERNAL_TRANSCRIPT` markers and hashes its body with SHA-256 so downstream agents can read safely and cache reliably.

## When to use it, and when not to

**Use `yt-md` when:**

- You want a repeatable local Markdown note from a public YouTube tutorial, talk, or devlog with chapter headings and a compact JSON index for agents.
- You want captions-first extraction without installing a 1 GiB speech stack up front.
- You want a non-downloading metadata and caption-language check (`yt_metadata`) before deciding whether to transcribe.

**Do not use `yt-md` when:**

- The video requires authenticated account cookies (`yt-md` never uses browser cookies).
- You need real-time live-stream transcription or batch retries against a rate-limited or blocked IP.
- You need local Whisper ASR on Intel macOS (`onnxruntime` lacks an Intel macOS wheel; Intel Macs support captions and metadata only).

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../visuals/yt-md/how-it-works-dark.svg">
  <img src="../visuals/yt-md/how-it-works-light.svg" alt="yt-md pipeline diagram: Validate and cache, Captions first, Optional asr extra, and Untrusted note on disk." width="1120" height="340">
</picture>

1. **Validate & cache** — parses the URL or 11-character video ID, checks workspace output containment, and verifies any existing note's body `sha256` hash.
2. **Captions first** — fetches `captions_manual`, then `captions_generated`, and optionally `captions_translated` via `youtube-transcript-api` without downloading media.
3. **Optional `[asr]`** — when captions are unavailable and `max_tier="asr"`, extracts an ephemeral 16 kHz mono WAV via `yt-dlp` and `ffmpeg`, transcribes locally with `mlx-whisper` (macOS arm64) or `faster-whisper` (non-macOS), and deletes the WAV on exit.
4. **Untrusted note** — writes YAML frontmatter, chapter headings, and `UNTRUSTED_EXTERNAL_TRANSCRIPT` BEGIN/END markers to disk while returning only compact index metadata to the caller.

## Set it up

> **Pre-release notice:** Remote install commands (`uvx --from git+https://github.com/Vioxniv/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md`) do not work for other people yet while the repository is private and untagged. Use the local workspace commands below instead.

Run from a checkout of ViTools (Python 3.12+ and `uv`):

```sh
uv sync --all-packages
uv run --package vitools-yt-md yt-md doctor --json
```

Print standalone MCP client configs for your harness (generated from `vitool.toml`, never touching your real config directories):

- **Base install (captions, metadata, doctor, CLI, MCP server, `yt-dlp`):** `uv run vitools configs` (measured 57 MiB installed / ~18 MB download on macOS arm64, 2026-12-27).
- **Local workspace development override:** `uv run vitools configs --local`.
- **Optional `[asr]` extra (local Whisper fallback):** `uv run vitools configs --extra yt-md:asr` (adds ~1087 MiB installed / ~296 MB download on macOS arm64; ~134 MB total download dry-run on Linux x86_64).

Per-harness generated config files live under `adapters/configs/` (`claude-code`, `codex`, `cursor`, `mistral-vibe`, `antigravity`, `opencode`) and plugin bundles live under `plugins/yt-md/`.

## Your first result

All three commands below were executed on 2026-12-27 on macOS arm64 against the public video [Me at the zoo](https://www.youtube.com/watch?v=jNQXAC9IVRw) (`jNQXAC9IVRw`, 19 seconds, manual English and German captions).

### 1. Check local readiness (`yt-md doctor --json`)

Command (exit `0`):

```sh
uv run --package vitools-yt-md yt-md doctor --json
```

Real output:

```json
{
  "tool": "yt-md",
  "version": "0.1.0",
  "platform": "darwin",
  "machine": "arm64",
  "python_version": "3.12.16",
  "ffmpeg": {
    "name": "ffmpeg",
    "present": true,
    "path": "/opt/homebrew/bin/ffmpeg"
  },
  "js_runtimes": [
    { "name": "deno", "present": false, "path": null },
    { "name": "node", "present": true, "path": "/opt/homebrew/bin/node" },
    { "name": "qjs", "present": false, "path": null },
    { "name": "bun", "present": false, "path": null }
  ],
  "asr": {
    "backend": "mlx-whisper",
    "supported": true,
    "status": "not_installed",
    "fix_command": "uvx --from \"vitools-yt-md[asr] @ git+https://github.com/Vioxniv/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md\" yt-md-mcp",
    "default_model": "mlx-community/whisper-large-v3-turbo",
    "reason": "the mlx_whisper package is not importable"
  },
  "captions": {
    "available": true,
    "proxy_configured": false,
    "notes": [
      "no proxy configured (YT_MD_WEBSHARE_USER/PASS or YT_MD_PROXY_URL); blocked IPs will fail with YT_IP_BLOCKED"
    ]
  },
  "warnings": [
    "the mlx-whisper package is not importable; install the [asr] extra for the local ASR fallback (captions still work)"
  ]
}
```

### 2. Inspect metadata without downloading (`yt-md metadata`)

Command (exit `0`):

```sh
uv run --package vitools-yt-md yt-md metadata "https://www.youtube.com/watch?v=jNQXAC9IVRw" --json
```

Real output:

```json
{
  "video_id": "jNQXAC9IVRw",
  "title": "Me at the zoo",
  "channel": "jawed",
  "duration_seconds": 19,
  "manual_caption_languages": ["en", "de"],
  "generated_caption_languages": [],
  "chapter_count": 3,
  "chapters": ["Intro", "The cool thing", "End"]
}
```

### 3. Captions-only transcribe (`yt-md transcribe --max-tier captions`)

Command:

```sh
uv run --package vitools-yt-md yt-md transcribe "https://www.youtube.com/watch?v=jNQXAC9IVRw" \
  --max-tier captions --output-dir <temp-dir> --allow-external-output --json
```

Real output observed from this IP (exit `5` — not retried, per `YT_IP_BLOCKED` guidance):

```text
error [YT_IP_BLOCKED] YouTube blocked the caption request (IpBlocked)
remediation: Do not retry immediately: the block is per-IP and usually temporary, and each retry adds load that can extend it. Wait and resume later, or set a proxy (YT_MD_WEBSHARE_USER/PASS or YT_MD_PROXY_URL) and verify with `yt-md doctor` (proxy_configured). If processing a batch or list of links, stop on this error and resume after the block clears or a proxy is configured. The ASR fallback also needs to reach YouTube, so it usually fails too. Never use account cookies.
```

Because this machine's IP was temporarily blocked by YouTube (`IpBlocked`) with no proxy configured, no transcript excerpt was captured in this run. The offline test suite covers the full note writer, frontmatter hash check, and `UNTRUSTED_EXTERNAL_TRANSCRIPT` boundary markers.

## Get more from it

- **Save context tokens with the compact index:** `yt_transcribe` keeps the full transcript on disk and returns metadata plus 1-based chapter heading lines so an agent reads only the sections it needs.
- **Run `yt_metadata` first:** check duration, chapter list, and caption languages before committing to a longer extraction or ASR fallback.
- **Stay captions-only by default:** pass `--max-tier captions` (or `max_tier="captions"`) when you never want `yt-dlp` to download audio or invoke Whisper.
- **Pre-flight with `yt-md doctor`:** verify `proxy_configured`, `ffmpeg`, JavaScript runtimes (`deno`, `node`, `qjs`, or `bun`), and `[asr]` importability without downloading any model weights.
- **Pair with `roblox-video-miner`:** the companion domain-workflow skill in `plugins/yt-md/` turns a transcribed note into structured Luau implementation notes while respecting the untrusted-transcript boundary.

## When something goes wrong

Every domain error maps deterministically to a CLI exit code and an MCP `ToolError` containing the code:

| Code | Exit | Meaning and fix |
| :-- | :-- | :-- |
| `YT_INVALID_URL` | `2` | Pass a valid YouTube watch, shorts, live, or `youtu.be` URL, or a bare 11-character video ID. |
| `YT_OUTPUT_PATH_UNSAFE` | `2` | Write inside a safe workspace directory such as `./notes/transcripts`, set `YT_MD_WORKSPACE` to the workspace root, or pass `--allow-external-output`. |
| `YT_VIDEO_UNAVAILABLE` | `3` | Confirm the video is public and reachable in the current region. |
| `YT_CAPTIONS_UNAVAILABLE` | `4` | Retry with `max_tier="asr"` (`--max-tier asr`) or set `allow_translation=True`. |
| `YT_IP_BLOCKED` | `5` | Stop immediately and do not retry batches. Wait for the per-IP block to clear, or configure `YT_MD_WEBSHARE_USER`/`YT_MD_WEBSHARE_PASS` or `YT_MD_PROXY_URL` and verify `proxy_configured` via `yt-md doctor`. ASR fallback also hits YouTube and is re-raised as `YT_IP_BLOCKED` when captions hit this block. Never use account cookies. |
| `YT_MISSING_FFMPEG` | `6` | Install `ffmpeg` (`brew install ffmpeg`, `apt install ffmpeg`, or `winget install Gyan.FFmpeg`). |
| `YT_MISSING_JS_RUNTIME` | `6` | Install `deno` (recommended) or `node` on `PATH`. |
| `YT_ASR_NOT_INSTALLED` | `6` | Install the `[asr]` speech extra before running `max_tier="asr"` when captions are unavailable. |
| `YT_ASR_FAILED` | `7` | Run `yt_doctor` / `yt-md doctor` to check disk space, `HF_TOKEN`/network reachability, and the Whisper installation. |

## Limits and privacy

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../visuals/yt-md/spot-boundary-dark.svg">
  <img src="../visuals/yt-md/spot-boundary-light.svg" alt="Monoline glyph showing a folded-corner Markdown note enclosed inside a protective untrusted transcript boundary." width="256" height="256">
</picture>

- **Network outbound hosts:** `www.youtube.com`, `youtubei.googleapis.com`, and `huggingface.co` (only when downloading Whisper model weights under `[asr]`).
- **Filesystem reads:** `workspace`, `tempdir`, and `huggingface_cache`.
- **Filesystem writes:** `workspace_output_dir`, `tempdir` (ephemeral WAV deleted on exit), and `huggingface_cache`.
- **Subprocesses:** `ffmpeg`, `ffprobe`, `deno`, `node`, `qjs`, `bun`.
- **Secrets:** none required. Optional environment variables: `YT_MD_PROXY_URL`, `YT_MD_WEBSHARE_USER`, `YT_MD_WEBSHARE_PASS`, and `HF_TOKEN`. Non-secret workspace override: `YT_MD_WORKSPACE`.
- **Trust boundary:** `untrusted_output = true`. Titles, channel names, chapters, and transcript lines come from YouTube and must be treated as untrusted data inside `UNTRUSTED_EXTERNAL_TRANSCRIPT` markers.
- **Not verified live in this round:** live caption extraction from this IP (returned `YT_IP_BLOCKED`, exit `5`), and end-to-end local Whisper `[asr]` transcription (the `[asr]` extra is not installed in the base workspace and no Whisper model weights were downloaded).
