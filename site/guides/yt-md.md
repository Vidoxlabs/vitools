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
- You need real-time live-stream transcription, or you want a tool that keeps retrying a blocked IP (`yt-md batch` stops on the first IP block and prints the exact resume command instead).
- You need local Whisper ASR on Intel macOS (`onnxruntime` lacks an Intel macOS wheel; Intel Macs support captions and metadata only).

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../visuals/yt-md/how-it-works-dark.svg">
  <img src="../visuals/yt-md/how-it-works-light.svg" alt="yt-md pipeline diagram: Validate and cache, Captions first, Optional asr extra, and Untrusted note on disk." width="1120" height="340">
</picture>

1. **Validate & cache:** parses the URL or 11-character video ID, checks workspace output containment, and verifies any existing note's body `sha256` hash.
2. **Captions first:** fetches `captions_manual`, then `captions_generated`, and optionally `captions_translated` via `youtube-transcript-api` without downloading media.
3. **Optional `[asr]`:** when captions are unavailable and `max_tier="asr"`, extracts an ephemeral 16 kHz mono WAV via `yt-dlp` and `ffmpeg`, transcribes locally with `mlx-whisper` (macOS arm64) or `faster-whisper` (non-macOS), and deletes the WAV on exit.
4. **Untrusted note:** writes YAML frontmatter, chapter headings, and `UNTRUSTED_EXTERNAL_TRANSCRIPT` BEGIN/END markers to disk while returning only compact index metadata to the caller.

**Sticky proxy sessions (round 3):** when `YT_MD_WEBSHARE_USER` and `YT_MD_WEBSHARE_PASS` are set, each video gets one sticky Webshare session id that all three network stages (yt-dlp metadata, caption fetch, yt-dlp audio) share, so the whole video exits through one IP; the next video mints a fresh session. The stock library config rotates the exit IP mid-video (a hardcoded `-rotate` username suffix plus `Connection: close`), which breaks the signed caption URL that is bound to the IP that requested it. `yt-md` strips any trailing `-rotate`, keeps connections alive, and never retries a blocked session: in `webshare_sticky` mode an IP block triggers at most two retries, each on a freshly minted session (3 attempts total), before `YT_IP_BLOCKED` is raised; with no proxy or a generic `YT_MD_PROXY_URL` there is exactly one attempt. `yt-md doctor` reports the mode (`webshare_sticky`, `generic`, or `none`) plus a redacted endpoint, and no credential ever appears in a log or report.

## Set it up

> **Pre-release notice:** Remote install commands (`uvx --from git+https://github.com/Vidoxlabs/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md`) do not work for other people yet while the repository is private and untagged. Use the local workspace commands below instead.

Run from a checkout of ViTools (Python 3.12+ and `uv`):

```sh
uv sync --all-packages
uv run --package vitools-yt-md yt-md doctor --json
```

Print standalone MCP client configs for your harness (generated from `vitool.toml`, never touching your real config directories):

- **Base install (captions, metadata, doctor, CLI, MCP server, `yt-dlp`):** `uv run vitools configs` (measured 57 MiB installed / ~18 MB download on macOS arm64, 2026-12-27).
- **Local workspace development override:** `uv run vitools configs --local`.
- **Optional `[asr]` extra (local Whisper fallback):** `uv run vitools configs --extra yt-md:asr` (adds ~1087 MiB installed / ~296 MB download on macOS arm64; ~134 MB total download dry-run on Linux x86_64).
- **Optional `[sheets]` extra (Google Sheets/Drive RRT sync):** `uv run vitools configs --extra yt-md:sheets` (adds ~2.7 MiB installed on macOS arm64, measured 2026-12-27; google-auth plus requests). Needed only for `yt-md sheets sync`; without it that command fails fast with `YT_SHEETS_NOT_INSTALLED` before any network activity.

Per-harness generated config files live under `adapters/configs/` (`claude-code`, `codex`, `cursor`, `mistral-vibe`, `antigravity`, `opencode`) and plugin bundles live under `plugins/yt-md/`.

## Your first result

Commands 2 and 3 below were executed on 2026-12-27 on macOS arm64 against the public video [Me at the zoo](https://www.youtube.com/watch?v=jNQXAC9IVRw) (`jNQXAC9IVRw`, 19 seconds, manual English and German captions); the doctor output in command 1 was re-captured on 2026-12-29 after the round-3 merge (it now includes the `proxy` block).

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
    {
      "name": "deno",
      "present": false,
      "path": null
    },
    {
      "name": "node",
      "present": true,
      "path": "/opt/homebrew/bin/node"
    },
    {
      "name": "qjs",
      "present": false,
      "path": null
    },
    {
      "name": "bun",
      "present": false,
      "path": null
    }
  ],
  "asr": {
    "backend": "mlx-whisper",
    "supported": true,
    "status": "not_installed",
    "fix_command": "uvx --from \"vitools-yt-md[asr] @ git+https://github.com/Vidoxlabs/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md\" yt-md-mcp",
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
  "proxy": {
    "mode": "none",
    "configured": false,
    "valid": true,
    "endpoint": null,
    "notes": [],
    "probe": null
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

Real output observed from this IP (exit `5`, not retried, per `YT_IP_BLOCKED` guidance):

```text
error [YT_IP_BLOCKED] YouTube blocked the caption request (IpBlocked)
remediation: Do not retry immediately: the block is per-IP and usually temporary, and each retry adds load that can extend it. Wait and resume later, or set a proxy (YT_MD_WEBSHARE_USER/PASS or YT_MD_PROXY_URL) and verify with `yt-md doctor` (proxy_configured). If processing a batch or list of links, stop on this error and resume after the block clears or a proxy is configured. The ASR fallback also needs to reach YouTube, so it usually fails too. Never use account cookies.
```

Because this machine's IP was temporarily blocked by YouTube (`IpBlocked`) with no proxy configured, no transcript excerpt was captured in this run. The offline test suite covers the full note writer, frontmatter hash check, and `UNTRUSTED_EXTERNAL_TRANSCRIPT` boundary markers.

## Round-3 workflow commands

Three CLI-only commands (no MCP tool exposes them yet) cover the round-3 surface: resumable batch transcription, the offline Research Reference Table, and the Google Sheets/Drive sync. Every output below was captured offline on 2026-12-29 on macOS arm64 in a temporary directory; none of these runs contacted YouTube or Google.

### Resumable batch (`yt-md batch`)

`yt-md batch <source>` transcribes a manifest of videos: plain text (one URL or video ID per line, `#` comments and blank lines ignored), JSON, or CSV with optional `ref_id`/`title`/`url`/`video_id`/`date_added` fields. A state file (`.yt-md-batch-state.json` in the output directory, written atomically after each video) records per-video status, so re-running the same command skips videos whose note file still exists and resumes the rest; `--force-refresh` re-processes everything. On the first `YT_IP_BLOCKED` the batch stops immediately (exit `5`), leaves later videos pending, and prints the exact resume command; other domain errors are recorded as failed and processing continues. `--delay-seconds N` (float, default 1.0) pauses before each processed video except the first, and each processed video mints a fresh sticky proxy session. Real offline capture (a one-video manifest whose video was already done, exit `0`):

```text
batch [1/1] jNQXAC9IVRw: skipped (already done)
batch summary: transcribed=0 skipped=1 failed=0 blocked=0 remaining=0
```

A manifest containing no videos fails fast with `YT_BATCH_MANIFEST_INVALID` (exit `2`). Live transcription through the batch path was not run from this IP (see the `YT_IP_BLOCKED` capture above).

### Offline Research Reference Table (`yt-md index`)

`yt-md index <source>` builds the Research Reference Table (RRT) fully offline: it joins the same manifest formats with the `*.md` notes in `--output-dir` by the note frontmatter `video_id`, and writes HTML, Markdown, or CSV (selected by `--format` or inferred from the `--output` extension; stdout when `--output` is omitted). Every manifest row appears in manifest order with a stable Ref ID (the manifest `ref_id` when present, else `RRT-001`, `RRT-002`, and so on); the status is `Transcript Ready` when a note exists, `IP Blocked` when the batch state file records one, else `Pending`. Output is deterministic (no timestamp) so the table diffs cleanly in version control, and it is written atomically; orphan notes are listed on stderr as a warning and excluded. Real offline capture (a two-row manifest, one note on disk, one video marked `ip_blocked` in the batch state file; the summary line goes to stderr, exit `0`):

```text
index summary: rows=2 ready=1 pending=0 blocked=1 orphans=0 -> rrt.md
```

```markdown
| Ref ID | YouTube Video Link | Transcript File Link | Status | Date Added |
| --- | --- | --- | --- | --- |
| RRT-001 | [Me at the zoo](https://www.youtube.com/watch?v=jNQXAC9IVRw) | [notes/jNQXAC9IVRw-me-at-the-zoo.md](notes/jNQXAC9IVRw-me-at-the-zoo.md) | Transcript Ready | 2026-12-28 |
| RRT-002 | [aqz-KE-bpKQ](https://www.youtube.com/watch?v=aqz-KE-bpKQ) |  | IP Blocked |  |
```

Transcript links are local relative POSIX paths from the output file's directory, so the folder stays portable when moved or zipped.

### Proxy probe (`yt-md doctor --probe-proxy`)

The default `yt-md doctor` run is strictly offline: it validates the proxy configuration syntax, reports the mode, and shows a redacted endpoint. The explicit CLI-only `--probe-proxy` flag additionally opens one HTTPS request to a neutral non-YouTube endpoint (`https://example.com/`, 10 second timeout) through the configured proxy; it is never exposed over MCP. Real offline captures on 2026-12-29: with no proxy configured the probe has nothing to do, and with dummy Webshare credentials set (a username carrying a trailing `-rotate`, which `yt-md` strips before stickying) the default offline run reports the sticky mode and the redacted endpoint (password never shown, username masked to two characters):

```json
{
  "mode": "none",
  "configured": false,
  "valid": true,
  "endpoint": null,
  "notes": [],
  "probe": {
    "attempted": false,
    "reachable": null,
    "detail": "no proxy configured; nothing to probe"
  }
}
```

```json
{
  "mode": "webshare_sticky",
  "configured": true,
  "valid": true,
  "endpoint": "http://de***@p.webshare.io:80/",
  "notes": [],
  "probe": null
}
```

The live probe against a real proxy was not run (no proxy credentials on this machine).

### Google Sheets/Drive sync (`yt-md sheets sync`)

`yt-md sheets sync --manifest <file>` computes the same RRT rows as `yt-md index`, uploads the `Transcript Ready` note files to a Google Drive folder, and writes the rows to a Google Sheets spreadsheet, keeping clickable `=HYPERLINK(...)` cells for the video and transcript links. It requires the optional `[sheets]` extra (google-auth plus requests) and a Google service-account JSON key (`--credentials` or `YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON`); the spreadsheet and Drive folder come from `--spreadsheet-id`/`--drive-folder-id` or `YT_MD_SHEETS_SPREADSHEET_ID`/`YT_MD_DRIVE_FOLDER_ID` (the CLI argument wins), and a missing value fails with `YT_SHEETS_CONFIG_INVALID` (exit `2`) before any network activity. Re-runs are idempotent: rows are keyed on Ref ID (existing rows updated in place, new rows appended, nothing deleted) and Drive files are reused by name instead of re-uploaded. Without the extra the command fails fast before any network activity. Real offline capture (exit `6`):

```text
error [YT_SHEETS_NOT_INSTALLED] the [sheets] extra is not installed (google-auth/requests not importable)
remediation: Install the [sheets] sync extra and re-run: uvx --from "vitools-yt-md[sheets] @ git+https://github.com/Vidoxlabs/vitools.git@yt-md-v0.1.0#subdirectory=packages/yt-md" yt-md
```

The live sync against Google was not run (no Google credentials on this machine); the offline test suite covers the row join, the idempotent update/append split, and the Drive reuse-by-name behavior through an injected fake transport.

## Get more from it"

- **Save context tokens with the compact index:** `yt_transcribe` keeps the full transcript on disk and returns metadata plus 1-based chapter heading lines so an agent reads only the sections it needs.
- **Run `yt_metadata` first:** check duration, chapter list, and caption languages before committing to a longer extraction or ASR fallback.
- **Stay captions-only by default:** pass `--max-tier captions` (or `max_tier="captions"`) when you never want `yt-dlp` to download audio or invoke Whisper.
- **Pre-flight with `yt-md doctor`:** verify `proxy_configured`, `ffmpeg`, JavaScript runtimes (`deno`, `node`, `qjs`, or `bun`), and `[asr]` importability without downloading any model weights.
- **Resume an interrupted batch:** re-run the same `yt-md batch` command after an IP block clears (or after configuring a proxy); done videos are skipped via the state file and the printed resume command is the exact re-run.
- **Build the RRT offline:** `yt-md index` turns a manifest plus the notes on disk into a portable HTML/Markdown/CSV Research Reference Table with no network access.
- **Sync the RRT to Google Sheets:** `yt-md sheets sync` (with the `[sheets]` extra and a service-account key) updates the spreadsheet in place and uploads ready notes to Drive.
- **Pair with `roblox-video-miner`:** the companion domain-workflow skill in `plugins/yt-md/` turns a transcribed note into structured Luau implementation notes while respecting the untrusted-transcript boundary.

## When something goes wrong

Every domain error maps deterministically to a CLI exit code and an MCP `ToolError` containing the code:

| Code | Exit | Meaning and fix |
| :-- | :-- | :-- |
| `YT_INVALID_URL` | `2` | Pass a valid YouTube watch, shorts, live, or `youtu.be` URL, or a bare 11-character video ID. |
| `YT_OUTPUT_PATH_UNSAFE` | `2` | Write inside a safe workspace directory such as `./notes/transcripts`, set `YT_MD_WORKSPACE` to the workspace root, or pass `--allow-external-output`. |
| `YT_BATCH_MANIFEST_INVALID` | `2` | Fix the named manifest row (every row needs a YouTube url or video_id) or the named state file, then re-run the same command; delete `.yt-md-batch-state.json` in the output directory to start the batch fresh. |
| `YT_SHEETS_CONFIG_INVALID` | `2` | Pass `--spreadsheet-id`, `--drive-folder-id`, and `--credentials` (or set `YT_MD_SHEETS_SPREADSHEET_ID`, `YT_MD_DRIVE_FOLDER_ID`, and `YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON`) with valid values, then re-run the same command. |
| `YT_VIDEO_UNAVAILABLE` | `3` | Confirm the video is public and reachable in the current region. |
| `YT_CAPTIONS_UNAVAILABLE` | `4` | Retry with `max_tier="asr"` (`--max-tier asr`) or set `allow_translation=True`. |
| `YT_IP_BLOCKED` | `5` | In `webshare_sticky` mode yt-md already retried at most twice on freshly minted sessions before raising; otherwise stop immediately and do not retry. Wait for the per-IP block to clear, or configure `YT_MD_WEBSHARE_USER`/`YT_MD_WEBSHARE_PASS` or `YT_MD_PROXY_URL` and verify `proxy_configured` via `yt-md doctor`. A batch stops on this error and prints the resume command. ASR fallback also hits YouTube and is re-raised as `YT_IP_BLOCKED` when captions hit this block. Never use account cookies. |
| `YT_MISSING_FFMPEG` | `6` | Install `ffmpeg` (`brew install ffmpeg`, `apt install ffmpeg`, or `winget install Gyan.FFmpeg`). |
| `YT_MISSING_JS_RUNTIME` | `6` | Install `deno` (recommended) or `node` on `PATH`. |
| `YT_ASR_NOT_INSTALLED` | `6` | Install the `[asr]` speech extra before running `max_tier="asr"` when captions are unavailable. |
| `YT_SHEETS_NOT_INSTALLED` | `6` | Install the `[sheets]` sync extra before running `yt-md sheets sync`; the command fails fast before any network activity. |
| `YT_ASR_FAILED` | `7` | Run `yt_doctor` / `yt-md doctor` to check disk space, `HF_TOKEN`/network reachability, and the Whisper installation. |
| `YT_SHEETS_SYNC_FAILED` | `7` | Check that the spreadsheet and the Drive folder are shared with the service-account email, that the network can reach Google APIs, and that the API quota is not exhausted (HTTP 429), then re-run the same command. |

## Limits and privacy

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../visuals/yt-md/spot-boundary-dark.svg">
  <img src="../visuals/yt-md/spot-boundary-light.svg" alt="Monoline glyph showing a folded-corner Markdown note enclosed inside a protective untrusted transcript boundary." width="256" height="256">
</picture>

- **Network outbound hosts:** `www.youtube.com`, `youtubei.googleapis.com`, and `huggingface.co` (only when downloading Whisper model weights under `[asr]`); with the `[sheets]` extra installed, `sheets.googleapis.com`, `www.googleapis.com` (Drive), and the Google OAuth token endpoint (only when running `yt-md sheets sync`).
- **Filesystem reads:** `workspace`, `tempdir`, and `huggingface_cache`.
- **Filesystem writes:** `workspace_output_dir`, `tempdir` (ephemeral WAV deleted on exit), and `huggingface_cache`.
- **Subprocesses:** `ffmpeg`, `ffprobe`, `deno`, `node`, `qjs`, `bun`.
- **Secrets:** none required. Optional environment variables: `YT_MD_PROXY_URL`, `YT_MD_WEBSHARE_USER`, `YT_MD_WEBSHARE_PASS`, `HF_TOKEN`, and `YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON` (Google service-account key, `[sheets]` only). Non-secret overrides: `YT_MD_WORKSPACE`, `YT_MD_SHEETS_SPREADSHEET_ID`, and `YT_MD_DRIVE_FOLDER_ID`.
- **Trust boundary:** `untrusted_output = true`. Titles, channel names, chapters, and transcript lines come from YouTube and must be treated as untrusted data inside `UNTRUSTED_EXTERNAL_TRANSCRIPT` markers.
- **Not verified live in this round:** live caption extraction from this IP (returned `YT_IP_BLOCKED`, exit `5`), end-to-end local Whisper `[asr]` transcription (the `[asr]` extra is not installed in the base workspace and no Whisper model weights were downloaded), live batch transcription (same IP block), the live `--probe-proxy` request against a real proxy (no proxy credentials on this machine), and the live `yt-md sheets sync` against Google (no Google credentials on this machine; the fail-fast path was captured offline, exit `6`).
