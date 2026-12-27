# Reviewing PR #1 — reading order

PR #1 (`build/foundation` → `main`) is the whole pre-release monorepo: ~90
commits, ~28k inserted lines across 219 files. Reviewing it top-to-bottom is
not practical. This guide names the **ten files that matter most**, in the
order to read them, with what to check in each and why it matters. Everything
else (tests, generated `plugins/**`, docs) can be skimmed against these.

Round-1 review fixed 9 findings and round-2 fixed the automated-review
findings (A1–A3, Windows isolation, `.exe` assertions) — all with regression
tests; do not re-litigate them, confirm the fix and its test exist. Round-2
M6 added two more fixes (validator crash-on-bad-files, manifest path
containment); see `docs/decisions.md` (2026-12-27 R2-M6 entry).

## The ten files, in order

1. **`packages/yt-md/src/yt_md/pipeline.py`** — the security boundary between
   untrusted input and the filesystem. Check: `resolve_output_dir` resolves
   symlinks BEFORE the containment check, rejects `..`, and matches blocked
   folder names with NFKC + casefold (Unicode confusables); `_check_cache`
   wraps every cached-note read so no exception escapes as an internal error;
   `_read_cached_note` validates every field against the writer's constraints
   (finding A1); the `YT_ASR_NOT_INSTALLED` pre-download check fires before
   any audio download.

2. **`packages/yt-md/src/yt_md/formatter.py`** — untrusted-text handling.
   Check: the `UNTRUSTED_EXTERNAL_TRANSCRIPT` BEGIN/END marker pair;
   `neutralize()` breaks the marker text AND comment openers/closers inside
   transcript text, titles, channels, `source_url`, and `inline_preview`;
   every frontmatter string is forced onto one line (YAML round-trip);
   `sha256` covers the exact body bytes; writes are temp-file + rename.

3. **`packages/yt-md/src/yt_md/media.py`** — the only place yt-md spawns
   processes and hits the network. Check: the ffmpeg call uses an argument
   list, a timeout, `stdin=DEVNULL`, and maps `TimeoutExpired` to
   `YT_ASR_FAILED` (finding A3); the download deadline progress hook plus
   `socket_timeout` and bounded retries (finding A2, with its documented
   accepted limitation); error mapping never embeds raw library text.

4. **`packages/vitools-core/src/vitools_core/clients.py`** — runs
   third-party CLIs, so its isolation contract is the safety boundary.
   Check: `isolated_env` redirects HOME, XDG vars, AND the Windows profile
   vars (USERPROFILE/APPDATA/LOCALAPPDATA/HOMEDRIVE/HOMEPATH/OneDrive/TEMP)
   on every OS, and strips credential-like env vars; `SubprocessClientRunner`
   uses argument lists, DEVNULL stdin, timeouts, and process-group kills;
   only a `fail` result affects the exit code (`not available` /
   `not verified` do not).

5. **`packages/vitools-core/src/vitools_core/generator.py`** — the only
   component that writes files; a bug here corrupts every harness envelope.
   Check: determinism (sorted paths, LF, stable JSON, no timestamps);
   `shippable_units` (skill-less bundles ship nothing); stale-file safety
   (unknown files stop the run and are never deleted); manifest-declared read
   paths are containment-checked via `path_stays_inside` (R2-M6); the icon
   logo rule (square PNG 512–2048 px, < 2 MB, byte-identical copy).

6. **`packages/vitools-core/src/vitools_core/validator.py`** — the automated
   gate that runs on every push; it must fail closed and never crash. Check:
   the secret patterns and the EMPTY allow-list; the symlink scan; the
   per-check `OSError` guard in `run_validation` (I/O errors become findings,
   not tracebacks — R2-M6); `_load_pyproject` (malformed pyproject.toml is a
   finding, not a crash — R2-M6); version-agreement and git-ref rules.

7. **`packages/vitools-core/src/vitools_core/manifest.py`** — every command
   loads manifests through here. Check: `_load_toml` converts
   `TOMLDecodeError`/`OSError` into `ManifestError` (never a traceback);
   `path_stays_inside` (relative, no `..`, resolved inside the base — R2-M6);
   `discover_skills` guards each skill entry so an unreadable file becomes an
   error-carrying doc, not a crash (R2-M6).

8. **`scripts/release.py`** (with `scripts/verify_release_tag.py`) — the one
   script that can create GitHub releases. Check: tag verification happens
   BEFORE anything is built, with distinct refusal reasons; real mode creates
   DRAFTs only (`--draft --verify-tag`) and refuses without a token; digests
   are computed in Python (works on Windows); `--verify-install` proves the
   wheel in a clean venv; every subprocess call is argument-list + timeout +
   DEVNULL; `--dry-run` never creates a release or a tag.

9. **`schemas/`** (`vitool.schema.json`, `bundle.schema.json`,
   `catalog.schema.json`, `yt-md-note.schema.json`) — the authored contract.
   Check: adapter-target enums appear in THREE schemas (adding a harness
   means editing all three); the `[runtime.extras]` shape; reserved enum
   values; the note schema patterns that `formatter.py` and the cache reader
   both enforce. The bundled copies under
   `packages/vitools-core/src/vitools_core/schemas/` must stay byte-identical
   (drift-checked).

10. **`.github/workflows/ci.yml` and `.github/workflows/release.yml`** — what
    runs on every push and what a tag push triggers. Check: every action
    pinned to a full-length commit SHA; `permissions: contents: read` in CI
    (write only in release.yml, solely for draft creation); the `clients` job
    runs the pinned clients in an isolated temp home on ubuntu-latest only;
    the `release-dry-run` matrix rehearses the release script on all three
    OSes; `concurrency` cancels superseded runs; release.yml triggers only on
    `*-v*` tags.

## Also worth a skim

- `packages/vitools-core/src/vitools_core/smoke.py` — subprocess hygiene and
  the real JSON-RPC handshake (stdin=PIPE there is the documented protocol
  exception, not a leak).
- `packages/yt-md/src/yt_md/urls.py` — strict 11-char video-ID validation
  (this is what makes the cache glob in `pipeline.py` injection-proof).
- `skills/*/SKILL.md` — frontmatter rules enforced by `validate --strict`.
- `docs/security.md` — the stated trust model; check the code matches it.

## How to verify a review claim

- Local gate: `uv run vitools check` (7 gates, one table).
- Drift: `uv run vitools validate --strict --check-drift` must be clean —
  generated files match the authored source.
- CI: every push and PR runs the verify matrix (3 OSes), the clients job, and
  the release-dry-run matrix; a milestone is done only when its pushed commit
  is green on all jobs (round-2 done-rule, `docs/decisions.md`).
