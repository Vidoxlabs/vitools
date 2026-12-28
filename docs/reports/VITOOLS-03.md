# VITOOLS-03 report — Round 3: YouTube IP-block resilience + Research Reference Table

Date: 2026-12-27. Branch: `feat/yt-md-proxy-rrt` (cut from `main` at `d1eaf34`,
which includes the merged PR #3 IP-block guidance fix). All work merged into
this one integration branch via per-milestone branches (`fp/m1`, `fp/m2`,
`fp/m4`, `fp/m5`, since deleted); `main` was never pushed to or committed on
directly. Full per-decision evidence: `docs/decisions.md` "Round 3" entries.

## Outcome

Ready to merge (as a draft PR from `feat/yt-md-proxy-rrt` to `main`). Main
reason: every stage of a transcription now honors the configured proxy with a
per-video sticky session, a blocked batch stops and resumes instead of
abandoning the remaining links, and the Research Reference Table exists
offline (HTML/Markdown/CSV) with an optional Google Sheets/Drive sync — all
proven offline with failing-first regression tests, local gate green, and CI
green on all 7 jobs for every pushed milestone commit.

## Milestones

| Milestone | State | Commit | Local gate | CI run (all 7 jobs) |
| :-- | :-- | :-- | :-- | :-- |
| M1 proxy correctness (sticky sessions, Stage 1+3 wiring, 429→`YT_IP_BLOCKED`, offline doctor + `--probe-proxy`) | done | `f0b89a1` | green, 612 tests (+67) | [52188185443](https://github.com/Vioxniv/vitools/actions/runs/52188185443) success |
| M2 resumable `yt-md batch` | done | `222173d` | green, 649 tests (+37) | [52190673144](https://github.com/Vioxniv/vitools/actions/runs/52190673144) success (after one failure, below) |
| M3 PO-token contingency | deferred by owner decision | — | — | documented in decisions.md; build only if sticky sessions ever hit `PoTokenRequired` |
| M4 `yt-md index` RRT generator | done | `b87d547` | green, 701 tests (+52) | [52192456051](https://github.com/Vioxniv/vitools/actions/runs/52192456051) success |
| M5 `[sheets]` extra + `yt-md sheets sync` | done | `dcde6ba` | green, 744 tests (+43) | [52194784126](https://github.com/Vioxniv/vitools/actions/runs/52194784126) success |
| M6 final docs + this report | this commit | see STATUS.md | green | recorded in STATUS.md after push |

## CI history (this round, branch `feat/yt-md-proxy-rrt`)

| Run | Commit | Result | Cause |
| :-- | :-- | :-- | :-- |
| 52188185443 | `f0b89a1` | success | M1 |
| 52190058395 | `872b838` | **failure** | windows-latest verify only: `test_batch_cli_ip_block_exits_5_with_resume_command` asserted the raw manifest path in the resume command, but the implementation shell-quotes arguments (`shlex.quote` wraps Windows paths in single quotes). Implementation correct; assertion platform-fragile. |
| 52190673144 | `222173d` | success | M2 + test fix: assertion now mirrors `shlex.quote`, proven offline against the real `_resume_command` for POSIX- and Windows-style paths (old: True/False, new: True/True). Recorded in decisions.md. |
| 52192456051 | `b87d547` | success | M4 |
| 52194784126 | `dcde6ba` | success | M5 |

## What was delivered

- **M1** — `StickyWebshareProxyConfig` (strips `-rotate`, per-video
  `{user}-{session}` suffix, keep-alive on, fresh session per video and per
  bounded retry instead of 10 same-session retries); the owner's claims about
  `WebshareProxyConfig` were verified against the installed
  youtube-transcript-api 1.2.6 source and quoted in decisions.md. yt-dlp
  Stage 1 (`fetch_metadata`) and Stage 3 (`_extract_audio`) now share the same
  per-video sticky session as Stage 2 captions; yt-dlp 429/"sign in to
  confirm" bot-walls map to `YT_IP_BLOCKED` (exit 5). `yt-md doctor` is
  offline by default (syntax/mode/redacted endpoint, zero network I/O);
  `--probe-proxy` is a CLI-only opt-in probe against a neutral endpoint.
- **M2** — `yt-md batch <source>`: text/JSON/CSV manifests (shared parser),
  atomic `.yt-md-batch-state.json` (done/pending/ip_blocked/failed), resume
  that skips completed videos, stop-on-`YT_IP_BLOCKED` with the exact
  shell-quoted resume command and exit 5, fresh sticky session per video,
  `--delay-seconds` (default 1.0), `YT_BATCH_MANIFEST_INVALID` (exit 2).
- **M4** — `yt-md index <source>`: joins the manifest with on-disk notes by
  frontmatter `video_id`; every manifest row appears in order with stable
  `RRT-NNN` IDs; status precedence Transcript Ready > IP Blocked (from batch
  state) > Pending; local relative transcript links; static HTML (hyperlinked
  titles, all untrusted text HTML-escaped), Markdown, CSV; fully offline
  (booby-trapped socket test proves zero network I/O).
- **M5** — optional `[sheets]` extra (`google-auth` + `requests` only):
  `yt-md sheets sync` reuses the M4 join (`index.collect_rrt_rows`), uploads
  notes to a configured Drive folder (v3 multipart) for the Transcript File
  Link column, and writes rows to a configured spreadsheet via Sheets v4 REST
  with `=HYPERLINK(...)` formulas under USER_ENTERED, Ref-ID-keyed
  idempotent updates. `YT_SHEETS_NOT_INSTALLED` (exit 6) fails fast before
  any network when the extra is absent (proven in a truly-base fresh venv,
  not just a mocked import). `[runtime.extras.sheets]` declared in
  `vitool.toml` with measured size and the owner-requested metadata fields
  (`permissions.network_outbound`, `secrets_optional`, `env_optional`);
  the extras schema/pydantic model were extended accordingly.

## Sizes

- Base install unchanged: 57.0 MiB installed (macOS arm64, fresh venv,
  `du -sk`).
- `[sheets]` extra adds **2.7 MiB installed** (57.0 → 59.7 MiB) and
  **~0.55 MB download** (google-auth + pyasn1 modules; `requests` already
  transitive). Measured 2026-12-27 with two fresh `uv venv --python 3.12`.
- `[asr]` extra (round 2, unchanged): ~1087 MiB installed.

## Not verified (by constraint — zero live network calls permitted)

- Live YouTube/Webshare behavior of the sticky sessions, batch resume, and
  error mapping. The owner runs the live verification locally on the 22
  pending RRT links.
- Real Google API behavior, real service-account auth, and live end-to-end
  `sheets sync` (all HTTP faked through an injectable transport seam).
- The M3 PO-token contingency (deferred; not built).
- `vitools clients` was not re-run this round (needs network; no generated
  plugin config changed shape).

## Needs the owner

1. Merge the draft PR from `feat/yt-md-proxy-rrt` to `main`:
   `gh pr ready <n> && gh pr merge <n>` (or merge in the GitHub UI).
2. Live verification: set `YT_MD_WEBSHARE_USER`/`YT_MD_WEBSHARE_PASS`
   (residential, sticky sessions) in the environment, then re-run the pending
   links with `yt-md batch <links-file> --delay-seconds 1` — it resumes and
   skips the 13 already-transcribed videos. `yt-md doctor` shows the proxy
   mode offline; `yt-md doctor --probe-proxy` tests connectivity.
3. Optional Sheets sync: set the service-account JSON path, spreadsheet ID,
   and Drive folder ID env vars, install with the `[sheets]` extra, run
   `yt-md sheets sync --manifest <rrt-export.csv>`.
4. Later, when ready to release: tag `yt-md-v0.1.0` (the draft-release
   workflow from round 2 handles the rest).
