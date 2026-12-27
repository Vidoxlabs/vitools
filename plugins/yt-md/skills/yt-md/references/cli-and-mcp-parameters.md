# yt-md CLI and MCP parameters

This reference covers every parameter, default, and limit of the yt-md MCP
tools and the yt-md CLI, matching the implementation in
`packages/yt-md/src/yt_md/`.

## MCP tools (server `yt-md`, binary `yt-md-mcp`, stdio)

### `yt_transcribe`

| Parameter | Type | Default | Limits / notes |
| :-- | :-- | :-- | :-- |
| `url_or_id` | string | required | 11-2048 chars; watch/shorts/live/youtu.be URL or bare 11-char ID; leading hyphens rejected |
| `output_dir` | string | `"./notes/transcripts"` | Resolved against the workspace; blocked folders (`.git`, `.claude`, `.codex`, `.cursor`, `.agents`, `.vibe`, `.opencode`, `.ssh`, any case) always rejected; outside-workspace paths need the CLI's `--allow-external-output` (not exposed over MCP) |
| `languages` | list[string] | `["en", "en-US", "en-GB"]` | BCP-47 codes in priority order; also used for cache matching |
| `max_tier` | `"captions" \| "asr"` | `"asr"` | `"captions"` stops after Tier 1; `"asr"` allows the local Whisper fallback, which requires the `[asr]` speech extra — without it, a captions-missing request fails fast with `YT_ASR_NOT_INSTALLED` (exit 6) before any audio download |
| `allow_translation` | bool | `false` | Allows YouTube's translated caption tracks as a last caption resort |
| `whisper_model` | string \| null | `null` | Overrides the platform default model (`mlx-community/whisper-large-v3-turbo` on macOS arm64, `large-v3-turbo` elsewhere) |
| `force_refresh` | bool | `false` | Re-extracts even when a valid cached note exists |

Returns `TranscribeResult`: `video_id`, `title`, `channel`, `output_path`
(absolute), `cache_hit`, `extraction_tier` (one of `captions_manual`,
`captions_generated`, `captions_translated`, `asr_mlx_whisper`,
`asr_faster_whisper`), `asr_model`, `language`, `duration_seconds`,
`word_count`, `estimated_tokens` (`ceil(word_count * 1.3)`), `sha256`
(hash of everything after the closing frontmatter `---`, UTF-8/LF),
`chapters` (each with `index`, `title`, `start_seconds`, `start_hms`, and
1-based `heading_line`), `inline_preview` (at most 2,000 chars), `warnings`.

### `yt_metadata`

| Parameter | Type | Default | Limits / notes |
| :-- | :-- | :-- | :-- |
| `url_or_id` | string | required | Same rules as `yt_transcribe` |

Returns `MetadataResult`: `video_id`, `title`, `channel`, `duration_seconds`,
`manual_caption_languages`, `generated_caption_languages`, `chapter_count`,
`chapters` (titles). Non-downloading; fails with `YT_IP_BLOCKED` /
`YT_VIDEO_UNAVAILABLE` when the video cannot be inspected.

### `yt_doctor`

No parameters. Returns `EnvironmentReport`: `tool`, `version`, `platform`,
`machine`, `python_version`, `ffmpeg` (`present`/`path`), `js_runtimes`
(deno/node/qjs/bun), `asr` (`backend`, `supported`, `status`, `fix_command`,
`default_model`, `reason`), `captions` (`available`, `proxy_configured`,
`notes`), `warnings`. Always exits 0 when the report was produced, even with
optional dependencies missing.

The `asr.status` tri-state (round-2 M2): `installed` (the platform backend
library is importable; `fix_command` is empty), `not_installed` (the `[asr]`
speech extra is absent; `fix_command` is the exact
`uvx --from "vitools-yt-md[asr] @ git+…#subdirectory=packages/yt-md" yt-md-mcp`
install command), or `unsupported_platform` (Intel macOS has no backend;
`fix_command` is a platform note — captions remain available).

## CLI (binary `yt-md`)

```sh
yt-md transcribe <url-or-id> [--output-dir DIR] [--languages LANG ...]
                  [--max-tier captions|asr] [--allow-translation]
                  [--whisper-model ID] [--force-refresh]
                  [--allow-external-output] [--json]
yt-md metadata <url-or-id> [--json]
yt-md doctor [--json]
yt-md --version
```

- `--allow-external-output` is the explicit CLI-only override for writing
  outside the workspace (RFC 4.2 Stage 0). Blocked folder names are refused
  even with this flag.
- Exit codes: 0 success, 1 internal error, 2-7 per the error table in
  SKILL.md. Exit 6 is the shared "missing prerequisite" class:
  `YT_MISSING_FFMPEG`, `YT_MISSING_JS_RUNTIME`, and (round-2 M2)
  `YT_ASR_NOT_INSTALLED` — the last is raised when captions are unavailable
  AND `max_tier="asr"` AND the `[asr]` speech extra is absent, BEFORE any
  audio download; its remediation gives the exact
  `uvx --from "vitools-yt-md[asr] @ …"` install command. `YT_ASR_FAILED`
  remains exit 7. Diagnostics go to stderr; `--json` payloads go to stdout.

## Environment variables

| Variable | Secret | Purpose |
| :-- | :-- | :-- |
| `YT_MD_WORKSPACE` | no | Workspace root for output containment; filesystem root and the home folder itself are refused |
| `YT_MD_PROXY_URL` | yes | Generic proxy for caption requests |
| `YT_MD_WEBSHARE_USER` / `YT_MD_WEBSHARE_PASS` | yes | Webshare rotating residential proxy (takes precedence over `YT_MD_PROXY_URL`) |
| `HF_TOKEN` | yes | Hugging Face token for gated Whisper model downloads |

Browser cookies are never used for caption requests.

## Output note format and limits

- File name: `<output_dir>/<video_id>-<slug>.md`, written via a temporary
  file + rename (atomic).
- Frontmatter conforms to `schemas/yt-md-note.schema.json`
  (`schema_version: "1.0"`, `content_trust: "untrusted_external"`). The test
  suite validates emitted notes against that schema; the runtime does not run a
  JSON-Schema validator — it constructs each field to match its pattern (for
  example `upload_date` is normalized to `^[0-9]{4}-[0-9]{2}-[0-9]{2}$`, falling
  back to `1970-01-01`) and forces every frontmatter string onto a single line
  so the emitted YAML always re-parses cleanly.
- Body wrapped in `<!-- UNTRUSTED_EXTERNAL_TRANSCRIPT BEGIN -->` /
  `<!-- UNTRUSTED_EXTERNAL_TRANSCRIPT END -->`; `<!--`, `-->`, and the marker
  text are neutralized inside transcript content, and the same neutralization
  applies to `source_url` and the bounded `inline_preview` returned over MCP/CLI.
- Utterance paragraphs group ~45 seconds of segments; chapters come from the
  creator or fall back to synthetic 5-minute windows (`Part 1`, `Part 2`, ...).
- Cache: a note is reused when `schema_version` and `language` match, the
  stored `sha256` still matches the body hash, and (for
  `max_tier="captions"`) the cached tier is a captions tier. Any hash
  mismatch is a cache miss.
- Tiers: captions via youtube-transcript-api v1.x (manual -> generated ->
  optional translated); audio via yt-dlp + ffmpeg into an ephemeral 16 kHz
  mono WAV (deleted on exit even after a crash); ASR via mlx-whisper
  (macOS arm64) or faster-whisper (non-macOS; int8, beam_size 5, VAD with
  `min_silence_duration_ms=500`, `speech_pad_ms=400`). Intel macOS has no
  local ASR backend; captions still work there. The speech libraries live in
  the `[asr]` optional extra (round-2 M2): the base install is captions-only,
  and an ASR fallback request without the extra fails fast with
  `YT_ASR_NOT_INSTALLED` before any audio download.
