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
yt-md doctor [--json] [--probe-proxy]
yt-md batch <source> [--output-dir DIR] [--languages LANG ...]
             [--max-tier captions|asr] [--allow-translation]
             [--whisper-model ID] [--force-refresh]
             [--allow-external-output] [--delay-seconds N]
yt-md index <source> [--output-dir DIR] [--output PATH]
             [--format html|markdown|csv] [--allow-external-output]
yt-md sheets sync --manifest FILE [--output-dir DIR]
             [--spreadsheet-id ID] [--drive-folder-id ID]
             [--credentials PATH] [--allow-external-output]
yt-md --version
```

- `--allow-external-output` is the explicit CLI-only override for writing
  outside the workspace (RFC 4.2 Stage 0). Blocked folder names are refused
  even with this flag.
- Exit codes: 0 success, 1 internal error, 2-7 per the error table in
  SKILL.md. Exit 6 is the shared "missing prerequisite" class:
  `YT_MISSING_FFMPEG`, `YT_MISSING_JS_RUNTIME`, (round-2 M2)
  `YT_ASR_NOT_INSTALLED`, and (round-3 M5) `YT_SHEETS_NOT_INSTALLED` — the
  last is raised when `yt-md sheets sync` runs without the `[sheets]` extra,
  BEFORE any network activity; its remediation gives the exact
  `uvx --from "vitools-yt-md[sheets] @ …"` install command. Exit 7 is the
  shared "present but failed" class: `YT_ASR_FAILED` and (round-3 M5)
  `YT_SHEETS_SYNC_FAILED` (Google API/auth/network failures during the sync).
  Exit 2 covers usage errors including (round-3 M5)
  `YT_SHEETS_CONFIG_INVALID` (missing sync configuration). Diagnostics go to
  stderr; `--json` payloads go to stdout.

### `yt-md batch <source>` (round-3 M2, CLI only — no MCP tool)

Resumable batch transcription of a manifest of videos, robust against per-IP
blocks. All progress lines and the final summary go to stderr; stdout stays
empty.

| Parameter | Type | Default | Limits / notes |
| :-- | :-- | :-- | :-- |
| `source` | string | required | Manifest file; format chosen by extension — plain text (one URL or 11-char video ID per line; blank lines and lines starting with `#` ignored), `.json` (array of row objects, or an object with a `videos`/`entries`/`rows`/`items`/`references` array), `.csv` (header row with a `url` or `video_id` column) |
| `--output-dir` | string | `"./notes/transcripts"` | Same resolution/containment rules as `transcribe`; the state file lives here |
| `--languages` | list[string] | `["en", "en-US", "en-GB"]` | Passed through to every video |
| `--max-tier` | `"captions" \| "asr"` | `"asr"` | Passed through to every video |
| `--allow-translation` | bool | `false` | Passed through |
| `--whisper-model` | string \| null | `null` | Passed through |
| `--force-refresh` | bool | `false` | Re-processes every video, ignoring done state |
| `--allow-external-output` | bool | `false` | Same as `transcribe` |
| `--delay-seconds` | float | `1.0` | Finite, >= 0; slept BEFORE each processed video except the first processed one (skipped videos neither sleep nor trigger a sleep; never slept after the last video) |

JSON/CSV rows carry optional `ref_id` (e.g. `RRT-001`), `title`, `url` /
`video_id`, `date_added`; unknown extra fields/columns are ignored. A
malformed row aborts the run before any processing with
`YT_BATCH_MANIFEST_INVALID` (exit 2) naming the row (e.g. `manifest line 2:
…`, `manifest row 3 (ref_id RRT-001): …`). Duplicate video IDs are processed
once (first occurrence wins, noted on stderr).

**State file + resume.** `.yt-md-batch-state.json` inside the output directory
records per-video status keyed by video ID: `pending`, `done` (with the note
filename), `ip_blocked` (with error code), `failed` (with error code). It is
written atomically (temp file + `os.replace`) after each video. Re-running the
same command skips `done` videos whose note file still exists (a done entry
whose note was deleted is re-processed) and resumes the rest; cache hits count
as skipped and heal the state. An unreadable/corrupt state file is a usage
error (exit 2) naming the file — delete it to start fresh.

**Stop on IP block.** A `YT_IP_BLOCKED` failure records `ip_blocked`, stops
the batch immediately (later videos stay `pending`), prints the exact resume
command (`yt-md batch <same source> …`) plus a reminder that the block is
per-IP and usually temporary, and exits 5. Other domain errors record `failed`
and processing continues. Unexpected non-domain exceptions propagate to the
exit-1 internal-error boundary (state is already persisted per finished video).

**Sessions.** Each processed video gets a fresh sticky proxy session (M1's
per-`transcribe()` mint; one Transcriber and one resolver are shared across
the batch; skipped/cache-hit videos mint nothing).

**Exit codes.** 0 when every video is done or skipped; 5 when stopped on an
IP block; 2 for manifest/state usage errors (`YT_BATCH_MANIFEST_INVALID`) and
argparse usage errors; otherwise the exit code of the FIRST failed video
(e.g. 3 for `YT_VIDEO_UNAVAILABLE`); 1 for unexpected internal errors via the
top-level boundary.

### `yt-md index <source>` (round-3 M4, CLI only — no MCP tool)

Generates the Research Reference Table (RRT) OFFLINE from a manifest plus the
notes on disk — no network I/O of any kind. The manifest uses the SAME formats
and the SAME parser as `yt-md batch` (plain text / `.json` / `.csv` with
optional `ref_id`/`title`/`url`/`video_id`/`date_added`); rows are joined with
`--output-dir`/*.md notes by each note's frontmatter `video_id`.

| Parameter | Type | Default | Limits / notes |
| :-- | :-- | :-- | :-- |
| `source` | string | required | Manifest file; identical formats and row rules as `yt-md batch` (shared `load_manifest`; malformed rows raise `YT_BATCH_MANIFEST_INVALID`, exit 2, naming the row) |
| `--output-dir` | string | `"./notes/transcripts"` | Notes directory; same resolution/containment rules as `transcribe`. Read-only: the command never creates or modifies notes or the state file |
| `--output` | string \| null | `null` (stdout) | RRT output file path, resolved like `--output-dir` (parent dir containment; `..` traversal refused). Transcript links are relative to this file's directory; on stdout they are relative to the current working directory. Written atomically (temp file + rename) |
| `--format` | `"html" \| "markdown" \| "csv"` | inferred | `--format` wins; otherwise inferred from the `--output` extension (`.html`/`.htm`, `.md`/`.markdown`, `.csv`); stdout without `--format` defaults to `html`. An unrecognized extension without `--format` is a clean exit-2 error |
| `--allow-external-output` | bool | `false` | Same as `transcribe` (applies to both `--output-dir` and `--output`) |

**Rows.** Every manifest row appears IN MANIFEST ORDER (duplicate video IDs
kept — the manifest is the source of truth), including pending rows with no
note on disk. Ref ID: the manifest `ref_id` when present, otherwise the row's
1-based manifest position formatted `RRT-001`, `RRT-002`, … (stable for a
given manifest). Status precedence: a joinable note on disk →
`Transcript Ready`; else the batch state file (`.yt-md-batch-state.json` in
the output dir) records the video as `ip_blocked` → `IP Blocked`; else →
`Pending` (a `done` state whose note file is missing, or a `failed` state,
also yields `Pending`). Date Added: manifest `date_added`, else the note
frontmatter's `extracted_at_utc` date, else its `upload_date`, else empty.
Title: manifest `title`, else the note frontmatter `title`, else the video ID.

**Links.** The YouTube Video Link always uses the canonical
`https://www.youtube.com/watch?v=<id>` URL built from the validated video ID —
never a URL taken from a manifest row or note frontmatter (so `javascript:`
or non-http(s) hrefs are impossible). The Transcript File Link is a local
RELATIVE POSIX path from the output file's directory to the note (empty for
pending rows), so the folder stays portable when moved or zipped.

**Output formats.** HTML replicates the RRT layout: an
`<h1>Research Reference Table (RRT)</h1>` heading, a short subtitle line
(`Generated offline by yt-md index from <manifest> — N references (…)`), and
a table with the five RRT columns; titles are `<a href="…">title</a>`
hyperlinks and status is plain text. The HTML is fully static (no JS, no
external assets) and HTML-escapes ALL untrusted text (manifest titles,
ref_ids, dates, file names). Markdown uses the same five columns with
`[title](url)` links (pipes in titles escaped). CSV uses plain values with
proper quoting and carries SIX columns — `Ref ID, Title, Video URL,
Transcript File Link, Status, Date Added` — because CSV has no hyperlinks, so
title and URL are separate. Output is deterministic (no timestamp) so the
RRT diffs cleanly in version control. The table goes to `--output` (stdout
stays empty) or to stdout when `--output` is omitted; a one-line
`index summary: rows=N ready=X pending=Y blocked=Z orphans=W -> <dest>`
always goes to stderr.

**Orphan and unjoinable notes.** `.md` files whose frontmatter `video_id` is
not in the manifest are listed to stderr as a warning (`index: warning:
orphan note …`) and EXCLUDED from the table. Notes with unreadable
frontmatter, no valid `video_id`, or a duplicate `video_id` (first in sorted
filename order wins) are likewise warned about and skipped.

**Exit codes.** 0 success; 2 for manifest/state usage errors (shared
`YT_BATCH_MANIFEST_INVALID`, including an empty manifest or a corrupt batch
state file) and for output-target problems (`YT_OUTPUT_PATH_UNSAFE`:
traversal, outside the workspace without the flag, unwritable target,
unknown format); 1 via the top-level internal-error boundary. Never a
traceback.

### `yt-md sheets sync --manifest <file>` (round-3 M5, CLI only — no MCP tool)

Syncs the RRT — the SAME rows `yt-md index` computes (shared
`index.collect_rrt_rows` join) — to Google Sheets and uploads the
`Transcript Ready` note `.md` files to Google Drive, so the sheet's
Transcript File Link column carries Drive links. Unlike index mode this
command makes OUTBOUND network calls (Google APIs) and requires the optional
`[sheets]` extra (`google-auth` + `requests`; without it the command fails
fast with `YT_SHEETS_NOT_INSTALLED`, exit 6, BEFORE any network activity).

| Parameter | Type | Default | Limits / notes |
| :-- | :-- | :-- | :-- |
| `--manifest` | string | required | Manifest file; identical formats and row rules as `yt-md batch`/`index` (shared parser; malformed rows raise `YT_BATCH_MANIFEST_INVALID`, exit 2, before any network) |
| `--output-dir` | string | `"./notes/transcripts"` | Notes directory joined with the manifest (same resolution/containment rules as `transcribe`); read-only |
| `--spreadsheet-id` | string \| null | `YT_MD_SHEETS_SPREADSHEET_ID` | Target spreadsheet ID; the CLI argument wins over the env var; neither set is `YT_SHEETS_CONFIG_INVALID` (exit 2) |
| `--drive-folder-id` | string \| null | `YT_MD_DRIVE_FOLDER_ID` | Target Drive folder ID; same precedence rule |
| `--credentials` | string \| null | `YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON` | Service-account JSON key file path (primary auth mode; OAuth desktop flow deferred); same precedence rule; an unloadable file is `YT_SHEETS_CONFIG_INVALID` (exit 2) |
| `--allow-external-output` | bool | `false` | Same as `transcribe` (applies to `--output-dir`) |

**Behavior.** (1) The missing-extra probe (`importlib.util.find_spec` on
`google.auth` and `requests`) runs FIRST — exit 6 before any network.
(2) Config resolution (arg beats env) — exit 2 on missing values.
(3) The shared offline RRT join. (4) Each `Transcript Ready` note is
uploaded to the Drive folder (Drive v3 `uploadType=multipart`; the
`webViewLink` — or the `https://drive.google.com/file/d/<id>/view`
fallback — fills the Transcript File Link column); existing files are
REUSED by name within the folder (`files.list` query) instead of
re-uploaded. Pending / IP-blocked rows sync with an empty transcript link
and their Status. (5) The rows are written to columns A-E of the first
sheet via Sheets v4 REST: existing rows are read (`values.get`), rows whose
Ref ID already exists are UPDATED in place (one `values.batchUpdate`), new
rows are APPENDED (one `values.append`); an empty sheet receives the RRT
header row plus all rows in one append, and a non-empty sheet is assumed to
carry the header in row 1. Duplicate Ref IDs in the manifest: first row
wins, later ones are warned to stderr and skipped. The sync never deletes
sheet rows.

**Hyperlinks.** The YouTube Video Link and Transcript File Link cells are
written as `=HYPERLINK("<url>","<label>")` formulas under
`valueInputOption=USER_ENTERED` (formula-string quotes doubled, whitespace
collapsed), so the sheet keeps clickable links like the owner's existing
RRT sheet. The video URL is always the canonical watch URL built from the
validated video ID.

**Auth.** Service-account JSON (path via `--credentials` /
`YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON`) is the primary mode; the spreadsheet
and Drive folder must be shared with the service-account email. OAuth
desktop flow is deferred (docs/decisions.md). Credentials load lazily; error
messages name exception types only, never raw texts (no path/token leaks).

**Exit codes.** 0 success; 6 `YT_SHEETS_NOT_INSTALLED` (extra absent, before
any network); 2 `YT_SHEETS_CONFIG_INVALID` (missing IDs/credentials) and
shared manifest/state errors; 7 `YT_SHEETS_SYNC_FAILED` (Google HTTP
403/429/5xx, network failures, malformed API responses — 403 usually means
the sheet/folder is not shared with the service-account email, 429 means
wait and re-run); 1 via the top-level internal-error boundary. Never a
traceback. A one-line `sheets sync summary: rows=N updated=X appended=Y
uploaded=Z reused=W` goes to stderr.

## Environment variables

| Variable | Secret | Purpose |
| :-- | :-- | :-- |
| `YT_MD_WORKSPACE` | no | Workspace root for output containment; filesystem root and the home folder itself are refused |
| `YT_MD_PROXY_URL` | yes | Generic proxy for caption requests |
| `YT_MD_WEBSHARE_USER` / `YT_MD_WEBSHARE_PASS` | yes | Webshare rotating residential proxy (takes precedence over `YT_MD_PROXY_URL`) |
| `HF_TOKEN` | yes | Hugging Face token for gated Whisper model downloads |
| `YT_MD_SHEETS_SPREADSHEET_ID` | no | Target spreadsheet ID for `yt-md sheets sync` (the `--spreadsheet-id` argument wins) |
| `YT_MD_DRIVE_FOLDER_ID` | no | Target Drive folder ID for `yt-md sheets sync` (the `--drive-folder-id` argument wins) |
| `YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON` | yes | Path to the service-account JSON key file for `yt-md sheets sync` (the `--credentials` argument wins); the file itself is the secret, never commit it |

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
