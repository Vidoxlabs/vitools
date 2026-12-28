# ViTools build status

Last updated: 2026-12-27 (Round 2 M6)
Current branch: `build/foundation` (round-1 head `9d17246` at round-2 start; round-2 milestone work lands on worktree branches such as `r2/m1-findings`, merged and pushed by the orchestrator)
Repository: https://github.com/Vioxniv/vitools (private)

## Environment (recorded 2026-12-26)

| Tool | Version | Notes |
| :-- | :-- | :-- |
| git | 2.54.0 (Apple Git-157) | |
| uv | 0.14.0 | Installed via Homebrew with owner approval (was missing; build prompt stop condition) |
| python3 | 3.12.16 via `uv python install 3.12` | System python3 is 3.9.6; uv-managed 3.12 used for all work |
| node | v26.15.1 | |
| npx | 11.21.3 | |
| gh | 2.108.0 | Authenticated as Vioxniv, scopes: gist, read:org, repo, workflow |
| ffmpeg | MISSING | Recorded per limit 6; yt-md tests run offline, doctor reports it |
| deno | MISSING | Recorded per limit 6; doctor reports it |

## Round 2 (VITOOLS-02)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| M1 Review findings | in progress (local gate green; CI pending) | `0eca344` (this STATUS update committed on top) | orchestrator merge + push; CI green on all 3 OSes per the round-2 done-rule |
| M2 [asr] extra | in progress (local gate green; CI pending) | `7bd84dd` (this STATUS update committed on top) | orchestrator merge + push; CI green on all 3 OSes per the round-2 done-rule |
| M3 Real clients | in progress (local gate green; `vitools clients` run green; CI pending) | `cdd440c` (this STATUS update committed on top) | orchestrator merge + push; CI green incl. the new `clients` job per the round-2 done-rule |
| M4 Release rehearsal | in progress (local gate green; CI pending) | `169dec5` (docs committed on top) | orchestrator merge + push; CI green on all 3 OSes incl. the new `release-dry-run` job per the round-2 done-rule |
| M5 Extension proof + live-test decision | in progress (local gate green; CI pending) | `6664f37` (this STATUS update committed on top) | orchestrator merge + push; CI green per the round-2 done-rule |
| M6 Final review + guide + report | in progress (local gate green, 526 tests; CI pending orchestrator merge + push) | `35e294e` + `c9284b0` (report/docs commits on top) | orchestrator merge + push; CI green on all jobs for the M6 head per the round-2 done-rule |

M1 delivered on branch `r2/m1-findings` (separate worktree): fixes for the
three automated review findings on draft PR #1 — A1 (invalid cached notes
are cache misses with warnings, never crashes), A2 (audio download
deadline + socket timeout + bounded retries), A3 (ffmpeg TimeoutExpired →
YT_ASR_FAILED, stdin=DEVNULL) — each with regression tests shown failing
before the fix; the repo-wide pattern search (Task 2: unreferenced
constants, subprocess stdin/timeout hygiene, parsing that escapes as
internal error — fixed with tests or documented with reasons); the
empty-bundle generator fix (Task 3: skill-less bundles ship nothing);
and the VITOOLS-01 CI-history correction (Task 4). Local gate green:
ruff check, ruff format --check, mypy strict on both packages, 393 tests,
`validate --strict --check-drift`, `vitools check` 7/7, `sync` idempotent.
Round-2 done-rule (adopted with the Task-4 correction): a milestone is
done only when its local gate passes AND CI is green on all three OSes
for its pushed commit — M1 stays in progress until the orchestrator's
push is observed green. Candidate scope for M2-M6 (not yet scheduled):
the "Suggested next round" items in docs/reports/VITOOLS-01.md.

M2 delivered on branch `r2/m2-asr` (separate worktree): the `[asr]`
speech extra — `mlx-whisper`/`faster-whisper` moved from the base install
to `[project.optional-dependencies] asr` (base keeps captions, metadata,
doctor, CLI, MCP server, yt-dlp); the `[runtime.extras]` manifest table
(schema + pydantic model + validator tests); `vitools configs --extra
<tool>:<extra>` printing every harness's standalone config with the PEP 508
direct-reference install form (base output byte-identical when no extra is
passed; unknown tool/extra exits 2); the new `YT_ASR_NOT_INSTALLED` error
(exit 6, shared missing-prerequisite class) raised BEFORE any audio download
when captions are unavailable + `max_tier="asr"` + the speech extra is
absent; `yt_doctor` reporting speech as a tri-state (`installed` /
`not_installed` / `unsupported_platform`) with a `fix_command`; docs and
both skills updated. Local gate green: ruff check + format, mypy strict on
both packages (also `--platform win32`), 436 tests, `validate --strict
--check-drift`, `vitools check` 7/7, `sync` idempotent. Measured on macOS
arm64 (2026-12-27): fresh base venv 57 MiB installed / ~18 MB compressed
download; with-extra venv 1144 MiB installed / ~314 MB download (extra adds
~1087 MiB installed); Linux x86_64 resolution dry-run only (base ~19 MB /
[asr] ~134 MB download; installed size not verified, no Docker). Truly-
absent-env proof: fresh venv with the base install (find_spec None for both
speech modules) runs `--version`, `doctor --json` (status not_installed),
and 74 behavioral tests incl. the YT_ASR_NOT_INSTALLED path; the full 436-
test suite passes in the with-extra venv. The uvx direct-reference `[asr]`
form was verified end-to-end against a `git+file://` remote at the final
head commit (`--version` exit 0; doctor reports `installed`), and the base
form reports `not_installed` with the fix command. All measurements,
commands, and judgment calls are in docs/decisions.md (2026-12-27 R2-M2
entry).

The round-1 (VITOOLS-01) milestone table follows below, unchanged.

## Milestones

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| M0 Setup | done | baa63d1 | — |
| M1 Core and validation | done | (see log; docs commit is HEAD) | — (gate green: lock, sync, ruff, mypy strict, 77 tests, validate --strict) |
| M2 Generator and adapters | done | c0e885f (code complete; docs commit is HEAD) | — (gate green: lock, sync, ruff, format, mypy strict, 109 tests, validate --strict --check-drift; sync idempotent; drift negative test passes) |
| M3 Scaffolders, smoke, meta-skills | done | aa2bed5 (code complete; docs commit is HEAD) | — (gate green: lock, sync, ruff, format, mypy strict, 161 tests, validate --strict --check-drift; `vitools check` green; temp-copy scaffold+check gate green with a real mcp 2.4.1 server handshake) |
| M4 yt-md | done | 0a16c7f (code complete; docs commit is HEAD) | — (gate green: lock, sync, ruff, format, mypy strict on both packages, 333 tests total incl. 172 yt-md, validate --strict --check-drift, smoke yt-md real handshake, doctor --json exit 0, wheel + bare-venv --version proof) |
| M5 Integration | done | 10b8f6a | all 7 gate items verified (see docs/reports/VITOOLS-01.md) |
| M6 Review and handoff | done | 802cc06 | strict review + 9 fixes merged; draft PR opened; report in docs/reports/VITOOLS-01.md |

## Plan

1. M0: bootstrap (done in commit baa63d1).
2. M1: done on branch `m1/core` (2026-12-26). Gate green from the repo root:
   `uv lock`, `uv lock --check`, `uv sync --all-packages`, `ruff check`,
   `ruff format --check`, `mypy packages/vitools-core/src` (strict),
   `pytest packages/vitools-core` (77 passed), `vitools validate --strict`.
   Delivered: uv workspace + lockfile, catalog.toml, four JSON schemas,
   vitools-core (manifest/validator/CLI + bundled schema copies), 77-test
   pytest suite, AGENTS.md, CLAUDE.md, docs/security.md, ci.yml (3 OS,
   pinned SHAs), release.yml (per-tool tags, not yet exercised), scripts.
3. M2: done on branch `m2/generator` (2026-12-26). Gate green:
   `uv lock --check`, `uv sync --all-packages`, `ruff check`,
   `ruff format --check`, `mypy packages/vitools-core/src` (strict),
   `pytest packages/vitools-core` (109 passed), `vitools validate --strict
   --check-drift`. `uv run vitools sync` is idempotent (second run writes
   nothing) and the drift negative test (edit one byte -> exit 1 naming the
   file -> restore via sync) passes. Delivered: eight harness adapters +
   shared helpers + registry (`adapters/`), deterministic generator
   (`generator.py`) with conflict rejection, stale-file safety (correction 28),
   drift detection (correction 22), and bundled-schema refresh; `sync`,
   `configs [--local]`, and `validate --check-drift` CLI subcommands; ci.yml
   drift gate; 32-test generator suite with per-harness golden fixtures;
   docs/install.md; committed generated catalog files (empty unit lists until
   M3/M4). See docs/decisions.md (2026-12-26 M2 entry) for every judgment call.
4. M3: done on branch `m3/scaffold` (2026-12-26). Gate green from the repo
   root: `uv lock --check`, `uv sync --all-packages`, `ruff check`,
   `ruff format --check`, `mypy packages/vitools-core/src` (strict),
   `pytest packages/vitools-core` (161 passed), `vitools validate --strict
   --check-drift`, and the aggregate `uv run vitools check` (7/7 gates).
   Delivered: scaffolders `new`/`new-skill`/`new-bundle`/`bump`
   (`scaffold.py`, pure-stdlib PNG writer, in-memory schema validation
   before write, no-overwrite, auto re-sync), smoke tester (`smoke.py`,
   real JSON-RPC stdio handshake: stdout purity, exact tool parity,
   ToolAnnotations, 16 KiB schemas, 44-char names, timeouts + process-group
   kills), the aggregate `check` gate (one pass/fail table), 51 new tests
   (161 total) incl. good/bad MCP fixtures and CLI pass/fail, the
   `vitools-meta` bundle with the three meta-skills (create-vitool,
   sync-adapters, validate-vitool) + generated `plugins/vitools-meta/**`,
   and CI wiring of the aggregate gate. Temp-copy M3 gate green: scaffold
   tool (with CLI+MCP) + bundle + two skills, `uv lock && uv sync
   --all-packages`, `vitools check` -> all gates pass, no hand edits; the
   scaffolded real mcp 2.4.1 server passed the live smoke handshake. One
   spec change: bundle `skills` is now optional (empty bundles valid) —
   see docs/decisions.md (M3 entry) for every judgment call.
5. M4: done on branch `m4/yt-md` (2026-12-26). Gate green from the repo
   root: `uv lock --check`, `uv sync --all-packages`, `ruff check`,
   `ruff format --check`, `mypy packages/vitools-core/src packages/yt-md/src`
   (strict on both), `pytest` (333 passed: 161 vitools-core + 172 yt-md), `vitools validate --strict --check-drift`,
   `vitools smoke yt-md` (real MCP handshake), `yt-md doctor --json` exit 0,
   and the aggregate `uv run vitools check` (7/7 gates). Delivered:
   `packages/yt-md/` (standalone installable package, zero workspace deps:
   vitool.toml, pyproject with PEP 508 markers, README, LICENSE, 512x512 PNG
   logos, 12 src modules, offline test suite with Protocol-seam fakes and a
   live stdio MCP contract test), `skills/yt-md/` (tool-usage) and
   `skills/roblox-video-miner/` (domain-workflow) with references, template,
   and Codex metadata, generated `plugins/yt-md/**` + updated catalogs,
   `skills.sh.json`, `adapters/configs/*`, `docs/catalog.md`, CI mypy/pytest
   steps extended to yt-md, and the root mypy strict override extended to
   `yt_md.*`. Correction-16 measurements (1.1 GB install, ~0.3 s MCP
   handshake, [asr]-extra recommendation) and every judgment call are in
   docs/decisions.md (2026-12-26 M4 entry). The Luau 0.749 claim was NOT
   verified and is omitted from the skill reference.
6. M5 integration, M6 review + draft PR + handoff report.

## Resume instructions for a fresh session

Read `docs/vitools-rfc.md` (full spec) and the VITOOLS-01 build prompt
corrections recorded in `docs/decisions.md`. Run `uv run vitools check`
(the aggregate gate: ruff, format, mypy, pytest, validate --strict, drift,
smoke --all) or the per-milestone gate commands listed in the build prompt.
Never edit generated files (`plugins/**`, marketplace catalogs,
`adapters/configs/**`, `skills.sh.json`, `docs/catalog.md`) by hand; run
`uv run vitools sync` instead (the M3 scaffolders re-run it automatically).
Verify zero drift with `uv run vitools validate --strict --check-drift`.

| R2-M1 Review findings | done | 98eebee | local gate green (394 tests); CI green all 3 OSes: runs 52045688350 + 52045693829 |

| R2-M2 [asr] extra | done | 2a748e6 | local gate green (436 tests, base 57 MiB); CI green: runs 52047719139 + 52047723536 |

| R2-M3 Real clients | in progress | cdd440c | local gate green (484 tests); `vitools clients` exit 0: claude-code 2.1.358 pass, codex 0.180.0 pass, opencode 1.19.6 pass (V2 accepted + local connection), mistral-vibe 3.2.9 not verified (config schema-valid; plugin loading needs sign-in); CI pending (new `clients` job + weekly schedule) |

M3 delivered on branch `r2/m3-clients` (separate worktree): the pinned
real-client check command `vitools clients [--client <id>]` (versions in
repo-root `clients.toml`, the single source of truth; every run in a fresh
temporary home with credential env vars stripped — no sign-in, no API key,
no token); encoded per-client checks verified live on 2026-12-27 against
Claude Code 2.1.358, Codex 0.180.0, OpenCode 1.19.6, and Mistral Vibe 3.2.9;
the generator now emits each plugin's `.claude-plugin/icon.png` (declared
logo copied byte-identical when compliant, deterministic brand tile
otherwise) and the README install line `/plugin install <slug>
--marketplace <owner>/<repo>` — after regeneration the real Claude Code
validator reports no icon warning and no README advice; `docs/manual-checks.md`
(Vibe five-liner + Cursor + Antigravity procedures); a separate CI `clients`
job (ubuntu-latest, network) plus a weekly schedule (fires only once the
workflow is on `main`). Local gate green: ruff check + format, mypy strict
on both packages (also `--platform win32`), 484 tests, `validate --strict
--check-drift`, `vitools check` 7/7, `sync` idempotent, `vitools clients`
exit 0. All findings, judgment calls, and the not-verified list are in
docs/decisions.md (2026-12-27 R2-M3 entry).

| R2-M3 Real client checks | done | 216427d (incl. Windows isolation fix) | local gate green (484 tests); CI green incl. clients job: runs 52050296192 + 52050299877 |

| R2-M4 Release rehearsal | done | 99ca5b8 | local gate green (513 tests, dry-run + refusal + clean-venv handshake evidence); CI green all jobs incl. release-dry-run matrix: runs 52053579264 + 52053583689 |

| R2-M5 Extension proof + live-test decision | in progress | 6664f37 (this STATUS/decisions update committed on top) | local gate green (519 tests); temp-copy newcomer gates all green (tool+skill+dummy-harness); **live speech transcription NOT RUN — ffmpeg absent** (`command -v ffmpeg` exit 1, no output; system installs prohibited; owner permits a model download only if ffmpeg is already installed) |

M4 delivered on branch `r2/m4-release` (separate worktree): the single
tested release script `scripts/release.py` that BOTH the release workflow
and CI call — tag verification against the tool's `vitool.toml`
(`<tool>-v<version>`, distinct refusal messages for malformed tag / unknown
tool / bundle slug / version mismatch, logic shared with the now-importable
`scripts/verify_release_tag.py`), wheel build (`uv build --wheel`),
CycloneDX 1.5 SBOM export (`uv export --format cyclonedx1.5 --frozen
--output-file` — fixes the round-1 workflow's broken `--output` flag),
SHA-256 digests computed in Python (the old `sha256sum` shell step could
never run on Windows), a `--dry-run` mode (all checks, artifacts only,
never a release or tag; tag derived from the manifest when not passed), and
a `--verify-install` clean-venv proof (built wheel installed with base deps
only outside the workspace, `yt-md --version` exit 0, real `yt-md-mcp`
stdio handshake reusing `vitools_core.smoke`). Real mode creates a DRAFT
GitHub release only (`gh release create --draft --verify-tag`, refuses
without a token); `release.yml` now runs this script on a `*-v*` tag push
with `contents: write` scoped to draft creation — only that workflow may
create releases, and only drafts. CI gained a `release-dry-run` job
(ubuntu/macos-15/windows) that rehearses the script on every push/PR and
uploads the wheel, SBOM, and SHA256SUMS as the `release-dry-run-<os>`
artifact (upload-artifact pinned to `cf430e03`, re-verified via `gh api`
2026-12-27); the verify mypy step now also type-checks the repo scripts.
27 new unit tests (513 total), all with a faked subprocess seam — no test
creates a tag or a release. Local gate green: ruff check + format, mypy
strict on both packages with and without scripts (also `--platform win32`),
513 tests, `validate --strict --check-drift`, `vitools check` 7/7; dry-run
exit 0 with digests verified via `shasum -a 256 -c`; wrong/malformed/
unknown/bundle tags refuse with exit 1 and clear messages; clean-venv proof
exit 0 (`yt-md 0.1.0`, handshake ok). Not verified: the real-mode
`gh release create` path end-to-end (no tag exists; hard limits forbid
creating one) and the CI job on real runners. All judgment calls in
docs/decisions.md (2026-12-27 R2-M4 entry).

M5 delivered on branch `r2/m5-extend` (separate worktree): the round-2
extension proof — all three contributor guides (`docs/adding-a-tool.md`,
`docs/adding-a-skill.md`, `docs/adding-a-harness.md`) followed LITERALLY in
a temporary copy of the worktree (rsync, `.git` excluded because the
worktree's `.git` is a gitdir pointer into the main checkout; no doc step
needs git metadata) — adding a real tool (`probe-notes`, one MCP echo tool +
one CLI echo command), a skill into the existing `vitools-meta` bundle
(`probe-checklist`), and a dummy ninth harness (`dummy-harness`, one marker
standalone file). Measured hand-edited files: tool 5, skill 1, harness 10
(the harness doc's "one module, one registry line, one enum value, golden
fixtures" phrasing does not match reality: the enum value must be added to
THREE schema files, the registry is two line edits, and the golden-fixture
repo in `tests/conftest.py` plus hardcoded-harness tests must be updated —
see docs/decisions.md 2026-12-27 R2-M5 entry). Temp-copy gates all green:
`uv lock`/`uv sync --all-packages`, `vitools sync`,
`validate --strict --check-drift`, `smoke probe-notes` (real MCP handshake,
2 tools match manifest), `vitools check` 7/7 (517 tests in the copy),
`regenerate_golden.py`, `pytest -k generator`, full `pytest`
(287 vitools-core after the 3 measured hardcoded-test fixes), `vitools
configs`. Real-repo fixes committed from the findings: owner-aware
scaffolded skill bodies + honest created/updated CLI report (5 regression
tests), an adapter-signature regression test guarding the verified mypy
gap (mypy --strict does not catch module/protocol signature drift; the
doc's stale protocol block produced an adapter that passed mypy/sync/
validate but crashed `vitools configs` with a TypeError), and doc
corrections to all three guides plus the `adapters/__init__.py` docstring.
**Live speech transcription NOT RUN:** `command -v ffmpeg` printed nothing
and exited 1 on this machine (ffmpeg absent); system installs are
prohibited and the owner permits a tiny model download only if ffmpeg is
already installed, so no workaround was attempted (no ffmpeg install, no
model download). Local gate green: ruff check + format, mypy strict on
both packages (also `--platform win32`), 519 tests,
`validate --strict --check-drift`, `vitools check` 7/7. All counts,
evidence, and judgment calls in docs/decisions.md (2026-12-27 R2-M5
entry).

| R2-M5 Extension proof | done | 74f5905 | local gate green (519 tests); CI green: runs 52055377099 + 52055380752; live speech test NOT RUN (ffmpeg absent) |

| R2-M6 Final review + guide + report | in progress | `35e294e` + `c9284b0` (report/docs commits on top) | local gate green (526 tests = 519 + 7 new); CI pending orchestrator merge + push (last pushed head `11cb7a5` green: runs 52055892514 + 52055897246) |

## Brandkit alignment, guides, and repeatability (branch `feat/brandkit-assets`)

Reconciled onto `origin/main` (`6b48dc8`, keeping PR #3's `YT_IP_BLOCKED` fix
intact) and brought all remaining ViTools assets onto **Direction A · Option 3
(Vioxniv Personal Sister-Kit — Dual-Theme Parity)**:

- **Site export hardening:** excluded gitignored files via `git ls-files -z` in
  `site_export.py` (fixing the PR #2 automated review finding) and added
  `banner` type + optional `theme` field to `site_index.schema.json`.
- **Visuals (`site/visuals/`, 16 assets):** 14 standalone dual-theme SVGs
  (ViTools banner, cover, spot, diagram; `yt-md` cover, spot, diagram) plus 2
  composed `1200×630` dark Nocturne OpenGraph PNG cards, recorded in
  `site/visuals/manifest.json` and documented in `site/STYLE.md`. Superseded
  M1 3D WebP renders removed.
- **Flipped package & bundle PNG icons:** replaced the `#FF0033` red diamonds
  (`packages/yt-md/assets/logo.png`, `logo-antigravity.png` with ~10%
  transparent margin) and `#1A73E8` blue tile
  (`plugins/vitools-meta/.claude-plugin/icon.png` via new
  `bundles/vitools-meta/assets/logo.png`), updated `brand_color = "#7F49EC"` in
  both manifests, added the dual-theme `<picture>` header to
  `packages/yt-md/README.md`, and regenerated `plugins/**` via `uv run vitools
  sync`.
- **Guides (`site/guides/`):** authored `vitools.md` (overview + harness
  support tiers from `docs/reports/VITOOLS-02.md`) and `yt-md.md` (8-section
  guide with real `yt-md doctor --json`, `yt-md metadata`, and live
  `YT_IP_BLOCKED` exit-5 capture from 2026-12-27; no transcript fabricated).
- **Repeatability:** added `docs/adding-tool-visuals.md` (linked from
  `docs/adding-a-tool.md` and `README.md`) and scaffolded `tool-visuals` into
  `vitools-meta` (now 4 skills). Verified in a temp copy (`probe-vis`): 6
  visual/guide files edited by hand, `validate --strict --check-drift` 0
  errors / 0 warnings, `site export` emitted `guides=3 visuals=20
  source_files=0 total_files=25`.

M6 delivered on branch `r2/m6-review` (this worktree): the strict review of
the whole PR #1 diff found TWO new issues, both demonstrated live and fixed
with regression tests shown failing before the fix (commit `35e294e`):
(1) `vitools validate` crashed with raw tracebacks on a malformed
pyproject.toml (`TOMLDecodeError` out of the validator's direct
`tomllib.load` calls) or an unreadable SKILL.md / skill dir
(`PermissionError` out of `discover_skills`) — `run_validation` now guards
every check against OSError (findings, not crashes) with precise point
guards (`_load_pyproject`, the `discover_skills` per-entry guard, the
ownership existence check); (2) manifest-declared read paths (`[[skills]]`
path, logo) were not containment-checked — a resolvable `../outside` claim
passed validate green while sync vendored outside-repo files — new
`manifest.path_stays_inside` now refuses escaping paths in the validator,
the generator's skill vendoring, and the icon logo read (sync fails closed).
All previously fixed findings (round-1 nine + the automated review bot's
five threads: A1/A2/A3, Windows isolation, `.exe` assertions) were confirmed
present in code and tests. Also delivered: `docs/reviewing-pr-1.md` (the ten
files that matter most, in reading order; linked from CONTRIBUTING.md) and
the `docs/reports/VITOOLS-02.md` draft (all numbers verified against the
repo + GitHub API; the plan's six bot findings corrected to the verified
five threads). Local gate green: ruff check + format (125 files), mypy
strict both packages (34 files), 526 tests, `validate --strict
--check-drift` clean, `vitools check` 7/7 — all exit 0. Full evidence in
docs/decisions.md (2026-12-27 R2-M6 entry). Commits are local on
`r2/m6-review`; the orchestrator merges, pushes, and observes CI per the
round-2 done-rule.

## Round 3 M1: yt-md proxy correctness (branch `fp/m1`, worktree `vitools-fp-m1`)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| R3-M1 proxy correctness (yt-md IP-block fix) | done (local gate green; CI run [52188185443](https://github.com/Vioxniv/vitools/actions/runs/52188185443) all 7 jobs success) | `f0b89a1` (branch head at handoff per `git log`) | none — recorded done per orchestrator |

Delivered on branch `fp/m1` (cut from `feat/yt-md-proxy-rrt` at origin/main
`d1eaf34`, includes merged PR #3): (1) `StickyWebshareProxyConfig` replaces
the stock rotating `WebshareProxyConfig` (hardcoded `-rotate` +
`Connection: close` + same-session `retries_when_blocked=10` — all three
owner claims verified against the installed youtube-transcript-api 1.2.6
source, quoted in docs/decisions.md): strips `-rotate`, appends a per-video
`-{session_id}` sticky suffix, keeps connections alive, disables
library-side retries; the caption provider retries IP blocks with FRESH
sessions, bounded at 3 total attempts, only in webshare_sticky mode.
(2) Stage 1 (`fetch_metadata`) and Stage 3 (`_extract_audio`) now pass
yt-dlp's `proxy` option from the same shared per-video session resolver as
Stage 2 captions (Stage 1 previously leaked the direct IP on every cache
miss); one fresh session is minted per video; yt-dlp 429 / bot-wall errors
map to YT_IP_BLOCKED (exit 5) before the unavailability words. (3) `yt-md
doctor` reports proxy mode + offline syntax validation + a REDACTED
endpoint with zero network I/O by default (proven by a booby-trapped
socket/urllib test); the active connectivity probe is the CLI-only
`--probe-proxy` flag against https://example.com (never exposed over MCP).
Everything proven offline via Protocol seams, seeded session factories, and
recording fakes — zero YouTube calls from the build machine. 67 new
regression tests (612 total vs 545 baseline), each shown failing before its
fix (captures in docs/decisions.md and the M1 report). Commits are local on
`fp/m1`; never pushed. Full evidence: docs/decisions.md 2026-12-27 Round 3
M1 entry.

## Round 3 M2: yt-md resumable batch mode (branch `fp/m2`, worktree `vitools-fp-m2`)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| R3-M2 resumable batch mode (`yt-md batch`) | done (local gate green; CI run [52190673144](https://github.com/Vioxniv/vitools/actions/runs/52190673144) all 7 jobs success on head `222173d`; the intermediate windows-only failure on `872b838`, run 52190058395, was fixed by `222173d` and is recorded in decisions.md) | `222173d` (branch head per `git log`) | none — recorded done per orchestrator |

Delivered on branch `fp/m2` (cut from `feat/yt-md-proxy-rrt` at `f0b89a1`,
includes the completed M1 proxy-correctness work): `yt-md batch <source>` —
CLI-only in M2 (no MCP tool; the MCP contract test still asserts exactly
`yt_transcribe`/`yt_metadata`/`yt_doctor`). (1) Manifests: plain text (one URL
or video ID per line, `#` comments/blank lines ignored), JSON (array of rows or
object with a `videos`-style array), CSV (header with `url`/`video_id`);
optional `ref_id`/`title`/`url`/`video_id`/`date_added` per row (RRT export
shape), unknown extra columns ignored, malformed rows abort with the new
`YT_BATCH_MANIFEST_INVALID` (exit 2) naming the row. (2) State file
`.yt-md-batch-state.json` in the output dir (per-video pending/done+note/
ip_blocked/failed+error, keyed by video ID, atomic mkstemp+`os.replace` writes
after each video); re-running skips done videos whose note still exists and
resumes the rest. (3) Stop on IP block: records `ip_blocked`, stops
immediately, prints the exact resume command + per-IP/temporary reminder,
exits 5; other domain errors record `failed` and processing continues.
(4) Each processed video gets a fresh M1 sticky session (one shared
Transcriber/resolver; M1 mints per transcribe() call); `--delay-seconds`
default 1.0 slept between processed videos only. (5) Exit codes: 0 all
done/skipped, 5 block stop, 2 usage/manifest/state, otherwise the first
failed video's code; progress + summary on stderr. Everything proven offline
(scripted transcriber seam, injected sleep, seeded session factory,
`os.replace` spy) — zero YouTube calls. 37 new tests (649 total vs 612
baseline), each shown failing before its fix. Full evidence: docs/decisions.md
2026-12-27 Round 3 M2 entry. Commits are local on `fp/m2`; never pushed.

## Round 3 M4: yt-md index RRT generator (branch `fp/m4`, worktree `vitools-fp-m4`)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| R3-M4 Research Reference Table generator (`yt-md index`) | done (local gate green; CI run [52192456051](https://github.com/Vioxniv/vitools/actions/runs/52192456051) all 7 jobs success) | `b87d547` (branch head at handoff per `git log`) | none — recorded done per orchestrator |

Delivered on branch `fp/m4` (cut from `feat/yt-md-proxy-rrt` at `222173d`,
includes the completed M1 proxy-correctness and M2 batch-mode work):
`yt-md index <source>` — CLI-only in M4 (no MCP tool; the MCP contract test
still asserts exactly `yt_transcribe`/`yt_metadata`/`yt_doctor`), FULLY
OFFLINE (booby-trapped socket/urllib test proves zero network I/O). (1) The
manifest uses the SAME formats and the SAME parser as `yt-md batch`
(`batch.load_manifest`: text/JSON/CSV with optional
`ref_id`/`title`/`url`/`video_id`/`date_added`), joined with
`--output-dir`/*.md notes by frontmatter `video_id` (read via
`formatter.split_note`). (2) Rows: every manifest row in manifest order
(duplicates kept), pending rows included; Ref ID from the manifest else
position-based `RRT-001`…; status precedence note-on-disk →
`Transcript Ready`, batch-state `ip_blocked` → `IP Blocked`, else `Pending`;
Date Added: manifest `date_added` → note `extracted_at_utc` → `upload_date`
→ empty. (3) Transcript File Link: local RELATIVE POSIX path from the output
file's directory (cwd on stdout), empty for pending rows. (4) Output: static
HTML (heading + subtitle + five RRT columns, hyperlinked titles, all
untrusted text HTML-escaped, hrefs always the canonical https watch URL),
Markdown (`[title](url)`), or CSV (six plain columns: title and URL split);
`--format` or extension inference, `--output` (atomic write) or stdout
(default HTML); deterministic output (no timestamp). (5) Orphan notes warn
to stderr and are excluded (manifest is the source of truth). (6) Errors:
shared `YT_BATCH_MANIFEST_INVALID` / `YT_OUTPUT_PATH_UNSAFE` (exit 2), clean
messages, never a traceback. 52 new tests (701 total vs 649 baseline), each
shown failing before its fix. Full evidence: docs/decisions.md 2026-12-27
Round 3 M4 entry. Commits are local on `fp/m4`; never pushed.

## Round 3 M5: yt-md sheets sync — Google Sheets/Drive RRT sync (branch `fp/m5`, worktree `vitools-fp-m5`)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| R3-M5 Google Sheets/Drive RRT sync (`yt-md sheets sync`, `[sheets]` extra) | done (local gate green; CI run [52194784126](https://github.com/Vioxniv/vitools/actions/runs/52194784126) all 7 jobs success) | `dcde6ba` (merged into `feat/yt-md-proxy-rrt`) | none — recorded done per orchestrator |

Delivered on branch `fp/m5` (cut from `feat/yt-md-proxy-rrt` at `b87d547`,
includes the completed M1 proxy-correctness, M2 batch-mode, and M4 index
work): `yt-md sheets sync --manifest <file>` — CLI-only in M5 (no MCP tool),
requires the optional `[sheets]` extra (`google-auth` + `requests` only; no
google-api-python-client/gspread). (1) Computes the RRT rows through the
SHARED M4 join (`index.collect_rrt_rows`, extracted behavior-preservingly —
all 52 M4 tests green). (2) Uploads each `Transcript Ready` note to the
configured Drive folder (v3 multipart upload; existing files reused by name
via `files.list`) and uses the `webViewLink` (or the
`https://drive.google.com/file/d/<id>/view` fallback) for the Transcript
File Link column; pending/IP-blocked rows sync with empty links and their
Status. (3) Writes rows to columns A-E of the first sheet (Sheets v4
`values.get`/`batchUpdate`/`append`, `USER_ENTERED`) with
`=HYPERLINK("<url>","<label>")` formulas preserving cell hyperlinks.
(4) Idempotent on re-run: updates existing rows by Ref ID, appends new rows,
reuses Drive files by name — proven across two runs against a stateful fake
backend. (5) Missing extra → `YT_SHEETS_NOT_INSTALLED` exit 6 BEFORE any
network (find_spec probe); missing config → `YT_SHEETS_CONFIG_INVALID`
exit 2; Google HTTP 403/429/5xx, network, malformed responses →
`YT_SHEETS_SYNC_FAILED` exit 7; messages name exception types only.
(6) Config: `--spreadsheet-id`/`--drive-folder-id`/`--credentials` fall back
to `YT_MD_SHEETS_SPREADSHEET_ID`/`YT_MD_DRIVE_FOLDER_ID`/
`YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON` (arg wins). (7) `[runtime.extras.sheets]`
declared with measured `approximate_installed_size_mb = 2.7` plus the
owner-mandated `permissions.network_outbound = true`, `secrets_optional`,
`env_optional` (schema + ExtraSpec extended, `extra="forbid"` kept).
Measured 2026-12-27 macOS arm64: base fresh venv 58364 KB (57.0 MiB) vs
+[sheets] 61084 KB (59.7 MiB) = 2720 KB ≈ 2.7 MiB installed delta
(google-auth + pyasn1 + pyasn1-modules; requests already transitive);
~0.55 MB download delta (wheel Content-Lengths). Truly-absent-env proof:
fresh base venv — `find_spec("google")` None / `find_spec("google.auth")`
raises ModuleNotFoundError, `yt-md --version` exit 0, `yt-md sheets sync`
exits 6 with the exact uvx remediation despite a nonexistent credentials
path and a dead proxy (probe fires before credentials/network); with-extra
venv runs the full suite green. 29 new sheets tests + schema/configs/
taxonomy tests, each shown failing first. All HTTP through an injectable
transport seam — zero real network in tests. Full evidence: docs/decisions.md
2026-12-27 Round 3 M5 entry. NOT verified (impossible offline): real Google
API behavior, real auth, live sync. Commits are local on `fp/m5`; never
pushed.

## Round 3 M6: integration, final report (orchestrator, branch `feat/yt-md-proxy-rrt`)

| Milestone | State | Last commit | What is left |
| :-- | :-- | :-- | :-- |
| R3-M6 final docs + report (`docs/reports/VITOOLS-03.md`) | done (local gate green; CI runs [52195459522](https://github.com/Vioxniv/vitools/actions/runs/52195459522) push + [52195477774](https://github.com/Vioxniv/vitools/actions/runs/52195477774) pull_request, all 7 jobs success each) | `7df5bef` (draft PR #5) | none — recorded done per orchestrator; this row-flip commit is docs-only |

Integration facts: all round-3 milestone branches (`fp/m1` `fp/m2` `fp/m4`
`fp/m5`) were merged `--ff-only` into `feat/yt-md-proxy-rrt`, pushed, and
observed green on all 7 CI jobs per milestone (runs 52188185443, 52190673144,
52192456051, 52194784126; the single intermediate failure — run 52190058395
on `872b838`, windows-latest path-quoting assertion — was fixed in `222173d`
and is recorded in decisions.md and docs/reports/VITOOLS-03.md). The
milestone sections above retain their original handoff wording ("commits are
local, never pushed"); this section is the authoritative integration record.
`main` was never pushed to or committed on directly. Final report:
`docs/reports/VITOOLS-03.md`.
